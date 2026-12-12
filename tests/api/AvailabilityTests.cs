using Xunit;
using ParkVision.Api.Modules.Availability;
using ParkVision.Api.Modules.Catalog;
using ParkVision.Api.Contracts;
using System.Text.Json;
namespace ParkVision.Api.Tests;

public sealed class AvailabilityTests
{
    static readonly DateTime T=new(2026,12,12,12,0,0,DateTimeKind.Utc);
    static AvailabilitySnapshot Sample(string audience="live")=>new(1,"A",audience,new("map",1),1,null,new("epoch","1","opaque"),T,"unavailable",new(3,3,0),new(0,0,3,0),[],[],[
        new("A","free","area","level",null,"free",true,T,T.AddSeconds(1),1000,null,null),
        new("A","occupied","area","level",null,"occupied",true,T,T.AddSeconds(2),2000,null,null),
        new("A","unknown",null,null,null,"unknown",false,T,null,0,"no_coverage",new("free","held","demonstration",T.AddSeconds(1),1000))]);
    [Fact]
    public void ExclusiveExpiryAndCountsUseOneSerializationInstant()
    {
        var before=AvailabilityProjection.At(Sample(),T.AddSeconds(1).AddTicks(-10));Assert.Equal(1,before.Counts.Free);
        var exact=AvailabilityProjection.At(Sample(),T.AddSeconds(1));Assert.Equal(0,exact.Counts.Free);Assert.Equal(1,exact.Counts.Stale);Assert.Equal(1,exact.Counts.Occupied);Assert.Equal(1,exact.Coverage.FreshQualifiedSlots);
        Assert.Null(exact.Slots[0].ValidUntil);Assert.Null(exact.Slots[2].Estimate);Assert.Equal(0,exact.Slots[0].RemainingTtlMs);Assert.Equal(exact.Counts,AvailabilityProjection.Counts(exact.Slots));Assert.Equal(0,exact.Levels.Single().Counts.Free);
    }
    [Fact]
    public void ReplayCannotReintroduceSupersededFreeOrExtendDeadline()
    {
        var original=Sample();var current=original with{Slots=original.Slots.Select(s=>s.SlotId=="free"?s with{State="occupied"}:s with{ValidUntil=T.AddMilliseconds(500)}).ToArray()};
        var replay=AvailabilityProjection.At(original,T,current);
        Assert.Equal("unknown",replay.Slots[0].State);Assert.False(replay.Slots[0].Qualified);Assert.Equal(0,replay.Counts.Free);Assert.Equal(500,replay.Slots[1].RemainingTtlMs);
    }
    [Fact]
    public void PublicDtoHasAnExplicitPrivacyBoundary()
    {
        var bytes=WireJson.Bytes(AvailabilityProjection.At(Sample(),T));var json=System.Text.Encoding.UTF8.GetString(bytes);
        foreach(var forbidden in new[]{"authority_camera","session_id","agent_id","certificate","envelope","generation","rtsp","installation_epoch","backend_instance"})Assert.DoesNotContain(forbidden,json);
        using var doc=JsonDocument.Parse(bytes);Assert.Equal("A",doc.RootElement.GetProperty("parking_id").GetString());Assert.Equal(1,doc.RootElement.GetProperty("levels").GetArrayLength());
    }
    [Fact]
    public void HeartbeatOrLaterSerializationNeverRenewsEvidence()
    {
        var a=AvailabilityProjection.At(Sample(),T.AddMilliseconds(900));Assert.Equal(100,a.Slots[0].RemainingTtlMs);
        var b=AvailabilityProjection.At(a,T.AddSeconds(3));Assert.All(b.Slots,s=>Assert.False(s.Qualified));Assert.Equal(0,b.Counts.Free);Assert.Equal(0,b.Counts.Occupied);
    }
    [Fact]
    public async Task WaitingWriterRechecksExpiryBeforeSerializingHttpFrame()
    {
        var flags=System.Reflection.BindingFlags.NonPublic|System.Reflection.BindingFlags.Static;
        var writers=(SemaphoreSlim)typeof(AvailabilityEndpoints).GetField("Writers",flags)!.GetValue(null)!;
        for(int i=0;i<8;i++)await writers.WaitAsync();
        var http=new Microsoft.AspNetCore.Http.DefaultHttpContext();http.Response.Body=new MemoryStream();var now=T;
        Func<AvailabilitySnapshot,AvailabilitySnapshot> prepare=snapshot=>AvailabilityProjection.At(snapshot,now);
        var send=(Task)typeof(AvailabilityEndpoints).GetMethod("Send",flags)!.Invoke(null,[http,"snapshot",Sample(),"cursor",CancellationToken.None,prepare])!;
        try
        {
            Assert.False(send.IsCompleted);now=T.AddSeconds(3);writers.Release();
            await send.WaitAsync(TimeSpan.FromSeconds(2));
            var frame=System.Text.Encoding.UTF8.GetString(((MemoryStream)http.Response.Body).ToArray());
            Assert.Contains("event: snapshot",frame);
            using var doc=JsonDocument.Parse(frame.Split("data: ")[1].Trim());
            Assert.Equal(0,doc.RootElement.GetProperty("counts").GetProperty("free").GetInt32());
            Assert.All(doc.RootElement.GetProperty("slots").EnumerateArray(),s=>Assert.False(s.GetProperty("qualified").GetBoolean()));
        }
        finally{for(int i=0;i<7;i++)writers.Release();}
    }
}
