using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using ParkVision.Api.Modules.EngineIntegration;

namespace ParkVision.Api.Modules.OccupancyHistory;

public static class HistoryMetadata
{
    public static async Task RegisterTimeZone(IntegrationTransaction tx,HistoryContext context,CancellationToken ct)
    {
        if(await tx.Scalar("SELECT EXISTS(SELECT 1 FROM engine_integration.history_timezones WHERE timezone=@p0 AND tzdb=@p1)",ct,context.TimeZone,context.Tzdb) is true)return;
        if(context.Tzdb!=TimeZonePin.Version)throw new InvalidDataException("historical_timezone_artifact_required");
        var zone=TimeZoneInfo.FindSystemTimeZoneById(context.TimeZone);var rules=zone.ToSerializedString();
        if(!zone.HasSameRules(TimeZoneInfo.FromSerializedString(rules)))throw new InvalidDataException("timezone_roundtrip");
        await tx.Execute("INSERT INTO engine_integration.history_timezones(timezone,tzdb,serialized_rules,rules_sha256) VALUES(@p0,@p1,@p2,@p3) ON CONFLICT DO NOTHING",ct,context.TimeZone,context.Tzdb,rules,SHA256.HashData(Encoding.UTF8.GetBytes(rules)));
    }
    public static async Task RegisterDimensions(IntegrationTransaction tx,IEnumerable<HistoryContext> contexts,CancellationToken ct)
    {
        foreach(var context in contexts.GroupBy(c=>(c.ParkingId,Dimension:HistoryIdentity.Dimension(c))).Select(g=>g.First()))
        {
            var dimension=HistoryIdentity.Dimension(context);
            if(await tx.Scalar("SELECT EXISTS(SELECT 1 FROM engine_integration.history_dimensions WHERE parking_id=@p0 AND dimension=@p1)",ct,context.ParkingId,dimension) is true)continue;
            await RegisterTimeZone(tx,context,ct);
            var p=context.Policy;
            await tx.Execute("""
                INSERT INTO engine_integration.history_dimensions(parking_id,dimension,map_id,map_revision,map_sha256,configuration_revision,timezone,tzdb,clock_domain,replay_run,membership)
                 VALUES(@p0,@p1,@p2,@p3,@p4,@p5,@p6,@p7,@p8,@p9,@p10::jsonb) ON CONFLICT DO NOTHING
                """,ct,context.ParkingId,dimension,p.MapId,p.MapRevision,p.MapSha256,p.ConfigurationRevision,context.TimeZone,context.Tzdb,context.ClockDomain,context.SourceClass is not("live" or "unassigned")?context.RunId:"",JsonSerializer.Serialize(p.Slots,IntegrationJson.Options));
        }
    }
    public static async Task AttachTimeZones(IntegrationTransaction tx,List<HistoryFact> facts,CancellationToken ct)
    {
        var zones=new Dictionary<(string,string),string>();
        var starts=new Dictionary<(string,int),DateTime>();
        var prepared=new Dictionary<HistoryContext,HistoryContext>(ReferenceEqualityComparer.Instance);
        for(int i=0;i<facts.Count;i++)
        {
            var f=facts[i];var c=f.Context;
            if(prepared.TryGetValue(c,out var attached)){facts[i]=f with{Context=attached};continue;}
            var key=(c.TimeZone,c.Tzdb);
            if(!zones.TryGetValue(key,out var rules))
            {
                rules=await tx.Scalar("SELECT serialized_rules FROM engine_integration.history_timezones WHERE timezone=@p0 AND tzdb=@p1",ct,c.TimeZone,c.Tzdb) as string;
                if(rules is null)
                {
                    if(c.Tzdb!=TimeZonePin.Version)throw new InvalidDataException("historical_timezone_artifact_required");
                    rules=TimeZoneInfo.FindSystemTimeZoneById(c.TimeZone).ToSerializedString();
                }
                zones[key]=rules;
            }
            var revision=(c.ParkingId,c.Policy.ConfigurationRevision);
            if(!starts.TryGetValue(revision,out var activated))
            {
                activated=(DateTime)(await tx.Scalar("SELECT \"EffectiveFrom\" FROM public.catalog_revisions WHERE \"ParkingId\"=@p0 AND \"Revision\"=@p1",ct,revision.ParkingId,revision.ConfigurationRevision))!;
                starts[revision]=activated;
            }
            attached=c with {TimeZoneRules=rules,ConfigurationEffectiveFrom=activated};prepared[c]=attached;
            facts[i]=f with {Context=attached};
        }
    }
}
