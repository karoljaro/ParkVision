using System.Collections.Concurrent;
using System.Diagnostics;
using System.Diagnostics.Metrics;
namespace ParkVision.Api.Modules.Operations;

public sealed class OperationalState
{
    public static readonly ActivitySource Tracing=new("ParkVision.System","0.4-m3");
    public static readonly Meter Meter=new("ParkVision.System","0.4-m3");
    static readonly Counter<long> Failures=Meter.CreateCounter<long>("parkvision.failures");
    static readonly Counter<long> Resets=Meter.CreateCounter<long>("parkvision.sse.resets");
    static readonly UpDownCounter<long> Clients=Meter.CreateUpDownCounter<long>("parkvision.sse.clients");
    readonly ConcurrentDictionary<string,DateTime> success=new();
    readonly ConcurrentDictionary<string,long> failures=new();
    long clients,resets;
    public void Success(string component)=>success[component]=DateTime.UtcNow;
    public void Failure(string component){failures.AddOrUpdate(component,1,(_,v)=>v+1);Failures.Add(1,new KeyValuePair<string,object?>("component",component));}
    public void SseClients(int change){Interlocked.Add(ref clients,change);Clients.Add(change);}
    public void SseReset(string reason){Interlocked.Increment(ref resets);Resets.Add(1,new KeyValuePair<string,object?>("reason",reason));}
    public bool Recent(string component,TimeSpan limit)=>success.TryGetValue(component,out var at)&&DateTime.UtcNow-at<limit;
    public object Snapshot()=>new{last_success=success.ToDictionary(),failures=failures.ToDictionary(),sse_clients=Interlocked.Read(ref clients),sse_resets=Interlocked.Read(ref resets)};
    public long SseCount=>Interlocked.Read(ref clients);
    public long ResetCount=>Interlocked.Read(ref resets);
}
