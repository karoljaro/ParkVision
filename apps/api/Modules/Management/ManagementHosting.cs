using System.Text;
using System.Net;
using System.Security.Cryptography.X509Certificates;
using Microsoft.AspNetCore.Server.Kestrel.Core;
using System.Text.Json;
using System.Threading.RateLimiting;
using Microsoft.AspNetCore.Antiforgery;
using Microsoft.AspNetCore.Identity;
using Microsoft.AspNetCore.Http.Json;
using Microsoft.EntityFrameworkCore;
using ParkVision.Api.Contracts;
namespace ParkVision.Api.Modules.Management;

public static class ManagementHosting
{
    public static void AddManagement(this WebApplicationBuilder b)
    {
        if(b.Configuration.GetValue<bool>("Management:Enabled"))
        {
            var identityVersion=typeof(UserManager<OperatorUser>).Assembly.GetCustomAttributes(typeof(System.Reflection.AssemblyInformationalVersionAttribute),false).Cast<System.Reflection.AssemblyInformationalVersionAttribute>().Single().InformationalVersion.Split('+')[0];
            if(!Version.TryParse(identityVersion,out var version)||version<new Version(11,0,1))throw new InvalidOperationException("M4 requires patched ASP.NET Core Identity runtime >=11.0.1. SDK 11.0.100 alone contains 11.0.0; use the pinned runtime container or install the patched runtime.");
            var management=new Npgsql.NpgsqlConnectionStringBuilder(b.Configuration.GetConnectionString("Management")??throw new InvalidOperationException("Dedicated non-owner Management connection required."));
            foreach(var name in b.Configuration.GetValue<bool>("Integration:Enabled")?new[]{"Catalog","Integration"}:new[]{"Catalog"})
            {
                var other=new Npgsql.NpgsqlConnectionStringBuilder(b.Configuration.GetConnectionString(name));
                if(management.Host!=other.Host||management.Port!=other.Port||management.Database!=other.Database)throw new InvalidOperationException("Management, catalog and integration must share the same database endpoint.");
            }
            var origin=b.Configuration["Management:Origin"];
            if(!Uri.TryCreate(origin,UriKind.Absolute,out var uri)||uri.Scheme!="https"||uri.GetLeftPart(UriPartial.Authority)!=origin)throw new InvalidOperationException("Management:Origin must be an exact HTTPS origin.");
            if(b.Configuration["Catalog:DataProtectionPath"] is null)throw new InvalidOperationException("Persistent Data Protection keys required for Identity.");
            if(b.Configuration["Management:Certificate"] is { } cert)
            {
                var certificate=X509Certificate2.CreateFromPemFile(cert,b.Configuration["Management:PrivateKey"]!);
                b.WebHost.ConfigureKestrel(k=>k.Listen(IPAddress.Parse(b.Configuration["Management:BindAddress"]??"127.0.0.1"),b.Configuration.GetValue<int?>("Management:HttpsPort")??8443,l=>{l.Protocols=HttpProtocols.Http1AndHttp2;l.UseHttps(certificate);}));
            }
        }
        b.Services.AddDbContext<ManagementDb>(o=>o.UseNpgsql(b.Configuration.GetConnectionString("Management")??b.Configuration.GetConnectionString("Catalog"),n=>n.UseNetTopologySuite()));
        if(b.Configuration.GetValue<bool>("Management:Enabled")&&b.Configuration.GetValue<bool>("Integration:Enabled"))b.Services.AddHostedService<ConfigurationRecovery>();
        b.Services.AddScoped<ManagementService>();
        b.Services.AddSingleton<RequestCommitment>();
        b.Services.Configure<JsonOptions>(o=> {o.SerializerOptions.UnmappedMemberHandling=System.Text.Json.Serialization.JsonUnmappedMemberHandling.Disallow;o.SerializerOptions.RespectRequiredConstructorParameters=true;o.SerializerOptions.RespectNullableAnnotations=true;});
        b.Services.AddIdentity<OperatorUser,IdentityRole>(o=>
        {
            o.Password.RequiredLength=12;o.Password.RequireDigit=true;o.Password.RequireUppercase=true;o.Password.RequireLowercase=true;o.Password.RequireNonAlphanumeric=true;
            o.Lockout.DefaultLockoutTimeSpan=TimeSpan.FromMinutes(15);o.Lockout.MaxFailedAccessAttempts=5;o.Lockout.AllowedForNewUsers=true;
            o.User.AllowedUserNameCharacters="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._@+";
        }).AddEntityFrameworkStores<ManagementDb>().AddDefaultTokenProviders();
        b.Services.Configure<SecurityStampValidatorOptions>(o=>o.ValidationInterval=TimeSpan.Zero);
        b.Services.ConfigureApplicationCookie(o=>
        {
            o.Cookie.Name="__Host-ParkVision.Session";o.Cookie.HttpOnly=true;o.Cookie.SecurePolicy=CookieSecurePolicy.Always;o.Cookie.SameSite=SameSiteMode.Strict;o.Cookie.Path="/";
            o.ExpireTimeSpan=TimeSpan.FromHours(8);o.SlidingExpiration=false;
            o.Events.OnRedirectToLogin=c=>{c.Response.StatusCode=401;return Task.CompletedTask;};
            o.Events.OnRedirectToAccessDenied=c=>{c.Response.StatusCode=403;return Task.CompletedTask;};
        });
        b.Services.AddAntiforgery(o=> {o.HeaderName="X-CSRF-TOKEN";o.Cookie.Name="__Host-ParkVision.Csrf";o.Cookie.SecurePolicy=CookieSecurePolicy.Always;o.Cookie.HttpOnly=true;o.Cookie.SameSite=SameSiteMode.Strict;o.Cookie.Path="/";});
        b.Services.AddAuthorization();
        b.Services.AddRateLimiter(o=>
        {
            o.RejectionStatusCode=429;
            o.AddPolicy("preview",h=>RateLimitPartition.GetFixedWindowLimiter(h.User.Identity?.Name??"anonymous",_=>new FixedWindowRateLimiterOptions{PermitLimit=60,Window=TimeSpan.FromMinutes(1),QueueLimit=0}));
            o.AddPolicy("identity-login",h=>RateLimitPartition.GetFixedWindowLimiter((h.GetEndpoint()?.Metadata.GetMetadata<Microsoft.AspNetCore.Routing.IEndpointNameMetadata>()?.EndpointName??"identity")+":"+(h.Connection.RemoteIpAddress?.ToString()??"local"),_=>new FixedWindowRateLimiterOptions{PermitLimit=10,Window=TimeSpan.FromMinutes(1),QueueLimit=0}));
            o.OnRejected=async(c,ct)=> {c.HttpContext.Response.Headers.RetryAfter="60";await Results.Problem(statusCode:429,title:"rate_limited").ExecuteAsync(c.HttpContext);};
        });
    }
    public static void UseManagement(this WebApplication app)
    {
        app.UseAuthentication();app.UseAuthorization();app.UseRateLimiter();
        app.Use(async(h,next)=>
        {
            var path=h.Request.Path;
            if(!path.StartsWithSegments("/api/v1/auth")&&!path.StartsWithSegments("/api/v1/operator")&&!path.StartsWithSegments("/api/v1/admin")){await next(h);return;}
            h.Response.Headers.CacheControl="no-store";
            try
            {
                if(!app.Configuration.GetValue<bool>("Management:Enabled"))throw new ManagementProblem(503,"management_disabled");
                if(!HttpMethods.IsGet(h.Request.Method)&&!HttpMethods.IsHead(h.Request.Method)&&!HttpMethods.IsOptions(h.Request.Method))
                {
                    if(h.Features.Get<Microsoft.AspNetCore.Http.Features.IHttpMaxRequestBodySizeFeature>() is { IsReadOnly:false } limit)limit.MaxRequestBodySize=18*1024*1024;
                    var origin=app.Configuration["Management:Origin"];
                    if(!h.Request.IsHttps||string.IsNullOrEmpty(origin)||h.Request.Headers.Origin.ToString()!=origin)throw new ManagementProblem(403,"origin_rejected");
                    try {await h.RequestServices.GetRequiredService<IAntiforgery>().ValidateRequestAsync(h);}catch(AntiforgeryValidationException){throw new ManagementProblem(400,"csrf_invalid");}
                    if((h.Request.ContentLength>0||h.Request.Headers.TransferEncoding.Count>0)&&!h.Request.HasJsonContentType())throw new ManagementProblem(415,"unsupported_media_type");
                    if(h.Request.ContentLength>18*1024*1024||h.Request.Headers.ContentEncoding.Count>0)throw new ManagementProblem(413,"request_too_large");
                    h.Request.EnableBuffering(64*1024,18*1024*1024);
                    using var bytes=new MemoryStream();await h.Request.Body.CopyToAsync(bytes,h.RequestAborted);
                    var raw=bytes.ToArray();h.Request.Body.Position=0;
                    if(raw.Length>0){using var json=WireJson.Parse(raw,18*1024*1024);}
                    h.Items["management.body_bytes"]=raw;
                }
                await next(h);
            }
            catch(ManagementProblem e)
            {
                if(e.Status is 403 or 404 && h.User.Identity?.IsAuthenticated==true)
                {
                    var service=h.RequestServices.GetRequiredService<ManagementService>();
                    service.Db.ChangeTracker.Clear();await using var auditTx=await service.Db.Database.BeginTransactionAsync(h.RequestAborted);await service.SetActor(ManagementService.Actor(h),h.RequestAborted);service.Audit(h,null,"authorization_denied",h.GetEndpoint()?.DisplayName??"management","denied");await service.Db.SaveChangesAsync(h.RequestAborted);await auditTx.CommitAsync(CancellationToken.None);
                }
                await Results.Problem(statusCode:e.Status,title:e.Code).ExecuteAsync(h);
            }
            catch(Microsoft.AspNetCore.Http.BadHttpRequestException e) when(e.StatusCode==413){await Results.Problem(statusCode:413,title:"request_too_large").ExecuteAsync(h);}
            catch(JsonException){await Results.Problem(statusCode:400,title:"invalid_request").ExecuteAsync(h);}
            catch(Microsoft.EntityFrameworkCore.DbUpdateConcurrencyException){await Results.Problem(statusCode:409,title:"concurrency_conflict").ExecuteAsync(h);}
            catch(Microsoft.EntityFrameworkCore.DbUpdateException e) when(e.InnerException is Npgsql.PostgresException p&&p.SqlState is "23505" or "23503" or "23514" or "23000") {await Results.Problem(statusCode:409,title:"configuration_conflict").ExecuteAsync(h);}
        });
    }
    public static async Task Bootstrap(IServiceProvider services,IConfiguration c,CancellationToken ct)
    {
        await using var scope=services.CreateAsyncScope();var db=scope.ServiceProvider.GetRequiredService<ManagementDb>();var users=scope.ServiceProvider.GetRequiredService<UserManager<OperatorUser>>();
        await using var tx=await db.Database.BeginTransactionAsync(ct);
        await db.Database.ExecuteSqlRawAsync("SELECT pg_advisory_xact_lock(1347833137)",ct);
        if(await db.Users.AnyAsync(ct))throw new InvalidOperationException("Bootstrap is only allowed in an empty identity database.");
        var user=new OperatorUser{UserName=c["username"]??throw new InvalidDataException("--username required"),Administrator=true};
        var result=await users.CreateAsync(user,Environment.GetEnvironmentVariable("PARKVISION_BOOTSTRAP_PASSWORD")??throw new InvalidDataException("PARKVISION_BOOTSTRAP_PASSWORD required"));
        if(!result.Succeeded)throw new InvalidDataException("Bootstrap rejected by Identity password/username policy.");
        db.Audit.Add(new AuditEntry{ActorId="offline-bootstrap",Action="administrator_bootstrapped",Target=user.Id,Outcome="succeeded",At=DateTime.UtcNow});
        await db.SaveChangesAsync(ct);await tx.CommitAsync(CancellationToken.None);
        Console.WriteLine("Initial administrator created. No configuration approved.");
    }
}
