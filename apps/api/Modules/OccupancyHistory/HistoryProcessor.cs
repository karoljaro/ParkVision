using System.Security.Cryptography;
using System.Text.Json;
using Npgsql;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.EngineIntegration;

namespace ParkVision.Api.Modules.OccupancyHistory;

public sealed class HistoryQuotaException(string code):Exception(code);
public sealed class HistoryProcessor(IntegrationDatabase db, IntegrationClock clock,IConfiguration? configuration=null,ILogger<HistoryProcessor>? logger=null)
{
    public const int WindowMinutes=5;
    public const int MaxWindowFacts=10000;
    static string Json<T>(T value)=>JsonSerializer.Serialize(value,IntegrationJson.Options);
    sealed record Work(string ParkingId,DateTime WindowStart,long HighWater,long RequestedSequence,DateTime NextAt,DateTime HorizonAt,string InputHash,DateTime UpdatedAt=default,string Algorithm=HistoryReducer.Algorithm);
    public async Task EnsurePartitions(CancellationToken ct)
    {
        await using var tx=await db.Begin(ct);
        await tx.Execute("SELECT engine_integration.ensure_partition((clock_timestamp() AT TIME ZONE 'UTC')::date+1)",ct);await tx.Commit();
    }
    public async Task<bool> ProcessOne(CancellationToken ct)
    {
        string? selected=null;DateTime start=default;
        try{return await ProcessBatch((p,s)=>{selected=p;start=s;},ct);}
        catch(PostgresException e) when(e.SqlState=="40001"&&!ct.IsCancellationRequested){return true;}
        catch(Exception e) when(selected is not null&&!ct.IsCancellationRequested)
        {
            // Failure of one parking never pins the head of the global queue.
            // The failed batch transaction has disposed/rolled back before this update.
            var code=e is HistoryQuotaException or InvalidDataException?e.Message:e is PostgresException pg?pg.SqlState:e.GetType().Name;
            await using var tx=await db.Begin(ct);
            await tx.Execute("UPDATE engine_integration.history_dirty SET enqueued_at=clock_timestamp(),retry_after=clock_timestamp()+interval '10 seconds',attempts=attempts+1,last_error=@p2 WHERE parking_id=@p0 AND window_start=@p1",ct,selected,start,code[..Math.Min(code.Length,160)]);
            await tx.Commit();logger?.LogError("History batch pending for {Parking}: {Code}",selected,code);return true;
        }
    }
    async Task<bool> ProcessBatch(Action<string,DateTime> selected,CancellationToken ct)
    {
        await using var tx=await db.Begin(ct);await tx.Execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ",ct);
        if(await tx.Scalar("SELECT pg_try_advisory_xact_lock(421812,2)",ct) is not true)return false;
        var now=clock.Now;
        await tx.Execute("""
            INSERT INTO engine_integration.history_dirty(parking_id,window_start)
             SELECT t.parking_id,GREATEST(t.aggregate_until,date_bin('5 minutes',t.first_effective,'2000-01-01'::timestamptz)) FROM engine_integration.history_timelines t
             WHERE NOT EXISTS(SELECT 1 FROM engine_integration.history_seals s WHERE s.parking_id=t.parking_id AND s.timeline=t.timeline AND NOT s.processing_open AND t.dataset)
              AND ((t.dataset AND GREATEST(t.aggregate_until,date_bin('5 minutes',t.first_effective,'2000-01-01'::timestamptz))<t.last_effective)
               OR(NOT t.dataset AND t.first_effective<@p0 AND(t.aggregate_until IS NULL OR t.aggregate_until<date_bin('5 minutes',@p0::timestamptz,'2000-01-01'::timestamptz) OR t.aggregated_at<@p0::timestamptz-interval '10 seconds'))) ON CONFLICT DO NOTHING
            """,ct,now);
        string? parking=null;DateTime start=default;long requested=0;
        await using(var cmd=tx.Command("SELECT parking_id,window_start,requested_sequence FROM engine_integration.history_dirty WHERE retry_after<=clock_timestamp() ORDER BY GREATEST(enqueued_at,COALESCE((SELECT updated_at FROM engine_integration.history_work w WHERE w.parking_id=history_dirty.parking_id AND w.window_start=history_dirty.window_start),'-infinity')),parking_id,window_start LIMIT 1"))
        await using(var reader=await cmd.ExecuteReaderAsync(ct))if(await reader.ReadAsync(ct)){parking=reader.GetString(0);start=reader.GetDateTime(1);requested=reader.GetInt64(2);}
        if(parking is null)return false;selected(parking,start);
        var work=await tx.Json<Work>("SELECT row_to_json(w)::text FROM engine_integration.history_work w WHERE parking_id=@p0 AND window_start=@p1",ct,parking,start);
        if(work is null||work.Algorithm!=HistoryReducer.Algorithm)
        {
            var high=(long)(await tx.Scalar("SELECT history_sequence FROM engine_integration.authority WHERE parking_id=@p0",ct,parking))!;
            await tx.Execute("DELETE FROM engine_integration.history_work WHERE parking_id=@p0 AND window_start=@p1; INSERT INTO engine_integration.history_work(parking_id,window_start,high_water,requested_sequence,next_at,horizon_at,algorithm) VALUES(@p0,@p1,@p2,@p3,@p1,@p4,@p5)",ct,parking,start,high,requested,now,HistoryReducer.Algorithm);
            work=new(parking,start,high,requested,start,now,"");
        }
        var end=start.AddMinutes(WindowMinutes);var highWater=work.HighWater;
        if(work.NextAt>=end){await tx.Commit();return await PublishCompleted(parking,start,ct);}
        var seconds=Math.Clamp(configuration?.GetValue<int?>("History:BatchSeconds")??30,1,300);
        var maxFacts=Math.Clamp(configuration?.GetValue<int?>("History:BatchMaxFacts")??1000,1,MaxWindowFacts);
        var maxBytes=Math.Clamp(configuration?.GetValue<long?>("History:BatchMaxBytes")??64L*1024*1024,1024*1024,128L*1024*1024);
        var slice=await ReadBatch(tx,parking,work.NextAt,end,highWater,ct,false,TimeSpan.FromSeconds(seconds),maxFacts,maxBytes);
        var batchEnd=slice.End;var facts=slice.Facts;
        var horizon=batchEnd<work.HorizonAt?batchEnd:work.HorizonAt;
        var intervals=HistoryReducer.Reduce(facts,horizon).Where(i=>i.EndAt>work.NextAt&&i.StartAt<batchEnd)
            .Select(i=>i with{StartAt=i.StartAt>work.NextAt?i.StartAt:work.NextAt,EndAt=i.EndAt<batchEnd?i.EndAt:batchEnd}).ToArray();
        var sums=HistoryReducer.Summaries(intervals);var reference=HistoryOracle.Compute(facts,horizon,work.NextAt,batchEnd);
        if(sums.Count!=reference.Count||sums.Any(p=>!reference.TryGetValue(p.Key,out var value)||!p.Value.Same(value)))throw new InvalidDataException("history_independent_verification_failed");
        await HistoryMetadata.RegisterDimensions(tx,intervals.Select(i=>i.Context),ct);
        foreach(var context in intervals.Select(i=>i.Context).DistinctBy(HistoryIdentity.Context))
            await tx.Execute("INSERT INTO engine_integration.history_contexts(context_hash,context) VALUES(@p0,@p1::jsonb) ON CONFLICT DO NOTHING",ct,HistoryIdentity.Context(context),Json(context));
        var rows=intervals.Select(i=>new{i.SlotId,i.Context.RunId,i.StartAt,i.EndAt,i.State,i.SourceClass,i.Quality,ContextHash=HistoryIdentity.Context(i.Context),i.FirstSequence,i.LastSequence}).ToArray();
        var sumsRows=sums.Select(p=>new{key_hash=Convert.ToHexStringLower(SHA256.HashData(WireJson.Bytes(p.Key))),key_json=p.Key,free_us=p.Value.Free,occupied_us=p.Value.Occupied,unknown_us=p.Value.Unknown,stale_us=p.Value.Stale,gap_us=p.Value.Gap,coverage_us=p.Value.Coverage}).ToArray();
        var inputHash=WireJson.Hash(System.Text.Encoding.UTF8.GetBytes(work.InputHash+"/"+work.NextAt.ToString("O")+"/"+HistoryIdentity.Fingerprint(facts)));
        await tx.Execute("""
            INSERT INTO engine_integration.history_stage_intervals(parking_id,window_start,slot_id,run_id,start_at,end_at,state,source_class,quality,context_hash,first_sequence,last_sequence)
             SELECT @p0,@p1,i.slot_id,i.run_id,i.start_at,i.end_at,i.state,i.source_class,i.quality,i.context_hash,i.first_sequence,i.last_sequence FROM jsonb_to_recordset(@p2::jsonb) i(slot_id text,run_id text,start_at timestamptz,end_at timestamptz,state text,source_class text,quality text,context_hash text,first_sequence bigint,last_sequence bigint);
            INSERT INTO engine_integration.history_stage_contributions(parking_id,window_start,slice_start,key_hash,key_json,free_us,occupied_us,unknown_us,stale_us,gap_us,coverage_us)
             SELECT @p0,@p1,@p3,c.key_hash,c.key_json,c.free_us,c.occupied_us,c.unknown_us,c.stale_us,c.gap_us,c.coverage_us FROM jsonb_to_recordset(@p4::jsonb)c(key_hash text,key_json jsonb,free_us bigint,occupied_us bigint,unknown_us bigint,stale_us bigint,gap_us bigint,coverage_us bigint);
            UPDATE engine_integration.history_work SET next_at=@p5,input_hash=@p6,updated_at=clock_timestamp() WHERE parking_id=@p0 AND window_start=@p1
            """,ct,parking,start,Json(rows),work.NextAt,Json(sumsRows),batchEnd,inputHash);
        await tx.Commit();
        return batchEnd<end||await PublishCompleted(parking,start,ct);
    }
    async Task<bool> PublishCompleted(string parking,DateTime start,CancellationToken ct)
    {
        // Source reads use repeatable snapshots. Promotion touches the ingest-owned
        // dirty/timeline rows under READ COMMITTED, so continuous ingest cannot
        // repeatedly abort a completed immutable staged generation.
        await using var tx=await db.Begin(ct);
        if(await tx.Scalar("SELECT pg_try_advisory_xact_lock(421812,2)",ct) is not true)return true;
        var work=await tx.Json<Work>("SELECT row_to_json(w)::text FROM engine_integration.history_work w WHERE parking_id=@p0 AND window_start=@p1",ct,parking,start);
        var end=start.AddMinutes(WindowMinutes);
        if(work is null||work.NextAt<end||work.Algorithm!=HistoryReducer.Algorithm)return true;
        var highWater=work.HighWater;var inputHash=work.InputHash;
        // Only a complete staged generation replaces the visible five-minute result.
        DateTime? physicalCursor=await tx.Scalar("SELECT EXISTS(SELECT 1 FROM engine_integration.history_stage_intervals WHERE parking_id=@p0 AND window_start=@p1 AND source_class IN ('live','unassigned'))",ct,parking,start) is true?(work.HorizonAt>=end?end:start):null;
        var affected=new HashSet<string>(StringComparer.Ordinal);
        await using(var cmd=tx.Command("SELECT DISTINCT key_hash FROM engine_integration.history_stage_contributions WHERE parking_id=@p0 AND window_start=@p1",parking,start))
        await using(var reader=await cmd.ExecuteReaderAsync(ct))while(await reader.ReadAsync(ct))affected.Add(reader.GetString(0));
        await using (var cmd = tx.Command("SELECT c.key_hash FROM engine_integration.history_contributions c JOIN engine_integration.history_dimensions d ON d.parking_id=c.parking_id AND d.dimension=c.key_json->>'dimension' WHERE c.parking_id=@p0 AND c.window_start=@p1 AND NOT EXISTS(SELECT 1 FROM engine_integration.history_seals s WHERE s.parking_id=c.parking_id AND s.timeline=CASE WHEN d.replay_run<>'' THEN d.replay_run ELSE 'host_utc' END AND NOT s.processing_open AND (d.replay_run<>'' OR @p2<=s.before_at))", parking, start,end))
        await using (var reader = await cmd.ExecuteReaderAsync(ct)) while (await reader.ReadAsync(ct)) affected.Add(reader.GetString(0));
        await tx.Execute("""
            DELETE FROM engine_integration.history_intervals i WHERE parking_id=@p0 AND window_start=@p1 AND NOT EXISTS(
             SELECT 1 FROM engine_integration.history_seals s WHERE s.parking_id=i.parking_id AND s.timeline=CASE WHEN i.source_class NOT IN ('live','unassigned') THEN i.run_id ELSE 'host_utc' END AND NOT s.processing_open AND (i.source_class NOT IN ('live','unassigned') OR @p6<=s.before_at));
            INSERT INTO engine_integration.history_intervals(parking_id,window_start,slot_id,run_id,start_at,end_at,state,source_class,quality,context_hash,first_sequence,last_sequence)
             SELECT @p0,@p1,i.slot_id,i.run_id,i.start_at,i.end_at,i.state,i.source_class,i.quality,i.context_hash,i.first_sequence,i.last_sequence
             FROM (
              SELECT slot_id,run_id,min(start_at) start_at,max(end_at) end_at,state,source_class,quality,context_hash,
               (array_agg(first_sequence ORDER BY start_at))[1] first_sequence,(array_agg(last_sequence ORDER BY end_at DESC))[1] last_sequence
              FROM (SELECT x.*,sum(boundary) OVER(PARTITION BY slot_id,quality,run_id ORDER BY start_at) segment FROM (
               SELECT i.*,CASE WHEN state NOT IN ('gap','stale') AND lag(end_at) OVER w=start_at AND lag(state) OVER w=state AND lag(context_hash) OVER w=context_hash THEN 0 ELSE 1 END boundary
               FROM engine_integration.history_stage_intervals i WHERE parking_id=@p0 AND window_start=@p1 WINDOW w AS(PARTITION BY slot_id,quality,run_id ORDER BY start_at))x)y
              GROUP BY slot_id,run_id,state,source_class,quality,context_hash,segment)i;
            DELETE FROM engine_integration.history_contributions c USING engine_integration.history_dimensions d WHERE c.parking_id=@p0 AND c.window_start=@p1 AND d.parking_id=c.parking_id AND d.dimension=c.key_json->>'dimension' AND NOT EXISTS(
             SELECT 1 FROM engine_integration.history_seals s WHERE s.parking_id=c.parking_id AND s.timeline=CASE WHEN d.replay_run<>'' THEN d.replay_run ELSE 'host_utc' END AND NOT s.processing_open AND (d.replay_run<>'' OR @p6<=s.before_at));
            INSERT INTO engine_integration.history_contributions(parking_id,window_start,key_hash,key_json,free_us,occupied_us,unknown_us,stale_us,gap_us,coverage_us,high_water,input_hash,algorithm)
             SELECT @p0,@p1,c.key_hash,c.key_json,sum(c.free_us),sum(c.occupied_us),sum(c.unknown_us),sum(c.stale_us),sum(c.gap_us),sum(c.coverage_us),@p3,@p4,@p7
             FROM engine_integration.history_stage_contributions c WHERE c.parking_id=@p0 AND c.window_start=@p1 GROUP BY c.key_hash,c.key_json
            """, ct, parking, start, "", highWater, inputHash, "",end,HistoryReducer.Algorithm);
        await tx.Execute("""
            DELETE FROM engine_integration.history_summaries s WHERE s.parking_id=@p0 AND s.key_hash=ANY(@p1)
             AND NOT EXISTS(SELECT 1 FROM engine_integration.history_contributions c WHERE c.parking_id=s.parking_id AND c.key_hash=s.key_hash);
            INSERT INTO engine_integration.history_summaries(parking_id,slot_id,bucket_kind,start_at,end_at,dimension,source_class,quality,key_hash,
             free_us,occupied_us,unknown_us,stale_us,gap_us,coverage_us,configured_us,revision,high_water,input_hash,algorithm,timezone,tzdb,verified)
             SELECT @p0,key_json->>'slot_id',key_json->>'bucket_kind',(key_json->>'start_at')::timestamptz,(key_json->>'end_at')::timestamptz,key_json->>'dimension',key_json->>'source_class',key_json->>'quality',key_hash,
              sum(free_us),sum(occupied_us),sum(unknown_us),sum(stale_us),sum(gap_us),sum(coverage_us),sum(free_us+occupied_us+unknown_us+stale_us+gap_us),1,max(high_water),
              encode(sha256(convert_to(string_agg(input_hash,',' ORDER BY window_start),'UTF8')),'hex'),@p2,key_json->>'time_zone',key_json->>'tzdb',bool_and(algorithm=@p2) AND NOT EXISTS(SELECT 1 FROM engine_integration.history_final_totals f WHERE f.parking_id=@p0 AND f.key_hash=history_contributions.key_hash AND f.algorithm<>@p2)
             FROM engine_integration.history_contributions WHERE parking_id=@p0 AND key_hash=ANY(@p1) GROUP BY key_json,key_hash
             ON CONFLICT(parking_id,slot_id,bucket_kind,start_at,dimension,source_class,quality) DO UPDATE SET
              end_at=EXCLUDED.end_at,free_us=EXCLUDED.free_us,occupied_us=EXCLUDED.occupied_us,unknown_us=EXCLUDED.unknown_us,stale_us=EXCLUDED.stale_us,gap_us=EXCLUDED.gap_us,coverage_us=EXCLUDED.coverage_us,
              configured_us=EXCLUDED.configured_us,revision=engine_integration.history_summaries.revision+1,high_water=EXCLUDED.high_water,input_hash=EXCLUDED.input_hash,algorithm=EXCLUDED.algorithm,verified=EXCLUDED.verified;
            INSERT INTO engine_integration.history_verifications(parking_id,high_water,input_hash,algorithm) VALUES(@p0,@p3,@p4,@p2) ON CONFLICT(parking_id,high_water) DO UPDATE SET input_hash=EXCLUDED.input_hash,algorithm=EXCLUDED.algorithm,verified_at=clock_timestamp();
            UPDATE engine_integration.history_timelines SET aggregate_until=GREATEST(aggregate_until,CASE WHEN (NOT dataset AND @p7::timestamptz<=@p8::timestamptz) OR dataset THEN @p7::timestamptz ELSE @p6::timestamptz END),aggregated_at=clock_timestamp()
             WHERE parking_id=@p0 AND first_effective<@p7 AND (NOT dataset OR last_effective>=@p6) AND @p6<=COALESCE(aggregate_until,date_bin('5 minutes',first_effective,'2000-01-01'::timestamptz));
            UPDATE engine_integration.history_checkpoint SET sequence=GREATEST(sequence,@p3),processed_until=GREATEST(processed_until,@p5),updated_at=clock_timestamp() WHERE parking_id=@p0;
            DELETE FROM engine_integration.history_dirty WHERE parking_id=@p0 AND window_start=@p6 AND requested_sequence<=@p9; DELETE FROM engine_integration.history_work WHERE parking_id=@p0 AND window_start=@p6
            """, ct, parking, affected.ToArray(), HistoryReducer.Algorithm, highWater, inputHash, physicalCursor, start,end,work.HorizonAt,work.RequestedSequence);
        ct.ThrowIfCancellationRequested();await tx.Commit();return true;
    }
    public static async Task<(List<HistoryFact> Facts,DateTime End)> ReadBatch(IntegrationTransaction tx,string parking,DateTime start,DateTime end,long high,CancellationToken ct,bool ignoreSeals=false,TimeSpan? span=null,int maxFacts=1000,long maxBytes=64L*1024*1024)
    {
        var ticks=Math.Min((span??TimeSpan.FromSeconds(30)).Ticks,end.Ticks-start.Ticks);
        while(true)
        {
            try{return(await ReadWindow(tx,parking,start,start.AddTicks(ticks),high,ct,ignoreSeals,maxFacts,maxBytes),start.AddTicks(ticks));}
            catch(HistoryQuotaException) when(ticks>10){ticks=Math.Max(10,ticks/20*10);}
        }
    }
    public static async Task<List<HistoryFact>> ReadWindow(IntegrationTransaction tx, string parking, DateTime start, DateTime end, long highWater, CancellationToken ct, bool ignoreSeals=false,int maxFacts=MaxWindowFacts,long maxBytes=128L*1024*1024)
    {
        var result = new List<HistoryFact>();
        await using var cmd = tx.Command("""
            WITH timelines AS MATERIALIZED(
             SELECT timeline FROM engine_integration.history_timelines WHERE parking_id=@p0 AND first_effective<=@p2
              AND (NOT dataset OR NOT closed OR last_effective>=@p1)
              AND (@p4 OR NOT EXISTS(SELECT 1 FROM engine_integration.history_seals s WHERE s.parking_id=engine_integration.history_timelines.parking_id AND s.timeline=engine_integration.history_timelines.timeline AND NOT s.processing_open AND (dataset OR @p2<=s.before_at)))),
            raw_candidates AS (
             SELECT f.sequence,f.recorded_at,f.effective_at,f.kind,f.context,f.rows,f.timeline,f.is_terminal FROM engine_integration.history_facts f
              WHERE f.parking_id=@p0 AND f.sequence<=@p3 AND f.correction_of IS NULL AND NOT f.reconstruction_limited AND f.timeline IN(SELECT timeline FROM timelines) AND f.effective_at BETWEEN @p1 AND @p2
             UNION SELECT f.sequence,f.recorded_at,f.effective_at,f.kind,f.context,f.rows,f.timeline,f.is_terminal FROM timelines t
              CROSS JOIN LATERAL(SELECT * FROM engine_integration.history_facts WHERE parking_id=@p0 AND timeline=t.timeline AND sequence<=@p3 AND correction_of IS NULL AND NOT reconstruction_limited AND effective_at=(SELECT max(b.effective_at) FROM engine_integration.history_facts b WHERE b.parking_id=@p0 AND b.timeline=t.timeline AND b.sequence<=@p3 AND b.correction_of IS NULL AND NOT b.reconstruction_limited AND b.effective_at<@p1)) f
             UNION SELECT f.sequence,f.recorded_at,f.effective_at,f.kind,f.context,f.rows,f.timeline,f.is_terminal FROM timelines t
              CROSS JOIN LATERAL(SELECT * FROM engine_integration.history_facts WHERE parking_id=@p0 AND timeline=t.timeline AND sequence<=@p3 AND correction_of IS NULL AND NOT reconstruction_limited AND effective_at=(SELECT min(b.effective_at) FROM engine_integration.history_facts b WHERE b.parking_id=@p0 AND b.timeline=t.timeline AND b.sequence<=@p3 AND b.correction_of IS NULL AND NOT b.reconstruction_limited AND b.effective_at>@p2)) f
             UNION SELECT f.sequence,f.recorded_at,f.effective_at,f.kind,f.context,f.rows,f.timeline,f.is_terminal FROM engine_integration.history_facts f WHERE f.parking_id=@p0 AND f.sequence<=@p3 AND f.timeline IN(SELECT timeline FROM timelines) AND f.is_terminal AND f.effective_at BETWEEN @p1::timestamptz-interval '1 second' AND @p2::timestamptz+interval '1 second'
             UNION SELECT f.sequence,f.recorded_at,f.effective_at,f.kind,f.context,f.rows,f.timeline,f.is_terminal FROM engine_integration.history_facts f WHERE f.parking_id=@p0 AND f.timeline IN(SELECT timeline FROM timelines) AND f.sequence IN(
              SELECT correction_of FROM engine_integration.history_facts WHERE parking_id=@p0 AND sequence<=@p3 AND correction_of IS NOT NULL AND NOT reconstruction_limited)
             UNION SELECT s.sequence,s.recorded_at,s.effective_at,s.kind,s.context,s.rows,s.timeline,s.is_terminal FROM engine_integration.history_seeds s WHERE s.parking_id=@p0 AND s.sequence<=@p3 AND s.timeline IN(SELECT timeline FROM timelines)
              AND NOT EXISTS(SELECT 1 FROM engine_integration.history_facts f WHERE f.parking_id=s.parking_id AND f.sequence=s.sequence)),
            owners AS MATERIALIZED(SELECT DISTINCT context->>'session_id' session_id,context->>'installation_epoch' epoch,context->>'generation' generation,context->>'agent_id' agent_id,context->>'run_id' run_id FROM raw_candidates),
            candidates AS (
             SELECT * FROM raw_candidates
             UNION SELECT f.sequence,f.recorded_at,f.effective_at,f.kind,f.context,f.rows,f.timeline,f.is_terminal FROM owners o
              JOIN engine_integration.history_facts f ON f.parking_id=@p0 AND f.context->>'session_id'=o.session_id AND f.context->>'installation_epoch'=o.epoch AND f.context->>'generation'=o.generation AND f.context->>'agent_id'=o.agent_id AND f.context->>'run_id'=o.run_id
              WHERE f.is_terminal AND f.correction_of IS NULL AND NOT f.reconstruction_limited AND f.sequence<=@p3),
            base AS MATERIALIZED(
             SELECT b.sequence,COALESCE(c.recorded_at,b.recorded_at) recorded_at,COALESCE(c.effective_at,b.effective_at) effective_at,
              COALESCE(c.kind,b.kind) kind,COALESCE(c.context,b.context) context,COALESCE(c.rows,b.rows) rows,b.timeline,b.is_terminal
             FROM candidates b LEFT JOIN LATERAL(SELECT * FROM engine_integration.history_facts c WHERE c.parking_id=@p0 AND c.correction_of=b.sequence AND c.sequence<=@p3 AND NOT reconstruction_limited ORDER BY c.sequence DESC LIMIT 1) c ON true),
            edges AS MATERIALIZED(SELECT timeline,max(effective_at) FILTER(WHERE effective_at<@p1) before_at,min(effective_at) FILTER(WHERE effective_at>@p2) after_at FROM base GROUP BY timeline),
            selected AS (
             SELECT * FROM base WHERE effective_at BETWEEN @p1 AND @p2 OR is_terminal
             UNION SELECT b.* FROM base b JOIN edges e ON e.timeline=b.timeline AND (b.effective_at=e.before_at OR b.effective_at=e.after_at))
            , collapsed AS (
             (SELECT DISTINCT ON(timeline,effective_at,context->>'installation_epoch',context->>'agent_id',context->>'generation',context->>'session_id',context->>'run_id',(kind='history_gap')) * FROM selected WHERE NOT is_terminal
              ORDER BY timeline,effective_at,context->>'installation_epoch',context->>'agent_id',context->>'generation',context->>'session_id',context->>'run_id',(kind='history_gap'),sequence DESC)
             UNION SELECT * FROM selected WHERE is_terminal)
            SELECT sequence,recorded_at,effective_at,kind,context::text,rows::text,sequence,is_terminal FROM collapsed ORDER BY effective_at,sequence LIMIT @p5
            """, parking, start, end, highWater,ignoreSeals,maxFacts+2);
        long bytes=0;var contexts=new Dictionary<string,HistoryContext>(StringComparer.Ordinal);
        await using (var r = await cmd.ExecuteReaderAsync(ct))
        while (await r.ReadAsync(ct))
        {
            if(result.Count>=maxFacts)throw new HistoryQuotaException("history_batch_fact_quota_exceeded");
            var context=r.GetString(4);var rows=r.GetString(5);
            bytes+=System.Text.Encoding.UTF8.GetByteCount(context)+System.Text.Encoding.UTF8.GetByteCount(rows);
            if(bytes>maxBytes)throw new HistoryQuotaException("history_batch_byte_quota_exceeded");
            if(!contexts.TryGetValue(context,out var parsed))contexts[context]=parsed=JsonSerializer.Deserialize<HistoryContext>(context,IntegrationJson.Options)!;
            result.Add(new(r.GetInt64(6),r.GetDateTime(1),r.GetDateTime(2),r.GetString(3),parsed,JsonSerializer.Deserialize<SlotEvidence[]>(rows,IntegrationJson.Options)!,IsTerminal:r.GetBoolean(7)));
        }
        await HistoryMetadata.AttachTimeZones(tx,result,ct);
        return result;
    }
}

public sealed class HistoryWorker(HistoryProcessor processor, HistoryRetention retention, IConfiguration config, ILogger<HistoryWorker> logger, Operations.OperationalState state) : BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromSeconds(config.GetValue<int?>("History:IntervalSeconds") ?? 10));
        while (await timer.WaitForNextTickAsync(stoppingToken))
        {
            try
            {
                await processor.EnsurePartitions(stoppingToken);
                for (int n = 0; n < 4; n++) if (!await processor.ProcessOne(stoppingToken)) break;
                if (config.GetValue<bool>("History:CleanupEnabled")) await retention.CleanupOne(stoppingToken);
                state.Success("history");
            }
            catch (PostgresException e) when(e.SqlState=="40001"&&!stoppingToken.IsCancellationRequested){ logger.LogDebug("Occupancy history snapshot changed; retrying next pass"); }
            catch (Exception e) when (!stoppingToken.IsCancellationRequested) { state.Failure("history"); logger.LogError("Occupancy history pending: {Code}", e is InvalidDataException ? e.Message : e is PostgresException pg?pg.SqlState:e.GetType().Name); }
        }
    }
}
