using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Api.Modules.OccupancyHistory;

namespace ParkVision.Api.Modules.Management;

public record PeriodRow(string Slot,DateTime Start,DateTime End,string State);
public record HistoryBucket(string Kind,string Slot,DateTime Start,DateTime End,string Local,Durations Time);
public record ParkingReport(string Parking,string Source,string Quality,string Zone,DateTime From,DateTime Until,
    string[] Slots,PeriodRow[] Details,HistoryBucket[] Buckets,HistoryBucket[] Archived);

public static class ParkingHistory
{
    public static IEnumerable<HistoryInterval> Fixture(HistoryContext context,DateTime start, DateTime until, TimeZoneInfo zone)
    {
        var steps = (int)((until - start).TotalMinutes / 15);
        for(int i=0;i<context.Policy.Slots.Length;i++)
        {
            var slot=context.Policy.Slots[i].SlotId;
            for(int step=0;step<steps;step++)
            {
                var local = TimeZoneInfo.ConvertTimeFromUtc(start.AddMinutes(step * 15), zone);
                var day = (int)(local.DayOfWeek + 6) % 7;
                var hour = local.Hour;
                var pressure=hour switch {<6 or >=22=>8, <9=>45, <13=>92, <16=>64, <19=>81, _=>32};
                if(day>=5)pressure=hour is >=11 and <16?58:pressure/2;
                var occupied=(step/(1+i%6)*37+i*29+day*17)%100<pressure;
                if(i==0)occupied=hour>=8&&hour<17&&day<5;
                if(day==2&&hour==11)occupied=true;
                var state=day == 1 && hour == 9?"gap":i==1&&step%101==0?"unknown":occupied?"occupied":"free";
                yield return new(slot,start.AddMinutes(step*15),start.AddMinutes((step+1)*15),state,"synthetic","synthetic",context,step,step);
            }
        }
    }

    public static async Task<ParkingReport> Read(string parkingId,int hours,string mode,HttpContext h,ManagementService service,CancellationToken ct)
    {
        var id=DomainId.Decode(parkingId);
        await using var tx=await service.Begin(h,id,"history",ct);
        var db=service.Runtime();
        if((hours is not(24 or 168) && !(hours == 720 && mode == "synthetic")) || mode is not("synthetic" or "observed" or "inferred"))throw new ManagementProblem(400,"invalid_period");
        var slots=new List<string>();
        string zoneName,audience;int revision;
        await using(var cmd=db.Command("""
          SELECT r."TimeZone",p."Audience",r."Revision",m."SlotId"
          FROM public.parkings p JOIN public.catalog_revisions r ON r."ParkingId"=p."Id" AND r."Revision"=p."ConfigurationRevision"
          JOIN public.slot_memberships m ON m."ParkingId"=p."Id" AND m."ConfigurationRevision"=r."Revision"
          WHERE p."Id"=@p0 ORDER BY m."SlotId" LIMIT 129
          """,id))
        await using(var r=await cmd.ExecuteReaderAsync(ct))
        {
            if(!await r.ReadAsync(ct))throw new ManagementProblem(404,"no_configuration");
            zoneName=r.GetString(0);audience=r.GetString(1);revision=r.GetInt32(2);
            do{slots.Add(r.GetString(3));}while(await r.ReadAsync(ct));
        }
        if(slots.Count>128)throw new ManagementProblem(422,"history_capacity");
        var synthetic=mode=="synthetic";
        if(synthetic&&audience!="demonstration")throw new ManagementProblem(403,"demo_only");
        var source=synthetic?"synthetic":audience;
        var zone=TimeZoneInfo.FindSystemTimeZoneById(zoneName);
        var start=synthetic?HistoryReducer.Midnight(new DateTime(2026,12,14).AddDays(-30),zone):default;
        var until=synthetic?HistoryReducer.Midnight(new DateTime(2026,12,14),zone):DateTime.UtcNow;
        var from=synthetic && hours != 24
            ? HistoryReducer.Midnight(new DateTime(2026,12,14).AddDays(-hours / 24),zone)
            : until.AddHours(-hours);
        var policy=new IntegrationPolicy(id,"fixture",1,"",revision,"offline",source,[],slots.Select(x=>new SlotGrant(x,null)).ToArray());
        var context=new HistoryContext("","","",id,"","","history",source,"",zoneName,TimeZonePin.Version,policy,[]);
        var rows=new List<HistoryInterval>();
        var contexts=new Dictionary<string,HistoryContext>();
        var archive=new List<HistoryBucket>();
        string Local(DateTime at)=>TimeZoneInfo.ConvertTime(new DateTimeOffset(at),zone).ToString("ddd yyyy-MM-dd HH:mm zzz",System.Globalization.CultureInfo.InvariantCulture);
        if(synthetic)rows.AddRange(Fixture(context,start,until,zone).Where(x=>x.StartAt>=from&&x.StartAt<until));
        else
        {
            // Do not add independent replay runs together. Read a single snapshot of
            // the reducer's verified buckets and corresponding compacted details.
            await using var cmd=db.Command("""
              WITH last_detail AS (
               SELECT run_id,max(last_sequence) AS last_seen FROM engine_integration.history_intervals
               WHERE parking_id=@p0 AND source_class=@p3 AND quality=@p2 AND end_at>@p4 AND start_at<@p5
               GROUP BY run_id
              ), chosen AS (
               SELECT d.dimension,d.replay_run,d.tzdb,t.serialized_rules
               FROM engine_integration.history_dimensions d
               JOIN engine_integration.history_timezones t USING(timezone,tzdb)
               JOIN engine_integration.history_summaries s USING(parking_id,dimension)
               LEFT JOIN last_detail l ON l.run_id=d.replay_run
               WHERE d.parking_id=@p0 AND d.configuration_revision=@p1 AND s.quality=@p2 AND s.source_class=@p3
                AND s.end_at>@p4 AND s.start_at<@p5 AND s.verified AND NOT s.correction_unresolved AND s.algorithm=@p6
               AND NOT EXISTS(SELECT FROM engine_integration.history_summaries bad
                  WHERE bad.parking_id=@p0 AND bad.dimension=d.dimension AND bad.source_class=@p3 AND bad.quality=@p2
                    AND bad.end_at>@p4 AND bad.start_at<@p5 AND (bad.correction_unresolved OR NOT bad.verified))
               ORDER BY l.last_seen DESC NULLS LAST,s.high_water DESC,s.end_at DESC,d.dimension LIMIT 1
              )
              SELECT i.slot_id,i.start_at,i.end_at,i.state,i.context_hash,c.tzdb,c.serialized_rules,
                0::bigint,0::bigint,0::bigint,0::bigint,0::bigint
              FROM chosen c JOIN engine_integration.history_intervals i ON i.parking_id=@p0
              JOIN engine_integration.history_contexts x USING(context_hash)
              WHERE i.quality=@p2 AND i.source_class=@p3 AND i.end_at>@p4 AND i.start_at<@p5
                AND (c.replay_run='' OR i.run_id=c.replay_run)
                AND (x.context->'policy'->>'configuration_revision')::int=@p1 AND x.context->>'tzdb'=c.tzdb
              UNION ALL
              SELECT s.slot_id,s.start_at,s.end_at,s.bucket_kind,'',c.tzdb,c.serialized_rules,
                free_us,occupied_us,unknown_us,stale_us,gap_us
              FROM chosen c JOIN engine_integration.history_summaries s USING(dimension)
              WHERE s.parking_id=@p0 AND s.quality=@p2 AND s.source_class=@p3 AND s.end_at>@p4 AND s.start_at<@p5
                AND s.verified AND NOT s.correction_unresolved AND s.algorithm=@p6
              ORDER BY 1,2 LIMIT 20001
              """,id,revision,mode,source,from,until,HistoryReducer.Algorithm);
            await using var r=await cmd.ExecuteReaderAsync(ct);
            int count=0;
            while(await r.ReadAsync(ct))
            {
                if(++count>20000)throw new ManagementProblem(422,"history_capacity");
                if(count==1){
                    zone=TimeZoneInfo.FromSerializedString(r.GetString(6));
                    context=context with{Tzdb=r.GetString(5),TimeZoneRules=r.GetString(6)};
                }
                var slot=r.GetString(0);var a=r.GetDateTime(1);var b=r.GetDateTime(2);var kind=r.GetString(3);
                if(r.GetString(4)==""){
                    var time=new Durations();
                    int column=7;
                    foreach(var state in new[]{"free","occupied","unknown","stale","gap"})time.Add(state,r.GetInt64(column++));
                    archive.Add(new(kind,slot,a,b,Local(a),time));
                }else {
                    var hash=r.GetString(4);
                    if(!contexts.TryGetValue(hash,out var segment))contexts[hash]=segment=context with{RunId=hash};
                    rows.Add(new(slot,a<from?from:a,b>until?until:b,kind,source,mode,segment,0,0));
                }
            }
        }
        var details=new List<PeriodRow>();
        foreach(var group in rows.GroupBy(x=>x.SlotId)){
            HistoryInterval? prev=null;
            foreach(var x in group.OrderBy(x=>x.StartAt)){
                if(prev!=null&&prev.EndAt==x.StartAt&&prev.State==x.State&&prev.Context.RunId==x.Context.RunId)
                    details[^1]=details[^1] with{End=x.EndAt};
                else details.Add(new(x.SlotId,x.StartAt,x.EndAt,x.State));
                prev=x;
            }
        }
        var buckets=HistoryReducer.Summaries(rows).Select(x=>new HistoryBucket(x.Key.BucketKind,x.Key.SlotId,x.Key.StartAt,x.Key.EndAt,Local(x.Key.StartAt),x.Value)).OrderBy(x=>x.Start).ToArray();
        return new(id,source,mode,zoneName,from,until,slots.ToArray(),details.ToArray(),buckets,archive.ToArray());
    }
}
