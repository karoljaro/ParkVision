using System.Net;
using System.Security.Authentication;
using System.Security.Cryptography.X509Certificates;
using Microsoft.AspNetCore.Server.Kestrel.Core;
using Microsoft.AspNetCore.Server.Kestrel.Https;
using Microsoft.Extensions.DependencyInjection.Extensions;

namespace ParkVision.Api.Modules.EngineIntegration;

public static class IntegrationHosting
{
    public static bool AddEngineIntegration(this WebApplicationBuilder builder)
    {
        if (!builder.Configuration.GetValue<bool>("Integration:Enabled")) return false;
        var c = builder.Configuration;
        var port = c.GetValue<int?>("Integration:Port") ?? 7443;
        var server = X509Certificate2.CreateFromPemFile(c["Integration:Certificate"]!, c["Integration:PrivateKey"]!);
        var ca = X509CertificateLoader.LoadCertificateFromFile(c["Integration:ClientCA"]!);
        builder.WebHost.ConfigureKestrel(k =>
        {
            // Catalog listener remains HTTP/1+2; gRPC is accepted only on the separate private listener.
            k.ListenAnyIP(c.GetValue<int?>("Integration:CatalogPort") ?? 8080);
            k.Listen(IPAddress.Parse(c["Integration:BindAddress"] ?? "0.0.0.0"), port, listen =>
            {
                listen.Protocols = HttpProtocols.Http2;
                listen.UseHttps(new HttpsConnectionAdapterOptions
                {
                    ServerCertificate = server, ClientCertificateMode = ClientCertificateMode.RequireCertificate,
                    SslProtocols = SslProtocols.Tls12 | SslProtocols.Tls13,
                    ClientCertificateValidation = (certificate, _, _) =>
                    {
                        using var chain = new X509Chain();
                        chain.ChainPolicy.TrustMode = X509ChainTrustMode.CustomRootTrust; chain.ChainPolicy.CustomTrustStore.Add(ca);
                        chain.ChainPolicy.RevocationMode = X509RevocationMode.NoCheck; // Enrollment is rechecked on every operation, including open streams.
                        chain.ChainPolicy.ApplicationPolicy.Add(new System.Security.Cryptography.Oid("1.3.6.1.5.5.7.3.2"));
                        return chain.Build(certificate);
                    }
                });
            });
            k.Limits.Http2.InitialStreamWindowSize = 1024 * 1024;
            k.Limits.Http2.MaxStreamsPerConnection = 8;
            k.Limits.MaxConcurrentConnections = Math.Clamp(c.GetValue<int?>("Availability:MaxClients") ?? 2048,1,10000)+160;
        });
        builder.Services.AddGrpc(o => { o.MaxReceiveMessageSize = 6 * 1024 * 1024; o.MaxSendMessageSize = 256 * 1024; o.EnableDetailedErrors = false; o.ResponseCompressionAlgorithm = null; });
        builder.Services.TryAddSingleton(TimeProvider.System);
        builder.Services.AddSingleton<IntegrationClock>(); builder.Services.AddSingleton<IntegrationDatabase>();
        builder.Services.AddSingleton<IntegrationRuntime>(); builder.Services.AddHostedService(sp => sp.GetRequiredService<IntegrationRuntime>());
        builder.Services.AddSingleton<IntegrationService>(); builder.Services.AddSingleton<IntegrationStore>(); builder.Services.AddHostedService<IntegrationWatchdog>();
        builder.Services.AddSingleton<OccupancyHistory.HistoryProcessor>();
        if (c.GetValue<bool?>("History:WorkerEnabled") ?? true) builder.Services.AddHostedService<OccupancyHistory.HistoryWorker>();
        builder.Services.AddSingleton<OccupancyHistory.HistoryRetention>();
        return true;
    }
    public static void MapEngineIntegration(this WebApplication app)
    {
        var port = app.Configuration.GetValue<int?>("Integration:Port") ?? 7443;
        app.Use(async (http, next) =>
        {
            bool grpc = http.Request.Path.StartsWithSegments("/parkvision.integration.v1.PublicationIngest") || http.Request.Path.StartsWithSegments("/parkvision.integration.v1.AgentControl");
            if (http.Connection.LocalPort == port)
            {
                if (!grpc) { http.Response.StatusCode = 404; return; }
                // gRPC bounds each message; Kestrel's catalog limit otherwise
                // caps the sum of all messages over the entire long-lived stream.
                if (http.Features.Get<Microsoft.AspNetCore.Http.Features.IHttpMaxRequestBodySizeFeature>() is { IsReadOnly: false } body) body.MaxRequestBodySize = null;
                if (http.Request.Headers["grpc-encoding"] is { Count: > 0 } encoding && encoding != "identity") { http.Response.StatusCode = 415; return; }
            }
            else if (grpc) { http.Response.StatusCode = 404; return; }
            await next(http);
        });
        app.MapGrpcService<PublicationService>().ExcludeFromDescription();
        app.MapGrpcService<AgentControlService>().ExcludeFromDescription();
        app.MapGet("/health/integration", async (IntegrationRuntime runtime, IntegrationDatabase db, CancellationToken ct) =>
        {
            try { await using var tx = await db.Begin(ct); await runtime.Check(tx, ct); return Results.Ok(new { status = "healthy" }); }
            catch { return Results.Problem(statusCode: 503); }
        }).ExcludeFromDescription();
    }
}

public sealed class IntegrationWatchdog(IntegrationStore store, ILogger<IntegrationWatchdog> logger) : BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken stoppingToken)
    {
        using var timer = new PeriodicTimer(TimeSpan.FromMilliseconds(250));
        while (await timer.WaitForNextTickAsync(stoppingToken))
        {
            try { await store.Sweep(stoppingToken); }
            catch (Exception e) when (!stoppingToken.IsCancellationRequested) { logger.LogError("Integration watchdog unavailable: {Code}", e is Grpc.Core.RpcException r ? r.Status.Detail : e.GetType().Name); }
        }
    }
}
