using System.Data;
using System.Text.Json;
using Npgsql;
using NpgsqlTypes;
using ParkVision.Api.Contracts;

namespace ParkVision.Api.Modules.EngineIntegration;

public sealed class IntegrationDatabase : IAsyncDisposable
{
    public NpgsqlDataSource Source { get; }
    public NpgsqlDataSource SafetySource { get; }
    public IntegrationDatabase(IConfiguration configuration)
    {
        var cs = configuration.GetConnectionString("Integration") ?? throw new InvalidOperationException("Set ConnectionStrings__Integration to a private runtime role.");
        var b = new NpgsqlConnectionStringBuilder(cs) { MaxPoolSize = 24, Timeout = 5, CommandTimeout = 10, IncludeErrorDetail = false };
        Source = NpgsqlDataSource.Create(b.ConnectionString);
        b.MaxPoolSize = 4;
        SafetySource = NpgsqlDataSource.Create(b.ConnectionString);
    }
    public async Task<IntegrationTransaction> Begin(CancellationToken ct, bool safety = false)
    {
        var c = await (safety ? SafetySource : Source).OpenConnectionAsync(ct);
        try
        {
            var tx = await c.BeginTransactionAsync(IsolationLevel.ReadCommitted, ct);
            var result = new IntegrationTransaction(c, tx);
            await result.Execute("SET LOCAL synchronous_commit=on; SET LOCAL lock_timeout='5s'; SET LOCAL statement_timeout='10s'", ct);
            return result;
        }
        catch { await c.DisposeAsync(); throw; }
    }
    public async ValueTask DisposeAsync() { await SafetySource.DisposeAsync(); await Source.DisposeAsync(); }
}

public sealed class IntegrationTransaction(NpgsqlConnection connection, NpgsqlTransaction transaction) : IAsyncDisposable
{
    public NpgsqlConnection Connection => connection;
    public NpgsqlTransaction Transaction => transaction;
    public DateTime? AuthenticationDeadline { get; set; }
    public NpgsqlCommand Command(string sql, params object?[] values)
    {
        var cmd = new NpgsqlCommand(sql, connection, transaction);
        for (int i = 0; i < values.Length; i++)
        {
            object? value = values[i] is ulong n ? (decimal)n : values[i];
            var p = new NpgsqlParameter { ParameterName = "p" + i, Value = value ?? DBNull.Value };
            if (value is null) p.NpgsqlDbType = NpgsqlDbType.Unknown;
            cmd.Parameters.Add(p);
        }
        return cmd;
    }
    public async Task<int> Execute(string sql, CancellationToken ct, params object?[] values) { await using var cmd = Command(sql, values); return await cmd.ExecuteNonQueryAsync(ct); }
    public async Task<object?> Scalar(string sql, CancellationToken ct, params object?[] values) { await using var cmd = Command(sql, values); var v = await cmd.ExecuteScalarAsync(ct); return v is DBNull ? null : v; }
    public async Task<T?> Json<T>(string sql, CancellationToken ct, params object?[] values)
    {
        var value = await Scalar(sql, ct, values); return value is null ? default : JsonSerializer.Deserialize<T>((string)value, IntegrationJson.Options);
    }
    // Cancellation after a successful durable commit cannot turn it into a rollback.
    // A disconnected caller may lose the response and must retry identical bytes.
    public Task Commit() => transaction.CommitAsync(CancellationToken.None);
    public async ValueTask DisposeAsync() { await transaction.DisposeAsync(); await connection.DisposeAsync(); }
}

public sealed record Authority(string ParkingId, Guid Epoch, Guid Instance, decimal Generation, string AgentId,
    string LeaseId, string SessionId, string RunId, string Status, DateTime LeaseUntil, DateTime? SourceUntil,
    decimal HeartbeatSequence, decimal? LastIndex, DateTime? LastEffective, long HistorySequence, DateTime UpdatedAt,DateTime GrantedAt);

public sealed record HistoryContext(string InstallationEpoch, string BackendInstance, string AgentId, string ParkingId,
    string Generation, string SessionId, string RunId, string SourceClass, string ClockDomain,
    string TimeZone, string Tzdb, IntegrationPolicy Policy, string[] CameraSessions)
{
    [System.Text.Json.Serialization.JsonIgnore]
    public string? TimeZoneRules { get; init; }
    public DateTime? AuthorityEffectiveFrom { get; init; }
    [System.Text.Json.Serialization.JsonIgnore]
    public DateTime? ConfigurationEffectiveFrom { get; init; }
}
