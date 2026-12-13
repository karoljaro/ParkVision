using System.Security.Cryptography;
using Google.Protobuf;
using Grpc.Core;
using Npgsql;
using ParkVision.Integration.V1;

namespace ParkVision.Api.Modules.EngineIntegration;

// Custom request marshallers retain exact bytes and reject duplicate fields before generated parsing.
public sealed partial class IntegrationService(IntegrationStore store, IntegrationDatabase db, IntegrationClock clock, ILogger<IntegrationService> logger, IHostApplicationLifetime lifetime)
{
    static readonly SemaphoreSlim Streams = new(128, 128);
    static readonly SemaphoreSlim Validation = new(8, 8);
    static string Certificate(ServerCallContext context)
    {
        var cert = context.GetHttpContext().Connection.ClientCertificate;
        if (cert is null || DateTime.UtcNow >= cert.NotAfter.ToUniversalTime()) throw StrictWire.Error(StatusCode.Unauthenticated, "client_certificate_required");
        return Convert.ToHexStringLower(SHA256.HashData(cert.RawData));
    }
    static async Task<T> MapErrors<T>(Func<Task<T>> work)
    {
        try { return await work(); }
        catch (Exception e) when (e is InvalidDataException or System.Text.Json.JsonException or InvalidProtocolBufferException or KeyNotFoundException or InvalidOperationException or FormatException or OverflowException or System.Text.DecoderFallbackException)
        { throw StrictWire.Error(StatusCode.InvalidArgument, e is InvalidDataException ? e.Message : "invalid_publication"); }
        catch (NpgsqlException) { throw StrictWire.Error(StatusCode.Unavailable, "database_unavailable"); }
    }
    public async Task Publications(IAsyncStreamReader<Incoming<AgentFrame>> input, IServerStreamWriter<BackendFrame> output, ServerCallContext context)
    {
        using var stopping=CancellationTokenSource.CreateLinkedTokenSource(context.CancellationToken,lifetime.ApplicationStopping);
        var ct = stopping.Token; var certificate = Certificate(context);
        if (!await Streams.WaitAsync(0, ct)) throw StrictWire.Error(StatusCode.ResourceExhausted, "stream_limit");
        try
        {
            if (!await input.MoveNext(ct) || input.Current.Verified.BodyCase != AgentFrame.BodyOneofCase.Open) throw StrictWire.Error(StatusCode.InvalidArgument, "open_required");
            var opening = input.Current.Verified.Open;
            var grant = await MapErrors(() => store.Open(certificate, opening, ct));
            await output.WriteAsync(new BackendFrame { Grant = grant }, ct);
            var reading=input.MoveNext(ct);
            while (true)
            {
                // Also revoke an idle publication stream; waiting for its next
                // frame must not retain a revoked/expired enrollment indefinitely.
                while(!reading.IsCompleted)
                {
                    if(await Task.WhenAny(reading,Task.Delay(1000,ct))==reading)break;
                    ct.ThrowIfCancellationRequested();
                    await using var tx=await db.Begin(ct);
                    await store.Authenticate(tx,certificate,opening.AgentId,ct);
                }
                if(!await reading)break;
                var frame = input.Current.Verified;
                if (frame.BodyCase == AgentFrame.BodyOneofCase.Heartbeat)
                    await output.WriteAsync(new BackendFrame { Lease = await MapErrors(() => store.Heartbeat(certificate, opening.AgentId, opening.ParkingId, grant, frame.Heartbeat, ct)) }, ct);
                else if (frame.BodyCase == AgentFrame.BodyOneofCase.Publication)
                {
                    using var budget=PublicationBudget.Acquire(opening.ParkingId,frame.Publication.EnvelopeWire.Length);
                    if (!await Validation.WaitAsync(0, ct)) throw StrictWire.Error(StatusCode.ResourceExhausted, "validation_busy");
                    Receipt receipt;
                    using var activity=Operations.OperationalState.Tracing.StartActivity("ingest.publication");
                    var started=System.Diagnostics.Stopwatch.GetTimestamp();
                    try
                    {
                        receipt = await MapErrors(async () =>
                        {
                            var p = PublicationValidator.Read(frame.Publication);
                            if (p.Envelope.AgentId != opening.AgentId || p.Envelope.ParkingId != opening.ParkingId) throw StrictWire.Error(StatusCode.PermissionDenied, "stream_scope_mismatch");
                            return await store.Publish(certificate, grant, p, ct);
                        });
                    }
                    finally { Validation.Release(); }
                    if (receipt.Disposition is not (Disposition.Accepted or Disposition.Duplicate)) logger.LogWarning("Publication {Disposition}: {Code}", receipt.Disposition, receipt.Code);
                    IntegrationMetrics.Record(receipt.Disposition.ToString(),System.Diagnostics.Stopwatch.GetElapsedTime(started).TotalMilliseconds);
                    await output.WriteAsync(new BackendFrame { Receipt = receipt }, ct);
                }
                else throw StrictWire.Error(StatusCode.InvalidArgument, "unexpected_frame");
                reading=input.MoveNext(ct);
            }
        }
        finally { Streams.Release(); }
    }
    public Task<WithdrawalReceipt> Withdraw(Incoming<WithdrawRequest> request, ServerCallContext context) => MapErrors(() => store.Withdraw(Certificate(context), request, context.CancellationToken));

    public async Task Control(IAsyncStreamReader<Incoming<ControlAgentFrame>> input, IServerStreamWriter<Command> output, ServerCallContext context)
    {
        using var stopping=CancellationTokenSource.CreateLinkedTokenSource(context.CancellationToken,lifetime.ApplicationStopping);
        var ct = stopping.Token; var certificate = Certificate(context);
        if (!await Streams.WaitAsync(0, ct)) throw StrictWire.Error(StatusCode.ResourceExhausted, "stream_limit");
        try
        {
            if (!await input.MoveNext(ct) || input.Current.Verified.BodyCase != ControlAgentFrame.BodyOneofCase.Hello) throw StrictWire.Error(StatusCode.InvalidArgument, "control_hello_required");
            var hello = input.Current.Verified.Hello;
            var read = input.MoveNext(ct);
            var delivered = new Dictionary<string,DateTime>(StringComparer.Ordinal);
            while (!ct.IsCancellationRequested)
            {
                foreach(var id in delivered.Where(x=>x.Value<=clock.Now).Select(x=>x.Key).ToArray())delivered.Remove(id);
                var pending = new List<Command>();
                await using (var tx = await db.Begin(ct))
                {
                await store.Authenticate(tx, certificate, hello.AgentId, ct);
                if (hello.InstallationEpoch != (string?)(await tx.Scalar("SELECT epoch::text FROM engine_integration.installation WHERE singleton", ct))) throw StrictWire.Error(StatusCode.FailedPrecondition, "epoch_fenced");
                if (read.IsCompleted)
                {
                    if (!await read) return;
                    var frame = input.Current.Verified;
                    if (frame.BodyCase != ControlAgentFrame.BodyOneofCase.Result || frame.Result.Result.Length > 65536) throw StrictWire.Error(StatusCode.InvalidArgument, "command_result_required");
                    var r = frame.Result;
                    var command = await tx.Scalar("SELECT command_wire FROM engine_integration.control_commands WHERE command_id=@p0 AND agent_id=@p1 FOR UPDATE", ct, r.CommandId, hello.AgentId) as byte[];
                    if (command is null)
                    {
                        // Stateless M5 requests are pruned after their deadline. A
                        // late reply must not tear down the shared control stream.
                        if(r.CommandId.StartsWith("route-",StringComparison.Ordinal)){delivered.Remove(r.CommandId);read=input.MoveNext(ct);continue;}
                        throw StrictWire.Error(StatusCode.InvalidArgument,"unsolicited_result");
                    }
                    var sent = Command.Parser.ParseFrom(command);
                    if (r.ParkingId != sent.ParkingId || r.FencingGeneration != sent.FencingGeneration || r.Status is not ("APPLIED" or "REJECTED" or "EXPIRED" or "INDETERMINATE" or "FAILED" or "BUSY")) throw StrictWire.Error(StatusCode.InvalidArgument, "command_result_binding");
                    if(sent.Kind==CommandKind.Route?(r.Observed is not null||r.Result.Length>0):r.Routing is not null)throw StrictWire.Error(StatusCode.InvalidArgument,"command_result_type");
                    if (r.Status == "BUSY") delivered.Remove(r.CommandId);
                    else
                    {
                        var previous = await tx.Scalar("SELECT result_wire FROM engine_integration.control_commands WHERE command_id=@p0", ct, r.CommandId) as byte[];
                        if (previous is not null && !previous.AsSpan().SequenceEqual(r.ToByteArray())) throw StrictWire.Error(StatusCode.AlreadyExists, "command_result_conflict");
                        await tx.Execute("UPDATE engine_integration.control_commands SET result_wire=COALESCE(result_wire,@p1) WHERE command_id=@p0", ct, r.CommandId, r.ToByteArray());
                        await ParkVision.Api.Modules.Management.ConfigurationReconcile.Complete(tx,sent,r,hello.AgentId,clock.Now,ct);
                    }
                    await tx.Commit(); delivered.Remove(r.CommandId); read = input.MoveNext(ct); continue;
                }
                var managed=await tx.Scalar("SELECT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='management' AND c.relname='deployment_runtime')",ct) is true;
                var predicate=managed?" AND (deployment_id IS NULL OR EXISTS(SELECT FROM management.deployment_runtime r JOIN management.\"Deployments\" d ON d.\"Id\"=r.deployment_id JOIN public.parkings p ON p.\"Id\"=r.parking_id AND p.\"ConfigurationRevision\"=d.\"ConfigurationRevision\" WHERE r.command_id=c.command_id AND r.status='reconciling' AND r.desired_state='running'))":"";
                await using (var cmd = tx.Command("SELECT command_wire FROM engine_integration.control_commands c WHERE agent_id=@p0 AND result_wire IS NULL AND deadline>@p1"+predicate+" ORDER BY created_at LIMIT 4", hello.AgentId, clock.Now))
                await using (var reader = await cmd.ExecuteReaderAsync(ct)) while (await reader.ReadAsync(ct)) pending.Add(Command.Parser.ParseFrom((byte[])reader[0]));
                // Release DB locks before waiting on a slow client.
                await tx.Commit();
                }
                foreach (var command in pending)
                {
                    if(command.Kind==CommandKind.ApplyConfiguration)
                    {
                        await using var targetTx=await db.Begin(ct);await store.Authenticate(targetTx,certificate,hello.AgentId,ct);
                        if(await targetTx.Scalar("SELECT EXISTS(SELECT FROM management.deployment_runtime WHERE command_id=@p0 AND status='reconciling' AND desired_state='running')",ct,command.CommandId) is not true)continue;
                    }
                    if(delivered.TryAdd(command.CommandId,PublicationValidator.Time(command.DeadlineUtc)))await output.WriteAsync(command,ct);
                }
                await Task.WhenAny(read, Task.Delay(1000, ct));
            }
        }
        catch (NpgsqlException) { throw StrictWire.Error(StatusCode.Unavailable, "database_unavailable"); }
        finally { Streams.Release(); }
    }
}

[BindServiceMethod(typeof(IntegrationBinding), nameof(IntegrationBinding.BindPublications))]
public class PublicationService(IntegrationService service)
{
    public virtual Task Connect(IAsyncStreamReader<Incoming<AgentFrame>> input, IServerStreamWriter<BackendFrame> output, ServerCallContext context) => service.Publications(input, output, context);
}
[BindServiceMethod(typeof(IntegrationBinding), nameof(IntegrationBinding.BindControl))]
public class AgentControlService(IntegrationService service)
{
    public virtual Task Connect(IAsyncStreamReader<Incoming<ControlAgentFrame>> input, IServerStreamWriter<Command> output, ServerCallContext context) => service.Control(input, output, context);
    public virtual Task<WithdrawalReceipt> Withdraw(Incoming<WithdrawRequest> request, ServerCallContext context) => service.Withdraw(request, context);
    public virtual Task<ConfigurationArtifactChunk> GetConfigurationArtifact(Incoming<ConfigurationArtifactRequest> request,ServerCallContext context)=>service.GetConfigurationArtifact(request,context);
}
public static class IntegrationBinding
{
    static Marshaller<Incoming<T>> Input<T>(MessageParser<T> parser, Google.Protobuf.Reflection.MessageDescriptor descriptor, int limit) where T : IMessage<T> =>
        Marshallers.Create<Incoming<T>>(v => v.Bytes, b => StrictWire.Receive(b, parser, descriptor, limit));
    static Marshaller<T> Output<T>(MessageParser<T> parser) where T : IMessage<T> => Marshallers.Create<T>(v => v.ToByteArray(), parser.ParseFrom);
    public static void BindPublications(ServiceBinderBase binder, PublicationService? service)
    {
        binder.AddMethod(new Method<Incoming<AgentFrame>, BackendFrame>(MethodType.DuplexStreaming, "parkvision.integration.v1.PublicationIngest", "Connect", Input(AgentFrame.Parser, AgentFrame.Descriptor, 6 * 1024 * 1024), Output(BackendFrame.Parser)), service is null ? null : service.Connect);
    }
    public static void BindControl(ServiceBinderBase binder, AgentControlService? service)
    {
        binder.AddMethod(new Method<Incoming<ControlAgentFrame>, Command>(MethodType.DuplexStreaming, "parkvision.integration.v1.AgentControl", "Connect", Input(ControlAgentFrame.Parser, ControlAgentFrame.Descriptor, 65536), Output(Command.Parser)), service is null ? null : service.Connect);
        binder.AddMethod(new Method<Incoming<ConfigurationArtifactRequest>, ConfigurationArtifactChunk>(MethodType.Unary,"parkvision.integration.v1.AgentControl","GetConfigurationArtifact",Input(ConfigurationArtifactRequest.Parser,ConfigurationArtifactRequest.Descriptor,65536),Output(ConfigurationArtifactChunk.Parser)),service is null?null:service.GetConfigurationArtifact);
        binder.AddMethod(new Method<Incoming<WithdrawRequest>, WithdrawalReceipt>(MethodType.Unary, "parkvision.integration.v1.AgentControl", "Withdraw", Input(WithdrawRequest.Parser, WithdrawRequest.Descriptor, 65536), Output(WithdrawalReceipt.Parser)), service is null ? null : service.Withdraw);
    }
}
