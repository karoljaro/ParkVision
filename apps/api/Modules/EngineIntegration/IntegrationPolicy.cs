using System.Text.Json;
using ParkVision.Api.Contracts;

namespace ParkVision.Api.Modules.EngineIntegration;

public sealed record CameraGrant(string CameraId, string TrustMode, int Revision, string Sha256);
public sealed record SlotGrant(string SlotId, string? AuthorityCameraId);
// An administrator provisions this policy. Source claims never create a live grant.
public sealed record IntegrationPolicy(string ParkingId, string MapId, int MapRevision, string MapSha256,
    int ConfigurationRevision, string Mode, string SourceClass, CameraGrant[] Cameras, SlotGrant[] Slots)
{
    public static IntegrationPolicy Read(byte[] bytes)
    {
        using var doc = WireJson.Parse(bytes, 8 * 1024 * 1024);
        var p = JsonSerializer.Deserialize<IntegrationPolicy>(bytes, IntegrationJson.Options) ?? throw new InvalidDataException();
        DomainId.Validate(p.ParkingId); DomainId.Validate(p.MapId);
        if (p.MapRevision < 1 || p.ConfigurationRevision < 1 || !SourceMap.Digest(p.MapSha256) || p.Mode is not ("offline" or "paced" or "rtsp") || p.SourceClass is not ("live" or "demonstration" or "replay" or "test" or "historical") || p.Cameras.Length is < 1 or > 32 || p.Slots.Length is < 1 or > 10000) throw new InvalidDataException("policy_profile");
        if (p.Cameras.Select(c => c.CameraId).Distinct(StringComparer.Ordinal).Count() != p.Cameras.Length || p.Slots.Select(s => s.SlotId).Distinct(StringComparer.Ordinal).Count() != p.Slots.Length) throw new InvalidDataException("policy_duplicates");
        foreach (var c in p.Cameras) { DomainId.Validate(c.CameraId); if (c.TrustMode is not ("qualified" or "demonstration") || c.Revision < 1 || !SourceMap.Digest(c.Sha256)) throw new InvalidDataException("policy_camera"); }
        foreach (var s in p.Slots) { DomainId.Validate(s.SlotId); if (s.AuthorityCameraId is { } a && !p.Cameras.Any(c => c.CameraId == a)) throw new InvalidDataException("policy_authority"); }
        if (p.SourceClass == "live" && (p.Mode != "rtsp" || p.Cameras.Any(c => c.TrustMode != "qualified"))) throw new InvalidDataException("policy_live");
        return p;
    }
}
