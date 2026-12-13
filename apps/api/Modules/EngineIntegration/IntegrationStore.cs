using System.Security.Cryptography;
using System.Text.Json;
using Google.Protobuf;
using Grpc.Core;
using ParkVision.Api.Contracts;
using ParkVision.Integration.V1;

namespace ParkVision.Api.Modules.EngineIntegration;

public sealed class IntegrationStore(IntegrationDatabase db, IntegrationRuntime runtime, IntegrationClock clock)
{
    static string Json<T>(T value) => JsonSerializer.Serialize(value, IntegrationJson.Options);
    public async Task<string> Authenticate(IntegrationTransaction tx, string certificate, string? claimed, CancellationToken ct)
    {
        await runtime.Check(tx, ct);
        string? id=null;
        await using(var cmd=tx.Command("SELECT agent_id,certificate_not_after FROM engine_integration.enrollments WHERE certificate_sha256=@p0 AND enabled AND certificate_not_after>@p1 FOR SHARE",certificate,clock.Now))
        await using(var reader=await cmd.ExecuteReaderAsync(ct))if(await reader.ReadAsync(ct)){id=reader.GetString(0);tx.AuthenticationDeadline=reader.GetDateTime(1);}
        if (id is null || claimed is not null && claimed != id) throw StrictWire.Error(StatusCode.PermissionDenied, "agent_not_enrolled");
        return id;
    }
    void RecheckIdentity(IntegrationTransaction tx)
    {
        if(tx.AuthenticationDeadline is not{} deadline||clock.Now>=deadline)throw StrictWire.Error(StatusCode.PermissionDenied,"certificate_expired");
    }
    public static async Task<Authority?> Lock(IntegrationTransaction tx, string parking, CancellationToken ct) => await tx.Json<Authority>("SELECT row_to_json(a)::text FROM (SELECT parking_id,epoch,instance,generation,agent_id,lease_id,session_id,run_id,status,lease_until,source_until,heartbeat_sequence,last_index,last_effective,history_sequence,updated_at,granted_at FROM engine_integration.authority WHERE parking_id=@p0 FOR UPDATE) a", ct, parking);
    async Task<IntegrationPolicy> ScopePolicy(IntegrationTransaction tx, string agent, string parking, CancellationToken ct)
    {
        var data = await tx.Scalar("SELECT policy::text FROM engine_integration.grants WHERE agent_id=@p0 AND parking_id=@p1 AND enabled FOR SHARE", ct, agent, parking) as string;
        if (data is null) throw StrictWire.Error(StatusCode.PermissionDenied, "parking_not_granted");
        return IntegrationPolicy.Read(System.Text.Encoding.UTF8.GetBytes(data));
    }
    async Task<IntegrationPolicy> Grant(IntegrationTransaction tx, string agent, string parking, CancellationToken ct)
    {
        var policy = await ScopePolicy(tx, agent, parking, ct);
        await ValidatePolicy(tx,policy,ct);
        return policy;
    }
    public static async Task ValidatePolicy(IntegrationTransaction tx,IntegrationPolicy policy,CancellationToken ct)
    {
        var parking=policy.ParkingId;
        // Immutable M1 catalog is authoritative. Runtime cannot update it.
        var valid = await tx.Scalar("""
            SELECT EXISTS(SELECT 1 FROM public.parkings p JOIN public.map_revisions m ON m."Id"=p."MapId" AND m."Revision"=p."MapRevision"
             WHERE p."Id"=@p0 AND p."MapId"=@p1 AND p."MapRevision"=@p2 AND p."ConfigurationRevision"=@p3 AND m."SourceSha256"=@p4 AND (@p5<>'live' OR p."Audience"='live'))
            """, ct, parking, policy.MapId, policy.MapRevision, policy.ConfigurationRevision, policy.MapSha256, policy.SourceClass);
        if (valid is not true) throw StrictWire.Error(StatusCode.FailedPrecondition, "catalog_pin_changed");
        var cameras = await tx.Scalar("""
            SELECT count(*) FROM public.camera_configurations WHERE "ParkingId"=@p0 AND "ConfigurationRevision"=@p1
             AND EXISTS (SELECT 1 FROM jsonb_array_elements(@p2::jsonb) c WHERE c->>'camera_id'="CameraId" AND (c->>'revision')::int="SourceRevision" AND c->>'sha256'="SourceSha256")
            """, ct, parking, policy.ConfigurationRevision, Json(policy.Cameras));
        var slots = await tx.Scalar("""
            SELECT count(*) FROM public.slot_memberships WHERE "ParkingId"=@p0 AND "ConfigurationRevision"=@p1
             AND "SlotId" IN (SELECT s->>'slot_id' FROM jsonb_array_elements(@p2::jsonb) s)
            """, ct, parking, policy.ConfigurationRevision, Json(policy.Slots));
        if ((long)cameras! != policy.Cameras.Length || (long)(await tx.Scalar("SELECT count(*) FROM public.camera_configurations WHERE \"ParkingId\"=@p0 AND \"ConfigurationRevision\"=@p1", ct, parking, policy.ConfigurationRevision))! != policy.Cameras.Length || (long)slots! != policy.Slots.Length ||
            (long)(await tx.Scalar("SELECT count(*) FROM public.slot_memberships WHERE \"ParkingId\"=@p0 AND \"ConfigurationRevision\"=@p1", ct, parking, policy.ConfigurationRevision))! != policy.Slots.Length)
            throw StrictWire.Error(StatusCode.FailedPrecondition, "catalog_membership_mismatch");
        if(await tx.Scalar("""
            WITH projections AS MATERIALIZED(
             SELECT c."CameraId" camera_id,(p.value->>'slot_id') COLLATE "C" slot_id FROM public.camera_configurations c
             CROSS JOIN LATERAL jsonb_array_elements(c."PrivateJson"->'projections') p
             WHERE c."ParkingId"=@p0 AND c."ConfigurationRevision"=@p1),
            expected AS MATERIALIZED(
             SELECT (s->>'authority_camera_id') COLLATE "C" camera_id,(s->>'slot_id') COLLATE "C" slot_id FROM jsonb_array_elements(@p2::jsonb) s WHERE s->>'authority_camera_id' IS NOT NULL)
            SELECT EXISTS(SELECT 1 FROM expected e LEFT JOIN projections p USING(camera_id,slot_id) WHERE p.slot_id IS NULL)
            """,ct,parking,policy.ConfigurationRevision,Json(policy.Slots)) is true)throw StrictWire.Error(StatusCode.FailedPrecondition,"authority_projection_mismatch");
    }
    static bool Target(Authority a, Guid epoch, Guid instance, string agent, string lease, string session, ulong generation) =>
        a.Epoch == epoch && a.Instance == instance && a.AgentId == agent && a.LeaseId == lease && a.SessionId == session && a.Generation == (decimal)generation && a.Status != "fenced";
    bool Alive(Authority a) => clock.Now < a.LeaseUntil && (a.SourceUntil is null || clock.Now < a.SourceUntil);
    public async Task<SessionGrant> Open(string certificate, OpenSession request, CancellationToken ct)
    {
        PublicationValidator.Require(request.TransportVersion == 1 && request.InstallationEpoch == runtime.Epoch.ToString(), "open_version_epoch");
        DomainId.Validate(request.AgentId); DomainId.Validate(request.ParkingId);
        await using var tx = await db.Begin(ct); await Authenticate(tx, certificate, request.AgentId, ct);
        if (await tx.Scalar("SELECT enabled FROM engine_integration.grants WHERE agent_id=@p0 AND parking_id=@p1", ct, request.AgentId, request.ParkingId) is not true)
            throw StrictWire.Error(StatusCode.PermissionDenied, "parking_not_granted");
        // The enrollment lock precedes every authority lock, including administrative transfer/revoke.
        await tx.Execute("""
            INSERT INTO engine_integration.authority(parking_id,epoch,instance,status,lease_until)
            VALUES(@p0,@p1,@p2,'fenced',@p3) ON CONFLICT DO NOTHING
            """, ct, request.ParkingId, runtime.Epoch, runtime.Instance, clock.Now);
        var a = (await Lock(tx, request.ParkingId, ct))!;
        RecheckIdentity(tx);
        var policy = await Grant(tx, request.AgentId, request.ParkingId, ct);
        await ParkVision.Api.Modules.Management.ConfigurationReconcile.RequireOpen(tx,request,a,ct);
        var resume = request.HasFencingGeneration || request.LeaseId != "" || request.AgentSessionId != "";
        if (resume)
        {
            if (!request.HasFencingGeneration || !Target(a, runtime.Epoch, runtime.Instance, request.AgentId, request.LeaseId, request.AgentSessionId, request.FencingGeneration) || !Alive(a))
                throw StrictWire.Error(StatusCode.FailedPrecondition, "resume_fenced");
        }
        else
        {
            if (a.Status != "fenced" && Alive(a)) throw StrictWire.Error(StatusCode.ResourceExhausted, "authority_busy");
            if (a.Status != "fenced") await Fence(tx, a, "lease_or_source_expired", ct);
            var generation = checked(a.Generation + 1);
            if (generation > ulong.MaxValue) throw StrictWire.Error(StatusCode.FailedPrecondition, "generation_exhausted");
            var leaseUntil=Min(clock.Now.AddSeconds(15),tx.AuthenticationDeadline!.Value);
            await tx.Execute("""
                UPDATE engine_integration.authority SET epoch=@p1,instance=@p2,generation=@p3,agent_id=@p4,lease_id=@p5,session_id=@p6,
                 run_id='',status='starting',lease_until=@p7,source_until=NULL,last_index=NULL,last_effective=NULL,heartbeat_sequence=0,policy=@p8::jsonb,updated_at=@p9,granted_at=@p9
                 WHERE parking_id=@p0
                """, ct, request.ParkingId, runtime.Epoch, runtime.Instance, generation, request.AgentId, Guid.NewGuid().ToString("N"), Guid.NewGuid().ToString("N"), leaseUntil, Json(policy), clock.Now);
            a = (await Lock(tx, request.ParkingId, ct))!;
        }
        var remaining = (uint)Math.Clamp((a.LeaseUntil - clock.Now).TotalMilliseconds, 0, 15000);
        if (remaining == 0) throw StrictWire.Error(StatusCode.FailedPrecondition, "lease_expired");
        await tx.Commit();
        return new SessionGrant { InstallationEpoch = runtime.Epoch.ToString(), ParkingId = a.ParkingId, LeaseId = a.LeaseId, AgentSessionId = a.SessionId, FencingGeneration = (ulong)a.Generation, LeaseRemainingMs = remaining, MaxInflightBytes = 16 * 1024 * 1024, MaxInflightMessages = 4, WithdrawalSupported = true };
    }
    public async Task<LeaseStatus> Heartbeat(string certificate, string agent, string parking, SessionGrant session, Heartbeat heartbeat, CancellationToken ct)
    {
        await using var tx = await db.Begin(ct, safety: true); await Authenticate(tx, certificate, agent, ct);
        var a = await Lock(tx, parking, ct); await Grant(tx, agent, parking, ct);
        RecheckIdentity(tx);
        bool valid = a is not null && Target(a, runtime.Epoch, runtime.Instance, agent, session.LeaseId, session.AgentSessionId, session.FencingGeneration)
            && heartbeat.LeaseId == a.LeaseId && heartbeat.FencingGeneration == (ulong)a.Generation && (a.RunId == "" || heartbeat.RunId == a.RunId) && heartbeat.HeartbeatSequence > a.HeartbeatSequence && Alive(a);
        if (!valid)
        {
            if (a is not null && a.Status != "fenced" && !Alive(a)) { await Fence(tx, a, "lease_or_source_expired", ct); await tx.Commit(); }
            return new LeaseStatus { Fenced = true, HeartbeatSequence = heartbeat.HeartbeatSequence };
        }
        var now = clock.Now;
        var until=Min(now.AddSeconds(15),tx.AuthenticationDeadline!.Value);
        await tx.Execute("UPDATE engine_integration.authority SET lease_until=@p1,heartbeat_sequence=@p2,updated_at=@p3 WHERE parking_id=@p0", ct, parking, until, heartbeat.HeartbeatSequence, now);
        await tx.Commit();
        return new LeaseStatus { RemainingMs = (uint)Math.Max(0,(until-clock.Now).TotalMilliseconds), HeartbeatSequence = heartbeat.HeartbeatSequence };
    }
    public async Task<Receipt> Publish(string certificate, SessionGrant session, ValidatedPublication p, CancellationToken ct)
    {
        var e = p.Envelope;
        var receipt = new Receipt { InstallationEpoch = e.InstallationEpoch, ParkingId = e.ParkingId, FencingGeneration = e.FencingGeneration, RunId = e.RunId, EventIndex = e.EventIndex, EnvelopeSha256 = ByteString.CopyFrom(p.Fingerprint) };
        Receipt Result(Disposition disposition, string code) { receipt.Disposition = disposition; receipt.Code = code; return receipt; }
        await using var tx = await db.Begin(ct); await Authenticate(tx, certificate, e.AgentId, ct);
        var a = await Lock(tx, e.ParkingId, ct);
        RecheckIdentity(tx);
        if (a is null || e.InstallationEpoch != runtime.Epoch.ToString() || e.ParkingId != session.ParkingId || e.LeaseId != session.LeaseId || e.AgentSessionId != session.AgentSessionId || e.FencingGeneration != session.FencingGeneration || !Target(a, runtime.Epoch, runtime.Instance, e.AgentId, e.LeaseId, e.AgentSessionId, e.FencingGeneration)) return Result(Disposition.Fenced, "authority_fenced");
        var policy = await Grant(tx, e.AgentId, e.ParkingId, ct);
        if (!Alive(a)) { await Fence(tx, a, "lease_or_source_expired", ct); await tx.Commit(); return Result(Disposition.Fenced, "evidence_expired"); }
        PublicationValidator.Policy(p, policy);
        if (a.RunId != "" && a.RunId != e.RunId) return Result(Disposition.Fenced, "run_fenced");
        await using (var cmd = tx.Command("SELECT fingerprint,commit_sequence FROM engine_integration.inbox WHERE epoch=@p0 AND agent_id=@p1 AND parking_id=@p2 AND generation=@p3 AND run_id=@p4 AND event_index=@p5", runtime.Epoch, e.AgentId, e.ParkingId, e.FencingGeneration, e.RunId, e.EventIndex))
        await using (var r = await cmd.ExecuteReaderAsync(ct))
        {
            if (await r.ReadAsync(ct))
            {
                if (!p.Fingerprint.AsSpan().SequenceEqual((byte[])r[0])) return Result(Disposition.Conflict, "publication_conflict");
                receipt.CommitSequence = (ulong)r.GetInt64(1); return Result(Disposition.Duplicate, "already_committed");
            }
        }
        if (a.LastIndex is { } last && (decimal)e.EventIndex <= last) return Result(Disposition.Stale, "index_behind_checkpoint");
        if (a.Status == "stopping") return Result(Disposition.Fenced, "run_stopped");
        if (e.HasPreviousObservedIndex != a.LastIndex.HasValue || e.HasPreviousObservedIndex && (decimal)e.PreviousObservedIndex != a.LastIndex) return Result(Disposition.Rejected, "previous_index_mismatch");
        var expected = a.LastIndex is { } n ? n + 1 : 0;
        if ((decimal)e.EventIndex != expected && e.HistoryGap is null) return Result(Disposition.Rejected, "missing_history_gap");
        if ((decimal)e.EventIndex == expected && e.HistoryGap is not null) return Result(Disposition.Rejected, "unexpected_history_gap");
        if (a.LastEffective is { } previous && p.EffectiveAt < previous) return Result(Disposition.Stale, "source_time_rollback");
        var now = clock.Now;
        var bound = e.SourceClass == SourceClass.Live ? checked(e.ClockUncertaintyMs + clock.Uncertainty()) : 0;
        if (bound > 250) return Result(Disposition.Rejected, "combined_clock_uncertainty");
        // A fixed conservative budget prevents a smaller later clock proof from
        // resurrecting the same Engine evidence near its exclusive deadline.
        var uncertainty = TimeSpan.FromMilliseconds(250);
        var futureBound = TimeSpan.FromMilliseconds(bound);
        DateTime? sourceUntil = e.SourceClass == SourceClass.Live ? p.PublishedAt.AddSeconds(5) - uncertainty : null;
        if (e.SourceClass == SourceClass.Live && (p.PublishedAt > now + futureBound || PublicationValidator.Time(e.ForwardedAtUtc) > now + futureBound || now >= sourceUntil)) return Result(Disposition.Stale, "source_expired_or_future");
        if (a.RunId == "")
        {
            if (e.EventIndex == 0 && (e.SourceEvent.EventType != "runtime_started" || p.Slots.Any(s => s.State != "unknown" || s.EstimateState is not null))) return Result(Disposition.Rejected, "invalid_starting_snapshot");
            var inserted = await tx.Execute("INSERT INTO engine_integration.runs(epoch,parking_id,run_id,generation) VALUES(@p0,@p1,@p2,@p3) ON CONFLICT DO NOTHING", ct, runtime.Epoch, e.ParkingId, e.RunId, e.FencingGeneration);
            if (inserted != 1) return Result(Disposition.Fenced, "run_reuse");
        }
        var rows = RestrictEvidence(p,a.LeaseUntil,sourceUntil);
        var currentRows = e.SourceClass==SourceClass.Live?rows:rows.Select(s=>s with{State="unknown",Deadline=null}).ToArray();
        var timezone = (string)(await tx.Scalar("SELECT \"TimeZone\" FROM public.catalog_revisions WHERE \"ParkingId\"=@p0 AND \"Revision\"=@p1", ct, e.ParkingId, policy.ConfigurationRevision))!;
        var context = new HistoryContext(runtime.Epoch.ToString(), runtime.Instance.ToString(), e.AgentId, e.ParkingId, e.FencingGeneration.ToString(System.Globalization.CultureInfo.InvariantCulture), e.AgentSessionId, e.RunId, policy.SourceClass, p.ClockDomain, timezone, TimeZonePin.Version, policy, e.Cameras.Select(c => c.SessionId).ToArray()){AuthorityEffectiveFrom=a.GrantedAt};
        var sequence = checked(a.HistorySequence + 1);
        await Fact(tx, e.ParkingId, sequence, p.EffectiveAt, e.HistoryGap is null ? e.SourceEvent.EventType : "history_gap", Json(context), Json(rows), ct,terminal:e.SourceEvent.EventType=="runtime_stopped");
        await tx.Execute("""
            INSERT INTO engine_integration.inbox(epoch,agent_id,parking_id,generation,run_id,event_index,fingerprint,envelope_wire,commit_sequence)
             VALUES(@p0,@p1,@p2,@p3,@p4,@p5,@p6,@p7,@p8);
            INSERT INTO engine_integration.current_state(parking_id,generation,run_id,context,effective_at,rows,commit_sequence)
             VALUES(@p2,@p3,@p4,@p9::jsonb,@p10,@p11::jsonb,@p8)
             ON CONFLICT(parking_id) DO UPDATE SET generation=EXCLUDED.generation,run_id=EXCLUDED.run_id,context=EXCLUDED.context,effective_at=EXCLUDED.effective_at,rows=EXCLUDED.rows,commit_sequence=EXCLUDED.commit_sequence;
            UPDATE engine_integration.authority SET run_id=@p4,status='active',last_index=@p5,last_effective=@p10,source_until=@p12,history_sequence=@p8,updated_at=@p13 WHERE parking_id=@p2
            """, ct, runtime.Epoch, e.AgentId, e.ParkingId, e.FencingGeneration, e.RunId, e.EventIndex, p.Fingerprint, p.Wire, sequence, Json(context), p.EffectiveAt, Json(currentRows), sourceUntil, now);
        using(var document=JsonDocument.Parse(e.SnapshotUtf8.Memory))
        {
            var diagnostics=document.RootElement.GetProperty("cameras").EnumerateArray().Select(c=>new
            {
                camera_id=c.GetProperty("camera_id").GetString(),health=c.GetProperty("health").GetString(),trust_mode=c.GetProperty("trust_mode").GetString(),
                queued_frames=c.GetProperty("queued_frames").GetInt32(),inflight_jobs=c.GetProperty("inflight_jobs").GetInt32(),
                counts=c.GetProperty("counts"),latency_seconds=c.GetProperty("latency_seconds")
            }).ToArray();
            await tx.Execute("UPDATE engine_integration.current_state SET diagnostics=@p1::jsonb WHERE parking_id=@p0",ct,e.ParkingId,Json(diagnostics));
        }
        // A terminal snapshot is all-unknown. Allow the real process to finish and
        // the Agent to issue correlated withdrawal, while prohibiting any new publication.
        if (e.SourceEvent.EventType == "runtime_stopped")
            await tx.Execute("UPDATE engine_integration.authority SET status='stopping',source_until=@p1 WHERE parking_id=@p0", ct, e.ParkingId, now.AddSeconds(5));
        ct.ThrowIfCancellationRequested(); await tx.Commit();
        receipt.CommitSequence = (ulong)sequence; return Result(Disposition.Accepted, "committed");
    }
    public async Task<WithdrawalReceipt> Withdraw(string certificate, Incoming<WithdrawRequest> incoming, CancellationToken ct)
    {
        var r = incoming.Verified; var fingerprint = SHA256.HashData(incoming.Bytes);
        PublicationValidator.Require(r.HasFencingGeneration && r.Reason != WithdrawalReason.Unspecified && r.RequestId.Length is > 0 and <= 160 && Guid.TryParseExact(r.InstallationEpoch, "D", out _) && r.LeaseId.Length > 0 && r.AgentSessionId.Length > 0, "withdrawal_fields");
        DomainId.Validate(r.RequestId); DomainId.Validate(r.AgentId); DomainId.Validate(r.ParkingId); DomainId.Validate(r.LeaseId); DomainId.Validate(r.AgentSessionId);
        if (r.RunId.Length != 0) PublicationValidator.Require(r.RunId.Length == 32 && r.RunId.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f'), "withdrawal_run");
        await using var tx = await db.Begin(ct, safety: true); await Authenticate(tx, certificate, r.AgentId, ct);
        var a = await Lock(tx, r.ParkingId, ct);
        RecheckIdentity(tx);
        if (await tx.Scalar("SELECT enabled FROM engine_integration.grants WHERE agent_id=@p0 AND parking_id=@p1 FOR SHARE", ct, r.AgentId, r.ParkingId) is not true)
            throw StrictWire.Error(StatusCode.PermissionDenied, "parking_not_granted");
        // Requests are serialized under the same authority lock as publication and renewal.
        await using (var cmd = tx.Command("SELECT fingerprint,receipt FROM engine_integration.withdrawals WHERE agent_id=@p0 AND request_id=@p1", r.AgentId, r.RequestId))
        await using (var reader = await cmd.ExecuteReaderAsync(ct))
        {
            if (await reader.ReadAsync(ct))
            {
                if (!fingerprint.AsSpan().SequenceEqual((byte[])reader[0])) throw StrictWire.Error(StatusCode.AlreadyExists, "withdrawal_conflict");
                var previous = WithdrawalReceipt.Parser.ParseFrom((byte[])reader[1]);
                if (previous.Disposition == WithdrawalDisposition.Withdrawn) previous.Disposition = WithdrawalDisposition.AlreadyWithdrawn;
                return previous;
            }
        }
        var response = new WithdrawalReceipt { RequestId = r.RequestId, RequestSha256 = ByteString.CopyFrom(fingerprint), Disposition = WithdrawalDisposition.TargetFenced, CommitSequence = (ulong)(a?.HistorySequence ?? 0) };
        if (a is not null && r.InstallationEpoch == runtime.Epoch.ToString() && Target(a, runtime.Epoch, runtime.Instance, r.AgentId, r.LeaseId, r.AgentSessionId, r.FencingGeneration) && (a.RunId == "" || a.RunId == r.RunId))
        {
            var sequence = await Fence(tx, a, "withdrawal_" + r.Reason, ct);
            response.Disposition = WithdrawalDisposition.Withdrawn; response.CommitSequence = (ulong)sequence;
        }
        else if (a is not null) response.CommitSequence = (ulong)a.HistorySequence;
        await tx.Execute("INSERT INTO engine_integration.withdrawals(agent_id,request_id,fingerprint,request_wire,receipt) VALUES(@p0,@p1,@p2,@p3,@p4)", ct, r.AgentId, r.RequestId, fingerprint, incoming.Bytes, response.ToByteArray());
        ct.ThrowIfCancellationRequested(); await tx.Commit(); return response;
    }
    public static DateTime Min(params DateTime[] values) => values.Min();
    public static SlotEvidence[] RestrictEvidence(ValidatedPublication publication,DateTime leaseUntil,DateTime? sourceUntil) => publication.Slots.Select(s=>s with
    {
        State=s.State,
        Deadline=s.Deadline is{} d?(publication.Envelope.SourceClass==SourceClass.Live?Min(d-TimeSpan.FromMilliseconds(250),sourceUntil!.Value,leaseUntil):publication.ClockDomain=="controlled_replay"?d:Min(d,publication.PublishedAt.AddSeconds(5),leaseUntil)):null,
        EstimateDeadline=s.EstimateDeadline is{} estimate?(publication.ClockDomain=="controlled_replay"?estimate:Min(estimate,publication.PublishedAt.AddSeconds(5),leaseUntil)):null
    }).ToArray();
    public static SlotEvidence[] ProjectAt(IEnumerable<SlotEvidence> evidence,DateTime now)=>evidence.Select(s=>
    {
        var row=s.Deadline is{} d&&now>=d?s with{State="unknown",Deadline=null}:s;
        return row.EstimateDeadline is{} e&&now>=e?row with{EstimateState=null,EstimateDeadline=null,EstimateStatus=null}:row;
    }).ToArray();
    // Internal projection reader for the future availability boundary. Never return raw
    // persisted evidence without checking time/authority. No public M3.1 route is exposed.
    public async Task<SlotEvidence[]?> ReadCurrent(string parking, CancellationToken ct)
    {
        await using var tx = await db.Begin(ct); await runtime.Check(tx, ct); var a = await Lock(tx, parking, ct);
        if (a is null || a.Epoch != runtime.Epoch || a.Instance != runtime.Instance || a.Status == "fenced") return null;
        if (!Alive(a)) { await Fence(tx, a, "lease_or_source_expired", ct); await tx.Commit(); return null; }
        var policy = await Grant(tx, a.AgentId, parking, ct);
        var data = await tx.Scalar("SELECT rows::text FROM engine_integration.current_state WHERE parking_id=@p0 AND generation=@p1 AND run_id=@p2 AND context->>'session_id'=@p3 AND context->>'installation_epoch'=@p4 AND context->>'backend_instance'=@p5 AND context->'policy'=@p6::jsonb", ct, parking,a.Generation,a.RunId,a.SessionId,runtime.Epoch.ToString(),runtime.Instance.ToString(),Json(policy)) as string;
        if (data is null) return null;
        var rows = JsonSerializer.Deserialize<SlotEvidence[]>(data, IntegrationJson.Options)!; var now = clock.Now;
        return ProjectAt(rows,now);
    }
    public static async Task Fact(IntegrationTransaction tx, string parking, long sequence, DateTime effective, string kind, string context, string rows, CancellationToken ct,bool terminal=false)
    {
        var ctx = JsonSerializer.Deserialize<HistoryContext>(context, IntegrationJson.Options)!;
        await OccupancyHistory.HistoryMetadata.RegisterTimeZone(tx,ctx,ct);
        await tx.Execute("INSERT INTO engine_integration.history_timelines(parking_id,timeline,clock_domain,first_effective,last_effective,dataset) VALUES(@p0,@p1,@p2,@p3,@p3,@p4) ON CONFLICT(parking_id,timeline) DO UPDATE SET first_effective=LEAST(engine_integration.history_timelines.first_effective,EXCLUDED.first_effective),last_effective=GREATEST(engine_integration.history_timelines.last_effective,EXCLUDED.last_effective)",ct,parking,OccupancyHistory.HistoryRetention.Timeline(ctx),ctx.ClockDomain,effective,ctx.SourceClass is not("live" or "unassigned"));
        var before = await tx.Scalar("SELECT before_at FROM engine_integration.history_seals WHERE parking_id=@p0 AND timeline=@p1", ct, parking, OccupancyHistory.HistoryRetention.Timeline(ctx));
        var limited = before is DateTime seal && effective < seal;
        await tx.Execute("""
            INSERT INTO engine_integration.history_facts(parking_id,sequence,event_id,recorded_at,effective_at,kind,context,rows,reconstruction_limited,is_terminal)
             VALUES(@p0,@p1,@p2,clock_timestamp(),@p3,@p4,@p5::jsonb,@p6::jsonb,@p7,@p8);
            INSERT INTO engine_integration.outbox(parking_id,sequence,kind,payload) VALUES(@p0,@p1,@p4,jsonb_build_object('effective_at',@p3::timestamptz,'context',@p5::jsonb,'rows',@p6::jsonb));
            INSERT INTO engine_integration.history_checkpoint(parking_id) VALUES(@p0) ON CONFLICT DO NOTHING
            """, ct, parking, sequence, Guid.NewGuid(), effective, kind, context, rows, limited,terminal);
        if (limited)
        {
            await tx.Execute("UPDATE engine_integration.history_summaries SET correction_unresolved=true WHERE parking_id=@p0 AND dimension=@p3 AND end_at>@p1; UPDATE engine_integration.history_checkpoint SET sequence=GREATEST(sequence,@p2) WHERE parking_id=@p0", ct, parking, effective, sequence,OccupancyHistory.HistoryIdentity.Dimension(ctx));
            return;
        }
        await tx.Execute("""
            INSERT INTO engine_integration.history_dirty(parking_id,window_start,requested_sequence)
             SELECT @p0,date_bin('5 minutes',@p3::timestamptz,'2000-01-01'::timestamptz),@p1 ON CONFLICT(parking_id,window_start) DO UPDATE SET requested_sequence=GREATEST(engine_integration.history_dirty.requested_sequence,EXCLUDED.requested_sequence);
            INSERT INTO engine_integration.history_dirty(parking_id,window_start,requested_sequence)
             SELECT @p0,date_bin('5 minutes',effective_at,'2000-01-01'::timestamptz),@p1
             FROM engine_integration.current_state WHERE parking_id=@p0 ON CONFLICT(parking_id,window_start) DO UPDATE SET requested_sequence=GREATEST(engine_integration.history_dirty.requested_sequence,EXCLUDED.requested_sequence)
            """, ct, parking, sequence, Guid.NewGuid(), effective);
    }
    public Task<long> Fence(IntegrationTransaction tx, Authority a, string reason, CancellationToken ct) => FenceTarget(tx,a,reason,clock.Now,ct);
    public static async Task<long> FenceTarget(IntegrationTransaction tx, Authority a, string reason, DateTime now, CancellationToken ct)
    {
        var sequence = checked(a.HistorySequence + 1);
        await using (var cmd = tx.Command("SELECT context::text,effective_at,rows::text FROM engine_integration.current_state WHERE parking_id=@p0", a.ParkingId))
        {
            string? context = null; DateTime effective = now; string rows = "[]";
            await using (var reader = await cmd.ExecuteReaderAsync(ct))
            {
                if (await reader.ReadAsync(ct))
                {
                    context = reader.GetString(0); var ctx = JsonSerializer.Deserialize<HistoryContext>(context, IntegrationJson.Options)!;
                    effective = ctx.SourceClass!="live" ? reader.GetDateTime(1) : Min(now, a.LeaseUntil, a.SourceUntil ?? now);
                    rows = Json(JsonSerializer.Deserialize<SlotEvidence[]>(reader.GetString(2), IntegrationJson.Options)!.Select(s => s with { State = "gap", Deadline = null, EstimateState = null, EstimateDeadline = null, EstimateStatus = null }).ToArray());
                }
            }
            if (context is not null) await Fact(tx, a.ParkingId, sequence, effective, reason, context, rows, ct,terminal:true);
        }
        await tx.Execute("""
            DELETE FROM engine_integration.current_state WHERE parking_id=@p0;
            UPDATE engine_integration.history_timelines SET closed=true WHERE parking_id=@p0 AND timeline=@p3 AND dataset;
            UPDATE engine_integration.authority SET status='fenced',lease_until=LEAST(lease_until,@p1),history_sequence=@p2,updated_at=@p1 WHERE parking_id=@p0
            """, ct, a.ParkingId, now, sequence,a.RunId);
        return sequence;
    }
    public async Task Sweep(CancellationToken ct)
    {
        if(runtime.RoutingEnabled)
        {
            await using var tx=await db.Begin(ct);
            await tx.Execute("DELETE FROM engine_integration.control_commands WHERE command_id IN (SELECT command_id FROM engine_integration.control_commands WHERE command_id LIKE 'route-%' AND deadline<clock_timestamp()-interval '1 minute' LIMIT 128)",ct);
            await tx.Commit();
        }
        string[] parkings;
        await using (var c = await db.Source.OpenConnectionAsync(ct))
        await using (var cmd = new Npgsql.NpgsqlCommand("SELECT parking_id FROM engine_integration.authority WHERE status<>'fenced' AND LEAST(lease_until,source_until)<=@now ORDER BY parking_id LIMIT 128", c))
        {
            cmd.Parameters.AddWithValue("now", clock.Now); var result = new List<string>(); await using var r = await cmd.ExecuteReaderAsync(ct);
            while (await r.ReadAsync(ct)) result.Add(r.GetString(0)); parkings = result.ToArray();
        }
        foreach (var parking in parkings)
        {
            await using var tx = await db.Begin(ct, safety: true); await runtime.Check(tx, ct); var a = await Lock(tx, parking, ct);
            if (a is not null && a.Status != "fenced" && !Alive(a)) { await Fence(tx, a, "lease_or_source_expired", ct); await tx.Commit(); }
        }
    }
}

public static class TimeZonePin
{
    public static string Version { get; } = File.Exists("/usr/share/zoneinfo/tzdata.zi")
        ? "sha256:" + Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes("/usr/share/zoneinfo/tzdata.zi")))
        : throw new InvalidOperationException("Pinned system tzdata.zi required for historical civil days.");
}
