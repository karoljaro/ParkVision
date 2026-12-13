using System.Security.Claims;
using System.Text;
using System.Text.Json;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Storage;
using Npgsql;
using ParkVision.Api.Contracts;
using ParkVision.Api.Infrastructure;
using ParkVision.Api.Modules.Catalog;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Api.Modules.OccupancyHistory;
namespace ParkVision.Api.Modules.Management;

public sealed class ManagementService(ManagementDb db,RequestCommitment commitment)
{
    public ManagementDb Db => db;
    public static string Actor(HttpContext h) => h.User.FindFirstValue(ClaimTypes.NameIdentifier) ?? throw new ManagementProblem(401,"authentication_required");
    public async Task<OperatorUser> User(HttpContext h, CancellationToken ct)
    {
        var id=Actor(h);
        var user=await db.Users.AsNoTracking().SingleOrDefaultAsync(u=>u.Id==id&&u.Enabled,ct) ?? throw new ManagementProblem(401,"session_revoked");
        var stamp=h.User.FindFirstValue(new Microsoft.AspNetCore.Identity.ClaimsIdentityOptions().SecurityStampClaimType);
        if(stamp is null||stamp!=user.SecurityStamp)throw new ManagementProblem(401,"session_revoked");
        return user;
    }
    public async Task<OperatorUser> Scope(HttpContext h,string? parking,string permission,CancellationToken ct)
    {
        var user=await User(h,ct);
        if(user.Administrator)return user;
        if(parking is null)throw new ManagementProblem(403,"administrator_required");
        var grant=await db.Grants.AsNoTracking().SingleOrDefaultAsync(g=>g.UserId==user.Id&&g.ParkingId==parking,ct) ?? throw new ManagementProblem(404,"parking_not_found");
        if(permission switch { "read"=>true,"configure"=>grant.Configure,"approve"=>grant.Approve,"operate"=>grant.Operate,"history"=>grant.History,_=>false })return user;
        throw new ManagementProblem(403,"permission_denied");
    }
    public async Task<IDbContextTransaction> Begin(HttpContext h,string? parking,string permission,CancellationToken ct,bool write=false,string? map=null)
    {
        var tx=await db.Database.BeginTransactionAsync(ct);
        try
        {
            await db.Database.ExecuteSqlRawAsync("SET LOCAL synchronous_commit=on; SET LOCAL lock_timeout='5s'; SET LOCAL statement_timeout='15s'",ct);
            // Same order as the legacy catalog writer. Serializes grant revocation,
            // approval, activation and idempotency without relying on process locks.
            if(write)await db.Database.ExecuteSqlRawAsync("SELECT pg_advisory_xact_lock(1347833137)",ct);
            var user=await Scope(h,parking,permission,ct);
            await SetActor(user.Id,ct);
            await SetScope(user.Administrator?"*":parking??"",map??"",ct);
            return tx;
        }
        catch { await tx.DisposeAsync();throw; }
    }
    public Task<int> SetActor(string actor,CancellationToken ct)=>db.Database.ExecuteSqlAsync($"SELECT set_config('parkvision.actor',{actor},true)",ct);
    public async Task SetScope(string parking,string map,CancellationToken ct)
    {
        await db.Database.ExecuteSqlAsync($"SELECT set_config('parkvision.parking', {parking}, true), set_config('parkvision.map', {map}, true)",ct);
    }
    public IntegrationTransaction Runtime()=>new((NpgsqlConnection)db.Database.GetDbConnection(),(NpgsqlTransaction)db.Database.CurrentTransaction!.GetDbTransaction());
    public CatalogDb Catalog()
    {
        var catalog=new CatalogDb(new DbContextOptionsBuilder<CatalogDb>().UseNpgsql(db.Database.GetDbConnection(),n=>n.UseNetTopologySuite()).Options);
        catalog.Database.UseTransaction(db.Database.CurrentTransaction!.GetDbTransaction());
        return catalog;
    }
    public void Audit(HttpContext h,string? parking,string action,string target,string outcome="succeeded") => db.Audit.Add(new AuditEntry{ActorId=Actor(h),ParkingId=parking,Action=action,Target=target,Outcome=outcome,At=DateTime.UtcNow});
    public static void Match(HttpContext h,string etag)
    {
        var match=h.Request.Headers.IfMatch.ToString();
        if(string.IsNullOrEmpty(match))throw new ManagementProblem(428,"precondition_required");
        if(match!=etag)throw new ManagementProblem(412,"precondition_failed");
    }
    public static string ParkingTag(Parking p)=>'"'+WireJson.Hash(WireJson.Bytes(new {p.Id,p.Name,p.TimeZone,p.Address,Longitude=p.Location?.X,Latitude=p.Location?.Y,p.Published,p.Audience,p.MapId,p.MapRevision,p.ConfigurationRevision}))+'"';
    public static string DraftTag(ConfigurationDraft d)=>$"\"draft-{d.Id:N}-{d.Version}-{d.Sha256}\"";
    public static string DraftHash(byte[] source,byte[] settings)=>WireJson.Hash(WireJson.Bytes(new{source_sha256=WireJson.Hash(source),settings_sha256=WireJson.Hash(settings)}));
    public static OperatorParking ParkingView(Parking p)=>new(p.Id,p.Name,p.TimeZone,p.Address,p.Location is null?null:new Location(p.Location.X,p.Location.Y),p.Published,p.Audience,p.MapId is null?null:new MapRef(p.MapId,p.MapRevision!.Value),p.ConfigurationRevision,ParkingTag(p));
    public async Task<DraftDto> DraftView(ConfigurationDraft d,CancellationToken ct)
    {
        var a=await db.Approvals.AsNoTracking().SingleOrDefaultAsync(x=>x.DraftId==d.Id,ct);
        var deployment=await db.Deployments.AsNoTracking().SingleOrDefaultAsync(x=>x.DraftId==d.Id,ct);
        await using var catalog=Catalog();
        var activeRevision=await catalog.Parkings.Where(p=>p.Id==d.ParkingId).Select(p=>p.ConfigurationRevision).SingleAsync(ct);
        var state=deployment is not null?(await DeploymentView(deployment,ct)).Status:a is null?"draft":"approved";
        return new(d.Id,d.ParkingId,d.Version,d.Sha256,state,Encoding.UTF8.GetString(d.Source),Encoding.UTF8.GetString(d.Settings),d.CreatedBy,d.CreatedAt,a is null?null:new(a.ActorId,a.At,a.Comment,a.Sha256,a.Version,a.RuntimePackageSha256),DraftTag(d),await ConfigurationPackages.Summary(Runtime(),d.Id,ct));
    }
    public static (byte[] Source,byte[] Settings,SourceMap Map,ImportPlan Plan) Validate(DraftWrite request,string parking)
    {
        if(request.SourceUtf8 is null||request.SettingsUtf8 is null)throw new ManagementProblem(400,"invalid_request");
        var source=Encoding.UTF8.GetBytes(request.SourceUtf8);var settings=Encoding.UTF8.GetBytes(request.SettingsUtf8);
        try
        {
            var (map,plan)=MapImporter.Validate(source,settings,true);
            if(map.Parkings.Length!=1||map.Parkings[0].Id!=parking)throw new ManagementProblem(422,"single_parking_scope_required");
            return(source,settings,map,plan);
        }
        catch(Exception e) when(e is InvalidDataException or JsonException or KeyNotFoundException or InvalidOperationException or NullReferenceException) {throw new ManagementProblem(422,"invalid_configuration");}
    }
    public async Task<IResult> Mutate(HttpContext h,string parking,string permission,string operation,Func<CancellationToken,Task<object>> action,CancellationToken ct)
    {
        var key=h.Request.Headers["Idempotency-Key"].ToString();
        if(key.Length is <1 or >128||key.Any(c=>c<33||c>126))throw new ManagementProblem(428,"idempotency_key_required");
        await using var tx=await Begin(h,parking.Length==0?null:parking,permission,ct,true);
        await db.Database.ExecuteSqlRawAsync("DELETE FROM management.\"Receipts\" WHERE ctid IN (SELECT ctid FROM management.\"Receipts\" WHERE \"At\"<clock_timestamp()-interval '24 hours' LIMIT 1000)",ct);
        var actor=Actor(h);var body=(byte[]?)h.Items["management.body_bytes"]??[];var hash=commitment.Compute(actor,parking,operation,body);
        var receipt=await db.Receipts.SingleOrDefaultAsync(x=>x.ActorId==actor&&x.ParkingId==parking&&x.Operation==operation&&x.Key==key,ct);
        if(receipt is not null&&receipt.At<=DateTime.UtcNow.AddHours(-24)){db.Remove(receipt);await db.SaveChangesAsync(ct);receipt=null;}
        if(receipt is not null)
        {
            if(!commitment.Matches(receipt.Fingerprint,actor,parking,operation,body))throw new ManagementProblem(409,"idempotency_conflict");
            return Results.Content(receipt.Response,"application/json");
        }
        var value=await action(ct);var response=JsonSerializer.Serialize(value,WireJson.Options);
        db.Receipts.Add(new MutationReceipt{ActorId=actor,ParkingId=parking,Operation=operation,Key=key,Fingerprint=hash,Response=response,At=DateTime.UtcNow});
        Audit(h,parking.Length==0?null:parking,operation,operation);
        await db.SaveChangesAsync(ct);await tx.CommitAsync(CancellationToken.None);
        return Results.Content(response,"application/json");
    }
    public Task<DeploymentDto> DeploymentView(ConfigurationDeployment d,CancellationToken ct)=>ConfigurationReconcile.View(Runtime(),d,ct);
    public async Task<object> Activate(HttpContext h,string parking,DeploymentRequest request,CancellationToken ct)
    {
        var draft=await db.Drafts.SingleOrDefaultAsync(d=>d.Id==request.DraftId&&d.ParkingId==parking,ct)??throw new ManagementProblem(404,"draft_not_found");
        var approval=await db.Approvals.SingleOrDefaultAsync(a=>a.DraftId==draft.Id,ct);
        if(approval is null||approval.Version!=draft.Version||approval.Sha256!=draft.Sha256||request.Sha256!=draft.Sha256)throw new ManagementProblem(409,"approved_configuration_required");
        if(await db.Deployments.AnyAsync(d=>d.DraftId==draft.Id,ct))throw new ManagementProblem(409,"draft_already_activated");
        var parsed=Validate(new(Encoding.UTF8.GetString(draft.Source),Encoding.UTF8.GetString(draft.Settings)),parking);
        await SetScope((await User(h,ct)).Administrator?"*":parking,parsed.Map.Id,ct);
        await using var catalog=Catalog();
        var p=await catalog.Parkings.SingleOrDefaultAsync(p=>p.Id==parking,ct)??throw new ManagementProblem(404,"parking_not_found");
        Match(h,ParkingTag(p));
        await Runtime().Execute("SELECT agent_id FROM engine_integration.enrollments WHERE agent_id IN(SELECT agent_id FROM engine_integration.grants WHERE parking_id=@p0 UNION SELECT agent_id FROM management.draft_packages WHERE draft_id=@p1) ORDER BY certificate_sha256 FOR SHARE; SELECT parking_id FROM engine_integration.grants WHERE parking_id=@p0 ORDER BY agent_id FOR UPDATE",ct,parking,draft.Id);
        if(p.Audience!=parsed.Plan.Audience)throw new ManagementProblem(409,"configuration_audience_mismatch");
        try
        {
            if(await MapImporter.Import(catalog,draft.Source,draft.Settings,ct,true)!="imported")throw new ManagementProblem(409,"map_revision_already_exists");
        }
        catch(InvalidDataException){throw new ManagementProblem(409,"immutable_configuration_conflict");}
        var deployment=new ConfigurationDeployment{Id=Guid.NewGuid(),DraftId=draft.Id,ParkingId=parking,ConfigurationRevision=p.ConfigurationRevision!.Value,ActorId=Actor(h),At=DateTime.UtcNow};
        db.Deployments.Add(deployment);
        await db.SaveChangesAsync(ct);
        if(approval.RuntimePackageSha256 is not null)await ConfigurationReconcile.Queue(Runtime(),deployment,ct);
        return await DeploymentView(deployment,ct);
    }
}
