"""Seed ONLY the owned M6 disposable database for browser tests.

Synthetic routing geometry and evidence remain distinct from real OSM roads and
the unchanged recorded Collingwood/ClearPix maps. No source qualification claim.
"""
import argparse,base64,copy,hashlib,http.cookiejar,json,os,ssl,subprocess,uuid,urllib.request
from pathlib import Path
from parkvision.labelme_configuration import load_labelme_configuration
from parkvision.spatial.model import map_from_camera

p=argparse.ArgumentParser(description=__doc__);p.add_argument('--work',type=Path,required=True);p.add_argument('--source-profile',type=Path,required=True);p.add_argument('--engine-python',required=True);a=p.parse_args()
R=Path(__file__).resolve().parents[2];W=a.work;private=json.loads((W/'private.json').read_text())
if private['database']!='parkvision_m6' or private['container']!='parkvision-m6-db':raise SystemExit('Owned M6 fixture required')
def encode(value):return json.dumps(value,ensure_ascii=False,separators=(',',':')).encode()
def token(value):return '~'+base64.urlsafe_b64encode(value.encode()).decode().rstrip('=')
def sql(query):
 r=subprocess.run(['podman','exec','-i','parkvision-m6-db','psql','-XAtq','-v','ON_ERROR_STOP=1','-U','postgres','-d','parkvision_m6'],input=query,text=True,capture_output=True,check=True);return r.stdout.strip()
jar=http.cookiejar.CookieJar();opener=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar),urllib.request.HTTPSHandler(context=ssl.create_default_context(cafile=str(W/'pki/server.crt'))));csrf=None
def call(method,path,body=None,etag=None):
 headers={'Origin':private['origin'],'Content-Type':'application/json','Idempotency-Key':uuid.uuid4().hex}
 if csrf:headers['X-CSRF-TOKEN']=csrf
 if etag:headers['If-Match']=etag
 with opener.open(urllib.request.Request(private['base']+path,data=None if body is None else encode(body),method=method,headers=headers))as response:return json.load(response)
csrf=call('GET','/api/v1/auth/csrf')['token'];call('POST','/api/v1/auth/login',dict(username='admin',password=private['admin_password']));csrf=call('GET','/api/v1/auth/csrf')['token']
for username in ['reader','outside']:
 password='Synthetic-M6-'+uuid.uuid4().hex+'Aa1!';user=call('POST','/api/v1/admin/users',dict(username=username,password=password,administrator=False));private[username+'_password']=password;private[username+'_id']=user['id']
 if username=='reader':call('PUT','/api/v1/admin/users/'+user['id']+'/grants/'+token('collingwood-hurontario'),dict(configure=False,approve=False,operate=False,history=True),user['etag'])
parking='m6-road-fixture';path='/api/v1/operator/parkings/'+token(parking)
call('POST','/api/v1/admin/parkings',dict(id=parking,name='Monaco route lab · synthetic fixture',time_zone='Europe/Monaco',address='Synthetic parking geometry on real OSM road data',location={'longitude':7.424,'latitude':43.737},audience='demonstration'))
mp=json.loads((R/'contracts/routing/v1/fixtures/synthetic.spatialmap.json').read_bytes());settings=json.loads((R/'contracts/routing/v1/fixtures/synthetic.settings.json').read_bytes())
mp['id']='m6-road-map';mp['parkings'][0].update(id=parking,name='Monaco route lab · synthetic fixture');mp['areas'][0]['parking_id']=parking;mp['slots'][0]['parking_id']=parking
settings['parkings'][0].update(parking_id=parking,time_zone='Europe/Monaco',location={'longitude':7.424,'latitude':43.737},address='Synthetic routing fixture only');settings['routing']['graph']['map_id']=mp['id']
tag=call('GET',path)['etag'];draft=call('POST',path+'/drafts',dict(source_utf8=encode(mp).decode(),settings_utf8=encode(settings).decode()),tag)
call('POST',path+'/drafts/'+draft['id']+'/approve',dict(sha256=draft['sha256'],comment='Explicit synthetic M6 browser fixture only; no field approval.'),draft['etag'])
call('POST',path+'/deployments',dict(draft_id=draft['id'],sha256=draft['sha256']),tag)
(W/'road-map.json').write_bytes(encode(mp));(W/'road-settings.json').write_bytes(encode(settings))
# A genuine Agent/Engine unit for the operator's separate browser workflow.
parking='m6-runtime-browser';local=W/'runtime';local.mkdir(mode=0o700)
call('POST','/api/v1/admin/parkings',dict(id=parking,name='Configuration workflow · synthetic fixture',time_zone='UTC',address=None,location=None,audience='demonstration'))
manifest=json.loads(a.source_profile.read_text());camera=manifest['cameras'][0];manifest['cameras']=[camera];manifest['mode']='paced'
# The accepted tiny 4.1s fixture otherwise reaches EOF repeatedly while a person
# browses, legitimately exhausting the unchanged Agent restart budget. Repeat
# compressed packets in an explicitly synthetic local test source, not the Engine.
source=Path(camera['source']['path'])
if camera['source']['kind']!='video' or source.stat().st_size>20*1024*1024:raise SystemExit('A bounded local video fixture <=20MiB is required')
original_hash=hashlib.sha256(source.read_bytes()).hexdigest()
if original_hash!=camera['source']['sha256']:raise SystemExit('Original source pin mismatch')
repeated=local/'synthetic-repeated-source.mp4'
subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-stream_loop','9','-i',str(source),'-c','copy','-y',str(repeated)],check=True)
repeated_hash=hashlib.sha256(repeated.read_bytes()).hexdigest();camera['source'].update(path=str(repeated),sha256=repeated_hash)
(W/'evidence/runtime-source-provenance.json').write_text(json.dumps(dict(classification='explicit_synthetic_repetition_for_browser_lifecycle_test',original_sha256=original_hash,repetitions=10,output_sha256=repeated_hash,purpose='avoid tiny EOF consuming accepted restart budget during browser workflow; no CV quality evaluation'),indent=2))
configuration=json.loads(Path(camera['configuration']['path']).read_bytes());configuration['parkvision'].update(parking_id=parking,parking_name='Synthetic M6 workflow',revision=1);configuration['imagePath']='reference.png'
(local/'reference.png').write_bytes(Path(camera['reference']['path']).read_bytes());camera['reference']['path']=str(local/'reference.png')
def pinned(file,data):file.write_bytes(data);return dict(path=str(file),sha256=hashlib.sha256(data).hexdigest())
raw=encode(configuration);configpin=pinned(local/'configuration-base.json',raw);camera['configuration']=dict(configpin,kind='labelme');camera['device']='cpu';camera['sample_hz']=.2
setup=load_labelme_configuration(local/'configuration-base.json',local/'reference.png',reviewed_annotation_sha256=configpin['sha256'])
spatial=map_from_camera(setup,camera['camera_id'],configpin['sha256'],map_id='m6-runtime-map',area_id='m6-runtime-area',frame=dict(id='pixels',kind='image',units='pixel',axes='x_right_y_down',reference='synthetic M6 browser workflow'))
manifest['map']=pinned(local/'map-base.json',encode(spatial));manifest['authorities']=[dict(parking_id=parking,slot_id=s['id'],camera_id=camera['camera_id'])for s in spatial['slots']]
profile=pinned(local/'manifest-base.json',encode(manifest))
# Revision 2 is imported/edited/prepared/approved/activated through the UI.
configuration['parkvision']['revision']=2;raw2=encode(configuration);pin2=pinned(local/'configuration-2.json',raw2)
setup2=load_labelme_configuration(local/'configuration-2.json',local/'reference.png',reviewed_annotation_sha256=pin2['sha256'])
spatial2=map_from_camera(setup2,camera['camera_id'],pin2['sha256'],map_id='m6-runtime-map',area_id='m6-runtime-area',frame=dict(id='pixels',kind='image',units='pixel',axes='x_right_y_down',reference='synthetic M6 browser workflow'));spatial2['revision']=2
pinned(local/'map-2.json',encode(spatial2));(local/'settings.json').write_bytes(encode(dict(schema_version=1,audience='demonstration',classification='synthetic_fixture',parkings=[dict(parking_id=parking,time_zone='UTC',address=None,location=None,published=True)],sectors=[],area_sectors=[])))
cert_hash=hashlib.sha256(ssl.PEM_cert_to_DER_cert((W/'pki/agent.crt').read_text())).hexdigest();sql("INSERT INTO engine_integration.enrollments(certificate_sha256,agent_id,certificate_not_after)VALUES('"+cert_hash+"','m6-agent',clock_timestamp()+interval '1 day')")
config=dict(agent_id='m6-agent',installation_epoch=private['epoch'],target=private['grpc'],ca=str(W/'pki/server.crt'),certificate=str(W/'pki/agent.crt'),private_key=str(W/'pki/agent.key'),state=str(local/'state'),clock_proof=str(W/'clock.json'),units=[dict(parking_id=parking,manifest=profile,engine_python=a.engine_python)])
(local/'agent.json').write_bytes(encode(config));(local/'agent.json').chmod(0o600)
package=dict(agent_id='m6-agent',source_profile_sha256=profile['sha256'],mode='paced',source_class='demonstration',cameras=[dict(camera_id=camera['camera_id'],configuration_kind='labelme',trust_mode='demonstration',configuration_utf8=raw2.decode())],slots=[dict(slot_id=s['id'],authority_camera_id=camera['camera_id'])for s in spatial2['slots']])
(local/'package.json').write_bytes(encode(package));private['runtime_profile_sha256']=profile['sha256'];private['runtime_camera_id']=camera['camera_id']
(W/'private.json').write_bytes(encode(private));(W/'private.json').chmod(0o600)
print('M6 E2E accounts, synthetic road fixture and genuine CPU Engine unit prepared. No recorded map was approved or changed.')
