using System.Security.Cryptography;
using System.Security.Cryptography.X509Certificates;
using System.Text.Json;
using Google.Protobuf;
using Npgsql;
using ParkVision.Api.Contracts;
using ParkVision.Integration.V1;

namespace ParkVision.Api.Modules.EngineIntegration;

// Offline administrative commands run in the same application, with a separate owner connection.
// No public enrollment or implicit operator approval endpoint.
public static class IntegrationAdministration
{
    public static async Task Run(IConfiguration config, string action, CancellationToken ct)
    {
        var cs = config.GetConnectionString("IntegrationAdmin") ?? throw new InvalidOperationException("Set ConnectionStrings__IntegrationAdmin for administrative commands only.");
        await using var connection = new NpgsqlConnection(cs); await connection.OpenAsync(ct);
        await using var raw = await connection.BeginTransactionAsync(ct); await using var tx = new IntegrationTransaction(connection, raw);
        await tx.Execute("SET LOCAL synchronous_commit=on; SET LOCAL lock_timeout='10s'", ct);
        if (action == "rotate-installation")
        {
            var epoch = Guid.ParseExact(config["epoch"] ?? throw new InvalidDataException("--epoch required, provisioned outside DB backup"), "D");
            var previous=await tx.Scalar("SELECT epoch FROM engine_integration.installation FOR UPDATE",ct);
            if(epoch==Guid.Empty||Equals(previous,epoch))throw new InvalidDataException("installation_epoch_must_be_new_nonempty_uuid");
            await RevokeAll(tx, "installation_rotated", ct);
            await tx.Execute("INSERT INTO engine_integration.installation(singleton,epoch,instance) VALUES(true,@p0,NULL) ON CONFLICT(singleton) DO UPDATE SET epoch=EXCLUDED.epoch,instance=NULL,started_at=clock_timestamp()", ct, epoch);
        }
        else
        {
            var epoch = await tx.Scalar("SELECT epoch FROM engine_integration.installation WHERE singleton FOR SHARE", ct) as Guid? ?? throw new InvalidOperationException("Provision installation_epoch first.");
            var agent = config["agent"] ?? throw new InvalidDataException("--agent required"); DomainId.Validate(agent);
            // Same lock order as ingress. Administrative enrollment mutation waits for existing publications.
            await tx.Execute("SELECT agent_id FROM engine_integration.enrollments WHERE agent_id=@p0 ORDER BY certificate_sha256 FOR UPDATE", ct, agent);
            if (action == "enroll")
            {
                var cert = X509CertificateLoader.LoadCertificateFromFile(config["certificate"] ?? throw new InvalidDataException("--certificate required"));
                if (DateTime.UtcNow >= cert.NotAfter.ToUniversalTime()) throw new InvalidDataException("expired_certificate");
                var fingerprint=Convert.ToHexStringLower(SHA256.HashData(cert.RawData));
                var enrolled=await tx.Scalar("SELECT agent_id FROM engine_integration.enrollments WHERE certificate_sha256=@p0",ct,fingerprint) as string;
                if(enrolled is not null&&enrolled!=agent)throw new InvalidDataException("certificate_already_bound_to_another_agent");
                var policy = IntegrationPolicy.Read(await File.ReadAllBytesAsync(config["policy"] ?? throw new InvalidDataException("--policy required"), ct));
                await LockParking(tx, policy.ParkingId, ct);
                var existing = await IntegrationStore.Lock(tx, policy.ParkingId, ct);
                if (existing?.AgentId == agent) await RevokeParking(tx, policy.ParkingId, "enrollment_changed", ct);
                await tx.Execute("""
                    INSERT INTO engine_integration.enrollments(certificate_sha256,agent_id,certificate_not_after)
                     VALUES(@p0,@p1,@p2) ON CONFLICT(certificate_sha256) DO UPDATE SET enabled=true,certificate_not_after=EXCLUDED.certificate_not_after
                     WHERE engine_integration.enrollments.agent_id=EXCLUDED.agent_id;
                    INSERT INTO engine_integration.grants(agent_id,parking_id,policy) VALUES(@p1,@p3,@p4::jsonb)
                     ON CONFLICT(agent_id,parking_id) DO UPDATE SET policy=EXCLUDED.policy,enabled=true
                    """, ct, Convert.ToHexStringLower(SHA256.HashData(cert.RawData)), agent, cert.NotAfter.ToUniversalTime(), policy.ParkingId, JsonSerializer.Serialize(policy, IntegrationJson.Options));
            }
            else if (action == "compact-identities")
            {
                // A retired authority cannot pass Publish's target check even
                // after its inbox identity is removed. Public checkpoint proves
                // outbox consumption; run-reuse fences remain permanently.
                var removed=await tx.Execute("""
                    WITH batch AS(SELECT i.ctid FROM engine_integration.inbox i
                     JOIN engine_integration.authority a USING(parking_id)
                     JOIN engine_integration.availability_streams s USING(parking_id)
                     WHERE i.agent_id=@p0 AND i.commit_sequence<=s.outbox_checkpoint
                      AND (a.status='fenced' OR i.epoch<>a.epoch OR i.generation<>a.generation OR i.run_id<>a.run_id)
                     ORDER BY i.parking_id,i.commit_sequence LIMIT 1000)
                    DELETE FROM engine_integration.inbox i USING batch b WHERE i.ctid=b.ctid
                    """,ct,agent);
                // Keep withdrawal fingerprints/receipts indefinitely, including
                // conflict detection for globally scoped request IDs. Only the
                // redundant request wire is compacted, never on a time heuristic.
                await tx.Execute("UPDATE engine_integration.withdrawals SET request_wire=NULL WHERE agent_id=@p0 AND request_wire IS NOT NULL",ct,agent);
                Console.WriteLine($"Retired inbox rows: {removed}. Withdrawal identities and receipts retained.");
            }
            else if (action == "revoke-certificate")
            {
                var cert=X509CertificateLoader.LoadCertificateFromFile(config["certificate"]??throw new InvalidDataException("--certificate required"));
                var fingerprint=Convert.ToHexStringLower(SHA256.HashData(cert.RawData));
                if(await tx.Scalar("SELECT agent_id FROM engine_integration.enrollments WHERE certificate_sha256=@p0",ct,fingerprint) as string != agent)throw new InvalidDataException("certificate_agent_mismatch");
                await tx.Execute("UPDATE engine_integration.enrollments SET enabled=false WHERE certificate_sha256=@p0",ct,fingerprint);
                var ids=new List<string>();
                await using(var cmd=tx.Command("SELECT parking_id FROM engine_integration.authority WHERE agent_id=@p0 ORDER BY parking_id FOR UPDATE",agent))
                await using(var r=await cmd.ExecuteReaderAsync(ct))while(await r.ReadAsync(ct))ids.Add(r.GetString(0));
                foreach(var id in ids)await RevokeParking(tx,id,"certificate_revoked",ct);
            }
            else if (action == "revoke")
            {
                await tx.Execute("SELECT parking_id FROM engine_integration.authority WHERE agent_id=@p0 ORDER BY parking_id FOR UPDATE", ct, agent);
                var parkings = new List<string>();
                await using (var cmd = tx.Command("SELECT parking_id FROM engine_integration.authority WHERE agent_id=@p0", agent))
                await using (var r = await cmd.ExecuteReaderAsync(ct)) while (await r.ReadAsync(ct)) parkings.Add(r.GetString(0));
                foreach (var parking in parkings) await RevokeParking(tx, parking, "agent_revoked", ct);
                await tx.Execute("UPDATE engine_integration.enrollments SET enabled=false WHERE agent_id=@p0; UPDATE engine_integration.grants SET enabled=false WHERE agent_id=@p0", ct, agent);
            }
            else if (action == "transfer")
            {
                var parking = config["parking"] ?? throw new InvalidDataException("--parking required"); await LockParking(tx, parking, ct);
                if (await tx.Scalar("SELECT enabled FROM engine_integration.grants WHERE agent_id=@p0 AND parking_id=@p1 FOR SHARE", ct, agent, parking) is not true) throw new InvalidDataException("target_agent_not_granted");
                await RevokeParking(tx, parking, "authority_transfer", ct);
                // Explicit transfer revokes other agents' parking grants. The next open creates a fresh generation.
                await tx.Execute("UPDATE engine_integration.grants SET enabled=false WHERE parking_id=@p0 AND agent_id<>@p1", ct, parking, agent);
            }
            else if (action == "command")
            {
                var parking = config["parking"] ?? throw new InvalidDataException("--parking required"); var a = await IntegrationStore.Lock(tx, parking, ct) ?? throw new InvalidDataException("authority_missing");
                var kind = config["kind"] switch { "start" => CommandKind.Start, "stop" => CommandKind.Stop, "restart" => CommandKind.Restart, _ => throw new InvalidDataException("unsupported_command") };
                var revision = config["manifest-sha256"] ?? ""; if (!SourceMap.Digest(revision)) throw new InvalidDataException("immutable_manifest_sha256_required");
                var deadline = DateTime.UtcNow.AddSeconds(30);
                var generation = kind == CommandKind.Start && a.Status == "fenced" ? checked(a.Generation + 1) : a.Generation;
                if (generation > ulong.MaxValue) throw new InvalidDataException("generation_exhausted");
                var command = new Command { CommandId = Guid.NewGuid().ToString("N"), ParkingId = parking, InstallationEpoch = epoch.ToString(), FencingGeneration = (ulong)generation, DesiredRevision = revision, Kind = kind, DeadlineUtc = deadline.ToString("O") };
                await tx.Execute("INSERT INTO engine_integration.control_commands(command_id,agent_id,parking_id,command_wire,deadline) VALUES(@p0,@p1,@p2,@p3,@p4)", ct, command.CommandId, agent, parking, command.ToByteArray(), deadline);
                Console.WriteLine(command.CommandId);
            }
            else throw new InvalidDataException("Unknown integration administrative action.");
        }
        await tx.Commit(); Console.WriteLine("Administrative transaction committed.");
    }
    static Task<int> LockParking(IntegrationTransaction tx, string parking, CancellationToken ct) => tx.Execute("SELECT parking_id FROM engine_integration.authority WHERE parking_id=@p0 FOR UPDATE", ct, parking);
    public static async Task RevokeAll(IntegrationTransaction tx, string reason, CancellationToken ct)
    {
        var parkings = new List<string>();
        await using (var cmd = tx.Command("SELECT parking_id FROM engine_integration.authority WHERE status<>'fenced' ORDER BY parking_id FOR UPDATE"))
        await using (var r = await cmd.ExecuteReaderAsync(ct)) while (await r.ReadAsync(ct)) parkings.Add(r.GetString(0));
        foreach (var parking in parkings) await RevokeParking(tx, parking, reason, ct);
    }
    public static async Task RevokeParking(IntegrationTransaction tx, string parking, string reason, CancellationToken ct)
    {
        var a = await IntegrationStore.Lock(tx, parking, ct); if (a is null || a.Status == "fenced") return;
        var wall = DateTime.UtcNow;
        await IntegrationStore.FenceTarget(tx,a,reason,new DateTime(wall.Ticks/10*10,DateTimeKind.Utc),ct);
    }
}
