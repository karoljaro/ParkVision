using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.AspNetCore.DataProtection;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.Availability;
using ParkVision.Api.Modules.Catalog;
using ParkVision.Integration.V1;
namespace ParkVision.Api.Modules.Routing;

public sealed record RouteTicket(string ParkingId,RoutePins Pins,string SafetyKey,string EntranceId,string? SlotId,string? TrustMode,DateTime ValidUntil);
public sealed partial class RoutingService(RoutingStore store,AvailabilityStore availability,RoadRouter road,IDataProtectionProvider protection,CatalogOptions options)
{
    readonly IDataProtector protector=protection.CreateProtector("ParkVision.Routing.v1",options.Audience);
    static InternalPlan Empty(string reason)=>new(reason,null,null,null,null,[],[]);
    public static RoutingCandidate[] Candidates(AvailabilitySnapshot snapshot,RoutingContext c,string? selected,bool demonstration,DateTime now)
    {
        var access=c.Configuration?.Graph?.Nodes.Where(n=>n.Kind=="slot_access").Select(n=>n.SlotId!).ToHashSet(StringComparer.Ordinal);
        var rows=snapshot.Slots.Where(s=>selected is null||s.SlotId==selected);
        return rows.Where(s=>access?.Contains(s.SlotId)==true).Select(s=>
        {
            if(snapshot.Audience=="live"&&s.State=="free"&&s.Qualified&&s.ValidUntil is {} until&&until>now)return new RoutingCandidate{SlotId=s.SlotId,ValidUntilUtc=until.ToString("O"),TrustMode="qualified"};
            if(demonstration&&snapshot.Audience=="demonstration"&&s.Estimate is {State:"free",Status:"confirmed"} e&&e.ValidUntil>now)return new RoutingCandidate{SlotId=s.SlotId,ValidUntilUtc=e.ValidUntil.ToString("O"),TrustMode="demonstration"};
            return null;
        }).Where(x=>x is not null).Cast<RoutingCandidate>().ToArray();
    }
    async Task<(RoutingContext,AvailabilityRead)> Current(string parking,CancellationToken ct)
    {
        var c=await store.Read(parking,ct)??throw new RoutingProblem(409,"approved_configuration_required");
        var a=await availability.Read(parking,ct)??throw new RoutingProblem(404,"parking_not_found");
        if(a.Snapshot.Map?.Id!=c.Pins.MapId||a.Snapshot.Map.Revision!=c.Pins.MapRevision||a.Snapshot.ConfigurationRevision!=c.Pins.ConfigurationRevision)throw new RoutingProblem(409,"configuration_changed");
        return(c,a);
    }
    public async Task<RoutingCapabilities> Capabilities(string parking,CancellationToken ct)
    {
        var c=await store.Read(parking,ct)??throw new RoutingProblem(409,"approved_configuration_required");
        return new(parking,c.Pins,CatalogEndpoints.MapUrl(parking,c.Pins.MapId,c.Pins.MapRevision),c.Entrances.Length==0?"no_approved_entrance":c.Configuration?.Graph is null?"road_only":"travel_plan_demonstration",c.Entrances,c.Configuration?.ClosedEdges??[],c.Configuration?.Graph is {} g?WireJson.Hash(WireJson.Bytes(g)):null,c.Configuration?.Graph is {} topology?new(topology.WeightUnits,topology.Nodes,topology.Edges.Select(e=>new PublicRouteEdge(e.Id,e.From,e.To,e.Cost,e.Status)).ToArray()):null,Management.ManagementEndpoints.Links(parking,c));
    }
    public async Task<RouteResponse> Plan(string parking,RouteRequest request,CancellationToken ct)
    {
        using var deadline=CancellationTokenSource.CreateLinkedTokenSource(ct);deadline.CancelAfter(TimeSpan.FromSeconds(30));
        try{return await PlanCore(parking,request,deadline.Token);}
        catch(OperationCanceledException) when(!ct.IsCancellationRequested){throw new RoutingProblem(503,"routing_timeout");}
    }
    async Task<RouteResponse> PlanCore(string parking,RouteRequest request,CancellationToken ct)
    {
        if(!RoutingValidation.Wgs84(request.Origin.Longitude,request.Origin.Latitude))throw new RoutingProblem(400,"invalid_coordinates");
        if(request.SlotId is {} id)DomainId.Validate(id);
        // One retry on a changing configuration/authority/target, then fail closed.
        for(int attempt=0;attempt<2;attempt++)
        {
            var (c,a)=await Current(parking,ct);var now=availability.Now;
            if(request.SlotId is {} slot&&!a.Snapshot.Slots.Any(s=>s.SlotId==slot))throw new RoutingProblem(404,"slot_not_found");
            if(c.Entrances.Length==0)return new(parking,"no_approved_entrance",c.Pins,null,null,Empty("unavailable_geometry"),now,null,null);
            var candidates=request.RoadOnly?Array.Empty<RoutingCandidate>():Candidates(a.Snapshot,c,request.SlotId,request.AllowDemonstration,now);
            var roads=new List<(RouteEntrance Entrance,RoadPlan Road)>();RoadPlan? failed=null;
            foreach(var e in c.Entrances)
            {
                var r=await road.Route(request.Origin,e,ct);if(r.Status=="route")roads.Add((e,r));else failed=r;
            }
            if(roads.Count==0)return new(parking,failed!.Status,c.Pins,null,failed,Empty("not_requested"),availability.Now,null,null);
            roads=roads.OrderBy(x=>x.Road.DurationS).ThenBy(x=>x.Entrance.FeatureId,StringComparer.Ordinal).ToList();
            var chosen=roads[0];var hasInternal=c.Configuration?.Graph is not null&&roads.Any(x=>x.Entrance.NodeId is not null);
            var plan=Empty(request.RoadOnly?"not_requested":!hasInternal?"unavailable_geometry":candidates.Length==0?"no_available_slot":"routing_unavailable");
            foreach(var item in roads)
            {
                if(c.Configuration?.Graph is not {} graph||item.Entrance.NodeId is null||candidates.Length==0)continue;
                if(graph.Nodes.Any(n=>c.Map.Frames.Single(f=>f.Id==c.Map.Areas.Single(a=>a.Id==n.AreaId).FrameId).Kind is not("metric" or "geographic"))){plan=Empty("missing_calibration");continue;}
                var result=await store.Calculate(parking,c,item.Entrance.NodeId,candidates,availability.Now,ct);
                if(result is null)continue;
                if(result.Status!="route"){plan=Empty(result.Status is "no_route" or "no_available_slot" or "missing_calibration"?result.Status:"routing_unavailable");continue;}
                if(!ValidateResult(result,graph,item.Entrance.NodeId,candidates,c.Configuration.ClosedEdges))throw new RoutingProblem(503,"invalid_routing_result");
                chosen=item;
                plan=new("route",result.SlotId,result.TrustMode,result.Cost,result.WeightUnits,result.Edges.ToArray(),result.Nodes.Select(id=>
                {var n=graph.Nodes.Single(n=>n.Id==id);var area=c.Map.Areas.Single(a=>a.Id==n.AreaId);return new RoutePoint(n.Id,n.AreaId,area.FrameId,area.Level,n.Point);}).ToArray());
                break;
            }
            var (latest,current)=await Current(parking,ct);now=availability.Now;
            var target=plan.SlotId is null?null:Candidates(current.Snapshot,latest,plan.SlotId,request.AllowDemonstration,now).SingleOrDefault();
            if(c.Pins!=latest.Pins||a.SafetyKey!=current.SafetyKey||!latest.Entrances.Any(e=>e.FeatureId==chosen.Entrance.FeatureId)||plan.SlotId is not null&&(target is null||target.TrustMode!=plan.TrustMode))
            {if(attempt==0)continue;throw new RoutingProblem(409,"availability_changed");}
            var expiry=now.AddSeconds(30);
            if(target is not null)expiry=new[]{expiry,DateTime.Parse(target.ValidUntilUtc,CultureInfo.InvariantCulture,DateTimeStyles.RoundtripKind),DateTime.Parse(candidates.Single(x=>x.SlotId==target.SlotId).ValidUntilUtc,CultureInfo.InvariantCulture,DateTimeStyles.RoundtripKind)}.Min();
            if(expiry<=now){if(attempt==0)continue;throw new RoutingProblem(409,"availability_changed");}
            var ticket=new RouteTicket(parking,c.Pins,current.SafetyKey,chosen.Entrance.FeatureId,plan.SlotId,plan.TrustMode,expiry);
            return new(parking,plan.Status=="route"?"route":"entrance_only",c.Pins,chosen.Entrance.FeatureId,chosen.Road,plan,now,expiry,protector.Protect(JsonSerializer.Serialize(ticket,WireJson.Options)));
        }
        throw new RoutingProblem(409,"availability_changed");
    }
    public static bool ValidateResult(RoutingResult r,RouteGraph graph,RouteEntrance entrance,RoutingCandidate[] candidates,string[] closed)=>ValidateResult(r,graph,entrance.NodeId,candidates,closed);
    static bool ValidateResult(RoutingResult r,RouteGraph graph,string? start,RoutingCandidate[] candidates,string[] closed)
    {
        if(!double.IsFinite(r.Cost)||r.Cost<0||r.WeightUnits!=graph.WeightUnits||r.Nodes.Count<1||r.Nodes.Count>128||r.Edges.Count!=r.Nodes.Count-1||r.Nodes[0]!=start||!candidates.Any(c=>c.SlotId==r.SlotId&&c.TrustMode==r.TrustMode))return false;
        var target=graph.Nodes.SingleOrDefault(n=>n.Id==r.Nodes[^1]);if(target is not {Kind:"slot_access"}||target.SlotId!=r.SlotId)return false;
        double cost=0;
        for(int i=0;i<r.Edges.Count;i++){var e=graph.Edges.SingleOrDefault(e=>e.Id==r.Edges[i]);if(e is null||e.Status!="operator_approved"||closed.Contains(e.Id)||e.From!=r.Nodes[i]||e.To!=r.Nodes[i+1])return false;cost+=e.Cost;}
        return Math.Abs(cost-r.Cost)<1e-8;
    }
    public async Task<RevalidationResponse> Revalidate(string parking,string token,CancellationToken ct)
    {
        RouteTicket ticket;
        try{if(token.Length>8192)throw new FormatException();ticket=JsonSerializer.Deserialize<RouteTicket>(protector.Unprotect(token),WireJson.Options)!;if(ticket.ParkingId!=parking)throw new FormatException();}
        catch(Exception e) when(e is CryptographicException or JsonException or FormatException){throw new RoutingProblem(400,"invalid_route_token");}
        var now=availability.Now;
        RevalidationResponse Result(string status,DateTime? expiry=null)=>new(status,parking,ticket.SlotId,availability.Now,expiry);
        if(now>=ticket.ValidUntil)return Result("expired");
        var(c,a)=await Current(parking,ct);
        if(c.Pins!=ticket.Pins||!c.Entrances.Any(e=>e.FeatureId==ticket.EntranceId))return Result("configuration_changed");
        if(a.SafetyKey!=ticket.SafetyKey)return Result("availability_changed");
        var target=ticket.SlotId is null?null:Candidates(a.Snapshot,c,ticket.SlotId,ticket.TrustMode=="demonstration",availability.Now).SingleOrDefault();
        if(ticket.SlotId is not null&&(target is null||target.TrustMode!=ticket.TrustMode))return Result("target_unavailable");
        now=availability.Now;
        var expiry=target is null?ticket.ValidUntil:new[]{ticket.ValidUntil,DateTime.Parse(target.ValidUntilUtc,CultureInfo.InvariantCulture,DateTimeStyles.RoundtripKind)}.Min();
        return now>=expiry?Result("expired"):Result("valid",expiry);
    }
}
