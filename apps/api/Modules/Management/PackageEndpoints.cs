using Google.Protobuf;
using Microsoft.EntityFrameworkCore;
using ParkVision.Api.Contracts;
namespace ParkVision.Api.Modules.Management;
public static partial class ManagementEndpoints
{
    static void MapConfigurationPackages(RouteGroupBuilder op)
    {
        op.MapGet("/parkings/{parkingId}/drafts/{draftId:guid}/runtime-package",async(string parkingId,Guid draftId,HttpContext h,ManagementService s,CancellationToken ct)=>
        {
            var id=DomainId.Decode(parkingId);await using var transaction=await s.Begin(h,id,"read",ct);
            if(!await s.Db.Drafts.AnyAsync(d=>d.Id==draftId&&d.ParkingId==id,ct))throw new ManagementProblem(404,"draft_not_found");
            var summary=await ConfigurationPackages.Summary(s.Runtime(),draftId,ct)??throw new ManagementProblem(404,"runtime_package_not_found");
            var raw=await s.Runtime().Scalar("SELECT wire FROM management.draft_packages WHERE draft_id=@p0",ct,draftId) as byte[];
            var p=ParkVision.Integration.V1.ConfigurationPackage.Parser.ParseFrom(raw!);
            return Results.Ok(new RuntimePackageDetails(summary,new(summary.AgentId,summary.SourceProfileSha256,p.Mode,p.SourceClass.ToString().ToLowerInvariant(),p.Cameras.Select(c=>new RuntimeCameraArtifact(c.Camera.CameraId,c.ConfigurationKind,c.TrustMode,c.ConfigurationUtf8.ToStringUtf8())).ToArray(),p.Authorities.Select(a=>new ParkVision.Api.Modules.EngineIntegration.SlotGrant(a.SlotId,a.CameraId==""?null:a.CameraId)).ToArray())));
        }).Contract<RuntimePackageDetails>("getRuntimePackage");
        op.MapPut("/parkings/{parkingId}/drafts/{draftId:guid}/runtime-package",async(string parkingId,Guid draftId,RuntimePackageRequest body,HttpContext h,ManagementService s,CancellationToken ct)=>
        {
            var id=DomainId.Decode(parkingId);return await s.Mutate(h,id,"configure","prepare_runtime/"+draftId,async token=>
            {
                var d=await s.Db.Drafts.SingleOrDefaultAsync(d=>d.Id==draftId&&d.ParkingId==id,token)??throw new ManagementProblem(404,"draft_not_found");ManagementService.Match(h,ManagementService.DraftTag(d));
                if(await s.Db.Approvals.AnyAsync(a=>a.DraftId==d.Id,token))throw new ManagementProblem(409,"approved_draft_immutable");
                ParkVision.Integration.V1.ConfigurationPackage package;
                try{package=ConfigurationPackages.Build(d,body);}catch(Exception e) when(e is System.Text.Json.JsonException or InvalidDataException or KeyNotFoundException or InvalidOperationException or FormatException or OverflowException){throw new ManagementProblem(422,"invalid_configuration_package");}
                var wire=package.ToByteArray();var sha=WireJson.Hash(wire);
                await s.Runtime().Execute("INSERT INTO management.draft_packages(draft_id,parking_id,agent_id,sha256,profile_sha256,wire) VALUES(@p0,@p1,@p2,@p3,@p4,@p5) ON CONFLICT(draft_id) DO UPDATE SET agent_id=EXCLUDED.agent_id,sha256=EXCLUDED.sha256,profile_sha256=EXCLUDED.profile_sha256,wire=EXCLUDED.wire",token,d.Id,id,body.AgentId,sha,body.SourceProfileSha256,wire);
                d.Version=checked(d.Version+1);await s.Db.SaveChangesAsync(token);return await s.DraftView(d,token);
            },ct);
        }).Contract<DraftDto>("prepareRuntimePackage");
        op.MapPost("/parkings/{parkingId}/deployments/{deploymentId:guid}/reconcile",async(string parkingId,Guid deploymentId,HttpContext h,ManagementService s,CancellationToken ct)=>
        {
            var id=DomainId.Decode(parkingId);return await s.Mutate(h,id,"operate","reconcile/"+deploymentId,async token=>
            {
                var d=await s.Db.Deployments.SingleOrDefaultAsync(d=>d.Id==deploymentId&&d.ParkingId==id,token)??throw new ManagementProblem(404,"operation_not_found");
                await using var catalog=s.Catalog();var parking=await catalog.Parkings.SingleAsync(p=>p.Id==id,token);ManagementService.Match(h,ManagementService.ParkingTag(parking));
                if(parking.ConfigurationRevision!=d.ConfigurationRevision)throw new ManagementProblem(409,"deployment_superseded");
                await ConfigurationReconcile.Queue(s.Runtime(),d,token);return await s.DeploymentView(d,token);
            },ct);
        }).Contract<DeploymentDto>("reconcileConfiguration");
    }
}
