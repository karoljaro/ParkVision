using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.Extensions.Configuration;
using Npgsql;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.EngineIntegration;

namespace ParkVision.Api.Modules.OccupancyHistory;

public static class HistoryAdministration
{
    public static async Task Run(IConfiguration config,string action,CancellationToken ct)
    {
        var retention=new HistoryRetention(config);
        if(action=="verify-restore") { await retention.VerifyRestore(config["backup-id"]??throw new InvalidDataException("backup-id required"),ct);Console.WriteLine("Restore and independent summary reproduction verified.");return; }
        if(action=="cleanup") { Console.WriteLine(await retention.CleanupOne(ct)?"Maintenance phase committed.":"No eligible verified partition; nothing deleted.");return; }
        var settings=new ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string,string?>{["ConnectionStrings:Integration"]=config.GetConnectionString("HistoryMaintenance")??throw new InvalidOperationException("HistoryMaintenance connection required")}).Build();
        await using var db=new IntegrationDatabase(settings);
        if(action=="aggregate")
        {
            var processor=new HistoryProcessor(db,new IntegrationClock(TimeProvider.System,config),config);
            for(int i=0;i<Math.Clamp(config.GetValue<int?>("History:PassBatches")??32,1,4096);i++) if(!await processor.ProcessOne(ct))break;
            Console.WriteLine("Bounded aggregation pass completed.");return;
        }
        if(action!="correct")throw new InvalidDataException("unknown_history_action");
        var parking=config["parking"]??throw new InvalidDataException("parking required");DomainId.Validate(parking);
        if(!long.TryParse(config["sequence"],out var target)||target<1)throw new InvalidDataException("target_sequence");
        var request=config["request-id"]??throw new InvalidDataException("stable request-id required");DomainId.Validate(request);
        var effective=PublicationValidator.Time(config["effective-at"]??throw new InvalidDataException("effective-at required"));
        var sourceRef=config["source-ref"]??throw new InvalidDataException("source-ref required");if(sourceRef.Length is <1 or >2048)throw new InvalidDataException("source-ref limit");
        var file=config["rows"]??throw new InvalidDataException("rows file required");if(new FileInfo(file).Length>4*1024*1024)throw new InvalidDataException("correction_limit");
        var bytes=await File.ReadAllBytesAsync(file,ct);using var json=WireJson.Parse(bytes,4*1024*1024);
        var rows=JsonSerializer.Deserialize<SlotEvidence[]>(bytes,IntegrationJson.Options)??throw new InvalidDataException();
        var sourceHash=WireJson.Hash(bytes);var fingerprint=SHA256.HashData(WireJson.Bytes(new{parking,target,effective,sourceRef,sourceHash}));
        await using var tx=await db.Begin(ct);
        await tx.Execute("SELECT pg_advisory_xact_lock(421812,2)",ct);
        await tx.Execute("SELECT singleton FROM engine_integration.installation FOR SHARE",ct);
        var a=await IntegrationStore.Lock(tx,parking,ct)??throw new InvalidDataException("parking_authority_missing");
        await using(var cmd=tx.Command("SELECT fingerprint,sequence FROM engine_integration.history_correction_audit WHERE parking_id=@p0 AND request_id=@p1",parking,request))
        await using(var r=await cmd.ExecuteReaderAsync(ct))if(await r.ReadAsync(ct))
        {
            if(!fingerprint.AsSpan().SequenceEqual((byte[])r[0]))throw new InvalidDataException("correction_request_conflict");
            Console.WriteLine("Duplicate correction; original sequence "+r.GetInt64(1));return;
        }
        if(await tx.Scalar("SELECT EXISTS(SELECT 1 FROM engine_integration.history_facts WHERE parking_id=@p0 AND sequence=@p1 AND correction_of IS NULL)",ct,parking,target) is not true)
            await HistoryRetention.ReattachForCorrection(tx,parking,target,ct);
        HistoryContext? context=null;DateTime original=default;string kind="";bool terminal=false;
        await using(var cmd=tx.Command("SELECT context::text,effective_at,kind,is_terminal FROM engine_integration.history_facts WHERE parking_id=@p0 AND sequence=@p1 AND correction_of IS NULL",parking,target))
        await using(var r=await cmd.ExecuteReaderAsync(ct))
        {
            if(await r.ReadAsync(ct)) { context=JsonSerializer.Deserialize<HistoryContext>(r.GetString(0),IntegrationJson.Options)!;original=r.GetDateTime(1);kind=r.GetString(2);terminal=r.GetBoolean(3); }
        }
        if(context is null)
        {
            var retained=await tx.Scalar("SELECT context::text FROM engine_integration.history_source_context WHERE parking_id=@p0 AND sequence=@p1",ct,parking,target) as string;
            var dimension=retained is null?null:HistoryIdentity.Dimension(JsonSerializer.Deserialize<HistoryContext>(retained,IntegrationJson.Options)!);
            var unresolvedSequence=checked(a.HistorySequence+1);
            await tx.Execute("""
                UPDATE engine_integration.history_summaries SET correction_unresolved=true WHERE parking_id=@p0 AND (@p7::text IS NULL OR dimension=@p7);
                UPDATE engine_integration.authority SET history_sequence=@p1 WHERE parking_id=@p0;
                INSERT INTO engine_integration.history_correction_audit(parking_id,sequence,correction_of,request_id,fingerprint,source_ref,source_sha256,unresolved,dimension)
                 VALUES(@p0,@p1,@p2,@p3,@p4,@p5,@p6,true,@p7)
                """,ct,parking,unresolvedSequence,target,request,fingerprint,sourceRef,sourceHash,dimension);
            await tx.Commit();Console.WriteLine("Source fact unavailable; correction retained as unresolved, summaries flagged. Archive restore is required.");return;
        }
        if(rows.Length!=context.Policy.Slots.Length||rows.Select(r=>r.SlotId).Distinct(StringComparer.Ordinal).Count()!=rows.Length)throw new InvalidDataException("correction_slot_set");
        foreach(var row in rows)
        {
            var slot=context.Policy.Slots.SingleOrDefault(s=>s.SlotId==row.SlotId);
            if(slot is null||slot.AuthorityCameraId!=row.CameraId||row.Quality!="observed"||row.State is not("free" or "occupied" or "unknown")||row.State=="unknown"&&row.Deadline is not null||row.State!="unknown"&&(row.Deadline is null||row.Deadline<=effective))throw new InvalidDataException("invalid_correction_evidence");
            if(context.SourceClass!="live"&&row.State!="unknown")throw new InvalidDataException("nonlive_correction_cannot_be_qualified");
            if(row.EstimateState is not(null or "free" or "occupied")||row.EstimateStatus is not(null or "confirmed" or "held"))throw new InvalidDataException("correction_estimate");
        }
        var seal=await tx.Scalar("SELECT before_at FROM engine_integration.history_seals WHERE parking_id=@p0 AND timeline=@p1",ct,parking,HistoryRetention.Timeline(context));
        var sealedRange=seal is DateTime limit&&(effective<limit||original<limit);
        bool canReopen=false;
        if(sealedRange)
        {
            // Before DROP, retained contributions and source facts still permit an
            // independently reproduced correction. Reopen the seal and invalidate
            // its backup proof; the correction itself goes to the active partition.
            var exists=await tx.Scalar("SELECT EXISTS(SELECT 1 FROM engine_integration.history_contributions WHERE parking_id=@p0 AND window_start=date_bin('5 minutes',@p1::timestamptz,'2000-01-01'::timestamptz))",ct,parking,original);
            if(exists is true)
            {
                await HistoryRetention.VerifyWindows(tx,tx,[parking],context.SourceClass is not("live" or "unassigned")?retention.Cutoff(DateTime.UtcNow).AddDays(2):((DateTime)seal!).AddDays(2),ct,context.SourceClass is not("live" or "unassigned")?JsonSerializer.Serialize(new[]{new HistoryRetention.ReplayScope(parking,context.RunId)},IntegrationJson.Options):"[]",ignoreSeals:true);
                canReopen=true;
                await tx.Execute("UPDATE engine_integration.history_seals SET processing_open=true WHERE parking_id=@p0 AND timeline=@p1",ct,parking,HistoryRetention.Timeline(context));
                await tx.Execute("UPDATE engine_integration.history_partitions p SET state='open',verified_hash=NULL,verified_count=NULL,backup_id=NULL,verified_at=NULL WHERE state='sealed' AND EXISTS(SELECT 1 FROM engine_integration.history_facts f WHERE f.parking_id=@p0 AND f.recorded_at>=(p.day::timestamp AT TIME ZONE 'UTC') AND f.recorded_at<((p.day+1)::timestamp AT TIME ZONE 'UTC'))",ct,parking);
            }
        }
        await tx.Execute("DELETE FROM engine_integration.history_work WHERE parking_id=@p0",ct,parking);
        var sequence=checked(a.HistorySequence+1);
        await IntegrationStore.Fact(tx,parking,sequence,effective,"history_correction",JsonSerializer.Serialize(context,IntegrationJson.Options),JsonSerializer.Serialize(rows,IntegrationJson.Options),ct,terminal:terminal);
        await tx.Execute("UPDATE engine_integration.history_facts SET correction_of=@p2,kind=@p3,event_version=(SELECT COALESCE(max(event_version),1)+1 FROM engine_integration.history_facts WHERE parking_id=@p0 AND (correction_of=@p2 OR sequence=@p2)) WHERE parking_id=@p0 AND sequence=@p1; UPDATE engine_integration.authority SET history_sequence=@p1 WHERE parking_id=@p0",ct,parking,sequence,target,kind);
        var unresolved=sealedRange&&!canReopen;
        if(canReopen)
        {
            await tx.Execute("UPDATE engine_integration.history_facts SET reconstruction_limited=false WHERE parking_id=@p0 AND sequence=@p1",ct,parking,sequence);
            // Fact() conservatively marked summaries before the baseline proof above.
            // Recompute the verified range, preserving any other unresolved audit.
            await tx.Execute("UPDATE engine_integration.history_summaries SET correction_unresolved=false WHERE parking_id=@p0 AND dimension=@p1 AND NOT EXISTS(SELECT 1 FROM engine_integration.history_correction_audit WHERE parking_id=@p0 AND unresolved AND (dimension IS NULL OR dimension=@p1))",ct,parking,HistoryIdentity.Dimension(context));
        }
        if(!unresolved)
        {
            var next=await tx.Scalar("SELECT min(effective_at) FROM engine_integration.history_facts WHERE parking_id=@p0 AND correction_of IS NULL AND effective_at>@p1 AND context->>'run_id'=@p2",ct,parking,original,context.RunId) as DateTime?;
            var start=effective<original?effective:original;var end=effective>original?effective:original;
            if(next is{} n&&n>end)end=n;
            if((end-start).TotalMinutes>50000)throw new InvalidDataException("correction_window_quota_restore_in_bounded_ranges");
            await tx.Execute("INSERT INTO engine_integration.history_dirty(parking_id,window_start,requested_sequence) SELECT @p0,w,@p3 FROM generate_series(date_bin('5 minutes',@p1::timestamptz,'2000-01-01'::timestamptz),date_bin('5 minutes',@p2::timestamptz,'2000-01-01'::timestamptz),interval '5 minutes') w ON CONFLICT(parking_id,window_start) DO UPDATE SET requested_sequence=GREATEST(engine_integration.history_dirty.requested_sequence,EXCLUDED.requested_sequence)",ct,parking,start,end,sequence);
        }
        else await tx.Execute("UPDATE engine_integration.history_facts SET reconstruction_limited=true WHERE parking_id=@p0 AND sequence=@p1; UPDATE engine_integration.history_summaries SET correction_unresolved=true WHERE parking_id=@p0 AND end_at>@p2",ct,parking,sequence,effective<original?effective:original);
        await tx.Execute("INSERT INTO engine_integration.history_correction_audit(parking_id,sequence,correction_of,request_id,fingerprint,source_ref,source_sha256,unresolved,dimension) VALUES(@p0,@p1,@p2,@p3,@p4,@p5,@p6,@p7,@p8)",ct,parking,sequence,target,request,fingerprint,sourceRef,sourceHash,unresolved,HistoryIdentity.Dimension(context));
        await tx.Execute("DELETE FROM engine_integration.restore_partitions p WHERE EXISTS(SELECT 1 FROM engine_integration.history_facts f WHERE f.parking_id=@p0 AND f.recorded_at>=(p.day::timestamp AT TIME ZONE 'UTC') AND f.recorded_at<((p.day+1)::timestamp AT TIME ZONE 'UTC'))",ct,parking);
        await tx.Commit();Console.WriteLine(unresolved?"Correction retained; reconstruction unavailable, summaries flagged.":"Correction committed; affected windows queued.");
    }
}
