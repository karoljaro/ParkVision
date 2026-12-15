using System.Text.Json;
using Google.Protobuf;
using Microsoft.EntityFrameworkCore;
using Microsoft.EntityFrameworkCore.Storage;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Integration.V1;
namespace ParkVision.Api.Modules.Management;

public static partial class ManagementEndpoints
{
    static IntegrationTransaction Runtime(ManagementService s)=>new((Npgsql.NpgsqlConnection)s.Db.Database.GetDbConnection(),(Npgsql.NpgsqlTransaction)s.Db.Database.CurrentTransaction!.GetDbTransaction());
    static void MapRuntime(RouteGroupBuilder op)
    {
        MapViews(op);
        op.MapGet("/parkings/{parkingId}/occupancy-history",ParkingHistory.Read).Contract<ParkingReport>("parkingHistory");
        op.MapGet("/parkings/{parkingId}/permissions",async(string parkingId,HttpContext h,ManagementService s,CancellationToken ct)=>
        {
            var id=DomainId.Decode(parkingId);var u=await s.Scope(h,id,"read",ct);
            var g=await s.Db.Grants.AsNoTracking().SingleOrDefaultAsync(g=>g.UserId==u.Id&&g.ParkingId==id,ct);
            return Results.Ok(new GrantDto(u.Id,id,u.Administrator||g!.Configure,u.Administrator||g!.Approve,u.Administrator||g!.Operate,u.Administrator||g!.History));
        }).Contract<GrantDto>("parkingPermissions");
        op.MapPut("/parkings/{parkingId}/runtime-binding",async(string parkingId,RuntimeBindingRequest body,HttpContext h,ManagementService s,CancellationToken ct)=>
        {
            var id=DomainId.Decode(parkingId);return await s.Mutate(h,id,"operate","bind_runtime",async token=>
            {
                await s.Scope(h,id,"approve",token);
                DomainId.Validate(body.AgentId);if(!SourceMap.Digest(body.ManifestSha256)||body.Policy.ParkingId!=id)throw new ManagementProblem(422,"runtime_binding_scope");
                IntegrationPolicy policy;try{policy=IntegrationPolicy.Read(WireJson.Bytes(body.Policy));}catch(InvalidDataException){throw new ManagementProblem(422,"invalid_runtime_policy");}
                await s.SetScope((await s.User(h,token)).Administrator?"*":id,policy.MapId,token);
                await using var catalog=s.Catalog();var parking=await catalog.Parkings.SingleOrDefaultAsync(p=>p.Id==id,token)??throw new ManagementProblem(404,"parking_not_found");ManagementService.Match(h,ManagementService.ParkingTag(parking));
                var tx=Runtime(s);
                if(await tx.Scalar("SELECT EXISTS(SELECT FROM management.deployment_runtime r JOIN management.\"Deployments\" d ON d.\"Id\"=r.deployment_id WHERE d.\"ParkingId\"=@p0 AND d.\"ConfigurationRevision\"=@p1)",token,id,parking.ConfigurationRevision) is true)throw new ManagementProblem(409,"managed_deployment_requires_package");
                if(await tx.Scalar("SELECT epoch FROM engine_integration.installation WHERE singleton FOR SHARE",token) is not Guid)throw new ManagementProblem(409,"installation_not_provisioned");
                if(await tx.Scalar("SELECT EXISTS(SELECT FROM engine_integration.enrollments WHERE agent_id=@p0 AND enabled AND certificate_not_after>clock_timestamp())",token,body.AgentId) is not true)throw new ManagementProblem(409,"agent_not_enrolled");
                await tx.Execute("SELECT parking_id FROM engine_integration.grants WHERE parking_id=@p0 ORDER BY agent_id FOR UPDATE",token,id);
                var authority=await IntegrationStore.Lock(tx,id,token);
                try{await IntegrationStore.ValidatePolicy(tx,policy,token);}catch(Grpc.Core.RpcException){throw new ManagementProblem(422,"runtime_policy_pin_mismatch");}
                if(authority is not null&&authority.Status!="fenced")await IntegrationStore.FenceTarget(tx,authority,"runtime_binding_changed",DateTime.UtcNow,token);
                var json=JsonSerializer.Serialize(policy,IntegrationJson.Options);var policyHash=WireJson.Hash(System.Text.Encoding.UTF8.GetBytes(json));var at=DateTime.UtcNow;
                await tx.Execute("""
                    UPDATE engine_integration.grants SET enabled=false WHERE parking_id=@p0 AND agent_id<>@p1;
                    INSERT INTO engine_integration.grants(agent_id,parking_id,policy) VALUES(@p1,@p0,@p2::jsonb) ON CONFLICT(agent_id,parking_id) DO UPDATE SET policy=EXCLUDED.policy,enabled=true;
                    INSERT INTO management.runtime_bindings(parking_id,agent_id,manifest_sha256,policy_sha256,configuration_revision,actor_id,at) VALUES(@p0,@p1,@p3,@p4,@p7,@p5,@p6)
                      ON CONFLICT(parking_id) DO UPDATE SET agent_id=EXCLUDED.agent_id,manifest_sha256=EXCLUDED.manifest_sha256,policy_sha256=EXCLUDED.policy_sha256,configuration_revision=EXCLUDED.configuration_revision,actor_id=EXCLUDED.actor_id,at=EXCLUDED.at
                    """,token,id,body.AgentId,json,body.ManifestSha256,policyHash,ManagementService.Actor(h),at,policy.ConfigurationRevision);
                s.Audit(h,id,"runtime_policy_approved",policyHash);
                return new RuntimeBindingDto(id,body.AgentId,body.ManifestSha256,policyHash,policy.ConfigurationRevision,ManagementService.Actor(h),at);
            },ct);
        }).Contract<RuntimeBindingDto>("bindParkingRuntime");
        op.MapGet("/parkings/{parkingId}/runtime-binding",async(string parkingId,HttpContext h,ManagementService s,CancellationToken ct)=>
        {
            var id=DomainId.Decode(parkingId);await using var transaction=await s.Begin(h,id,"read",ct);var tx=Runtime(s);
            var row=await tx.Json<RuntimeBindingDto>("SELECT row_to_json(b)::text FROM (SELECT parking_id,agent_id,manifest_sha256,policy_sha256,configuration_revision,actor_id,at FROM management.runtime_bindings WHERE parking_id=@p0) b",ct,id);
            return row is null?Results.Problem(statusCode:404,title:"runtime_binding_not_found"):Results.Ok(row);
        }).Contract<RuntimeBindingDto>("getParkingRuntimeBinding");
        op.MapGet("/parkings/{parkingId}/commands/{commandId}",async(string parkingId,string commandId,HttpContext h,ManagementService s,CancellationToken ct)=>
        {
            var id=DomainId.Decode(parkingId);if(commandId.Length is <1 or >160)throw new ManagementProblem(400,"invalid_command_id");
            await using var transaction=await s.Begin(h,id,"operate",ct);var tx=Runtime(s);
            await using var cmd=tx.Command("SELECT command_wire,result_wire,deadline FROM engine_integration.control_commands WHERE command_id=@p0 AND parking_id=@p1",commandId,id);await using var r=await cmd.ExecuteReaderAsync(ct);
            if(!await r.ReadAsync(ct))throw new ManagementProblem(404,"command_not_found");
            var status=r.IsDBNull(1)?r.GetDateTime(2)<=DateTime.UtcNow?"expired":"pending":CommandResult.Parser.ParseFrom((byte[])r[1]).Status.ToLowerInvariant();
            return Results.Ok(new CommandDto(commandId,id,status,r.GetDateTime(2)));
        }).Contract<CommandDto>("getParkingCommand");
    }
}
