using System.Diagnostics;
using System.Text;
using Npgsql;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Api.Contracts;
namespace ParkVision.Api.Modules.Operations;

public static class OperationsHosting
{
    public static void AddOperations(this WebApplicationBuilder b)
    {
        b.Services.AddSingleton<OperationalState>();
        b.Logging.ClearProviders();b.Logging.AddJsonConsole(o=>{o.IncludeScopes=true;o.TimestampFormat="O";o.UseUtcTimestamp=true;});
        // Private diagnostics have a physically separate listener. Do not proxy it
        // to the public host. An absent port means no diagnostic HTTP surface.
        if(b.Configuration.GetValue<int?>("Operations:Port") is {} port)
            b.WebHost.ConfigureKestrel(k=>k.Listen(System.Net.IPAddress.Parse(b.Configuration["Operations:BindAddress"]??"127.0.0.1"),port));
    }
    public static void MapOperations(this WebApplication app)
    {
        var port=app.Configuration.GetValue<int?>("Operations:Port");
        app.Use(async(http,next)=>
        {
            var ops=http.Request.Path.StartsWithSegments("/operations");
            if(ops&&http.Connection.LocalPort!=port||http.Connection.LocalPort==port&&!ops){http.Response.StatusCode=404;return;}
            using var activity=OperationalState.Tracing.StartActivity("http.boundary");
            activity?.SetTag("http.request.method",http.Request.Method);
            using var scope=app.Logger.BeginScope(new Dictionary<string,object?>{{"trace_id",Activity.Current?.TraceId.ToString()??http.TraceIdentifier}});
            await next(http);
        });
        app.MapGet("/operations/status",async(IServiceProvider sp,OperationalState state,IConfiguration c,CancellationToken ct)=>
        {
            using var process=Process.GetCurrentProcess();
            object? database=null;
            if(c.GetValue<bool>("Integration:Enabled"))
            {
                var db=sp.GetRequiredService<IntegrationDatabase>();
                await using var tx=await db.Begin(ct);await sp.GetRequiredService<IntegrationRuntime>().Check(tx,ct);
                database=await tx.Json<System.Text.Json.JsonElement>("""
                    SELECT json_build_object(
                     'database_bytes',pg_database_size(current_database()),
                     'outbox',json_build_object('rows',(SELECT count(*) FROM engine_integration.outbox),'bytes',pg_total_relation_size('engine_integration.outbox')),
                     'replay_bytes',pg_total_relation_size('engine_integration.availability_changes'),
                     'retry_identity_bytes',pg_total_relation_size('engine_integration.inbox')+pg_total_relation_size('engine_integration.withdrawals')+pg_total_relation_size('engine_integration.outbox_context_index'),
                     'history',json_build_object('dirty',(SELECT count(*) FROM engine_integration.history_dirty),'work',(SELECT count(*) FROM engine_integration.history_work),'errors',(SELECT count(*) FROM engine_integration.history_dirty WHERE last_error IS NOT NULL),'oldest_dirty_at',(SELECT min(window_start) FROM engine_integration.history_dirty)),
                     'parkings',coalesce((SELECT json_agg(json_build_object('parking_id',p."Id",'audience',p."Audience",'status',a.status,'lease_until',a.lease_until,'source_until',a.source_until,'last_publication_at',a.updated_at,'history_sequence',a.history_sequence,'outbox_checkpoint',s.outbox_checkpoint,
                      'source_diagnostics',(SELECT diagnostics FROM engine_integration.current_state c WHERE c.parking_id=p."Id"),
                      'cameras',coalesce((SELECT json_agg(json_build_object('camera_id',x."CameraId",'configuration_revision',x."ConfigurationRevision")) FROM public.camera_configurations x WHERE x."ParkingId"=p."Id" AND x."ConfigurationRevision"=p."ConfigurationRevision"),'[]'::json)))
                      FROM public.parkings p LEFT JOIN engine_integration.authority a ON a.parking_id=p."Id" LEFT JOIN engine_integration.availability_streams s ON s.parking_id=p."Id"),'[]'::json))::text
                    """,ct);
            }
            var disk=new DriveInfo(Path.GetPathRoot(AppContext.BaseDirectory)!);
            return Results.Ok(new{status="healthy",process=new{pid=process.Id,rss_bytes=process.WorkingSet64,cpu_seconds=process.TotalProcessorTime.TotalSeconds,uptime_seconds=(DateTime.UtcNow-process.StartTime.ToUniversalTime()).TotalSeconds,disk_available_bytes=disk.AvailableFreeSpace},runtime=state.Snapshot(),database});
        }).ExcludeFromDescription();
        app.MapGet("/operations/metrics",async(IServiceProvider sp,OperationalState state,IConfiguration config,CancellationToken ct)=>
        {
            var b=new StringBuilder();
            void Gauge(string name,double value)=>b.Append("parkvision_").Append(name).Append(' ').Append(value.ToString(System.Globalization.CultureInfo.InvariantCulture)).Append('\n');
            using var process=Process.GetCurrentProcess();Gauge("process_rss_bytes",process.WorkingSet64);Gauge("process_cpu_seconds_total",process.TotalProcessorTime.TotalSeconds);Gauge("sse_clients",state.SseCount);Gauge("sse_resets_total",state.ResetCount);
            if(config.GetValue<bool>("Integration:Enabled"))
            {
                await using var tx=await sp.GetRequiredService<IntegrationDatabase>().Begin(ct);await sp.GetRequiredService<IntegrationRuntime>().Check(tx,ct);
                foreach(var (name,sql) in new[]{("outbox_rows","SELECT count(*) FROM engine_integration.outbox"),("history_dirty_windows","SELECT count(*) FROM engine_integration.history_dirty"),("history_error_windows","SELECT count(*) FROM engine_integration.history_dirty WHERE last_error IS NOT NULL"),("source_expired_parkings","SELECT count(*) FROM engine_integration.authority WHERE status<>'fenced' AND LEAST(lease_until,source_until)<=clock_timestamp()"),("outbox_backlog","SELECT coalesce(sum(GREATEST(a.history_sequence-coalesce(s.outbox_checkpoint,0),0)),0) FROM engine_integration.authority a LEFT JOIN engine_integration.availability_streams s USING(parking_id)"),("history_lag_seconds","SELECT coalesce(extract(epoch from clock_timestamp()-min(updated_at)),0) FROM engine_integration.history_checkpoint"), ("database_bytes","SELECT pg_database_size(current_database())")})
                    Gauge(name,Convert.ToDouble(await tx.Scalar(sql,ct)));
            }
            return Results.Text(b.ToString(),"text/plain; version=0.0.4");
        }).ExcludeFromDescription();
        app.MapGet("/health/availability",async(IServiceProvider sp,IConfiguration c,OperationalState state,CancellationToken ct)=>
        {
            if(!c.GetValue<bool>("Integration:Enabled"))return Results.Problem(statusCode:503,title:"integration_disabled");
            if(!state.Recent("availability",TimeSpan.FromSeconds(5)))return Results.Problem(statusCode:503,title:"availability_worker_stalled");
            try{await using var tx=await sp.GetRequiredService<IntegrationDatabase>().Begin(ct);await sp.GetRequiredService<IntegrationRuntime>().Check(tx,ct);await tx.Scalar("SELECT count(*) FROM engine_integration.availability_streams",ct);return Results.Ok(new{status="healthy"});}
            catch{return Results.Problem(statusCode:503,title:"availability_unavailable");}
        }).WithName("availabilityReadiness").Produces<HealthStatus>().ProducesProblem(503);
    }
}
