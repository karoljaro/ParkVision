using System.Globalization;
using System.Text.Json;
using ParkVision.Api.Modules.Catalog;
namespace ParkVision.Api.Modules.Routing;

public sealed record RoadOptions(Uri Endpoint,double West,double South,double East,double North,string DatasetSha256,DateTime DatasetAt)
{
    public bool Contains(Location p)=>RoutingValidation.Wgs84(p.Longitude,p.Latitude)&&p.Longitude>=West&&p.Longitude<=East&&p.Latitude>=South&&p.Latitude<=North;
    public static RoadOptions Read(IConfiguration c)
    {
        var uri=new Uri(c["Routing:OsrmUrl"]??throw new InvalidOperationException("Routing:OsrmUrl required."));
        if(uri.Scheme is not("http" or "https")||uri.AbsolutePath!="/"||uri.UserInfo!=""||uri.Query!=""||uri.Fragment!="")throw new InvalidOperationException("Fixed OSRM origin required.");
        double Number(string key)=>double.Parse(c["Routing:"+key]??throw new InvalidOperationException(key+" required."),CultureInfo.InvariantCulture);
        var value=new RoadOptions(uri,Number("West"),Number("South"),Number("East"),Number("North"),c["Routing:DatasetSha256"]??"",DateTime.Parse(c["Routing:DatasetAt"]??"",CultureInfo.InvariantCulture,DateTimeStyles.AdjustToUniversal|DateTimeStyles.AssumeUniversal));
        if(!RoutingValidation.Wgs84(value.West,value.South)||!RoutingValidation.Wgs84(value.East,value.North)||value.West>=value.East||value.South>=value.North||!Contracts.SourceMap.Digest(value.DatasetSha256))throw new InvalidOperationException("Invalid OSRM region/dataset pin.");
        return value;
    }
}
public interface RoadRouter { Task<RoadPlan> Route(Location origin,RouteEntrance entrance,CancellationToken ct); }
public sealed class OsrmRoadRouter(HttpClient http,RoadOptions options):RoadRouter
{
    static string N(double n)=>n.ToString("R",CultureInfo.InvariantCulture);
    public async Task<RoadPlan> Route(Location origin,RouteEntrance e,CancellationToken ct)
    {
        RoadPlan Failure(string status)=>new(status,options.DatasetSha256,options.DatasetAt,null,null,null,null,null);
        if(!options.Contains(origin)||!options.Contains(e.RoadLocation))return Failure("outside_region");
        var path=$"route/v1/driving/{N(origin.Longitude)},{N(origin.Latitude)};{N(e.RoadLocation.Longitude)},{N(e.RoadLocation.Latitude)}?overview=full&geometries=geojson&steps=false&alternatives=false&generate_hints=false&radiuses=50;{N(e.SnapRadiusM)}&bearings=;{e.Bearing},{e.BearingRange}&approaches=unrestricted;{e.Approach}";
        try
        {
            using var timeout=CancellationTokenSource.CreateLinkedTokenSource(ct);timeout.CancelAfter(TimeSpan.FromSeconds(3));
            using var response=await http.GetAsync(new Uri(options.Endpoint,path),HttpCompletionOption.ResponseHeadersRead,timeout.Token);
            if(response.Content.Headers.ContentLength>2*1024*1024)return Failure("osrm_unavailable");
            await using var stream=await response.Content.ReadAsStreamAsync(timeout.Token);using var bytes=new MemoryStream();var buffer=new byte[8192];int count;
            while((count=await stream.ReadAsync(buffer,timeout.Token))>0){if(bytes.Length+count>2*1024*1024)return Failure("osrm_unavailable");bytes.Write(buffer,0,count);}
            using var json=Contracts.WireJson.Parse(bytes.ToArray(),2*1024*1024);var root=json.RootElement;var code=root.GetProperty("code").GetString();
            if(code=="NoRoute")return Failure("no_route");if(code=="NoSegment")return Failure("no_snap");
            if(!response.IsSuccessStatusCode||code!="Ok")return Failure("osrm_unavailable");
            var waypoints=root.GetProperty("waypoints").EnumerateArray().ToArray();if(waypoints.Length!=2)return Failure("osrm_unavailable");
            var a=waypoints[0].GetProperty("distance").GetDouble();var b=waypoints[1].GetProperty("distance").GetDouble();
            if(!double.IsFinite(a)||!double.IsFinite(b)||a<0||b<0||a>50||b>e.SnapRadiusM)return Failure("no_snap");
            var route=root.GetProperty("routes")[0];var geometry=route.GetProperty("geometry");if(geometry.GetProperty("type").GetString()!="LineString")return Failure("osrm_unavailable");
            var points=geometry.GetProperty("coordinates").Deserialize<double[][]>();var distance=route.GetProperty("distance").GetDouble();var duration=route.GetProperty("duration").GetDouble();
            if(points is null||points.Length is <2 or >10000||points.Any(p=>p is null||p.Length!=2||!options.Contains(new(p[0],p[1])))||!double.IsFinite(distance)||distance<0||!double.IsFinite(duration)||duration<0)return Failure("osrm_unavailable");
            return new("route",options.DatasetSha256,options.DatasetAt,distance,duration,points,a,b);
        }
        catch(OperationCanceledException) when(!ct.IsCancellationRequested){return Failure("osrm_unavailable");}
        catch(Exception ex) when(ex is HttpRequestException or JsonException or InvalidDataException or KeyNotFoundException or InvalidOperationException or IndexOutOfRangeException){return Failure("osrm_unavailable");}
    }
}
