using System.Data;
using System.Globalization;
using System.Security.Cryptography;
using System.Text.Json;
using Microsoft.AspNetCore.DataProtection;
using Npgsql;
using ParkVision.Api.Contracts;
using ParkVision.Api.Modules.Catalog;
using ParkVision.Api.Modules.EngineIntegration;

namespace ParkVision.Api.Modules.Availability;

// A separate bounded pool keeps public readers/projector off the ingest/safety pools.
// This boundary alone can access private evidence; only explicit public DTOs leave it.
public sealed class AvailabilityStore : IAsyncDisposable
{
    readonly NpgsqlDataSource source;
    readonly IServiceProvider services;
    readonly CatalogOptions options;
    readonly IDataProtector protector;
    readonly bool enabled;
    readonly Guid streamEpoch=Guid.NewGuid();
    public AvailabilityStore(IConfiguration c, IServiceProvider services, CatalogOptions options, IDataProtectionProvider protection)
    {
        this.services=services; this.options=options; enabled=c.GetValue<bool>("Integration:Enabled");
        protector=protection.CreateProtector("ParkVision.AvailabilityCursor.v1",options.Audience);
        var b=new NpgsqlConnectionStringBuilder(c.GetConnectionString(enabled?"Integration":"Catalog")) {MaxPoolSize=4,Timeout=2,CommandTimeout=3,IncludeErrorDetail=false};
        source=NpgsqlDataSource.Create(b.ConnectionString);
    }
    public DateTime Now=>enabled?services.GetRequiredService<IntegrationClock>().Now:DateTime.UtcNow;
    public bool Enabled=>enabled;
    public async Task<bool> Visible(string parking,CancellationToken ct)
    {
        await using var connection=await source.OpenConnectionAsync(ct);
        await using var command=new NpgsqlCommand("SELECT EXISTS(SELECT 1 FROM public.parkings WHERE \"Id\"=@parking AND \"Published\" AND \"Audience\"=@audience)",connection);
        command.Parameters.AddWithValue("parking",parking);command.Parameters.AddWithValue("audience",options.Audience);
        return (bool)(await command.ExecuteScalarAsync(ct))!;
    }
    public string Cursor(string parking,Guid epoch,long sequence)=>protector.Protect(JsonSerializer.Serialize(new AvailabilityCursor(parking,options.Audience,epoch.ToString(),sequence,1),WireJson.Options));
    public AvailabilityCursor Decode(string cursor,string parking)
    {
        try
        {
            if(cursor.Length>4096)throw new FormatException();
            var value=JsonSerializer.Deserialize<AvailabilityCursor>(protector.Unprotect(cursor),WireJson.Options)!;
            if(value.ParkingId!=parking||value.Audience!=options.Audience||value.ProjectionVersion!=1||value.Sequence<0||!Guid.TryParse(value.Epoch,out _))throw new FormatException();
            return value;
        }
        catch(Exception e) when(e is CryptographicException or JsonException or FormatException or ArgumentException) {throw new InvalidDataException("Invalid availability cursor.");}
    }
    public async Task<AvailabilityRead?> Read(string parking,CancellationToken ct)
    {
        for(int attempt=0;;attempt++)
        {
            try{return await ReadOnce(parking,ct);}
            catch(PostgresException e) when(e.SqlState=="40001"&&attempt<3){await Task.Delay(10,ct);}
        }
    }
    async Task<AvailabilityRead?> ReadOnce(string parking,CancellationToken ct)
    {
        await using var connection=await source.OpenConnectionAsync(ct);
        await using var transaction=await connection.BeginTransactionAsync(IsolationLevel.RepeatableRead,ct);
        await using var tx=new IntegrationTransaction(connection,transaction);
        await tx.Execute("SET LOCAL statement_timeout='2s'; SET LOCAL lock_timeout='1s'",ct);
        // Visibility is checked before creating or reading any stream metadata.
        var p=await tx.Json<PublicParking>("SELECT row_to_json(p)::text FROM (SELECT \"MapId\" map_id,\"MapRevision\" map_revision,\"ConfigurationRevision\" configuration_revision FROM public.parkings WHERE \"Id\"=@p0 AND \"Published\" AND \"Audience\"=@p1) p",ct,parking,options.Audience);
        if(p is null)return null;
        Guid epoch=streamEpoch;long sequence=0,floor=0,checkpoint=0;string signature="";
        if(enabled)
        {
            var runtime=services.GetRequiredService<IntegrationRuntime>();await runtime.Check(tx,ct);epoch=streamEpoch;
            await tx.Execute("INSERT INTO engine_integration.availability_streams(parking_id,epoch) VALUES(@p0,@p1) ON CONFLICT DO NOTHING",ct,parking,epoch);
            await using(var cmd=tx.Command("SELECT epoch,sequence,floor,outbox_checkpoint,signature FROM engine_integration.availability_streams WHERE parking_id=@p0 FOR UPDATE",parking))
            await using(var r=await cmd.ExecuteReaderAsync(ct))
            {await r.ReadAsync(ct);if(r.GetGuid(0)==epoch){sequence=r.GetInt64(1);floor=r.GetInt64(2);checkpoint=r.GetInt64(3);signature=r.GetString(4);}}
            if(sequence==0)await tx.Execute("DELETE FROM engine_integration.availability_changes WHERE parking_id=@p0; UPDATE engine_integration.availability_streams SET epoch=@p1,sequence=0,floor=0,outbox_checkpoint=0,signature='' WHERE parking_id=@p0",ct,parking,epoch);
        }
        var members=new List<Member>();
        await using(var cmd=tx.Command("""
            SELECT m."SlotId",m."AreaId",a."LevelId",a."SectorId" FROM public.slot_memberships m
             LEFT JOIN public.areas a ON a."ParkingId"=m."ParkingId" AND a."ConfigurationRevision"=m."ConfigurationRevision" AND a."Id"=m."AreaId"
             WHERE m."ParkingId"=@p0 AND m."ConfigurationRevision"=@p1 ORDER BY m."SlotId" COLLATE "C" LIMIT 10001
            """,parking,p.ConfigurationRevision))
        await using(var r=await cmd.ExecuteReaderAsync(ct))while(await r.ReadAsync(ct))members.Add(new(r.GetString(0),r.IsDBNull(1)?null:r.GetString(1),r.IsDBNull(2)?null:r.GetString(2),r.IsDBNull(3)?null:r.GetString(3)));
        if(members.Count>10000)throw new InvalidDataException("Availability slot limit.");
        SlotEvidence[] evidence=[];DateTime? effective=null,authorityUntil=null;string safety="unavailable";bool live=false;string domain="";
        long highWater=checkpoint;
        if(enabled)
        {
            // authority.history_sequence is durable across detail/outbox cleanup. Its
            // value and current evidence are read in this SAME MVCC snapshot.
            highWater=(long?)await tx.Scalar("SELECT history_sequence FROM engine_integration.authority WHERE parking_id=@p0",ct,parking)??0;
            var runtime=services.GetRequiredService<IntegrationRuntime>();
            await using var cmd=tx.Command("""
                SELECT c.rows::text,c.effective_at,c.context::text,LEAST(a.lease_until,a.source_until),
                 c.context->>'source_class',c.context->>'clock_domain'
                 FROM engine_integration.current_state c JOIN engine_integration.authority a USING(parking_id)
                 JOIN engine_integration.grants g ON g.agent_id=a.agent_id AND g.parking_id=a.parking_id AND g.enabled
                 WHERE c.parking_id=@p0 AND a.status IN ('active','stopping') AND a.epoch=@p1 AND a.instance=@p2
                  AND c.generation=a.generation AND c.run_id=a.run_id AND c.context->>'session_id'=a.session_id
                  AND c.context->>'installation_epoch'=@p3 AND c.context->>'backend_instance'=@p4
                  AND c.context->'policy'=g.policy AND a.policy=g.policy
                  AND g.policy->>'map_id'=@p5 AND (g.policy->>'map_revision')::int=@p6 AND (g.policy->>'configuration_revision')::int=@p7
                """,parking,runtime.Epoch,runtime.Instance,runtime.Epoch.ToString(),runtime.Instance.ToString(),p.MapId,p.MapRevision,p.ConfigurationRevision);
            await using var r=await cmd.ExecuteReaderAsync(ct);
            if(await r.ReadAsync(ct))
            {
                evidence=JsonSerializer.Deserialize<SlotEvidence[]>(r.GetString(0),IntegrationJson.Options)!;effective=r.GetDateTime(1);
                safety=WireJson.Hash(System.Text.Encoding.UTF8.GetBytes(r.GetString(2)));authorityUntil=r.GetDateTime(3);live=r.GetString(4)=="live"&&options.Audience=="live";domain=r.GetString(5);
            }
        }
        // A partial restore of an authority row cannot rewind a previously
        // consumed durable public checkpoint. Restore repair remains offline.
        highWater=Math.Max(highWater,checkpoint);
        var now=Now;
        if(live)
        {
            try{if(services.GetRequiredService<IntegrationClock>().Uncertainty()>250)live=false;}
            catch(Grpc.Core.RpcException){live=false;}
        }
        var active=authorityUntil is {} until&&now<until;
        var bySlot=evidence.ToDictionary(s=>s.SlotId,StringComparer.Ordinal);
        var slots=members.Select(m=>
        {
            bySlot.TryGetValue(m.Id,out var s);
            var deadline=s?.Deadline is {} d&&authorityUntil is {} a?(DateTime?)IntegrationStore.Min(d,a):null;
            bool positive=active&&live&&s?.State is "free" or "occupied";
            bool expired=positive&&deadline is {} end&&now>=end;
            positive=positive&&deadline is not null&&!expired;
            AvailabilityEstimate? estimate=null;
            // controlled replay dates are not host UTC. It may be examined offline,
            // but never gets a freshly minted public duration in this host domain.
            if(active&&options.Audience=="demonstration"&&domain=="host_utc"&&s?.EstimateState is {} es&&s.EstimateDeadline is {} ed&&now<ed)
                estimate=new(es,s.EstimateStatus!,"demonstration",IntegrationStore.Min(ed,authorityUntil!.Value),0);
            return new AvailabilitySlot(parking,m.Id,m.Area,m.Level,m.Sector,positive?s!.State:expired?"stale":"unknown",positive,effective,positive?deadline:null,0,positive?null:expired?"source_expired":active?"no_qualified_evidence":"source_unavailable",estimate);
        }).ToArray();
        var map=p.MapId is null?null:new MapRef(p.MapId,p.MapRevision!.Value);
        var snapshot=new AvailabilitySnapshot(1,parking,options.Audience,map,p.ConfigurationRevision,map is null?null:CatalogEndpoints.MapUrl(parking,map.Id,map.Revision),new(epoch.ToString(),sequence.ToString(CultureInfo.InvariantCulture),""),now,"unavailable",new(slots.Length,active?evidence.Count(s=>s.CameraId is not null):0,0),new(0,0,slots.Length,0),[],[],slots);
        snapshot=AvailabilityProjection.At(snapshot,now);
        // No reusable remaining TTL or response-time stamp in the durable replay.
        var canonical=snapshot with{Stream=new("","",""),ServerTime=default,Slots=snapshot.Slots.Select(s=>s with{RemainingTtlMs=0,Estimate=s.Estimate is {} e?e with{RemainingTtlMs=0}:null}).ToArray()};
        var nextSignature=WireJson.Hash(WireJson.Bytes(canonical));
        if(enabled&&(highWater!=checkpoint||signature!=nextSignature))
        {
            sequence=checked(sequence+1);
            snapshot=snapshot with{Stream=new(epoch.ToString(),sequence.ToString(CultureInfo.InvariantCulture),Cursor(parking,epoch,sequence))};
            var stored=WireJson.Bytes(snapshot with{Slots=canonical.Slots});
            if(stored.Length>8*1024*1024)throw new InvalidDataException("Availability snapshot limit.");
            await tx.Execute("""
                INSERT INTO engine_integration.availability_changes(parking_id,epoch,sequence,payload,safety_key) VALUES(@p0,@p1,@p2,@p3,@p4);
                UPDATE engine_integration.availability_streams SET sequence=@p2,outbox_checkpoint=@p5,signature=@p6,updated_at=clock_timestamp() WHERE parking_id=@p0
                """,ct,parking,epoch,sequence,stored,safety,highWater,nextSignature);
        }
        if(enabled)
        {
            // Cleanup is per parking, contiguous and atomic with the resume floor.
            // 15min OR 1024 rows OR 32MiB. A cursor at floor can resume at floor+1.
            var cutoff=(long?)await tx.Scalar("""
                SELECT max(sequence) FROM (
                 SELECT sequence,recorded_at,row_number() OVER(ORDER BY sequence DESC) n,
                  sum(octet_length(payload)) OVER(ORDER BY sequence DESC) bytes
                 FROM engine_integration.availability_changes WHERE parking_id=@p0) x
                 WHERE n>1024 OR bytes>33554432 OR recorded_at<clock_timestamp()-interval '15 minutes'
                """,ct,parking);
            if(cutoff is {} cut)
            {
                floor=Math.Max(floor,Math.Min(cut,sequence-1));
                await tx.Execute("DELETE FROM engine_integration.availability_changes WHERE parking_id=@p0 AND sequence<=@p1; UPDATE engine_integration.availability_streams SET floor=@p1 WHERE parking_id=@p0",ct,parking,floor);
            }
            // Public consumer checkpoint authorizes source outbox cleanup. History
            // consumes facts, not outbox. Preserve correction source context in facts.
            // Bound each pass; a slow SSE client does not own retention or DB locks.
            await tx.Execute("""
                WITH batch AS MATERIALIZED(SELECT parking_id,sequence,payload->'context' context,
                 encode(sha256(convert_to((payload->'context')::text,'UTF8')),'hex') hash
                 FROM engine_integration.outbox WHERE parking_id=@p0 AND sequence<=@p1 ORDER BY sequence LIMIT 128),
                contexts AS(INSERT INTO engine_integration.outbox_contexts SELECT DISTINCT hash,context FROM batch ON CONFLICT DO NOTHING RETURNING context_hash),
                identities AS(INSERT INTO engine_integration.outbox_context_index SELECT parking_id,sequence,hash FROM batch ON CONFLICT DO NOTHING RETURNING sequence)
                DELETE FROM engine_integration.outbox o USING batch b WHERE o.parking_id=b.parking_id AND o.sequence=b.sequence
                """,ct,parking,highWater);
        }
        snapshot=snapshot with{Stream=new(epoch.ToString(),sequence.ToString(CultureInfo.InvariantCulture),Cursor(parking,epoch,sequence))};
        await tx.Commit();
        return new(snapshot,safety,floor);
    }
    public async Task<(AvailabilitySnapshot Snapshot,string Safety)?> Replay(string parking,string epoch,long sequence,CancellationToken ct)
    {
        await using var c=await source.OpenConnectionAsync(ct);
        await using var cmd=new NpgsqlCommand("SELECT payload,safety_key FROM engine_integration.availability_changes WHERE parking_id=@p AND epoch=@e AND sequence=@s",c);
        cmd.Parameters.AddWithValue("p",parking);cmd.Parameters.AddWithValue("e",Guid.Parse(epoch));cmd.Parameters.AddWithValue("s",sequence);
        await using var r=await cmd.ExecuteReaderAsync(ct);if(!await r.ReadAsync(ct))return null;
        return(JsonSerializer.Deserialize<AvailabilitySnapshot>((byte[])r[0],WireJson.Options)!,r.GetString(1));
    }
    public async Task<string[]> Parkings(CancellationToken ct)
    {
        await using var c=await source.OpenConnectionAsync(ct);await using var cmd=new NpgsqlCommand("SELECT \"Id\" FROM public.parkings ORDER BY \"Id\" COLLATE \"C\"",c);
        var ids=new List<string>();await using var r=await cmd.ExecuteReaderAsync(ct);while(await r.ReadAsync(ct))ids.Add(r.GetString(0));return ids.ToArray();
    }
    public ValueTask DisposeAsync()=>source.DisposeAsync();
    sealed record PublicParking(string? MapId,int? MapRevision,int? ConfigurationRevision);
    sealed record Member(string Id,string? Area,string? Level,string? Sector);
}
