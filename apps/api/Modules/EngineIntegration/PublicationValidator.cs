using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Google.Protobuf;
using ParkVision.Api.Contracts;
using ParkVision.Integration.V1;

namespace ParkVision.Api.Modules.EngineIntegration;

public sealed record SlotEvidence(string SlotId, string State, DateTime? Deadline, string? CameraId, string Quality, string? EstimateState, DateTime? EstimateDeadline, string? EstimateStatus);
public sealed record ValidatedPublication(PublicationEnvelope Envelope, byte[] Wire, byte[] Fingerprint, DateTime PublishedAt, DateTime EffectiveAt, string ClockDomain, SlotEvidence[] Slots, string Mode, IReadOnlyDictionary<string,string> CameraTrust);

public static partial class PublicationValidator
{
    static readonly UTF8Encoding Utf8 = new(false, true);
    public static ValidatedPublication Read(FrozenPublication frozen)
    {
        var wire = frozen.EnvelopeWire.ToByteArray(); var hash = SHA256.HashData(wire);
        Require(frozen.EnvelopeSha256.Length == 32 && CryptographicOperations.FixedTimeEquals(hash, frozen.EnvelopeSha256.Span), "envelope_hash");
        StrictWire.Validate(wire, PublicationEnvelope.Descriptor);
        var e = PublicationEnvelope.Parser.ParseFrom(wire);
        Require(wire.Length <= 6 * 1024 * 1024 && e.SnapshotUtf8.Length <= 4 * 1024 * 1024 && wire.Length - e.SnapshotUtf8.Length <= 65536, "envelope_limit");
        Require(e.EnvelopeVersion == 1 && e.HasFencingGeneration && e.HasEventIndex && e.SourceClass != SourceClass.Unspecified && e.Map is not null && e.SourceEvent is not null, "envelope_presence");
        Require(Guid.TryParseExact(e.InstallationEpoch, "D", out _) && Hex32().IsMatch(e.RunId), "envelope_identity");
        DomainId.Validate(e.AgentId); DomainId.Validate(e.ParkingId); DomainId.Validate(e.AgentSessionId); DomainId.Validate(e.LeaseId);
        Pin(e.Map!); Require(e.Cameras.Count is >= 1 and <= 32, "camera_limit");
        var cameras = new HashSet<string>(StringComparer.Ordinal);
        foreach (var c in e.Cameras)
        {
            Require(c.Camera is not null && c.Configuration is not null && c.Camera.ParkingId == e.ParkingId && cameras.Add(c.Camera.CameraId), "camera_scope");
            DomainId.Validate(c.Camera!.CameraId); Pin(c.Configuration!); Require(c.Configuration!.Id == c.Camera.CameraId && c.SessionId.Length is > 0 and <= 512, "camera_pin_session");
        }
        var ev = e.SourceEvent!;
        Require(ev.EventType is "runtime_started" or "runtime_stopped" or "heartbeat" or "camera_withdrawn" or "camera_restarted" or "source_clock_reanchored" or "result_discarded" or "observation" or "camera_error", "source_event");
        Require(ev.JournalRecordSha256.Length == 32, "journal_hash");
        if (ev.Camera is { } camera) Require(camera.ParkingId == e.ParkingId && cameras.Contains(camera.CameraId), "event_camera");
        if (ev.EventType == "observation") Require(ev.Camera is not null && ev.HasBundleSequence && ev.HasSourceSequence, "observation_context");
        if (ev.EventType is "camera_withdrawn" or "camera_restarted" or "source_clock_reanchored" or "result_discarded" or "camera_error") Require(ev.Camera is not null, "event_camera_required");
        if (ev.HasSourcePtsSeconds) Require(double.IsFinite(ev.SourcePtsSeconds) && ev.SourcePtsSeconds >= 0, "source_pts");
        _ = Time(e.ForwardedAtUtc);
        if (e.HasClockUncertaintyMs) Require(e.ClockUncertaintyMs <= 250, "clock_uncertainty");
        if (e.SourceClass == SourceClass.Live) Require(e.HasClockUncertaintyMs, "clock_uncertainty_missing");
        if (e.HasPreviousObservedIndex) Require(e.PreviousObservedIndex < e.EventIndex, "previous_index");
        if (e.HistoryGap is { } gap) Require(gap.BeforeIndex == e.EventIndex && gap.Reason.Length is > 0 and <= 160 && gap.HasAfterIndex == e.HasPreviousObservedIndex && (!gap.HasAfterIndex || gap.AfterIndex == e.PreviousObservedIndex), "history_gap");
        var raw = e.SnapshotUtf8.ToByteArray(); _ = Utf8.GetCharCount(raw);
        Require(e.SnapshotSha256.Length == 32 && SHA256.HashData(raw).AsSpan().SequenceEqual(e.SnapshotSha256.Span), "snapshot_hash");
        using var doc = WireJson.Parse(raw, 4 * 1024 * 1024); var s = doc.RootElement;
        Fields(s, "schema_version kind run_id publication mode clock_domain map_id map_revision as_of published_at slots confirmed_free cameras", "routing");
        var identity = RuntimeSource.Identity(s, false)!;
        Require(identity.RunId == e.RunId && identity.EventIndex == e.EventIndex && e.SourceKind == "parkvision_multi_camera" && s.GetProperty("kind").GetString() == e.SourceKind, "source_identity_kind");
        Require(s.GetProperty("map_id").GetString() == e.Map!.Id && Integer(s.GetProperty("map_revision")) == (int)e.Map.Revision, "source_map");
        var mode = s.GetProperty("mode").GetString(); var clock = s.GetProperty("clock_domain").GetString();
        Require(mode is "rtsp" or "paced" or "offline" && clock == (mode == "offline" ? "controlled_replay" : "host_utc"), "source_clock");
        var effective = Time(s.GetProperty("as_of").GetString()!); var published = Time(s.GetProperty("published_at").GetString()!);
        if (clock == "host_utc") Require(effective <= published, "source_time_order");
        var sourceCameras = new Dictionary<string, JsonElement>(StringComparer.Ordinal);
        foreach (var c in s.GetProperty("cameras").EnumerateArray())
        {
            CameraDocument(c, mode!);
            var id = c.GetProperty("camera_id").GetString()!;
            Require(c.GetProperty("parking_id").GetString() == e.ParkingId && sourceCameras.TryAdd(id, c), "source_camera_scope");
            var trust = c.GetProperty("trust_mode").GetString(); Require(trust is "qualified" or "demonstration", "source_trust");
            var ec = e.Cameras.SingleOrDefault(x => x.Camera.CameraId == id); Require(ec is not null && ec.SessionId == c.GetProperty("session_id").GetString(), "source_session");
            var prefix = $"multi/{e.RunId}/{Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes($"{e.ParkingId.EnumerateRunes().Count()}:{e.ParkingId}{id}")))}/";
            Require(ec!.SessionId.StartsWith(prefix, StringComparison.Ordinal) && (trust == "demonstration" ? DemoSuffix() : LiveSuffix()).IsMatch(ec.SessionId[prefix.Length..]), "session_identity");
        }
        Require(sourceCameras.Count == e.Cameras.Count, "source_camera_set");
        var rows = new List<SlotEvidence>(); var seen = new HashSet<string>(StringComparer.Ordinal); int free = 0;
        foreach (var r in s.GetProperty("slots").EnumerateArray())
        {
            Fields(r, "parking_id slot_id state confirmed_available valid_until authority_camera_id", "estimate");
            var id = r.GetProperty("slot_id").GetString()!; DomainId.Validate(id);
            Require(r.GetProperty("parking_id").GetString() == e.ParkingId && seen.Add(id) && seen.Count <= 10000, "slot_scope");
            var state = r.GetProperty("state").GetString()!; var confirmed = r.GetProperty("confirmed_available").GetBoolean();
            Require(state is "free" or "occupied" or "unknown" && confirmed == (state == "free"), "slot_qualification");
            if (confirmed) free++;
            var authority = r.GetProperty("authority_camera_id").GetString();
            Require(authority is null || sourceCameras.ContainsKey(authority), "slot_authority");
            DateTime? deadline = r.GetProperty("valid_until").ValueKind == JsonValueKind.Null ? null : Time(r.GetProperty("valid_until").GetString()!);
            Require(state == "unknown" ? deadline is null : deadline > effective && authority is not null && sourceCameras[authority].GetProperty("trust_mode").GetString() == "qualified", "slot_deadline_trust");
            string? estimateState = null, estimateStatus = null; DateTime? estimateDeadline = null;
            if (r.TryGetProperty("estimate", out var estimate) && estimate.ValueKind != JsonValueKind.Null)
            {
                Fields(estimate, "state status trust_mode camera_id configuration_revision configuration_sha256 session_id valid_until", "");
                estimateState = estimate.GetProperty("state").GetString(); estimateStatus = estimate.GetProperty("status").GetString();
                Require(estimateState is "free" or "occupied" && estimateStatus is "confirmed" or "held" && estimate.GetProperty("trust_mode").GetString() == "demonstration", "estimate_qualification");
                var ec = e.Cameras.SingleOrDefault(x => x.Camera.CameraId == estimate.GetProperty("camera_id").GetString());
                Require(ec is not null && ec.SessionId == estimate.GetProperty("session_id").GetString() && ec.Configuration.Revision == (ulong)Integer(estimate.GetProperty("configuration_revision")) && Convert.ToHexStringLower(ec.Configuration.Sha256.Span) == estimate.GetProperty("configuration_sha256").GetString(), "estimate_pin");
                Require(sourceCameras[ec!.Camera.CameraId].GetProperty("trust_mode").GetString() == "demonstration", "estimate_trust");
                estimateDeadline = Time(estimate.GetProperty("valid_until").GetString()!);
                Require(estimateDeadline > effective, "estimate_deadline");
            }
            rows.Add(new(id, state, deadline, authority, "observed", estimateState, estimateDeadline, estimateStatus));
        }
        Require(Integer(s.GetProperty("confirmed_free")) == free && rows.Count > 0, "confirmed_count");
        if (e.SourceEvent.EventType == "runtime_stopped") Require(rows.All(r => r.State == "unknown" && r.EstimateState is null), "terminal_snapshot");
        if (s.TryGetProperty("routing", out var routing)) RoutingDocument(routing, e, rows);
        return new(e, wire, hash, published, effective, clock!, rows.ToArray(),mode!,sourceCameras.ToDictionary(x=>x.Key,x=>x.Value.GetProperty("trust_mode").GetString()!,StringComparer.Ordinal));
    }
    public static void Policy(ValidatedPublication p, IntegrationPolicy policy)
    {
        var e = p.Envelope;
        Require(e.ParkingId == policy.ParkingId && e.Map.Id == policy.MapId && e.Map.Revision == (ulong)policy.MapRevision && Convert.ToHexStringLower(e.Map.Sha256.Span) == policy.MapSha256 && p.Mode == policy.Mode && e.SourceClass.ToString().ToLowerInvariant() == policy.SourceClass, "deployment_policy");
        Require(e.Cameras.Count == policy.Cameras.Length && p.Slots.Length == policy.Slots.Length, "deployment_set");
        foreach (var c in e.Cameras)
        {
            var expected = policy.Cameras.SingleOrDefault(x => x.CameraId == c.Camera.CameraId);
            Require(expected is not null && c.Configuration.Revision == (ulong)expected.Revision && Convert.ToHexStringLower(c.Configuration.Sha256.Span) == expected.Sha256 && p.CameraTrust[c.Camera.CameraId] == expected.TrustMode, "deployment_camera");
        }
        var slots = policy.Slots.ToDictionary(x => x.SlotId, StringComparer.Ordinal);
        foreach (var row in p.Slots) Require(slots.TryGetValue(row.SlotId, out var expected) && expected.AuthorityCameraId == row.CameraId, "deployment_slot");
    }
    public static DateTime Time(string value)
    {
        Require(value.Length <= 40 && Offset().IsMatch(value) && DateTimeOffset.TryParse(value, CultureInfo.InvariantCulture, DateTimeStyles.None, out _), "invalid_time");
        var parsed = DateTimeOffset.Parse(value, CultureInfo.InvariantCulture).UtcDateTime;
        Require(parsed.Ticks % 10 == 0, "source_time_microsecond_precision");
        return parsed;
    }
    public static void Require([System.Diagnostics.CodeAnalysis.DoesNotReturnIf(false)] bool condition, string code) { if (!condition) throw new InvalidDataException(code); }
    static int Integer(JsonElement e) { Require(e.ValueKind == JsonValueKind.Number && !e.GetRawText().Contains('.') && !e.GetRawText().Contains('e', StringComparison.OrdinalIgnoreCase), "integer_type"); return e.GetInt32(); }
    static void Pin(Pin pin) { DomainId.Validate(pin.Id); Require(pin.Revision is > 0 and <= int.MaxValue && pin.Sha256.Length == 32, "pin"); }
    static void CameraDocument(JsonElement camera, string mode)
    {
        Fields(camera, "parking_id camera_id session_id health trust_mode precision backend requested_device assets_sha256 counts latency_seconds source_clock latency_basis latency_window_capacity latency_window_samples coordinator_age_seconds frame_buffer_capacity decoder_in_progress_capacity queued_frames inflight_jobs maximum_inflight_jobs", "");
        foreach (var field in new[] { "health", "precision", "backend", "requested_device" }) Require(camera.GetProperty(field).GetString() is { Length: > 0 and <= 160 }, "camera_diagnostic_string");
        Require(SourceMap.Digest(camera.GetProperty("assets_sha256").GetString()!), "camera_assets_hash");
        var counts = camera.GetProperty("counts");
        Fields(counts, "dispatched completed failed expired discarded successful_inferences inference_errors gated decoded dropped skipped", "");
        foreach (var count in counts.EnumerateObject()) Require(count.Value.ValueKind == JsonValueKind.Number && count.Value.TryGetUInt64(out _), "camera_count_type");
        foreach (var name in new[] { "latency_seconds", "coordinator_age_seconds" })
        {
            var values = camera.GetProperty(name); Fields(values, "p50 p95 p99", "");
            foreach (var pair in values.EnumerateObject()) Require(pair.Value.ValueKind == JsonValueKind.Null || pair.Value.ValueKind == JsonValueKind.Number && pair.Value.TryGetDouble(out var n) && double.IsFinite(n) && n>=0, "camera_latency_type");
        }
        foreach (var name in new[] { "latency_window_capacity", "latency_window_samples", "frame_buffer_capacity", "decoder_in_progress_capacity", "queued_frames", "inflight_jobs", "maximum_inflight_jobs" }) Require(Integer(camera.GetProperty(name)) >= 0, "camera_capacity_type");
        Require(camera.GetProperty("latency_basis").GetString() == "dispatch_to_result", "latency_basis");
        var clock = camera.GetProperty("source_clock"); Fields(clock, "kind source_origin_pts coordinator_origin offset_seconds", "");
        Require(clock.GetProperty("kind").GetString() == (mode == "rtsp" ? "host_utc" : "pts"), "camera_clock_kind");
        _ = Time(clock.GetProperty("coordinator_origin").GetString()!);
        Require(clock.GetProperty("source_origin_pts").ValueKind == JsonValueKind.Number && double.IsFinite(clock.GetProperty("source_origin_pts").GetDouble()) && clock.GetProperty("source_origin_pts").GetDouble() >= 0 && clock.GetProperty("offset_seconds").ValueKind == JsonValueKind.Number && double.IsFinite(clock.GetProperty("offset_seconds").GetDouble()), "camera_clock_type");
    }
    static void RoutingDocument(JsonElement route, PublicationEnvelope envelope, List<SlotEvidence> slots)
    {
        Fields(route, "map_id map_revision as_of start status target route", "valid_until availability_trust_mode demonstration");
        Require(route.GetProperty("map_id").GetString() == envelope.Map.Id && Integer(route.GetProperty("map_revision")) == (int)envelope.Map.Revision, "routing_map");
        _ = Time(route.GetProperty("as_of").GetString()!); DomainId.Validate(route.GetProperty("start").GetString()!);
        var status = route.GetProperty("status").GetString(); Require(status is "route" or "no_route" or "no_available_slot", "routing_status");
        if (status != "route") { Require(route.EnumerateObject().Count() == 7 && route.GetProperty("target").ValueKind == JsonValueKind.Null && route.GetProperty("route").ValueKind == JsonValueKind.Null, "routing_empty"); return; }
        var target = route.GetProperty("target"); Fields(target, "parking_id slot_id", "");
        Require(target.GetProperty("parking_id").GetString() == envelope.ParkingId && slots.Any(s => s.SlotId == target.GetProperty("slot_id").GetString()), "routing_scope");
        _ = Time(route.GetProperty("valid_until").GetString()!);
        Require(route.GetProperty("availability_trust_mode").GetString() is "qualified" or "demonstration", "routing_trust"); _ = route.GetProperty("demonstration").GetBoolean();
        var path = route.GetProperty("route"); Fields(path, "nodes edges cost weight_units uses_proposed_roads", "");
        Require(path.GetProperty("cost").ValueKind == JsonValueKind.Number && double.IsFinite(path.GetProperty("cost").GetDouble()) && path.GetProperty("cost").GetDouble() >= 0 && path.GetProperty("weight_units").GetString() is { Length: > 0 and <= 160 }, "routing_cost");
        _ = path.GetProperty("uses_proposed_roads").GetBoolean();
        foreach (var name in new[] { "nodes", "edges" }) { var array = path.GetProperty(name); Require(array.GetArrayLength() <= 10000, "routing_limit"); foreach (var id in array.EnumerateArray()) DomainId.Validate(id.GetString()!); }
        // Routing remains private diagnostics. It is never a qualification source or a command.
    }
    static void Fields(JsonElement e, string required, string optional)
    {
        var fields = e.EnumerateObject().Select(x => x.Name).ToHashSet(StringComparer.Ordinal);
        var req = required.Split(' ', StringSplitOptions.RemoveEmptyEntries); var allow = req.Concat(optional.Split(' ', StringSplitOptions.RemoveEmptyEntries)).ToHashSet(StringComparer.Ordinal);
        Require(req.All(fields.Contains) && fields.IsSubsetOf(allow), "json_fields");
    }
    [GeneratedRegex("^[0-9a-f]{32}$")] private static partial Regex Hex32();
    [GeneratedRegex(@"^(0|[1-9][0-9]{0,11})$")] private static partial Regex DemoSuffix();
    [GeneratedRegex(@"^(0|[1-9][0-9]{0,11})/[0-9a-f]{32}/(0|[1-9][0-9]{0,11})$")] private static partial Regex LiveSuffix();
    [GeneratedRegex(@"T.*(Z|[+-][0-9]{2}:[0-9]{2})$")] private static partial Regex Offset();
}
