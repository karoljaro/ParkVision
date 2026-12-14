using System.Text;
using Microsoft.AspNetCore.Antiforgery;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Storage;
using NetTopologySuite.Geometries;
using Location = ParkVision.Api.Modules.Catalog.Location;
using Google.Protobuf;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.Catalog;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Api.Modules.OccupancyHistory;
using ParkVision.Integration.V1;
namespace ParkVision.Api.Modules.Management;

public static partial class ManagementEndpoints
{
    static RouteHandlerBuilder Contract<T>(this RouteHandlerBuilder b,string name)=>b.WithName(name).WithTags("Operator management").Produces<T>().ProducesProblem(400).ProducesProblem(401).ProducesProblem(403).ProducesProblem(404).ProducesProblem(409).ProducesProblem(412).ProducesProblem(413).ProducesProblem(415).ProducesProblem(422).ProducesProblem(428).ProducesProblem(429).ProducesProblem(503);
    static string UserTag(OperatorUser u)=>'"'+WireJson.Hash(WireJson.Bytes(new{u.Id,u.Enabled,u.Administrator,u.SecurityStamp}))+'"';
    static UserDto UserView(OperatorUser u)=>new(u.Id,u.UserName!,u.Enabled,u.Administrator?"administrator":"operator",UserTag(u));
    static void CheckIdentity(IdentityResult r){if(!r.Succeeded)throw new ManagementProblem(422,"identity_policy_rejected");}
    static void CheckParking(string name,string zone,string? address,Location? location)
    {
        if(name.Length is <1 or >200||address?.Length>1000||(!zone.Contains('/')&&zone!="UTC")||!TimeZoneInfo.TryFindSystemTimeZoneById(zone,out _)||location is { } l&&(!double.IsFinite(l.Longitude)||!double.IsFinite(l.Latitude)||l.Longitude is < -180 or >180||l.Latitude is < -90 or >90))throw new ManagementProblem(422,"invalid_parking");
    }
    public static void MapManagement(this WebApplication app)
    {
        var auth=app.MapGroup("/api/v1/auth");
        auth.MapGet("/csrf",(HttpContext h,IAntiforgery a)=>Results.Ok(new CsrfToken(a.GetAndStoreTokens(h).RequestToken!,"X-CSRF-TOKEN"))).Contract<CsrfToken>("getCsrfToken");
        MapAccountSecurity(auth,app);
        auth.MapPost("/login",Login).RequireRateLimiting("identity-login").Contract<UserSession>("login");
        auth.MapGet("/me",async(HttpContext h,ManagementService s,CancellationToken ct)=> {var u=await s.User(h,ct);return Results.Ok(new UserSession(u.Id,u.UserName!,u.Administrator?"administrator":"operator",u.TwoFactorEnabled));}).RequireAuthorization().Contract<UserSession>("currentSession");
        auth.MapPost("/logout",async(HttpContext h,ManagementService s,SignInManager<OperatorUser> sign,UserManager<OperatorUser> users,CancellationToken ct)=>
        {
            await using var transaction=await s.Db.Database.BeginTransactionAsync(ct);
            await s.Db.Database.ExecuteSqlRawAsync("SELECT pg_advisory_xact_lock(1347833137)",ct);
            var actor=ManagementService.Actor(h);await s.SetActor(actor,ct);
            var user=await users.FindByIdAsync(actor)??throw new ManagementProblem(401,"session_revoked");
            await s.Db.Entry(user).ReloadAsync(ct);CheckIdentity(await users.UpdateSecurityStampAsync(user));
            s.Audit(h,null,"logout_all_sessions",actor);await s.Db.SaveChangesAsync(ct);await transaction.CommitAsync(CancellationToken.None);
            await sign.SignOutAsync();return Results.Ok(new SessionStatus("signed_out_all_sessions"));
        }).RequireAuthorization().Contract<SessionStatus>("logout");
        var admin=app.MapGroup("/api/v1/admin").RequireAuthorization();
        admin.MapGet("/users",async(HttpContext h,ManagementService s,CancellationToken ct)=> {await s.Scope(h,null,"admin",ct);return Results.Ok((await s.Db.Users.AsNoTracking().OrderBy(u=>u.UserName).Take(100).ToArrayAsync(ct)).Select(UserView).ToArray());}).Contract<UserDto[]>("listUsers");
        admin.MapGet("/users/{userId}",async(string userId,HttpContext h,ManagementService s,CancellationToken ct)=> {await s.Scope(h,null,"admin",ct);var u=await s.Db.Users.AsNoTracking().SingleOrDefaultAsync(u=>u.Id==userId,ct)??throw new ManagementProblem(404,"user_not_found");h.Response.Headers.ETag=UserTag(u);return Results.Ok(UserView(u));}).Contract<UserDto>("getUser");
        admin.MapPost("/users",async(CreateUserRequest body,HttpContext h,ManagementService s,UserManager<OperatorUser> users,CancellationToken ct)=>await s.Mutate(h,"","admin","create_user",async token=>
        {
            if(body.Username.Length is <1 or >128||body.Password.Length>256)throw new ManagementProblem(422,"identity_policy_rejected");
            var u=new OperatorUser{UserName=body.Username,Administrator=body.Administrator};CheckIdentity(await users.CreateAsync(u,body.Password));s.Audit(h,null,"user_created",u.Id);return UserView(u);
        },ct)).Contract<UserDto>("createUser");
        admin.MapPut("/users/{userId}/access",async(string userId,UserAccessRequest body,HttpContext h,ManagementService s,UserManager<OperatorUser> users,CancellationToken ct)=>await s.Mutate(h,"","admin","user_access/"+userId,async token=>
        {
            var u=await users.FindByIdAsync(userId)??throw new ManagementProblem(404,"user_not_found");ManagementService.Match(h,UserTag(u));
            if(u.Administrator&&u.Enabled&&(!body.Administrator||!body.Enabled)&&await s.Db.Users.CountAsync(x=>x.Enabled&&x.Administrator,token)<=1)throw new ManagementProblem(409,"last_administrator");
            u.Enabled=body.Enabled;u.Administrator=body.Administrator;CheckIdentity(await users.UpdateSecurityStampAsync(u));s.Audit(h,null,"user_access_changed",u.Id);return UserView(u);
        },ct)).Contract<UserDto>("changeUserAccess");
        admin.MapGet("/users/{userId}/grants",async(string userId,HttpContext h,ManagementService s,CancellationToken ct)=> {await s.Scope(h,null,"admin",ct);return Results.Ok(await s.Db.Grants.Where(g=>g.UserId==userId).OrderBy(g=>g.ParkingId).Select(g=>new GrantDto(g.UserId,g.ParkingId,g.Configure,g.Approve,g.Operate,g.History)).Take(100).ToArrayAsync(ct));}).Contract<GrantDto[]>("listUserGrants");
        admin.MapPut("/users/{userId}/grants/{parkingId}",async(string userId,string parkingId,GrantRequest body,HttpContext h,ManagementService s,UserManager<OperatorUser> users,CancellationToken ct)=>
        {
            var pid=DomainId.Decode(parkingId);
            return await s.Mutate(h,"","admin","grant/"+userId+"/"+parkingId,async token=>
            {
                var u=await users.FindByIdAsync(userId)??throw new ManagementProblem(404,"user_not_found");ManagementService.Match(h,UserTag(u));
                await using var catalog=s.Catalog();if(!await catalog.Parkings.AnyAsync(p=>p.Id==pid,token))throw new ManagementProblem(404,"parking_not_found");
                var g=await s.Db.Grants.SingleOrDefaultAsync(g=>g.UserId==userId&&g.ParkingId==pid,token);
                if(g is null){g=new ParkingGrant{UserId=userId,ParkingId=pid};s.Db.Grants.Add(g);}
                g.Configure=body.Configure;g.Approve=body.Approve;g.Operate=body.Operate;g.History=body.History;
                CheckIdentity(await users.UpdateSecurityStampAsync(u));s.Audit(h,pid,"parking_grant_changed",userId);return new GrantDto(userId,pid,g.Configure,g.Approve,g.Operate,g.History);
            },ct);
        }).Contract<GrantDto>("setParkingGrant");
        admin.MapDelete("/users/{userId}/grants/{parkingId}",async(string userId,string parkingId,HttpContext h,ManagementService s,UserManager<OperatorUser> users,CancellationToken ct)=>
        {
            var id=DomainId.Decode(parkingId);return await s.Mutate(h,"","admin","revoke_grant/"+userId+"/"+parkingId,async token=>
            {
                var u=await users.FindByIdAsync(userId)??throw new ManagementProblem(404,"user_not_found");ManagementService.Match(h,UserTag(u));
                var grant=await s.Db.Grants.SingleOrDefaultAsync(g=>g.UserId==userId&&g.ParkingId==id,token)??throw new ManagementProblem(404,"grant_not_found");s.Db.Remove(grant);CheckIdentity(await users.UpdateSecurityStampAsync(u));s.Audit(h,id,"parking_grant_revoked",userId);return new SessionStatus("grant_revoked");
            },ct);
        }).Contract<SessionStatus>("revokeParkingGrant");
        admin.MapPost("/users/{userId}/password",async(string userId,PasswordResetRequest body,HttpContext h,ManagementService s,UserManager<OperatorUser> users,CancellationToken ct)=>await s.Mutate(h,"","admin","reset_password/"+userId,async token=>
        {
            var u=await users.FindByIdAsync(userId)??throw new ManagementProblem(404,"user_not_found");ManagementService.Match(h,UserTag(u));if(body.NewPassword.Length>256)throw new ManagementProblem(422,"identity_policy_rejected");var reset=await users.GeneratePasswordResetTokenAsync(u);CheckIdentity(await users.ResetPasswordAsync(u,reset,body.NewPassword));s.Audit(h,null,"password_reset",userId);return new SessionStatus("password_reset");
        },ct)).Contract<SessionStatus>("resetUserPassword");
        admin.MapPost("/parkings",async(CreateParkingRequest body,HttpContext h,ManagementService s,CancellationToken ct)=>await s.Mutate(h,"","admin","create_parking",async token=>
        {
            DomainId.Validate(body.Id);CheckParking(body.Name,body.TimeZone,body.Address,body.Location);if(body.Audience is not ("live" or "demonstration"))throw new ManagementProblem(422,"invalid_audience");
            await using var catalog=s.Catalog();var p=new Parking{Id=body.Id,Name=body.Name,TimeZone=body.TimeZone,Address=body.Address,Location=body.Location is {} l?new Point(l.Longitude,l.Latitude){SRID=4326}:null,Audience=body.Audience,Published=false};catalog.Add(p);await catalog.SaveChangesAsync(token);s.Audit(h,p.Id,"parking_created",p.Id);return ManagementService.ParkingView(p);
        },ct)).Contract<OperatorParking>("createParking");
        admin.MapGet("/audit",async(HttpContext h,ManagementService s,CancellationToken ct,long after=0,int limit=50)=> {await using var transaction=await s.Begin(h,null,"admin",ct);return await Audit(s,null,after,limit,ct);}).Contract<AuditPage>("globalAudit");
        var op=app.MapGroup("/api/v1/operator").RequireAuthorization();
        MapRuntime(op);
        MapConfigurationPackages(op);
        op.MapGet("/parkings",async(HttpContext h,ManagementService s,CancellationToken ct)=>
        {
            var u=await s.User(h,ct);var ids=await s.Db.Grants.Where(g=>g.UserId==u.Id).Select(g=>g.ParkingId).ToArrayAsync(ct);
            await using var tx=await s.Db.Database.BeginTransactionAsync(ct);await s.SetScope(u.Administrator?"*":"", "",ct);
            await using var catalog=s.Catalog();
            // RLS scopes each assigned read; no broad private-map query for operators.
            var result=new List<OperatorParking>();
            if(u.Administrator)result.AddRange((await catalog.Parkings.AsNoTracking().OrderBy(p=>p.Id).Take(100).ToArrayAsync(ct)).Select(ManagementService.ParkingView));
            else foreach(var id in ids.Take(100)){await s.SetScope(id,"",ct);var p=await catalog.Parkings.AsNoTracking().SingleOrDefaultAsync(p=>p.Id==id,ct);if(p is not null)result.Add(ManagementService.ParkingView(p));}
            return Results.Ok(result.ToArray());
        }).Contract<OperatorParking[]>("operatorParkings");
        op.MapGet("/parkings/{parkingId}",async(string parkingId,HttpContext h,ManagementService s,CancellationToken ct)=>
        {var id=DomainId.Decode(parkingId);await using var tx=await s.Begin(h,id,"read",ct);await using var catalog=s.Catalog();var p=await catalog.Parkings.AsNoTracking().SingleOrDefaultAsync(p=>p.Id==id,ct)??throw new ManagementProblem(404,"parking_not_found");h.Response.Headers.ETag=ManagementService.ParkingTag(p);return Results.Ok(ManagementService.ParkingView(p));}).Contract<OperatorParking>("operatorParking");
        op.MapPatch("/parkings/{parkingId}",Patch).Contract<OperatorParking>("updateParking");
        op.MapGet("/parkings/{parkingId}/cameras",async(string parkingId,HttpContext h,ManagementService s,CancellationToken ct)=>
        {var id=DomainId.Decode(parkingId);await using var tx=await s.Begin(h,id,"read",ct);await using var catalog=s.Catalog();return Results.Ok(await catalog.Set<CameraConfiguration>().Where(c=>c.ParkingId==id&&catalog.Parkings.Any(p=>p.Id==id&&p.ConfigurationRevision==c.ConfigurationRevision)).OrderBy(c=>c.CameraId).Select(c=>new CameraDto(c.ParkingId,c.CameraId,c.ConfigurationRevision,c.SourceRevision,c.SourceSha256)).ToArrayAsync(ct));}).Contract<CameraDto[]>("operatorCameras");
        op.MapGet("/parkings/{parkingId}/drafts",async(string parkingId,HttpContext h,ManagementService s,CancellationToken ct)=>
        {
            var id=DomainId.Decode(parkingId);await using var tx=await s.Begin(h,id,"read",ct);await using var catalog=s.Catalog();
            var current=await catalog.Parkings.Where(p=>p.Id==id).Select(p=>p.ConfigurationRevision).SingleOrDefaultAsync(ct);
            var rows=await s.Db.Drafts.AsNoTracking().Where(d=>d.ParkingId==id).OrderByDescending(d=>d.CreatedAt).Take(50)
                .Select(d=>new {d.Id,d.ParkingId,d.Version,d.Sha256,d.CreatedBy,d.CreatedAt,Approved=s.Db.Approvals.Any(a=>a.DraftId==d.Id),Activated=s.Db.Deployments.Any(a=>a.DraftId==d.Id),Active=s.Db.Deployments.Any(a=>a.DraftId==d.Id&&a.ConfigurationRevision==current)}).ToArrayAsync(ct);
            return Results.Ok(rows.Select(d=>new DraftSummary(d.Id,d.ParkingId,d.Version,d.Sha256,d.Active?"catalog_active":d.Activated?"superseded":d.Approved?"approved":"draft",d.CreatedBy,d.CreatedAt,$"\"draft-{d.Id:N}-{d.Version}-{d.Sha256}\"")).ToArray());
        }).Contract<DraftSummary[]>("listDrafts");
        op.MapPost("/parkings/{parkingId}/drafts/validate",async(string parkingId,DraftWrite body,HttpContext h,ManagementService s,CancellationToken ct)=>
        {var id=DomainId.Decode(parkingId);await s.Scope(h,id,"configure",ct);var v=ManagementService.Validate(body,id);return Results.Ok(new ValidationDto(true,ManagementService.DraftHash(v.Source,v.Settings),v.Map.Slots.Length,v.Map.Cameras.Length,v.Plan.Audience,["Geometry requires authenticated approval; source declarations do not qualify live observations."]));}).Contract<ValidationDto>("validateDraft");
        op.MapPost("/parkings/{parkingId}/drafts",async(string parkingId,DraftWrite body,HttpContext h,ManagementService s,CancellationToken ct)=>
        {var id=DomainId.Decode(parkingId);return await s.Mutate(h,id,"configure","create_draft",async token=>
        {await using var catalog=s.Catalog();var p=await catalog.Parkings.SingleOrDefaultAsync(p=>p.Id==id,token)??throw new ManagementProblem(404,"parking_not_found");ManagementService.Match(h,ManagementService.ParkingTag(p));var v=ManagementService.Validate(body,id);var d=new ConfigurationDraft{Id=Guid.NewGuid(),ParkingId=id,Source=v.Source,Settings=v.Settings,Sha256=ManagementService.DraftHash(v.Source,v.Settings),CreatedBy=ManagementService.Actor(h),CreatedAt=DateTime.UtcNow};s.Db.Drafts.Add(d);await s.Db.SaveChangesAsync(token);return await s.DraftView(d,token);},ct);}).Contract<DraftDto>("createDraft");
        op.MapGet("/parkings/{parkingId}/drafts/{draftId:guid}",async(string parkingId,Guid draftId,HttpContext h,ManagementService s,CancellationToken ct)=>
        {var id=DomainId.Decode(parkingId);await using var tx=await s.Begin(h,id,"read",ct);var d=await s.Db.Drafts.AsNoTracking().SingleOrDefaultAsync(d=>d.Id==draftId&&d.ParkingId==id,ct)??throw new ManagementProblem(404,"draft_not_found");h.Response.Headers.ETag=ManagementService.DraftTag(d);return Results.Ok(await s.DraftView(d,ct));}).Contract<DraftDto>("getDraft");
        op.MapPut("/parkings/{parkingId}/drafts/{draftId:guid}",async(string parkingId,Guid draftId,DraftWrite body,HttpContext h,ManagementService s,CancellationToken ct)=>
        {var id=DomainId.Decode(parkingId);return await s.Mutate(h,id,"configure","edit_draft/"+draftId,async token=>
        {var d=await s.Db.Drafts.SingleOrDefaultAsync(d=>d.Id==draftId&&d.ParkingId==id,token)??throw new ManagementProblem(404,"draft_not_found");ManagementService.Match(h,ManagementService.DraftTag(d));if(await s.Db.Approvals.AnyAsync(a=>a.DraftId==draftId,token))throw new ManagementProblem(409,"approved_draft_immutable");var v=ManagementService.Validate(body,id);await s.Runtime().Execute("DELETE FROM management.draft_packages WHERE draft_id=@p0",token,d.Id);d.Source=v.Source;d.Settings=v.Settings;d.Sha256=ManagementService.DraftHash(v.Source,v.Settings);d.Version=checked(d.Version+1);await s.Db.SaveChangesAsync(token);return await s.DraftView(d,token);},ct);}).Contract<DraftDto>("updateDraft");
        op.MapPost("/parkings/{parkingId}/drafts/{draftId:guid}/approve",async(string parkingId,Guid draftId,ApprovalRequest body,HttpContext h,ManagementService s,CancellationToken ct)=>
        {var id=DomainId.Decode(parkingId);return await s.Mutate(h,id,"approve","approve_draft/"+draftId,async token=>
        {var d=await s.Db.Drafts.SingleOrDefaultAsync(d=>d.Id==draftId&&d.ParkingId==id,token)??throw new ManagementProblem(404,"draft_not_found");ManagementService.Match(h,ManagementService.DraftTag(d));if(body.Sha256!=d.Sha256||body.Comment.Length is <1 or >2000)throw new ManagementProblem(422,"approval_binding_required");_ =ManagementService.Validate(new(Encoding.UTF8.GetString(d.Source),Encoding.UTF8.GetString(d.Settings)),id);if(await s.Db.Approvals.AnyAsync(a=>a.DraftId==draftId,token))throw new ManagementProblem(409,"draft_already_approved");var package=await ConfigurationPackages.Summary(s.Runtime(),d.Id,token);if(body.RuntimePackageSha256!=package?.Sha256)throw new ManagementProblem(422,"approval_package_binding_required");s.Db.Approvals.Add(new DraftApproval{DraftId=d.Id,Version=d.Version,Sha256=d.Sha256,RuntimePackageSha256=package?.Sha256,ActorId=ManagementService.Actor(h),At=DateTime.UtcNow,Comment=body.Comment});await s.Db.SaveChangesAsync(token);return await s.DraftView(d,token);},ct);}).Contract<DraftDto>("approveDraft");
        op.MapPost("/parkings/{parkingId}/deployments",async(string parkingId,DeploymentRequest body,HttpContext h,ManagementService s,CancellationToken ct)=>
        {var id=DomainId.Decode(parkingId);return await s.Mutate(h,id,"operate","activate_configuration",token=>s.Activate(h,id,body,token),ct);}).Contract<DeploymentDto>("activateConfiguration");
        op.MapGet("/parkings/{parkingId}/deployments",async(string parkingId,HttpContext h,ManagementService s,CancellationToken ct)=>
        {
            var id=DomainId.Decode(parkingId);await using var transaction=await s.Begin(h,id,"read",ct);
            var rows=await s.Db.Deployments.AsNoTracking().Where(d=>d.ParkingId==id).OrderByDescending(d=>d.ConfigurationRevision).Take(50).ToArrayAsync(ct);
            var result=new List<DeploymentDto>();foreach(var row in rows)result.Add(await s.DeploymentView(row,ct));
            h.Response.Headers.CacheControl="no-store";return Results.Ok(result.ToArray());
        }).Contract<DeploymentDto[]>("listConfigurationDeployments");
        op.MapGet("/parkings/{parkingId}/operations/{operationId:guid}",async(string parkingId,Guid operationId,HttpContext h,ManagementService s,CancellationToken ct)=>
        {var id=DomainId.Decode(parkingId);await using var tx=await s.Begin(h,id,"read",ct);var d=await s.Db.Deployments.AsNoTracking().SingleOrDefaultAsync(d=>d.Id==operationId&&d.ParkingId==id,ct)??throw new ManagementProblem(404,"operation_not_found");return Results.Ok(await s.DeploymentView(d,ct));}).Contract<DeploymentDto>("getConfigurationOperation");
        op.MapGet("/parkings/{parkingId}/history",async(string parkingId,HttpContext h,ManagementService s,CancellationToken ct,long after=0,int limit=50)=>
        {var id=DomainId.Decode(parkingId);await using var transaction=await s.Begin(h,id,"history",ct);return await Audit(s,id,after,limit,ct);}).Contract<AuditPage>("parkingAudit");
        op.MapPost("/parkings/{parkingId}/commands",Commands).Contract<CommandDto>("parkingCommand");
    }
    static async Task<IResult> Login(LoginRequest body,HttpContext h,ManagementService s,SignInManager<OperatorUser> sign,UserManager<OperatorUser> users,CancellationToken ct)
    {
        if(body.Username.Length is <1 or >128||body.Password.Length is <1 or >256)throw new ManagementProblem(400,"invalid_credentials_format");
        await using var tx=await s.Db.Database.BeginTransactionAsync(ct);
        await s.Db.Database.ExecuteSqlAsync($"SELECT pg_advisory_xact_lock(hashtextextended({body.Username.ToUpperInvariant()},7821))",ct);
        var u=await users.FindByNameAsync(body.Username);var result=u is null||!u.Enabled?SignInResult.Failed:await sign.CheckPasswordSignInAsync(u,body.Password,true);
        var mfaRequired=false;
        if(result.Succeeded&&u!.TwoFactorEnabled)
        {
            var code=body.TwoFactorCode;
            if(code is null){mfaRequired=true;result=SignInResult.TwoFactorRequired;}
            else if(code.Length!=6||code.Any(c=>c<'0'||c>'9')||!await users.VerifyTwoFactorTokenAsync(u,TokenOptions.DefaultAuthenticatorProvider,code))
            {CheckIdentity(await users.AccessFailedAsync(u));result=SignInResult.Failed;}
            else CheckIdentity(await users.ResetAccessFailedCountAsync(u));
        }
        if(result.Succeeded&&u!.Administrator&&h.RequestServices.GetRequiredService<IConfiguration>().GetValue<bool>("Management:RequireAdministratorMfa")&&!u.TwoFactorEnabled)result=SignInResult.Failed;
        await s.SetActor(u?.Id??"anonymous",ct);
        s.Db.Audit.Add(new AuditEntry{ActorId=u?.Id??"anonymous",Action="login",Target=u?.Id??"unknown",Outcome=result.Succeeded?"succeeded":"denied",At=DateTime.UtcNow});
        await s.Db.SaveChangesAsync(ct);await tx.CommitAsync(CancellationToken.None);
        if(!result.Succeeded)throw new ManagementProblem(401,mfaRequired?"mfa_required":"invalid_credentials");
        await sign.SignInAsync(u!,false);return Results.Ok(new UserSession(u!.Id,u.UserName!,u.Administrator?"administrator":"operator",u.TwoFactorEnabled));
    }
    static async Task<IResult> Patch(string parkingId,ParkingWrite body,HttpContext h,ManagementService s,CancellationToken ct)
    {
        var id=DomainId.Decode(parkingId);return await s.Mutate(h,id,"configure","update_parking",async token=>
        {
            CheckParking(body.Name,body.TimeZone,body.Address,body.Location);await using var catalog=s.Catalog();var p=await catalog.Parkings.SingleOrDefaultAsync(p=>p.Id==id,token)??throw new ManagementProblem(404,"parking_not_found");ManagementService.Match(h,ManagementService.ParkingTag(p));
            if(p.ConfigurationRevision is not null&&p.TimeZone!=body.TimeZone)throw new ManagementProblem(409,"timezone_requires_configuration_revision");
            if(p.ConfigurationRevision is null&&body.Published)throw new ManagementProblem(409,"active_configuration_required");
            if(p.Published&&!body.Published){var it=new IntegrationTransaction((Npgsql.NpgsqlConnection)s.Db.Database.GetDbConnection(),(Npgsql.NpgsqlTransaction)s.Db.Database.CurrentTransaction!.GetDbTransaction());await CatalogHistory.Prepare(it,[id],DateTime.UtcNow,token);}
            p.Name=body.Name;p.TimeZone=body.TimeZone;p.Address=body.Address;p.Location=body.Location is {} l?new Point(l.Longitude,l.Latitude){SRID=4326}:null;p.Published=body.Published;await catalog.SaveChangesAsync(token);return ManagementService.ParkingView(p);
        },ct);
    }
    static async Task<IResult> Audit(ManagementService s,string? parking,long after,int limit,CancellationToken ct)
    {
        if(after<0||limit is <1 or >100)throw new ManagementProblem(400,"invalid_cursor");
        var rows=await s.Db.Audit.AsNoTracking().Where(a=>a.Id>after&&(parking==null||a.ParkingId==parking)).OrderBy(a=>a.Id).Take(limit+1).Select(a=>new AuditDto(a.Id,a.ActorId,a.ParkingId,a.Action,a.Target,a.At,a.Outcome)).ToArrayAsync(ct);
        return Results.Ok(new AuditPage(rows.Take(limit).ToArray(),rows.Length>limit?rows[limit-1].Id:null));
    }
    static async Task<IResult> Commands(string parkingId,CommandRequest body,HttpContext h,ManagementService s,CancellationToken ct)
    {
        var id=DomainId.Decode(parkingId);return await s.Mutate(h,id,"operate","command",async token=>
        {
            DomainId.Validate(body.AgentId);if(!SourceMap.Digest(body.ManifestSha256))throw new ManagementProblem(422,"manifest_pin_required");
            var kind=body.Kind switch{"start"=>CommandKind.Start,"stop"=>CommandKind.Stop,"restart"=>CommandKind.Restart,_=>throw new ManagementProblem(422,"unsupported_command")};
            await using var catalog=s.Catalog();var parking=await catalog.Parkings.SingleOrDefaultAsync(p=>p.Id==id,token)??throw new ManagementProblem(404,"parking_not_found");ManagementService.Match(h,ManagementService.ParkingTag(parking));
            var it=new IntegrationTransaction((Npgsql.NpgsqlConnection)s.Db.Database.GetDbConnection(),(Npgsql.NpgsqlTransaction)s.Db.Database.CurrentTransaction!.GetDbTransaction());
            var epoch=await it.Scalar("SELECT epoch FROM engine_integration.installation WHERE singleton FOR SHARE",token) as Guid? ??throw new ManagementProblem(409,"installation_not_provisioned");
            // Match ingress ordering: enrollment/grant locks precede authority.
            if(await it.Scalar("SELECT enabled FROM engine_integration.grants WHERE agent_id=@p0 AND parking_id=@p1 FOR SHARE",token,body.AgentId,id) is not true)throw new ManagementProblem(409,"agent_not_granted");
            var deployment=await s.Db.Deployments.SingleOrDefaultAsync(d=>d.ParkingId==id&&d.ConfigurationRevision==parking.ConfigurationRevision,token);
            var managed=deployment is null?null:await ConfigurationReconcile.Row(it,deployment.Id,token);
            if(managed is not null)
            {
                if(managed.AgentId!=body.AgentId||body.ManifestSha256!=managed.Sha256)throw new ManagementProblem(409,"configuration_target_mismatch");
                if(kind!=CommandKind.Stop){await ConfigurationReconcile.Queue(it,deployment!,token);var next=(await ConfigurationReconcile.Row(it,deployment!.Id,token))!;return new CommandDto(next.CommandId,id,"pending",next.Deadline);}
                await it.Execute("UPDATE management.deployment_runtime SET desired_state='stopped' WHERE deployment_id=@p0",token,deployment!.Id);
            }
            if(kind!=CommandKind.Stop)
            {
                var pin=await it.Scalar("SELECT manifest_sha256 FROM management.runtime_bindings WHERE parking_id=@p0 AND agent_id=@p1 AND configuration_revision=@p2",token,id,body.AgentId,parking.ConfigurationRevision);
                if(pin as string!=body.ManifestSha256)throw new ManagementProblem(409,"runtime_binding_required");
                var policy=await it.Scalar("SELECT policy::text FROM engine_integration.grants WHERE agent_id=@p0 AND parking_id=@p1",token,body.AgentId,id) as string;
                try{await IntegrationStore.ValidatePolicy(it,IntegrationPolicy.Read(Encoding.UTF8.GetBytes(policy!)),token);}catch(Grpc.Core.RpcException){throw new ManagementProblem(409,"runtime_binding_stale");}
            }
            var a=await IntegrationStore.Lock(it,id,token)??throw new ManagementProblem(409,"authority_missing");
            if(a.AgentId.Length>0&&a.AgentId!=body.AgentId)throw new ManagementProblem(409,"agent_authority_mismatch");
            if(kind is CommandKind.Stop or CommandKind.Restart&&a.Status!="fenced")await IntegrationStore.FenceTarget(it,a,"operator_command",DateTime.UtcNow,token);
            var generation=kind==CommandKind.Start&&a.Status=="fenced"?checked(a.Generation+1):a.Generation;
            if(generation>ulong.MaxValue)throw new ManagementProblem(409,"generation_exhausted");
            // Remote execution selects a pre-provisioned immutable manifest only.
            // Never send opaque request bytes, URLs, paths or executable content.
            var command=new Command{CommandId=Guid.NewGuid().ToString("N"),ParkingId=id,InstallationEpoch=epoch.ToString(),FencingGeneration=(ulong)generation,DesiredRevision=body.ManifestSha256,Kind=kind,DeadlineUtc=ConfigurationReconcile.Deadline(DateTime.UtcNow,30).ToString("O")};
            if(managed is not null)command.Configuration=new ConfigurationTarget{DeploymentId=deployment!.Id.ToString("D"),PackageSha256=ByteString.CopyFrom(Convert.FromHexString(managed.Sha256)),ConfigurationRevision=(uint)deployment.ConfigurationRevision};
            await it.Execute("INSERT INTO engine_integration.control_commands(command_id,agent_id,parking_id,command_wire,deadline) VALUES(@p0,@p1,@p2,@p3,@p4)",token,command.CommandId,body.AgentId,id,command.ToByteArray(),DateTime.Parse(command.DeadlineUtc).ToUniversalTime());
            return new CommandDto(command.CommandId,id,"pending",DateTime.Parse(command.DeadlineUtc).ToUniversalTime());
        },ct);
    }
}
