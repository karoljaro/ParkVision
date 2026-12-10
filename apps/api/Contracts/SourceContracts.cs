using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;
using NetTopologySuite.Geometries;
namespace ParkVision.Api.Contracts;

public static class WireJson
{
    public static readonly JsonSerializerOptions Options = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower, UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow, RespectRequiredConstructorParameters = true, RespectNullableAnnotations = true };
    public static byte[] Bytes<T>(T value) => JsonSerializer.SerializeToUtf8Bytes(value, Options);
    public static string Hash(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));
    public static JsonDocument Parse(byte[] bytes, int limit = 8 * 1024 * 1024)
    {
        if (bytes.Length > limit) throw new InvalidDataException("Document too large.");
        var doc = JsonDocument.Parse(bytes, new JsonDocumentOptions { MaxDepth = 64 });
        try { Unique(doc.RootElement); return doc; } catch { doc.Dispose(); throw; }
    }
    static void Unique(JsonElement e)
    {
        if (e.ValueKind == JsonValueKind.Object) { var names = new HashSet<string>(StringComparer.Ordinal); foreach (var p in e.EnumerateObject()) { if (!names.Add(p.Name)) throw new InvalidDataException("Duplicate JSON key."); Unique(p.Value); } }
        if (e.ValueKind == JsonValueKind.Array) foreach (var v in e.EnumerateArray()) Unique(v);
        if (e.ValueKind == JsonValueKind.Number && (!e.TryGetDouble(out var d) || !double.IsFinite(d))) throw new InvalidDataException("Non-finite number.");
    }
}
public static class DomainId
{
    public static string Validate(string value)
    {
        var runes = value.EnumerateRunes().ToArray();
        if (runes.Length is < 1 or > 160 || value != value.Trim() || runes.Any(c => Rune.GetUnicodeCategory(c) is System.Globalization.UnicodeCategory.Control or System.Globalization.UnicodeCategory.Format or System.Globalization.UnicodeCategory.Surrogate or System.Globalization.UnicodeCategory.OtherNotAssigned or System.Globalization.UnicodeCategory.LineSeparator or System.Globalization.UnicodeCategory.ParagraphSeparator || (Rune.IsWhiteSpace(c) && c.Value != 32))) throw new InvalidDataException("Invalid domain ID."); return value;
    }
    public static string Encode(string id) => "~" + Convert.ToBase64String(Encoding.UTF8.GetBytes(Validate(id))).TrimEnd('=').Replace('+', '-').Replace('/', '_');
    public static string Decode(string token)
    {
        try { if (!token.StartsWith('~')) throw new FormatException(); var b = token[1..].Replace('-', '+').Replace('_', '/'); var s = new UTF8Encoding(false, true).GetString(Convert.FromBase64String(b.PadRight((b.Length + 3) / 4 * 4, '='))); if (Encode(s) != token) throw new FormatException(); return s; }
        catch (Exception e) when (e is FormatException or DecoderFallbackException) { throw new InvalidDataException("Invalid ID token."); }
    }
}
public sealed record SourceParking(string Id, string Name);
public sealed record SourceFrame(string Id, string Kind, string Units, string Axes, string Reference);
public sealed record SourceArea(string Id, string ParkingId, string FrameId, string Name, string? Level);
public sealed record SourceSlot(string ParkingId, string Id, string? Label);
public sealed record SourceProvenance(string Status, string Method, string Source, double? Confidence, string? ApprovalRef, bool Extrapolated);
public sealed record SourceFeature(string Id, string AreaId, string Kind, string Shape, double[][] Coordinates, string? SlotId, double? OrientationDeg, SourceProvenance Provenance);
public sealed record SourceProjection(string SlotId, double[][] Polygon);
public sealed record SourceTransform(string AreaId, double[][] Matrix, double[][] FitImage, double[][] FitMap, double[][] CheckImage, double[][] CheckMap);
public sealed record SourceCamera(string ParkingId, string CameraId, string[] AreaIds, int[] ImageSize, int ConfigurationRevision, string ConfigurationSha256, SourceProjection[] Projections, SourceTransform[] Transforms);
public sealed record SourceMap(int SchemaVersion, string Kind, string Id, int Revision, SourceParking[] Parkings, SourceFrame[] Frames, SourceArea[] Areas, SourceSlot[] Slots, SourceFeature[] Features, SourceCamera[] Cameras)
{
    public static SourceMap Read(byte[] bytes)
    {
        using var doc = WireJson.Parse(bytes); var top = doc.RootElement;
        if (top.GetProperty("schema_version").GetInt32() != 1 || top.GetProperty("kind").GetString() != "parkvision_spatial_map") throw new InvalidDataException("Unsupported Engine SpatialMap schema.");
        SourceMap m;
        try { m = JsonSerializer.Deserialize<SourceMap>(bytes, WireJson.Options) ?? throw new InvalidDataException(); m.Validate(); }
        catch (Exception e) when (e is JsonException or NullReferenceException or ArgumentException or KeyNotFoundException or InvalidOperationException) { throw new InvalidDataException("Invalid SpatialMap.", e); }
        return m;
    }
    void Validate()
    {
        DomainId.Validate(Id); if (Revision < 1 || Parkings.Length == 0 || Frames.Length == 0 || Areas.Length == 0 || Slots.Length > 10000 || Cameras.Length > 32) throw new InvalidDataException("Invalid map profile.");
        var ps = Index(Parkings, x => x.Id); var fs = Index(Frames, x => x.Id); var ars = Index(Areas, x => x.Id);
        var slots = Composite(Slots, x => (x.ParkingId, x.Id)); _ = Composite(Cameras, x => (x.ParkingId, x.CameraId)); _ = Index(Features, x => x.Id);
        foreach (var p in Parkings) if (string.IsNullOrEmpty(p.Name)) throw new InvalidDataException("Missing parking name.");
        foreach (var f in Frames) { var units = f.Kind switch { "image" => "pixel", "schematic" => "local_unit", "metric" => "metre", "geographic" => "degree", _ => throw new InvalidDataException("Unknown frame.") }; if (f.Units != units || string.IsNullOrEmpty(f.Reference) || !(f.Kind == "geographic" ? f.Axes == "longitude_latitude" && f.Reference == "EPSG:4326" : f.Kind == "image" ? f.Axes == "x_right_y_down" : f.Axes is "x_right_y_down" or "x_right_y_up")) throw new InvalidDataException("Invalid frame units/axes/reference."); }
        foreach (var a in Areas) if (!ps.ContainsKey(a.ParkingId) || !fs.ContainsKey(a.FrameId) || string.IsNullOrEmpty(a.Name)) throw new InvalidDataException("Unknown area scope.");
        foreach (var s in Slots) if (!ps.ContainsKey(s.ParkingId)) throw new InvalidDataException("Foreign slot.");
        var positioned = new HashSet<(string, string)>();
        foreach (var f in Features)
        {
            if (!ars.TryGetValue(f.AreaId, out var a) || f.Kind is not ("slot" or "boundary" or "driveable" or "lane" or "entrance" or "exit" or "obstacle" or "connection")) throw new InvalidDataException("Invalid feature.");
            Geometry(f.Coordinates, f.Shape); if (fs[a.FrameId].Kind == "geographic" && f.Coordinates.Any(p => p[0] is < -180 or > 180 || p[1] is < -90 or > 90)) throw new InvalidDataException("Invalid WGS84.");
            if (f.OrientationDeg is { } angle && (angle < 0 || angle >= 180)) throw new InvalidDataException("Invalid orientation.");
            if (f.Kind == "slot" ? f.SlotId is null || !slots.Contains((a.ParkingId, f.SlotId)) || !positioned.Add((a.ParkingId, f.SlotId)) || f.Shape != "Polygon" : f.SlotId is not null) throw new InvalidDataException("Invalid slot geometry binding.");
            var p = f.Provenance; if (p.Status is not ("detected" or "inferred" or "operator_approved") || string.IsNullOrEmpty(p.Method) || string.IsNullOrEmpty(p.Source) || p.Confidence is < 0 or > 1 || (p.Status == "operator_approved" ? string.IsNullOrEmpty(p.ApprovalRef) : p.ApprovalRef is not null)) throw new InvalidDataException("Invalid provenance.");
        }
        foreach (var c in Cameras)
        {
            if (!ps.ContainsKey(c.ParkingId) || c.AreaIds.Length == 0 || c.AreaIds.Distinct().Count() != c.AreaIds.Length || c.AreaIds.Any(id => !ars.ContainsKey(id) || ars[id].ParkingId != c.ParkingId) || c.ImageSize.Length != 2 || c.ImageSize.Any(x => x < 2) || c.ConfigurationRevision < 1 || !Digest(c.ConfigurationSha256)) throw new InvalidDataException("Invalid camera scope/pin.");
            var projected = new HashSet<string>(); foreach (var p in c.Projections) { if (!slots.Contains((c.ParkingId, p.SlotId)) || !projected.Add(p.SlotId)) throw new InvalidDataException("Invalid camera slot."); Geometry(p.Polygon, "Polygon"); if (p.Polygon.Any(x => x.Any(v => v < 0 || v > 1))) throw new InvalidDataException("Invalid image projection."); }
            var transformed = new HashSet<string>(); foreach (var t in c.Transforms) { if (!c.AreaIds.Contains(t.AreaId) || !transformed.Add(t.AreaId) || fs[ars[t.AreaId].FrameId].Kind is not ("schematic" or "metric") || t.Matrix.Length != 3 || t.Matrix.Any(x => x.Length != 3) || t.FitImage.Length < 4 || t.CheckImage.Length < 1 || t.FitImage.Length != t.FitMap.Length || t.CheckImage.Length != t.CheckMap.Length) throw new InvalidDataException("Invalid transform declaration."); foreach (var pair in t.FitImage.Concat(t.CheckImage)) if (pair.Length != 2 || pair[0] < 0 || pair[0] > c.ImageSize[0] - 1 || pair[1] < 0 || pair[1] > c.ImageSize[1] - 1) throw new InvalidDataException("Control outside image."); }
        }
    }
    static Dictionary<string, T> Index<T>(IEnumerable<T> rows, Func<T, string> key) { var d = new Dictionary<string, T>(StringComparer.Ordinal); foreach (var row in rows) if (!d.TryAdd(DomainId.Validate(key(row)), row)) throw new InvalidDataException("Duplicate ID."); return d; }
    static HashSet<(string, string)> Composite<T>(IEnumerable<T> rows, Func<T, (string, string)> key) { var d = new HashSet<(string, string)>(); foreach (var row in rows) { var (p, id) = key(row); if (!d.Add((DomainId.Validate(p), DomainId.Validate(id)))) throw new InvalidDataException("Duplicate composite ID."); } return d; }
    public static bool Digest(string s) => s.Length == 64 && s.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f');
    static void Geometry(double[][] ps, string shape)
    {
        if (ps.Length == 0 || ps.Any(p => p.Length != 2 || p.Any(v => !double.IsFinite(v)))) throw new InvalidDataException("Invalid coordinates.");
        var cs = ps.Select(p => new Coordinate(p[0], p[1])).ToArray();
        if (shape == "Polygon") { if (ps.Length < 3 || cs[0].Equals2D(cs[^1])) throw new InvalidDataException("Expected open source polygon."); var poly = new Polygon(new LinearRing([.. cs, cs[0]])); if (!poly.IsValid || poly.Area <= 0) throw new InvalidDataException("Invalid polygon."); }
        else if (shape == "LineString") { if (cs.Length < 2 || cs.Zip(cs.Skip(1)).Any(x => x.First.Equals2D(x.Second))) throw new InvalidDataException("Invalid line."); }
        else if (shape != "Point" || cs.Length != 1) throw new InvalidDataException("Invalid shape.");
    }
}
public sealed record PublicationIdentity(string RunId, ulong EventIndex);

public static class RuntimeSource
{
    public static PublicationIdentity? Identity(JsonElement s, bool allowLegacy = true)
    {
        var version = s.GetProperty("schema_version").GetInt32();
        if (version == 1 && allowLegacy)
        {
            if (s.TryGetProperty("publication", out _)) throw new InvalidDataException("Legacy identity is not supported.");
            return null;
        }
        if (version != 2) throw new InvalidDataException("Unsupported runtime schema.");
        var p = s.GetProperty("publication");
        if (p.ValueKind != JsonValueKind.Object || p.EnumerateObject().Count() != 2) throw new InvalidDataException("Invalid publication identity.");
        var run = p.GetProperty("run_id").GetString();
        if (run is null || run.Length != 32 || run.Any(c => c is not (>= '0' and <= '9' or >= 'a' and <= 'f')) || run != s.GetProperty("run_id").GetString()) throw new InvalidDataException("Conflicting publication run_id.");
        return new(run, Index(p.GetProperty("event_index")));
    }

    static ulong Index(JsonElement value)
    {
        var text = value.ValueKind == JsonValueKind.String ? value.GetString() : null;
        if (text is null || text.Length is < 1 or > 20 || text.Any(c => c is < '0' or > '9') || (text.Length > 1 && text[0] == '0') || !ulong.TryParse(text, System.Globalization.NumberStyles.None, System.Globalization.CultureInfo.InvariantCulture, out var index)) throw new InvalidDataException("Invalid publication event_index.");
        return index;
    }

    public static void Validate(byte[] bytes)
    {
        try
        {
            using var doc = WireJson.Parse(bytes, 4 * 1024 * 1024); var s = doc.RootElement;
            if (s.GetProperty("kind").GetString() != "parkvision_multi_camera") throw new InvalidDataException("Unsupported runtime kind.");
            _ = Identity(s);
            DomainId.Validate(s.GetProperty("map_id").GetString()!);
            var ids = new HashSet<(string, string)>(); foreach (var row in s.GetProperty("slots").EnumerateArray()) { if (!ids.Add((DomainId.Validate(row.GetProperty("parking_id").GetString()!), DomainId.Validate(row.GetProperty("slot_id").GetString()!)))) throw new InvalidDataException("Duplicate slot."); var state = row.GetProperty("state").GetString(); if (state is not ("free" or "occupied" or "unknown") || (row.GetProperty("confirmed_available").GetBoolean() && state != "free")) throw new InvalidDataException("Invalid qualification."); }
            var cameras = new HashSet<(string, string)>(); foreach (var c in s.GetProperty("cameras").EnumerateArray()) if (!cameras.Add((DomainId.Validate(c.GetProperty("parking_id").GetString()!), DomainId.Validate(c.GetProperty("camera_id").GetString()!)))) throw new InvalidDataException("Duplicate camera.");
        }
        catch (Exception e) when (e is JsonException or KeyNotFoundException or InvalidOperationException or FormatException or OverflowException) { throw new InvalidDataException("Invalid runtime publication.", e); }
    }

    public static void ValidateJournal(byte[] bytes, byte[]? currentSnapshot = null)
    {
        try
        {
            using var doc = WireJson.Parse(bytes); var e = doc.RootElement; var s = e.GetProperty("snapshot");
            if (e.GetProperty("event").ValueKind != JsonValueKind.String || string.IsNullOrEmpty(e.GetProperty("event").GetString())) throw new InvalidDataException("Invalid journal event type.");
            Validate(Encoding.UTF8.GetBytes(s.GetRawText()));
            if (e.GetProperty("schema_version").GetInt32() != s.GetProperty("schema_version").GetInt32()) throw new InvalidDataException("Conflicting journal schema.");
            var identity = Identity(s);
            if (identity is not null && identity.EventIndex != Index(e.GetProperty("event_index"))) throw new InvalidDataException("Conflicting journal index.");
            if (identity is null && (e.GetProperty("event_index").ValueKind != JsonValueKind.Number || !e.GetProperty("event_index").TryGetUInt64(out _))) throw new InvalidDataException("Invalid legacy journal index.");
            if (currentSnapshot is not null)
            {
                Validate(currentSnapshot);
                using var current = WireJson.Parse(currentSnapshot);
                if (!JsonElement.DeepEquals(s, current.RootElement)) throw new InvalidDataException("Conflicting journal snapshot.");
            }
        }
        catch (Exception e) when (e is JsonException or KeyNotFoundException or InvalidOperationException or FormatException or OverflowException) { throw new InvalidDataException("Invalid runtime journal.", e); }
    }
}
