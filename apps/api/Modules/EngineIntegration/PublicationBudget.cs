using Grpc.Core;

namespace ParkVision.Api.Modules.EngineIntegration;

// A reconnect may overlap its old HTTP/2 stream. Enforce the advertised parking
// budget across all such streams, not only within a single RPC reader.
public static class PublicationBudget
{
    static readonly object Gate=new();
    static readonly Dictionary<string,(int Count,long Bytes)> Pending=new(StringComparer.Ordinal);
    public static IDisposable Acquire(string parking,int bytes)
    {
        lock(Gate)
        {
            Pending.TryGetValue(parking,out var value);
            if(bytes<0||value.Count>=4||value.Bytes+bytes>16*1024*1024)throw StrictWire.Error(StatusCode.ResourceExhausted,"parking_flow_limit");
            Pending[parking]=(value.Count+1,value.Bytes+bytes);
            return new Reservation(parking,bytes);
        }
    }
    sealed class Reservation(string parking,int bytes):IDisposable
    {
        int released;
        public void Dispose()
        {
            if(Interlocked.Exchange(ref released,1)!=0)return;
            lock(Gate)
            {
                var value=Pending[parking];
                if(value.Count==1)Pending.Remove(parking);else Pending[parking]=(value.Count-1,value.Bytes-bytes);
            }
        }
    }
}
