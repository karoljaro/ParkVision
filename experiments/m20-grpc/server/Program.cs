using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text.Json;
using System.Threading.Channels;
using Google.Protobuf;
using Npgsql;
using Grpc.Core;
using Microsoft.AspNetCore.Server.Kestrel.Core;
using Microsoft.AspNetCore.Server.Kestrel.Https;
using ParkVision.Api.Contracts;
using ParkVision.Integration.V1;
using ParkVision.M20;

var builder = WebApplication.CreateBuilder(args);
var certDir = Environment.GetEnvironmentVariable("M20_CERTS")!;
var ca = X509CertificateLoader.LoadCertificateFromFile(Path.Combine(certDir, "ca.crt"));
builder.WebHost.ConfigureKestrel(k => k.ListenAnyIP(int.Parse(Environment.GetEnvironmentVariable("M20_PORT") ?? "58443"), o => {
    o.Protocols = HttpProtocols.Http2;
    o.UseHttps(h => {
        h.ServerCertificate = X509Certificate2.CreateFromPemFile(Path.Combine(certDir, "server.crt"), Path.Combine(certDir, "server.key"));
        h.ClientCertificateMode = ClientCertificateMode.RequireCertificate;
        h.ClientCertificateValidation = (cert, chain, errors) => {
            using var trust = new X509Chain();
            trust.ChainPolicy.TrustMode = X509ChainTrustMode.CustomRootTrust;
            trust.ChainPolicy.CustomTrustStore.Add(ca);
            trust.ChainPolicy.RevocationMode = X509RevocationMode.NoCheck; // disposable test PKI only
            trust.ChainPolicy.ApplicationPolicy.Add(new System.Security.Cryptography.Oid("1.3.6.1.5.5.7.3.2"));
            return trust.Build(cert);
        };
    });
}));
builder.Services.AddGrpc(o => { o.MaxReceiveMessageSize = 6 * 1024 * 1024; o.MaxSendMessageSize = 6 * 1024 * 1024; });
var app = builder.Build(); app.MapGrpcService<ProbeService>(); app.Run();

public sealed class ProbeService : CompatibilityProbe.CompatibilityProbeBase {
    static readonly byte[] MapBytes = File.ReadAllBytes(Environment.GetEnvironmentVariable("M20_MAP")!);
    static readonly SourceMap Map = SourceMap.Read(MapBytes);
    static string Agent(ServerCallContext ctx) {
        var cert = ctx.GetHttpContext().Connection.ClientCertificate;
        if (cert?.GetNameInfo(X509NameType.UrlName, false) != "urn:parkvision:agent:m20-agent")
            throw new RpcException(new Status(StatusCode.PermissionDenied, "agent_not_enrolled"));
        return "m20-agent";
    }
    static async Task<ProbeReply> Reply(ProbeRequest r, ServerCallContext ctx) {
        var agent = Agent(ctx);
        if (r.DelayMs > 0) await Task.Delay((int)Math.Min(r.DelayMs, 10000), ctx.CancellationToken);
        if (r.Disconnect) throw new RpcException(new Status(StatusCode.Unavailable, "injected_stream_disconnect"));
        var f = r.Publication;
        if (f is null || !CryptographicOperations.FixedTimeEquals(SHA256.HashData(f.EnvelopeWire.Span), f.EnvelopeSha256.Span))
            throw new RpcException(new Status(StatusCode.InvalidArgument, "envelope_hash"));
        PublicationEnvelope e;
        try {
            e = PublicationEnvelope.Parser.ParseFrom(f.EnvelopeWire);
            if (e.EnvelopeVersion != 1 || e.AgentId != agent || e.ParkingId != "clearpix-school-pilot" || !e.HasEventIndex || !e.HasFencingGeneration || e.SourceClass != SourceClass.Demonstration)
                throw new InvalidDataException("scope_or_presence");
            if (e.Map is null) throw new InvalidDataException("map_required");
            if (!CryptographicOperations.FixedTimeEquals(SHA256.HashData(e.SnapshotUtf8.Span), e.SnapshotSha256.Span)) throw new InvalidDataException("snapshot_hash");
            if (!SHA256.HashData(MapBytes).AsSpan().SequenceEqual(e.Map.Sha256.Span)) throw new InvalidDataException("map_hash");
            foreach (var c in e.Cameras) {
                if (c.Camera is null || c.Configuration is null) throw new InvalidDataException("camera_fields_required");
                var expected = Map.Cameras.SingleOrDefault(x => x.ParkingId == c.Camera.ParkingId && x.CameraId == c.Camera.CameraId);
                if (expected is null || c.Configuration.Id != expected.CameraId || c.Configuration.Revision != (ulong)expected.ConfigurationRevision || !Convert.FromHexString(expected.ConfigurationSha256).AsSpan().SequenceEqual(c.Configuration.Sha256.Span)) throw new InvalidDataException("camera_pin");
            }
            RuntimeSource.Validate(e.SnapshotUtf8.ToByteArray());
            RuntimeSource.ValidateJournal(r.JournalRecordUtf8.ToByteArray(), e.SnapshotUtf8.ToByteArray());
            if (e.SourceEvent is null || !SHA256.HashData(r.JournalRecordUtf8.Span).AsSpan().SequenceEqual(e.SourceEvent.JournalRecordSha256.Span)) throw new InvalidDataException("journal_hash");
            using var doc = JsonDocument.Parse(e.SnapshotUtf8.Memory);
            var identity = RuntimeSource.Identity(doc.RootElement)!;
            if (identity.RunId != e.RunId || identity.EventIndex != e.EventIndex || doc.RootElement.GetProperty("map_id").GetString() != e.Map.Id || (ulong)doc.RootElement.GetProperty("map_revision").GetInt32() != e.Map.Revision)
                throw new InvalidDataException("identity_or_pin");
            if (doc.RootElement.GetProperty("cameras").EnumerateArray().Any(c => c.GetProperty("parking_id").GetString() is not ("clearpix-school-pilot" or "collingwood-hurontario"))) throw new InvalidDataException("foreign_camera");
        } catch (Exception ex) when (ex is InvalidDataException or InvalidProtocolBufferException or JsonException or KeyNotFoundException) {
            throw new RpcException(new Status(StatusCode.InvalidArgument, "invalid_publication"));
        }
        return new ProbeReply { Snapshot = e.SnapshotUtf8, Number = r.Number, Text = r.Text, Camera = r.Camera, AgentId = agent, Count = 1, Fingerprint = f.EnvelopeSha256 };
    }
    // Isolated transaction probe, no production authority/lease/projection service.
    static readonly NpgsqlDataSource? Db = Environment.GetEnvironmentVariable("M20_DB") is { } connection ? NpgsqlDataSource.Create(connection) : null;
    public override async Task<CommitReply> CommitProbe(ProbeRequest r, ServerCallContext ctx) {
        _ = await Reply(r, ctx);
        if (Db is null) throw new RpcException(new Status(StatusCode.FailedPrecondition, "probe_db_not_configured"));
        await using var connection = await Db.OpenConnectionAsync(ctx.CancellationToken);
        await using var tx = await connection.BeginTransactionAsync(ctx.CancellationToken);
        await using var insert = new NpgsqlCommand("INSERT INTO m20_transport_receipts(probe_key,envelope_wire,hash) VALUES($1,$2,$3) ON CONFLICT(probe_key) DO NOTHING RETURNING seq", connection, tx);
        insert.Parameters.AddWithValue(r.Text); insert.Parameters.AddWithValue(r.Publication.EnvelopeWire.ToByteArray()); insert.Parameters.AddWithValue(r.Publication.EnvelopeSha256.ToByteArray());
        var inserted = await insert.ExecuteScalarAsync(ctx.CancellationToken);
        await using var read = new NpgsqlCommand("SELECT seq,hash FROM m20_transport_receipts WHERE probe_key=$1",connection,tx); read.Parameters.AddWithValue(r.Text);
        long sequence; byte[] hash;
        await using (var row = await read.ExecuteReaderAsync(ctx.CancellationToken)) { await row.ReadAsync(ctx.CancellationToken); sequence=row.GetInt64(0);hash=row.GetFieldValue<byte[]>(1); }
        if (!hash.AsSpan().SequenceEqual(r.Publication.EnvelopeSha256.Span)) throw new RpcException(new Status(StatusCode.AlreadyExists,"probe_conflict"));
        if (r.FaultPhase == 1) throw new RpcException(new Status(StatusCode.Unavailable,"injected_before_commit"));
        await tx.CommitAsync(ctx.CancellationToken);
        if (r.FaultPhase == 2) throw new RpcException(new Status(StatusCode.Unavailable,"injected_after_commit_before_reply"));
        return new CommitReply { Disposition = inserted is null ? "duplicate" : "accepted", ReceiptSequence=(ulong)sequence, EnvelopeSha256=r.Publication.EnvelopeSha256 };
    }
    public override Task<ProbeReply> Unary(ProbeRequest r, ServerCallContext ctx) => Reply(r, ctx);
    public override async Task<ProbeReply> Upload(IAsyncStreamReader<ProbeRequest> input, ServerCallContext ctx) {
        ProbeReply? last = null; uint count = 0;
        await foreach (var r in input.ReadAllAsync(ctx.CancellationToken)) { last = await Reply(r, ctx); count++; }
        return last is null ? throw new RpcException(new Status(StatusCode.InvalidArgument, "empty_upload")) : last.withCount(count);
    }
    public override async Task Download(ProbeRequest r, IServerStreamWriter<ProbeReply> output, ServerCallContext ctx) {
        for (var i = 0; i < Math.Min(r.Repeat, 10000); i++) await output.WriteAsync(await Reply(r, ctx), ctx.CancellationToken);
    }
    public override async Task Exchange(IAsyncStreamReader<ProbeRequest> input, IServerStreamWriter<ProbeReply> output, ServerCallContext ctx) {
        _ = Agent(ctx);
        var queue = Channel.CreateBounded<ProbeRequest>(new BoundedChannelOptions(2) { FullMode = BoundedChannelFullMode.Wait, SingleReader = true, SingleWriter = true });
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(ctx.CancellationToken);
        var reader = Task.Run(async () => { try { await foreach (var r in input.ReadAllAsync(stop.Token)) await queue.Writer.WriteAsync(r, stop.Token); queue.Writer.TryComplete(); } catch (Exception e) { queue.Writer.TryComplete(e); } });
        try { await foreach (var r in queue.Reader.ReadAllAsync(stop.Token)) await output.WriteAsync(await Reply(r, ctx), stop.Token); }
        finally { stop.Cancel(); try { await reader; } catch (OperationCanceledException) { } }
    }
}
static class ReplyExtensions { public static ProbeReply withCount(this ProbeReply r, uint count) { r.Count = count; return r; } }
