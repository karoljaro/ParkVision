"""Two distinct mTLS agents, transfer, revoke, lease expiry and real lifecycle commands.

Use only a disposable database prepared by verify_ingest's E2E fixture setup.
"""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import time
import uuid
from datetime import datetime,timezone

# The shared fixture parser takes --work/--disposable-database/--container.
spec=importlib.util.spec_from_file_location("ingest_fixture",Path(__file__).with_name("verify_ingest.py"));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
import grpc
from parkvision_agent.runtime import Agent
from parkvision_agent.config import load

W=h.W;R=Path(__file__).resolve().parents[2];checks=[]
def check(name,value):
    if not value:raise AssertionError(name)
    checks.append(name)
def admin(action,*args):
    result=subprocess.run(["dotnet",str(R/"apps/api/bin/Release/net11.0/ParkVision.Api.dll"),"--integration-admin",action,*args],cwd=R,env=os.environ,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    if result.returncode:raise RuntimeError(result.stdout)
    return result.stdout.splitlines()[0]
def effects(run):return h.effects(run)
async def main():
    admin("enroll","--agent","m22-second","--certificate",str(W/"pki/unenrolled.crt"),"--policy",str(W/"policy-1.json"))
    a=h.channel();b=h.channel("unenrolled");old=None;new=None
    try:
        old,ga=await h.open_call(a);run=uuid.uuid4().hex;check("agent_a_accepted",(await h.send(old,h.frozen(ga,run,0))).disposition==h.p.ACCEPTED)
        await h.error_status(lambda:h.open_call(b,agent="m22-second"),grpc.StatusCode.RESOURCE_EXHAUSTED,"agent_b_cannot_steal")
        check("agent_b_denied_without_changing_owner",h.sql(f"SELECT agent_id FROM engine_integration.authority WHERE parking_id={h.literal(h.parking)}")==h.config["agent_id"])
        await old.write(h.p.AgentFrame(heartbeat=h.p.Heartbeat(lease_id=ga.lease_id,fencing_generation=ga.fencing_generation,run_id=run,heartbeat_sequence=1)))
        lease=(await old.read()).lease;check("heartbeat_sequence_correlated",lease.HasField("heartbeat_sequence") and lease.heartbeat_sequence==1 and not lease.fenced and 0<lease.remaining_ms<=15000)
        admin("transfer","--agent","m22-second","--parking",h.parking)
        check("old_agent_fenced_after_transfer",(await h.send(old,h.frozen(ga,run,1,previous=0))).disposition==h.p.FENCED and effects(run).split("|")[0]=="1")
        new,gb=await h.open_call(b,agent="m22-second");rb=uuid.uuid4().hex;item=h.p.PublicationEnvelope.FromString(h.frozen(gb,rb,0).envelope_wire);item.agent_id="m22-second"
        check("distinct_agent_new_generation",gb.fencing_generation>ga.fencing_generation and (await h.send(new,h.pack(item))).disposition==h.p.ACCEPTED)
        admin("revoke","--agent","m22-second")
        item=h.p.PublicationEnvelope.FromString(h.frozen(gb,rb,1,previous=0).envelope_wire);item.agent_id="m22-second"
        await h.error_status(lambda:h.send(new,h.pack(item)),grpc.StatusCode.PERMISSION_DENIED,"revoked_existing_stream_denied")
        check("revocation_removes_current",h.sql(f"SELECT count(*) FROM engine_integration.current_state WHERE parking_id={h.literal(h.parking)}")=="0")
        new.cancel();old.cancel()
        admin("enroll","--agent",h.config["agent_id"],"--certificate",str(W/"pki/agent.crt"),"--policy",str(W/"policy-1.json"))
        old,g=await h.open_call(a);r=uuid.uuid4().hex;check("lease_fixture_started",(await h.send(old,h.frozen(g,r,0))).disposition==h.p.ACCEPTED)
        started=time.monotonic();await asyncio.sleep(g.lease_remaining_ms/1000+.35)
        check("expired_lease_does_not_resurrect",(await h.send(old,h.frozen(g,r,1,previous=0))).disposition==h.p.FENCED and effects(r).split("|")[0]=="1")
        check("watchdog_independently_fenced_lease",h.sql(f"SELECT status FROM engine_integration.authority WHERE parking_id={h.literal(h.parking)}")=="fenced")
        lease_wait=time.monotonic()-started
        old.cancel()
        # A new real Agent waits stopped until a durable START command arrives.
        config=json.loads((W/"agent-config.json").read_bytes());config["state"]=str(W/"control-state");config["units"]=config["units"][:1]
        proof=W/"control-clock.json";config["clock_proof"]=str(proof)
        def proof_write():
            temp=proof.with_suffix(".tmp");temp.write_text(json.dumps({"observed_at_utc":datetime.now(timezone.utc).isoformat(),"uncertainty_ms":0}));temp.replace(proof)
        proof_write();path=W/"control-config.json";path.write_text(json.dumps(config));parsed,units=load(path);agent=await Agent.create(parsed,units)
        for runner in agent.runners.values():runner.enabled=False
        async def clock_writer():
            while True:proof_write();await asyncio.sleep(1)
        ticking=asyncio.create_task(clock_writer());task=asyncio.create_task(agent.run())
        try:
            manifest=config["units"][0]["manifest"]["sha256"]
            for kind in ["start","stop"]:
                command=admin("command","--agent",config["agent_id"],"--parking",h.parking,"--kind",kind,"--manifest-sha256",manifest)
                end=time.monotonic()+35;status=None
                while time.monotonic()<end:
                    wire=h.sql(f"SELECT encode(result_wire,'hex') FROM engine_integration.control_commands WHERE command_id={h.literal(command)}")
                    if wire:status=h.p.CommandResult.FromString(bytes.fromhex(wire)).status;break
                    if task.done():task.result();raise AssertionError("Agent stopped during command")
                    await asyncio.sleep(.2)
                check("real_agent_"+kind+"_applied",status=="APPLIED")
            check("stop_withdrawal_durable",h.sql(f"SELECT status FROM engine_integration.authority WHERE parking_id={h.literal(h.parking)}")=="fenced" and h.sql(f"SELECT count(*) FROM engine_integration.current_state WHERE parking_id={h.literal(h.parking)}")=="0")
        finally:
            agent.stop.set();await asyncio.wait_for(task,30);ticking.cancel();await asyncio.gather(ticking,return_exceptions=True)
        result={"classification":"Real PostgreSQL, two distinct enrolled mTLS certificates, actual accepted Agent/Engine for START/STOP", "checks":checks,"passed":len(checks),"lease_expiry_wait_seconds":lease_wait}
        (W/"authority-result.json").write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
    finally:
        if old:old.cancel()
        if new:new.cancel()
        await a.close();await b.close()

asyncio.run(main())
