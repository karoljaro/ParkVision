using Microsoft.AspNetCore.Builder;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using System.Collections.Concurrent;
using System.Net;
using ParkVision.Api.Modules.Routing;
using Xunit;
namespace ParkVision.Api.Tests;

public sealed class RoutingPrivacyTests
{
    [Theory]
    [InlineData(LogLevel.Information)]
    [InlineData(LogLevel.Trace)]
    public async Task FactoryLogsNeverPersistDriverCoordinatesEvenWithScopes(LogLevel level)
    {
        using var capture=new Capture();
        var b=WebApplication.CreateBuilder(new WebApplicationOptions{EnvironmentName="Production"});
        b.Configuration.AddInMemoryCollection(new Dictionary<string,string?>{
            ["Routing:Enabled"]="true",["Management:Enabled"]="true",["Integration:Enabled"]="true",
            ["Routing:OsrmUrl"]="http://localhost:55005/",["Routing:West"]="7.40",["Routing:South"]="43.71",["Routing:East"]="7.46",["Routing:North"]="43.76",
            ["Routing:DatasetSha256"]=new string('a',64),["Routing:DatasetAt"]="2026-12-13T00:00:00Z"});
        b.Logging.ClearProviders();b.Logging.SetMinimumLevel(level);b.Logging.AddProvider(capture);
        b.AddRouting();
        // Keep the production factory and logging handlers; replace only the wire.
        var handler=new ResponseHandler();
        b.Services.AddHttpClient(nameof(RoadRouter)).ConfigurePrimaryHttpMessageHandler(()=>handler);
        using var services=b.Services.BuildServiceProvider();
        var logger=services.GetRequiredService<ILogger<RoutingPrivacyTests>>();
        using var scope=logger.BeginScope("safe-correlation");
        logger.LogInformation("routing-privacy-test-marker");
        var router=services.GetRequiredService<RoadRouter>();
        var result=await router.Route(new(7.4219234,43.7367123),new("entry",null,new(7.424,43.737),true,90,90,"curb",50),default);
        Assert.Equal("route",result.Status);
        Assert.Contains("7.4219234,43.7367123",handler.Uri!.AbsolutePath);
        var logs=string.Join('\n',capture.Entries);
        Assert.Contains("routing-privacy-test-marker",logs); // Capturing remains enabled.
        Assert.DoesNotContain("7.4219234",logs);
        Assert.DoesNotContain("43.7367123",logs);
    }
    sealed class ResponseHandler:HttpMessageHandler
    {
        public Uri? Uri { get; private set; }
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request,CancellationToken ct)
        {
            Uri=request.RequestUri;
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK){Content=new StringContent("""
                {"code":"Ok","waypoints":[{"distance":0},{"distance":0}],"routes":[{"distance":100,"duration":30,"geometry":{"type":"LineString","coordinates":[[7.4219234,43.7367123],[7.424,43.737]]}}]}
                """)});
        }
    }
    sealed class Capture:ILoggerProvider,ISupportExternalScope
    {
        IExternalScopeProvider scopes=new LoggerExternalScopeProvider();
        public ConcurrentQueue<string> Entries { get; }=new();
        public ILogger CreateLogger(string categoryName)=>new Sink(this,categoryName);
        public void SetScopeProvider(IExternalScopeProvider scopeProvider)=>scopes=scopeProvider;
        public void Dispose(){}
        sealed class Sink(Capture owner,string category):ILogger
        {
            public IDisposable? BeginScope<TState>(TState state) where TState:notnull=>owner.scopes.Push(state);
            public bool IsEnabled(LogLevel level)=>true;
            public void Log<TState>(LogLevel level,EventId id,TState state,Exception? exception,Func<TState,Exception?,string> formatter)
            {
                var parts=new List<string>{category,formatter(state,exception),state?.ToString()??"",exception?.ToString()??""};
                if(state is IEnumerable<KeyValuePair<string,object?>> values)parts.AddRange(values.Select(x=>$"{x.Key}={x.Value}"));
                owner.scopes.ForEachScope((scope,rows)=>{
                    rows.Add(scope?.ToString()??"");
                    if(scope is IEnumerable<KeyValuePair<string,object?>> items)rows.AddRange(items.Select(x=>$"{x.Key}={x.Value}"));
                },parts);
                owner.Entries.Enqueue(string.Join(' ',parts));
            }
        }
    }
}
