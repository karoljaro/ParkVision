using ParkVision.Api.Modules.Catalog;
namespace ParkVision.Api.Modules.Routing;

// Stored inside the immutable, authenticated M4 settings document.
public sealed record RoutingConfiguration(RouteGraph? Graph, RouteEntrance[] Entrances, string[] ClosedEdges,DriveLink[]? Links=null);
public sealed record RouteGraph(int SchemaVersion,string MapId,int MapRevision,string WeightUnits,RouteNode[] Nodes,RouteEdge[] Edges);
public sealed record RouteNode(string Id,string AreaId,double[] Point,string Kind,string? SlotId);
public sealed record RouteEdge(string Id,string From,string To,double Cost,string Status,string Source);
public sealed record RouteEntrance(string FeatureId,string? NodeId,Location RoadLocation,bool Enabled,int Bearing,int BearingRange,string Approach,double SnapRadiusM);
public sealed record RouteRequest(Location Origin,string? SlotId=null,bool AllowDemonstration=false,bool RoadOnly=false);
public sealed record RouteRevalidation(string Token);
public sealed record RoutePins(string MapId,int MapRevision,string MapSha256,int ConfigurationRevision,string SettingsSha256);
public sealed record RoadPlan(string Status,string DatasetSha256,DateTime DatasetAt,double? DistanceM,double? DurationS,double[][]? Coordinates,double? OriginSnapM,double? EntranceSnapM);
public sealed record RoutePoint(string NodeId,string AreaId,string FrameId,string? LevelId,double[] Point);
public sealed record InternalPlan(string Status,string? SlotId,string? TrustMode,double? Cost,string? WeightUnits,string[] Edges,RoutePoint[] Points);
public sealed record RouteResponse(string ParkingId,string Status,RoutePins Pins,string? EntranceId,RoadPlan? Road,InternalPlan Internal,DateTime ServerTime,DateTime? ValidUntil,string? RevalidationToken,bool Reservation=false,string Guidance="travel_plan_demonstration");
public sealed record RevalidationResponse(string Status,string ParkingId,string? SlotId,DateTime ServerTime,DateTime? ValidUntil,bool Reservation=false);
public sealed record PublicRouteEdge(string Id,string From,string To,double Cost,string Status);
public sealed record PublicRouteGraph(string WeightUnits,RouteNode[] Nodes,PublicRouteEdge[] Edges);
public sealed record RoutingCapabilities(string ParkingId,RoutePins Pins,string MapUrl,string Status,RouteEntrance[] Entrances,string[] ClosedEdges,string? GraphSha256,PublicRouteGraph? Graph,ParkVision.Api.Modules.Management.ActiveLink[]? Links=null);
public sealed class RoutingProblem(int status,string code):Exception(code){public int Status { get; }=status;public string Code { get; }=code;}
public sealed record DriveLink(string Key,string Start,string Name,bool Enabled,bool Demonstration);
public sealed record DriveInfo(string ParkingId,string Name,RoutePins Pins,DriveLink Link,PublicRouteGraph Graph,string[] ClosedEdges);
public sealed record DriveResult(DriveInfo Info,InternalPlan Plan,DateTime ServerTime,DateTime? ValidUntil);
