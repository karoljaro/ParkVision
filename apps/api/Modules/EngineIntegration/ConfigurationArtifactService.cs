using ParkVision.Integration.V1;
using Google.Protobuf;
using Grpc.Core;
namespace ParkVision.Api.Modules.EngineIntegration;
public sealed partial class IntegrationService
{
    public async Task<ConfigurationArtifactChunk> GetConfigurationArtifact(Incoming<ConfigurationArtifactRequest> incoming,ServerCallContext context)
    {
        var ct=context.CancellationToken;var request=incoming.Verified;
        if(!Guid.TryParseExact(request.DeploymentId,"D",out var id)||request.PackageSha256.Length!=32||request.Offset>=Management.ConfigurationPackages.Limit)throw StrictWire.Error(StatusCode.InvalidArgument,"configuration_artifact_request");
        await using var tx=await db.Begin(ct);var agent=await store.Authenticate(tx,Certificate(context),null,ct);
        await using var cmd=tx.Command("""
            SELECT r.sha256,octet_length(r.wire),substring(r.wire FROM @p4 FOR 32768)
            FROM management.deployment_runtime r JOIN management."Deployments" d ON d."Id"=r.deployment_id
            JOIN public.parkings p ON p."Id"=r.parking_id AND p."ConfigurationRevision"=d."ConfigurationRevision"
            JOIN engine_integration.grants g ON g.parking_id=r.parking_id AND g.agent_id=r.agent_id AND g.enabled
            JOIN engine_integration.installation i ON i.singleton AND i.epoch=r.epoch
            WHERE r.deployment_id=@p0 AND r.agent_id=@p1 AND r.sha256=@p2 AND r.status='reconciling' AND r.desired_state='running' AND r.deadline>@p3
            """,id,agent,Convert.ToHexStringLower(request.PackageSha256.Span),clock.Now,checked((int)request.Offset+1));
        await using var r=await cmd.ExecuteReaderAsync(ct);
        if(!await r.ReadAsync(ct))throw StrictWire.Error(StatusCode.PermissionDenied,"configuration_artifact_not_granted");
        var total=r.GetInt32(1);if(request.Offset>=total||total>Management.ConfigurationPackages.Limit)throw StrictWire.Error(StatusCode.InvalidArgument,"configuration_artifact_offset");
        return new(){PackageSha256=request.PackageSha256,Offset=request.Offset,TotalBytes=(uint)total,Data=ByteString.CopyFrom((byte[])r[2])};
    }
}
