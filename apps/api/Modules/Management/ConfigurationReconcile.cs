using System.Globalization;
using System.Text.Json;
using Google.Protobuf;
using Grpc.Core;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Integration.V1;
namespace ParkVision.Api.Modules.Management;

public sealed record ReconcileRow(Guid DeploymentId,string ParkingId,string AgentId,string Sha256,byte[] Wire,string Epoch,decimal Generation,string CommandId,DateTime Deadline,string Status,string DesiredState,byte[]? Observed,string? FailureCode);
public static class ConfigurationReconcile
{
    // Protobuf and PostgreSQL use the accepted microsecond time contract.
    // Floor locally created deadlines as well; DateTime.UtcNow can have 100ns ticks.
    public static DateTime Deadline(DateTime utcNow,int seconds)
    {
        var target=utcNow.AddSeconds(seconds);return new(target.Ticks/10*10,DateTimeKind.Utc);
    }
    // bytea is read separately: PostgreSQL JSON's bytea encoding is not base64.
    public static async Task<ReconcileRow?> Row(IntegrationTransaction tx,Guid id,CancellationToken ct,bool includeWire=false)
    {
        await using var cmd=tx.Command("SELECT deployment_id,parking_id,agent_id,sha256,"+(includeWire?"wire":"''::bytea")+",epoch::text,generation,command_id,deadline,status,desired_state,observed_wire,failure_code FROM management.deployment_runtime WHERE deployment_id=@p0",id);await using var r=await cmd.ExecuteReaderAsync(ct);
        return await r.ReadAsync(ct)?new(r.GetGuid(0),r.GetString(1),r.GetString(2),r.GetString(3),(byte[])r[4],r.GetString(5),r.GetDecimal(6),r.GetString(7),r.GetDateTime(8),r.GetString(9),r.GetString(10),r.IsDBNull(11)?null:(byte[])r[11],r.IsDBNull(12)?null:r.GetString(12)):null;
    }
    public static async Task Queue(IntegrationTransaction tx,ConfigurationDeployment deployment,CancellationToken ct,bool recovery=false)
    {
        var epoch=await tx.Scalar("SELECT epoch FROM engine_integration.installation WHERE singleton FOR SHARE",ct) as Guid? ??throw new ManagementProblem(409,"installation_not_provisioned");
        string agent,sha;byte[] wire;
        await using(var cmd=tx.Command("SELECT p.agent_id,p.sha256,p.wire FROM management.draft_packages p JOIN management.\"Approvals\" a ON a.\"DraftId\"=p.draft_id AND a.\"RuntimePackageSha256\"=p.sha256 WHERE p.draft_id=@p0 AND p.parking_id=@p1",deployment.DraftId,deployment.ParkingId))
        await using(var r=await cmd.ExecuteReaderAsync(ct)){if(!await r.ReadAsync(ct))throw new ManagementProblem(409,"approved_runtime_package_required");agent=r.GetString(0);sha=r.GetString(1);wire=(byte[])r[2];}
        var package=ConfigurationPackage.Parser.ParseFrom(wire);var policy=ConfigurationPackages.Policy(package,deployment.ParkingId,deployment.ConfigurationRevision);
        await tx.Execute("SELECT agent_id FROM engine_integration.enrollments WHERE agent_id=@p0 ORDER BY certificate_sha256 FOR SHARE",ct,agent);
        if(await tx.Scalar("SELECT EXISTS(SELECT FROM engine_integration.enrollments WHERE agent_id=@p0 AND enabled AND certificate_not_after>clock_timestamp())",ct,agent) is not true)throw new ManagementProblem(409,"agent_not_enrolled");
        await tx.Execute("SELECT parking_id FROM engine_integration.grants WHERE parking_id=@p0 ORDER BY agent_id FOR UPDATE",ct,deployment.ParkingId);
        if(recovery&&await tx.Scalar("SELECT enabled FROM engine_integration.grants WHERE parking_id=@p0 AND agent_id=@p1",ct,deployment.ParkingId,agent) is not true)throw new ManagementProblem(409,"agent_grant_revoked");
        var a=await IntegrationStore.Lock(tx,deployment.ParkingId,ct)??throw new ManagementProblem(409,"authority_missing");
        try{await IntegrationStore.ValidatePolicy(tx,policy,ct);}catch(RpcException){throw new ManagementProblem(409,"runtime_package_pin_mismatch");}
        if(a.Status!="fenced")await IntegrationStore.FenceTarget(tx,a,"configuration_reconcile",DateTime.UtcNow,ct);
        var previous=await tx.Scalar("SELECT max(generation) FROM management.deployment_runtime WHERE parking_id=@p0",ct,deployment.ParkingId) as decimal? ??0;
        var generation=checked(Math.Max(a.Generation,previous)+1);
        if(generation>ulong.MaxValue)throw new ManagementProblem(409,"generation_exhausted");
        // Reserve a monotonic floor; only a target-bound Open may acquire the next grant.
        await tx.Execute("UPDATE engine_integration.authority SET generation=@p1 WHERE parking_id=@p0",ct,deployment.ParkingId,generation-1);
        var deadline=Deadline(DateTime.UtcNow,180);var command=new Command{CommandId=Guid.NewGuid().ToString("N"),ParkingId=deployment.ParkingId,InstallationEpoch=epoch.ToString(),FencingGeneration=(ulong)generation,DesiredRevision=sha,Kind=CommandKind.ApplyConfiguration,DeadlineUtc=deadline.ToString("O"),Configuration=new ConfigurationTarget{DeploymentId=deployment.Id.ToString("D"),PackageSha256=ByteString.CopyFrom(Convert.FromHexString(sha)),ConfigurationRevision=(uint)deployment.ConfigurationRevision}};
        await tx.Execute("""
            UPDATE engine_integration.grants SET enabled=false WHERE parking_id=@p0 AND agent_id<>@p1;
            INSERT INTO engine_integration.grants(agent_id,parking_id,policy) VALUES(@p1,@p0,@p2::jsonb) ON CONFLICT(agent_id,parking_id) DO UPDATE SET policy=EXCLUDED.policy,enabled=true;
            INSERT INTO management.deployment_runtime(deployment_id,parking_id,agent_id,sha256,wire,epoch,generation,command_id,deadline,status,desired_state)
              VALUES(@p3,@p0,@p1,@p4,@p5,@p6,@p7,@p8,@p9,'reconciling','running')
              ON CONFLICT(deployment_id) DO UPDATE SET epoch=EXCLUDED.epoch,generation=EXCLUDED.generation,command_id=EXCLUDED.command_id,deadline=EXCLUDED.deadline,status='reconciling',desired_state='running',observed_wire=NULL,failure_code=NULL;
            INSERT INTO engine_integration.control_commands(command_id,agent_id,parking_id,command_wire,deadline,deployment_id) VALUES(@p8,@p1,@p0,@p10,@p9,@p3)
            """,ct,deployment.ParkingId,agent,JsonSerializer.Serialize(policy,IntegrationJson.Options),deployment.Id,sha,wire,epoch,generation,command.CommandId,deadline,command.ToByteArray());
    }
    public static async Task RequireOpen(IntegrationTransaction tx,OpenSession opening,Authority a,CancellationToken ct)
    {
        if(await tx.Scalar("SELECT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='management' AND c.relname='deployment_runtime')",ct) is not true)return;
        var id=await tx.Scalar("SELECT r.deployment_id FROM management.deployment_runtime r JOIN public.parkings p ON p.\"Id\"=r.parking_id JOIN management.\"Deployments\" d ON d.\"Id\"=r.deployment_id AND d.\"ConfigurationRevision\"=p.\"ConfigurationRevision\" WHERE r.parking_id=@p0",ct,opening.ParkingId) as Guid?;
        if(id is null)return;var target=(await Row(tx,id.Value,ct))!;
        var resume=opening.LeaseId!=""||opening.AgentSessionId!=""||opening.HasFencingGeneration;
        if(target.DesiredState!="running"||target.Status is not("reconciling" or "active")||target.Status=="reconciling"&&DateTime.UtcNow>=target.Deadline||opening.AgentId!=target.AgentId||opening.InstallationEpoch!=target.Epoch||opening.DeploymentId!=target.DeploymentId.ToString("D")||Convert.ToHexStringLower(opening.PackageSha256.Span)!=target.Sha256||opening.DeploymentGeneration!=(ulong)target.Generation||(resume?a.Generation:a.Generation+1)!=target.Generation)
            throw StrictWire.Error(StatusCode.FailedPrecondition,"configuration_target_fenced");
    }
    public static async Task Complete(IntegrationTransaction tx,Command sent,CommandResult result,string agent,DateTime now,CancellationToken ct)
    {
        if(sent.Kind!=CommandKind.ApplyConfiguration||sent.Configuration is null||!Guid.TryParseExact(sent.Configuration.DeploymentId,"D",out var id))return;
        var a=await IntegrationStore.Lock(tx,sent.ParkingId,ct);var target=await Row(tx,id,ct,true);
        if(target is null||target.CommandId!=sent.CommandId||target.AgentId!=agent||target.Status!="reconciling"||target.DesiredState!="running")return;
        bool valid=result.Status=="APPLIED"&&now<target.Deadline&&a is not null&&a.Status=="active"&&now<a.LeaseUntil&&(a.SourceUntil is null||now<a.SourceUntil)&&a.Generation==target.Generation&&a.Epoch.ToString()==target.Epoch&&result.Observed is not null;
        if(valid)
        {
            var o=result.Observed!;var package=ConfigurationPackage.Parser.ParseFrom(target.Wire);
            valid=o.DeploymentId==sent.Configuration.DeploymentId&&o.ConfigurationRevision==sent.Configuration.ConfigurationRevision&&o.PackageSha256.Equals(sent.Configuration.PackageSha256)&&o.ManifestSha256.Length==32&&o.Map is not null&&o.Map.Equals(package.Map)&&o.AgentSessionId==a!.SessionId&&o.RunId==a.RunId;
            var wire=await tx.Scalar("SELECT envelope_wire FROM engine_integration.inbox WHERE parking_id=@p0 AND agent_id=@p1 AND epoch=@p2 AND generation=@p3 AND run_id=@p4 AND commit_sequence=@p5",ct,sent.ParkingId,agent,a!.Epoch,a.Generation,a.RunId,o.CommitSequence>long.MaxValue?-1:checked((long)o.CommitSequence)) as byte[];
            if(wire is null)valid=false;
            else {var e=PublicationEnvelope.Parser.ParseFrom(wire);valid=valid&&o.Cameras.All(c=>c.Camera is not null&&c.Configuration is not null)&&o.Cameras.OrderBy(c=>c.Camera.CameraId,StringComparer.Ordinal).SequenceEqual(e.Cameras.OrderBy(c=>c.Camera.CameraId,StringComparer.Ordinal));}
            valid=valid&&await tx.Scalar("SELECT EXISTS(SELECT FROM public.parkings p JOIN management.\"Deployments\" d ON d.\"ParkingId\"=p.\"Id\" AND d.\"ConfigurationRevision\"=p.\"ConfigurationRevision\" WHERE d.\"Id\"=@p0)",ct,id) is true;
        }
        if(!valid&&a is not null&&a.Generation==target.Generation&&a.Status!="fenced")await IntegrationStore.FenceTarget(tx,a,"configuration_activation_failed",now,ct);
        await tx.Execute("INSERT INTO management.\"Audit\"(\"ActorId\",\"ParkingId\",\"Action\",\"Target\",\"At\",\"Outcome\") VALUES(@p0,@p1,'configuration_observed',@p2,@p3,@p4)",ct,"agent:"+agent,sent.ParkingId,sent.CommandId,now,valid?"matched":"activation_failed");
        await tx.Execute("UPDATE management.deployment_runtime SET status=@p1,observed_wire=@p2,failure_code=@p3 WHERE deployment_id=@p0",ct,id,valid?"active":"activation_failed",valid?result.Observed.ToByteArray():null,valid?null:now>=target.Deadline?"command_expired":result.Status=="APPLIED"?"observed_mismatch":"agent_"+result.Status.ToLowerInvariant());
    }
    public static async Task Expire(IntegrationTransaction tx,CancellationToken ct)
    {
        var ids=new List<Guid>();
        await using(var cmd=tx.Command("SELECT deployment_id FROM management.deployment_runtime WHERE status='reconciling' AND desired_state='running' AND deadline<=clock_timestamp() ORDER BY parking_id LIMIT 16"))
        await using(var reader=await cmd.ExecuteReaderAsync(ct))while(await reader.ReadAsync(ct))ids.Add(reader.GetGuid(0));
        foreach(var id in ids)
        {
            var target=(await Row(tx,id,ct))!;var a=await IntegrationStore.Lock(tx,target.ParkingId,ct);target=(await Row(tx,id,ct))!;
            if(target.Status!="reconciling"||target.Deadline>DateTime.UtcNow)continue;
            if(a is not null&&a.Generation==target.Generation&&a.Status!="fenced")await IntegrationStore.FenceTarget(tx,a,"configuration_command_expired",DateTime.UtcNow,ct);
            await tx.Execute("UPDATE management.deployment_runtime SET status='activation_failed',failure_code='command_expired' WHERE deployment_id=@p0",ct,id);
            await tx.Execute("INSERT INTO management.\"Audit\"(\"ActorId\",\"ParkingId\",\"Action\",\"Target\",\"At\",\"Outcome\") VALUES('system:configuration',@p0,'configuration_expired',@p1,clock_timestamp(),'activation_failed')",ct,target.ParkingId,target.CommandId);
        }
    }
    public static async Task<DeploymentDto> View(IntegrationTransaction tx,ConfigurationDeployment deployment,CancellationToken ct)
    {
        var current=await tx.Scalar("SELECT \"ConfigurationRevision\" FROM public.parkings WHERE \"Id\"=@p0",ct,deployment.ParkingId) as int?;
        var catalog=current==deployment.ConfigurationRevision?"active":"superseded";var r=await Row(tx,deployment.Id,ct);
        string status=catalog=="superseded"?"superseded":r is null?"awaiting_configuration":r.Status;
        if(catalog=="active"&&r?.DesiredState=="stopped")status="inactive";
        string? failure=r?.FailureCode;
        if(r is not null&&status=="reconciling"&&DateTime.UtcNow>=r.Deadline){status="activation_failed";failure="command_expired";}
        if(r is not null&&status=="active")
        {
            var a=await tx.Json<Authority>("SELECT row_to_json(a)::text FROM (SELECT parking_id,epoch,instance,generation,agent_id,lease_id,session_id,run_id,status,lease_until,source_until,heartbeat_sequence,last_index,last_effective,history_sequence,updated_at,granted_at FROM engine_integration.authority WHERE parking_id=@p0) a",ct,deployment.ParkingId);
            var instance=await tx.Scalar("SELECT instance FROM engine_integration.installation WHERE singleton",ct) as Guid?;
            if(a is null||a.Status!="active"||a.Generation!=r.Generation||a.Instance!=instance||DateTime.UtcNow>=a.LeaseUntil||a.SourceUntil is {} until&&DateTime.UtcNow>=until)status=r.DesiredState=="stopped"?"inactive":"unavailable";
        }
        ObservedConfigurationDto? observed=null;
        if(r?.Observed is {} raw){var o=ObservedConfiguration.Parser.ParseFrom(raw);observed=new(Convert.ToHexStringLower(o.PackageSha256.Span),Convert.ToHexStringLower(o.ManifestSha256.Span),r.Generation.ToString(CultureInfo.InvariantCulture),o.AgentSessionId,o.RunId,o.CommitSequence.ToString(CultureInfo.InvariantCulture));}
        return new(deployment.Id,deployment.DraftId,deployment.ParkingId,deployment.ConfigurationRevision,status,deployment.ActorId,deployment.At,catalog,r is null?null:new(r.AgentId,r.Sha256,r.Generation.ToString(CultureInfo.InvariantCulture),r.CommandId,r.Deadline),observed,failure);
    }
}
