using System.Text;
using Google.Protobuf;
using Microsoft.EntityFrameworkCore;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.EngineIntegration;
using ParkVision.Integration.V1;
namespace ParkVision.Api.Modules.Management;

public static class ConfigurationPackages
{
    public const int Limit=16*1024*1024;
    public static ConfigurationPackage Build(ConfigurationDraft draft,RuntimePackageRequest request)
    {
        var validated=ManagementService.Validate(new(Encoding.UTF8.GetString(draft.Source),Encoding.UTF8.GetString(draft.Settings)),draft.ParkingId);
        var map=validated.Map;
        DomainId.Validate(request.AgentId);
        if(!SourceMap.Digest(request.SourceProfileSha256)||request.Cameras.Length!=map.Cameras.Length||request.Cameras.Any(c=>c is null)||request.Slots.Any(s=>s is null)||request.Cameras.Select(c=>c.CameraId).Distinct(StringComparer.Ordinal).Count()!=request.Cameras.Length)throw new ManagementProblem(422,"invalid_configuration_package");
        var package=new ConfigurationPackage{SchemaVersion=1,SourceProfileSha256=ByteString.CopyFrom(Convert.FromHexString(request.SourceProfileSha256)),Map=new Pin{Id=map.Id,Revision=(ulong)map.Revision,Sha256=ByteString.CopyFrom(Convert.FromHexString(WireJson.Hash(draft.Source)))},MapUtf8=ByteString.CopyFrom(draft.Source),Mode=request.Mode};
        package.SourceClass=request.SourceClass switch{"live"=>SourceClass.Live,"demonstration"=>SourceClass.Demonstration,"replay"=>SourceClass.Replay,"test"=>SourceClass.Test,"historical"=>SourceClass.Historical,_=>throw new ManagementProblem(422,"invalid_source_class")};
        if(request.SourceClass=="live"&&validated.Plan.Audience!="live")throw new ManagementProblem(422,"configuration_audience_mismatch");
        var expectedClass=request.Mode=="rtsp"&&request.Cameras.All(c=>c.TrustMode=="qualified")?"live":request.Cameras.Any(c=>c.TrustMode=="demonstration")?"demonstration":"replay";
        if(request.SourceClass!=expectedClass)throw new ManagementProblem(422,"configuration_source_class");
        foreach(var c in request.Cameras)
        {
            var pin=map.Cameras.SingleOrDefault(x=>x.CameraId==c.CameraId)??throw new ManagementProblem(422,"configuration_camera_scope");
            var bytes=Encoding.UTF8.GetBytes(c.ConfigurationUtf8);using var json=WireJson.Parse(bytes,8*1024*1024);
            if(WireJson.Hash(bytes)!=pin.ConfigurationSha256||c.ConfigurationKind is not("approved" or "labelme")||c.TrustMode is not("qualified" or "demonstration")||c.TrustMode=="qualified"&&c.ConfigurationKind!="approved")throw new ManagementProblem(422,"configuration_artifact_pin");
            if(c.ConfigurationKind=="approved")
            {
                var root=json.RootElement;
                if(root.GetProperty("schema_version").GetInt32()!=1||root.GetProperty("revision").GetInt32()!=pin.ConfigurationRevision||root.GetProperty("parking").GetProperty("id").GetString()!=draft.ParkingId||!root.GetProperty("cameras").EnumerateArray().Any(x=>x.GetProperty("id").GetString()==c.CameraId))throw new ManagementProblem(422,"configuration_artifact_scope");
            }
            package.Cameras.Add(new ConfigurationCamera{Camera=new CameraKey{ParkingId=draft.ParkingId,CameraId=c.CameraId},Configuration=new Pin{Id=c.CameraId,Revision=(ulong)pin.ConfigurationRevision,Sha256=ByteString.CopyFrom(Convert.FromHexString(pin.ConfigurationSha256))},ConfigurationKind=c.ConfigurationKind,TrustMode=c.TrustMode,ConfigurationUtf8=ByteString.CopyFrom(bytes)});
        }
        foreach(var slot in request.Slots)package.Authorities.Add(new SlotAuthority{SlotId=slot.SlotId,CameraId=slot.AuthorityCameraId??""});
        try{_ = IntegrationPolicy.Read(WireJson.Bytes(Policy(package,draft.ParkingId,1)));}catch(InvalidDataException){throw new ManagementProblem(422,"invalid_runtime_policy");}
        var slots=package.Authorities.Select(s=>s.SlotId).Order(StringComparer.Ordinal);
        if(!slots.SequenceEqual(map.Slots.Select(s=>s.Id).Order(StringComparer.Ordinal)))throw new ManagementProblem(422,"configuration_slot_set");
        foreach(var s in package.Authorities.Where(s=>s.CameraId!=""))if(!map.Cameras.Any(c=>c.CameraId==s.CameraId&&c.Projections.Any(p=>p.SlotId==s.SlotId)))throw new ManagementProblem(422,"configuration_authority_projection");
        if(package.CalculateSize()>Limit)throw new ManagementProblem(413,"configuration_package_too_large");
        return package;
    }
    public static IntegrationPolicy Policy(ConfigurationPackage p,string parking,int revision)=>new(parking,p.Map.Id,checked((int)p.Map.Revision),Convert.ToHexStringLower(p.Map.Sha256.Span),revision,p.Mode,p.SourceClass.ToString().ToLowerInvariant(),p.Cameras.Select(c=>new CameraGrant(c.Camera.CameraId,c.TrustMode,checked((int)c.Configuration.Revision),Convert.ToHexStringLower(c.Configuration.Sha256.Span))).ToArray(),p.Authorities.Select(s=>new SlotGrant(s.SlotId,s.CameraId==""?null:s.CameraId)).ToArray());
    public static async Task<RuntimePackageSummary?> Summary(IntegrationTransaction tx,Guid draft,CancellationToken ct)
    {
        await using var cmd=tx.Command("SELECT agent_id,sha256,profile_sha256,octet_length(wire) FROM management.draft_packages WHERE draft_id=@p0",draft);await using var r=await cmd.ExecuteReaderAsync(ct);
        return await r.ReadAsync(ct)?new(r.GetString(0),r.GetString(1),r.GetString(2),r.GetInt32(3)):null;
    }
}
