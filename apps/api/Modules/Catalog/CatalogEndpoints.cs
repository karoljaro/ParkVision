using System.Data;
using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.AspNetCore.DataProtection;
using Microsoft.EntityFrameworkCore;
using NetTopologySuite.Geometries;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.Availability;
using ParkVision.Api.Infrastructure;
namespace ParkVision.Api.Modules.Catalog;

public sealed record CatalogOptions(string Audience);
public sealed record CatalogCursor(string Filter, string CatalogVersion, string Id, string? Name, double? Distance);
public static class CatalogEndpoints
{
    public static void MapCatalog(this WebApplication app)
    {
        app.MapGet("/api/v1/parkings", List).WithName("listParkings").Produces<ParkingPage>().ProducesProblem(400).ProducesProblem(409).ProducesProblem(503);
        app.MapGet("/api/v1/parkings/{parkingId}", Detail).WithName("getParking").Produces<ParkingDto>().ProducesProblem(400).ProducesProblem(404).ProducesProblem(503);
        app.MapGet("/api/v1/parkings/{parkingId}/maps/{mapId}/revisions/{revision:int}", Map).WithName("getParkingMap").Produces<PublicMap>().Produces(304).ProducesProblem(400).ProducesProblem(404).ProducesProblem(503);
        app.MapGet("/api/v1/parkings/{parkingId}/maps/{mapId}/revisions/{revision:int}/geojson", GeoJson).WithName("getParkingGeoJson").Produces(200, contentType: "application/geo+json").Produces(304).ProducesProblem(400).ProducesProblem(404).ProducesProblem(409).ProducesProblem(503);
    }
    public static string MapUrl(string pid, string map, int rev) => $"/api/v1/parkings/{DomainId.Encode(pid)}/maps/{DomainId.Encode(map)}/revisions/{rev}";
    static IQueryable<Parking> Published(CatalogDb db, CatalogOptions o) => db.Parkings.AsNoTracking().Where(p => p.Published && p.Audience == o.Audience);
    static async Task<IResult> List(HttpContext http, CatalogDb db, CatalogOptions options, IDataProtectionProvider protection, AvailabilityStore availability, CancellationToken ct, string? q = null, string? bbox = null, double? longitude = null, double? latitude = null, int? radius_m = null, string? cursor = null, int limit = 30)
    {
        http.Response.Headers.CacheControl = "no-store";
        if (limit is < 1 or > 100 || q is { Length: 0 or > 200 } || cursor?.Length > 4096) throw new InvalidDataException("Invalid search bounds.");
        bool radius = longitude.HasValue || latitude.HasValue || radius_m.HasValue;
        if (radius && (bbox is not null || longitude is null || latitude is null || radius_m is null || !double.IsFinite(longitude.Value) || !double.IsFinite(latitude.Value) || longitude is < -180 or > 180 || latitude is < -90 or > 90 || radius_m is < 1 or > 50000)) throw new InvalidDataException("Invalid spatial query.");
        double[]? bounds = null;
        if (bbox is not null)
        {
            var parts = bbox.Split(','); if (parts.Length != 4 || parts.Any(x => !double.TryParse(x, NumberStyles.Float, CultureInfo.InvariantCulture, out var d) || !double.IsFinite(d))) throw new InvalidDataException("Invalid bbox.");
            bounds = parts.Select(x => double.Parse(x, CultureInfo.InvariantCulture)).ToArray(); if (bounds[0] is < -180 or > 180 || bounds[2] is < -180 or > 180 || bounds[1] is < -90 or > 90 || bounds[3] is < -90 or > 90 || bounds[1] > bounds[3]) throw new InvalidDataException("Invalid bbox ranges.");
        }
        var filter = WireJson.Hash(WireJson.Bytes(new { q, bounds, longitude, latitude, radius_m, limit, options.Audience }));
        var protector = protection.CreateProtector("ParkVision.CatalogCursor.v1", options.Audience);
        CatalogCursor? after = null;
        if (cursor is not null)
        {
            try { after = JsonSerializer.Deserialize<CatalogCursor>(protector.Unprotect(cursor), WireJson.Options); }
            catch (Exception e) when (e is CryptographicException or JsonException or FormatException) { throw new InvalidDataException("Invalid cursor."); }
            if (after is null || after.Filter != filter) throw new InvalidDataException("Cursor does not match filters.");
        }
        await using var tx = await db.Database.BeginTransactionAsync(IsolationLevel.RepeatableRead, ct);
        var query = Published(db, options);
        var catalogPins = await query.OrderBy(p => p.Id).Select(p => new { p.Id, p.Name, p.ConfigurationRevision, p.MapId, p.MapRevision, p.Audience, p.TimeZone, p.Address, p.Location }).ToArrayAsync(ct);
        var revision = WireJson.Hash(WireJson.Bytes(catalogPins.Select(p => new { p.Id, p.Name, p.ConfigurationRevision, p.MapId, p.MapRevision, p.Audience, p.TimeZone, p.Address, Longitude = p.Location?.X, Latitude = p.Location?.Y }).ToArray()));
        if (after is not null && after.CatalogVersion != revision) return Results.Problem(statusCode: 409, title: "cursor_reset_required");
        if (bounds is not null) { var minX = bounds[0]; var minY = bounds[1]; var maxX = bounds[2]; var maxY = bounds[3]; query = db.Parkings.FromSql($"SELECT * FROM parkings WHERE \"Location\" IS NOT NULL AND ST_Y(\"Location\"::geometry)>={minY} AND ST_Y(\"Location\"::geometry)<={maxY} AND (({minX}<={maxX} AND ST_X(\"Location\"::geometry)>={minX} AND ST_X(\"Location\"::geometry)<={maxX}) OR ({minX}>{maxX} AND (ST_X(\"Location\"::geometry)>={minX} OR ST_X(\"Location\"::geometry)<={maxX})))").AsNoTracking().Where(p => p.Published && p.Audience == options.Audience); }
        if (q is not null) { var pattern = "%" + q.Replace("\\", "\\\\").Replace("%", "\\%").Replace("_", "\\_") + "%"; query = query.Where(p => EF.Functions.ILike(p.Name, pattern, "\\")); }
        Point? origin = radius ? new Point(longitude!.Value, latitude!.Value) { SRID = 4326 } : null;
        if (origin is not null) query = query.Where(p => p.Location != null && p.Location.IsWithinDistance(origin, radius_m!.Value));
        IQueryable<Parking> sorted;
        if (origin is not null)
        {
            if (after is not null) { var dist = after.Distance ?? throw new InvalidDataException("Invalid distance cursor."); var id = after.Id; query = query.Where(p => p.Location!.Distance(origin) > dist || (p.Location!.Distance(origin) == dist && string.Compare(p.Id, id) > 0)); }
            sorted = query.OrderBy(p => p.Location!.Distance(origin)).ThenBy(p => p.Id);
        }
        else
        {
            if (after is not null) { var name = after.Name ?? throw new InvalidDataException("Invalid name cursor."); var id = after.Id; query = query.Where(p => string.Compare(p.Name, name) > 0 || (p.Name == name && string.Compare(p.Id, id) > 0)); }
            sorted = query.OrderBy(p => p.Name).ThenBy(p => p.Id);
        }
        var rows = await sorted.Take(limit + 1).Select(p => new { Parking = p, Distance = origin == null ? (double?)null : p.Location!.Distance(origin) }).ToArrayAsync(ct);
        var page = rows.Take(limit).ToArray(); var items = await Dtos(db, page.Select(row => (row.Parking, row.Distance)).ToArray(), availability, ct);
        string? next = null; if (rows.Length > limit) { var last = page[^1]; next = protector.Protect(JsonSerializer.Serialize(new CatalogCursor(filter, revision, last.Parking.Id, origin is null ? last.Parking.Name : null, last.Distance), WireJson.Options)); }
        await tx.CommitAsync(ct); return Results.Ok(new ParkingPage(items, next));
    }
    static async Task<IResult> Detail(string parkingId, HttpContext http, CatalogDb db, CatalogOptions o, AvailabilityStore availability, CancellationToken ct)
    {
        var id = DomainId.Decode(parkingId); http.Response.Headers.CacheControl = "no-store";
        await using var tx = await db.Database.BeginTransactionAsync(IsolationLevel.RepeatableRead, ct);
        var p = await Published(db, o).SingleOrDefaultAsync(p => p.Id == id, ct); if (p is null) return Results.Problem(statusCode: 404, title: "parking_not_found");
        var result = await Dtos(db, [(p, null)], availability, ct); await tx.CommitAsync(ct); return Results.Ok(result[0]);
    }

    static async Task<ParkingDto[]> Dtos(CatalogDb db, (Parking Parking, double? Distance)[] rows, AvailabilityStore availability, CancellationToken ct)
    {
        var ids = rows.Select(x => x.Parking.Id).ToArray();
        var counts = await db.Set<SlotMembership>().Where(x => ids.Contains(x.ParkingId) && db.Parkings.Any(p => p.Id == x.ParkingId && p.ConfigurationRevision == x.ConfigurationRevision)).GroupBy(x => x.ParkingId).Select(g => new { ParkingId = g.Key, Total = g.Count() }).ToDictionaryAsync(x => x.ParkingId, x => x.Total, ct);
        var access = await db.Set<AccessPoint>().Where(x => ids.Contains(x.ParkingId) && db.Parkings.Any(p => p.Id == x.ParkingId && p.ConfigurationRevision == x.ConfigurationRevision && (p.Audience == "demonstration" || x.Status == "approved"))).OrderBy(x => x.Id).ToArrayAsync(ct);
        var states = new Dictionary<string, AvailabilitySnapshot?>(StringComparer.Ordinal);
        foreach(var row in rows) states[row.Parking.Id]=(await availability.Read(row.Parking.Id,ct))?.Snapshot;
        return rows.Select(row =>
        {
            var p = row.Parking;
            var entrances = access.Where(x => x.ParkingId == p.Id).Select(x => new Entrance(x.Id, x.Kind, x.Status, x.AreaId, x.Location == null ? null : new Location(x.Location.X, x.Location.Y))).ToArray();
            var state=states[p.Id];
            // Catalog uses its pinned transaction. A concurrent configuration
            // change cannot attach a newer availability to an older map DTO.
            if(state?.ConfigurationRevision!=p.ConfigurationRevision||state?.Map?.Id!=p.MapId||state?.Map?.Revision!=p.MapRevision)state=null;
            if(state is not null)state=AvailabilityProjection.At(state,availability.Now);
            return new ParkingDto(p.Id, p.Name, p.TimeZone, p.Address, p.Location is null ? null : new Location(p.Location.X, p.Location.Y), row.Distance, p.MapId is null ? null : new MapRef(p.MapId, p.MapRevision!.Value), state?.Coverage ?? new Coverage(counts.GetValueOrDefault(p.Id), 0, 0), entrances, p.ConfigurationRevision?.ToString(CultureInfo.InvariantCulture) ?? "0", state?.Quality ?? (p.Audience == "demonstration" ? "demonstration" : "unavailable"), p.MapId is null ? null : MapUrl(p.Id, p.MapId, p.MapRevision!.Value), state?.Counts);
        }).ToArray();
    }
    static Task<IResult> Map(string parkingId, string mapId, int revision, HttpContext http, CatalogDb db, CatalogOptions o, CancellationToken ct) => Representation(parkingId, mapId, revision, false, http, db, o, ct);
    static Task<IResult> GeoJson(string parkingId, string mapId, int revision, HttpContext http, CatalogDb db, CatalogOptions o, CancellationToken ct) => Representation(parkingId, mapId, revision, true, http, db, o, ct);
    static async Task<IResult> Representation(string parkingId, string mapId, int revision, bool geo, HttpContext http, CatalogDb db, CatalogOptions o, CancellationToken ct)
    {
        var pid = DomainId.Decode(parkingId); var mid = DomainId.Decode(mapId); if (revision < 1) throw new InvalidDataException("Revision must be positive.");
        // Check visibility in the same SQL statement as the scoped projection.
        var projection = await (from m in db.Projections.AsNoTracking() join p in Published(db, o) on m.ParkingId equals p.Id where m.ParkingId == pid && m.MapId == mid && m.Revision == revision && m.Audience == o.Audience select m).SingleOrDefaultAsync(ct);
        if (projection is null) return Results.Problem(statusCode: 404, title: "map_not_found");
        var bytes = geo ? projection.GeoJsonBytes : projection.Bytes;
        if (bytes is null) return Results.Problem(statusCode: 409, title: "georeference_unavailable");
        var etag = "\"pvm1-" + o.Audience + "-" + WireJson.Hash(bytes) + "\"";
        http.Response.Headers.ETag = etag; http.Response.Headers.CacheControl = "private, max-age=0, must-revalidate";
        try { if (http.Request.GetTypedHeaders().IfNoneMatch?.Any(x => x.Tag.Value == "*" || x.Tag.Value == etag) == true) return Results.StatusCode(304); }
        catch (FormatException) { throw new InvalidDataException("Invalid If-None-Match."); }
        return Results.Bytes(bytes, geo ? "application/geo+json" : "application/json");
    }
}
