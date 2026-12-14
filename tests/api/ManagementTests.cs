using Microsoft.Extensions.Configuration;
using System.Text;
using ParkVision.Api.Modules.Management;
using ParkVision.Api.Modules.Catalog;
using ParkVision.Api.Contracts;
using Xunit;
namespace ParkVision.Api.Tests;

public sealed class ManagementTests
{
    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void SessionProjectionExposesAuthoritativeMfaFlagWithoutSecrets(bool enabled)
    {
        var session=new UserSession("user-id","test-user","operator",enabled);
        using var json=System.Text.Json.JsonDocument.Parse(WireJson.Bytes(session));
        Assert.Equal(enabled,json.RootElement.GetProperty("mfa_enabled").GetBoolean());
        Assert.Equal(new[]{"mfa_enabled","role","user_id","username"},json.RootElement.EnumerateObject().Select(p=>p.Name).OrderBy(n=>n).ToArray());
    }

    [Theory]
    [InlineData(1,30)]
    [InlineData(9,30)]
    [InlineData(1,180)]
    [InlineData(9,180)]
    public void LocallyCreatedCommandDeadlinesRoundTripTheStrictWireParser(int extraTicks,int seconds)
    {
        var now=new DateTime(2026,12,13,12,0,0,DateTimeKind.Utc).AddTicks(extraTicks);
        Assert.Throws<InvalidDataException>(()=>ParkVision.Api.Modules.EngineIntegration.PublicationValidator.Time(now.AddSeconds(seconds).ToString("O")));
        var deadline=ConfigurationReconcile.Deadline(now,seconds);
        Assert.Equal(deadline,ParkVision.Api.Modules.EngineIntegration.PublicationValidator.Time(deadline.ToString("O")));
        Assert.True(deadline<=now.AddSeconds(seconds));Assert.InRange(now.AddSeconds(seconds).Ticks-deadline.Ticks,0,9);
    }
    static (string Parking,byte[] Source,byte[] Settings) Fixture()
    {
        var root=Path.Combine(AppContext.BaseDirectory,"fixtures");
        var map=SourceMap.Read(File.ReadAllBytes(Path.Combine(root,"synthetic.spatialmap.json")));
        var pid=map.Parkings[0].Id;var areas=map.Areas.Where(a=>a.ParkingId==pid).ToArray();var ids=areas.Select(a=>a.Id).ToHashSet();var frames=areas.Select(a=>a.FrameId).ToHashSet();
        var one=map with{Parkings=map.Parkings.Take(1).ToArray(),Areas=areas,Slots=map.Slots.Where(s=>s.ParkingId==pid).ToArray(),Cameras=map.Cameras.Where(c=>c.ParkingId==pid).ToArray(),Features=map.Features.Where(f=>ids.Contains(f.AreaId)).ToArray(),Frames=map.Frames.Where(f=>frames.Contains(f.Id)).ToArray()};
        return(pid,WireJson.Bytes(one),WireJson.Bytes(new ImportPlan(1,"demonstration","synthetic_fixture",[new(pid,"Etc/UTC",null,null,true)],[],[])));
    }
    [Fact]
    public void DraftHashBindsExactSourceAndSettingsSeparately()
    {
        var a=ManagementService.DraftHash("ab"u8.ToArray(),"c"u8.ToArray());var b=ManagementService.DraftHash("a"u8.ToArray(),"bc"u8.ToArray());Assert.NotEqual(a,b);
        Assert.NotEqual(a,ManagementService.DraftHash("ab "u8.ToArray(),"c"u8.ToArray()));
    }
    [Fact]
    public void ValidationPreservesDetectedDeclarationsAndRequiresOneParking()
    {
        var f=Fixture();var body=new DraftWrite(Encoding.UTF8.GetString(f.Source),Encoding.UTF8.GetString(f.Settings));
        var result=ManagementService.Validate(body,f.Parking);Assert.Equal(f.Source,result.Source);Assert.Equal(f.Settings,result.Settings);
        Assert.Equal(422,Assert.Throws<ManagementProblem>(()=>ManagementService.Validate(body,"foreign")).Status);
    }
    [Fact]
    public void LiveSettingsNeedAuthenticatedWorkflowAndNeverQualifyEngine()
    {
        var f=Fixture();var plan=new ImportPlan(1,"live","operator_reviewed",[new(f.Parking,"Etc/UTC",null,null,true)],[],[]);
        Assert.Throws<InvalidDataException>(()=>MapImporter.Validate(f.Source,WireJson.Bytes(plan)));
        var result=MapImporter.Validate(f.Source,WireJson.Bytes(plan),true);Assert.Equal("live",result.Plan.Audience);
        Assert.DoesNotContain("approved_by",Encoding.UTF8.GetString(result.Map.Cameras.Length==0?f.Source:WireJson.Bytes(result.Map.Cameras)));
    }
    [Fact]
    public void LocationAndPublicationParticipateInParkingPrecondition()
    {
        var p=new Parking{Id="p",Name="p",TimeZone="UTC"};var a=ManagementService.ParkingTag(p);p.Location=new NetTopologySuite.Geometries.Point(17,51){SRID=4326};Assert.NotEqual(a,ManagementService.ParkingTag(p));
        a=ManagementService.ParkingTag(p);p.Published=true;Assert.NotEqual(a,ManagementService.ParkingTag(p));
    }
    [Fact]
    public void CredentialCommitmentsUseExternalKeyAndSurviveRestart()
    {
        var root=Path.Combine(Path.GetTempPath(),"pv-commitment-"+Guid.NewGuid().ToString("N"));
        try
        {
            var config=new Microsoft.Extensions.Configuration.ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string,string?>{["Catalog:DataProtectionPath"]=root}).Build();
            var provider=new Microsoft.AspNetCore.DataProtection.EphemeralDataProtectionProvider();
            var first=new RequestCommitment(config,provider);var body="{\"new_password\":\"Synthetic-Test42!\"}"u8.ToArray();
            var stored=first.Compute("actor","","reset_password/user",body);Assert.StartsWith("hmac-v2:",stored);Assert.NotEqual(WireJson.Hash(body),stored);
            var restarted=new RequestCommitment(config,provider);Assert.True(restarted.Matches(stored,"actor","","reset_password/user",body));
            Assert.False(restarted.Matches(stored,"different","","reset_password/user",body));
            Assert.False(restarted.Matches(stored,"actor","","reset_password/other",body));
            Assert.False(restarted.Matches(stored,"actor","","reset_password/user",[..body,(byte)' ']));
            Assert.False(restarted.Matches(WireJson.Hash(body),"actor","","reset_password/user",body));
        }
        finally {Directory.Delete(root,true);}
    }
    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void NullPackageCollectionItemsProduceValidationProblem(bool nullCamera)
    {
        var f=Fixture();var map=SourceMap.Read(f.Source);
        var cameras=map.Cameras.Select(c=>new RuntimeCameraArtifact(c.CameraId,"approved","demonstration","{}")).ToArray();
        var slots=map.Slots.Select(s=>new ParkVision.Api.Modules.EngineIntegration.SlotGrant(s.Id,null)).ToArray();
        if(nullCamera)cameras[0]=null!;else slots[0]=null!;
        var error=Assert.Throws<ManagementProblem>(()=>ConfigurationPackages.Build(new(){ParkingId=f.Parking,Source=f.Source,Settings=f.Settings},new("agent",new string('a',64),"offline","demonstration",cameras,slots)));
        Assert.Equal(422,error.Status);Assert.Equal("invalid_configuration_package",error.Code);
    }
}
