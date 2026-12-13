using System.Text.Json;
using Microsoft.EntityFrameworkCore.Storage;
using Npgsql;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Api.Modules.OccupancyHistory;
using Microsoft.EntityFrameworkCore;
using NetTopologySuite.Geometries;
using ParkVision.Api.Contracts;
using ParkVision.Api.Infrastructure;
namespace ParkVision.Api.Modules.Catalog;

public sealed record ParkingSettings(string ParkingId, string TimeZone, string? Address, Location? Location, bool Published);
public sealed record SectorSettings(string ParkingId, string Id, string Name);
public sealed record AreaSector(string ParkingId, string AreaId, string SectorId);
public sealed record ImportPlan(int SchemaVersion, string Audience, string Classification, ParkingSettings[] Parkings, SectorSettings[] Sectors, AreaSector[] AreaSectors, ParkVision.Api.Modules.Routing.RoutingConfiguration? Routing = null);
public static class MapImporter
{
    public static async Task<string> Import(CatalogDb db, byte[] source, byte[] settings, CancellationToken ct = default, bool authenticated = false)
    {
        var (map, plan) = Validate(source, settings, authenticated);
        var sha = WireJson.Hash(source); var planHash = WireJson.Hash(settings);
        var ownsTransaction = db.Database.CurrentTransaction is null;
        await using var owned = ownsTransaction ? await db.Database.BeginTransactionAsync(ct) : null;
        var tx = db.Database.CurrentTransaction!;
        await db.Database.ExecuteSqlRawAsync("SELECT pg_advisory_xact_lock(1347833137)", ct);
        var existing = await db.Maps.SingleOrDefaultAsync(x => x.Id == map.Id && x.Revision == map.Revision, ct);
        if (existing is not null)
        {
            if (existing.SourceSha256 != sha || !existing.SourceBytes.SequenceEqual(source) || await db.Revisions.AnyAsync(x => x.MapId == map.Id && x.MapRevision == map.Revision && x.ConfigurationSha256 != planHash, ct)) throw new InvalidDataException("Immutable map/configuration conflict.");
            if (ownsTransaction) await tx.CommitAsync(CancellationToken.None); return "duplicate";
        }
        // Prebuild both projections and enforce limits before any database mutation.
        var projections = map.Parkings.ToDictionary(p => p.Id, p => Project(map, p.Id, plan, sha));
        var wall = DateTime.UtcNow; var now = new DateTime(wall.Ticks / 10 * 10, DateTimeKind.Utc);
        var integration = new IntegrationTransaction((NpgsqlConnection)db.Database.GetDbConnection(), (NpgsqlTransaction)tx.GetDbTransaction());
        var historyActive = await CatalogHistory.Prepare(integration, map.Parkings.Select(p => p.Id).ToArray(), now, ct);
        var revisions = new Dictionary<string, int>(StringComparer.Ordinal); var parkings = new Dictionary<string, Parking>(StringComparer.Ordinal);
        foreach (var p in map.Parkings)
        {
            var parking = await db.Parkings.SingleOrDefaultAsync(x => x.Id == p.Id, ct);
            if (parking is null) { parking = new Parking { Id = p.Id, Name = p.Name }; db.Parkings.Add(parking); }
            var revision = (await db.Revisions.Where(x => x.ParkingId == p.Id).MaxAsync(x => (int?)x.Revision, ct) ?? 0) + 1;
            revisions[p.Id] = revision; parkings[p.Id] = parking;
        }
        db.Maps.Add(new MapRevision { Id = map.Id, Revision = map.Revision, SourceSchemaVersion = 1, SourceSha256 = sha, SourceBytes = source, Classification = plan.Classification, ImportedAt = now });
        await db.SaveChangesAsync(ct);
        foreach (var p in map.Parkings) db.Add(new MapParking { MapId = map.Id, Revision = map.Revision, ParkingId = p.Id });
        await db.SaveChangesAsync(ct);
        foreach (var p in map.Parkings) db.Revisions.Add(new CatalogRevision { ParkingId = p.Id, Revision = revisions[p.Id], EffectiveFrom = now, TimeZone = plan.Parkings.Single(x => x.ParkingId == p.Id).TimeZone, MapId = map.Id, MapRevision = map.Revision, ConfigurationSha256 = planHash });
        foreach (var f in map.Frames) db.Add(new MapFrame { MapId = map.Id, Revision = map.Revision, Id = f.Id, Kind = f.Kind, Units = f.Units, Axes = f.Axes, PrivateReference = f.Reference });
        foreach (var p in map.Parkings) foreach (var level in map.Areas.Where(a => a.ParkingId == p.Id && a.Level is not null).Select(a => a.Level!).Distinct()) db.Add(new Level { ParkingId = p.Id, ConfigurationRevision = revisions[p.Id], Id = level, Name = level });
        foreach (var s in plan.Sectors) db.Add(new Sector { ParkingId = s.ParkingId, ConfigurationRevision = revisions[s.ParkingId], Id = s.Id, Name = s.Name });
        foreach (var a in map.Areas) db.Add(new Area { ParkingId = a.ParkingId, ConfigurationRevision = revisions[a.ParkingId], Id = a.Id, Name = a.Name, LevelId = a.Level, SectorId = plan.AreaSectors.SingleOrDefault(x => x.ParkingId == a.ParkingId && x.AreaId == a.Id)?.SectorId, MapId = map.Id, MapRevision = map.Revision, FrameId = a.FrameId });
        var parkingIds = map.Parkings.Select(p => p.Id).ToArray();
        var knownSlots = (await db.Set<Slot>().Where(s => parkingIds.Contains(s.ParkingId)).Select(s => new { s.ParkingId, s.Id }).ToArrayAsync(ct)).Select(s => (s.ParkingId, s.Id)).ToHashSet();
        var knownCameras = (await db.Set<Camera>().Where(s => parkingIds.Contains(s.ParkingId)).Select(s => new { s.ParkingId, s.Id }).ToArrayAsync(ct)).Select(s => (s.ParkingId, s.Id)).ToHashSet();
        var areaById = map.Areas.ToDictionary(a => a.Id, StringComparer.Ordinal);
        var slotFeatures = map.Features.Where(f => f.Kind == "slot").ToDictionary(f => (areaById[f.AreaId].ParkingId, f.SlotId!));
        foreach (var s in map.Slots)
        {
            if (!knownSlots.Contains((s.ParkingId, s.Id))) db.Add(new Slot { ParkingId = s.ParkingId, Id = s.Id, Label = s.Label });
            slotFeatures.TryGetValue((s.ParkingId, s.Id), out var feature);
            db.Add(new SlotMembership { ParkingId = s.ParkingId, ConfigurationRevision = revisions[s.ParkingId], SlotId = s.Id, AreaId = feature?.AreaId });
        }
        foreach (var f in map.Features)
        {
            var a = map.Areas.Single(x => x.Id == f.AreaId); db.Add(new MapFeature { MapId = map.Id, Revision = map.Revision, Id = f.Id, ParkingId = a.ParkingId, ConfigurationRevision = revisions[a.ParkingId], AreaId = f.AreaId, Kind = f.Kind, SlotId = f.SlotId, Shape = f.Shape, CoordinatesJson = JsonSerializer.Serialize(f.Coordinates) });
            if (f.Kind is "entrance" or "exit") { var geographic = map.Frames.Single(x => x.Id == a.FrameId).Kind == "geographic"; db.Add(new AccessPoint { MapId = map.Id, MapRevision = map.Revision, ParkingId = a.ParkingId, ConfigurationRevision = revisions[a.ParkingId], Id = f.Id, Kind = f.Kind, AreaId = a.Id, FeatureId = f.Id, Status = authenticated ? "approved" : "proposed", Location = geographic && f.Shape == "Point" ? new Point(f.Coordinates[0][0], f.Coordinates[0][1]) { SRID = 4326 } : null }); }
        }
        foreach (var c in map.Cameras)
        {
            if (!knownCameras.Contains((c.ParkingId, c.CameraId))) db.Add(new Camera { ParkingId = c.ParkingId, Id = c.CameraId });
            db.Add(new CameraConfiguration { ParkingId = c.ParkingId, ConfigurationRevision = revisions[c.ParkingId], CameraId = c.CameraId, SourceRevision = c.ConfigurationRevision, SourceSha256 = c.ConfigurationSha256, PrivateJson = JsonSerializer.Serialize(c, WireJson.Options) });
        }
        foreach (var p in map.Parkings) { var (bytes, hash, geo) = projections[p.Id]; db.Projections.Add(new MapProjection { MapId = map.Id, Revision = map.Revision, ParkingId = p.Id, Audience = plan.Audience, RepresentationVersion = 1, RepresentationSha256 = hash, Bytes = bytes, GeoJsonBytes = geo }); }
        await db.SaveChangesAsync(ct);
        foreach (var p in map.Parkings) { var setting = plan.Parkings.Single(x => x.ParkingId == p.Id); var parking = parkings[p.Id]; parking.Name = p.Name; parking.TimeZone = setting.TimeZone; parking.Address = setting.Address; parking.Location = setting.Location is { } l ? new Point(l.Longitude, l.Latitude) { SRID = 4326 } : null; parking.Published = setting.Published; parking.Audience = plan.Audience; parking.MapId = map.Id; parking.MapRevision = map.Revision; parking.ConfigurationRevision = revisions[p.Id]; }
        await db.SaveChangesAsync(ct);
        if (historyActive) await CatalogHistory.Sync(integration, map.Parkings.Select(p => p.Id).ToArray(), ct);
        if (ownsTransaction) await tx.CommitAsync(CancellationToken.None); return "imported";
    }
    public static (SourceMap Map, ImportPlan Plan) Validate(byte[] source, byte[] settings, bool authenticated = false)
    {
        var map = SourceMap.Read(source); using var planDoc = WireJson.Parse(settings, 65536); var plan = JsonSerializer.Deserialize<ImportPlan>(settings, WireJson.Options) ?? throw new InvalidDataException("Missing import settings.");
        if (plan.SchemaVersion != 1 || ((plan.Audience != "demonstration" || plan.Classification is not ("recorded_demonstration" or "synthetic_fixture")) && !(authenticated && plan.Audience == "live" && plan.Classification == "operator_reviewed")) || !plan.Parkings.Select(x => x.ParkingId).Order().SequenceEqual(map.Parkings.Select(x => x.Id).Order())) throw new InvalidDataException("Explicit complete demonstration settings required.");
        foreach (var p in plan.Parkings) { if ((!p.TimeZone.Contains('/') && p.TimeZone != "UTC") || !TimeZoneInfo.TryFindSystemTimeZoneById(p.TimeZone, out _)) throw new InvalidDataException("IANA timezone required."); if (p.Location is { } l && (!double.IsFinite(l.Longitude) || !double.IsFinite(l.Latitude) || l.Longitude is < -180 or > 180 || l.Latitude is < -90 or > 90)) throw new InvalidDataException("Invalid catalog location."); }
        if (plan.Sectors.Select(x => (x.ParkingId, x.Id)).Distinct().Count() != plan.Sectors.Length || plan.AreaSectors.Select(x => (x.ParkingId, x.AreaId)).Distinct().Count() != plan.AreaSectors.Length) throw new InvalidDataException("Duplicate grouping.");
        foreach (var s in plan.Sectors) { DomainId.Validate(s.Id); if (!map.Parkings.Any(p => p.Id == s.ParkingId) || string.IsNullOrEmpty(s.Name)) throw new InvalidDataException("Invalid sector."); }
        foreach (var a in plan.AreaSectors) if (!map.Areas.Any(x => x.Id == a.AreaId && x.ParkingId == a.ParkingId) || !plan.Sectors.Any(x => x.ParkingId == a.ParkingId && x.Id == a.SectorId)) throw new InvalidDataException("Foreign grouping reference.");
        ParkVision.Api.Modules.Routing.RoutingValidation.Validate(plan.Routing,map);
        foreach (var p in map.Parkings) _ = Project(map, p.Id, plan, WireJson.Hash(source));
        return (map, plan);
    }
    static (byte[], string, byte[]?) Project(SourceMap m, string pid, ImportPlan plan, string sha)
    {
        var areas = m.Areas.Where(a => a.ParkingId == pid).ToArray(); var frameIds = areas.Select(a => a.FrameId).ToHashSet(StringComparer.Ordinal); var areaIds = areas.Select(a => a.Id).ToHashSet(StringComparer.Ordinal);
        var features = m.Features.Where(f => areaIds.Contains(f.AreaId)).Select(f => new PublicFeature(f.Id, pid, f.AreaId, f.Kind, f.Shape, f.Coordinates, f.SlotId, f.OrientationDeg, new PublicProvenance(f.Provenance.Status, f.Provenance.Extrapolated))).ToArray();
        var dto = new PublicMap(1, "parkvision_public_spatial_map", 1, 1, new MapRef(m.Id, m.Revision), sha, pid, plan.Audience, m.Frames.Where(f => frameIds.Contains(f.Id)).Select(f => new PublicFrame(f.Id, f.Kind, f.Units, f.Axes)).ToArray(), areas.Select(a => new PublicArea(a.Id, pid, a.FrameId, a.Name, a.Level, plan.AreaSectors.SingleOrDefault(x => x.ParkingId == pid && x.AreaId == a.Id)?.SectorId)).ToArray(), m.Slots.Where(s => s.ParkingId == pid).Select(s => new PublicSlot(pid, s.Id, s.Label)).ToArray(), features, null);
        var hash = WireJson.Hash(WireJson.Bytes(dto)); var bytes = WireJson.Bytes(dto with { RepresentationSha256 = hash });
        byte[]? geo = null;
        if (dto.Frames.Length > 0 && dto.Frames.All(f => f.Kind == "geographic"))
        {
            bool crosses = features.Any(f => f.Coordinates.Zip(f.Coordinates.Skip(1).Concat(f.Shape == "Polygon" ? f.Coordinates.Take(1) : [])).Any(pair => Math.Abs(pair.First[0] - pair.Second[0]) > 180));
            if (!crosses) geo = WireJson.Bytes(new { type = "FeatureCollection", parking_id = pid, map_id = m.Id, map_revision = m.Revision, audience = plan.Audience, features = features.Select(f => new { type = "Feature", id = f.Id, geometry = new { type = f.Shape, coordinates = GeoCoordinates(f) }, properties = new { parking_id = pid, map_id = m.Id, map_revision = m.Revision, area_id = f.AreaId, kind = f.Kind, slot_id = f.SlotId } }).ToArray() });
        }
        if (bytes.Length > 8 * 1024 * 1024 || geo?.Length > 8 * 1024 * 1024) throw new InvalidDataException("Public map exceeds size profile."); return (bytes, hash, geo);
    }
    static object GeoCoordinates(PublicFeature feature)
    {
        var points = feature.Coordinates;
        if (feature.Shape == "Polygon")
        {
            var area = points.Zip(points.Skip(1).Concat(points.Take(1))).Sum(p => p.First[0] * p.Second[1] - p.Second[0] * p.First[1]);
            if (area < 0) points = points.Reverse().ToArray(); return new[] { points.Concat(points.Take(1)).ToArray() };
        }
        return feature.Shape == "Point" ? points[0] : points;
    }

}
