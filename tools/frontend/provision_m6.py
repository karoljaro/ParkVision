"""Disposable M6 browser fixture. Real PostGIS/API/OSRM, no inference or field approval.

Run only against a NEW external work directory containing a current API publish/.
All credentials/PKI stay private there; no existing container or database is modified.
"""
import argparse, hashlib, json, os, secrets, ssl, subprocess, time, urllib.request, uuid
from datetime import datetime,timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--work',type=Path,required=True)
p.add_argument('--osrm-directory',type=Path,required=True)
p.add_argument('--resume',action='store_true',help='Resume this fixture after a setup failure; never rotates credentials')
a=p.parse_args();W=a.work.resolve();E=W/'evidence';E.mkdir(parents=True,exist_ok=True)
if W==ROOT or ROOT in W.parents:raise SystemExit('Evidence outside repository required')
existing=(W/'private.json').exists()
if existing and not a.resume:raise SystemExit('Fixture already provisioned; use --resume only for this owned fixture')
if not (W/'publish/ParkVision.Api.dll').is_file():raise SystemExit('Publish the current API into work/publish first')
images=json.loads((ROOT/'deploy/images.json').read_text())
private={key:secrets.token_urlsafe(28)+'Aa1!' for key in ['postgres','public','ingest','history','operator','admin_password']}
private.update(epoch=str(uuid.uuid4()),origin='https://localhost:54446',base='https://localhost:58446',grpc='localhost:57446',database='parkvision_m6',container='parkvision-m6-db')
if existing:private=json.loads((W/'private.json').read_text())
def write_private(path,text):
 if path.exists():
  if path.read_text()!=text:raise SystemExit('Refusing to overwrite differing private configuration: '+path.name)
  return
 fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
 with os.fdopen(fd,'w')as f:f.write(text)
write_private(W/'private.json',json.dumps(private))
def run(args,*,input=None,label='setup'):
 result=subprocess.run(args,input=input,text=True,capture_output=True)
 with (E/(label+'.log')).open('a')as f:f.write(result.stdout+result.stderr)
 if result.returncode:raise SystemExit(f'{label} failed; inspect private external evidence log')
 return result.stdout.strip()
def envfile(name,values):
 path=W/name;write_private(path,''.join(f'{k}={v}\n'for k,v in values.items()));return str(path)
def conn(user,password):return f'Host=127.0.0.1;Port=55495;Database=parkvision_m6;Username={user};Password={password}'
owner=conn('postgres',private['postgres'])
if not existing:run(['podman','run','-d','--name','parkvision-m6-db','--env-file',envfile('db.env',{'POSTGRES_DB':'parkvision_m6','POSTGRES_USER':'postgres','POSTGRES_PASSWORD':private['postgres']}),'-p','127.0.0.1:55495:5432',images['database']],label='database-start')
for _ in range(60):
 if subprocess.run(['podman','exec','parkvision-m6-db','pg_isready','-h','127.0.0.1','-U','postgres','-d','parkvision_m6'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0:break
 time.sleep(.5)
else:raise SystemExit('DB readiness timeout')
migrate_env=envfile('migrate.env',{'ConnectionStrings__Catalog':owner,'ConnectionStrings__Management':owner,'ConnectionStrings__IntegrationAdmin':owner,'Catalog__DataProtectionPath':str(W/'keys'),'Logging__LogLevel__Default':'Warning'})
def api(args,label):return run(['podman','run','--rm','--network','host','--security-opt','label=disable','--env-file',migrate_env,'-v',f'{W}:{W}:rw','-v',f'{ROOT}/contracts:/fixtures:ro',images['runtime'],'dotnet',str(W/'publish/ParkVision.Api.dll'),*args],label=label)
api(['--migrate','true'],'migrate-catalog');api(['--migrate-management','true'],'migrate-identity')
api(['--integration-admin','rotate-installation','--epoch',private['epoch']],'installation')
for file,key,param in [('public-role.sql','public','public_password'),('ingest-role.sql','ingest','runtime_password'),('history-role.sql','history','history_password'),('management-role.sql','operator','operator_password')]:
 sql=(ROOT/'deploy/compose'/file).read_text().replace(":'"+param+"'","'"+private[key]+"'")
 run(['podman','exec','-i','parkvision-m6-db','psql','-Xq','-v','ON_ERROR_STOP=1','-U','postgres','-d','parkvision_m6'],input=sql,label='roles-'+key)
api(['--import-map','true','--map','/fixtures/engine-bridge/v1/fixtures/two-independent-parkings.spatialmap.json','--settings','/fixtures/engine-bridge/v1/fixtures/demo-import.json'],'import-recorded-maps')
# New ephemeral bootstrap. No geometry receives an authenticated decision here.
bootstrap_env=envfile('bootstrap.env',{'ConnectionStrings__Catalog':owner,'ConnectionStrings__Management':owner,'Catalog__DataProtectionPath':str(W/'keys'),'PARKVISION_BOOTSTRAP_PASSWORD':private['admin_password'],'Logging__LogLevel__Default':'Warning'})
run(['podman','run','--rm','--network','host','--security-opt','label=disable','--env-file',bootstrap_env,'-v',f'{W}:{W}:rw',images['runtime'],'dotnet',str(W/'publish/ParkVision.Api.dll'),'--identity-admin','bootstrap','--username','admin'],label='bootstrap')
PKI=W/'pki';PKI.mkdir(mode=0o700)
run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(PKI/'server.key'),'-out',str(PKI/'server.crt'),'-days','2','-subj','/CN=localhost','-addext','subjectAltName=DNS:localhost,IP:127.0.0.1','-addext','basicConstraints=critical,CA:TRUE'],label='pki-server')
(PKI/'server.key').chmod(0o600);(PKI/'upstream-ca.crt').write_bytes((PKI/'server.crt').read_bytes())
run(['openssl','req','-newkey','rsa:2048','-nodes','-keyout',str(PKI/'agent.key'),'-out',str(PKI/'agent.csr'),'-subj','/CN=m6-agent'],label='pki-agent')
(PKI/'agent.ext').write_text('basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=clientAuth\n')
run(['openssl','x509','-req','-in',str(PKI/'agent.csr'),'-CA',str(PKI/'server.crt'),'-CAkey',str(PKI/'server.key'),'-set_serial','0x'+uuid.uuid4().hex,'-out',str(PKI/'agent.crt'),'-days','2','-extfile',str(PKI/'agent.ext')],label='pki-agent');(PKI/'agent.key').chmod(0o600)
osrm=a.osrm_directory.resolve();manifest=json.loads((osrm/'manifest.json').read_text())
dataset_at=manifest.get('dataset_at') or manifest.get('built_at') or datetime.fromtimestamp((osrm/'manifest.json').stat().st_mtime,timezone.utc).isoformat()
run(['podman','run','-d','--name','parkvision-m6-osrm','--security-opt','label=disable','-p','127.0.0.1:55045:5000','-v',f'{osrm}:/data:ro',images['osrm'],'osrm-routed','--algorithm','mld','/data/region.osrm'],label='osrm-start')
(W/'clock.json').write_text('{}') # The separate synthetic proof loop must run before commands.
settings={'ConnectionStrings__Catalog':conn('parkvision_public',private['public']),'ConnectionStrings__Management':conn('parkvision_operator',private['operator']),'ConnectionStrings__Integration':conn('parkvision_ingest',private['ingest']),
 'Catalog__Audience':'demonstration','Catalog__DataProtectionPath':str(W/'keys'),'Management__Enabled':'true','Management__Origin':private['origin'],'Management__Certificate':str(PKI/'server.crt'),'Management__PrivateKey':str(PKI/'server.key'),'Management__HttpsPort':'58446',
 'Integration__Enabled':'true','Integration__InstallationEpoch':private['epoch'],'Integration__Certificate':str(PKI/'server.crt'),'Integration__PrivateKey':str(PKI/'server.key'),'Integration__ClientCA':str(PKI/'server.crt'),'Integration__ClockProof':str(W/'clock.json'),'Integration__Port':'57446','Integration__CatalogPort':'51846','Integration__BindAddress':'127.0.0.1',
 'History__WorkerEnabled':'false','Routing__Enabled':'true','Routing__RequestsPerMinute':'120','Routing__OsrmUrl':'http://127.0.0.1:55045/','Routing__DatasetSha256':hashlib.sha256((osrm/'region.osm.pbf').read_bytes()).hexdigest(),'Routing__DatasetAt':dataset_at,
 'Routing__West':'7.40','Routing__South':'43.71','Routing__East':'7.46','Routing__North':'43.76','Logging__LogLevel__Default':'Warning'}
api_env=envfile('api.env',settings)
run(['podman','run','-d','--name','parkvision-m6-api','--network','host','--security-opt','label=disable','--env-file',api_env,'-v',f'{W}:{W}:rw',images['runtime'],'dotnet',str(W/'publish/ParkVision.Api.dll')],label='api-start')
context=ssl.create_default_context(cafile=str(PKI/'server.crt'))
for _ in range(60):
 try:
  if urllib.request.urlopen(private['base']+'/health/ready',context=context).status==200:break
 except Exception:time.sleep(.5)
else:raise SystemExit('API readiness timeout')
with urllib.request.urlopen(private['base']+'/openapi/v1.json',context=context)as response:(ROOT/'contracts/public/v1/openapi.json').write_bytes(response.read())
(E/'fixture-provenance.json').write_text(json.dumps({'recorded_maps':'unchanged engine-bridge fixture hashes; no geographic coordinates added','runtime':'disposable PostGIS/API/OSRM; future state injection explicitly synthetic','road_dataset_sha256':settings['Routing__DatasetSha256'],'road_dataset_at':dataset_at,'date_source':'manifest dataset_at/built_at, otherwise actual manifest build-record filesystem mtime; not an OSM replication timestamp'},indent=2))
print('M6 fixture ready. HTTPS API 58446, PostgreSQL 55495, private browser origin 54446. Credentials only in external private.json.')
