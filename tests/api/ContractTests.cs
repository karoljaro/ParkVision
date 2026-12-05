using Xunit;
using System.Text;
using System.Text.Json.Nodes;
using ParkVision.Api.Contracts;
namespace ParkVision.Api.Tests;

public class ContractTests
{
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
