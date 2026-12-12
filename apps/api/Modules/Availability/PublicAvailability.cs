using System.Globalization;
using ParkVision.Api.Modules.Catalog;
namespace ParkVision.Api.Modules.Availability;

public sealed record AvailabilityStream(string Epoch, string Sequence, string Cursor);
public sealed record AvailabilityCounts(int Free, int Occupied, int Unknown, int Stale);
public sealed record AvailabilityEstimate(string State, string Status, string TrustMode, DateTime ValidUntil, long RemainingTtlMs);
public sealed record AvailabilitySlot(string ParkingId, string SlotId, string? AreaId, string? LevelId, string? SectorId,
    string State, bool Qualified, DateTime? EffectiveAt, DateTime? ValidUntil, long RemainingTtlMs, string? Reason, AvailabilityEstimate? Estimate);
public sealed record AvailabilityGroup(string Id, AvailabilityCounts Counts);
public sealed record AvailabilitySnapshot(int SchemaVersion, string ParkingId, string Audience, MapRef? Map, int? ConfigurationRevision,
    string? MapUrl, AvailabilityStream Stream, DateTime ServerTime, string Quality, Coverage Coverage,
    AvailabilityCounts Counts, AvailabilityGroup[] Levels, AvailabilityGroup[] Areas, AvailabilitySlot[] Slots);
public sealed record AvailabilityHeartbeat(DateTime ServerTime);
public sealed record AvailabilityReset(int SchemaVersion, string ParkingId, string Reason, string SnapshotUrl, string? OldestCursor);
public sealed record AvailabilityCursor(string ParkingId, string Audience, string Epoch, long Sequence, int ProjectionVersion);
public sealed record AvailabilityRead(AvailabilitySnapshot Snapshot, string SafetyKey, long Floor);

public static class AvailabilityProjection
{
    public static AvailabilityCounts Counts(IEnumerable<AvailabilitySlot> rows)
    {
        var a=rows.ToArray(); return new(a.Count(s=>s.State=="free"&&s.Qualified),a.Count(s=>s.State=="occupied"&&s.Qualified),a.Count(s=>s.State=="unknown"),a.Count(s=>s.State=="stale"));
    }
    // Always use absolute original deadlines. A replay additionally intersects with
    // today's evidence; a superseded positive state is never reintroduced.
    public static AvailabilitySnapshot At(AvailabilitySnapshot snapshot, DateTime now, AvailabilitySnapshot? current=null)
    {
        var latest=current?.Slots.ToDictionary(s=>s.SlotId,StringComparer.Ordinal);
        var slots=snapshot.Slots.Select(s=>
        {
            var row=s;
            if(row.Qualified && (row.ValidUntil is not {} d || now>=d)) row=row with{State="stale",Qualified=false,ValidUntil=null,Reason="source_expired"};
            if(latest is not null && row.Qualified && (!latest.TryGetValue(row.SlotId,out var n)||!n.Qualified||n.State!=row.State))
                row=row with{State="unknown",Qualified=false,ValidUntil=null,Reason="replay_superseded"};
            if(latest is not null && row.Qualified && latest[row.SlotId].ValidUntil is {} until && until<row.ValidUntil) row=row with{ValidUntil=until};
            var estimate=row.Estimate;
            if(estimate is not null && (now>=estimate.ValidUntil || latest is not null && (!latest.TryGetValue(row.SlotId,out var estimateRow)||estimateRow.Estimate?.State!=estimate.State))) estimate=null;
            if(estimate is not null) estimate=estimate with{RemainingTtlMs=Math.Max(0,(long)(estimate.ValidUntil-now).TotalMilliseconds)};
            return row with{RemainingTtlMs=row.Qualified&&row.ValidUntil is {} deadline?Math.Max(0,(long)(deadline-now).TotalMilliseconds):0,Estimate=estimate};
        }).ToArray();
        AvailabilityGroup[] Groups(Func<AvailabilitySlot,string?> key)=>slots.Where(s=>key(s)!=null).GroupBy(key).OrderBy(g=>g.Key,StringComparer.Ordinal).Select(g=>new AvailabilityGroup(g.Key!,Counts(g))).ToArray();
        var fresh=slots.Count(s=>s.Qualified);
        return snapshot with{ServerTime=now,Slots=slots,Counts=Counts(slots),Levels=Groups(s=>s.LevelId),Areas=Groups(s=>s.AreaId),Coverage=snapshot.Coverage with{FreshQualifiedSlots=fresh},Quality=snapshot.Audience=="demonstration"?"demonstration":fresh>0?"live_qualified":"unavailable"};
    }
}
