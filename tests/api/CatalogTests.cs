using Xunit;
using System.Net;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Configuration;
using Npgsql;
using ParkVision.Api.Contracts;
using ParkVision.Api.Infrastructure;
using ParkVision.Api.Modules.Catalog;
namespace ParkVision.Api.Tests;

public sealed class CatalogFixture : IAsyncLifetime
{
    public WebApplicationFactory<Program> Factory { get; private set; } = null!;
    public HttpClient Client { get; private set; } = null!;
    public static readonly string Pid = "test/Łódź A #?%\\x";
    public static byte[] Fixture(string name) => File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "fixtures", name));
    public static CatalogDb Db() => new CatalogDbFactory().CreateDbContext([]);
    public async Task InitializeAsync()
    {
        await using var db = Db(); await db.Database.MigrateAsync();
        await MapImporter.Import(db, Fixture("two-independent-parkings.spatialmap.json"), Fixture("demo-import.json")); db.ChangeTracker.Clear();
        await MapImporter.Import(db, Fixture("synthetic.spatialmap.json"), Fixture("synthetic-import.json"));
        db.ChangeTracker.Clear(); await MapImporter.Import(db, Fixture("synthetic-geographic.spatialmap.json"), Fixture("synthetic-geographic-import.json"));
        var publicConnection = Environment.GetEnvironmentVariable("PARKVISION_PUBLIC_CONNECTION") ?? throw new InvalidOperationException("Read-only PostgreSQL application role required.");
        Factory = new WebApplicationFactory<Program>().WithWebHostBuilder(b => b.ConfigureAppConfiguration((_, c) => c.AddInMemoryCollection(new Dictionary<string, string?> { { "Catalog:Audience", "demonstration" }, { "Catalog:DataProtectionPath", Path.Combine(Path.GetTempPath(), "parkvision-test-keys") }, { "ConnectionStrings:Catalog", publicConnection } })));
        Client = Factory.CreateClient();
    }
    public Task DisposeAsync() { Client?.Dispose(); Factory?.Dispose(); return Task.CompletedTask; }
}
public class CatalogTests(CatalogFixture f) : IClassFixture<CatalogFixture>
{
    [Fact]
    public async Task SseCacheMissChecksVisibilityWithoutPublishingSnapshot()
    {
        var config=new ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string,string?>{
            ["Integration:Enabled"]="true",["ConnectionStrings:Integration"]=Environment.GetEnvironmentVariable("PARKVISION_PUBLIC_CONNECTION")}).Build();
        var services=f.Factory.Services;
        var protection=Microsoft.Extensions.DependencyInjection.ServiceProviderServiceExtensions.GetRequiredService<Microsoft.AspNetCore.DataProtection.IDataProtectionProvider>(services);
        var lifetime=Microsoft.Extensions.DependencyInjection.ServiceProviderServiceExtensions.GetRequiredService<Microsoft.Extensions.Hosting.IHostApplicationLifetime>(services);
        var stream=typeof(ParkVision.Api.Modules.Availability.AvailabilityEndpoints).GetMethod("Stream",System.Reflection.BindingFlags.NonPublic|System.Reflection.BindingFlags.Static)!;
        foreach(var (id,audience,expected) in new[]{("missing","demonstration",404),("geo-hidden","demonstration",404),(CatalogFixture.Pid,"live",404),(CatalogFixture.Pid,"demonstration",503)})
        {
            await using var store=new ParkVision.Api.Modules.Availability.AvailabilityStore(config,services,new CatalogOptions(audience),protection);
            var signals=new ParkVision.Api.Modules.Availability.AvailabilitySignals();
            var http=new Microsoft.AspNetCore.Http.DefaultHttpContext{RequestServices=services};http.Response.Body=new MemoryStream();
            await (Task)stream.Invoke(null,[DomainId.Encode(id),http,store,signals,new ParkVision.Api.Modules.Operations.OperationalState(),lifetime,config,null])!;
            Assert.Equal(expected,http.Response.StatusCode);
            Assert.False(signals.TryRead(id,out _));
            Assert.Contains(expected==404?"parking_not_found":"availability_worker_not_ready",Encoding.UTF8.GetString(((MemoryStream)http.Response.Body).ToArray()));
        }
    }
    static string ParkingPath(string id) => "/api/v1/parkings/" + DomainId.Encode(id);
    static string MapPath(string id, string map = "synthetic/map Łódź %?", int rev = 1) => CatalogEndpoints.MapUrl(id, map, rev);
    static JsonElement Json(string s) => JsonDocument.Parse(s).RootElement;
    [Fact]
    public async Task DemoCatalogAndEncodedDomainIds()
    {
        var body = Json(await f.Client.GetStringAsync("/api/v1/parkings?q=Synthetic%20same%20name&limit=1")); Assert.Single(body.GetProperty("items").EnumerateArray()); var next = body.GetProperty("next_cursor").GetString(); Assert.False(string.IsNullOrEmpty(next));
        var second = Json(await f.Client.GetStringAsync("/api/v1/parkings?q=Synthetic%20same%20name&limit=1&cursor=" + Uri.EscapeDataString(next!))); Assert.NotEqual(body.GetProperty("items")[0].GetProperty("id").GetString(), second.GetProperty("items")[0].GetProperty("id").GetString()); Assert.Equal(JsonValueKind.Null, second.GetProperty("next_cursor").ValueKind);
        var p = Json(await f.Client.GetStringAsync(ParkingPath(CatalogFixture.Pid))); Assert.Equal(CatalogFixture.Pid, p.GetProperty("id").GetString()); Assert.Equal("demonstration", p.GetProperty("quality").GetString()); Assert.Equal(0, p.GetProperty("coverage").GetProperty("fresh_qualified_slots").GetInt32());
        Assert.Equal(HttpStatusCode.BadRequest, (await f.Client.GetAsync("/api/v1/parkings/not-a-token")).StatusCode);
        Assert.Equal(HttpStatusCode.NotFound, (await f.Client.GetAsync(ParkingPath("missing"))).StatusCode);
    }
    [Fact]
    public async Task RadiusUsesPostgisMetresAndExcludesUnknownLocations()
    {
        var d = Json(await f.Client.GetStringAsync("/api/v1/parkings?longitude=17&latitude=51&radius_m=100&limit=1")); Assert.Single(d.GetProperty("items").EnumerateArray()); Assert.InRange(d.GetProperty("items")[0].GetProperty("distance_m").GetDouble(), 0, .01);
        var cursor = d.GetProperty("next_cursor").GetString(); Assert.NotNull(cursor);
        var next = Json(await f.Client.GetStringAsync("/api/v1/parkings?longitude=17&latitude=51&radius_m=100&limit=1&cursor=" + Uri.EscapeDataString(cursor!))); Assert.InRange(next.GetProperty("items")[0].GetProperty("distance_m").GetDouble(), 69, 71);
        var small = Json(await f.Client.GetStringAsync("/api/v1/parkings?longitude=17&latitude=51&radius_m=10")); Assert.Single(small.GetProperty("items").EnumerateArray());
    }
    [Theory]
    [InlineData("bbox=16.9,50.9,17.1,51.1", 2)]
    [InlineData("bbox=170,-80,-170,80", 2)]
    public async Task BboxAndAntimeridian(string query, int expected) { var d = Json(await f.Client.GetStringAsync("/api/v1/parkings?" + query)); Assert.Equal(expected, d.GetProperty("items").GetArrayLength()); }
    [Theory]
    [InlineData("16.9,50.9,17.1,51.1", "NO_SUCH_REVIEW_PARKING", 0)]
    [InlineData("170,-80,-170,80", "NO_SUCH_REVIEW_PARKING", 0)]
    [InlineData("16.9,50.9,17.1,51.1", "%", 0)]
    [InlineData("170,-80,-170,80", "%", 0)]
    [InlineData("16.9,50.9,17.1,51.1", "Synthetic same name", 2)]
    [InlineData("170,-80,-170,80", "geo-east", 1)]
    [InlineData("170,-80,-170,80", "geo-hidden", 0)]
    public async Task TextAndBboxFiltersIntersect(string bbox, string q, int expected)
    {
        var page = Json(await f.Client.GetStringAsync("/api/v1/parkings?bbox=" + bbox + "&q=" + Uri.EscapeDataString(q)));
        Assert.Equal(expected, page.GetProperty("items").GetArrayLength());
        Assert.Null(page.GetProperty("next_cursor").GetString());
    }
    [Theory]
    [InlineData("-180,-80,180,80", "Synthetic same name", "test/Łódź A #?%\\x", "test/東京 B")]
    [InlineData("170,-80,-170,80", "Geographic synthetic", "geo-east", "geo-west")]
    public async Task TextAndBboxFiltersSurvivePagination(string bbox, string q, string firstId, string secondId)
    {
        var url = "/api/v1/parkings?bbox=" + bbox + "&q=" + Uri.EscapeDataString(q) + "&limit=1";
        var first = Json(await f.Client.GetStringAsync(url));
        var cursor = first.GetProperty("next_cursor").GetString(); Assert.False(string.IsNullOrEmpty(cursor));
        var second = Json(await f.Client.GetStringAsync(url + "&cursor=" + Uri.EscapeDataString(cursor!)));
        var ids = first.GetProperty("items").EnumerateArray().Concat(second.GetProperty("items").EnumerateArray())
            .Select(p => p.GetProperty("id").GetString()).OrderBy(id => id, StringComparer.Ordinal).ToArray();
        Assert.Equal(new[] { firstId, secondId }.OrderBy(id => id, StringComparer.Ordinal), ids);
        Assert.Null(second.GetProperty("next_cursor").GetString());
        Assert.Equal(HttpStatusCode.BadRequest, (await f.Client.GetAsync(url.Replace(Uri.EscapeDataString(q), "changed-filter") + "&cursor=" + Uri.EscapeDataString(cursor!))).StatusCode);
    }
    [Theory]
    [InlineData("limit=abc")]
    [InlineData("limit=2147483648")]
    [InlineData("limit=")]
    [InlineData("limit=1.5")]
    [InlineData("longitude=garbage&latitude=51&radius_m=10")]
    [InlineData("longitude=17&latitude=garbage&radius_m=10")]
    [InlineData("longitude=17&latitude=51&radius_m=abc")]
    [InlineData("longitude=17&latitude=51&radius_m=2147483648")]
    [InlineData("limit=0")]
    public async Task InvalidParametersReturnProblemDetails(string query)
    {
        using var production = f.Factory.WithWebHostBuilder(b => b.UseEnvironment("Production"));
        using var client = production.CreateClient();
        var response = await client.GetAsync("/api/v1/parkings?" + query);
        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        var problem = Json(await response.Content.ReadAsStringAsync());
        Assert.Equal(400, problem.GetProperty("status").GetInt32());
        Assert.Equal("invalid_request", problem.GetProperty("code").GetString());
        Assert.False(string.IsNullOrWhiteSpace(problem.GetProperty("trace_id").GetString()));
    }
    [Theory]
    [InlineData("application/json")]
    [InlineData("application/problem+json")]
    [InlineData("text/plain")]
    public async Task BindingProblemRetainsCodeAndTraceIdForAcceptHeaders(string accept)
    {
        using var production = f.Factory.WithWebHostBuilder(b => b.UseEnvironment("Production"));
        using var client = production.CreateClient(); client.DefaultRequestHeaders.Accept.ParseAdd(accept);
        var response = await client.GetAsync("/api/v1/parkings?limit=abc");
        Assert.Equal(HttpStatusCode.BadRequest, response.StatusCode);
        Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        var problem = Json(await response.Content.ReadAsStringAsync());
        Assert.Equal("invalid_request", problem.GetProperty("code").GetString());
        Assert.False(string.IsNullOrWhiteSpace(problem.GetProperty("trace_id").GetString()));
    }
    public static IEnumerable<object[]> ProblemAcceptCases()
    {
        foreach (var accept in new[] { "application/json", "application/problem+json", "text/plain", "application/xml" })
            foreach (var path in new[] { "?limit=abc", "?limit=0", "?limit=101", "?bbox=NaN,0,1,1", "?q=", "?cursor=forged", "/raw" })
                yield return new object[] { path, accept };
    }
    [Theory]
    [MemberData(nameof(ProblemAcceptCases))]
    public async Task BindingAndValidationProblemsShareRequiredFields(string path, string accept)
    {
        using var production = f.Factory.WithWebHostBuilder(b => b.UseEnvironment("Production"));
        using var client = production.CreateClient(); client.DefaultRequestHeaders.Accept.ParseAdd(accept);
        var response = await client.GetAsync("/api/v1/parkings" + path);
        await AssertProblem(response, HttpStatusCode.BadRequest, "invalid_request");
    }
    [Theory]
    [InlineData("text/plain")]
    [InlineData("application/xml")]
    public async Task NotFoundAndConflictProblemsShareRequiredFields(string accept)
    {
        using var production = f.Factory.WithWebHostBuilder(b => b.UseEnvironment("Production"));
        using var client = production.CreateClient(); client.DefaultRequestHeaders.Accept.ParseAdd(accept);
        await AssertProblem(await client.GetAsync(ParkingPath("missing")), HttpStatusCode.NotFound, "parking_not_found");
        await AssertProblem(await client.GetAsync(MapPath("collingwood-hurontario", "two-independent-parkings") + "/geojson"), HttpStatusCode.Conflict, "georeference_unavailable");
        var first = Json(await client.GetStringAsync("/api/v1/parkings?limit=1"));
        var cursor = first.GetProperty("next_cursor").GetString()!;
        await using var db = CatalogFixture.Db(); var parking = await db.Parkings.SingleAsync(p => p.Id == CatalogFixture.Pid); var name = parking.Name;
        parking.Name += " cursor revision check"; await db.SaveChangesAsync();
        try { await AssertProblem(await client.GetAsync("/api/v1/parkings?limit=1&cursor=" + Uri.EscapeDataString(cursor)), HttpStatusCode.Conflict, "cursor_reset_required"); }
        finally { parking.Name = name; await db.SaveChangesAsync(); }
    }
    [Theory]
    [InlineData("text/plain")]
    [InlineData("application/xml")]
    public async Task UnavailableProblemsShareRequiredFields(string accept)
    {
        var connection = new NpgsqlConnectionStringBuilder(Environment.GetEnvironmentVariable("PARKVISION_PUBLIC_CONNECTION")) { Port = 1, Timeout = 1, CommandTimeout = 1 };
        using var unavailable = f.Factory.WithWebHostBuilder(b => b.UseEnvironment("Production").ConfigureAppConfiguration((_, c) => c.AddInMemoryCollection(new Dictionary<string, string?> { ["ConnectionStrings:Catalog"] = connection.ConnectionString })));
        using var client = unavailable.CreateClient(); client.DefaultRequestHeaders.Accept.ParseAdd(accept);
        await AssertProblem(await client.GetAsync("/health/ready"), HttpStatusCode.ServiceUnavailable, "service_unavailable");
        await AssertProblem(await client.GetAsync("/api/v1/parkings"), HttpStatusCode.ServiceUnavailable, "database_unavailable");
    }
    static async Task AssertProblem(HttpResponseMessage response, HttpStatusCode status, string code)
    {
        Assert.Equal(status, response.StatusCode);
        Assert.Equal("application/problem+json", response.Content.Headers.ContentType?.MediaType);
        var body = Json(await response.Content.ReadAsStringAsync());
        Assert.Equal((int)status, body.GetProperty("status").GetInt32());
        Assert.Equal(code, body.GetProperty("code").GetString());
        Assert.False(string.IsNullOrWhiteSpace(body.GetProperty("trace_id").GetString()));
    }
    [Theory]
    [InlineData("limit=0")]
    [InlineData("limit=101")]
    [InlineData("latitude=51")]
    [InlineData("longitude=NaN&latitude=51&radius_m=10")]
    [InlineData("longitude=181&latitude=51&radius_m=10")]
    [InlineData("bbox=0,0,1,1&longitude=0&latitude=0&radius_m=1")]
    [InlineData("bbox=1,2,3")]
    [InlineData("radius_m=0&longitude=0&latitude=0")]
    [InlineData("cursor=forged")]
    public async Task InvalidQueriesFail(string q) => Assert.Equal(HttpStatusCode.BadRequest, (await f.Client.GetAsync("/api/v1/parkings?" + q)).StatusCode);
    [Fact]
    public async Task CursorBoundToFiltersAndCatalogVersion()
    {
        var d = Json(await f.Client.GetStringAsync("/api/v1/parkings?limit=1")); var token = Uri.EscapeDataString(d.GetProperty("next_cursor").GetString()!);
        Assert.Equal(HttpStatusCode.BadRequest, (await f.Client.GetAsync("/api/v1/parkings?limit=2&cursor=" + token)).StatusCode);
        await using var db = CatalogFixture.Db(); var p = await db.Parkings.SingleAsync(x => x.Id == CatalogFixture.Pid); var old = p.Name; p.Name += " changed"; await db.SaveChangesAsync();
        try { Assert.Equal(HttpStatusCode.Conflict, (await f.Client.GetAsync("/api/v1/parkings?limit=1&cursor=" + token)).StatusCode); } finally { p.Name = old; await db.SaveChangesAsync(); }
    }
    [Fact]
    public async Task PublicProjectionAndEtagAreAudienceAndRepresentationScoped()
    {
        var response = await f.Client.GetAsync(MapPath(CatalogFixture.Pid)); response.EnsureSuccessStatusCode(); var bytes = await response.Content.ReadAsByteArrayAsync(); var body = Encoding.UTF8.GetString(bytes);
        Assert.DoesNotContain("private", body); Assert.DoesNotContain("password", body); Assert.DoesNotContain("reference", body); Assert.DoesNotContain("cameras", body); Assert.DoesNotContain("projections", body); Assert.DoesNotContain("source\"", body);
        var map = Json(body); Assert.Equal(CatalogFixture.Pid, map.GetProperty("parking_id").GetString()); Assert.Equal(2, map.GetProperty("frames").GetArrayLength()); Assert.All(map.GetProperty("features").EnumerateArray(), x => Assert.Equal(CatalogFixture.Pid, x.GetProperty("parking_id").GetString()));
        var etag = response.Headers.ETag!.ToString(); Assert.Contains(WireJson.Hash(bytes), etag); using var request = new HttpRequestMessage(HttpMethod.Get, MapPath(CatalogFixture.Pid)); request.Headers.TryAddWithoutValidation("If-None-Match", "\"unrelated\", W/" + etag); var cached = await f.Client.SendAsync(request); Assert.Equal(HttpStatusCode.NotModified, cached.StatusCode); Assert.Empty(await cached.Content.ReadAsByteArrayAsync()); Assert.Equal(etag, cached.Headers.ETag!.ToString());
        var other = await f.Client.GetAsync(MapPath("test/東京 B")); Assert.NotEqual(etag, other.Headers.ETag!.ToString());
    }
    [Fact]
    public async Task DemoDataNeverAppearsInDefaultLiveAudience()
    {
        using var live = new WebApplicationFactory<Program>().WithWebHostBuilder(b => b.ConfigureAppConfiguration((_, c) => c.AddInMemoryCollection(new Dictionary<string, string?> { { "Catalog:Audience", "live" }, { "ConnectionStrings:Catalog", Environment.GetEnvironmentVariable("PARKVISION_PUBLIC_CONNECTION") } })));
        using var client = live.CreateClient(); Assert.Empty(Json(await client.GetStringAsync("/api/v1/parkings")).GetProperty("items").EnumerateArray()); Assert.Equal(HttpStatusCode.NotFound, (await client.GetAsync(MapPath(CatalogFixture.Pid))).StatusCode);
    }
    [Fact]
    public async Task LocalMapsHaveNoGeographicExport()
    {
        var path = MapPath("collingwood-hurontario", "two-independent-parkings"); Assert.Equal(HttpStatusCode.Conflict, (await f.Client.GetAsync(path + "/geojson")).StatusCode);
        var d = Json(await f.Client.GetStringAsync(ParkingPath("collingwood-hurontario"))); Assert.Equal(JsonValueKind.Null, d.GetProperty("location").ValueKind);
    }
    [Fact]
    public async Task CompositeCameraAndSlotIdsAndHistorySurviveNextRevision()
    {
        await using var db = CatalogFixture.Db(); Assert.Equal(2, await db.Set<Camera>().CountAsync(x => x.Id == "same/camera 🅿")); Assert.Equal(2, await db.Set<Slot>().CountAsync(x => x.Id == "shared/slot 0"));
        var old = await db.Set<SlotMembership>().Where(x => x.ParkingId == CatalogFixture.Pid && x.ConfigurationRevision == 1).OrderBy(x => x.SlotId).Select(x => x.AreaId).ToArrayAsync();
        var n = JsonNode.Parse(CatalogFixture.Fixture("synthetic.spatialmap.json"))!; n["revision"] = 2; n["areas"]![0]!["level"] = "L-new"; var data = Encoding.UTF8.GetBytes(n.ToJsonString());
        var result = await MapImporter.Import(db, data, CatalogFixture.Fixture("synthetic-import.json")); Assert.Contains(result, new[] { "imported", "duplicate" });
        Assert.Equal(old, await db.Set<SlotMembership>().Where(x => x.ParkingId == CatalogFixture.Pid && x.ConfigurationRevision == 1).OrderBy(x => x.SlotId).Select(x => x.AreaId).ToArrayAsync()); Assert.Equal("L0", (await db.Set<Area>().SingleAsync(x => x.ParkingId == CatalogFixture.Pid && x.ConfigurationRevision == 1 && x.Id == "area-0-0")).LevelId); Assert.Equal("L-new", (await db.Set<Area>().SingleAsync(x => x.ParkingId == CatalogFixture.Pid && x.ConfigurationRevision == 2 && x.Id == "area-0-0")).LevelId);
        Assert.True((await f.Client.GetAsync(MapPath(CatalogFixture.Pid))).IsSuccessStatusCode);
    }
    [Fact]
    public async Task ImportedBytesImmutableAndConflictsRejected()
    {
        await using var db = CatalogFixture.Db(); var original = CatalogFixture.Fixture("two-independent-parkings.spatialmap.json"); Assert.Equal("duplicate", await MapImporter.Import(db, original, CatalogFixture.Fixture("demo-import.json")));
        var stored = await db.Maps.SingleAsync(x => x.Id == "two-independent-parkings" && x.Revision == 1); Assert.Equal(original, stored.SourceBytes); Assert.Equal(WireJson.Hash(original), stored.SourceSha256);
        var changed = JsonNode.Parse(original)!; changed["parkings"]![0]!["name"] = "tampered"; await Assert.ThrowsAsync<InvalidDataException>(() => MapImporter.Import(db, Encoding.UTF8.GetBytes(changed.ToJsonString()), CatalogFixture.Fixture("demo-import.json")));
        db.ChangeTracker.Clear(); await Assert.ThrowsAsync<PostgresException>(() => db.Database.ExecuteSqlRawAsync("UPDATE map_revisions SET \"Classification\"='tampered' WHERE \"Id\"='two-independent-parkings'"));
    }
    [Fact]
    public async Task PublicRoleCannotReadPrivateArtifactsOrMutateCatalog()
    {
        await using var c = new NpgsqlConnection(Environment.GetEnvironmentVariable("PARKVISION_PUBLIC_CONNECTION")); await c.OpenAsync();
        foreach (var sql in new[] { "SELECT * FROM map_revisions", "SELECT * FROM cameras", "SELECT * FROM camera_configurations", "SELECT * FROM map_frames", "UPDATE parkings SET \"Published\"=false" }) { await using var cmd = new NpgsqlCommand(sql, c); var ex = await Assert.ThrowsAsync<PostgresException>(() => cmd.ExecuteNonQueryAsync()); Assert.Equal("42501", ex.SqlState); }
    }
    [Fact]
    public async Task NoAnonymousMutationAndAvailabilityDefaultsToUnknown()
    {
        foreach (var path in new[] { "/api/v1/parkings", ParkingPath(CatalogFixture.Pid) + "/drafts" }) Assert.Contains((await f.Client.PostAsync(path, new StringContent("{}"))).StatusCode, new[] { HttpStatusCode.NotFound, HttpStatusCode.MethodNotAllowed });
        Assert.Equal(HttpStatusCode.ServiceUnavailable,(await f.Client.PostAsync("/api/v1/admin/parkings",new StringContent("{}"))).StatusCode); // M4 disabled in this catalog-only host.
        var availability=await f.Client.GetAsync(ParkingPath(CatalogFixture.Pid) + "/availability");availability.EnsureSuccessStatusCode();
        var snapshot=Json(await availability.Content.ReadAsStringAsync());Assert.Equal(0,snapshot.GetProperty("counts").GetProperty("free").GetInt32());
        Assert.All(snapshot.GetProperty("slots").EnumerateArray(),s=>Assert.False(s.GetProperty("qualified").GetBoolean()));
    }
    [Fact]
    public async Task GeographicExportKeepsFeatureIdentityRingsAndOpenLines()
    {
        var path = MapPath("geo-east", "synthetic-geographic"); var response = await f.Client.GetAsync(path + "/geojson"); response.EnsureSuccessStatusCode(); Assert.Equal("application/geo+json", response.Content.Headers.ContentType!.MediaType);
        var geo = Json(await response.Content.ReadAsStringAsync()); var polygon = geo.GetProperty("features").EnumerateArray().Single(x => x.GetProperty("id").GetString() == "geo-east-polygon"); var ring = polygon.GetProperty("geometry").GetProperty("coordinates")[0].EnumerateArray().Select(p => (X: p[0].GetDouble(), Y: p[1].GetDouble())).ToArray(); Assert.Equal(ring[0], ring[^1]); Assert.Equal(5, ring.Length); Assert.True(ring.Zip(ring.Skip(1)).Sum(p => p.First.X * p.Second.Y - p.Second.X * p.First.Y) > 0);
        var line = geo.GetProperty("features").EnumerateArray().Single(x => x.GetProperty("id").GetString() == "geo-east-line").GetProperty("geometry").GetProperty("coordinates"); Assert.Equal(3, line.GetArrayLength()); Assert.NotEqual(line[0].ToString(), line[2].ToString());
        Assert.All(geo.GetProperty("features").EnumerateArray(), x => { Assert.Equal("geo-east", x.GetProperty("properties").GetProperty("parking_id").GetString()); Assert.Equal("synthetic-geographic", x.GetProperty("properties").GetProperty("map_id").GetString()); });
        Assert.Equal(HttpStatusCode.NotFound, (await f.Client.GetAsync(MapPath("geo-hidden", "synthetic-geographic"))).StatusCode);
        var detail = Json(await f.Client.GetStringAsync(ParkingPath("geo-east"))); Assert.Equal(2, detail.GetProperty("entrances").GetArrayLength()); Assert.All(detail.GetProperty("entrances").EnumerateArray(), e => Assert.Equal("proposed", e.GetProperty("status").GetString()));
    }
    [Fact]
    public async Task BadSchemaAndForeignSlotFailWithoutPartialImport()
    {
        await using var db = CatalogFixture.Db(); var count = await db.Maps.CountAsync(); var n = JsonNode.Parse(CatalogFixture.Fixture("synthetic.spatialmap.json"))!; n["schema_version"] = 999;
        await Assert.ThrowsAsync<InvalidDataException>(() => MapImporter.Import(db, Encoding.UTF8.GetBytes(n.ToJsonString()), CatalogFixture.Fixture("synthetic-import.json")));
        n["schema_version"] = 1; n["features"]![0]!["slot_id"] = "foreign-slot";
        await Assert.ThrowsAsync<InvalidDataException>(() => MapImporter.Import(db, Encoding.UTF8.GetBytes(n.ToJsonString()), CatalogFixture.Fixture("synthetic-import.json"))); Assert.Equal(count, await db.Maps.CountAsync());
    }
    [Fact]
    public async Task SearchWildcardsAreLiteralAndMapHashExcludesOnlyHashField()
    {
        Assert.Empty(Json(await f.Client.GetStringAsync("/api/v1/parkings?q=%25")).GetProperty("items").EnumerateArray());
        var response = await f.Client.GetAsync(MapPath(CatalogFixture.Pid)); var bytes = await response.Content.ReadAsByteArrayAsync(); var typed = JsonSerializer.Deserialize<PublicMap>(bytes, WireJson.Options)!; Assert.Equal(typed.RepresentationSha256, WireJson.Hash(WireJson.Bytes(typed with { RepresentationSha256 = null })));
    }

    [Fact]
    public async Task MaximumUnicodeIdsRoundTripThroughHttpAndCompositeKeys()
    {
        // Synthetic identity stress; geometry copied from accepted fixture, never a new real parking claim.
        var source=SourceMap.Read(CatalogFixture.Fixture("two-independent-parkings.spatialmap.json"));
        var parking=string.Concat(Enumerable.Repeat("🅿",160));var mapId=string.Concat(Enumerable.Repeat("🗺",160));
        var cameraId=string.Concat(Enumerable.Repeat("📷",160));var slotId=string.Concat(Enumerable.Repeat("🚙",160));
        var oldParking="collingwood-hurontario";var areas=source.Areas.Where(a=>a.ParkingId==oldParking).ToArray();var areaIds=areas.Select(a=>a.Id).ToHashSet();var frameIds=areas.Select(a=>a.FrameId).ToHashSet();
        var oldSlot=source.Slots.First(s=>s.ParkingId==oldParking).Id;
        var stress=source with {Id=mapId,Parkings=[new SourceParking(parking,"Long Unicode ID synthetic fixture")],Areas=areas.Select(a=>a with{ParkingId=parking}).ToArray(),Frames=source.Frames.Where(x=>frameIds.Contains(x.Id)).ToArray(),Slots=source.Slots.Where(x=>x.ParkingId==oldParking).Select(x=>x with{ParkingId=parking,Id=x.Id==oldSlot?slotId:x.Id}).ToArray(),Features=source.Features.Where(x=>areaIds.Contains(x.AreaId)).Select(x=>x with{SlotId=x.SlotId==oldSlot?slotId:x.SlotId}).ToArray(),Cameras=source.Cameras.Where(x=>x.ParkingId==oldParking).Select(x=>x with{ParkingId=parking,CameraId=cameraId,Projections=x.Projections.Select(p=>p with{SlotId=p.SlotId==oldSlot?slotId:p.SlotId}).ToArray()}).ToArray()};
        var settings=new ImportPlan(1,"demonstration","synthetic_fixture",[new ParkingSettings(parking,"Etc/UTC",null,null,true)],[],[]);
        await using var db=CatalogFixture.Db();await MapImporter.Import(db,WireJson.Bytes(stress),WireJson.Bytes(settings));
        var detail=Json(await f.Client.GetStringAsync(ParkingPath(parking)));Assert.Equal(parking,detail.GetProperty("id").GetString());Assert.Equal(855,DomainId.Encode(parking).Length);
        var map=Json(await f.Client.GetStringAsync(detail.GetProperty("map_url").GetString()!));Assert.Equal(mapId,map.GetProperty("map").GetProperty("id").GetString());Assert.Contains(map.GetProperty("slots").EnumerateArray(),s=>s.GetProperty("id").GetString()==slotId);
        Assert.True(await db.Set<Camera>().AnyAsync(c=>c.ParkingId==parking&&c.Id==cameraId));
    }

}
