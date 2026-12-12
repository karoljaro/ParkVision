using System.Text.Json;
using ParkVision.Api.Modules.EngineIntegration;

namespace ParkVision.Api.Modules.OccupancyHistory;

// Hooks the existing privileged importer; it creates no new configuration workflow.
// Configuration without source evidence contributes GAP with unassigned provenance.
public static class CatalogHistory
{
    public static async Task<bool> Prepare(IntegrationTransaction tx,string[] parkings,DateTime at,CancellationToken ct)
    {
        if(await tx.Scalar("SELECT to_regclass('engine_integration.installation') IS NOT NULL",ct) is not true)return false;
        if(await tx.Scalar("SELECT epoch FROM engine_integration.installation WHERE singleton FOR SHARE",ct) is not Guid)return false;
        await tx.Execute("SELECT parking_id FROM engine_integration.authority WHERE parking_id=ANY(@p0) ORDER BY parking_id FOR UPDATE",ct,(object)parkings);
        foreach(var parking in parkings.Order(StringComparer.Ordinal))
        {
            var a=await IntegrationStore.Lock(tx,parking,ct);
            if(a is not null&&a.Status!="fenced")await IntegrationStore.FenceTarget(tx,a,"configuration_activated",at,ct);
        }
        return true;
    }
    public static async Task Sync(IntegrationTransaction tx,string[]? parkings,CancellationToken ct)
    {
        Guid epoch;Guid instance;
        await using(var cmd=tx.Command("SELECT epoch,instance FROM engine_integration.installation WHERE singleton FOR SHARE"))
        await using(var r=await cmd.ExecuteReaderAsync(ct))
        {
            if(!await r.ReadAsync(ct))return;epoch=r.GetGuid(0);instance=r.IsDBNull(1)?Guid.Empty:r.GetGuid(1);
        }
        var ids=parkings??await AllParkings(tx,ct);
        await tx.Execute("""
            INSERT INTO engine_integration.authority(parking_id,epoch,instance,status,lease_until)
             SELECT "Id",@p0,@p1,'fenced',clock_timestamp() FROM public.parkings WHERE "Id"=ANY(@p2) ORDER BY "Id" ON CONFLICT DO NOTHING;
            SELECT parking_id FROM engine_integration.authority WHERE parking_id=ANY(@p2) ORDER BY parking_id FOR UPDATE
            """,ct,epoch,instance,ids);
        var revisions=new List<(string Parking,int Revision,DateTime At,string Zone,string Map,int MapRevision,string MapHash)>();
        await using(var cmd=tx.Command("""
            SELECT r."ParkingId",r."Revision",r."EffectiveFrom",r."TimeZone",r."MapId",r."MapRevision",m."SourceSha256"
             FROM public.catalog_revisions r JOIN public.map_revisions m ON m."Id"=r."MapId" AND m."Revision"=r."MapRevision"
             WHERE r."ParkingId"=ANY(@p0) AND NOT EXISTS(SELECT 1 FROM engine_integration.catalog_history h WHERE h.parking_id=r."ParkingId" AND h.revision=r."Revision")
             ORDER BY r."EffectiveFrom",r."ParkingId",r."Revision"
            """,(object)ids))
        await using(var r=await cmd.ExecuteReaderAsync(ct))while(await r.ReadAsync(ct))revisions.Add((r.GetString(0),r.GetInt32(1),r.GetDateTime(2),r.GetString(3),r.GetString(4),r.GetInt32(5),r.GetString(6)));
        foreach(var revision in revisions)
        {
            var a=(await IntegrationStore.Lock(tx,revision.Parking,ct))!;
            var cameras=new List<CameraGrant>();var slots=new List<SlotGrant>();
            await using(var cmd=tx.Command("SELECT \"CameraId\",\"SourceRevision\",\"SourceSha256\" FROM public.camera_configurations WHERE \"ParkingId\"=@p0 AND \"ConfigurationRevision\"=@p1 ORDER BY \"CameraId\"",revision.Parking,revision.Revision))
            await using(var r=await cmd.ExecuteReaderAsync(ct))while(await r.ReadAsync(ct))cameras.Add(new(r.GetString(0),"unassigned",r.GetInt32(1),r.GetString(2)));
            await using(var cmd=tx.Command("SELECT \"SlotId\" FROM public.slot_memberships WHERE \"ParkingId\"=@p0 AND \"ConfigurationRevision\"=@p1 ORDER BY \"SlotId\"",revision.Parking,revision.Revision))
            await using(var r=await cmd.ExecuteReaderAsync(ct))while(await r.ReadAsync(ct))slots.Add(new(r.GetString(0),null));
            var policy=new IntegrationPolicy(revision.Parking,revision.Map,revision.MapRevision,revision.MapHash,revision.Revision,"unassigned","unassigned",cameras.ToArray(),slots.ToArray());
            var context=new HistoryContext(epoch.ToString(),instance.ToString(),"backend-catalog",revision.Parking,a.Generation.ToString(System.Globalization.CultureInfo.InvariantCulture),"configuration",$"configuration/{revision.Revision}","unassigned","host_utc",revision.Zone,TimeZonePin.Version,policy,[]);
            var rows=slots.Select(s=>new SlotEvidence(s.SlotId,"gap",null,null,"observed",null,null,null)).ToArray();
            var sequence=checked(a.HistorySequence+1);
            await IntegrationStore.Fact(tx,revision.Parking,sequence,revision.At,"configuration_activated",JsonSerializer.Serialize(context,IntegrationJson.Options),JsonSerializer.Serialize(rows,IntegrationJson.Options),ct);
            await tx.Execute("INSERT INTO engine_integration.catalog_history(parking_id,revision,sequence) VALUES(@p0,@p1,@p2); UPDATE engine_integration.authority SET history_sequence=@p2 WHERE parking_id=@p0",ct,revision.Parking,revision.Revision,sequence);
        }
    }
    static async Task<string[]> AllParkings(IntegrationTransaction tx,CancellationToken ct)
    {
        var values=new List<string>();await using var cmd=tx.Command("SELECT \"Id\" FROM public.parkings ORDER BY \"Id\"");await using var r=await cmd.ExecuteReaderAsync(ct);while(await r.ReadAsync(ct))values.Add(r.GetString(0));return values.ToArray();
    }
}
