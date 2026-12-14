using System.Globalization;


namespace ParkVision.Api.Modules.Routing;

public sealed partial class RoutingService
{
    public static DriveLink Resolve(RoutingContext c,int revision,string key)
    {
        var link=c.Configuration?.Links?.SingleOrDefault(l=>l.Enabled&&l.Key==key);
        if(link is null||revision!=c.Pins.ConfigurationRevision||c.Configuration?.Graph is null)
            throw new RoutingProblem(404,"invalid_link");
        return link;
    }

    public async Task<DriveResult> Drive(string parking,int revision,string key,string? keep,CancellationToken ct)
    {
        var (c,a)=await Current(parking,ct);
        var link=Resolve(c,revision,key);
        var graph=c.Configuration!.Graph!;
        link=link with {Demonstration=link.Demonstration&&a.Snapshot.Audience=="demonstration"};
        var info=new DriveInfo(parking,c.Map.Parkings.Single().Name,c.Pins,link,
            new(graph.WeightUnits,graph.Nodes,graph.Edges.Select(e=>new PublicRouteEdge(e.Id,e.From,e.To,e.Cost,e.Status)).ToArray()),
            c.Configuration.ClosedEdges);
        var now=availability.Now;
        var candidates=Candidates(a.Snapshot,c,keep,link.Demonstration,now);
        if(candidates.Length==0)return new(info,Empty("no_available_slot"),now,null);
        var result=await store.Calculate(parking,c,link.Start,candidates,now,ct,true);
        var (latest,current)=await Current(parking,ct);
        now=availability.Now;
        if(c.Pins!=latest.Pins||a.SafetyKey!=current.SafetyKey)throw new RoutingProblem(409,"availability_changed");
        if(result is null||result.Status!="route")
            return new(info,Empty(result?.Status is "no_route" or "no_available_slot"?result.Status:"routing_unavailable"),now,null);
        if(!ValidateResult(result,graph,link.Start,candidates,info.ClosedEdges))throw new RoutingProblem(503,"invalid_routing_result");
        var target=Candidates(current.Snapshot,latest,result.SlotId,link.Demonstration,now).SingleOrDefault();
        if(target is null||target.TrustMode!=result.TrustMode)throw new RoutingProblem(409,"availability_changed");
        var expiry=new[]{target,candidates.Single(x=>x.SlotId==target.SlotId)}
            .Select(x=>DateTime.Parse(x.ValidUntilUtc,CultureInfo.InvariantCulture,DateTimeStyles.RoundtripKind)).Append(now.AddSeconds(30)).Min();
        if(expiry<=now)throw new RoutingProblem(409,"availability_changed");
        var plan=new InternalPlan("route",result.SlotId,result.TrustMode,result.Cost,result.WeightUnits,result.Edges.ToArray(),
            result.Nodes.Select(id=>{
                var n=graph.Nodes.Single(n=>n.Id==id);
                var area=c.Map.Areas.Single(area=>area.Id==n.AreaId);
                return new RoutePoint(id,n.AreaId,area.FrameId,area.Level,n.Point);
            }).ToArray());
        return new(info,plan,now,expiry);
    }
}
