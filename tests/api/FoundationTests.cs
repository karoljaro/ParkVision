using Xunit;
using Npgsql;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.EntityFrameworkCore;
using ParkVision.Api.Infrastructure;
namespace ParkVision.Api.Tests;

public class FoundationTests
{
    public FoundationTests() { using var db = new CatalogDbFactory().CreateDbContext([]); db.Database.Migrate(); }
    public static string Connection => Environment.GetEnvironmentVariable("ConnectionStrings__Catalog") ?? throw new InvalidOperationException("Real PostGIS DB required; no fallback.");
    [Fact]
    public async Task PostgisMetresAndMigration()
    {
        await using var db = new CatalogDbFactory().CreateDbContext([]);
        await db.Database.MigrateAsync(); await db.Database.MigrateAsync();
        Assert.Empty(await db.Database.GetPendingMigrationsAsync());
        await using var c = new NpgsqlConnection(Connection); await c.OpenAsync();
        await using var cmd = new NpgsqlCommand("SELECT ST_DWithin(ST_SetSRID(ST_Point(17,51),4326)::geography, ST_SetSRID(ST_Point(17.001,51),4326)::geography, 100), ST_DWithin(ST_SetSRID(ST_Point(17,51),4326)::geography, ST_SetSRID(ST_Point(17.001,51),4326)::geography, 10), ST_Distance(ST_SetSRID(ST_Point(17,51),4326)::geography, ST_SetSRID(ST_Point(17.001,51),4326)::geography)", c);
        await using var r = await cmd.ExecuteReaderAsync(); Assert.True(await r.ReadAsync()); Assert.True(r.GetBoolean(0)); Assert.False(r.GetBoolean(1)); Assert.InRange(r.GetDouble(2), 69, 71);
    }
    [Fact]
    public async Task HostHealthAndOpenApi()
    {
        using var f = new WebApplicationFactory<Program>(); using var client = f.CreateClient();
        Assert.True((await client.GetAsync("/health/live")).IsSuccessStatusCode);
        Assert.True((await client.GetAsync("/health/ready")).IsSuccessStatusCode);
        var json = await client.GetStringAsync("/openapi/v1.json"); Assert.Contains("3.1.", json);
        Assert.Contains("AvailabilityReset",json);Assert.Contains("AvailabilityHeartbeat",json);Assert.Contains("Last-Event-ID",json);Assert.Contains("text/event-stream",json);
    }
}
