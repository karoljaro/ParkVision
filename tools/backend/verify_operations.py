"""Targeted local M3 drills: real TCP interruption, lost ACK, certificate revoke,
backend SIGTERM/SIGKILL, pool pressure and archive-first identity cleanup.
Requires verify_availability.py's explicitly disposable live work/owner environment.
Never run on a live installation. WAN, physical disk full and GPU are separate gates.
"""
import asyncio,hashlib,importlib.util,json,os,subprocess,time,uuid
from pathlib import Path
from datetime import datetime,timezone,timedelta
import grpc
spec=importlib.util.spec_from_file_location('public_fixture',Path(__file__).with_name('verify_availability.py'));v=importlib.util.module_from_spec(spec);spec.loader.exec_module(v)
h=v.h;W=h.W;checks=[];measurements={}
def check(name,condition):
 if not condition:raise AssertionError(name)
 checks.append(name)
def podman(*args):
 r=subprocess.run(['podman',*args],check=True,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT);return r.stdout.strip()
def value(g,run,index,state='unknown'):
 e=h.p.PublicationEnvelope.FromString(h.frozen(g,run,index,previous=index-1 if index else None).envelope_wire);s=json.loads(e.snapshot_utf8);now=datetime.now(timezone.utc)
 s.update(mode='rtsp',clock_domain='host_utc',as_of=now.isoformat(),published_at=now.isoformat());s.pop('routing',None)
 for c,pin in zip(s['cameras'],e.cameras):
  c['trust_mode']='qualified';c['session_id']+='/'+('a'*32)+'/0';pin.session_id=c['session_id'];c['source_clock'].update(kind='host_utc',coordinator_origin=now.isoformat())
 for row in s['slots']:row.update(state=state,confirmed_available=state=='free',valid_until=(now+timedelta(seconds=3)).isoformat() if state in ('free','occupied') else None)
 s['confirmed_free']=len(s['slots']) if state=='free' else 0;e.source_class=h.p.LIVE;e.clock_uncertainty_ms=0;e.snapshot_utf8=json.dumps(s,separators=(',',':')).encode();e.snapshot_sha256=hashlib.sha256(e.snapshot_utf8).digest();return h.pack(e)
async def ready():
 start=time.monotonic()
 while time.monotonic()-start<20:
  try:
   if v.status('/health/availability')==200:return time.monotonic()-start
  except OSError:pass
  await asyncio.sleep(.1)
 raise AssertionError('readiness did not recover')
async def main():
 h.policy=v.setup('synthetic/m3-operations');h.parking=h.policy['parking_id'];parking=h.parking;run=uuid.uuid4().hex;call=None;streams=[]
 async def ticking():
  while True:v.proof();await asyncio.sleep(.2)
 tick=asyncio.create_task(ticking());c=h.channel()
 try:
  await ready();call,g=await h.open_call(c,target=parking)
  check('start',(await h.send(call,value(g,run,0))).disposition==h.p.ACCEPTED)
  check('free',(await h.send(call,value(g,run,1,'free'))).disposition==h.p.ACCEPTED)
  snap=v.get(v.path(parking));check('public_live_evidence',snap['counts']['free']==len(h.policy['slots']))
  # Commit before the client consumes ACK; disconnect, resume and retry exact bytes.
  item=value(g,run,2,'occupied');await call.write(h.p.AgentFrame(publication=item))
  for _ in range(50):
   if h.sql(f"SELECT count(*) FROM engine_integration.inbox WHERE run_id={h.literal(run)} AND event_index=2")=='1':break
   await asyncio.sleep(.01)
  call.cancel();call,g=await h.open_call(c,g,target=parking)
  check('lost_ack_identical_retry',(await h.send(call,item)).disposition==h.p.DUPLICATE)
  check('lost_ack_not_new_fact',h.sql(f"SELECT count(*) FROM engine_integration.history_facts WHERE context->>'run_id'={h.literal(run)} AND kind='observation'")=='2')
  # Revoke while an existing stream is idle: polling authorization must close it.
  v.admin('--integration-admin','enroll','--agent',h.config['agent_id'],'--certificate',str(W/'pki/rotated.crt'),'--policy',str(W/'synthetic_m3-operations/policy.json'))
  call.cancel();call,g=await h.open_call(c,target=parking)
  v.admin('--integration-admin','revoke-certificate','--agent',h.config['agent_id'],'--certificate',str(W/'pki/agent.crt'))
  try:await asyncio.wait_for(call.read(),3)
  except grpc.aio.AioRpcError as e:check('idle_old_certificate_revoked',e.code()==grpc.StatusCode.PERMISSION_DENIED)
  else:raise AssertionError('old certificate stream remained open')
  await c.close();c=h.channel('rotated');call,g=await h.open_call(c,target=parking);run=uuid.uuid4().hex
  check('rotated_certificate_usable',(await h.send(call,value(g,run,0))).disposition==h.p.ACCEPTED)
  check('fresh_post_rotation_free',(await h.send(call,value(g,run,1,'free'))).disposition==h.p.ACCEPTED)
  before=v.get(v.path(parking));oldcursor=before['stream']['cursor'];old_epoch=before['stream']['epoch']
  # Backend SIGTERM and SIGKILL are real container lifecycle operations.
  durable=h.sql(f"SELECT event_index,encode(fingerprint,'hex') FROM engine_integration.inbox WHERE run_id={h.literal(run)} ORDER BY event_index")
  for signal in ['SIGTERM','SIGKILL']:
   started=time.monotonic()
   if signal=='SIGTERM':podman('stop','-t','5','parkvision-m3-api-drill')
   else:podman('kill','--signal','KILL','parkvision-m3-api-drill')
   exit_code=int(podman('inspect','--format','{{.State.ExitCode}}','parkvision-m3-api-drill'))
   if signal=='SIGTERM':check('SIGTERM_graceful_exit_zero',exit_code==0)
   podman('start','parkvision-m3-api-drill');await ready();measurements[signal+'_rto_seconds']=time.monotonic()-started
   check(signal+'_acknowledged_fact_hashes_survive',h.sql(f"SELECT event_index,encode(fingerprint,'hex') FROM engine_integration.inbox WHERE run_id={h.literal(run)} ORDER BY event_index")==durable)
   after=v.get(v.path(parking));check(signal+'_no_resurrection',after['counts']['free']==0 and after['stream']['epoch']!=old_epoch)
   reset=v.SSE(parking,oldcursor);streams.append(reset);check(signal+'_old_cursor_reset',(await reset.read())['event']=='reset')
   old_epoch=after['stream']['epoch'];oldcursor=after['stream']['cursor']
  measurements['restart_acknowledged_publication_loss']=0
  # A real TCP proxy interrupts encrypted HTTP/2 bytes, without fabricating gRPC.
  call.cancel();peers=[]
  async def forward(reader,writer):
   rr,ww=await asyncio.open_connection('127.0.0.1',57445);peers.extend([writer,ww])
   async def copy(r,w):
    try:
     while chunk:=await r.read(65536):w.write(chunk);await w.drain()
    finally:w.close()
   await asyncio.gather(copy(reader,ww),copy(rr,writer),return_exceptions=True)
  proxy=await asyncio.start_server(forward,'127.0.0.1',57446)
  oldtarget=h.config['target'];h.config['target']='localhost:57446';proxied=h.channel('rotated');h.config['target']=oldtarget
  call,g=await h.open_call(proxied,target=parking);run=uuid.uuid4().hex;await h.send(call,value(g,run,0));await h.send(call,value(g,run,1,'free'));accepted=v.get(v.path(parking))
  for peer in peers:peer.close()
  proxy.close();await proxy.wait_closed();await asyncio.sleep(3.1)
  check('tcp_partition_free_expires',v.get(v.path(parking))['counts']['free']==0)
  await proxied.close()
  # Pure waiting clients cannot occupy ingest's independent connection pools.
  locks=subprocess.Popen(['podman','exec','-i','parkvision-m3-db','psql','-XAt','-U','postgres','-d',h.args.disposable_database,'-c','BEGIN; LOCK engine_integration.availability_streams IN ACCESS EXCLUSIVE MODE; SELECT pg_sleep(3); COMMIT'],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  await asyncio.sleep(.2)
  v.admin('--integration-admin','transfer','--agent',h.config['agent_id'],'--parking',parking)
  call,g=await h.open_call(c,target=parking);run=uuid.uuid4().hex;start=time.monotonic();receipt=await h.send(call,value(g,run,0));measurements['ingest_during_public_lock_seconds']=time.monotonic()-start
  check('public_projection_lock_does_not_block_ingest',receipt.disposition==h.p.ACCEPTED and measurements['ingest_during_public_lock_seconds']<2)
  locks.communicate(timeout=10);check('public_readiness_recovers',await ready()<10)
  v.admin('--integration-admin','revoke','--agent',h.config['agent_id']);await asyncio.sleep(.5)
  v.get(v.path(parking));v.admin('--integration-admin','compact-identities','--agent',h.config['agent_id'])
  check('retired_inbox_compacted',h.sql(f"SELECT count(*) FROM engine_integration.inbox WHERE parking_id={h.literal(parking)}")=='0')
  check('run_reuse_fences_retained',int(h.sql(f"SELECT count(*) FROM engine_integration.runs WHERE parking_id={h.literal(parking)}"))>0)
  check('public_private_isolation',v.status('/operations/status')==404)
 finally:
  if call:call.cancel()
  for stream in streams:stream.close()
  await c.close();tick.cancel();await asyncio.gather(tick,return_exceptions=True)
 result={'classification':__doc__,'checks':checks,'passed':len(checks),'measurements':measurements};(W/'operations-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
if __name__=='__main__':asyncio.run(main())
