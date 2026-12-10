using Xunit;
using System.Text;
using System.Text.Json.Nodes;
using ParkVision.Api.Contracts;
namespace ParkVision.Api.Tests;

public class ContractTests
{
    static byte[] V2(string name) => File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "fixtures-v2", name));
    [Theory]
    [InlineData("0")]
    [InlineData("9007199254740991")]
    [InlineData("9007199254740992")]
    [InlineData("9007199254740993")]
    [InlineData("18446744073709551615")]
    public void PublicationIdentityPreservesUint64(string index)
    {
        var s = JsonNode.Parse(V2("runtime.snapshot.json"))!;
        s["publication"]!["event_index"] = index;
        var e = JsonNode.Parse(V2("runtime.event.json"))!;
        e["event_index"] = index; e["snapshot"] = s.DeepClone();
        RuntimeSource.ValidateJournal(Encoding.UTF8.GetBytes(e.ToJsonString()), Encoding.UTF8.GetBytes(s.ToJsonString()));
        using var doc = WireJson.Parse(Encoding.UTF8.GetBytes(s.ToJsonString()));
        Assert.Equal(ulong.Parse(index), RuntimeSource.Identity(doc.RootElement)!.EventIndex);
    }
    [Theory]
    [InlineData("\"01\"")]
    [InlineData("\"18446744073709551616\"")]
    [InlineData("\"-1\"")]
    [InlineData("\"+1\"")]
    [InlineData("\"1e3\"")]
    [InlineData("\"١\"")]
    [InlineData("1")]
    [InlineData("true")]
    [InlineData("null")]
    public void InvalidPublicationIndicesReject(string raw)
    {
        var s = JsonNode.Parse(V2("runtime.snapshot.json"))!;
        s["publication"]!["event_index"] = JsonNode.Parse(raw);
        Assert.Throws<InvalidDataException>(() => RuntimeSource.Validate(Encoding.UTF8.GetBytes(s.ToJsonString())));
    }
    [Fact]
    public void PublicationConflictsAndUnknownVersionsReject()
    {
        RuntimeSource.ValidateJournal(V2("runtime.event.json"), V2("runtime.snapshot.json"));
        using var legacy = WireJson.Parse(Fixture("runtime.snapshot.json"));
        Assert.Null(RuntimeSource.Identity(legacy.RootElement));
        foreach (var version in new[] { 0, 3, 99 })
        {
            var s = JsonNode.Parse(V2("runtime.snapshot.json"))!; s["schema_version"] = version;
            Assert.Throws<InvalidDataException>(() => RuntimeSource.Validate(Encoding.UTF8.GetBytes(s.ToJsonString())));
        }
        foreach (var field in new[] { "run_id", "event_index", "extra" })
        {
            var s = JsonNode.Parse(V2("runtime.snapshot.json"))!;
            s["publication"]![field] = field == "run_id" ? new string('0', 32) : "6";
            var e = JsonNode.Parse(V2("runtime.event.json"))!; e["snapshot"] = s;
            Assert.Throws<InvalidDataException>(() => RuntimeSource.ValidateJournal(Encoding.UTF8.GetBytes(e.ToJsonString()), V2("runtime.snapshot.json")));
        }
        var mismatched = JsonNode.Parse(V2("runtime.event.json"))!; mismatched["event_index"] = "6";
        Assert.Throws<InvalidDataException>(() => RuntimeSource.ValidateJournal(Encoding.UTF8.GetBytes(mismatched.ToJsonString())));
        var missingEvent = JsonNode.Parse(V2("runtime.event.json"))!.AsObject(); missingEvent.Remove("event");
        Assert.Throws<InvalidDataException>(() => RuntimeSource.ValidateJournal(Encoding.UTF8.GetBytes(missingEvent.ToJsonString())));
        var badLegacy = JsonNode.Parse(V2("runtime.snapshot.json"))!; badLegacy["schema_version"] = 1;
        Assert.Throws<InvalidDataException>(() => RuntimeSource.Validate(Encoding.UTF8.GetBytes(badLegacy.ToJsonString())));
    }
    static byte[] Fixture(string name) => File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "fixtures", name));
    [Fact]
    public void AcceptedEngineFixturesAndUnknownSchema()
    {
        var bytes = Fixture("two-independent-parkings.spatialmap.json"); var m = SourceMap.Read(bytes); Assert.Equal(2, m.Parkings.Length); Assert.Equal(11, m.Features.Length);
        RuntimeSource.Validate(Fixture("runtime.snapshot.json"));
        var n = JsonNode.Parse(bytes)!; n["schema_version"] = 2; Assert.Throws<InvalidDataException>(() => SourceMap.Read(Encoding.UTF8.GetBytes(n.ToJsonString())));
        Assert.Throws<InvalidDataException>(() => WireJson.Parse("{\"x\":1,\"x\":2}"u8.ToArray()));
    }
    [Theory]
    [InlineData("parking/Łódź A #?%\\x")]
    [InlineData("東京 🅿")]
    [InlineData("a/b")]
    [InlineData("a%2Fb")]
    [InlineData("a b")]
    public void DomainIdsRoundTrip(string id) => Assert.Equal(id, DomainId.Decode(DomainId.Encode(id)));
    [Fact] public void NonCanonicalIdsAreRejected() { Assert.Throws<InvalidDataException>(() => DomainId.Decode("plain/id")); Assert.Throws<InvalidDataException>(() => DomainId.Decode("~YQ==")); Assert.NotEqual(DomainId.Encode("é"), DomainId.Encode("e\u0301")); }
}
