using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Npgsql;
using ParkVision.Api.Modules.EngineIntegration;

namespace ParkVision.Api.Modules.OccupancyHistory;

// All deletion is gated by a reproducible restore proof. The ingest role has no DDL
// or history-fact DELETE privilege; maintenance uses a separately provisioned connection.
public sealed partial class HistoryRetention(IConfiguration configuration)
{
    public DateTime Cutoff(DateTime now)
    {
        int detail = configuration.GetValue<int?>("History:DetailHours") ?? 72;
        int grace = configuration.GetValue<int?>("History:LateGraceHours") ?? 24;
        if (detail < 48 || detail > 24 * 365 || grace < 0 || grace > 24 * 30) throw new InvalidDataException("history_retention_profile");
        // UTC-day partition boundaries. Civil-day contributions are kept until their own end.
        return now.AddHours(-detail - grace).Date;
    }
    async Task<IntegrationTransaction> Open(string name, CancellationToken ct)
    {
        var cs = configuration.GetConnectionString(name) ?? throw new InvalidOperationException($"Set ConnectionStrings__{name} for this operation.");
        var c = new NpgsqlConnection(cs); await c.OpenAsync(ct); var raw = await c.BeginTransactionAsync(ct);
        var tx = new IntegrationTransaction(c, raw); await tx.Execute("SET LOCAL synchronous_commit=on; SET LOCAL TIME ZONE 'UTC'; SET LOCAL lock_timeout='5s'", ct); return tx;
    }
    public async Task VerifyRestore(string backupId, CancellationToken ct)
    {
        if (backupId.Length is < 1 or > 160) throw new InvalidDataException("backup_id");
        await using var source = await Open("HistoryMaintenance", ct); await using var restored = await Open("HistoryRestore", ct);
        await restored.Execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY", ct);
        await source.Execute("SELECT pg_advisory_xact_lock(421812,2)", ct);
        const string identity = "SELECT system_identifier::text || '/' || (SELECT oid::text FROM pg_database WHERE datname=current_database()) FROM pg_control_system()";
        if (Equals(await source.Scalar(identity, ct), await restored.Scalar(identity, ct))) throw new InvalidDataException("restore_must_be_a_distinct_database");
        var cutoff = Cutoff(DateTime.UtcNow); var readThrough=cutoff.AddDays(2); var partitions = await Partitions(source, "open", cutoff, ct);
        var proofs = new List<(DateTime Day, string Hash, long Count, string Summary,string Runs)>();
        foreach (var (day, relation) in partitions)
        {
            var input = await Digest(source, $"SELECT row_to_json(f)::text FROM engine_integration.{relation} f ORDER BY parking_id,sequence", ct);
            var copy = await Digest(restored, $"SELECT row_to_json(f)::text FROM engine_integration.{relation} f ORDER BY parking_id,sequence", ct);
            if (input != copy) throw new InvalidDataException("restored_partition_mismatch");
            var parkings = await ParkingIds(source, relation, ct);
            var runs=await ReplayRuns(source,relation,ct);
            if(await ActiveReplay(source,runs,ct))throw new InvalidDataException("replay_run_not_closed");
            await VerifyWindows(restored,source,parkings,readThrough,ct,runs);
            await VerifySummaries(source,parkings,readThrough,runs,ct);
            await VerifySummaries(restored,parkings,readThrough,runs,ct);
            var summary=await SummaryDigest(source,parkings,readThrough,runs,ct);
            var restoredSummary=await SummaryDigest(restored,parkings,readThrough,runs,ct);
            if (summary != restoredSummary) throw new InvalidDataException("restored_aggregate_manifest_mismatch");
            proofs.Add((day,input.Hash,input.Count,summary.Hash,runs));
        }
        if (proofs.Count == 0) throw new InvalidDataException("no_retention_candidate_to_verify");
        var manifest = Convert.ToHexStringLower(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(proofs.Select(p => new { p.Day,p.Hash,p.Count,p.Summary,p.Runs }), IntegrationJson.Options)));
        await source.Execute("INSERT INTO engine_integration.restore_verifications(backup_id,manifest_hash,restored_at) VALUES(@p0,@p1,clock_timestamp()) ON CONFLICT(backup_id) DO NOTHING", ct, backupId, manifest);
        foreach (var p in proofs) await source.Execute("INSERT INTO engine_integration.restore_partitions(backup_id,day,input_hash,input_count,summary_hash,verified_before,cleanup_before,scope_runs,verification_version) VALUES(@p0,@p1,@p2,@p3,@p4,@p5,@p6,@p7::jsonb,2) ON CONFLICT(backup_id,day) DO UPDATE SET input_hash=EXCLUDED.input_hash,input_count=EXCLUDED.input_count,summary_hash=EXCLUDED.summary_hash,verified_before=EXCLUDED.verified_before,cleanup_before=EXCLUDED.cleanup_before,scope_runs=EXCLUDED.scope_runs,verification_version=2,verified_at=clock_timestamp()", ct, backupId, DateOnly.FromDateTime(p.Day), p.Hash,p.Count,p.Summary,readThrough,cutoff,p.Runs);
        await source.Commit();
    }
    public async Task<bool> CleanupOne(CancellationToken ct)
    {
        await using var tx = await Open("HistoryMaintenance", ct);
        if (await tx.Scalar("SELECT pg_try_advisory_xact_lock(421812,2)", ct) is not true) return false;
        var cutoff = Cutoff(DateTime.UtcNow);
        DateTime day = default; string? relation = null, state = null;
        await using (var cmd = tx.Command("SELECT day,relation_name,state FROM engine_integration.history_partitions WHERE day<@p0 AND state<>'dropped' ORDER BY CASE state WHEN 'detached' THEN 0 WHEN 'sealed' THEN 1 ELSE 2 END,day LIMIT 1 FOR UPDATE",DateOnly.FromDateTime(cutoff)))
        await using (var r = await cmd.ExecuteReaderAsync(ct)) if (await r.ReadAsync(ct)) { day=r.GetDateTime(0);relation=r.GetString(1);state=r.GetString(2); }
        if (relation is null) return false; ValidateRelation(relation);
        var parkings = await ParkingIds(tx,relation,ct);
        // Ingest/administration own these same authority rows. A late correction
        // cannot race the final dirty/checkpoint checks and sealing.
        await tx.Execute("SELECT parking_id FROM engine_integration.authority WHERE parking_id=ANY(@p0) ORDER BY parking_id FOR UPDATE",ct,(object)parkings);
        var runs=await ReplayRuns(tx,relation,ct);
        if(await ActiveReplay(tx,runs,ct))return false;
        if(await tx.Scalar($"SELECT EXISTS(SELECT 1 FROM engine_integration.{relation} f LEFT JOIN engine_integration.history_checkpoint c USING(parking_id) WHERE c.sequence IS NULL OR c.sequence<f.sequence OR (f.timeline='host_utc' AND f.effective_at>=@p0))",ct,cutoff) is true)return false;
        if(await tx.Scalar($"SELECT EXISTS(SELECT 1 FROM engine_integration.{relation} f WHERE NOT EXISTS(SELECT 1 FROM public.map_revisions m WHERE m.\"Id\"=f.context->'policy'->>'map_id' AND m.\"Revision\"=(f.context->'policy'->>'map_revision')::int AND m.\"SourceSha256\"=f.context->'policy'->>'map_sha256'))",ct) is true)throw new InvalidDataException("history_pin_integrity");
        var digest=await Digest(tx,$"SELECT row_to_json(f)::text FROM engine_integration.{relation} f ORDER BY parking_id,sequence",ct);
        string? backup=null;DateTime proofBefore=default;DateTime deletionBefore=default;string? summaryHash=null;
        await using(var cmd=tx.Command("SELECT backup_id,summary_hash,verified_before,cleanup_before,scope_runs::text FROM engine_integration.restore_partitions WHERE day=@p0 AND input_hash=@p1 AND input_count=@p2 AND cleanup_before<=@p3 AND day<cleanup_before AND verification_version=2 ORDER BY verified_at DESC LIMIT 1",DateOnly.FromDateTime(day),digest.Hash,digest.Count,cutoff))
        await using(var r=await cmd.ExecuteReaderAsync(ct))if(await r.ReadAsync(ct)){backup=r.GetString(0);summaryHash=r.GetString(1);proofBefore=r.GetDateTime(2);deletionBefore=r.GetDateTime(3);runs=r.GetString(4);}
        if(backup is null||await DirtyScope(tx,parkings,proofBefore,runs,ct))return false;
        if(await tx.Scalar("SELECT EXISTS(SELECT 1 FROM engine_integration.history_work w WHERE parking_id=ANY(@p0) AND (window_start<@p1 OR EXISTS(SELECT 1 FROM engine_integration.history_timelines t JOIN jsonb_array_elements(@p2::jsonb) r ON r->>'parking_id'=t.parking_id AND r->>'run_id'=t.timeline WHERE t.parking_id=w.parking_id AND t.first_effective<w.window_start+interval '5 minutes' AND t.last_effective>=w.window_start)))",ct,parkings,proofBefore,runs) is true)return false;
        await VerifySummaries(tx,parkings,proofBefore,runs,ct);
        if((await SummaryDigest(tx,parkings,proofBefore,runs,ct)).Hash!=summaryHash)return false;
        if(await tx.Scalar(ScopedSummaries("SELECT EXISTS(SELECT 1 FROM engine_integration.history_summaries s JOIN engine_integration.history_dimensions d USING(parking_id,dimension) WHERE ")+" AND (NOT s.verified OR s.correction_unresolved))",ct,parkings,proofBefore,runs) is true)return false;
        // VerifyRestore independently reproduced the entire referenced scope before
        // any detach. Raw partition hashes and permanent-summary hashes revalidate
        // that proof across crash recovery and across multiple source partitions.
        if(state=="open")
        {
            // Preserve a bounded frontier before deleting any source partition.
            foreach(var parking in parkings)
            {
                var high=(long)(await tx.Scalar("SELECT history_sequence FROM engine_integration.authority WHERE parking_id=@p0",ct,parking))!;
                var seeds=HistoryReducer.Timelines(await HistoryProcessor.ReadWindow(tx,parking,deletionBefore,deletionBefore,high,ct)).SelectMany(g=>g.Where(f=>(f.Context.SourceClass is "live" or "unassigned")&&f.EffectiveAt<deletionBefore).TakeLast(1));
                foreach(var f in seeds)
                {
                    await tx.Execute("""
                        INSERT INTO engine_integration.history_seeds(parking_id,timeline,sequence,recorded_at,effective_at,kind,context,rows,is_terminal)
                         VALUES(@p0,@p1,@p2,@p3,@p4,@p5,@p6::jsonb,@p7::jsonb,@p9) ON CONFLICT(parking_id,timeline) DO UPDATE SET sequence=EXCLUDED.sequence,recorded_at=EXCLUDED.recorded_at,effective_at=EXCLUDED.effective_at,kind=EXCLUDED.kind,context=EXCLUDED.context,rows=EXCLUDED.rows,is_terminal=EXCLUDED.is_terminal;
                        INSERT INTO engine_integration.history_seals(parking_id,timeline,before_at) VALUES(@p0,@p1,@p8) ON CONFLICT(parking_id,timeline) DO UPDATE SET before_at=GREATEST(engine_integration.history_seals.before_at,EXCLUDED.before_at),processing_open=false
                        """,ct,parking,Timeline(f.Context),f.Sequence,f.RecordedAt,f.EffectiveAt,f.Kind,JsonSerializer.Serialize(f.Context,IntegrationJson.Options),JsonSerializer.Serialize(f.Rows,IntegrationJson.Options),deletionBefore,f.IsTerminal);
                }
            }
            await PreserveReplaySeeds(tx,runs,ct);
            await tx.Execute("UPDATE engine_integration.history_partitions SET state='sealed',verified_hash=@p1,verified_count=@p2,backup_id=@p3,verified_at=clock_timestamp() WHERE day=@p0",ct,DateOnly.FromDateTime(day),digest.Hash,digest.Count,backup);
        }
        else if(state=="sealed")
        {
            await tx.Execute($"ALTER TABLE engine_integration.history_facts DETACH PARTITION engine_integration.{relation}",ct);
            await tx.Execute("UPDATE engine_integration.history_partitions SET state='detached' WHERE day=@p0",ct,DateOnly.FromDateTime(day));
        }
        else if(state=="detached")
        {
            // The verification above reads the still-present detached table; a
            // crash here resumes from the durable manifest on the next pass.
            await ArchiveTotals(tx,parkings,deletionBefore,runs,ct);
            await tx.Execute($"DROP TABLE engine_integration.{relation}",ct);
            await tx.Execute("""
                DELETE FROM engine_integration.history_intervals i WHERE parking_id=ANY(@p0) AND
                 ((i.source_class IN ('live','unassigned') AND end_at<=@p1) OR EXISTS(SELECT 1 FROM jsonb_array_elements(@p3::jsonb) r WHERE r->>'parking_id'=i.parking_id AND r->>'run_id'=i.run_id));
                DELETE FROM engine_integration.history_contributions c USING engine_integration.history_dimensions d
                 WHERE c.parking_id=d.parking_id AND c.key_json->>'dimension'=d.dimension AND c.parking_id=ANY(@p0) AND
                 ((d.replay_run='' AND (c.key_json->>'end_at')::timestamptz<=@p1) OR EXISTS(SELECT 1 FROM jsonb_array_elements(@p3::jsonb) r WHERE r->>'parking_id'=d.parking_id AND r->>'run_id'=d.replay_run));
                UPDATE engine_integration.inbox i SET envelope_wire=NULL WHERE i.parking_id=ANY(@p0) AND i.recorded_at<@p1
                 AND NOT EXISTS(SELECT 1 FROM engine_integration.authority a WHERE a.parking_id=i.parking_id AND a.epoch=i.epoch AND a.generation=i.generation AND a.status<>'fenced');
                UPDATE engine_integration.history_partitions SET state='dropped' WHERE day=@p2
                """,ct,parkings,deletionBefore,DateOnly.FromDateTime(day),runs);
        }
        await tx.Commit(); return true;
    }
    public static string Timeline(HistoryContext context)=>context.SourceClass is not("live" or "unassigned")?context.RunId:"host_utc";
    public static async Task VerifyWindows(IntegrationTransaction source, IntegrationTransaction output, string[] parkings,DateTime before,CancellationToken ct,string runs="[]",bool ignoreSeals=false)
    {
        var scopes=JsonSerializer.Deserialize<ReplayScope[]>(runs,IntegrationJson.Options)!.Select(r=>(r.ParkingId,r.RunId)).ToHashSet();
        // Enumerate required windows from source timelines as well as output. Missing
        // contributions must fail reproduction, including an entirely absent bucket.
        var windows=new HashSet<(string Parking,DateTime Start)>();
        await using(var cmd=source.Command("""
            SELECT t.parking_id,w FROM engine_integration.history_timelines t
             LEFT JOIN engine_integration.history_seals s ON s.parking_id=t.parking_id AND s.timeline=t.timeline
             CROSS JOIN LATERAL generate_series(date_bin('5 minutes',t.first_effective,'2000-01-01'::timestamptz),
              date_bin('5 minutes',CASE WHEN t.dataset THEN t.last_effective ELSE @p1::timestamptz-interval '1 microsecond' END,'2000-01-01'::timestamptz),interval '5 minutes') w
             WHERE t.parking_id=ANY(@p0) AND (NOT t.dataset OR EXISTS(SELECT 1 FROM jsonb_array_elements(@p2::jsonb) r WHERE r->>'parking_id'=t.parking_id AND r->>'run_id'=t.timeline))
              AND (@p3 OR s.timeline IS NULL OR s.processing_open OR (NOT t.dataset AND w+interval '5 minutes'>s.before_at))
            UNION SELECT c.parking_id,c.window_start FROM engine_integration.history_contributions c JOIN engine_integration.history_dimensions d ON d.parking_id=c.parking_id AND d.dimension=c.key_json->>'dimension'
             WHERE c.parking_id=ANY(@p0) AND ((d.replay_run='' AND c.window_start+interval '5 minutes'<=@p1) OR EXISTS(SELECT 1 FROM jsonb_array_elements(@p2::jsonb) r WHERE r->>'parking_id'=d.parking_id AND r->>'run_id'=d.replay_run))
            """,parkings,before,runs,ignoreSeals))
        await using(var r=await cmd.ExecuteReaderAsync(ct))while(await r.ReadAsync(ct))windows.Add((r.GetString(0),r.GetDateTime(1)));
        if(windows.Count>100000)throw new InvalidDataException("restore_verification_window_quota");
        foreach(var (parking,start) in windows.OrderBy(w=>w.Parking).ThenBy(w=>w.Start))
        {
            var high=(long)(await source.Scalar("SELECT history_sequence FROM engine_integration.authority WHERE parking_id=@p0",ct,parking))!;
            var expected=new Dictionary<SummaryKey,Durations>();
            for(var at=start;at<start.AddMinutes(5);)
            {
                var batch=await HistoryProcessor.ReadBatch(source,parking,at,start.AddMinutes(5),high,ct,ignoreSeals);
                var dimensions=batch.Facts.Select(f=>f.Context).GroupBy(HistoryIdentity.Dimension).ToDictionary(g=>g.Key,g=>g.First());
                bool Include(SummaryKey key)=>dimensions.TryGetValue(key.Dimension,out var context)&&(context.SourceClass is not("live" or "unassigned")?scopes.Contains((parking,context.RunId)):key.EndAt<=before);
                foreach(var (key,value) in HistoryOracle.Compute(batch.Facts,batch.End,at,batch.End).Where(p=>Include(p.Key)))
                {
                    if(!expected.TryGetValue(key,out var sum))expected[key]=sum=new();
                    sum.Free=checked(sum.Free+value.Free);sum.Occupied=checked(sum.Occupied+value.Occupied);sum.Unknown=checked(sum.Unknown+value.Unknown);sum.Stale=checked(sum.Stale+value.Stale);sum.Gap=checked(sum.Gap+value.Gap);sum.Coverage=checked(sum.Coverage+value.Coverage);
                }
                at=batch.End;
            }
            var actual=new Dictionary<SummaryKey,Durations>();
            await using(var cmd=output.Command("""
                SELECT c.key_json::text,c.free_us,c.occupied_us,c.unknown_us,c.stale_us,c.gap_us,c.coverage_us FROM engine_integration.history_contributions c
                 JOIN engine_integration.history_dimensions d ON d.parking_id=c.parking_id AND d.dimension=c.key_json->>'dimension'
                 WHERE c.parking_id=@p0 AND c.window_start=@p1 AND ((d.replay_run='' AND (c.key_json->>'end_at')::timestamptz<=@p2) OR EXISTS(SELECT 1 FROM jsonb_array_elements(@p3::jsonb) r WHERE r->>'parking_id'=d.parking_id AND r->>'run_id'=d.replay_run))
                  AND (@p4 OR NOT EXISTS(SELECT 1 FROM engine_integration.history_seals s WHERE s.parking_id=c.parking_id AND s.timeline=CASE WHEN d.replay_run='' THEN 'host_utc' ELSE d.replay_run END AND NOT s.processing_open AND (d.replay_run<>'' OR @p1::timestamptz+interval '5 minutes'<=s.before_at)))
                """,parking,start,before,runs,ignoreSeals))
            await using(var r=await cmd.ExecuteReaderAsync(ct))while(await r.ReadAsync(ct)){var key=JsonSerializer.Deserialize<SummaryKey>(r.GetString(0),IntegrationJson.Options)!;actual.Add(key,new(){Free=r.GetInt64(1),Occupied=r.GetInt64(2),Unknown=r.GetInt64(3),Stale=r.GetInt64(4),Gap=r.GetInt64(5),Coverage=r.GetInt64(6)});}
            if(expected.Count!=actual.Count||expected.Any(p=>!actual.TryGetValue(p.Key,out var a)||!p.Value.Same(a)))throw new InvalidDataException("restored_source_reproduction_failed");
        }
    }
    static string TotalsScope=>" c.parking_id=ANY(@p0) AND ((d.replay_run='' AND (c.key_json->>'end_at')::timestamptz<=@p1) OR EXISTS(SELECT 1 FROM jsonb_array_elements(@p2::jsonb) r WHERE r->>'parking_id'=d.parking_id AND r->>'run_id'=d.replay_run))";
    public static async Task VerifySummaries(IntegrationTransaction tx,string[] parkings,DateTime before,string runs,CancellationToken ct)
    {
        // Contributions have independently reproduced source durations. Verify the
        // complete permanent key set and values, including the empty/entirely missing case.
        // Completed buckets retain these verified totals when detail is removed.
        var sql="""
            WITH c AS MATERIALIZED(SELECT c.parking_id,c.key_hash,c.key_json,sum(c.free_us)::bigint free_us,sum(c.occupied_us)::bigint occupied_us,sum(c.unknown_us)::bigint unknown_us,sum(c.stale_us)::bigint stale_us,sum(c.gap_us)::bigint gap_us,sum(c.coverage_us)::bigint coverage_us,bool_and(c.algorithm=@p3) current_algorithm
             FROM engine_integration.history_contributions c JOIN engine_integration.history_dimensions d ON d.parking_id=c.parking_id AND d.dimension=c.key_json->>'dimension' WHERE
            """+TotalsScope+" GROUP BY c.parking_id,c.key_hash,c.key_json), e AS(SELECT * FROM c UNION ALL SELECT c.parking_id,c.key_hash,c.key_json,c.free_us,c.occupied_us,c.unknown_us,c.stale_us,c.gap_us,c.coverage_us,c.algorithm=@p3 FROM engine_integration.history_final_totals c JOIN engine_integration.history_dimensions d ON d.parking_id=c.parking_id AND d.dimension=c.key_json->>'dimension' WHERE "+TotalsScope+" AND NOT EXISTS(SELECT 1 FROM c x WHERE x.parking_id=c.parking_id AND x.key_hash=c.key_hash)), a AS("+ScopedSummaries("SELECT s.* FROM engine_integration.history_summaries s JOIN engine_integration.history_dimensions d USING(parking_id,dimension) WHERE ")+"""
            ) SELECT EXISTS(SELECT 1 FROM e FULL JOIN a USING(parking_id,key_hash) WHERE e.parking_id IS NULL OR a.parking_id IS NULL OR NOT e.current_algorithm
             OR a.free_us IS DISTINCT FROM e.free_us OR a.occupied_us IS DISTINCT FROM e.occupied_us OR a.unknown_us IS DISTINCT FROM e.unknown_us OR a.stale_us IS DISTINCT FROM e.stale_us OR a.gap_us IS DISTINCT FROM e.gap_us OR a.coverage_us IS DISTINCT FROM e.coverage_us
             OR a.configured_us IS DISTINCT FROM e.free_us+e.occupied_us+e.unknown_us+e.stale_us+e.gap_us
             OR a.slot_id IS DISTINCT FROM e.key_json->>'slot_id' OR a.bucket_kind IS DISTINCT FROM e.key_json->>'bucket_kind'
             OR a.start_at IS DISTINCT FROM (e.key_json->>'start_at')::timestamptz OR a.end_at IS DISTINCT FROM (e.key_json->>'end_at')::timestamptz
             OR a.dimension IS DISTINCT FROM e.key_json->>'dimension' OR a.source_class IS DISTINCT FROM e.key_json->>'source_class' OR a.quality IS DISTINCT FROM e.key_json->>'quality'
             OR a.timezone IS DISTINCT FROM e.key_json->>'time_zone' OR a.tzdb IS DISTINCT FROM e.key_json->>'tzdb' OR NOT a.verified OR a.algorithm IS DISTINCT FROM @p3)
            """;
        if(await tx.Scalar(sql,ct,parkings,before,runs,HistoryReducer.Algorithm) is true)throw new InvalidDataException("permanent_summary_reproduction_failed");
    }
    static Task<int> ArchiveTotals(IntegrationTransaction tx,string[] parkings,DateTime before,string runs,CancellationToken ct)=>tx.Execute("""
        INSERT INTO engine_integration.history_final_totals(parking_id,key_hash,key_json,free_us,occupied_us,unknown_us,stale_us,gap_us,coverage_us,algorithm)
         SELECT c.parking_id,c.key_hash,c.key_json,sum(c.free_us),sum(c.occupied_us),sum(c.unknown_us),sum(c.stale_us),sum(c.gap_us),sum(c.coverage_us),@p3
         FROM engine_integration.history_contributions c JOIN engine_integration.history_dimensions d ON d.parking_id=c.parking_id AND d.dimension=c.key_json->>'dimension' WHERE
        """+TotalsScope+"""
         GROUP BY c.parking_id,c.key_hash,c.key_json ON CONFLICT(parking_id,key_hash) DO UPDATE SET key_json=EXCLUDED.key_json,free_us=EXCLUDED.free_us,occupied_us=EXCLUDED.occupied_us,unknown_us=EXCLUDED.unknown_us,stale_us=EXCLUDED.stale_us,gap_us=EXCLUDED.gap_us,coverage_us=EXCLUDED.coverage_us,algorithm=EXCLUDED.algorithm
        """,ct,parkings,before,runs,HistoryReducer.Algorithm);
    public static async Task<bool> ReattachForCorrection(IntegrationTransaction tx,string parking,long sequence,CancellationToken ct)
    {
        var candidates=await Partitions(tx,"detached",DateTime.MaxValue.Date,ct);
        foreach(var (day,relation) in candidates)
        {
            if(await tx.Scalar($"SELECT EXISTS(SELECT 1 FROM engine_integration.{relation} WHERE parking_id=@p0 AND sequence=@p1 AND correction_of IS NULL)",ct,parking,sequence) is not true)continue;
            // Caller owns the maintenance advisory lock and parking authority row.
            // ATTACH, proof invalidation and correction commit or roll back together.
            await tx.Execute($"ALTER TABLE engine_integration.history_facts ATTACH PARTITION engine_integration.{relation} FOR VALUES FROM ('{day:yyyy-MM-dd} 00:00:00+00') TO ('{day.AddDays(1):yyyy-MM-dd} 00:00:00+00')",ct);
            await tx.Execute("UPDATE engine_integration.history_partitions SET state='sealed' WHERE day=@p0",ct,DateOnly.FromDateTime(day));return true;
        }
        return false;
    }
    public sealed record ReplayScope(string ParkingId,string RunId);
    static string ScopedSummaries(string prefix)=>prefix+"s.parking_id=ANY(@p0) AND ((d.replay_run='' AND s.end_at<=@p1) OR (d.replay_run<>'' AND EXISTS(SELECT 1 FROM jsonb_array_elements(@p2::jsonb) r WHERE r->>'parking_id'=d.parking_id AND r->>'run_id'=d.replay_run)))";
    static Task<(string Hash,long Count)> SummaryDigest(IntegrationTransaction tx,string[] parkings,DateTime before,string runs,CancellationToken ct)=>Digest(tx,ScopedSummaries("SELECT row_to_json(s)::text FROM engine_integration.history_summaries s JOIN engine_integration.history_dimensions d USING(parking_id,dimension) WHERE ")+" ORDER BY s.parking_id,s.bucket_kind,s.slot_id,s.start_at,s.dimension,s.source_class,s.quality",ct,parkings,before,runs);
    static async Task<string> ReplayRuns(IntegrationTransaction tx,string relation,CancellationToken ct)=>(string)(await tx.Scalar($"SELECT COALESCE(jsonb_agg(DISTINCT jsonb_build_object('parking_id',parking_id,'run_id',context->>'run_id')) FILTER(WHERE context->>'source_class' NOT IN ('live','unassigned')),'[]'::jsonb)::text FROM engine_integration.{relation}",ct))!;
    static async Task<bool> ActiveReplay(IntegrationTransaction tx,string runs,CancellationToken ct)=>await tx.Scalar("SELECT EXISTS(SELECT 1 FROM engine_integration.authority a JOIN jsonb_array_elements(@p0::jsonb) r ON r->>'parking_id'=a.parking_id AND r->>'run_id'=a.run_id WHERE a.status<>'fenced')",ct,runs) is true;
    static async Task<bool> DirtyScope(IntegrationTransaction tx,string[] parkings,DateTime before,string runs,CancellationToken ct)=>await tx.Scalar("""
        SELECT EXISTS(SELECT 1 FROM engine_integration.history_dirty d
         LEFT JOIN engine_integration.history_facts f ON f.parking_id=d.parking_id AND f.sequence=d.requested_sequence
         WHERE d.parking_id=ANY(@p0) AND
          ((d.requested_sequence=0 AND d.window_start<@p1) OR (d.requested_sequence<>0 AND f.sequence IS NULL)
           OR (f.timeline='host_utc' AND d.window_start<@p1)
           OR EXISTS(SELECT 1 FROM jsonb_array_elements(@p2::jsonb) r WHERE r->>'parking_id'=f.parking_id AND r->>'run_id'=f.context->>'run_id')))
        """,ct,parkings,before,runs) is true;
    static async Task PreserveReplaySeeds(IntegrationTransaction tx,string runs,CancellationToken ct)
    {
        var scopes=JsonSerializer.Deserialize<ReplayScope[]>(runs,IntegrationJson.Options)!;
        foreach(var scope in scopes)
        {
            var high=(long)(await tx.Scalar("SELECT history_sequence FROM engine_integration.authority WHERE parking_id=@p0",ct,scope.ParkingId))!;
            var last=await tx.Scalar("SELECT max(effective_at) FROM engine_integration.history_facts WHERE parking_id=@p0 AND context->>'run_id'=@p1",ct,scope.ParkingId,scope.RunId) as DateTime?;
            if(last is null)continue;
            var fact=(await HistoryProcessor.ReadWindow(tx,scope.ParkingId,last.Value,last.Value,high,ct)).Where(f=>f.Context.RunId==scope.RunId).MaxBy(f=>(f.EffectiveAt,f.Sequence));
            if(fact is null)continue;
            var boundary=fact.EffectiveAt.AddTicks(10);
            await tx.Execute("""
                INSERT INTO engine_integration.history_seeds(parking_id,timeline,sequence,recorded_at,effective_at,kind,context,rows,is_terminal)
                 VALUES(@p0,@p1,@p2,@p3,@p4,@p5,@p6::jsonb,@p7::jsonb,@p9) ON CONFLICT(parking_id,timeline) DO UPDATE SET sequence=EXCLUDED.sequence,recorded_at=EXCLUDED.recorded_at,effective_at=EXCLUDED.effective_at,kind=EXCLUDED.kind,context=EXCLUDED.context,rows=EXCLUDED.rows,is_terminal=EXCLUDED.is_terminal;
                INSERT INTO engine_integration.history_seals(parking_id,timeline,before_at) VALUES(@p0,@p1,@p8) ON CONFLICT(parking_id,timeline) DO UPDATE SET before_at=GREATEST(engine_integration.history_seals.before_at,EXCLUDED.before_at),processing_open=false
                """,ct,scope.ParkingId,scope.RunId,fact.Sequence,fact.RecordedAt,fact.EffectiveAt,fact.Kind,JsonSerializer.Serialize(fact.Context,IntegrationJson.Options),JsonSerializer.Serialize(fact.Rows,IntegrationJson.Options),boundary,fact.IsTerminal);
        }
    }
    static async Task<(string Hash,long Count)> Digest(IntegrationTransaction tx,string sql,CancellationToken ct,params object?[] values)
    {
        using var hash=IncrementalHash.CreateHash(HashAlgorithmName.SHA256);long count=0;
        await using var cmd=tx.Command(sql,values);await using var reader=await cmd.ExecuteReaderAsync(ct);
        while(await reader.ReadAsync(ct)){var bytes=Encoding.UTF8.GetBytes(reader.GetString(0));hash.AppendData(BitConverter.GetBytes(bytes.Length));hash.AppendData(bytes);count++;}
        return(Convert.ToHexStringLower(hash.GetHashAndReset()),count);
    }
    static async Task<List<(DateTime Day,string Relation)>> Partitions(IntegrationTransaction tx,string state,DateTime before,CancellationToken ct)
    {
        var values=new List<(DateTime,string)>();await using var cmd=tx.Command("SELECT day,relation_name FROM engine_integration.history_partitions WHERE state=@p0 AND day<@p1 ORDER BY day",state,DateOnly.FromDateTime(before));
        await using var r=await cmd.ExecuteReaderAsync(ct);while(await r.ReadAsync(ct)){var relation=r.GetString(1);ValidateRelation(relation);values.Add((DateTime.SpecifyKind(r.GetDateTime(0),DateTimeKind.Utc),relation));}return values;
    }
    static async Task<string[]> ParkingIds(IntegrationTransaction tx,string relation,CancellationToken ct)
    {
        ValidateRelation(relation);var values=new List<string>();await using var cmd=tx.Command($"SELECT DISTINCT parking_id FROM engine_integration.{relation} ORDER BY parking_id");await using var r=await cmd.ExecuteReaderAsync(ct);while(await r.ReadAsync(ct))values.Add(r.GetString(0));return values.ToArray();
    }
    static void ValidateRelation(string value){if(!RelationPattern().IsMatch(value))throw new InvalidDataException("invalid_partition_manifest");}
    [GeneratedRegex("^facts_[0-9]{8}$")]private static partial Regex RelationPattern();
}
