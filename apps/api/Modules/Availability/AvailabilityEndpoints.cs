using System.Collections.Concurrent;
using System.Diagnostics;
using System.Text;
using Microsoft.AspNetCore.Http.Features;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.Operations;
namespace ParkVision.Api.Modules.Availability;

// One wake-up marker per subscriber, no queued documents. Durable DB replay is
// the queue. Overflow coalesces notifications; sequence validation still detects
// retention loss. No ingest/reducer transaction ever waits for a network write.
public sealed class AvailabilitySignals
{
    readonly ConcurrentDictionary<long,(string Parking,SemaphoreSlim Signal)> subscriptions=new();long next;
    readonly ConcurrentDictionary<string,(AvailabilityRead? Read,long At)> latest=new(StringComparer.Ordinal);
    public void Publish(string parking,AvailabilityRead? read)
    {
        var changed=!latest.TryGetValue(parking,out var previous)||previous.Read?.Snapshot.Stream!=read?.Snapshot.Stream;
        latest[parking]=(read,Stopwatch.GetTimestamp());if(changed)Notify(parking);
    }
    public bool TryRead(string parking,out AvailabilityRead? read)
    {
        read=null;if(!latest.TryGetValue(parking,out var value)||Stopwatch.GetElapsedTime(value.At)>TimeSpan.FromSeconds(2))return false;
        read=value.Read;return true;
    }
    public IDisposable Subscribe(string parking,out SemaphoreSlim signal)
    {
        signal=new(0,1);var id=Interlocked.Increment(ref next);subscriptions[id]=(parking,signal);
        return new Subscription(()=>subscriptions.TryRemove(id,out _));
    }
    public void Notify(string parking){foreach(var s in subscriptions.Values)if(s.Parking==parking)try{s.Signal.Release();}catch(SemaphoreFullException){}}
    sealed class Subscription(Action dispose):IDisposable{public void Dispose()=>dispose();}
}
public sealed class AvailabilityWorker(AvailabilityStore store,AvailabilitySignals signals,OperationalState state,ILogger<AvailabilityWorker> logger):BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken ct)
    {
        if(!store.Enabled)return;
        var tasks=new Dictionary<string,Task>(StringComparer.Ordinal);
        async Task Refresh(string parking)
        {
            using var timer=new PeriodicTimer(TimeSpan.FromMilliseconds(250));
            do
            {
                try
                {
                    var read=await store.Read(parking,ct);signals.Publish(parking,read);state.Success("availability");
                }
                catch(Exception e) when(!ct.IsCancellationRequested)
                {
                    state.Failure("availability");logger.LogWarning("Availability projection failed for {ParkingId}: {Code}",parking,e.GetType().Name);
                }
            }while(await timer.WaitForNextTickAsync(ct));
        }
        try
        {
            using var discovery=new PeriodicTimer(TimeSpan.FromSeconds(1));
            do
            {
                try
                {
                    var ids=await store.Parkings(ct);
                    // Each catalog parking owns its own serial loop. One locked or
                    // corrupt parking never delays another parking's timer. The
                    // shared four-connection pool still bounds DB concurrency.
                    foreach(var parking in ids)if(!tasks.ContainsKey(parking))tasks.Add(parking,Refresh(parking));
                    if(ids.Length==0)state.Success("availability");
                }
                catch(Exception e) when(!ct.IsCancellationRequested)
                {state.Failure("availability");logger.LogWarning("Availability discovery unavailable: {Code}",e.GetType().Name);}
            }while(await discovery.WaitForNextTickAsync(ct));
        }
        finally
        {
            try{await Task.WhenAll(tasks.Values);}catch(OperationCanceledException) when(ct.IsCancellationRequested){}
        }
    }
}
public static class AvailabilityEndpoints
{
    static readonly SemaphoreSlim SnapshotBudget=new(16,16);
    // Configurable measured profile. Global byte reservation bounds worst-case
    // in-flight document memory separately from the connection count.
    static readonly SemaphoreSlim Writers=new(8,8);
    static int clients;
    public static void AddAvailability(this WebApplicationBuilder b)
    {
        b.Services.AddSingleton<AvailabilityStore>();b.Services.AddSingleton<AvailabilitySignals>();b.Services.AddHostedService<AvailabilityWorker>();
    }
    public static void MapAvailability(this WebApplication app)
    {
        app.MapGet("/api/v1/parkings/{parkingId}/availability",Snapshot).WithName("getAvailability").Produces<AvailabilitySnapshot>().ProducesProblem(400).ProducesProblem(404).ProducesProblem(409).ProducesProblem(429).ProducesProblem(503);
        app.MapGet("/api/v1/parkings/{parkingId}/availability/stream",Stream).WithName("streamAvailability").Produces<AvailabilitySnapshot>(200,"text/event-stream").ProducesProblem(400).ProducesProblem(404).ProducesProblem(429).ProducesProblem(503)
            .WithDescription("SSE snapshot replacements, durable sequential replay, heartbeat, map_changed/reset. Last-Event-ID takes precedence over after. Reset closes stream; clear state and fetch snapshot. See docs/operations/PUBLIC-AVAILABILITY.md.");
    }
    static async Task<IResult> Snapshot(string parkingId,HttpContext http,AvailabilityStore store,AvailabilitySignals signals,CancellationToken ct,int? map_revision=null,int? configuration_revision=null)
    {
        var parking=DomainId.Decode(parkingId);http.Response.Headers.CacheControl="no-store";
        if(map_revision is <1||configuration_revision is <1)throw new InvalidDataException();
        if(!await SnapshotBudget.WaitAsync(0,ct)){http.Response.Headers.RetryAfter="1";return Results.Problem(statusCode:429,title:"availability_busy");}
        try
        {
            var read=await store.Read(parking,ct);if(read is null)return Results.Problem(statusCode:404,title:"parking_not_found");
            if(map_revision is {} m&&read.Snapshot.Map?.Revision!=m||configuration_revision is {} c&&read.Snapshot.ConfigurationRevision!=c)return Results.Problem(statusCode:409,title:"revision_changed");
            return new SnapshotResult(read.Snapshot,store);
        }
        catch(Grpc.Core.RpcException){return Results.Problem(statusCode:503,title:"availability_unavailable");}
        finally{SnapshotBudget.Release();}
    }
    sealed class SnapshotResult(AvailabilitySnapshot snapshot,AvailabilityStore store):IResult
    {
        public async Task ExecuteAsync(HttpContext http)
        {
            var bytes=WireJson.Bytes(AvailabilityProjection.At(snapshot,store.Now));
            if(bytes.Length>8388608){await Results.Problem(statusCode:503,title:"snapshot_limit").ExecuteAsync(http);return;}
            http.Response.ContentType="application/json";await http.Response.Body.WriteAsync(bytes,http.RequestAborted);
        }
    }
    static async Task Stream(string parkingId,HttpContext http,AvailabilityStore store,AvailabilitySignals signals,OperationalState state,IHostApplicationLifetime lifetime,IConfiguration config,string? after=null)
    {
        var parking=DomainId.Decode(parkingId);var raw=http.Request.Headers["Last-Event-ID"].ToString();if(raw.Length==0)raw=after??"";
        AvailabilityCursor? cursor=null;bool invalid=false;
        try{if(raw.Length>0)cursor=store.Decode(raw,parking);}catch(InvalidDataException){invalid=true;}
        var maxClients=Math.Clamp(config.GetValue<int?>("Availability:MaxClients")??2048,1,10000);
        if(Interlocked.Increment(ref clients)>maxClients){Interlocked.Decrement(ref clients);http.Response.Headers.RetryAfter="2";await Results.Problem(statusCode:429,title:"sse_capacity").ExecuteAsync(http);return;}
        state.SseClients(1);
        using var stop=CancellationTokenSource.CreateLinkedTokenSource(http.RequestAborted,lifetime.ApplicationStopping);
        stop.CancelAfter(TimeSpan.FromMinutes(30));var ct=stop.Token;
        using var subscription=signals.Subscribe(parking,out var signal);
        http.Response.Headers.CacheControl="no-store";http.Response.Headers["X-Accel-Buffering"]="no";
        try
        {
            if(!store.Enabled){await Results.Problem(statusCode:503,title:"availability_stream_disabled").ExecuteAsync(http);return;}
            // The worker is the sole cache publisher. Concurrent GET completions
            // cannot overwrite a newer sequence or an unpublication tombstone.
            if(!signals.TryRead(parking,out var current))
            {
                // Cache discovery cannot distinguish an unknown ID from a
                // projection that has not caught up. Check only public scope;
                // the worker remains the sole publisher of shared snapshots.
                var visible=await store.Visible(parking,ct);
                await Results.Problem(statusCode:visible?503:404,title:visible?"availability_worker_not_ready":"parking_not_found").ExecuteAsync(http);return;
            }
            if(current is null){await Results.Problem(statusCode:404,title:"parking_not_found").ExecuteAsync(http);return;}
            // GET may already have materialized a newer durable sequence than the
            // last worker tick. Wait for that bounded handoff instead of rejecting
            // a valid GET→subscribe cursor as being in the future.
            for(int n=0;cursor is not null&&cursor.Epoch==current.Snapshot.Stream.Epoch&&cursor.Sequence>long.Parse(current.Snapshot.Stream.Sequence)&&n<4;n++)
            {
                await signal.WaitAsync(TimeSpan.FromMilliseconds(250),ct);
                if(!signals.TryRead(parking,out current)||current is null){await Results.Problem(statusCode:503,title:"availability_worker_not_ready").ExecuteAsync(http);return;}
            }
            http.Response.ContentType="text/event-stream";http.Features.Get<IHttpResponseBodyFeature>()?.DisableBuffering();
            async Task Reset(string reason)
            {
                state.SseReset(reason);
                await Send(http,"reset",new AvailabilityReset(1,parking,reason,$"/api/v1/parkings/{DomainId.Encode(parking)}/availability",store.Cursor(parking,Guid.Parse(current!.Snapshot.Stream.Epoch),current.Floor)),null,ct);
            }
            if(invalid){await Reset("invalid_cursor");return;}
            var epoch=current.Snapshot.Stream.Epoch;var sequence=cursor?.Sequence??0;
            if(cursor is not null&&(cursor.Epoch!=epoch||sequence<current.Floor||sequence>long.Parse(current.Snapshot.Stream.Sequence))) {await Reset("cursor_out_of_window");return;}
            if(cursor is not null)
            {
                var basis=await store.Replay(parking,epoch,sequence,ct);
                if(basis is null){await Reset("cursor_base_unavailable");return;}
                if(basis.Value.Snapshot.Map!=current.Snapshot.Map||basis.Value.Snapshot.ConfigurationRevision!=current.Snapshot.ConfigurationRevision){await Reset("revision_changed");return;}
            }
            AvailabilitySnapshot Prepare(AvailabilitySnapshot snapshot)
            {
                // The writer admission wait may span an expiry or withdrawal.
                // Recheck AFTER it, immediately before serialization, against the
                // latest shared authority projection and absolute deadlines.
                if(!signals.TryRead(parking,out var latest)||latest is null||latest.SafetyKey!=current!.SafetyKey||latest.Snapshot.Map!=snapshot.Map||latest.Snapshot.ConfigurationRevision!=snapshot.ConfigurationRevision)
                    throw new IOException("delivery_context_changed");
                return AvailabilityProjection.At(snapshot,store.Now,AvailabilityProjection.At(latest.Snapshot,store.Now));
            }
            if(cursor is null)
            {
                var snapshot=AvailabilityProjection.At(current.Snapshot,store.Now);
                await Send(http,"snapshot",snapshot,snapshot.Stream.Cursor,ct,Prepare);sequence=long.Parse(snapshot.Stream.Sequence);
            }
            var heartbeat=Stopwatch.GetTimestamp();var initialMap=current.Snapshot.Map;var initialConfig=current.Snapshot.ConfigurationRevision;
            while(!ct.IsCancellationRequested)
            {
                if(!signals.TryRead(parking,out current))throw new IOException("projection_stalled");
                if(current is null){await Send(http,"reset",new AvailabilityReset(1,parking,"parking_unpublished",$"/api/v1/parkings/{parkingId}/availability",null),null,ct);return;}
                if(current.Snapshot.Stream.Epoch!=epoch||sequence<current.Floor){await Reset("continuity_lost");return;}
                if(current.Snapshot.Map!=initialMap||current.Snapshot.ConfigurationRevision!=initialConfig){await Send(http,"map_changed",new AvailabilityReset(1,parking,"revision_changed",$"/api/v1/parkings/{parkingId}/availability",null),null,ct);return;}
                var high=long.Parse(current.Snapshot.Stream.Sequence);
                if(sequence<high)
                {
                    // Read a single durable event, bound memory even for a long backlog.
                    (AvailabilitySnapshot Snapshot,string Safety)? replay=sequence+1==high
                        ?(current.Snapshot,current.SafetyKey):await store.Replay(parking,epoch,sequence+1,ct);
                    if(replay is null){await Reset("sequence_gap");return;}
                    if(replay.Value.Safety!=current.SafetyKey||replay.Value.Snapshot.Map!=initialMap||replay.Value.Snapshot.ConfigurationRevision!=initialConfig){await Reset("evidence_context_changed");return;}
                    var snapshot=AvailabilityProjection.At(replay.Value.Snapshot,store.Now,AvailabilityProjection.At(current.Snapshot,store.Now));
                    await Send(http,"snapshot",snapshot,snapshot.Stream.Cursor,ct,Prepare);sequence++;continue;
                }
                if(Stopwatch.GetElapsedTime(heartbeat)>=TimeSpan.FromSeconds(10))
                {await Send(http,"heartbeat",new AvailabilityHeartbeat(store.Now),null,ct);heartbeat=Stopwatch.GetTimestamp();}
                // No missed subscribe race: DB replay is authoritative; wakeups only
                // reduce latency and a bounded timer recovers a missed notification.
                await signal.WaitAsync(TimeSpan.FromSeconds(1),ct);
            }
        }
        catch(OperationCanceledException){if(!http.RequestAborted.IsCancellationRequested)http.Abort();}
        catch(Exception e) when(e is Npgsql.NpgsqlException or Grpc.Core.RpcException or IOException)
        {
            state.Failure("sse");if(http.Response.HasStarted)http.Abort();else await Results.Problem(statusCode:503,title:"availability_unavailable").ExecuteAsync(http);
        }
        finally{Interlocked.Decrement(ref clients);state.SseClients(-1);}
    }
    static async Task Send(HttpContext http,string kind,object data,string? id,CancellationToken ct,Func<AvailabilitySnapshot,AvailabilitySnapshot>? prepare=null)
    {
        // Reserve the maximum document size BEFORE serializing. Eight writers
        // bound serialized event bytes to 64MiB, plus at most one capped source
        // document per admitted connection. No allocated-byte race on overload.
        if(!await Writers.WaitAsync(TimeSpan.FromSeconds(2),ct))throw new IOException("sse_byte_budget");
        using var timeout=CancellationTokenSource.CreateLinkedTokenSource(ct);timeout.CancelAfter(TimeSpan.FromSeconds(5));
        try
        {
            if(data is AvailabilitySnapshot snapshot&&prepare is not null)data=prepare(snapshot);
            var bytes=WireJson.Bytes(data);if(bytes.Length>8388608)throw new IOException("sse_event_limit");
            var header=Encoding.UTF8.GetBytes((id is null?"":$"id: {id}\n")+$"event: {kind}\ndata: ");
            await http.Response.Body.WriteAsync(header,timeout.Token);await http.Response.Body.WriteAsync(bytes,timeout.Token);await http.Response.WriteAsync("\n\n",timeout.Token);await http.Response.Body.FlushAsync(timeout.Token);
        }
        finally{Writers.Release();}
    }
}
