using System.Threading.RateLimiting;
using ParkVision.Api.Contracts;
using Microsoft.AspNetCore.RateLimiting;
namespace ParkVision.Api.Modules.Routing;

public static class RoutingEndpoints
{
    public static void AddRouting(this WebApplicationBuilder b)
    {
        var enabled=b.Configuration.GetValue<bool>("Routing:Enabled");
        if(enabled)
        {
            if(!b.Configuration.GetValue<bool>("Management:Enabled")||!b.Configuration.GetValue<bool>("Integration:Enabled"))throw new InvalidOperationException("M5 routing requires Management and Integration.");
            b.Services.AddSingleton(RoadOptions.Read(b.Configuration));
            // OSRM encodes the driver's location in the URI path. Default factory
            // loggers persist it in messages and scopes, even with query redaction.
            b.Services.AddHttpClient<RoadRouter,OsrmRoadRouter>().RemoveAllLoggers().ConfigurePrimaryHttpMessageHandler(()=>new SocketsHttpHandler{AllowAutoRedirect=false,PooledConnectionLifetime=TimeSpan.FromMinutes(5)});
            b.Services.AddSingleton<RoutingStore>();b.Services.AddScoped<RoutingService>();
        }
        b.Services.AddRateLimiter(o=>o.AddPolicy("routing",h=>RateLimitPartition.GetFixedWindowLimiter(h.Connection.RemoteIpAddress?.ToString()??"local",_=>new FixedWindowRateLimiterOptions{PermitLimit=Math.Clamp(b.Configuration.GetValue<int?>("Routing:RequestsPerMinute")??20,1,120),Window=TimeSpan.FromMinutes(1),QueueLimit=0})));
    }
    public static void MapRouting(this WebApplication app)
    {
        var group=app.MapGroup("/api/v1/parkings/{parkingId}/routing").RequireRateLimiting("routing");
        var budget=new SemaphoreSlim(4,4);
        group.AddEndpointFilter(async(context,next)=>
        {
            var h=context.HttpContext;h.Response.Headers.CacheControl="no-store";
            if(!app.Configuration.GetValue<bool>("Routing:Enabled"))return Results.Problem(statusCode:503,title:"routing_disabled");
            if(!await budget.WaitAsync(0,h.RequestAborted))return Results.Problem(statusCode:429,title:"routing_busy");
            try{return await next(context);}
            catch(RoutingProblem e){return Results.Problem(statusCode:e.Status,title:e.Code);}
            finally{budget.Release();}
        });
        group.MapGet("/drive/{revision:int}/{key}",async(string parkingId,int revision,string key,string? keep,HttpContext h,CancellationToken ct)=>
            Results.Ok(await h.RequestServices.GetRequiredService<RoutingService>().Drive(DomainId.Decode(parkingId),revision,key,keep,ct)))
            .WithName("drive").Produces<DriveResult>().ProducesProblem(400).ProducesProblem(404).ProducesProblem(409).ProducesProblem(429).ProducesProblem(503);
        // RequestServices lookup keeps the disabled API executable without private routing credentials.
        group.MapGet("",async(string parkingId,HttpContext h,CancellationToken ct)=>Results.Ok(await h.RequestServices.GetRequiredService<RoutingService>().Capabilities(DomainId.Decode(parkingId),ct)))
            .WithName("routingCapabilities").Produces<RoutingCapabilities>().ProducesProblem(400).ProducesProblem(404).ProducesProblem(409).ProducesProblem(429).ProducesProblem(503);
        group.MapPost("/routes",async(string parkingId,RouteRequest request,HttpContext h,CancellationToken ct)=>Results.Ok(await h.RequestServices.GetRequiredService<RoutingService>().Plan(DomainId.Decode(parkingId),request,ct)))
            .WithName("planRoute").Produces<RouteResponse>().ProducesProblem(400).ProducesProblem(404).ProducesProblem(409).ProducesProblem(429).ProducesProblem(503);
        group.MapPost("/revalidate",async(string parkingId,RouteRevalidation request,HttpContext h,CancellationToken ct)=>Results.Ok(await h.RequestServices.GetRequiredService<RoutingService>().Revalidate(DomainId.Decode(parkingId),request.Token,ct)))
            .WithName("revalidateRoute").Produces<RevalidationResponse>().ProducesProblem(400).ProducesProblem(404).ProducesProblem(409).ProducesProblem(429).ProducesProblem(503);
    }
}
