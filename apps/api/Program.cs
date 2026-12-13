using Microsoft.EntityFrameworkCore;
using Microsoft.AspNetCore.Http.Json;
using System.Text.Json;
using ParkVision.Api.Infrastructure;
using ParkVision.Api.Modules.Catalog;
using Microsoft.AspNetCore.DataProtection;
using Npgsql;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Api.Modules.Availability;
using ParkVision.Api.Modules.Operations;
using ParkVision.Api.Modules.Management;
using ParkVision.Api.Modules.Routing;
var builder = WebApplication.CreateBuilder(args);
builder.WebHost.ConfigureKestrel(o => { o.Limits.MaxRequestLineSize = 16 * 1024; o.Limits.MaxRequestBodySize = 6 * 1024 * 1024; });
builder.Services.Configure<JsonOptions>(o => o.SerializerOptions.PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower);
builder.Services.AddDbContext<CatalogDb>(o => o.UseNpgsql(builder.Configuration.GetConnectionString("Catalog") ?? throw new InvalidOperationException("Set ConnectionStrings__Catalog."), x => x.UseNetTopologySuite()));
builder.Services.AddOpenApi(ParkVision.Api.Contracts.OpenApiContract.Configure);
builder.Services.AddSingleton<IProblemDetailsWriter, ApiProblemDetailsWriter>();
builder.Services.AddProblemDetails(o => o.CustomizeProblemDetails = context =>
{
    var problem = context.ProblemDetails;
    problem.Extensions["code"] = problem.Title?.Contains('_') == true ? problem.Title : problem.Status switch { 400 => "invalid_request", 404 => "not_found", 409 => "conflict", 503 => "service_unavailable", _ => "internal_error" };
    problem.Extensions["trace_id"] = System.Diagnostics.Activity.Current?.Id ?? context.HttpContext.TraceIdentifier;
});
builder.Services.AddSingleton(sp => { var audience = sp.GetRequiredService<IConfiguration>()["Catalog:Audience"] ?? "live"; return audience is "live" or "demonstration" ? new CatalogOptions(audience) : throw new InvalidOperationException("Unknown catalog audience."); });
var protection = builder.Services.AddDataProtection().SetApplicationName("ParkVision.Catalog.v1");
if (builder.Configuration["Catalog:DataProtectionPath"] is { } keyPath) protection.PersistKeysToFileSystem(new DirectoryInfo(keyPath));
if (builder.Configuration.GetValue<bool>("Management:Enabled"))
{
    var certPath=builder.Configuration["Management:KeyProtectionCertificate"]??builder.Configuration["Management:Certificate"]??throw new InvalidOperationException("Identity requires a certificate protecting persisted Data Protection keys.");
    var privatePath=builder.Configuration["Management:KeyProtectionPrivateKey"]??builder.Configuration["Management:PrivateKey"];
    protection.ProtectKeysWithCertificate(System.Security.Cryptography.X509Certificates.X509Certificate2.CreateFromPemFile(certPath,privatePath));
    var directory=Directory.CreateDirectory(builder.Configuration["Catalog:DataProtectionPath"]??throw new InvalidOperationException("Persistent Identity keys required."));
    if(!OperatingSystem.IsWindows())File.SetUnixFileMode(directory.FullName,UnixFileMode.UserRead|UnixFileMode.UserWrite|UnixFileMode.UserExecute);
}
if (builder.Configuration["integration-admin"] is { } adminAction) { await IntegrationAdministration.Run(builder.Configuration, adminAction, CancellationToken.None); return; }
if (builder.Configuration["history-admin"] is { } historyAction) { await ParkVision.Api.Modules.OccupancyHistory.HistoryAdministration.Run(builder.Configuration, historyAction, CancellationToken.None); return; }
builder.AddManagement();
builder.AddOperations();
var integrationEnabled = builder.AddEngineIntegration();
builder.AddAvailability();
builder.AddRouting();
var app = builder.Build();
if (integrationEnabled) app.MapEngineIntegration();
app.UseExceptionHandler();
// Binding failures can return 400 before the endpoint handler executes.
app.UseStatusCodePages(async context =>
{
    var http = context.HttpContext;
    if (http.Response.StatusCode is not (400 or 401 or 403 or 413 or 415)) return;
    http.Response.ContentLength = null;
    http.Response.Headers.CacheControl = "no-store";
    await Results.Problem(statusCode: http.Response.StatusCode, title: http.Response.StatusCode switch {401=>"authentication_required",403=>"permission_denied",413=>"request_too_large",415=>"unsupported_media_type",_=>"invalid_request"}).ExecuteAsync(http);
});
app.Use(async (http, next) => { try { await next(http); } catch (InvalidDataException) { await Results.Problem(statusCode: 400, title: "invalid_request").ExecuteAsync(http); } catch (NpgsqlException) { await Results.Problem(statusCode: 503, title: "database_unavailable").ExecuteAsync(http); } catch (Grpc.Core.RpcException) { if (http.Response.HasStarted) http.Abort(); else await Results.Problem(statusCode: 503, title: "availability_unavailable").ExecuteAsync(http); } });
app.UseManagement();
app.MapManagement();
app.MapOperations();
app.MapCatalog();
app.MapAvailability();
app.MapRouting();
app.MapOpenApi();
app.MapGet("/health/live", () => TypedResults.Ok(new HealthStatus("healthy"))).WithName("liveness");
app.MapGet("/health/ready", async (CatalogDb db, ManagementDb management, IConfiguration configuration, CancellationToken ct) => { try { return await db.Database.CanConnectAsync(ct) && !(await db.Database.GetPendingMigrationsAsync(ct)).Any() && (!configuration.GetValue<bool>("Management:Enabled") || await management.Database.CanConnectAsync(ct) && !(await management.Database.GetPendingMigrationsAsync(ct)).Any()) ? Results.Ok(new HealthStatus("healthy")) : Results.Problem(statusCode: 503); } catch { return Results.Problem(statusCode: 503); } }).WithName("readiness").Produces<HealthStatus>().ProducesProblem(503);
if (args.Contains("--migrate-management")) { await using var scope = app.Services.CreateAsyncScope(); await scope.ServiceProvider.GetRequiredService<ManagementDb>().Database.MigrateAsync(); return; }
if (builder.Configuration["identity-admin"] == "bootstrap") { await ManagementHosting.Bootstrap(app.Services, builder.Configuration, CancellationToken.None); return; }
if (args.Contains("--migrate")) { await using var scope = app.Services.CreateAsyncScope(); await scope.ServiceProvider.GetRequiredService<CatalogDb>().Database.MigrateAsync(); return; }
if (args.Contains("--import-map"))
{
    var map = builder.Configuration["map"] ?? throw new InvalidOperationException("--map file required."); var settings = builder.Configuration["settings"] ?? throw new InvalidOperationException("--settings file required.");
    if (new FileInfo(map).Length > 8388608 || new FileInfo(settings).Length > 65536) throw new InvalidDataException("Import input exceeds limits.");
    await using var scope = app.Services.CreateAsyncScope(); Console.WriteLine(await MapImporter.Import(scope.ServiceProvider.GetRequiredService<CatalogDb>(), await File.ReadAllBytesAsync(map), await File.ReadAllBytesAsync(settings))); return;
}
app.Run();
public sealed record HealthStatus(string Status);
public partial class Program;
