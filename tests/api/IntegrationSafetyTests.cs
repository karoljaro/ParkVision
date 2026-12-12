using Google.Protobuf;
using Microsoft.Extensions.Configuration;
using Npgsql;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Api.Modules.OccupancyHistory;
using ParkVision.Integration.V1;
using Xunit;

namespace ParkVision.Api.Tests;

public class IntegrationSafetyTests
{
    static readonly DateTime T = new(2026, 12, 11, 12, 0, 0, DateTimeKind.Utc);
    static HistoryContext Context(string timezone = "Europe/Warsaw") => new(Guid.NewGuid().ToString(), Guid.NewGuid().ToString(), "agent", "parking", "1", "session", "run", "live", "host_utc", timezone, TimeZonePin.Version,
        new("parking", "map", 1, new string('a',64), 1, "rtsp", "live", [new("camera", "qualified", 1, new string('b',64))], [new("slot", "camera")]), ["camera-session"]);
    static HistoryFact Fact(HistoryContext context, long sequence, int second, string state, int? until, string kind = "observation") => new(sequence, T.AddSeconds(second), T.AddSeconds(second), kind, context, [new("slot",state,until is { } n ? T.AddSeconds(n) : null,"camera","observed",null,null,null)]);
    static Durations Parking(Dictionary<SummaryKey, Durations> summaries) => summaries.Single(p => p.Key.BucketKind == "parking_hour").Value;
    [Fact]
    public void OverlappingStreamsShareParkingMessageAndByteBudgets()
    {
        var parking=Guid.NewGuid().ToString();var values=Enumerable.Range(0,4).Select(_=>PublicationBudget.Acquire(parking,4*1024*1024)).ToArray();
        try
        {
            Assert.Equal(Grpc.Core.StatusCode.ResourceExhausted,Assert.Throws<Grpc.Core.RpcException>(()=>PublicationBudget.Acquire(parking,1)).StatusCode);
            using var independent=PublicationBudget.Acquire(parking+"/other",6*1024*1024);
            values[0].Dispose();values[0].Dispose();using var replacement=PublicationBudget.Acquire(parking,4*1024*1024);
        }
        finally{foreach(var value in values)value.Dispose();}
        using var a=PublicationBudget.Acquire(parking,6*1024*1024);using var b=PublicationBudget.Acquire(parking,6*1024*1024);using var c=PublicationBudget.Acquire(parking,3*1024*1024);
        Assert.Throws<Grpc.Core.RpcException>(()=>PublicationBudget.Acquire(parking,2*1024*1024));
    }
    [Fact]
    public void StreamingManifestHashMatchesTheExistingCanonicalBytes()
    {
        var input=new[]{Fact(Context(),1,0,"unknown",null)};
        Assert.Equal(Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(ParkVision.Api.Contracts.WireJson.Bytes(input))),HistoryIdentity.Fingerprint(input));
    }
    [Fact]
    public void DatabaseJsonOffsetsRemainUtcRegardlessOfApiHostTimezone()
    {
        var date=System.Text.Json.JsonSerializer.Deserialize<DateTime>("\"2026-12-11T12:00:00+00:00\"",IntegrationJson.Options);
        Assert.Equal(DateTimeKind.Utc,date.Kind);Assert.Equal(T,date);
        var same=System.Text.Json.JsonSerializer.Deserialize<DateTime>("\"2026-12-11T17:45:00+05:45\"",IntegrationJson.Options);Assert.Equal(date,same);
    }
    [Fact]
    public void DurationsFollowEvidenceAndExclusiveExpiry()
    {
        var c = Context(); var facts = new[] { Fact(c,1,0,"unknown",null), Fact(c,2,1,"free",5), Fact(c,3,3,"free",8), Fact(c,4,7,"occupied",10) };
        var intervals = HistoryReducer.Reduce(facts, T.AddSeconds(12));
        var summaries = HistoryReducer.Summaries(intervals); var sum = Parking(summaries);
        Assert.Equal(6_000_000, sum.Free); Assert.Equal(3_000_000,sum.Occupied); Assert.Equal(1_000_000,sum.Unknown); Assert.Equal(2_000_000,sum.Stale); Assert.Equal(12_000_000,sum.Configured);
        var oracle = HistoryOracle.Compute(facts,T.AddSeconds(12)); Assert.Equal(summaries.Count,oracle.Count); Assert.All(summaries,p => Assert.True(p.Value.Same(oracle[p.Key])));
        Assert.Equal(1,intervals.Count(i => i.State=="free"));
    }
    [Fact]
    public void RenewalAfterExpiryAndGapDoNotInventCoverage()
    {
        var c = Context(); var facts = new[] { Fact(c,1,0,"free",5),Fact(c,2,6,"free",8),Fact(c,3,7,"occupied",9,"history_gap") };
        var sums = HistoryReducer.Summaries(HistoryReducer.Reduce(facts,T.AddSeconds(10))); var sum = Parking(sums);
        Assert.Equal(5_000_000,sum.Free); Assert.Equal(2_000_000,sum.Stale); Assert.Equal(1_000_000,sum.Gap); Assert.Equal(2_000_000,sum.Occupied);
        Assert.True(sum.Same(Parking(HistoryOracle.Compute(facts,T.AddSeconds(10)))));
    }
    [Fact]
    public void CorrectionReplacesInsteadOfCountingTwiceAndSessionDoesNotMerge()
    {
        var c = Context(); var original = Fact(c,1,0,"free",10); var correction = Fact(c,3,0,"occupied",10) with { CorrectionOf=1 };
        var next = Fact(c with { SessionId="next",RunId="next-run" },2,5,"occupied",10);
        var intervals=HistoryReducer.Reduce([original,next,correction],T.AddSeconds(10));
        Assert.Equal(2,intervals.Count); var sum=Parking(HistoryReducer.Summaries(intervals)); Assert.Equal(0,sum.Free); Assert.Equal(10_000_000,sum.Occupied);
    }
    [Fact]
    public void TerminalAuthorityBoundaryPreventsFutureTimestampResurrection()
    {
        var c=Context();var old=Fact(c,1,1,"free",10);var close=Fact(c,2,0,"gap",null) with{IsTerminal=true};
        var intervals=HistoryReducer.Reduce([old,close],T.AddSeconds(3));
        Assert.DoesNotContain(intervals,i=>i.State=="free");Assert.Equal(3_000_000,Parking(HistoryReducer.Summaries(intervals)).Gap);
    }
    [Fact]
    public void HostClockDemonstrationDoesNotExtendOrReplacePhysicalTimeline()
    {
        var live=Context();var demo=live with{SourceClass="demonstration",RunId="demo"};
        var intervals=HistoryReducer.Reduce([Fact(live,1,0,"free",10),Fact(demo,2,1,"unknown",null),Fact(demo,3,2,"unknown",null)],T.AddSeconds(5));
        Assert.Equal(5_000_000,HistoryReducer.Summaries(intervals).Single(p=>p.Key.BucketKind=="parking_hour"&&p.Key.SourceClass=="live").Value.Free);
        Assert.Equal(1_000_000,HistoryReducer.Summaries(intervals).Single(p=>p.Key.BucketKind=="parking_hour"&&p.Key.SourceClass=="demonstration").Value.Unknown);
    }
    [Fact]
    public void IndependentReplayRunsKeepDistinctTimeDimensions()
    {
        var a=Context() with {ClockDomain="controlled_replay",SourceClass="replay",RunId="run-a"};var b=a with{RunId="run-b"};
        var facts=new[]{Fact(a,1,0,"unknown",null),Fact(a,2,2,"unknown",null),Fact(b,3,0,"unknown",null),Fact(b,4,2,"unknown",null)};
        var sums=HistoryReducer.Summaries(HistoryReducer.Reduce(facts,T.AddSeconds(3)));
        Assert.Equal(2,sums.Count(p=>p.Key.BucketKind=="parking_hour"));
        Assert.All(sums.Where(p=>p.Key.BucketKind=="parking_hour"),p=>Assert.Equal(2_000_000,p.Value.Configured));
    }
    [Fact]
    public void ExclusiveMicrosecondDeadlineAlsoFiltersDemonstrationEstimates()
    {
        var deadline=T.AddSeconds(2);var rows=new[]{new SlotEvidence("slot","free",deadline,"camera","observed","free",deadline,"confirmed")};
        Assert.Equal("free",IntegrationStore.ProjectAt(rows,deadline.AddTicks(-10))[0].State);
        foreach(var now in new[]{deadline,deadline.AddTicks(10)})
        {
            var row=IntegrationStore.ProjectAt(rows,now)[0];Assert.Equal("unknown",row.State);Assert.Null(row.EstimateState);
        }
    }
    [Fact]
    public void ArchivedTimezoneRulesRemainUsableAfterTheHostTzdbChanges()
    {
        var zone=TimeZoneInfo.FindSystemTimeZoneById("Europe/Warsaw");var c=Context() with{Tzdb="archived-original-version",TimeZoneRules=zone.ToSerializedString()};
        var copy=HistoryIdentity.Zone(c);Assert.True(zone.HasSameRules(copy));
        var date=new DateTime(2026,10,25);Assert.Equal(25,(HistoryReducer.Midnight(date.AddDays(1),copy)-HistoryReducer.Midnight(date,copy)).TotalHours);
    }
    [Theory]
    [InlineData("Europe/Warsaw",2026,3,29,23)]
    [InlineData("Europe/Warsaw",2026,10,25,25)]
    [InlineData("Asia/Kathmandu",2026,12,11,24)]
    public void CivilDaysUseActualUtcBoundaries(string id,int y,int m,int d,int hours)
    {
        var zone=TimeZoneInfo.FindSystemTimeZoneById(id); var date=new DateTime(y,m,d); var start=HistoryReducer.Midnight(date,zone);var end=HistoryReducer.Midnight(date.AddDays(1),zone);
        Assert.Equal(hours,(end-start).TotalHours);
        if(id=="Asia/Kathmandu") Assert.Equal(15,start.Minute);
    }
    [Fact]
    public void WireRejectsAmbiguousAndMalformedFields()
    {
        Assert.Throws<InvalidDataException>(()=>StrictWire.Validate(new byte[]{8,1,8,1},PublicationEnvelope.Descriptor));
        Assert.Throws<InvalidDataException>(()=>StrictWire.Validate(new byte[]{248,7,0},PublicationEnvelope.Descriptor));
        Assert.Throws<InvalidDataException>(()=>StrictWire.Validate(new byte[]{136,1,99},PublicationEnvelope.Descriptor));
        Assert.Throws<InvalidDataException>(()=>StrictWire.Validate(new byte[]{8,129,0},PublicationEnvelope.Descriptor));
        Assert.Throws<InvalidDataException>(()=>StrictWire.Validate(new byte[]{16,2},LeaseStatus.Descriptor));
        Assert.Throws<System.Text.DecoderFallbackException>(()=>StrictWire.Validate(new byte[]{10,1,255},Pin.Descriptor));
        var envelope=new PublicationEnvelope{EventIndex=ulong.MaxValue,FencingGeneration=ulong.MaxValue};StrictWire.Validate(envelope.ToByteArray(),PublicationEnvelope.Descriptor);
        Assert.Equal(ulong.MaxValue,PublicationEnvelope.Parser.ParseFrom(envelope.ToByteArray()).EventIndex);
    }
    [Fact]
    public void MonotonicClockDoesNotResurrectAndLargeJumpFailsClosed()
    {
        var time=new TestTime();var clock=new IntegrationClock(time,new ConfigurationBuilder().Build());var start=clock.Now;
        time.Advance(TimeSpan.FromSeconds(1));time.Utc-=TimeSpan.FromMilliseconds(100);Assert.Equal(start.AddSeconds(1),clock.Now);
        time.Utc-=TimeSpan.FromSeconds(1);Assert.Throws<Grpc.Core.RpcException>(()=>clock.Now);time.Utc+=TimeSpan.FromSeconds(1);Assert.Throws<Grpc.Core.RpcException>(()=>clock.Now);
    }
    [Fact]
    public async Task PrivateRuntimeRoleCannotWriteCatalogOrReadFromPublicRole()
    {
        var cs=Environment.GetEnvironmentVariable("PARKVISION_INGEST_CONNECTION")??throw new InvalidOperationException("Real private runtime DB connection required.");
        await using var c=new NpgsqlConnection(cs);await c.OpenAsync();
        await using var cmd=new NpgsqlCommand("SELECT has_table_privilege(current_user,'public.parkings','UPDATE'),has_table_privilege(current_user,'engine_integration.authority','UPDATE'),has_schema_privilege('parkvision_public','engine_integration','USAGE'),has_table_privilege(current_user,'engine_integration.enrollments','INSERT')",c);
        await using var r=await cmd.ExecuteReaderAsync();Assert.True(await r.ReadAsync());Assert.False(r.GetBoolean(0));Assert.True(r.GetBoolean(1));Assert.False(r.GetBoolean(2));Assert.False(r.GetBoolean(3));
    }
    [Fact]
    public async Task OriginalAcceptedEngineAndAgentEnvelopesPassCurrentFullValidator()
    {
        var cs=Environment.GetEnvironmentVariable("PARKVISION_INGEST_CONNECTION")??throw new InvalidOperationException("Real private runtime DB connection required.");
        await using var c=new NpgsqlConnection(cs);await c.OpenAsync();
        await using var cmd=new NpgsqlCommand("SELECT envelope_wire,fingerprint FROM engine_integration.inbox WHERE envelope_wire IS NOT NULL",c);
        await using var r=await cmd.ExecuteReaderAsync();int count=0;
        while(await r.ReadAsync())
        {
            var value=PublicationValidator.Read(new FrozenPublication{EnvelopeWire=ByteString.CopyFrom((byte[])r[0]),EnvelopeSha256=ByteString.CopyFrom((byte[])r[1])});
            Assert.NotEmpty(value.Slots);count++;
        }
        Assert.True(count>=12,"Real two-unit Engine/Agent E2E must have committed before this regression check.");
    }
    [Fact]
    public async Task SourceV2IsIndependentlyValidatedEvenForAnEnrolledAgent()
    {
        var cs=Environment.GetEnvironmentVariable("PARKVISION_INGEST_CONNECTION")??throw new InvalidOperationException("Real DB required");
        await using var connection=new NpgsqlConnection(cs);await connection.OpenAsync();
        await using var command=new NpgsqlCommand("SELECT envelope_wire FROM engine_integration.inbox WHERE envelope_wire IS NOT NULL LIMIT 1",connection);
        var original=PublicationEnvelope.Parser.ParseFrom((byte[])(await command.ExecuteScalarAsync())!);
        void Rejected(Action<System.Text.Json.Nodes.JsonObject> change)
        {
            var envelope=original.Clone();var node=System.Text.Json.Nodes.JsonNode.Parse(envelope.SnapshotUtf8.ToStringUtf8())!.AsObject();change(node);
            var raw=System.Text.Json.JsonSerializer.SerializeToUtf8Bytes(node);envelope.SnapshotUtf8=ByteString.CopyFrom(raw);envelope.SnapshotSha256=ByteString.CopyFrom(System.Security.Cryptography.SHA256.HashData(raw));
            var wire=envelope.ToByteArray();Assert.ThrowsAny<Exception>(()=>PublicationValidator.Read(new FrozenPublication{EnvelopeWire=ByteString.CopyFrom(wire),EnvelopeSha256=ByteString.CopyFrom(System.Security.Cryptography.SHA256.HashData(wire))}));
        }
        Rejected(n=>n["schema_version"]=1);Rejected(n=>n.Remove("publication"));Rejected(n=>n["unexpected"]=true);
        Rejected(n=>n["publication"]!["event_index"]=7);Rejected(n=>n["confirmed_free"]=true);
        Rejected(n=>n["slots"]![0]!["confirmed_available"]=true);Rejected(n=>n["slots"]![0]!["authority_camera_id"]="foreign");
        Rejected(n=>n["cameras"]![0]!["session_id"]="foreign-session");Rejected(n=>n["as_of"]="not-a-time");
        Rejected(n=>n["cameras"]![0]!["source_clock"]!["offset_seconds"]=System.Text.Json.Nodes.JsonNode.Parse("1e9999"));
    }
    sealed class TestTime : TimeProvider
    {
        public DateTimeOffset Utc=T;long ticks;
        public override DateTimeOffset GetUtcNow()=>Utc;
        public override long GetTimestamp()=>ticks;
        public override long TimestampFrequency=>TimeSpan.TicksPerSecond;
        public void Advance(TimeSpan span){Utc+=span;ticks+=span.Ticks;}
    }
}
