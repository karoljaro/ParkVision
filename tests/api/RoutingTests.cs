using System.Net;
using System.Text.Json;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.Catalog;
using ParkVision.Api.Modules.Availability;
using ParkVision.Api.Modules.Routing;
using ParkVision.Integration.V1;
using Xunit;
namespace ParkVision.Api.Tests;

public sealed class RoutingTests
{
    static RoadOptions Options=>new(new Uri("http://localhost:55005/"),7.40,43.71,7.46,43.76,new string('a',64),DateTime.UtcNow.Date);
    static RouteEntrance Entrance=>new("entrance","start",new(7.424,43.737),true,90,90,"curb",50);
    [Theory]
    [InlineData("NoRoute","no_route")]
    [InlineData("NoSegment","no_snap")]
    [InlineData("InvalidQuery","osrm_unavailable")]
    public async Task OsrmFailuresNeverFabricateGeometry(string code,string expected)
    {
        var adapter=new OsrmRoadRouter(new HttpClient(new Handler("{\"code\":\""+code+"\"}")),Options);
        var r=await adapter.Route(new(7.4219,43.7367),Entrance,default);
        Assert.Equal(expected,r.Status);Assert.Null(r.Coordinates);
    }
    [Fact]
    public async Task OutsideRegionDoesNotCallProvider()
    {
        var r=await new OsrmRoadRouter(new HttpClient(new Handler("bad")),Options).Route(new(17,51),Entrance,default);
        Assert.Equal("outside_region",r.Status);
    }
    [Theory]
    [InlineData("{\"code\":\"Ok\",\"routes\":[]}")]
    [InlineData("{\"code\":\"Ok\",\"waypoints\":[]}")]
    [InlineData("not json")]
    [InlineData("""{"code":"Ok","waypoints":[{"distance":0},{"distance":0}],"routes":[{"distance":100,"duration":30,"geometry":{"type":"LineString","coordinates":null}}]}""")]
    [InlineData("""{"code":"Ok","waypoints":[{"distance":0},{"distance":0}],"routes":[{"distance":100,"duration":30,"geometry":{"type":"LineString","coordinates":[[7.4219,43.7367],null]}}]}""")]
    public async Task MalformedProviderFailsClosed(string json)
    {
        var r=await new OsrmRoadRouter(new HttpClient(new Handler(json)),Options).Route(new(7.4219,43.7367),Entrance,default);
        Assert.Equal("osrm_unavailable",r.Status);Assert.Null(r.Coordinates);
    }
    [Fact]
    public void DirectedEdgesClosuresAndUnsolicitedTargetsAreRejected()
    {
        var graph=new RouteGraph(1,"map",1,"metre",[new("start","a",[0,0],"entrance",null),new("target","a",[10,0],"slot_access","s")],[new("e","start","target",10,"operator_approved","test")]);
        var result=new RoutingResult{Status="route",SlotId="s",TrustMode="qualified",Cost=10,WeightUnits="metre"};result.Nodes.AddRange(new[]{"start","target"});result.Edges.Add("e");
        var candidates=new[]{new RoutingCandidate{SlotId="s",TrustMode="qualified"}};
        Assert.True(RoutingService.ValidateResult(result,graph,Entrance,candidates,[]));
        Assert.False(RoutingService.ValidateResult(result,graph,Entrance,candidates,["e"]));
        Assert.False(RoutingService.ValidateResult(result,graph with{Edges=[graph.Edges[0] with{From="target",To="start"}]},Entrance,candidates,[]));
        Assert.False(RoutingService.ValidateResult(result,graph,Entrance,[],[]));
        result.Cost=11;Assert.False(RoutingService.ValidateResult(result,graph,Entrance,candidates,[]));
    }
    [Fact]
    public async Task RealOsrmWgs84AndConstrainedSnap()
    {
        var endpoint=Environment.GetEnvironmentVariable("PARKVISION_M5_OSRM")??throw new InvalidOperationException("Real pinned M5 OSRM fixture required.");
        using var client=new HttpClient();var router=new OsrmRoadRouter(client,Options with{Endpoint=new(endpoint)});
        RoadPlan? route=null;
        foreach(var bearing in new[]{0,90,180,270})
        {
            var r=await router.Route(new(7.4219,43.7367),Entrance with{Bearing=bearing},default);
            if(r.Status=="route"){route=r;break;}
        }
        Assert.NotNull(route);Assert.InRange(route.DistanceM!.Value,1,10000);Assert.InRange(route.DurationS!.Value,0,3600);
        Assert.All(route.Coordinates!,p=>{Assert.InRange(p[0],7.40,7.46);Assert.InRange(p[1],43.71,43.76);});
        var noSnap=await router.Route(new(7.40,43.71),Entrance with{SnapRadiusM=0.01,RoadLocation=new(7.40,43.71)},default);
        Assert.Equal("no_snap",noSnap.Status);
    }
    [Fact]
    public async Task RealOsrmDisconnectedAndDirectedRoads()
    {
        var endpoint=Environment.GetEnvironmentVariable("PARKVISION_M5_DISCONNECTED_OSRM")??throw new InvalidOperationException("Separate synthetic OSRM fixture required.");
        var options=Options with{Endpoint=new(endpoint),West=-.01,South=-.01,East=.03,North=.03};
        var router=new OsrmRoadRouter(new HttpClient(),options);
        var entry=Entrance with{RoadLocation=new(.0018,.01),SnapRadiusM=5,Approach="unrestricted"};
        Assert.Equal("no_route",(await router.Route(new(.0002,0),entry,default)).Status);
        entry=entry with{RoadLocation=new(.0002,0)};
        Assert.Equal("no_route",(await router.Route(new(.0018,0),entry,default)).Status);
        entry=entry with{RoadLocation=new(.0018,0)};
        Assert.Equal("route",(await router.Route(new(.0002,0),entry,default)).Status);
    }
    [Theory]
    [InlineData("live","free",true,false,true)]
    [InlineData("live","unknown",false,true,false)]
    [InlineData("live","stale",true,false,false)]
    [InlineData("live","occupied",true,false,false)]
    [InlineData("demonstration","free",true,false,false)]
    [InlineData("demonstration","unknown",false,true,true)]
    public void OnlyEligibleFreshTargetsAreCandidates(string audience,string state,bool qualified,bool demo,bool expected)
    {
        var now=DateTime.UtcNow;
        var c=new RoutingContext(new("m",1,new string('a',64),1,new string('b',64)),null!,new(new(1,"m",1,"metre",[new("n","a",[0,0],"slot_access","s")],[]),[],[]),[]);
        var row=new AvailabilitySlot("A","s","a","0",null,state,qualified,now,now.AddSeconds(1),1000,null,demo?new("free","confirmed","demonstration",now.AddSeconds(1),1000):null);
        var snapshot=new AvailabilitySnapshot(1,"A",audience,new("m",1),1,null,new("e","1","c"),now,"unused",new(1,1,1),new(0,0,0,0),[],[],[row]);
        Assert.Equal(expected,RoutingService.Candidates(snapshot,c,null,true,now).Length==1);
        Assert.Empty(RoutingService.Candidates(snapshot,c,null,true,now.AddSeconds(1)));
        Assert.Empty(RoutingService.Candidates(snapshot,c,"other",true,now));
        if(demo)Assert.Empty(RoutingService.Candidates(snapshot with{Slots=[row with{Estimate=row.Estimate! with{Status="held"}}]},c,null,true,now));
    }
    [Fact]
    public void RoutingSettingsCannotReferenceForeignAreasOrInventAccessBindings()
    {
        var root=Path.Combine(AppContext.BaseDirectory,"routing-fixtures");
        var m=SourceMap.Read(File.ReadAllBytes(Path.Combine(root,"synthetic.spatialmap.json")));
        var settings=JsonSerializer.Deserialize<ImportSettings>(File.ReadAllBytes(Path.Combine(root,"synthetic.settings.json")),new JsonSerializerOptions{PropertyNamingPolicy=JsonNamingPolicy.SnakeCaseLower})!;
        var c=settings.Routing;RoutingValidation.Validate(c,m);
        Assert.Throws<InvalidDataException>(()=>RoutingValidation.Validate(c with{ClosedEdges=["foreign"]},m));
        Assert.Throws<InvalidDataException>(()=>RoutingValidation.Validate(c with{Entrances=[c.Entrances[0] with{NodeId="foreign"}]},m));
        Assert.Throws<InvalidDataException>(()=>RoutingValidation.Validate(c with{Graph=c.Graph! with{Nodes=[c.Graph.Nodes[0] with{AreaId="foreign"}]}},m));
        Assert.Throws<InvalidDataException>(()=>RoutingValidation.Validate(c with{Graph=c.Graph! with{MapRevision=2}},m));
    }
    sealed record ImportSettings(RoutingConfiguration Routing);
    sealed class Handler(string json):HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request,CancellationToken ct)
        {
            Assert.Contains("geometries=geojson",request.RequestUri!.Query);Assert.Contains("bearings=;90,90",request.RequestUri.Query);Assert.Contains("approaches=unrestricted;curb",request.RequestUri.Query);
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK){Content=new StringContent(json)});
        }
    }
}
