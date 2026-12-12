"""One short local durable-ACK measurement, not a WAN/capacity or ML benchmark."""
import argparse
import asyncio
import hashlib
import importlib.util
import json
import os
import math
from pathlib import Path
import subprocess
import sys
import time
import uuid

ap=argparse.ArgumentParser(description=__doc__)
ap.add_argument("--work",type=Path,required=True);ap.add_argument("--disposable-database",required=True);ap.add_argument("--container",required=True)
ap.add_argument("--pace-hz",type=float,default=0)
ap.add_argument("--backend-pid",type=int)
ap.add_argument("--label",required=True);ap.add_argument("--messages",type=int,default=30);ap.add_argument("--slots",default="6,200,500,1000")
a=ap.parse_args();saved=sys.argv;sys.argv=[sys.argv[0],"--work",str(a.work),"--disposable-database",a.disposable_database,"--container",a.container]
spec=importlib.util.spec_from_file_location("fixture",Path(__file__).with_name("verify_ingest.py"));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h);sys.argv=saved
W=a.work;R=Path(__file__).resolve().parents[2]
def command(*args):
    result=subprocess.run(["dotnet",str(R/"apps/api/bin/Release/net11.0/ParkVision.Api.dll"),*args],cwd=R,env=os.environ,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    if result.returncode:raise RuntimeError(result.stdout)
def percentile(values,q):return sorted(values)[min(len(values)-1,math.ceil(len(values)*q)-1)]
def resource():
    if not a.backend_pid:return None
    stat=Path(f"/proc/{a.backend_pid}/stat").read_text().split();status=Path(f"/proc/{a.backend_pid}/status").read_text().splitlines()
    return dict(cpu_seconds=(int(stat[13])+int(stat[14]))/os.sysconf("SC_CLK_TCK"),rss_kib=int(next(l.split()[1] for l in status if l.startswith("VmRSS:"))),peak_rss_kib=int(next(l.split()[1] for l in status if l.startswith("VmHWM:"))))
async def main():
    results=[]
    for slots in map(int,a.slots.split(",")):
        parking=f"benchmark/{a.label}/{slots}";camera="camera/0";map_id=f"benchmark-map/{a.label}/{slots}";digest=hashlib.sha256(b"explicit synthetic test configuration").hexdigest()
        spatial=dict(schema_version=1,kind="parkvision_spatial_map",id=map_id,revision=1,parkings=[dict(id=parking,name="Synthetic ingest benchmark")],frames=[dict(id="image",kind="image",units="pixel",axes="x_right_y_down",reference="Explicit synthetic test")],areas=[dict(id="area",parking_id=parking,frame_id="image",name="Synthetic area",level=None)],slots=[dict(parking_id=parking,id=f"slot/{n:05}",label=None) for n in range(slots)],features=[],cameras=[dict(parking_id=parking,camera_id=camera,area_ids=["area"],image_size=[1000,1000],configuration_revision=1,configuration_sha256=digest,projections=[dict(slot_id=f"slot/{n:05}",polygon=[[.1,.1],[.2,.1],[.2,.2],[.1,.2]]) for n in range(slots)],transforms=[])])
        folder=W/f"benchmark-{a.label}-{slots}";folder.mkdir(exist_ok=False);mp=folder/"map.json";mp.write_text(json.dumps(spatial,ensure_ascii=False))
        settings=dict(schema_version=1,audience="demonstration",classification="synthetic_fixture",parkings=[dict(parking_id=parking,time_zone="Europe/Warsaw",address=None,location=None,published=False)],sectors=[],area_sectors=[])
        sp=folder/"settings.json";sp.write_text(json.dumps(settings));command("--import-map","true","--map",str(mp),"--settings",str(sp))
        policy=dict(parking_id=parking,map_id=map_id,map_revision=1,map_sha256=hashlib.sha256(mp.read_bytes()).hexdigest(),configuration_revision=1,mode="offline",source_class="demonstration",cameras=[dict(camera_id=camera,trust_mode="demonstration",revision=1,sha256=digest)],slots=[dict(slot_id=s["id"],authority_camera_id=camera) for s in spatial["slots"]])
        pp=folder/"policy.json";pp.write_text(json.dumps(policy));command("--integration-admin","enroll","--agent",h.config["agent_id"],"--certificate",str(W/"pki/agent.crt"),"--policy",str(pp))
        h.policy=policy;h.parking=parking;run=uuid.uuid4().hex;latencies=[];size=0;wal=h.sql("SELECT pg_current_wal_insert_lsn()")
        async with h.channel() as channel:
            call,grant=await h.open_call(channel,target=parking)
            resources_before=resource();started=time.monotonic()
            try:
                for n in range(a.messages):
                    frozen=h.frozen(grant,run,n,previous=n-1 if n else None);size=len(frozen.envelope_wire)
                    then=time.perf_counter();receipt=await h.send(call,frozen);latencies.append((time.perf_counter()-then)*1000)
                    if receipt.disposition!=h.p.ACCEPTED:raise AssertionError(receipt)
                    if a.pace_hz>0:await asyncio.sleep(max(0,started+(n+1)/a.pace_hz-time.monotonic()))
                    if n and n%10==0:
                        await call.write(h.p.AgentFrame(heartbeat=h.p.Heartbeat(lease_id=grant.lease_id,fencing_generation=grant.fencing_generation,run_id=run,heartbeat_sequence=n)))
                        lease=(await call.read()).lease
                        if lease.fenced:raise AssertionError("benchmark lease fenced")
            finally:call.cancel()
            elapsed=time.monotonic()-started;resources_after=resource()
            withdraw=h.p.WithdrawRequest(request_id=uuid.uuid4().hex,agent_id=h.config["agent_id"],installation_epoch=h.config["installation_epoch"],parking_id=parking,fencing_generation=grant.fencing_generation,lease_id=grant.lease_id,agent_session_id=grant.agent_session_id,run_id=run,reason=h.p.OPERATOR_STOP)
            await h.rpc.AgentControlStub(channel).Withdraw(withdraw)
        wal_bytes=int(h.sql(f"SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(),{h.literal(wal)}::pg_lsn)::bigint"))
        results.append(dict(slots=slots,messages=a.messages,envelope_bytes=size,seconds=elapsed,publications_per_second=a.messages/elapsed,p50_ms=percentile(latencies,.5),p95_ms=percentile(latencies,.95),p99_ms=percentile(latencies,.99),wal_bytes=wal_bytes,backend_cpu_seconds=None if resources_before is None else resources_after["cpu_seconds"]-resources_before["cpu_seconds"],backend_rss_kib=None if resources_after is None else resources_after["rss_kib"],backend_peak_rss_kib=None if resources_after is None else resources_after["peak_rss_kib"]))
    sizes=h.sql("SELECT c.relname,pg_relation_size(c.oid) AS heap_bytes,pg_indexes_size(c.oid) AS index_bytes,CASE WHEN c.reltoastrelid=0 THEN 0 ELSE pg_total_relation_size(c.reltoastrelid) END AS toast_bytes,pg_total_relation_size(c.oid) AS total_bytes FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='engine_integration' AND c.relkind IN('r','p') ORDER BY c.relname")
    result=dict(classification="Local loopback mTLS RPC write-to-durable-receipt latency; synthetic snapshots, standard parser, disk-backed PostgreSQL; no field capacity claim",label=a.label,profiles=results,relation_sizes=sizes)
    (W/f"benchmark-{a.label}.json").write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
asyncio.run(main())
