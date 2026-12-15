using System.Text;
using System.Text.Json;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.Routing;

namespace ParkVision.Api.Modules.Management;

public sealed record OperatorFrame(string ParkingId,string CameraId,string RunId,string MapSha256,string ConfigurationSha256,
    DateTime CapturedAt,double? Pts,long Sequence,string ImageSha256,string Jpeg);

public static partial class ManagementEndpoints
{
    static async Task<RoutingContext> Active(HttpContext h,string id,CancellationToken ct)
    {
        try {
            var store=h.RequestServices.GetService<RoutingStore>();
            return store is null?throw new ManagementProblem(404,"unavailable"):
                await store.Read(id,ct)??throw new ManagementProblem(404,"unavailable");
        } catch(RoutingProblem){throw new ManagementProblem(404,"unavailable");}
    }
    internal static ActiveLink[] Links(string id,RoutingContext active)=>
        (active.Configuration?.Links??[]).Where(x=>x.Enabled).Select(x=>
            new ActiveLink(x.Name,x.Start,$"/drive/{DomainId.Encode(id)}.{active.Pins.ConfigurationRevision}.{x.Key}")).ToArray();

    static void MapViews(RouteGroupBuilder op)
    {
        op.MapGet("/parkings/{parkingId}/links",async(string parkingId,HttpContext h,ManagementService s,CancellationToken ct)=>{
            var id=DomainId.Decode(parkingId);
            await s.Scope(h,id,"read",ct);
            var active=await Active(h,id,ct);
            return Results.Ok(Links(id,active));
        }).Contract<ActiveLink[]>("activeLinks");
        op.MapGet("/parkings/{parkingId}/frames/{cameraId}",async(string parkingId,string cameraId,HttpContext h,ManagementService s,CancellationToken ct)=>{
            var id=DomainId.Decode(parkingId);
            await s.Scope(h,id,"operate",ct);
            var camera=DomainId.Decode(cameraId);
            var active=await Active(h,id,ct);
            var pin=active.Map.Cameras.SingleOrDefault(x=>x.ParkingId==id&&x.CameraId==camera);
            var file=new FileInfo("/preview/"+WireJson.Hash(Encoding.UTF8.GetBytes(id+"\0"+camera)));
            var missing=new ManagementProblem(404,"frame_unavailable");
            if(pin is null||!file.Exists||file.LinkTarget!=null||file.Length>250000)throw missing;
            try {
                await using var stream=file.OpenRead();
                if(stream.Length>250000)throw missing;
                var frame=await JsonSerializer.DeserializeAsync<OperatorFrame>(stream,WireJson.Options,ct);
                if(frame is null||frame.ParkingId!=id||frame.CameraId!=camera||frame.MapSha256!=active.Pins.MapSha256||
                    frame.ConfigurationSha256!=pin.ConfigurationSha256||DateTime.UtcNow-frame.CapturedAt>TimeSpan.FromSeconds(5)||
                    frame.CapturedAt>DateTime.UtcNow.AddSeconds(1))throw missing;
                if(!await h.RequestServices.GetRequiredService<RoutingStore>().CurrentFrame(id,frame.RunId,active.Pins,ct))throw missing;
                return Results.Ok(frame);
            } catch(Exception e) when(e is IOException or JsonException){throw missing;}
        }).RequireRateLimiting("preview").Contract<OperatorFrame>("operatorFrame");
    }
}
public sealed record ActiveLink(string Name,string Start,string Path);
