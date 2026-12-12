"""Destructive fault tests for an explicitly disposable PostgreSQL database.

Run with the accepted Agent's pinned Python environment. No in-memory backend or DB.
Private test config, PKI, state and results must be outside the repository.
"""
import argparse
import asyncio
import copy
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import subprocess
import time
import uuid

import grpc
from parkvision_agent import integration_pb2 as p
from parkvision_agent import integration_pb2_grpc as rpc

ap = argparse.ArgumentParser(description=__doc__)
ap.add_argument("--work", type=Path, required=True)
ap.add_argument("--disposable-database", required=True)
ap.add_argument("--container", required=True)
args = ap.parse_args()
W = args.work
config = json.loads((W / "agent-config.json").read_bytes())
policy = json.loads((W / "policy-1.json").read_bytes())
template = json.loads((Path(config["units"][0]["manifest"]["path"]).parent / "map.json").read_bytes())
source = json.loads(next((W / "real-e2e-state-final" / "runs").rglob("snapshot.json")).read_bytes())
parking = policy["parking_id"]
checks = []


def sql(text):
    result = subprocess.run(["podman", "exec", "-i", args.container, "psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", args.disposable_database, "-c", text], text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout.strip()


def literal(value):
    return "'" + value.replace("'", "''") + "'"


def check(name, condition):
    if not condition:
        raise AssertionError(name)
    checks.append(name)


def channel(name="agent"):
    certs = W / "pki"
    credentials = grpc.ssl_channel_credentials((certs / "ca.crt").read_bytes(), (certs / f"{name}.key").read_bytes(), (certs / f"{name}.crt").read_bytes())
    return grpc.aio.secure_channel(config["target"], credentials, options=[("grpc.enable_retries", 0), ("grpc.max_send_message_length", 6 * 1024**2)])


def frozen(grant, run, index, *, previous=None, event=None):
    s = copy.deepcopy(source)
    # Explicitly synthetic protocol input, independently of the real E2E artifacts.
    s.update(run_id=run, publication={"run_id": run, "event_index": str(index)}, map_id=policy["map_id"], map_revision=policy["map_revision"], as_of=(datetime(2000,1,1,tzinfo=timezone.utc)+timedelta(seconds=index)).isoformat(), published_at=datetime.now(timezone.utc).isoformat())
    s["slots"] = [{"parking_id":parking,"slot_id":row["slot_id"],"state":"unknown","confirmed_available":False,"valid_until":None,"authority_camera_id":row["authority_camera_id"],"estimate":None} for row in policy["slots"]]
    s["confirmed_free"] = 0
    cameras=[]
    for c in policy["cameras"]:
        old=copy.deepcopy(source["cameras"][0]);old.update(parking_id=parking,camera_id=c["camera_id"],trust_mode=c["trust_mode"])
        old["session_id"]=f"multi/{run}/{hashlib.sha256(f'{len(parking)}:{parking}{c['camera_id']}'.encode()).hexdigest()}/0"
        cameras.append(old)
    s["cameras"]=cameras
    raw=json.dumps(s,ensure_ascii=False,separators=(",",":")).encode()
    e=p.PublicationEnvelope(envelope_version=1,installation_epoch=config["installation_epoch"],agent_id=config["agent_id"],parking_id=parking,fencing_generation=grant.fencing_generation,lease_id=grant.lease_id,agent_session_id=grant.agent_session_id,run_id=run,event_index=index,map=p.Pin(id=policy["map_id"],revision=policy["map_revision"],sha256=bytes.fromhex(policy["map_sha256"])),snapshot_utf8=raw,snapshot_sha256=hashlib.sha256(raw).digest(),forwarded_at_utc=datetime.now(timezone.utc).isoformat(),source_class=p.DEMONSTRATION,source_kind="parkvision_multi_camera")
    for c,doc in zip(policy["cameras"],cameras):e.cameras.add(camera=p.CameraKey(parking_id=parking,camera_id=c["camera_id"]),session_id=doc["session_id"],configuration=p.Pin(id=c["camera_id"],revision=c["revision"],sha256=bytes.fromhex(c["sha256"])))
    e.source_event.CopyFrom(p.SourceEvent(event_type=event or ("runtime_started" if index==0 else "observation"),journal_record_sha256=hashlib.sha256(b"synthetic-protocol-record").digest()))
    if index:
        e.source_event.camera.CopyFrom(e.cameras[0].camera);e.source_event.bundle_sequence=index;e.source_event.source_sequence=index
    if previous is not None:e.previous_observed_index=previous
    return pack(e)


def pack(e):
    wire=e.SerializeToString();return p.FrozenPublication(envelope_wire=wire,envelope_sha256=hashlib.sha256(wire).digest())


async def open_call(c, grant=None, *, target=parking, agent=None):
    call=rpc.PublicationIngestStub(c).Connect(timeout=120)
    opening=p.OpenSession(agent_id=agent or config["agent_id"],parking_id=target,installation_epoch=config["installation_epoch"],transport_version=1)
    if grant:opening.agent_session_id=grant.agent_session_id;opening.lease_id=grant.lease_id;opening.fencing_generation=grant.fencing_generation
    await call.write(p.AgentFrame(open=opening));frame=await call.read();check("session_grant",frame.WhichOneof("body")=="grant")
    return call,frame.grant


async def send(call, publication):
    await call.write(p.AgentFrame(publication=publication));frame=await call.read();check("receipt_frame",frame.WhichOneof("body")=="receipt");return frame.receipt


async def error_status(work, status, name):
    try:await work()
    except grpc.aio.AioRpcError as error:check(name,error.code() in status if isinstance(status,tuple) else error.code()==status)
    else:raise AssertionError(name+": call unexpectedly succeeded")


def effects(run):
    q=literal(run)
    return sql(f"SELECT (SELECT count(*) FROM engine_integration.inbox WHERE run_id={q}), (SELECT count(*) FROM engine_integration.history_facts WHERE context->>'run_id'={q}), (SELECT count(*) FROM engine_integration.outbox WHERE payload->'context'->>'run_id'={q})")


async def main():
    c=channel();run=uuid.uuid4().hex;call=None
    try:
        async with channel("unenrolled") as foreign:
            await error_status(lambda:open_call(foreign),grpc.StatusCode.PERMISSION_DENIED,"unenrolled_certificate_denied")
        async with channel("rogue") as rogue:
            await error_status(lambda:open_call(rogue),grpc.StatusCode.UNAVAILABLE,"untrusted_certificate_denied")
        await error_status(lambda:open_call(c,target="not/granted/parking"),grpc.StatusCode.PERMISSION_DENIED,"foreign_parking_denied")
        call,grant=await open_call(c)
        second=channel()
        try:await error_status(lambda:open_call(second),grpc.StatusCode.RESOURCE_EXHAUSTED,"second_writer_does_not_steal_authority")
        finally:await second.close()
        first=frozen(grant,run,0);ack=await send(call,first);check("first_durable_accepted",ack.disposition==p.ACCEPTED and ack.HasField("commit_sequence"));before=effects(run)
        duplicate=await send(call,first);check("identical_retry_duplicate",duplicate.disposition==p.DUPLICATE and duplicate.commit_sequence==ack.commit_sequence and effects(run)==before)
        changed=p.PublicationEnvelope.FromString(first.envelope_wire);changed.forwarded_at_utc=datetime.now(timezone.utc).isoformat();conflict=await send(call,pack(changed));check("full_envelope_fingerprint_conflict",conflict.disposition==p.CONFLICT and effects(run)==before)
        item=frozen(grant,run,1,previous=0)
        await call.write(p.AgentFrame(publication=item))
        for _ in range(50):
            if sql(f"SELECT count(*) FROM engine_integration.inbox WHERE run_id={literal(run)} AND event_index=1")=="1":break
            await asyncio.sleep(.02)
        check("commit_observed_before_reading_ack",effects(run)=="2|2|2");call.cancel();call,grant=await open_call(c,grant)
        duplicate=await send(call,item);check("lost_ack_exact_resume_duplicate",duplicate.disposition==p.DUPLICATE and duplicate.envelope_sha256==item.envelope_sha256 and effects(run)=="2|2|2")
        sql("CREATE FUNCTION engine_integration.pv_m22_fault() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.kind='observation' THEN RAISE EXCEPTION 'injected pre-commit outbox failure'; END IF; RETURN NEW; END $$; CREATE TRIGGER pv_m22_fault BEFORE INSERT ON engine_integration.outbox FOR EACH ROW EXECUTE FUNCTION engine_integration.pv_m22_fault()")
        retry=frozen(grant,run,2,previous=1)
        try:await error_status(lambda:send(call,retry),grpc.StatusCode.UNAVAILABLE,"transaction_failure_not_accepted")
        finally:sql("DROP TRIGGER pv_m22_fault ON engine_integration.outbox; DROP FUNCTION engine_integration.pv_m22_fault()")
        check("transaction_rollback_all_effects",effects(run)=="2|2|2");call.cancel();call,grant=await open_call(c,grant)
        check("retry_after_rollback_accepted",(await send(call,retry)).disposition==p.ACCEPTED and effects(run)=="3|3|3")
        malformed=p.PublicationEnvelope.FromString(frozen(grant,run,3,previous=2).envelope_wire);wire=malformed.SerializeToString()+b"\x08\x01";bad=p.FrozenPublication(envelope_wire=wire,envelope_sha256=hashlib.sha256(wire).digest())
        await error_status(lambda:send(call,bad),grpc.StatusCode.INVALID_ARGUMENT,"duplicate_inner_wire_field_denied");call.cancel();call,grant=await open_call(c,grant)
        bad=p.PublicationEnvelope.FromString(frozen(grant,run,3,previous=2).envelope_wire);bad.snapshot_utf8=bad.snapshot_utf8[:-1]+b',"map_id":"duplicate"}';bad.snapshot_sha256=hashlib.sha256(bad.snapshot_utf8).digest()
        await error_status(lambda:send(call,pack(bad)),grpc.StatusCode.INVALID_ARGUMENT,"duplicate_json_key_denied");call.cancel();call,grant=await open_call(c,grant)
        raw=c.stream_stream("/parkvision.integration.v1.PublicationIngest/Connect",request_serializer=lambda b:b,response_deserializer=p.BackendFrame.FromString)(timeout=5)
        opening=p.AgentFrame(open=p.OpenSession(agent_id=config["agent_id"],parking_id=parking,installation_epoch=config["installation_epoch"],transport_version=1)).SerializeToString()
        await raw.write(opening+opening)
        await error_status(raw.read,grpc.StatusCode.INVALID_ARGUMENT,"duplicate_outer_oneof_denied");raw.cancel()
        check("invalid_messages_have_no_effects",effects(run)=="3|3|3")
        withdrawal=p.WithdrawRequest(request_id=uuid.uuid4().hex,agent_id=config["agent_id"],installation_epoch=config["installation_epoch"],parking_id=parking,fencing_generation=grant.fencing_generation,lease_id=grant.lease_id,agent_session_id=grant.agent_session_id,run_id=run,reason=p.OPERATOR_STOP)
        invoke=c.unary_unary("/parkvision.integration.v1.AgentControl/Withdraw",request_serializer=lambda b:b,response_deserializer=p.WithdrawalReceipt.FromString)
        wire=withdrawal.SerializeToString();receipt=await invoke(wire);check("withdrawal_commit_hash_binding",receipt.disposition==p.WITHDRAWN and receipt.request_sha256==hashlib.sha256(wire).digest() and receipt.HasField("commit_sequence"))
        repeated=await invoke(wire);check("withdrawal_idempotent",repeated.disposition==p.ALREADY_WITHDRAWN and repeated.commit_sequence==receipt.commit_sequence)
        call.cancel();new_call,new_grant=await open_call(c);new_run=uuid.uuid4().hex;check("next_generation",new_grant.fencing_generation>grant.fencing_generation)
        check("new_run_accepted",(await send(new_call,frozen(new_grant,new_run,0))).disposition==p.ACCEPTED)
        old=copy.deepcopy(withdrawal);old.request_id=uuid.uuid4().hex
        check("delayed_old_withdrawal_fenced",(await invoke(old.SerializeToString())).disposition==p.TARGET_FENCED)
        check("new_authority_survives_old_withdrawal",sql(f"SELECT status FROM engine_integration.authority WHERE parking_id={literal(parking)}")=="active")
        withdrawal.reason=p.SOURCE_FAILED
        await error_status(lambda:invoke(withdrawal.SerializeToString()),grpc.StatusCode.ALREADY_EXISTS,"withdrawal_request_conflict")
        # A real waiting transaction must recheck the authority after acquiring its row lock.
        owner=subprocess.Popen(["podman","exec","-i",args.container,"psql","-XAt","-v","ON_ERROR_STOP=1","-U","postgres","-d",args.disposable_database,"-c",f"BEGIN; SELECT parking_id FROM engine_integration.authority WHERE parking_id={literal(parking)} FOR UPDATE; SELECT pg_sleep(2); UPDATE engine_integration.authority SET generation=generation+1,status='fenced' WHERE parking_id={literal(parking)}; COMMIT"],stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        await asyncio.sleep(.3);started=time.monotonic();fenced=await send(new_call,frozen(new_grant,new_run,1,previous=0));owner.communicate(timeout=10)
        check("authority_rechecked_after_lock_wait",fenced.disposition==p.FENCED and time.monotonic()-started>1)
        check("stale_writer_no_post_transfer_effects",effects(new_run)=="1|1|1");new_call.cancel()
        result={"classification":"Real PostgreSQL and production ASP.NET gRPC/mTLS; explicitly synthetic protocol inputs", "checks":checks,"passed":len(checks),"run_id":run,"effects_after_withdrawal":effects(run)}
        (W/"protocol-result.json").write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
    finally:
        if call:call.cancel()
        await c.close()


if __name__ == "__main__":
    asyncio.run(main())
