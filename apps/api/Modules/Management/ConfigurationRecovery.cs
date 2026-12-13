using System.Text.Json;
using ParkVision.Api.Modules.EngineIntegration;
namespace ParkVision.Api.Modules.Management;
// Reconcile only an already observed desired-running unit lost to restart/fencing.
// Explicit failures/expiry remain visible until an operator retries; no endless retry.
public sealed class ConfigurationRecovery(IntegrationDatabase database,ILogger<ConfigurationRecovery> logger):BackgroundService
{
    protected override async Task ExecuteAsync(CancellationToken ct)
    {
        using var timer=new PeriodicTimer(TimeSpan.FromSeconds(2));
        while(await timer.WaitForNextTickAsync(ct))
        {
            try
            {
                await using var tx=await database.Begin(ct);
                // Same global serialization as all operator configuration/grant writes.
                if(await tx.Scalar("SELECT pg_try_advisory_xact_lock(1347833137)",ct) is not true)continue;
                await tx.Execute("SELECT set_config('parkvision.parking','*',true)",ct);
                await ConfigurationReconcile.Expire(tx,ct);
                var candidates=new List<ConfigurationDeployment>();
                await using(var cmd=tx.Command("""
                    SELECT d."Id",d."DraftId",d."ParkingId",d."ConfigurationRevision",d."ActorId",d."At"
                    FROM management."Deployments" d JOIN management.deployment_runtime r ON r.deployment_id=d."Id"
                    JOIN public.parkings p ON p."Id"=d."ParkingId" AND p."ConfigurationRevision"=d."ConfigurationRevision" AND p."Published"
                    JOIN engine_integration.authority a ON a.parking_id=r.parking_id
                    JOIN engine_integration.grants g ON g.parking_id=r.parking_id AND g.agent_id=r.agent_id AND g.enabled
                    WHERE r.status='active' AND r.desired_state='running' AND a.status='fenced' ORDER BY r.parking_id LIMIT 4
                    """))
                await using(var r=await cmd.ExecuteReaderAsync(ct))while(await r.ReadAsync(ct))candidates.Add(new(){Id=r.GetGuid(0),DraftId=r.GetGuid(1),ParkingId=r.GetString(2),ConfigurationRevision=r.GetInt32(3),ActorId=r.GetString(4),At=r.GetDateTime(5)});
                foreach(var d in candidates)await ConfigurationReconcile.Queue(tx,d,ct,recovery:true);
                await tx.Commit();
            }
            catch(Exception e) when(!ct.IsCancellationRequested){logger.LogWarning("Configuration reconcile recovery unavailable: {Code}",e is ManagementProblem p?p.Code:e.GetType().Name);}
        }
    }
}
