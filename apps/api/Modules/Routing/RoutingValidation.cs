using ParkVision.Api.Contracts;
namespace ParkVision.Api.Modules.Routing;

public static class RoutingValidation
{
    public static bool Wgs84(double x,double y)=>double.IsFinite(x)&&double.IsFinite(y)&&x is >=-180 and <=180&&y is >=-90 and <=90;
    public static void Validate(RoutingConfiguration? c,SourceMap map)
    {
        if(c is null)return;
        void Require(bool ok){if(!ok)throw new InvalidDataException("Invalid routing configuration.");}
        Require(map.Parkings.Length==1&&c.Entrances.Length<=8&&c.Entrances.Select(x=>x.FeatureId).Distinct(StringComparer.Ordinal).Count()==c.Entrances.Length);
        var g=c.Graph;
        var links=c.Links??[];
        Require(links.Length<=16&&links.Select(l=>l.Key).Distinct().Count()==links.Length);
        foreach(var l in links)
        {
            Require(System.Text.RegularExpressions.Regex.IsMatch(l.Key,@"\A[a-zA-Z0-9_-]{8,64}\z")&&l.Name.Length is >0 and <=60&&!string.IsNullOrWhiteSpace(l.Name));
            Require(g?.Nodes.Any(n=>n.Id==l.Start&&n.Kind=="entrance")==true);
            Require(g!.WeightUnits=="relative"||g.Nodes.All(n=>map.Frames.Any(f=>f.Id==map.Areas.FirstOrDefault(a=>a.Id==n.AreaId)?.FrameId&&f.Kind is "metric" or "geographic")));
        }
        if(g is not null)
        {
            Require(g.SchemaVersion==1&&g.MapId==map.Id&&g.MapRevision==map.Revision&&g.WeightUnits is "relative" or "metre" or "second");
            Require(g.Nodes.Length is >0 and <=128&&g.Edges.Length<=512&&g.Nodes.Select(x=>x.Id).Distinct().Count()==g.Nodes.Length&&g.Edges.Select(x=>x.Id).Distinct().Count()==g.Edges.Length);
            foreach(var n in g.Nodes)
            {
                DomainId.Validate(n.Id);Require(n.Point.Length==2&&n.Point.All(double.IsFinite)&&map.Areas.Any(a=>a.Id==n.AreaId)&&n.Kind is "junction" or "entrance" or "exit" or "slot_access" or "connection");
                var area=map.Areas.Single(a=>a.Id==n.AreaId);var frame=map.Frames.Single(f=>f.Id==area.FrameId);
                Require(frame.Kind!="geographic"||Wgs84(n.Point[0],n.Point[1]));
                Require(n.Kind=="slot_access"?n.SlotId is not null&&map.Slots.Any(s=>s.Id==n.SlotId&&s.ParkingId==area.ParkingId)&&map.Features.Any(f=>f.Kind=="slot"&&f.SlotId==n.SlotId&&f.AreaId==n.AreaId):n.SlotId is null);
            }
            foreach(var e in g.Edges){DomainId.Validate(e.Id);Require(e.From!=e.To&&g.Nodes.Any(n=>n.Id==e.From)&&g.Nodes.Any(n=>n.Id==e.To)&&double.IsFinite(e.Cost)&&e.Cost>0&&e.Status is "detected" or "inferred" or "operator_approved"&&!string.IsNullOrWhiteSpace(e.Source));}
        }
        Require(c.ClosedEdges.Distinct().Count()==c.ClosedEdges.Length&&c.ClosedEdges.All(id=>g?.Edges.Any(e=>e.Id==id)==true));
        foreach(var e in c.Entrances)
        {
            Require(Wgs84(e.RoadLocation.Longitude,e.RoadLocation.Latitude)&&e.Bearing is >=0 and <360&&e.BearingRange is >=0 and <=90&&e.Approach is "curb" or "unrestricted"&&double.IsFinite(e.SnapRadiusM)&&e.SnapRadiusM is >0 and <=50);
            var f=map.Features.SingleOrDefault(f=>f.Id==e.FeatureId);Require(f is {Kind:"entrance",Shape:"Point"});
            if(e.NodeId is not null){var node=g?.Nodes.SingleOrDefault(n=>n.Id==e.NodeId);Require(node is {Kind:"entrance"}&&node.AreaId==f!.AreaId&&node.Point.SequenceEqual(f.Coordinates[0]));}
            var area=map.Areas.Single(a=>a.Id==f!.AreaId);var frame=map.Frames.Single(x=>x.Id==area.FrameId);
            if(frame.Kind=="geographic")Require(f!.Coordinates[0].SequenceEqual(new[]{e.RoadLocation.Longitude,e.RoadLocation.Latitude}));
        }
    }
}
