"""M3 public integration regressions on an EXPLICIT disposable live test host.

Uses the accepted private fixture work layout from verify_ingest.py. Owner-only
synthetic catalog mutations are confined to synthetic/m3-* IDs. No field approval.
Pass --work, --disposable-database, --container as for verify_ingest.py. Set
PARKVISION_M3_PUBLIC_URL to the isolated live audience host, and provide offline
owner connections in the environment. Not a production administration workflow.
"""
import asyncio,base64,copy,hashlib,importlib.util,json,os,subprocess,time,uuid,urllib.request,urllib.error
from pathlib import Path
from datetime import datetime,timezone,timedelta
spec=importlib.util.spec_from_file_location('fixture',Path(__file__).with_name('verify_ingest.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
W=h.W;R=Path(__file__).resolve().parents[2];BASE=os.environ['PARKVISION_M3_PUBLIC_URL'].rstrip('/');checks=[];captures=[]
def check(name,value):
 if not value:raise AssertionError(name)
 checks.append(name)
def token(value):return '~'+base64.urlsafe_b64encode(value.encode()).decode().rstrip('=')
def path(parking):return '/api/v1/parkings/'+token(parking)+'/availability'
def get(url):
 with urllib.request.urlopen(BASE+url,timeout=5) as r:return json.load(r)
def status(url):
 try:
  with urllib.request.urlopen(BASE+url,timeout=5) as r:return r.status
 except urllib.error.HTTPError as e:return e.code
def admin(*args):
 p=subprocess.run(['dotnet',str(R/'apps/api/bin/Release/net11.0/ParkVision.Api.dll'),*args],cwd=R,env=os.environ,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
 if p.returncode:raise RuntimeError(p.stdout)
def proof():
 p=W/'backend-clock.json';tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps({'observed_at_utc':datetime.now(timezone.utc).isoformat(),'uncertainty_ms':0}));tmp.replace(p)
class SSE:
 def __init__(self,parking,cursor=None,after=None):
  headers={'Accept':'text/event-stream'}
  if cursor is not None:headers['Last-Event-ID']=cursor
  self.r=urllib.request.urlopen(urllib.request.Request(BASE+path(parking)+'/stream'+('' if after is None else '?after='+after),headers=headers),timeout=15)
 def next(self):
  event={};data=[]
  while True:
   line=self.r.readline(8*1024**2+1025)
   if not line:raise ConnectionError('SSE closed')
   if line in (b'\n',b'\r\n'):
    if not event and not data:continue
    event['data']=json.loads(b''.join(data)) if data else None;captures.append(event);return event
   if line.startswith(b'event:'):event['event']=line[6:].strip().decode()
   if line.startswith(b'id:'):event['id']=line[3:].strip().decode()
   if line.startswith(b'data:'):data.append(line[5:].strip())
 async def read(self):return await asyncio.to_thread(self.next)
 def close(self):self.r.close()
def setup(parking):
 original=h.policy['parking_id'];mp=json.loads(Path(h.config['units'][0]['manifest']['path']).with_name('map.json').read_bytes())
 def replace(x):
  if isinstance(x,dict):return{k:replace(v) for k,v in x.items()}
  if isinstance(x,list):return[replace(v) for v in x]
  return parking if x==original else x
 mp=replace(mp);mp['id']=parking+'-map';folder=W/parking.replace('/','_');folder.mkdir(exist_ok=True);mapfile=folder/'map.json';mapfile.write_text(json.dumps(mp))
 settings={'schema_version':1,'audience':'demonstration','classification':'synthetic_fixture','parkings':[{'parking_id':parking,'time_zone':'Europe/Warsaw','address':None,'location':None,'published':True}],'sectors':[],'area_sectors':[]}
 sf=folder/'settings.json';sf.write_text(json.dumps(settings));admin('--import-map','true','--map',str(mapfile),'--settings',str(sf))
 # This fixture is explicitly synthetic; only the audience flag is changed by
 # the disposable owner. No approved_by/approved_at or field decision is written.
 h.sql(f'UPDATE public.parkings SET "Audience"=\'live\',"Published"=true WHERE "Id"={h.literal(parking)}')
 policy=copy.deepcopy(h.policy);policy.update(parking_id=parking,map_id=mp['id'],map_sha256=hashlib.sha256(mapfile.read_bytes()).hexdigest(),source_class='live',mode='rtsp')
 for c in policy['cameras']:c['trust_mode']='qualified'
 pf=folder/'policy.json';pf.write_text(json.dumps(policy));admin('--integration-admin','enroll','--agent',h.config['agent_id'],'--certificate',str(W/'pki/agent.crt'),'--policy',str(pf))
 return policy
async def main():
 original=h.policy;policies=[setup('synthetic/m3-live-a'),setup('synthetic/m3-live-b')];h.policy=policies[0];h.parking=h.policy['parking_id'];parking=h.parking
 async def ticking():
  while True:proof();await asyncio.sleep(.2)
 tick=asyncio.create_task(ticking());streams=[];call=None
 def live(grant,run,index,state='unknown',seconds=3):
  e=h.p.PublicationEnvelope.FromString(h.frozen(grant,run,index,previous=index-1 if index else None).envelope_wire);s=json.loads(e.snapshot_utf8);now=datetime.now(timezone.utc)
  s.update(mode='rtsp',clock_domain='host_utc',as_of=now.isoformat(),published_at=now.isoformat());s.pop('routing',None)
  for c,pin in zip(s['cameras'],e.cameras):
   c['trust_mode']='qualified';c['session_id']+='/'+('a'*32)+'/0';pin.session_id=c['session_id'];c['source_clock'].update(kind='host_utc',coordinator_origin=now.isoformat())
  for row in s['slots']:row.update(state=state,confirmed_available=state=='free',valid_until=(now+timedelta(seconds=seconds)).isoformat() if state in ('free','occupied') else None)
  s['confirmed_free']=len(s['slots']) if state=='free' else 0;e.source_class=h.p.LIVE;e.clock_uncertainty_ms=0;e.snapshot_utf8=json.dumps(s,separators=(',',':')).encode();e.snapshot_sha256=hashlib.sha256(e.snapshot_utf8).digest();return h.pack(e)
 async with h.channel() as channel:
  try:
   call,g=await h.open_call(channel,target=parking);run=uuid.uuid4().hex
   check('starting_committed',(await h.send(call,live(g,run,0))).disposition==h.p.ACCEPTED)
   initial=await asyncio.to_thread(get,path(parking));check('unknown_is_not_free',initial['counts']['free']==0)
   check('free_committed',(await h.send(call,live(g,run,1,'free',2))).disposition==h.p.ACCEPTED)
   sse=await asyncio.to_thread(SSE,parking,initial['stream']['cursor']);streams.append(sse)
   event=await sse.read();check('get_subscribe_race_replays_committed_free',event['event']=='snapshot' and event['data']['counts']['free']==len(h.policy['slots']))
   cursor=event['id'];snap=await asyncio.to_thread(get,path(parking));check('rest_counts_equal_same_rows',snap['counts']['free']==sum(x['qualified'] and x['state']=='free' for x in snap['slots']))
   check('map_and_config_bound',snap['map']['id']==h.policy['map_id'] and snap['configuration_revision']==h.policy['configuration_revision'])
   check('revision_mismatch_409',await asyncio.to_thread(status,path(parking)+'?map_revision=999')==409)
   for word in ['agent_id','session_id','authority_camera_id','certificate','envelope','installation_epoch','backend_instance','generation','rtsp']:
    check('privacy_'+word,word not in json.dumps(snap))
   private_instance=h.sql('SELECT instance FROM engine_integration.installation WHERE singleton');private_epoch=h.sql('SELECT epoch FROM engine_integration.installation WHERE singleton')
   check('public_epoch_independent_of_integration_identity',snap['stream']['epoch'] not in (private_instance,private_epoch) and private_instance not in json.dumps(snap) and private_epoch not in json.dumps(snap))
   check('operations_not_public',await asyncio.to_thread(status,'/operations/status')==404)
   check('independent_parking_unknown',get(path(policies[1]['parking_id']))['counts']['free']==0)
   foreign=await asyncio.to_thread(SSE,policies[1]['parking_id'],cursor);streams.append(foreign);event=await foreign.read();check('foreign_scope_cursor_reset',event['event']=='reset' and event['data']['reason']=='invalid_cursor')
   bad=await asyncio.to_thread(SSE,parking,'not-a-cursor');streams.append(bad);check('malformed_cursor_reset',(await bad.read())['event']=='reset')
   await asyncio.sleep(2.1)
   expired=await asyncio.to_thread(get,path(parking));check('exclusive_expiry_get_without_publication',expired['counts']['free']==0 and all(not x['qualified'] for x in expired['slots']))
   event=await sse.read();check('slot_expiry_sse_without_new_source',event['event']=='snapshot' and event['data']['counts']['free']==0)
   resume=await asyncio.to_thread(SSE,parking,initial['stream']['cursor']);streams.append(resume);event=await resume.read();check('expired_replay_never_free',event['event']=='snapshot' and event['data']['counts']['free']==0)
   # Header precedence: bad after must not replace a valid Last-Event-ID.
   precedence=await asyncio.to_thread(SSE,parking,cursor,'bad-after');streams.append(precedence);check('last_event_id_precedes_after',(await precedence.read())['event']=='snapshot')
   check('occupied_committed',(await h.send(call,live(g,run,2,'occupied',3))).disposition==h.p.ACCEPTED)
   event=await sse.read();check('live_sequential_snapshot',event['event']=='snapshot' and event['data']['counts']['occupied']==len(h.policy['slots']))
   before=event['data']['stream']['sequence'];item=live(g,run,3,'free',3);check('new_free_committed',(await h.send(call,item)).disposition==h.p.ACCEPTED)
   await asyncio.sleep(.35);free=await asyncio.to_thread(get,path(parking));before=free['stream']['sequence'];check('exact_retry_duplicate',(await h.send(call,item)).disposition==h.p.DUPLICATE)
   check('duplicate_no_new_public_version',(await asyncio.to_thread(get,path(parking)))['stream']['sequence']==before)
   request=h.p.WithdrawRequest(request_id=uuid.uuid4().hex,agent_id=h.config['agent_id'],installation_epoch=h.config['installation_epoch'],parking_id=parking,fencing_generation=g.fencing_generation,lease_id=g.lease_id,agent_session_id=g.agent_session_id,run_id=run,reason=h.p.OPERATOR_STOP)
   receipt=await h.rpc.AgentControlStub(channel).Withdraw(request);check('durable_withdrawal',receipt.disposition==h.p.WITHDRAWN)
   withdrawn=await asyncio.to_thread(get,path(parking));check('withdrawal_rest_unknown',withdrawn['counts']['free']==0)
   # Existing stream can have one older version queued; advance by sequence.
   while True:
    event=await sse.read()
    if event['event']=='reset':break
    if int(event['data']['stream']['sequence'])>=int(withdrawn['stream']['sequence']):break
   check('withdrawal_sse_reset_or_unknown',event['event']=='reset' or event['data']['counts']['free']==0)
   await asyncio.sleep(.35)
   check('outbox_checkpoint_cleanup',h.sql(f"SELECT count(*) FROM engine_integration.outbox WHERE parking_id={h.literal(parking)}")=='0')
   check('correction_context_survives_cleanup',int(h.sql(f"SELECT count(*) FROM engine_integration.history_source_context WHERE parking_id={h.literal(parking)}"))>0)
   check('runtime_has_no_catalog_dml',h.sql("SELECT has_table_privilege('parkvision_ingest','public.parkings','UPDATE')")=='f')
   # Force a replay retention floor, with checkpoint and deletion in one owner
   # transaction. This is a fault fixture, not a time-only production cleanup.
   h.sql(f"BEGIN; UPDATE engine_integration.availability_streams SET floor=sequence-1 WHERE parking_id={h.literal(parking)}; DELETE FROM engine_integration.availability_changes WHERE parking_id={h.literal(parking)} AND sequence<(SELECT sequence FROM engine_integration.availability_streams WHERE parking_id={h.literal(parking)}); COMMIT")
   old=await asyncio.to_thread(SSE,parking,initial['stream']['cursor']);streams.append(old);check('out_of_window_resync',(await old.read())['event']=='reset')
   h.sql(f'UPDATE public.parkings SET "Published"=false WHERE "Id"={h.literal(parking)}');check('unpublished_404',await asyncio.to_thread(status,path(parking))==404)
  finally:
   for stream in streams:stream.close()
   if call:call.cancel()
   tick.cancel();await asyncio.gather(tick,return_exceptions=True)
 result={'classification':__doc__,'checks':checks,'passed':len(checks),'sse':captures}
 (W/'availability-result.json').write_text(json.dumps(result,indent=2));print(json.dumps({'passed':len(checks),'checks':checks},indent=2))
if __name__=='__main__':asyncio.run(main())
