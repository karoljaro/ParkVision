"""M4 typed operator control and activation fencing over real HTTPS/gRPC/PostGIS.

A synthetic protocol peer is used, not CV/Engine qualification. The existing
Agent wire contracts are exercised without GPU, WAN, soak or transport redesign.
Run after verify_management.py, using the Agent's pinned Python environment.
"""
import argparse,asyncio,base64,copy,hashlib,http.cookiejar,json,os,ssl,subprocess,urllib.error,urllib.request,uuid
from datetime import datetime,timezone,timedelta
from pathlib import Path
import grpc
from parkvision_agent import integration_pb2 as p
from parkvision_agent import integration_pb2_grpc as rpc
ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--work',type=Path,required=True);ap.add_argument('--base-url',required=True);ap.add_argument('--grpc-target',required=True);ap.add_argument('--live',action='store_true');ap.add_argument('--container',required=True);ap.add_argument('--disposable-database',required=True);a=ap.parse_args()
if not a.disposable_database.endswith('_m4'):raise SystemExit('Explicit disposable _m4 DB required')
R=Path(__file__).resolve().parents[2];W=a.work;E=W/'evidence';PKI=W/'pki';prior=json.loads((E/'management-result.json').read_bytes());parking=prior['parking_id'];epoch='b599b939-1f30-4c16-b2fa-1f38498e5bd4';agent='m4-synthetic-agent';checks=[]
def check(n,v):
 if not v:raise AssertionError(n)
 checks.append(n)
def literal(s):return "'"+s.replace("'","''")+"'"
def sql(query,fail=False):
 pod=['podman']
 if os.environ.get('CONTAINER_HOST'):pod+=['--remote','--url',os.environ['CONTAINER_HOST']]
 result=subprocess.run(pod+['exec','-i',a.container,'psql','-XAtq','-v','ON_ERROR_STOP=1','-U','postgres','-d',a.disposable_database],input=query,text=True,capture_output=True)
 if fail:return result.returncode!=0
 if result.returncode:raise RuntimeError(result.stderr)
 return result.stdout.strip()
def token(s):return '~'+base64.urlsafe_b64encode(s.encode()).decode().rstrip('=')
path='/api/v1/operator/parkings/'+token(parking)
jar=http.cookiejar.CookieJar();opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar),urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(PKI/'server.crt'))));csrf=None

def http(method,url,body=None,etag=None,key=None,status=200):
 headers={'Origin':a.base_url,'Content-Type':'application/json'}
 if csrf:headers['X-CSRF-TOKEN']=csrf
 if etag:headers['If-Match']=etag
 if key:headers['Idempotency-Key']=key
 request=urllib.request.Request(a.base_url+url,data=json.dumps(body,ensure_ascii=False,separators=(',',':')).encode() if body is not None else None,headers=headers,method=method)
 try:r=opener.open(request,timeout=20)
 except urllib.error.HTTPError as error:r=error
 data=json.loads(r.read())
 if r.status!=status:raise AssertionError(f'{method} {url}: {r.status} != {status}: {data}')
 return data

def write(method,url,body,etag=None,status=200):return http(method,url,body,etag,uuid.uuid4().hex,status)
csrf=http('GET','/api/v1/auth/csrf')['token'];http('POST','/api/v1/auth/login',dict(username='admin',password=os.environ['PARKVISION_TEST_ADMIN_PASSWORD']));csrf=http('GET','/api/v1/auth/csrf')['token']
if a.live:
 prior=copy.deepcopy(prior);newid='synthetic-m4-live/'+uuid.uuid4().hex;oldid=prior['parking_id'];prior['parking_id']=newid;prior['map']['id']='synthetic-m4-live-map-'+uuid.uuid4().hex
 prior['map']['parkings']=[dict(id=newid,name='Synthetic M4 LIVE protocol fixture, no CV qualification')]
 for group in ['areas','slots','cameras']:
  for row in prior['map'][group]:row['parking_id']=newid
 prior['settings']['audience']='live';prior['settings']['classification']='operator_reviewed';prior['settings']['parkings'][0]['parking_id']=newid
 parking=newid;path='/api/v1/operator/parkings/'+token(parking)
 created=write('POST','/api/v1/admin/parkings',dict(id=parking,name='Synthetic live protocol fixture',time_zone='Etc/UTC',address=None,location=None,audience='live'))
 for revision in [1,2]:
  source=copy.deepcopy(prior['map']);source['revision']=revision
  if revision==2:
   removed=source['slots'].pop()['id'];source['features']=[f for f in source['features'] if f.get('slot_id')!=removed]
   for camera in source['cameras']:camera['projections']=[x for x in camera['projections'] if x['slot_id']!=removed]
  request=dict(source_utf8=json.dumps(source,ensure_ascii=False,separators=(',',':')),settings_utf8=json.dumps(prior['settings'],separators=(',',':')))
  tag=http('GET',path)['etag'];draft=write('POST',path+'/drafts',request,tag);write('POST',path+'/drafts/'+draft['id']+'/approve',dict(sha256=draft['sha256'],comment='Synthetic protocol-only fixture; no real source/operator/field approval.'),draft['etag']);write('POST',path+'/deployments',dict(draft_id=draft['id'],sha256=draft['sha256']),tag)
mp=prior['map'];mp['revision']=2;removed=mp['slots'].pop()['id'];mp['features']=[f for f in mp['features'] if f.get('slot_id')!=removed]
for c in mp['cameras']:c['projections']=[x for x in c['projections'] if x['slot_id']!=removed]
maphash=sql('SELECT "SourceSha256" FROM public.map_revisions WHERE "Id"='+literal(mp['id'])+' AND "Revision"=2')
policy=dict(parking_id=parking,map_id=mp['id'],map_revision=2,map_sha256=maphash,configuration_revision=2,mode='offline',source_class='demonstration',cameras=[dict(camera_id=c['camera_id'],trust_mode='demonstration',revision=c['configuration_revision'],sha256=c['configuration_sha256']) for c in mp['cameras']],slots=[dict(slot_id=s['id'],authority_camera_id=next((c['camera_id'] for c in mp['cameras'] if any(x['slot_id']==s['id'] for x in c['projections'])),None)) for s in mp['slots']])

if a.live:
 policy['mode']='rtsp';policy['source_class']='live'
 for camera in policy['cameras']:camera['trust_mode']='qualified'
pp=E/'synthetic-runtime-policy.json';pp.write_text(json.dumps(policy,ensure_ascii=False))
env=os.environ.copy();admincs=os.environ['PARKVISION_TEST_ADMIN_CONNECTION'];env['ConnectionStrings__Catalog']=admincs;env['ConnectionStrings__IntegrationAdmin']=admincs;env['Logging__LogLevel__Default']='Warning'
r=subprocess.run(['dotnet',str(R/'apps/api/bin/Release/net11.0/ParkVision.Api.dll'),'--integration-admin','enroll','--agent',agent,'--certificate',str(PKI/'agent.crt'),'--policy',str(pp)],cwd=R,env=env,capture_output=True,text=True)
(E/'enroll-runtime.log').write_text(r.stdout+r.stderr)
if r.returncode:raise RuntimeError(r.stderr[-2000:])
manifest=hashlib.sha256(b'synthetic pre-provisioned control manifest; no Engine execution').hexdigest();park=http('GET',path)
bad=copy.deepcopy(policy);bad['map_revision']=1
write('PUT',path+'/runtime-binding',dict(agent_id=agent,manifest_sha256=manifest,policy=bad),park['etag'],422)
binding=write('PUT',path+'/runtime-binding',dict(agent_id=agent,manifest_sha256=manifest,policy=policy),park['etag']);check('runtime_binding_current_approved_catalog',binding['configuration_revision']==2)

def frozen(grant,run,index):
 now=datetime.now(timezone.utc);effective=now if a.live else datetime(2000,1,1,tzinfo=timezone.utc)+timedelta(seconds=index)
 if a.live:(W/'clock-proof.json').write_text(json.dumps(dict(uncertainty_ms=1,observed_at_utc=now.isoformat())))
 snapshot=json.loads((R/'contracts/engine-source/v2/fixtures/runtime.snapshot.json').read_bytes());snapshot.pop('routing',None)
 snapshot.update(run_id=run,publication=dict(run_id=run,event_index=str(index)),map_id=policy['map_id'],map_revision=2,mode=policy['mode'],clock_domain='host_utc' if a.live else 'controlled_replay',as_of=effective.isoformat(),published_at=now.isoformat(),confirmed_free=0)
 snapshot['slots']=[dict(parking_id=parking,slot_id=s['slot_id'],state='unknown',confirmed_available=False,valid_until=None,authority_camera_id=s['authority_camera_id'],estimate=None) for s in policy['slots']]
 template=snapshot['cameras'][0];snapshot['cameras']=[]
 e=p.PublicationEnvelope(envelope_version=1,installation_epoch=epoch,agent_id=agent,parking_id=parking,fencing_generation=grant.fencing_generation,lease_id=grant.lease_id,agent_session_id=grant.agent_session_id,run_id=run,event_index=index,map=p.Pin(id=mp['id'],revision=2,sha256=bytes.fromhex(maphash)),forwarded_at_utc=now.isoformat(),source_class=p.LIVE if a.live else p.DEMONSTRATION,source_kind='parkvision_multi_camera')
 for c in policy['cameras']:
  camera=copy.deepcopy(template);camera.update(parking_id=parking,camera_id=c['camera_id'],trust_mode=c['trust_mode']);camera['source_clock']['kind']='host_utc' if a.live else 'pts';camera['session_id']=f"multi/{run}/{hashlib.sha256((str(len(parking))+':'+parking+c['camera_id']).encode()).hexdigest()}/0";
  if a.live:camera['session_id']+='/'+run+'/0'
  snapshot['cameras'].append(camera)
  e.cameras.add(camera=p.CameraKey(parking_id=parking,camera_id=c['camera_id']),session_id=camera['session_id'],configuration=p.Pin(id=c['camera_id'],revision=c['revision'],sha256=bytes.fromhex(c['sha256'])))
 
 if a.live and index:
  slot=next(s for s in snapshot['slots'] if s['authority_camera_id']);slot.update(state='free',confirmed_available=True,valid_until=(now+timedelta(seconds=5)).isoformat());snapshot['confirmed_free']=1
 raw=json.dumps(snapshot,ensure_ascii=False,separators=(',',':')).encode();e.snapshot_utf8=raw;e.snapshot_sha256=hashlib.sha256(raw).digest();e.source_event.CopyFrom(p.SourceEvent(event_type='runtime_started' if index==0 else 'observation',journal_record_sha256=hashlib.sha256(b'synthetic M4 protocol record').digest()))
 if index:e.previous_observed_index=index-1;e.source_event.camera.CopyFrom(e.cameras[0].camera);e.source_event.bundle_sequence=index;e.source_event.source_sequence=index
 
 if a.live:e.clock_uncertainty_ms=1
 wire=e.SerializeToString();return p.FrozenPublication(envelope_wire=wire,envelope_sha256=hashlib.sha256(wire).digest())

async def main():
 credentials=grpc.ssl_channel_credentials((PKI/'server.crt').read_bytes(),(PKI/'agent.key').read_bytes(),(PKI/'agent.crt').read_bytes())
 async with grpc.aio.secure_channel(a.grpc_target,credentials) as channel:
  control=rpc.AgentControlStub(channel).Connect(timeout=120);await control.write(p.ControlAgentFrame(hello=p.ControlHello(agent_id=agent,installation_epoch=epoch)))
  command=await asyncio.to_thread(write,'POST',path+'/commands',dict(kind='start',agent_id=agent,manifest_sha256=manifest),park['etag'])
  received=await asyncio.wait_for(control.read(),5);check('typed_command_grpc_pin_scope',received.command_id==command['id'] and received.kind==p.START and received.parking_id==parking and received.desired_revision==manifest and not received.request)
  await control.write(p.ControlAgentFrame(result=p.CommandResult(command_id=received.command_id,parking_id=parking,fencing_generation=received.fencing_generation,status='APPLIED')))
  for _ in range(50):
   status=await asyncio.to_thread(http,'GET',path+'/commands/'+received.command_id)
   if status['status']=='applied':break
   await asyncio.sleep(.05)
  check('grpc_command_result_durable_http_status',status['status']=='applied')
  ingest=rpc.PublicationIngestStub(channel).Connect(timeout=120);await ingest.write(p.AgentFrame(open=p.OpenSession(agent_id=agent,parking_id=parking,installation_epoch=epoch,transport_version=1)));grant=(await ingest.read()).grant;check('new_grant_matches_start_generation',grant.fencing_generation==received.fencing_generation)
  run=uuid.uuid4().hex;publication=frozen(grant,run,0);await ingest.write(p.AgentFrame(publication=publication));receipt=(await ingest.read()).receipt;check('actual_ingest_durable_ack',receipt.disposition==p.ACCEPTED and receipt.HasField('commit_sequence'))
  await ingest.write(p.AgentFrame(publication=publication));dup=(await ingest.read()).receipt;check('durable_duplicate_preserves_sequence',dup.disposition==p.DUPLICATE and dup.commit_sequence==receipt.commit_sequence)
  if a.live:
   await ingest.write(p.AgentFrame(publication=frozen(grant,run,1)));free_receipt=(await ingest.read()).receipt;check('synthetic_live_free_accepted',free_receipt.disposition==p.ACCEPTED)
   current_free=await asyncio.to_thread(http,'GET','/api/v1/parkings/'+token(parking)+'/availability');check('synthetic_live_free_visible_before_activation',current_free['counts']['free']==1)
  check('projection_persisted_before_activation',await asyncio.to_thread(sql,'SELECT count(*) FROM engine_integration.current_state WHERE parking_id='+literal(parking))=='1')
  mp3=copy.deepcopy(mp);mp3['revision']=3;settings=prior['settings'];request=dict(source_utf8=json.dumps(mp3,ensure_ascii=False,separators=(',',':')),settings_utf8=json.dumps(settings,separators=(',',':')))
  current=await asyncio.to_thread(http,'GET',path);draft=await asyncio.to_thread(write,'POST',path+'/drafts',request,current['etag']);await asyncio.to_thread(write,'POST',path+'/drafts/'+draft['id']+'/approve',dict(sha256=draft['sha256'],comment='Synthetic protocol-only revision 3; no field approval.'),draft['etag'])
  # Inject after importer fence/catalog/history changes but before outer COMMIT.
  await asyncio.to_thread(sql,"CREATE FUNCTION management.m4_fail_deployment() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic rollback point'; END $$; CREATE TRIGGER m4_fail BEFORE INSERT ON management.\"Deployments\" FOR EACH ROW EXECUTE FUNCTION management.m4_fail_deployment()")
  try:await asyncio.to_thread(write,'POST',path+'/deployments',dict(draft_id=draft['id'],sha256=draft['sha256']),current['etag'],500)
  finally:await asyncio.to_thread(sql,'DROP TRIGGER m4_fail ON management."Deployments"; DROP FUNCTION management.m4_fail_deployment()')
  check('failed_activation_rolls_back_fence_catalog_history',await asyncio.to_thread(sql,'SELECT p."ConfigurationRevision"||\'|\'||a.status||\'|\'||(SELECT count(*) FROM engine_integration.current_state WHERE parking_id=p."Id")||\'|\'||(SELECT count(*) FROM public.map_revisions WHERE "Id"='+literal(mp['id'])+' AND "Revision"=3) FROM public.parkings p JOIN engine_integration.authority a ON a.parking_id=p."Id" WHERE p."Id"='+literal(parking))=='2|active|1|0')
  before=await asyncio.to_thread(http,'GET','/api/v1/parkings/'+token(parking)+'/availability');cursor=before['stream']['cursor']
  operation=await asyncio.to_thread(write,'POST',path+'/deployments',dict(draft_id=draft['id'],sha256=draft['sha256']),current['etag']);check('configuration_3_activated',operation['configuration_revision']==3)
  check('activation_atomically_withdraws_runtime_projection',await asyncio.to_thread(sql,'SELECT count(*) FROM engine_integration.current_state WHERE parking_id='+literal(parking))=='0')
  await ingest.write(p.AgentFrame(publication=frozen(grant,run,1)));rejected=(await ingest.read()).receipt;check('old_generation_fenced_after_configuration_commit',rejected.disposition==p.FENCED)
  after=await asyncio.to_thread(http,'GET','/api/v1/parkings/'+token(parking)+'/availability');check('public_state_uses_new_revision_no_old_free',after['configuration_revision']==3 and after['counts']['free']==0 and all(not s['qualified'] and s.get('estimate') is None for s in after['slots']))
  # Existing SSE cursor must reconcile the revision, never replay old evidence.
  def sse():
   r=opener.open(urllib.request.Request(a.base_url+'/api/v1/parkings/'+token(parking)+'/availability/stream?after='+urllib.parse.quote(cursor)),timeout=5)
   data=b''
   while not data.endswith(b'\n\n'):data+=r.read(1)
   r.close();return data.decode()
  event=await asyncio.to_thread(sse);check('sse_map_change_reset_after_activation','event: map_changed' in event or 'event: reset' in event)
  await asyncio.to_thread(write,'POST',path+'/commands',dict(kind='start',agent_id=agent,manifest_sha256=manifest),(await asyncio.to_thread(http,'GET',path))['etag'],409)
  ingest.cancel();control.cancel()
 result=dict(classification=__doc__,passed=len(checks),checks=checks);(E/('runtime-live-result.json' if a.live else 'runtime-result.json')).write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
asyncio.run(main())
