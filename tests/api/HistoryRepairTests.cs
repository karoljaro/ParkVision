using System.Text.Json;
using Microsoft.Extensions.Configuration;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Api.Modules.OccupancyHistory;
using Xunit;

namespace ParkVision.Api.Tests;

public sealed class HistoryRepairTests
{
    static IntegrationDatabase Database()=>new(new ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string,string?>{
        ["ConnectionStrings:Integration"]=Environment.GetEnvironmentVariable("PARKVISION_HISTORY_TEST_CONNECTION")??throw new InvalidOperationException("Real isolated history fixture database required")}).Build());
    static string Json<T>(T value)=>JsonSerializer.Serialize(value,IntegrationJson.Options);
    static async Task<HistoryContext> Context(IntegrationTransaction tx)
    {
        var raw=(string)(await tx.Scalar("SELECT context::text FROM engine_integration.history_facts WHERE jsonb_array_length(context->'policy'->'slots')=6 AND context->>'source_class'='demonstration' LIMIT 1",default))!;
        return JsonSerializer.Deserialize<HistoryContext>(raw,IntegrationJson.Options)! with{RunId=Guid.NewGuid().ToString("N"),SessionId=Guid.NewGuid().ToString("N")};
    }
    [Fact]
    public async Task TerminalFenceSurvivesSeveralDistantWindowReads()
    {
        await using var db=Database();await using var tx=await db.Begin(default);var c=await Context(tx);var t=DateTime.UtcNow.Date.AddDays(2);
        c=c with{SourceClass="live",ClockDomain="host_utc",AuthorityEffectiveFrom=t,Policy=c.Policy with{Cameras=c.Policy.Cameras.Select(x=>x with{TrustMode="qualified"}).ToArray()}};
        await tx.Execute("DELETE FROM engine_integration.history_timelines WHERE parking_id=@p0; DELETE FROM engine_integration.history_seeds WHERE parking_id=@p0; DELETE FROM engine_integration.history_seals WHERE parking_id=@p0; DELETE FROM engine_integration.history_facts WHERE parking_id=@p0",default,c.ParkingId);
        var rows=c.Policy.Slots.Select(s=>new SlotEvidence(s.SlotId,"free",t.AddSeconds(304),s.AuthorityCameraId,"observed",null,null,null)).ToArray();
        var gap=rows.Select(s=>s with{State="gap",Deadline=null}).ToArray();
        await tx.Execute("INSERT INTO engine_integration.history_timelines(parking_id,timeline,clock_domain,first_effective,last_effective,dataset) VALUES(@p0,'host_utc','host_utc',@p1,@p2,false)",default,c.ParkingId,t.AddSeconds(299.8),t.AddSeconds(299.9));
        foreach(var f in new[]{new HistoryFact(9991,t,t.AddSeconds(299.9),"observation",c,rows),new HistoryFact(9992,t,t.AddSeconds(299.8),"transfer",c,gap,IsTerminal:true)})
            await tx.Execute("INSERT INTO engine_integration.history_facts(parking_id,sequence,event_id,recorded_at,effective_at,kind,context,rows,is_terminal) VALUES(@p0,@p1,@p2,clock_timestamp(),@p3,@p4,@p5::jsonb,@p6::jsonb,@p7)",default,c.ParkingId,f.Sequence,Guid.NewGuid(),f.EffectiveAt,f.Kind,Json(c),Json(f.Rows),f.IsTerminal);
        foreach(var minutes in new[]{5,10,30,120})
        {
            var start=t.AddMinutes(minutes);var end=start.AddMinutes(5);var selected=await HistoryProcessor.ReadWindow(tx,c.ParkingId,start,end,99999,default);
            Assert.Contains(selected,f=>f.IsTerminal);
            var intervals=HistoryReducer.Reduce(selected,end).Where(i=>i.Quality=="observed"&&i.EndAt>start&&i.StartAt<end).ToArray();
            Assert.All(intervals,i=>Assert.Equal("gap",i.State));
            Assert.Equal(1_800_000_000L,intervals.Sum(i=>(Math.Min(end.Ticks,i.EndAt.Ticks)-Math.Max(start.Ticks,i.StartAt.Ticks))/10));
        }
        // Disposal rolls back all fixture mutations.
    }
    [Fact]
    public async Task AdaptiveSourceBatchShrinksInsteadOfLosingFacts()
    {
        await using var db=Database();await using var tx=await db.Begin(default);var c=await Context(tx);var start=DateTime.UtcNow.Date.AddYears(10);
        await tx.Execute("DELETE FROM engine_integration.history_timelines WHERE parking_id=@p0; DELETE FROM engine_integration.history_seals WHERE parking_id=@p0",default,c.ParkingId);
        await tx.Execute("INSERT INTO engine_integration.history_timelines(parking_id,timeline,clock_domain,first_effective,last_effective,dataset,closed) VALUES(@p0,@p1,'controlled_replay',@p2,@p3,true,true)",default,c.ParkingId,c.RunId,start,start.AddSeconds(3));
        var rows=c.Policy.Slots.Select(s=>new SlotEvidence(s.SlotId,"unknown",null,s.AuthorityCameraId,"observed",null,null,null)).ToArray();
        for(int i=0;i<4;i++)await tx.Execute("INSERT INTO engine_integration.history_facts(parking_id,sequence,event_id,recorded_at,effective_at,kind,context,rows) VALUES(@p0,@p1,@p2,clock_timestamp(),@p3,'observation',@p4::jsonb,@p5::jsonb)",default,c.ParkingId,1000000+i,Guid.NewGuid(),start.AddSeconds(i),Json(c),Json(rows));
        var batch=await HistoryProcessor.ReadBatch(tx,c.ParkingId,start,start.AddSeconds(30),1000010,default,maxFacts:3);
        Assert.InRange(batch.Facts.Count,1,3);Assert.True(batch.End>start&&batch.End<start.AddSeconds(3));
    }
    [Fact]
    public async Task RepeatedSourceTimeKeepsLastObservationWithoutQuotaDeadEnd()
    {
        await using var db=Database();await using var tx=await db.Begin(default);var c=await Context(tx);var start=DateTime.UtcNow.Date.AddYears(10);
        await tx.Execute("DELETE FROM engine_integration.history_timelines WHERE parking_id=@p0; DELETE FROM engine_integration.history_seals WHERE parking_id=@p0",default,c.ParkingId);
        await tx.Execute("INSERT INTO engine_integration.history_timelines(parking_id,timeline,clock_domain,first_effective,last_effective,dataset,closed) VALUES(@p0,@p1,'controlled_replay',@p2,@p2,true,true)",default,c.ParkingId,c.RunId,start);
        var rows=c.Policy.Slots.Select(s=>new SlotEvidence(s.SlotId,"unknown",null,s.AuthorityCameraId,"observed",null,null,null)).ToArray();
        await tx.Execute("INSERT INTO engine_integration.history_facts(parking_id,sequence,event_id,recorded_at,effective_at,kind,context,rows) SELECT @p0,1000000+n,gen_random_uuid(),clock_timestamp(),@p1,'observation',@p2::jsonb,@p3::jsonb FROM generate_series(0,1001)n",default,c.ParkingId,start,Json(c),Json(rows));
        var facts=await HistoryProcessor.ReadWindow(tx,c.ParkingId,start,start.AddSeconds(1),1002000,default,maxFacts:3);
        Assert.Single(facts);Assert.Equal(1001001,facts[0].Sequence);
        Assert.Equal(1002L,(long)(await tx.Scalar("SELECT count(*) FROM engine_integration.history_facts WHERE parking_id=@p0 AND timeline=@p1",default,c.ParkingId,c.RunId))!);
    }
    [Theory]
    [InlineData("heartbeat",true,3)]
    [InlineData("observation",true,3)]
    [InlineData("observation",false,3)]
    [InlineData("heartbeat",true,30)]
    [InlineData("observation",false,31)]
    public async Task EqualTimestampGapIsASeparateBarrierAcrossBatchEdges(string kind,bool gapFirst,int second)
    {
        await using var db=Database();await using var tx=await db.Begin(default);var c=await Context(tx);var start=DateTime.UtcNow.Date.AddDays(1);
        c=c with{SourceClass="live",ClockDomain="host_utc",AuthorityEffectiveFrom=start,Policy=c.Policy with{Cameras=c.Policy.Cameras.Select(x=>x with{TrustMode="qualified"}).ToArray()}};
        await tx.Execute("DELETE FROM engine_integration.history_timelines WHERE parking_id=@p0; DELETE FROM engine_integration.history_seeds WHERE parking_id=@p0; DELETE FROM engine_integration.history_seals WHERE parking_id=@p0; DELETE FROM engine_integration.history_facts WHERE parking_id=@p0",default,c.ParkingId);
        var free=c.Policy.Slots.Select(s=>new SlotEvidence(s.SlotId,"free",start.AddSeconds(second+2),s.AuthorityCameraId,"observed",null,null,null)).ToArray();var unknown=free.Select(s=>s with{State="unknown",Deadline=null}).ToArray();
        await tx.Execute("INSERT INTO engine_integration.history_timelines(parking_id,timeline,clock_domain,first_effective,last_effective,dataset) VALUES(@p0,'host_utc','host_utc',@p1,@p2,false)",default,c.ParkingId,start,start.AddSeconds(second));
        var facts=new[]{new HistoryFact(1000001,start,start,"observation",c,free),new HistoryFact(1000002,start,start.AddSeconds(second),gapFirst?"history_gap":kind,c,gapFirst?unknown:free),new HistoryFact(1000003,start,start.AddSeconds(second),gapFirst?kind:"history_gap",c,gapFirst?free:unknown)};
        foreach(var f in facts)await tx.Execute("INSERT INTO engine_integration.history_facts(parking_id,sequence,event_id,recorded_at,effective_at,kind,context,rows) VALUES(@p0,@p1,gen_random_uuid(),clock_timestamp(),@p2,@p3,@p4::jsonb,@p5::jsonb)",default,c.ParkingId,f.Sequence,f.EffectiveAt,f.Kind,Json(c),Json(f.Rows));
        for(var at=start;at<start.AddSeconds(second);)
        {
            var batch=await HistoryProcessor.ReadBatch(tx,c.ParkingId,at,start.AddSeconds(second+1),1000010,default);
            Assert.Contains(batch.Facts,f=>f.Kind=="history_gap");
            var until=batch.End<start.AddSeconds(second)?batch.End:start.AddSeconds(second);
            var intervals=HistoryReducer.Reduce(batch.Facts,batch.End).Where(x=>x.Quality=="observed"&&x.EndAt>at&&x.StartAt<until).ToArray();
            Assert.All(intervals,x=>Assert.Equal("gap",x.State));
            Assert.Equal((until-at).Ticks/10*6,intervals.Sum(x=>(Math.Min(x.EndAt.Ticks,until.Ticks)-Math.Max(x.StartAt.Ticks,at.Ticks))/10));
            Assert.Equal(0,HistoryOracle.Compute(batch.Facts,batch.End,at,until).Where(p=>p.Key.BucketKind=="parking_hour"&&p.Key.Quality=="observed").Sum(p=>p.Value.Coverage));at=batch.End;
        }
        var after=HistoryReducer.Reduce(await HistoryProcessor.ReadWindow(tx,c.ParkingId,start,start.AddSeconds(second+1),1000010,default),start.AddSeconds(second+1)).Where(x=>x.Quality=="observed"&&x.StartAt>=start.AddSeconds(second)).ToArray();
        Assert.All(after,x=>Assert.Equal(gapFirst?"free":"unknown",x.State));
    }
    [Fact]
    public async Task ThousandsOfEqualTimestampGapsKeepABoundedBarrierAndLastState()
    {
        await using var db=Database();await using var tx=await db.Begin(default);var c=await Context(tx);var start=DateTime.UtcNow.Date.AddYears(10);
        await tx.Execute("DELETE FROM engine_integration.history_timelines WHERE parking_id=@p0; DELETE FROM engine_integration.history_seeds WHERE parking_id=@p0; DELETE FROM engine_integration.history_seals WHERE parking_id=@p0",default,c.ParkingId);
        await tx.Execute("INSERT INTO engine_integration.history_timelines(parking_id,timeline,clock_domain,first_effective,last_effective,dataset,closed) VALUES(@p0,@p1,'controlled_replay',@p2,@p3,true,true)",default,c.ParkingId,c.RunId,start,start.AddSeconds(30));
        var free=c.Policy.Slots.Select(s=>new SlotEvidence(s.SlotId,"free",start.AddSeconds(40),s.AuthorityCameraId,"observed",null,null,null)).ToArray();var unknown=free.Select(s=>s with{State="unknown",Deadline=null}).ToArray();
        await tx.Execute("INSERT INTO engine_integration.history_facts(parking_id,sequence,event_id,recorded_at,effective_at,kind,context,rows) SELECT @p0,2000000+n,gen_random_uuid(),clock_timestamp(),CASE WHEN n=0 THEN @p1::timestamptz ELSE @p1::timestamptz+interval '30 seconds' END,CASE WHEN n=0 THEN 'observation' WHEN n%2=1 THEN 'history_gap' ELSE 'heartbeat' END,@p2::jsonb,CASE WHEN n=0 THEN @p3::jsonb ELSE @p4::jsonb END FROM generate_series(0,9000)n",default,c.ParkingId,start,Json(c),Json(free),Json(unknown));
        var facts=await HistoryProcessor.ReadWindow(tx,c.ParkingId,start,start.AddMinutes(1),2010000,default,maxFacts:4);
        Assert.Equal(3,facts.Count);Assert.Single(facts,f=>f.Kind=="history_gap");
        var sum=HistoryReducer.Summaries(HistoryReducer.Reduce(facts,start.AddMinutes(1))).Single(p=>p.Key.BucketKind=="parking_hour"&&p.Key.Quality=="observed").Value;
        Assert.Equal(180_000_000L,sum.Gap);Assert.Equal(0,sum.Free);Assert.Equal(0,sum.Coverage);
        Assert.Equal(9001L,(long)(await tx.Scalar("SELECT count(*) FROM engine_integration.history_facts WHERE parking_id=@p0 AND timeline=@p1",default,c.ParkingId,c.RunId))!);
    }
    [Fact]
    public async Task MissingSingleAndAllPermanentSummariesFailIndependentTotalsCheck()
    {
        await using var db=Database();await using var tx=await db.Begin(default);
        var raw=(string)(await tx.Scalar("SELECT json_build_object('parking',d.parking_id,'run',d.replay_run)::text FROM engine_integration.history_dimensions d JOIN engine_integration.history_contributions c ON c.parking_id=d.parking_id AND c.key_json->>'dimension'=d.dimension WHERE d.replay_run<>'' AND c.algorithm='occupancy-duration-v2' LIMIT 1",default))!;
        using var doc=JsonDocument.Parse(raw);var parking=doc.RootElement.GetProperty("parking").GetString()!;var run=doc.RootElement.GetProperty("run").GetString()!;
        var runs=Json(new[]{new HistoryRetention.ReplayScope(parking,run)});var before=new DateTime(2020,1,1,0,0,0,DateTimeKind.Utc);
        await HistoryRetention.VerifySummaries(tx,[parking],before,runs,default);
        await tx.Execute("SAVEPOINT totals_ok",default);
        await tx.Execute("UPDATE engine_integration.history_contributions c SET algorithm='occupancy-duration-v1' FROM engine_integration.history_dimensions d WHERE c.parking_id=d.parking_id AND c.key_json->>'dimension'=d.dimension AND d.parking_id=@p0 AND d.replay_run=@p1",default,parking,run);
        await Assert.ThrowsAsync<InvalidDataException>(()=>HistoryRetention.VerifySummaries(tx,[parking],before,runs,default));
        await tx.Execute("ROLLBACK TO SAVEPOINT totals_ok",default);
        await tx.Execute("DELETE FROM engine_integration.history_summaries WHERE parking_id=@p0 AND key_hash=(SELECT s.key_hash FROM engine_integration.history_summaries s JOIN engine_integration.history_dimensions d USING(parking_id,dimension) WHERE s.parking_id=@p0 AND d.replay_run=@p1 LIMIT 1)",default,parking,run);
        Assert.Equal("permanent_summary_reproduction_failed",(await Assert.ThrowsAsync<InvalidDataException>(()=>HistoryRetention.VerifySummaries(tx,[parking],before,runs,default))).Message);
        await tx.Execute("DELETE FROM engine_integration.history_summaries s USING engine_integration.history_dimensions d WHERE s.parking_id=d.parking_id AND s.dimension=d.dimension AND d.parking_id=@p0 AND d.replay_run=@p1",default,parking,run);
        await Assert.ThrowsAsync<InvalidDataException>(()=>HistoryRetention.VerifySummaries(tx,[parking],before,runs,default));
        await tx.Execute("ROLLBACK TO SAVEPOINT totals_ok; UPDATE engine_integration.history_summaries SET unknown_us=unknown_us+1,configured_us=configured_us+1 WHERE parking_id=@p0 AND key_hash=(SELECT s.key_hash FROM engine_integration.history_summaries s JOIN engine_integration.history_dimensions d USING(parking_id,dimension) WHERE s.parking_id=@p0 AND d.replay_run=@p1 LIMIT 1)",default,parking,run);
        await Assert.ThrowsAsync<InvalidDataException>(()=>HistoryRetention.VerifySummaries(tx,[parking],before,runs,default));
    }
}
