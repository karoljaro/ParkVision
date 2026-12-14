using ParkVision.Api.Modules.Routing;
using Xunit;
namespace ParkVision.Api.Tests;

public sealed class DriveTests
{
    [Fact]
    public void OnlyCurrentEnabledEntryResolves()
    {
        var pins=new RoutePins("m",1,"sha",2,"s");
        var graph=new RouteGraph(1,"m",1,"relative",[new("gate","a",[0,0],"entrance",null)],[]);
        var link=new DriveLink("test-gate","gate","Gate",true,true);
        var context=new RoutingContext(pins,null!,new(graph,[],[],[link,link with{Key="disabled",Enabled=false}]),[]);
        Assert.Equal(link,RoutingService.Resolve(context,2,"test-gate"));
        foreach(var (rev,key) in new[]{(1,"test-gate"),(2,"disabled"),(2,"TEST-GATE")})
            Assert.Equal(404,Assert.Throws<RoutingProblem>(()=>RoutingService.Resolve(context,rev,key)).Status);
    }
}
