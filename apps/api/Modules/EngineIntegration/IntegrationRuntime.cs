using System.Diagnostics;
using Grpc.Core;
using Npgsql;

namespace ParkVision.Api.Modules.EngineIntegration;

public sealed class IntegrationClock(TimeProvider time, IConfiguration config)
{
    readonly DateTimeOffset utc = time.GetUtcNow();
    readonly long mono = time.GetTimestamp();
    volatile bool failed;
    public uint Uncertainty()
    {
        var path = config["Integration:ClockProof"] ?? throw StrictWire.Error(StatusCode.FailedPrecondition, "backend_clock_unconfirmed");
        try
        {
            if (new FileInfo(path).Length > 4096) throw new InvalidDataException();
            using var doc = ParkVision.Api.Contracts.WireJson.Parse(File.ReadAllBytes(path), 4096);
            var root = doc.RootElement; var bound = root.GetProperty("uncertainty_ms").GetUInt32();
            var observed = PublicationValidator.Time(root.GetProperty("observed_at_utc").GetString()!);
            if (bound > 250 || Now < observed || Now - observed >= TimeSpan.FromSeconds(10)) throw new InvalidDataException();
            // The monotonic anchor may differ from a gently corrected wall clock.
            // Include that discrepancy in the externally asserted UTC error budget.
            var anchored=Now;
            return checked(bound+(uint)Math.Ceiling(Math.Abs((time.GetUtcNow().UtcDateTime-anchored).TotalMilliseconds)));
        }
        catch (Exception e) when (e is InvalidDataException or IOException or System.Text.Json.JsonException or InvalidOperationException or KeyNotFoundException or FormatException)
        { throw StrictWire.Error(StatusCode.FailedPrecondition, "backend_clock_unconfirmed"); }
    }
    public DateTime Now
    {
        get
        {
            var elapsed = time.GetElapsedTime(mono); var actual = time.GetUtcNow();
            if (Math.Abs((actual - utc - elapsed).TotalMilliseconds) > 250) failed = true;
            if (failed) throw StrictWire.Error(StatusCode.Unavailable, "clock_jump_restart_required");
            // UTC anchored to monotonic time: a small backwards UTC adjustment cannot resurrect a deadline.
            var value = (utc + elapsed).UtcDateTime;
            return new DateTime(value.Ticks / 10 * 10, DateTimeKind.Utc);
        }
    }
}

public sealed class IntegrationRuntime(IntegrationDatabase db, IntegrationClock clock, IConfiguration config, ILogger<IntegrationRuntime> logger) : IHostedService, IAsyncDisposable
{
    NpgsqlConnection? leader;
    public Guid Instance { get; } = Guid.NewGuid();
    public Guid Epoch { get; } = Guid.ParseExact(config["Integration:InstallationEpoch"] ?? throw new InvalidOperationException("Provision external Integration__InstallationEpoch before ingress."), "D");
    public bool Ready { get; private set; }
    public bool RoutingEnabled=>config.GetValue<bool>("Routing:Enabled");
    public async Task StartAsync(CancellationToken ct)
    {
        leader = await db.Source.OpenConnectionAsync(ct);
        await using var command = new NpgsqlCommand("SELECT pg_try_advisory_lock(421812,0)", leader);
        if (!(bool)(await command.ExecuteScalarAsync(ct))!) throw new InvalidOperationException("A backend instance already owns ingress.");
        await using var tx = await db.Begin(ct);
        var epoch = await tx.Scalar("SELECT epoch FROM engine_integration.installation WHERE singleton FOR UPDATE", ct);
        if (epoch is not Guid g || g != Epoch) throw new InvalidOperationException("installation_epoch mismatch; run the explicit offline rotate-installation command.");
        // All previous projections become unavailable before the listeners start accepting traffic.
        await tx.Execute("UPDATE engine_integration.installation SET instance=@p0,started_at=@p1 WHERE singleton", ct, Instance, clock.Now);
        await IntegrationAdministration.RevokeAll(tx, "backend_restarted", ct);
        await OccupancyHistory.CatalogHistory.Sync(tx,null,ct);
        await tx.Commit(); Ready = true;
        logger.LogInformation("Engine integration started; instance {Instance}", Instance);
    }
    public async Task StopAsync(CancellationToken ct) { Ready = false; if (leader is not null) await leader.CloseAsync(); }
    public async Task Check(IntegrationTransaction tx, CancellationToken ct)
    {
        _ = clock.Now;
        if (!Ready || leader?.State != System.Data.ConnectionState.Open) throw StrictWire.Error(StatusCode.Unavailable, "integration_not_ready");
        var active = await tx.Scalar("SELECT instance FROM engine_integration.installation WHERE singleton AND epoch=@p0 FOR SHARE", ct, Epoch);
        if (active is not Guid id || id != Instance) { Ready = false; throw StrictWire.Error(StatusCode.Unavailable, "backend_fenced"); }
    }
    public async ValueTask DisposeAsync() { if (leader is not null) await leader.DisposeAsync(); }
}
