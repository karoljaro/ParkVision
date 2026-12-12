using System.Security.Cryptography;
using System.Text.Json;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.EngineIntegration;

namespace ParkVision.Api.Modules.OccupancyHistory;

public sealed record HistoryFact(long Sequence, DateTime RecordedAt, DateTime EffectiveAt, string Kind, HistoryContext Context, SlotEvidence[] Rows, long? CorrectionOf = null, bool IsTerminal = false);
public sealed record HistoryInterval(string SlotId, DateTime StartAt, DateTime EndAt, string State, string SourceClass, string Quality, HistoryContext Context, long FirstSequence, long LastSequence);
public sealed record SummaryKey(string SlotId, string BucketKind, DateTime StartAt, DateTime EndAt, string Dimension, string SourceClass, string Quality, string TimeZone, string Tzdb);
public sealed class Durations
{
    public long Free { get; set; } public long Occupied { get; set; } public long Unknown { get; set; } public long Stale { get; set; } public long Gap { get; set; } public long Coverage { get; set; }
    public long Configured => checked(Free + Occupied + Unknown + Stale + Gap);
    public void Add(string state, long us)
    {
        switch (state) { case "free": Free = checked(Free + us); break; case "occupied": Occupied = checked(Occupied + us); break; case "unknown": Unknown = checked(Unknown + us); break; case "stale": Stale = checked(Stale + us); break; case "gap": Gap = checked(Gap + us); break; default: throw new InvalidDataException("history_state"); }
        if (state is "free" or "occupied") Coverage = checked(Coverage + us);
    }
    public bool Same(Durations other) => Free == other.Free && Occupied == other.Occupied && Unknown == other.Unknown && Stale == other.Stale && Gap == other.Gap && Coverage == other.Coverage;
}

public static class HistoryReducer
{
    public const string Algorithm = "occupancy-duration-v2";
    public static HistoryFact[] Resolve(IEnumerable<HistoryFact> input)
    {
        var all = input.ToArray(); var replacements = all.Where(f => f.CorrectionOf is not null).GroupBy(f => f.CorrectionOf!.Value).ToDictionary(g => g.Key, g => g.MaxBy(f => f.Sequence)!);
        return all.Where(f => f.CorrectionOf is null).Select(f => replacements.TryGetValue(f.Sequence, out var r) ? r with { Sequence = f.Sequence } : f).OrderBy(f => f.EffectiveAt).ThenBy(f => f.Sequence).ToArray();
    }
    public static bool Dataset(HistoryContext c)=>c.SourceClass is not("live" or "unassigned");
    // Non-live episodes never fill physical availability or extend past their last
    // source timestamp. Terminal authority boundaries also cap future-clock evidence.
    public static IEnumerable<HistoryFact[]> Timelines(IEnumerable<HistoryFact> input)
    {
        var facts=Resolve(input);
        string Owner(HistoryFact f)=>$"{f.Context.InstallationEpoch}/{f.Context.AgentId}/{f.Context.Generation}/{f.Context.SessionId}/{f.Context.RunId}";
        var closed=facts.Where(f=>f.IsTerminal).GroupBy(Owner).ToDictionary(g=>g.Key,g=>g.Min(f=>f.EffectiveAt));
        return facts.Where(f=>f.IsTerminal||!closed.TryGetValue(Owner(f),out var at)||f.EffectiveAt<at)
            .Select(f=>!Dataset(f.Context)&&!f.IsTerminal ? f with { EffectiveAt=new[]{f.EffectiveAt,f.Context.AuthorityEffectiveFrom??f.EffectiveAt,f.Context.ConfigurationEffectiveFrom??f.EffectiveAt}.Max() }:f)
            .OrderBy(f=>f.EffectiveAt).ThenBy(f=>f.Sequence).GroupBy(f=>HistoryRetention.Timeline(f.Context)).Select(g=>g.ToArray());
    }
    public static List<HistoryInterval> Reduce(IEnumerable<HistoryFact> input, DateTime horizon)
    {
        var output = new List<HistoryInterval>();
        foreach (var facts in Timelines(input))
        {
            var barriers=facts.Where(f=>f.Kind=="history_gap").Select(f=>f.EffectiveAt).ToHashSet();
            for (int i = 0; i < facts.Length; i++)
            {
                var f = facts[i];
                var end = i + 1 < facts.Length ? facts[i + 1].EffectiveAt : Dataset(f.Context) ? f.EffectiveAt : horizon;
                if (end > horizon && !Dataset(f.Context)) end = horizon;
                if (end <= f.EffectiveAt) continue;
                bool gap = i + 1 < facts.Length && barriers.Contains(facts[i + 1].EffectiveAt);
                foreach (var row in f.Rows)
                {
                    Add(row, row.State, row.Deadline, "observed");
                    if (f.Context.Policy.Cameras.Any(c => c.TrustMode == "demonstration")) Add(row, row.State=="gap"?"gap":row.EstimateStatus == "held" ? "unknown" : row.EstimateState ?? "unknown", row.EstimateDeadline, "inferred");
                }
                void Add(SlotEvidence row, string state, DateTime? deadline, string quality)
                {
                    var until = deadline is { } d ? (d < end ? d : end) : end;
                    if (gap) Emit(f.EffectiveAt, end, "gap");
                    else
                    {
                        if (until > f.EffectiveAt) Emit(f.EffectiveAt, until, state);
                        if (until < end) Emit(until > f.EffectiveAt ? until : f.EffectiveAt, end, "stale");
                    }
                    void Emit(DateTime start, DateTime finish, string value)
                    {
                        if (finish <= start) return;
                        output.Add(new(row.SlotId, start, finish, value, f.Context.SourceClass, quality, f.Context, f.Sequence, f.Sequence));
                    }
                }
            }
        }
        // Lossless renewal compaction: dimensions/authority/session are part of context equality.
        var merged = new List<HistoryInterval>();
        foreach (var group in output.GroupBy(x => (x.SlotId, x.Quality, x.Context.RunId)))
        {
            HistoryInterval? previous = null;
            foreach (var interval in group.OrderBy(x => x.StartAt))
            {
                if (previous is not null && previous.EndAt == interval.StartAt && previous.State == interval.State && previous.State is not ("gap" or "stale") && HistoryIdentity.Context(previous.Context) == HistoryIdentity.Context(interval.Context))
                    previous = previous with { EndAt = interval.EndAt, LastSequence = interval.LastSequence };
                else { if (previous is not null) merged.Add(previous); previous = interval; }
            }
            if (previous is not null) merged.Add(previous);
        }
        return merged;
    }
    public static Dictionary<SummaryKey, Durations> Summaries(IEnumerable<HistoryInterval> intervals)
    {
        var result = new Dictionary<SummaryKey, Durations>();
        foreach (var interval in intervals)
        {
            foreach (var key in Buckets(interval))
            {
                var start = interval.StartAt > key.StartAt ? interval.StartAt : key.StartAt;
                var end = interval.EndAt < key.EndAt ? interval.EndAt : key.EndAt;
                if (end > start) { if (!result.TryGetValue(key, out var sum)) result[key] = sum = new(); sum.Add(interval.State, (end - start).Ticks / 10); }
            }
        }
        return result;
    }
    public static string Dimension(HistoryContext c) => HistoryIdentity.Dimension(c);
    public static IEnumerable<SummaryKey> Buckets(HistoryInterval i)
    {
        var dimension = Dimension(i.Context); var zone = HistoryIdentity.Zone(i.Context);
        var hour = new DateTime(i.StartAt.Year, i.StartAt.Month, i.StartAt.Day, i.StartAt.Hour, 0, 0, DateTimeKind.Utc);
        for (var start = hour; start < i.EndAt; start = start.AddHours(1)) yield return new("", "parking_hour", start, start.AddHours(1), dimension, i.SourceClass, i.Quality, zone.Id, i.Context.Tzdb);
        var date = TimeZoneInfo.ConvertTimeFromUtc(i.StartAt, zone).Date;
        while (true)
        {
            var start = Midnight(date, zone); var end = Midnight(date.AddDays(1), zone);
            if (start >= i.EndAt) break;
            if (end > i.StartAt)
            {
                yield return new(i.SlotId, "slot_day", start, end, dimension, i.SourceClass, i.Quality, zone.Id, i.Context.Tzdb);
                yield return new("", "parking_day", start, end, dimension, i.SourceClass, i.Quality, zone.Id, i.Context.Tzdb);
            }
            date = date.AddDays(1);
        }
    }
    public static DateTime Midnight(DateTime date, TimeZoneInfo zone)
    {
        var local = DateTime.SpecifyKind(date.Date, DateTimeKind.Unspecified);
        // Some zones change at midnight or skip a civil date. First valid instant defines the day.
        for (int minutes = 0; zone.IsInvalidTime(local) && minutes < 2880; minutes++) local = local.AddMinutes(1);
        if (zone.IsInvalidTime(local)) throw new InvalidDataException("timezone_boundary");
        if (zone.IsAmbiguousTime(local)) return DateTime.SpecifyKind(local - zone.GetAmbiguousTimeOffsets(local).Max(), DateTimeKind.Utc);
        return TimeZoneInfo.ConvertTimeToUtc(local, zone);
    }
}

// Independent endpoint sweep. It reads original facts, never the reducer's intervals.
// Used before marking summaries verified; tests additionally compare a hand-labelled timeline.
public static class HistoryOracle
{
    sealed record Event(DateTime Start,DateTime End,DateTime? Deadline,string State,string Quality,HistoryFact Fact,bool Gap);
    public static Dictionary<SummaryKey, Durations> Compute(IEnumerable<HistoryFact> input, DateTime horizon, DateTime? clipStart = null, DateTime? clipEnd = null)
    {
        var result=new Dictionary<SummaryKey,Durations>();
        foreach(var facts in HistoryReducer.Timelines(input))
        {
            var barriers=facts.Where(f=>f.Kind=="history_gap").Select(f=>f.EffectiveAt).ToHashSet();
            var end=HistoryReducer.Dataset(facts[0].Context)?facts[^1].EffectiveAt:horizon;
            var groups=new Dictionary<(string Slot,string Quality),List<Event>>();
            for(int i=0;i<facts.Length;i++)
            {
                var f=facts[i];var until=i+1<facts.Length?facts[i+1].EffectiveAt:end;if(until>end)until=end;
                if(until<=f.EffectiveAt)continue;
                var gap=i+1<facts.Length&&barriers.Contains(facts[i+1].EffectiveAt);
                foreach(var row in f.Rows)
                {
                    Add(row.SlotId,"observed",row.State,row.Deadline);
                    if(f.Context.Policy.Cameras.Any(c=>c.TrustMode=="demonstration"))Add(row.SlotId,"inferred",row.State=="gap"?"gap":row.EstimateStatus=="held"?"unknown":row.EstimateState??"unknown",row.EstimateDeadline);
                }
                void Add(string slot,string quality,string state,DateTime? deadline)
                {
                    var key=(slot,quality);if(!groups.TryGetValue(key,out var list))groups[key]=list=new();
                    list.Add(new(f.EffectiveAt,until,deadline,state,quality,f,gap));
                }
            }
            foreach(var (key,events) in groups)
            {
                var boundaries=events.SelectMany(e=>new DateTime?[]{e.Start,e.End,e.Deadline}).Where(x=>x is not null).Select(x=>x!.Value)
                    .Concat(new[]{clipStart,clipEnd}.Where(x=>x is not null).Select(x=>x!.Value)).Where(t=>t>=events[0].Start&&t<=end).Distinct().Order().ToArray();
                int current=-1;
                for(int n=0;n+1<boundaries.Length;n++)
                {
                    var a=boundaries[n];var b=boundaries[n+1];
                    if(clipStart is{} lower&&b<=lower||clipEnd is{} upper&&a>=upper)continue;
                    while(current+1<events.Count&&events[current+1].Start<=a)current++;
                    if(current<0||a>=b)continue;var e=events[current];if(a>=e.End)continue;
                    var state=e.Gap?"gap":e.Deadline is{} d&&a>=d?"stale":e.State;
                    var atom=new HistoryInterval(key.Slot,a,b,state,e.Fact.Context.SourceClass,key.Quality,e.Fact.Context,e.Fact.Sequence,e.Fact.Sequence);
                    foreach(var bucket in HistoryReducer.Buckets(atom))
                    {
                        var lo=a>bucket.StartAt?a:bucket.StartAt;var hi=b<bucket.EndAt?b:bucket.EndAt;
                        if(!result.TryGetValue(bucket,out var duration))result[bucket]=duration=new();duration.Add(state,(hi-lo).Ticks/10);
                    }
                }
            }
        }
        return result;
    }
}
