"""Synthetic qualified evidence through the real mTLS/transaction boundary.
No camera approval, field quality or real-time CV claim is made by this fixture.
"""
import asyncio,copy,hashlib,importlib.util,json,os,subprocess,time,uuid
from pathlib import Path
from datetime import datetime,timezone,timedelta
import grpc
spec=importlib.util.spec_from_file_location('fixture',Path(__file__).with_name('verify_ingest.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
W=h.W;R=Path(__file__).resolve().parents[2];checks=[]
def check(n,v):
 if not v:raise AssertionError(n)
 checks.append(n)
def admin(*args):
 p=subprocess.run(['dotnet',str(R/'apps/api/bin/Release/net11.0/ParkVision.Api.dll'),*args],cwd=R,env=os.environ,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
 if p.returncode:raise RuntimeError(p.stdout)
def proof(u=0):
 path=W/'backend-clock.json';tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(dict(observed_at_utc=datetime.now(timezone.utc).isoformat(),uncertainty_ms=u)));tmp.replace(path)
async def main():
 parking='synthetic/live-boundary';original=h.policy['parking_id'];mp=json.loads(Path(h.config['units'][0]['manifest']['path']).with_name('map.json').read_bytes())
 def replace(x):
  if isinstance(x,dict):return {k:replace(v) for k,v in x.items()}
  if isinstance(x,list):return [replace(v) for v in x]
  return parking if x==original else x
 mp=replace(mp);mp['id']='synthetic-live-boundary-map';folder=W/'live';folder.mkdir(exist_ok=True);path=folder/'map.json';path.write_text(json.dumps(mp))
 settings=dict(schema_version=1,audience='demonstration',classification='synthetic_fixture',parkings=[dict(parking_id=parking,time_zone='Europe/Warsaw',address=None,location=None,published=False)],sectors=[],area_sectors=[])
 sp=folder/'settings.json';sp.write_text(json.dumps(settings));admin('--import-map','true','--map',str(path),'--settings',str(sp))
 # Existing importer intentionally provisions only demonstration. This owner-only
 # mutation is confined to the synthetic test ID; it creates no operator approval.
 h.sql(f'UPDATE public.parkings SET "Audience"=\'live\' WHERE "Id"={h.literal(parking)}')
 policy=copy.deepcopy(h.policy);policy.update(parking_id=parking,map_id=mp['id'],map_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),source_class='live',mode='rtsp')
 for c in policy['cameras']:c['trust_mode']='qualified'
 pp=folder/'policy.json';pp.write_text(json.dumps(policy));admin('--integration-admin','enroll','--agent',h.config['agent_id'],'--certificate',str(W/'pki/agent.crt'),'--policy',str(pp));h.parking=parking;h.policy=policy
 run=uuid.uuid4().hex;proof();held=False
 async def ticking():
  while True:
   if not held:proof()
   await asyncio.sleep(.2)
 tick=asyncio.create_task(ticking())
 async with h.channel() as channel:
  call,g=await h.open_call(channel,target=parking)
  def value(index,*,state='unknown',deadline=None,effective=None,published=None,uncertainty=0):
   e=h.p.PublicationEnvelope.FromString(h.frozen(g,run,index,previous=index-1 if index else None).envelope_wire);s=json.loads(e.snapshot_utf8);now=datetime.now(timezone.utc)
   s.update(mode='rtsp',clock_domain='host_utc',as_of=(effective or now).isoformat(),published_at=(published or now).isoformat());s.pop('routing',None)
   for c,pin in zip(s['cameras'],e.cameras):
    c['trust_mode']='qualified';c['session_id']+='/'+('a'*32)+'/0';pin.session_id=c['session_id'];c['source_clock'].update(kind='host_utc',coordinator_origin=now.isoformat())
   for row in s['slots']:row.update(state=state,confirmed_available=state=='free',valid_until=deadline.isoformat() if deadline else None)
   s['confirmed_free']=len(s['slots']) if state=='free' else 0;e.source_class=h.p.LIVE;e.clock_uncertainty_ms=uncertainty;e.snapshot_utf8=json.dumps(s,separators=(',',':')).encode();e.snapshot_sha256=hashlib.sha256(e.snapshot_utf8).digest();return h.pack(e)
  try:
   check('live_start_accepted',(await h.send(call,value(0))).disposition==h.p.ACCEPTED)
   at=datetime.now(timezone.utc);deadline=at+timedelta(seconds=2);item=value(1,state='free',deadline=deadline,effective=at)
   check('qualified_live_committed',(await h.send(call,item)).disposition==h.p.ACCEPTED)
   before=h.sql(f"SELECT rows::text FROM engine_integration.current_state WHERE parking_id={h.literal(parking)}")
   await asyncio.sleep(.2);check('retry_is_duplicate',(await h.send(call,item)).disposition==h.p.DUPLICATE)
   check('retry_cannot_extend_deadline',before==h.sql(f"SELECT rows::text FROM engine_integration.current_state WHERE parking_id={h.literal(parking)}"))
   # Same original evidence, another publication index: absolute deadline is preserved.
   check('new_index_same_evidence_accepted',(await h.send(call,value(2,state='free',deadline=deadline,effective=at))).disposition==h.p.ACCEPTED)
   rows=json.loads(h.sql(f"SELECT rows::text FROM engine_integration.current_state WHERE parking_id={h.literal(parking)}"));check('new_index_does_not_refresh_evidence',all(datetime.fromisoformat(r['deadline'])==deadline-timedelta(milliseconds=250) for r in rows))
   now=datetime.now(timezone.utc);held=True;proof(10)
   check('combined_uncertainty_rejected',(await h.send(call,value(3,uncertainty=245))).disposition==h.p.REJECTED)
   proof(251)
   await h.error_status(lambda:h.send(call,value(3)),grpc.StatusCode.FAILED_PRECONDITION,'backend_uncertainty_fails_closed');call.cancel();held=False;proof();call,g=await h.open_call(channel,g,target=parking)
   check('future_publication_rejected',(await h.send(call,value(3,published=datetime.now(timezone.utc)+timedelta(seconds=2)))).disposition==h.p.STALE)
   check('old_publication_rejected',(await h.send(call,value(3,effective=at-timedelta(seconds=7),published=at-timedelta(seconds=6)))).disposition!=h.p.ACCEPTED)
   # Heartbeats keep lease alive, but cannot refresh original source/evidence age.
   await call.write(h.p.AgentFrame(heartbeat=h.p.Heartbeat(lease_id=g.lease_id,fencing_generation=g.fencing_generation,run_id=run,heartbeat_sequence=1)));check('heartbeat_alive',not(await call.read()).lease.fenced)
   await asyncio.sleep(5.1)
   check('source_expiry_fences_without_withdrawal',h.sql(f"SELECT status FROM engine_integration.authority WHERE parking_id={h.literal(parking)}")=='fenced' and h.sql(f"SELECT count(*) FROM engine_integration.current_state WHERE parking_id={h.literal(parking)}")=='0')
  finally:call.cancel();tick.cancel();await asyncio.gather(tick,return_exceptions=True)
 result=dict(classification=__doc__,checks=checks,passed=len(checks));(W/'live-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
asyncio.run(main())
