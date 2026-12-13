"""M4 fix regression: real HTTPS/PostGIS/mTLS Agent and unchanged CPU Engine.

Only a NEW disposable DB. Copies geometry into synthetic IDs; never approves a
real parking. Requires provisioned test PKI, an installed accepted Engine and a
local source profile. Results contain no passwords, cookies or password hashes.
"""
import argparse,asyncio,base64,copy,hashlib,http.cookiejar,json,os,ssl,subprocess,time,urllib.error,urllib.request,uuid
from datetime import datetime,timezone
from pathlib import Path
from parkvision_agent.config import load
from parkvision_agent.runtime import Agent
from parkvision.labelme_configuration import load_labelme_configuration
from parkvision.spatial.model import map_from_camera

ap=argparse.ArgumentParser(description=__doc__)
ap.add_argument('--work',type=Path,required=True);ap.add_argument('--source-profile',type=Path,required=True);ap.add_argument('--engine-python',required=True);ap.add_argument('--container',required=True);ap.add_argument('--disposable-database',required=True);ap.add_argument('--base-url',required=True);ap.add_argument('--grpc-target',required=True);ap.add_argument('--api-container',help='Optional own disposable parkvision-m4-fixes-api-* container for restart regression')
a=ap.parse_args()
if not a.disposable_database.endswith('_m4'):raise SystemExit('Explicit disposable _m4 DB required')
R=Path(__file__).resolve().parents[2];W=a.work;E=W/'evidence';E.mkdir(parents=True,exist_ok=True);checks=[];prefix=uuid.uuid4().hex[:8];parking='m4-fix-'+prefix;agent_id='m4-reconcile-'+prefix

def check(name,condition):
 if not condition:raise AssertionError(name)
 checks.append(name)
 print('PASS '+name,flush=True)
def lit(s):return "'"+s.replace("'","''")+"'"
def sql(query,fail=False):
 pod=['podman']
 if os.environ.get('CONTAINER_HOST'):pod+=['--remote','--url',os.environ['CONTAINER_HOST']]
 r=subprocess.run(pod+['exec','-i',a.container,'psql','-XAtq','-v','ON_ERROR_STOP=1','-U','postgres','-d',a.disposable_database],input=query,text=True,capture_output=True)
 if fail:return r.returncode!=0
 if r.returncode:raise RuntimeError(r.stderr)
 return r.stdout.strip()
def token(s):return '~'+base64.urlsafe_b64encode(s.encode()).decode().rstrip('=')
class Client:
 def __init__(self):
  self.jar=http.cookiejar.CookieJar();self.csrf=None
  self.opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar),urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(W/'pki/server.crt'))))
 def call(self,method,path,body=None,etag=None,key=None,status=200,raw=None,media='application/json'):
  headers={'Origin':a.base_url,'Accept':'application/json','Content-Type':media}
  if self.csrf:headers['X-CSRF-TOKEN']=self.csrf
  if etag:headers['If-Match']=etag
  if key:headers['Idempotency-Key']=key
  request=urllib.request.Request(a.base_url+path,data=raw if raw is not None else (encode(body) if body is not None else None),headers=headers,method=method)
  try:r=self.opener.open(request,timeout=25)
  except urllib.error.HTTPError as error:r=error
  payload=r.read();result=json.loads(payload) if payload else None
  if r.status!=status:raise AssertionError(f'{method} {path}: {r.status} != {status}: {result}')
  return result
 def write(self,method,path,body=None,etag=None,key=None,status=200):return self.call(method,path,body,etag,key or uuid.uuid4().hex,status)
 def refresh(self):self.csrf=self.call('GET','/api/v1/auth/csrf')['token']
 def login(self,name,password):
  self.refresh();self.call('POST','/api/v1/auth/login',dict(username=name,password=password));self.refresh()
def encode(doc):return json.dumps(doc,ensure_ascii=False,separators=(',',':')).encode()
admin=Client();admin.login('admin',os.environ['PARKVISION_TEST_ADMIN_PASSWORD'])
path='/api/v1/operator/parkings/'+token(parking)
park=admin.write('POST','/api/v1/admin/parkings',dict(id=parking,name='Synthetic M4 reconcile only',time_zone='UTC',address=None,location=None,audience='demonstration'))
password='Synthetic-M4-Credential42!';key=uuid.uuid4().hex;body=dict(username='fix-'+prefix,password=password,administrator=False)
u=admin.write('POST','/api/v1/admin/users',body,key=key)
check('credential_create_retry',admin.write('POST','/api/v1/admin/users',body,key=key)==u)
admin.write('POST','/api/v1/admin/users',dict(body,password=password+'changed'),key=key,status=409)
reset={'new_password':'Synthetic-M4-Reset42!'};resetkey=uuid.uuid4().hex
reset_result=admin.write('POST','/api/v1/admin/users/'+u['id']+'/password',reset,u['etag'],key=resetkey)
check('credential_reset_retry',admin.write('POST','/api/v1/admin/users/'+u['id']+'/password',reset,u['etag'],key=resetkey)==reset_result)
fingerprint=sql('SELECT "Fingerprint" FROM management."Receipts" WHERE "Key"='+lit(resetkey))
check('no_fast_password_verifier',fingerprint.startswith('hmac-v2:') and fingerprint!=hashlib.sha256(encode(reset)).hexdigest())
check('receipt_does_not_contain_plaintext',sql('SELECT count(*) FROM management."Receipts" WHERE "Key"='+lit(resetkey)+' AND ("Response" LIKE '+lit('%'+reset['new_password']+'%')+' OR "Fingerprint" LIKE '+lit('%'+reset['new_password']+'%')+')')=='0')
c=Client();c.login(body['username'],reset['new_password']);clone=Client()
for cookie in c.jar:clone.jar.set_cookie(copy.copy(cookie))
c.call('POST','/api/v1/auth/logout');clone.call('GET','/api/v1/auth/me',status=401);c.call('GET','/api/v1/auth/me',status=401)
check('copied_ticket_revoked_after_logout',True)
problem=admin.call('POST',path+'/drafts/validate',raw=b'{}',media='text/plain',status=415)
check('415_problem_details',problem['code']=='unsupported_media_type' and bool(problem['trace_id']))
# Local trusted source profile; only configuration/map bytes and safe selectors travel remotely.
base=json.loads(a.source_profile.read_bytes());camera=base['cameras'][0];camera_id=camera['camera_id'];base['cameras']=[camera];base['mode']='paced'
configuration=json.loads(Path(camera['configuration']['path']).read_bytes());configuration['parkvision'].update(parking_id=parking,parking_name='Synthetic M4 fixture')
local=W/('unit-'+prefix);local.mkdir(mode=0o700)
configuration['imagePath']='reference.png'
(local/'reference.png').write_bytes(Path(camera['reference']['path']).read_bytes())
camera['reference']['path']=str(local/'reference.png')
def pinned(file,data):
 file.write_bytes(data);return dict(path=str(file),sha256=hashlib.sha256(data).hexdigest())
def geometry(revision):
 cfg=copy.deepcopy(configuration);cfg['parkvision']['revision']=revision
 if revision>=2:cfg['shapes'][0]['points'][0][0]+=revision
 if revision>=3:cfg['shapes'].pop()
 raw=encode(cfg);file=local/f'geometry-{revision}.json';pin=pinned(file,raw)
 setup=load_labelme_configuration(file,Path(camera['reference']['path']),reviewed_annotation_sha256=pin['sha256'])
 spatial=map_from_camera(setup,camera_id,pin['sha256'],map_id='m4-map-'+prefix,area_id='m4-area',frame=dict(id='pixels',kind='image',units='pixel',axes='x_right_y_down',reference='synthetic M4 regression'))
 spatial['revision']=revision
 return raw,spatial,pin
raw,spatial,pin=geometry(1);camera['configuration']=dict(pin,kind='labelme');camera['device']='cpu';camera['sample_hz']=0.2
base['map']=pinned(local/'map-base.json',encode(spatial));base['authorities']=[dict(parking_id=parking,slot_id=s['id'],camera_id=camera_id) for s in spatial['slots']]
profile=pinned(local/'manifest-base.json',encode(base));profile_hash=profile['sha256']
settings=dict(schema_version=1,audience='demonstration',classification='synthetic_fixture',parkings=[dict(parking_id=parking,time_zone='UTC',address=None,location=None,published=True)],sectors=[],area_sectors=[])
# Enroll a certificate only. Queue supplies the exact approved parking policy.
subprocess.run(['openssl','req','-newkey','rsa:2048','-nodes','-keyout',str(local/'agent.key'),'-out',str(local/'agent.csr'),'-subj','/CN='+agent_id],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
(local/'agent.ext').write_text('basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=clientAuth\n')
subprocess.run(['openssl','x509','-req','-in',str(local/'agent.csr'),'-CA',str(W/'pki/server.crt'),'-CAkey',str(W/'pki/server.key'),'-set_serial','0x'+uuid.uuid4().hex,'-out',str(local/'agent.crt'),'-days','1','-extfile',str(local/'agent.ext')],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
(local/'agent.key').chmod(0o600)
cert_der=ssl.PEM_cert_to_DER_cert((local/'agent.crt').read_text());cert_hash=hashlib.sha256(cert_der).hexdigest()
sql('INSERT INTO engine_integration.enrollments(certificate_sha256,agent_id,certificate_not_after) VALUES('+lit(cert_hash)+','+lit(agent_id)+",clock_timestamp()+interval '1 hour')")
config=dict(agent_id=agent_id,installation_epoch='b599b939-1f30-4c16-b2fa-1f38498e5bd4',target=a.grpc_target,ca=str(W/'pki/server.crt'),certificate=str(local/'agent.crt'),private_key=str(local/'agent.key'),state=str(local/'state'),clock_proof=str(W/'clock-proof.json'),units=[dict(parking_id=parking,manifest=profile,engine_python=a.engine_python)])
configfile=local/'agent.json';configfile.write_bytes(encode(config));agent=None;running=None

def prepare(revision,bad_profile=False):
 raw,mp,_=geometry(revision);tag=admin.call('GET',path)['etag']
 draft=admin.write('POST',path+'/drafts',dict(source_utf8=encode(mp).decode(),settings_utf8=encode(settings).decode()),tag)
 dp=path+'/drafts/'+draft['id']
 package=dict(agent_id=agent_id,source_profile_sha256='0'*64 if bad_profile else profile_hash,mode='paced',source_class='demonstration',cameras=[dict(camera_id=camera_id,configuration_kind='labelme',trust_mode='demonstration',configuration_utf8=raw.decode())],slots=[dict(slot_id=s['id'],authority_camera_id=camera_id) for s in mp['slots']])
 draft=admin.write('PUT',dp+'/runtime-package',package,draft['etag'])
 admin.write('POST',dp+'/approve',dict(sha256=draft['sha256'],comment='Synthetic regression; no field approval'),draft['etag'],status=422)
 approved=admin.write('POST',dp+'/approve',dict(sha256=draft['sha256'],runtime_package_sha256=draft['runtime_package']['sha256'],comment='Synthetic regression only; no field approval'),draft['etag'])
 admin.write('PUT',dp+'/runtime-package',package,draft['etag'],status=409)
 check('approved_package_immutable_'+str(revision),sql('UPDATE management.draft_packages SET wire=wire WHERE draft_id='+lit(draft['id'])+'::uuid',fail=True))
 deployment=admin.write('POST',path+'/deployments',dict(draft_id=draft['id'],sha256=draft['sha256']),tag)
 check('catalog_commit_is_not_observed_active_'+str(revision),deployment['catalog_status']=='active' and deployment['status']=='reconciling' and deployment['observed'] is None)
 return deployment,mp

async def operation(deployment,status,timeout=35):
 end=time.monotonic()+timeout
 while time.monotonic()<end:
  result=await asyncio.to_thread(admin.call,'GET',path+'/operations/'+deployment['id'])
  if result['status']==status:return result
  await asyncio.sleep(.2)
 raise AssertionError('operation did not reach '+status+': '+str(result))
async def main():
 global agent,running
 done=asyncio.Event()
 async def clock():
  while not done.is_set():
   (W/'clock-proof.json').write_bytes(encode(dict(uncertainty_ms=1,observed_at_utc=datetime.now(timezone.utc).isoformat())))
   await asyncio.sleep(.5)
 clocktask=asyncio.create_task(clock())
 try:
  doc,units=load(configfile);agent=await Agent.create(doc,units);running=asyncio.create_task(agent.run())
  bad,_=await asyncio.to_thread(prepare,1,True)
  bad=await operation(bad,'activation_failed');check('agent_rejects_profile_pin_and_never_active',bad['observed'] is None)
  first,mp=await asyncio.to_thread(prepare,2)
  first=await operation(first,'active')
  observed=first['observed'];check('real_engine_matching_observed_after_durable_ack',observed['package_sha256']==first['desired']['package_sha256'] and observed['generation']==first['desired']['generation'] and int(observed['commit_sequence'])>0)
  runner=agent.runners[parking];check('new_manifest_selected_without_agent_restart',runner.unit.manifest_hash!=profile_hash and runner.supervisor.alive() and runner.unit.spatial['revision']==2)
  oldrun=observed['run_id'];oldgen=observed['generation'];oldpub=runner.publication
  second,mp=await asyncio.to_thread(prepare,3)
  check('activation_withdraws_old_state_immediately',sql('SELECT count(*) FROM engine_integration.current_state WHERE parking_id='+lit(parking))=='0')
  second=await operation(second,'active');check('revision_switch_fresh_run_and_generation',second['observed']['run_id']!=oldrun and int(second['observed']['generation'])>int(oldgen))
  check('memberships_match_new_geometry',int(sql('SELECT count(*) FROM public.slot_memberships WHERE "ParkingId"='+lit(parking)+' AND "ConfigurationRevision"='+str(second['configuration_revision'])))==len(mp['slots']))
  check('old_deployment_is_superseded',admin.call('GET',path+'/operations/'+first['id'])['status']=='superseded')
  check('old_authority_cannot_resume',not oldpub.call.done() or runner.publication.grant.fencing_generation>oldpub.grant.fencing_generation)
  # Audit observed is appended by ingest; never trust a standalone client status.
  check('observed_audited',int(sql('SELECT count(*) FROM management."Audit" WHERE "ParkingId"='+lit(parking)+" AND \"Action\"='configuration_observed' AND \"Outcome\"='matched'"))>=2)
  # An explicit stop must suppress automatic recovery. Start requeues a fresh package target.
  park=admin.call('GET',path);admin.write('POST',path+'/commands',dict(agent_id=agent_id,kind='stop',manifest_sha256=second['desired']['package_sha256']),park['etag'])
  await operation(second,'inactive');await asyncio.sleep(2.2)
  check('stop_not_restarted_by_recovery',admin.call('GET',path+'/operations/'+second['id'])['status']=='inactive')
  retry=admin.write('POST',path+'/deployments/'+second['id']+'/reconcile',None,park['etag'])
  active=await operation(retry,'active');check('explicit_retry_new_generation',int(active['desired']['generation'])>int(second['desired']['generation']))
  # Stop and restart Agent only; backend reissues a new target after durable withdrawal.
  agent.stop.set();await asyncio.wait_for(running,28);agent=None
  doc,units=load(configfile);agent=await Agent.create(doc,units);running=asyncio.create_task(agent.run())
  end=time.monotonic()+35
  while time.monotonic()<end:
   recovered=admin.call('GET',path+'/operations/'+second['id'])
   if recovered['status']=='active' and int(recovered['desired']['generation'])>int(active['desired']['generation']):break
   await asyncio.sleep(.2)
  check('agent_restart_recovers_without_manual_manifest_change',recovered['status']=='active' and int(recovered['desired']['generation'])>int(active['desired']['generation']) and recovered['observed']['run_id']!=active['observed']['run_id'])
  if a.api_container:
   if not a.api_container.startswith('parkvision-m4-fixes-api-'):raise ValueError('Restart only own disposable M4 fixes API')
   previous=recovered
   pod=['podman']
   if os.environ.get('CONTAINER_HOST'):pod+=['--remote','--url',os.environ['CONTAINER_HOST']]
   await asyncio.to_thread(subprocess.run,pod+['restart',a.api_container],check=True,stdout=subprocess.DEVNULL)
   end=time.monotonic()+35
   while time.monotonic()<end:
    try:recovered=await asyncio.to_thread(admin.call,'GET',path+'/operations/'+second['id'])
    except (urllib.error.URLError,AssertionError):
     await asyncio.sleep(.2);continue
    if recovered['status']=='active' and int(recovered['desired']['generation'])>int(previous['desired']['generation']):break
    await asyncio.sleep(.2)
   check('backend_restart_recovers_fresh_generation_and_run',recovered['status']=='active' and int(recovered['desired']['generation'])>int(previous['desired']['generation']) and recovered['observed']['run_id']!=previous['observed']['run_id'])
  # Runtime artifact endpoint is permission checked independently from operator HTTP.
  from parkvision_agent import integration_pb2 as p
  from parkvision_agent.configuration_reconcile import download
  import grpc
  try:await download(agent.control_channel,p.ConfigurationTarget(deployment_id=str(uuid.uuid4()),package_sha256=bytes.fromhex(recovered['desired']['package_sha256'])))
  except grpc.aio.AioRpcError as error:check('ungranted_artifact_denied',error.code()==grpc.StatusCode.PERMISSION_DENIED)
  else:raise AssertionError('ungranted artifact accessible')
  (E/'reconcile-result.json').write_text(json.dumps(dict(checks=checks,parking_id=parking,first=first,second=second,recovered=recovered,profile_sha256=profile_hash),indent=2))
 finally:
  if agent is not None:
   agent.stop.set()
   if running:await asyncio.wait_for(running,28)
  done.set();clocktask.cancel();await asyncio.gather(clocktask,return_exceptions=True)
asyncio.run(main())
