using System.Text.Json;
using Google.Protobuf;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.Catalog;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Api.Modules.Management;
using ParkVision.Integration.V1;
namespace ParkVision.Api.Modules.Routing;

public sealed record RoutingContext(RoutePins Pins,SourceMap Map,RoutingConfiguration? Configuration,RouteEntrance[] Entrances);
public sealed class RoutingStore(IntegrationDatabase db,CatalogOptions audience,IntegrationRuntime runtime)
{
    public async Task<bool> CurrentFrame(string parking,string run,RoutePins pins,CancellationToken ct)
    {
        await using var tx=await db.Begin(ct);
        await runtime.Check(tx,ct);
        return await tx.Scalar("""
            SELECT EXISTS (SELECT FROM engine_integration.authority a
              JOIN engine_integration.grants g USING(parking_id,agent_id)
              JOIN public.parkings p ON p."Id"=a.parking_id
              WHERE a.parking_id=@p0 AND a.run_id=@p1 AND a.epoch=@p2 AND a.instance=@p3
              AND a.status='active' AND g.enabled AND a.policy=g.policy
              AND a.lease_until>clock_timestamp() AND (a.source_until>clock_timestamp() OR
                  (a.source_until IS NULL AND a.policy->>'source_class'='demonstration'))
              AND p."Published" AND p."ConfigurationRevision"=@p4
              AND (a.policy->>'configuration_revision')::int=@p4 AND a.policy->>'map_sha256'=@p5)
            """,ct,parking,run,runtime.Epoch,runtime.Instance,pins.ConfigurationRevision,pins.MapSha256) is true;
    }

    public async Task<RoutingContext?> Read(string parking,CancellationToken ct)
    {
        await using var tx=await db.Begin(ct);await tx.Execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ",ct);await runtime.Check(tx,ct);
        var visible=await tx.Scalar("SELECT EXISTS(SELECT FROM public.parkings WHERE \"Id\"=@p0 AND \"Published\" AND \"Audience\"=@p1)",ct,parking,audience.Audience) is true;
        if(!visible)throw new RoutingProblem(404,"parking_not_found");
        byte[] source,settings;string mapSha,settingsSha;int configuration;
        await using(var cmd=tx.Command("""
            SELECT d."Source",d."Settings",m."SourceSha256",r."ConfigurationSha256",p."ConfigurationRevision"
            FROM public.parkings p JOIN public.map_revisions m ON m."Id"=p."MapId" AND m."Revision"=p."MapRevision"
            JOIN public.catalog_revisions r ON r."ParkingId"=p."Id" AND r."Revision"=p."ConfigurationRevision"
            JOIN management."Deployments" x ON x."ParkingId"=p."Id" AND x."ConfigurationRevision"=p."ConfigurationRevision"
            JOIN management."Drafts" d ON d."Id"=x."DraftId"
            JOIN management."Approvals" a ON a."DraftId"=d."Id" AND a."Version"=d."Version" AND a."Sha256"=d."Sha256"
            WHERE p."Id"=@p0
            """,parking))
        await using(var r=await cmd.ExecuteReaderAsync(ct))
        {
            if(!await r.ReadAsync(ct))return null;
            source=(byte[])r[0];settings=(byte[])r[1];mapSha=r.GetString(2);settingsSha=r.GetString(3);configuration=r.GetInt32(4);
        }
        if(WireJson.Hash(source)!=mapSha||WireJson.Hash(settings)!=settingsSha)throw new RoutingProblem(503,"configuration_integrity");
        var (map,plan)=MapImporter.Validate(source,settings,true);
        var approved=new HashSet<string>(StringComparer.Ordinal);
        await using(var cmd=tx.Command("SELECT \"Id\" FROM public.access_points WHERE \"ParkingId\"=@p0 AND \"ConfigurationRevision\"=@p1 AND \"Status\"='approved' AND \"Kind\"='entrance' AND \"MapId\"=@p2 AND \"MapRevision\"=@p3",parking,configuration,map.Id,map.Revision))
        await using(var r=await cmd.ExecuteReaderAsync(ct))while(await r.ReadAsync(ct))approved.Add(r.GetString(0));
        return new(new(map.Id,map.Revision,mapSha,configuration,settingsSha),map,plan.Routing,plan.Routing?.Entrances.Where(e=>e.Enabled&&approved.Contains(e.FeatureId)).ToArray()??[]);
    }
    public async Task<RoutingResult?> Calculate(string parking,RoutingContext c,string? start,RoutingCandidate[] candidates,DateTime now,CancellationToken ct,bool local=false)
    {
        if(c.Configuration?.Graph is not {} graph||start is null)return null;
        var command=new Command{CommandId=Guid.NewGuid().ToString("N"),ParkingId=parking,Kind=CommandKind.Route,DesiredRevision=c.Pins.SettingsSha256,DeadlineUtc=now.AddSeconds(6).ToString("O"),Routing=new RoutingQuery{Map=new Pin{Id=c.Pins.MapId,Revision=(ulong)c.Pins.MapRevision,Sha256=ByteString.CopyFrom(Convert.FromHexString(c.Pins.MapSha256))},ConfigurationRevision=(uint)c.Pins.ConfigurationRevision,SettingsSha256=ByteString.CopyFrom(Convert.FromHexString(c.Pins.SettingsSha256)),GraphUtf8=ByteString.CopyFrom(WireJson.Bytes(graph)),StartNode=start,LocalGuidance=local,AsOfUtc=now.ToString("O")}};
        command.Routing.Candidates.AddRange(candidates);command.Routing.ClosedEdges.AddRange(c.Configuration.ClosedEdges);
        await using(var tx=await db.Begin(ct))
        {
            await runtime.Check(tx,ct);
            var a=await IntegrationStore.Lock(tx,parking,ct);
            if(a is null||a.Status!="active"||a.LeaseUntil<=now||a.Instance!=runtime.Instance||a.Epoch!=runtime.Epoch)return null;
            // Bind to the active policy as well as the public configuration pins.
            var policy=await tx.Json<IntegrationPolicy>("SELECT policy::text FROM engine_integration.authority WHERE parking_id=@p0",ct,parking);
            if(policy?.MapId!=c.Pins.MapId||policy.MapRevision!=c.Pins.MapRevision||policy.MapSha256!=c.Pins.MapSha256||policy.ConfigurationRevision!=c.Pins.ConfigurationRevision)return null;
            command.InstallationEpoch=a.Epoch.ToString();command.FencingGeneration=checked((ulong)a.Generation);
            await tx.Execute("DELETE FROM engine_integration.control_commands WHERE deadline<clock_timestamp()-interval '1 minute' AND command_id LIKE 'route-%'",ct);
            command.CommandId="route-"+command.CommandId;
            await tx.Execute("INSERT INTO engine_integration.control_commands(command_id,agent_id,parking_id,command_wire,deadline) VALUES(@p0,@p1,@p2,@p3,@p4)",ct,command.CommandId,a.AgentId,parking,command.ToByteArray(),now.AddSeconds(6));
            await tx.Commit();
        }
        for(int i=0;i<60;i++)
        {
            ct.ThrowIfCancellationRequested();
            await using(var tx=await db.Begin(ct))
            {
                var bytes=await tx.Scalar("SELECT result_wire FROM engine_integration.control_commands WHERE command_id=@p0 AND deadline>clock_timestamp()",ct,command.CommandId) as byte[];
                if(bytes is not null)
                {
                    var result=CommandResult.Parser.ParseFrom(bytes);
                    return result.Status=="APPLIED"&&result.Routing is not null?result.Routing:null;
                }
            }
            await Task.Delay(100,ct);
        }
        return null;
    }
}
