using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.EngineIntegration;

namespace ParkVision.Api.Modules.OccupancyHistory;

public static class HistoryIdentity
{
    // Stream the manifest hash: serializing a busy window into one contiguous
    // byte array would temporarily allocate another full copy of all source rows.
    public static string Fingerprint<T>(T value)
    {
        using var hash=IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        using var stream=new HashStream(hash);
        System.Text.Json.JsonSerializer.Serialize(stream,value,WireJson.Options);
        return Convert.ToHexStringLower(hash.GetHashAndReset());
    }
    sealed class HashStream(IncrementalHash hash):Stream
    {
        public override bool CanRead=>false;public override bool CanSeek=>false;public override bool CanWrite=>true;
        public override long Length=>throw new NotSupportedException();public override long Position{get=>throw new NotSupportedException();set=>throw new NotSupportedException();}
        public override void Flush(){}public override int Read(byte[] buffer,int offset,int count)=>throw new NotSupportedException();
        public override long Seek(long offset,SeekOrigin origin)=>throw new NotSupportedException();public override void SetLength(long value)=>throw new NotSupportedException();
        public override void Write(byte[] buffer,int offset,int count)=>hash.AppendData(buffer,offset,count);
        public override void Write(ReadOnlySpan<byte> buffer)=>hash.AppendData(buffer);
    }
    sealed class Cached(HistoryContext c)
    {
        public string Context { get; } = Convert.ToHexStringLower(SHA256.HashData(WireJson.Bytes(c)));
        public string Dimension { get; } = Convert.ToHexStringLower(SHA256.HashData(WireJson.Bytes(new { c.Policy.MapId, c.Policy.MapRevision, c.Policy.MapSha256, c.Policy.ConfigurationRevision, c.TimeZone, c.Tzdb, c.Policy.Slots, ReplayRun = c.SourceClass is not("live" or "unassigned") ? c.RunId : "" })));
        public TimeZoneInfo Zone { get; } = c.TimeZoneRules is { } rules ? ArchivedZones.GetValue(rules,TimeZoneInfo.FromSerializedString) : c.Tzdb == TimeZonePin.Version ? TimeZoneInfo.FindSystemTimeZoneById(c.TimeZone) : throw new InvalidDataException("historical_tzdb_unavailable");
    }
    static readonly ConditionalWeakTable<string,TimeZoneInfo> ArchivedZones = new();
    static readonly ConditionalWeakTable<HistoryContext,Cached> Values = new();
    public static string Context(HistoryContext c)=>Values.GetValue(c,x=>new(x)).Context;
    public static string Dimension(HistoryContext c)=>Values.GetValue(c,x=>new(x)).Dimension;
    public static TimeZoneInfo Zone(HistoryContext c)=>Values.GetValue(c,x=>new(x)).Zone;
}
