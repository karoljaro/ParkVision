"""M5 scoped E2E: real HTTPS/PostGIS/OSRM/mTLS and Engine routing facade.

Uses explicitly SYNTHETIC parking geometry and directly injected disposable
availability evidence. Does not exercise inference or repeat accepted ingest.
The real road dataset is separate. Never target a real/demo deployment DB.
"""
import argparse,asyncio,base64,copy,hashlib,http.cookiejar,json,os,ssl,subprocess,time,urllib.error,urllib.request,uuid
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from parkvision_agent.runtime import Agent
from parkvision_agent.transport import channels,Clock
from parkvision_agent import integration_pb2 as p

ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--work',type=Path,required=True);ap.add_argument('--base-url',required=True);ap.add_argument('--grpc-target',required=True);ap.add_argument('--container',required=True);ap.add_argument('--disposable-database',required=True);ap.add_argument('--osrm-container');a=ap.parse_args()
if a.osrm_container and not a.osrm_container.startswith('parkvision-m5-'):raise SystemExit('Own disposable parkvision-m5-* OSRM container required')
if not a.disposable_database.endswith('_m5'):raise SystemExit('Explicit disposable database ending _m5 required')
R=Path(__file__).resolve().parents[2];W=a.work;E=W/'evidence';E.mkdir(parents=True,exist_ok=True);checks=[];responses=[];parking='synthetic-m5-'+uuid.uuid4().hex[:8];agent_id='m5-agent'
def encode(x):return json.dumps(x,separators=(',',':'),ensure_ascii=False).encode()
def lit(s):return "'"+s.replace("'","''")+"'"
def sql(query):
 pod=['podman']
 if os.environ.get('CONTAINER_HOST'):pod+=['--remote','--url',os.environ['CONTAINER_HOST']]
 r=subprocess.run(pod+['exec','-i',a.container,'psql','-XAtq','-v','ON_ERROR_STOP=1','-U','postgres','-d',a.disposable_database],input=query,text=True,capture_output=True)
 if r.returncode:raise RuntimeError(r.stderr)
 return r.stdout.strip()
def token(s):return '~'+base64.urlsafe_b64encode(s.encode()).decode().rstrip('=')
def check(name,condition):
 if not condition:raise AssertionError(name)
 checks.append(name);print('PASS '+name,flush=True)
class Client:
 def __init__(self):
  self.csrf=None;self.jar=http.cookiejar.CookieJar();self.opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar),urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(W/'pki/server.crt'))))
 def call(self,method,path,body=None,etag=None,status=200):
  headers={'Origin':a.base_url,'Accept':'application/json','Content-Type':'application/json'}
  if self.csrf:headers['X-CSRF-TOKEN']=self.csrf
  if method!='GET' and path.startswith(('/api/v1/admin/','/api/v1/operator/')):headers['Idempotency-Key']=uuid.uuid4().hex
  if etag:headers['If-Match']=etag;headers['Idempotency-Key']=uuid.uuid4().hex
  req=urllib.request.Request(a.base_url+path,data=None if body is None else encode(body),method=method,headers=headers)
  try:r=self.opener.open(req,timeout=40)
  except urllib.error.HTTPError as error:r=error
  payload=json.loads(r.read())
  if r.status!=status:raise AssertionError(f'{method} {path}: {r.status} != {status}: {payload}')
  if r.status==200 and path.startswith('/api/v1/parkings/') and '/routing' in path:
   schema='RouteResponse' if path.endswith('/routes') else 'RevalidationResponse' if path.endswith('/revalidate') else 'RoutingCapabilities'
   responses.append(dict(schema=schema,value=payload))
  return payload
 def login(self):
  self.csrf=self.call('GET','/api/v1/auth/csrf')['token'];self.call('POST','/api/v1/auth/login',dict(username='admin',password=os.environ['PARKVISION_TEST_ADMIN_PASSWORD']));self.csrf=self.call('GET','/api/v1/auth/csrf')['token']
admin=Client();public=Client();path='/api/v1/operator/parkings/'+token(parking);route='/api/v1/parkings/'+token(parking)+'/routing'
mp=json.loads((R/'contracts/routing/v1/fixtures/synthetic.spatialmap.json').read_bytes());settings=json.loads((R/'contracts/routing/v1/fixtures/synthetic.settings.json').read_bytes())
mp['id']='map-'+parking;mp['parkings'][0].update(id=parking,name='Synthetic M5 only');mp['areas'][0]['parking_id']=parking;mp['slots'][0]['parking_id']=parking;settings['parkings'][0]['parking_id']=parking;settings['routing']['graph']['map_id']=mp['id']
config=dict(agent_id=agent_id,installation_epoch='8d275ac1-3f39-4c54-adef-2ac5e74b4522',target=a.grpc_target,ca=str(W/'pki/server.crt'),certificate=str(W/'pki/agent.crt'),private_key=str(W/'pki/agent.key'),clock_proof=str(W/'clock.json'))
unit=SimpleNamespace(spatial=mp,map_hash=hashlib.sha256(encode(mp)).digest())
revision=0

def deploy(*,closed=False,image=False,no_graph=False,disabled=False,proposed=False):
 global revision
 revision+=1;mp['revision']=revision;settings['routing']['graph']=settings['routing'].get('graph') or copy.deepcopy(original_graph);g=settings['routing']['graph'];g['map_revision']=revision
 settings['routing']['closed_edges']=['e'] if closed else []
 settings['routing']['entrances'][0]['enabled']=not disabled
 mp['frames'][0].update(kind='image' if image else 'metric',units='pixel' if image else 'metre',axes='x_right_y_down' if image else 'x_right_y_up')
 if proposed:g['edges'][0]['status']='inferred'
 else:g['edges'][0]['status']='operator_approved'
 if no_graph:settings['routing']['graph']=None;settings['routing']['entrances'][0]['node_id']=None
 else:settings['routing']['entrances'][0]['node_id']='entry'
 tag=admin.call('GET',path)['etag']
 draft=admin.call('POST',path+'/drafts',dict(source_utf8=encode(mp).decode(),settings_utf8=encode(settings).decode()),tag)
 dp=path+'/drafts/'+draft['id']
 admin.call('POST',dp+'/approve',dict(sha256=draft['sha256'],comment='Synthetic M5 automated fixture only. No field or real parking approval.'),draft['etag'])
 deployment=admin.call('POST',path+'/deployments',dict(draft_id=draft['id'],sha256=draft['sha256']),tag)
 unit.spatial=copy.deepcopy(mp);unit.map_hash=hashlib.sha256(encode(mp)).digest()
 return deployment
original_graph=copy.deepcopy(settings['routing']['graph'])

def evidence(state='free',seconds=120,qualified=False,held=False):
 # The provenance boundary is explicit: synthetic test-only persisted evidence,
 # not a source qualification or a claim that the real road is a parking.
 policy=dict(parking_id=parking,map_id=mp['id'],map_revision=revision,map_sha256=unit.map_hash.hex(),configuration_revision=revision,mode='paced',source_class='demonstration',cameras=[],slots=[dict(slot_id='s',authority_camera_id=None)])
 context=json.loads(sql('SELECT context FROM engine_integration.history_facts WHERE parking_id='+lit(parking)+' ORDER BY recorded_at DESC LIMIT 1'))
 context.update(installation_epoch=config['installation_epoch'],backend_instance=sql('SELECT instance FROM engine_integration.installation'),agent_id=agent_id,parking_id=parking,generation='1',session_id='synthetic-session',run_id='synthetic-run',policy=policy,source_class='demonstration',clock_domain='host_utc',time_zone='UTC',camera_sessions=[])
 until=datetime.fromtimestamp(time.time()+seconds,timezone.utc).isoformat();row=dict(slot_id='s',state=state if qualified else 'unknown',deadline=until if qualified else None,camera_id=None,quality='synthetic',estimate_state=state if not qualified and state in ('free','occupied') else None,estimate_deadline=until if not qualified else None,estimate_status='held' if held else 'confirmed' if not qualified else None)
 q=f'''INSERT INTO engine_integration.grants(agent_id,parking_id,policy) VALUES({lit(agent_id)},{lit(parking)},{lit(encode(policy).decode())}::jsonb) ON CONFLICT(agent_id,parking_id) DO UPDATE SET policy=EXCLUDED.policy,enabled=true;
 INSERT INTO engine_integration.authority(parking_id,epoch,instance,generation,agent_id,lease_id,session_id,run_id,status,lease_until,source_until,policy)
 SELECT {lit(parking)},epoch,instance,1,{lit(agent_id)},'synthetic-lease','synthetic-session','synthetic-run','active',clock_timestamp()+interval '10 minutes',clock_timestamp()+interval '10 minutes',{lit(encode(policy).decode())}::jsonb FROM engine_integration.installation
 ON CONFLICT(parking_id) DO UPDATE SET epoch=EXCLUDED.epoch,instance=EXCLUDED.instance,generation=1,agent_id=EXCLUDED.agent_id,lease_id=EXCLUDED.lease_id,session_id=EXCLUDED.session_id,run_id=EXCLUDED.run_id,status='active',lease_until=EXCLUDED.lease_until,source_until=EXCLUDED.source_until,policy=EXCLUDED.policy;
 INSERT INTO engine_integration.current_state(parking_id,generation,run_id,context,effective_at,rows,commit_sequence) VALUES({lit(parking)},1,'synthetic-run',{lit(encode(context).decode())}::jsonb,clock_timestamp(),{lit(encode([row]).decode())}::jsonb,1)
 ON CONFLICT(parking_id) DO UPDATE SET generation=1,run_id=EXCLUDED.run_id,context=EXCLUDED.context,effective_at=EXCLUDED.effective_at,rows=EXCLUDED.rows;'''
 sql(q)

def plan(**kw):return public.call('POST',route+'/routes',dict(origin=dict(longitude=7.4219,latitude=43.7367),allow_demonstration=True,**kw))
def valid(r):return public.call('POST',route+'/revalidate',dict(token=r['revalidation_token']))

async def main():
 done=asyncio.Event();hook=None;commands=[]
 async def clock():
  while not done.is_set():
   (W/'clock.json').write_bytes(encode(dict(uncertainty_ms=0,observed_at_utc=datetime.now(timezone.utc).isoformat())))
   await asyncio.sleep(.2)
 clocktask=asyncio.create_task(clock());await asyncio.sleep(.05)
 await asyncio.to_thread(admin.login)
 # This credential is usable only inside a newly provisioned disposable DB.
 cert_hash=hashlib.sha256(ssl.PEM_cert_to_DER_cert((W/'pki/agent.crt').read_text())).hexdigest()
 await asyncio.to_thread(sql,f"INSERT INTO engine_integration.enrollments(certificate_sha256,agent_id,certificate_not_after) VALUES({lit(cert_hash)},{lit(agent_id)},clock_timestamp()+interval '1 day') ON CONFLICT(certificate_sha256) DO UPDATE SET enabled=true;")
 await asyncio.to_thread(admin.call,'POST','/api/v1/admin/parkings',dict(id=parking,name='Synthetic M5 only',time_zone='UTC',address=None,location=None,audience='demonstration'))
 await asyncio.to_thread(deploy);await asyncio.to_thread(evidence)
 agent=Agent.__new__(Agent);agent.config=config;agent.stop=asyncio.Event();agent.clock=Clock(W/'clock.json');agent.command_locks={parking:asyncio.Lock()}
 agent.runners={parking:SimpleNamespace(unit=unit,recovery_blocked=False,publication=SimpleNamespace(grant=p.SessionGrant(fencing_generation=1)))}
 pub,control=channels(config);agent.control_channel=control
 async def handle(command):
  nonlocal hook
  commands.append(command.routing.map.revision)
  result=await Agent.handle(agent,command)
  if hook is not None:
   action,hook=hook,None;await asyncio.to_thread(action)
  return result
 agent.handle=handle;controltask=asyncio.create_task(agent.control())
 try:
  cap=await asyncio.to_thread(public.call,'GET',route)
  check('interactive_map_topology_and_private_source_allowlist',cap['graph']['nodes'][0]['id']=='entry' and cap['map_url'].startswith('/api/v1/parkings/') and b'"source"' not in encode(cap))
  r=await asyncio.to_thread(plan);check('real_https_osrm_postgis_mtls_engine_route',r['status']=='route' and r['internal']['slot_id']=='s' and r['internal']['cost']==9)
  (E/'routing-response.json').write_bytes(encode(r))
  check('frames_and_units_preserved',r['internal']['points'][-1]['point']==[9,0] and r['internal']['points'][-1]['frame_id']=='f' and r['internal']['weight_units']=='metre')
  check('demonstration_and_no_reservation',r['internal']['trust_mode']=='demonstration' and r['reservation'] is False and r['guidance']=='travel_plan_demonstration')
  chosen=await asyncio.to_thread(plan,slot_id='s');check('explicit_target_preserved',chosen['internal']['slot_id']=='s')
  check('valid_target_revalidation',(await asyncio.to_thread(valid,r))['status']=='valid')
  await asyncio.to_thread(evidence,'occupied');check('changed_target_rejected',(await asyncio.to_thread(valid,r))['status']=='target_unavailable')
  await asyncio.to_thread(evidence);r=await asyncio.to_thread(plan)
  await asyncio.to_thread(sql,"UPDATE engine_integration.authority SET status='fenced' WHERE parking_id="+lit(parking))
  check('lost_authority_rejected',(await asyncio.to_thread(valid,r))['status'] in ('availability_changed','target_unavailable'))
  await asyncio.to_thread(evidence,'free',5);r=await asyncio.to_thread(plan);await asyncio.sleep(5)
  check('original_expiry_not_extended',(await asyncio.to_thread(valid,r))['status']=='expired')
  await asyncio.to_thread(evidence,'free',120,False,True);r=await asyncio.to_thread(plan);check('held_never_selected',r['status']=='entrance_only' and r['internal']['status']=='no_available_slot')
  await asyncio.to_thread(evidence);r=await asyncio.to_thread(public.call,'POST',route+'/routes',dict(origin=dict(longitude=7.4219,latitude=43.7367)))
  check('demonstration_requires_opt_in',r['status']=='entrance_only' and r['internal']['slot_id'] is None)
  r=await asyncio.to_thread(plan);await asyncio.to_thread(deploy,closed=True);await asyncio.to_thread(evidence)
  check('configuration_pin_invalidates_old_route',(await asyncio.to_thread(valid,r))['status']=='configuration_changed')
  r=await asyncio.to_thread(plan);check('closed_edges_no_route',r['internal']['status']=='no_route' and r['status']=='entrance_only')
  await asyncio.to_thread(deploy,image=True);await asyncio.to_thread(evidence);r=await asyncio.to_thread(plan);check('missing_calibration_road_survives',r['status']=='entrance_only' and r['internal']['status']=='missing_calibration')
  await asyncio.to_thread(deploy,disabled=True);await asyncio.to_thread(evidence);r=await asyncio.to_thread(plan);check('no_approved_enabled_entrance',r['status']=='no_approved_entrance' and r['road'] is None)
  await asyncio.to_thread(deploy,no_graph=True);await asyncio.to_thread(evidence);r=await asyncio.to_thread(plan);check('no_geometry_road_survives',r['status']=='entrance_only' and r['internal']['status']=='unavailable_geometry')
  await asyncio.to_thread(deploy,proposed=True);await asyncio.to_thread(evidence);r=await asyncio.to_thread(plan);check('proposed_edge_excluded',r['internal']['status']=='no_route')
  await asyncio.to_thread(deploy);await asyncio.to_thread(evidence)
  def change():deploy();evidence()
  hook=change;before=len(commands);r=await asyncio.to_thread(plan)
  check('revision_race_retries_once_new_pins',r['status']=='route' and r['pins']['map_revision']==revision and len(commands)-before==2)
  def keep_changing():
   nonlocal hook
   deploy();evidence();hook=keep_changing
  hook=keep_changing;before=len(commands)
  await asyncio.to_thread(public.call,'POST',route+'/routes',dict(origin=dict(longitude=7.4219,latitude=43.7367),allow_demonstration=True),None,409)
  hook=None;check('repeated_race_bounded_to_two_attempts',len(commands)-before==2)
  def lose():evidence('occupied')
  hook=lose;r=await asyncio.to_thread(plan);check('occupancy_race_no_old_target',r['status']=='entrance_only' and r['internal']['slot_id'] is None)
  r=await asyncio.to_thread(public.call,'POST',route+'/routes',dict(origin=dict(longitude=17,latitude=51)))
  check('outside_region_no_geographic_bridge',r['status']=='outside_region' and r['road']['coordinates'] is None)
  await asyncio.to_thread(public.call,'POST',route+'/revalidate',dict(token='tampered'),None,400);check('opaque_token_tamper_rejected',True)
  await asyncio.to_thread(evidence)
  controltask.cancel();await asyncio.gather(controltask,return_exceptions=True)
  r=await asyncio.to_thread(plan);check('internal_facade_failure_preserves_road',r['status']=='entrance_only' and r['internal']['status']=='routing_unavailable')
  if a.osrm_container:
   pod=['podman']
   if os.environ.get('CONTAINER_HOST'):pod+=['--remote','--url',os.environ['CONTAINER_HOST']]
   await asyncio.to_thread(subprocess.run,pod+['stop','-t','1',a.osrm_container],check=True,stdout=subprocess.DEVNULL)
   try:
    r=await asyncio.to_thread(plan);check('real_osrm_outage_no_fabricated_line',r['status']=='osrm_unavailable' and r['road']['coordinates'] is None)
    await asyncio.to_thread(public.call,'GET','/api/v1/parkings/'+token(parking));check('catalog_survives_osrm_outage',True)
   finally:await asyncio.to_thread(subprocess.run,pod+['start',a.osrm_container],check=True,stdout=subprocess.DEVNULL)
  # Explicit dependency fault injection in the disposable fixture, preserving
  # the production immutable trigger and its normal enforcement.
  await asyncio.to_thread(sql,"BEGIN; ALTER TABLE public.access_points DISABLE TRIGGER USER; UPDATE public.access_points SET \"Status\"='proposed' WHERE \"ParkingId\"="+lit(parking)+"; ALTER TABLE public.access_points ENABLE TRIGGER USER; COMMIT")
  r=await asyncio.to_thread(plan);check('unapproved_access_point_rejected',r['status']=='no_approved_entrance')
 finally:
  done.set();agent.stop.set();controltask.cancel();clocktask.cancel();await asyncio.gather(controltask,clocktask,return_exceptions=True);await pub.close();await control.close()
  (E/'routing-contract-responses.json').write_bytes(encode(responses))
  (E/'routing-e2e.json').write_text(json.dumps(dict(classification='synthetic_parking_with_injected_availability_evidence',road_dataset='real Monaco OSM',checks=checks,commands=commands,parking=parking),indent=2)+'\n')
asyncio.run(main())
