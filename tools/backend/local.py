"""Reproducible, loopback-only Podman environment. Never touches Git."""
import sys
if '--work' in sys.argv:
 from operations import main
 main()
 raise SystemExit(0)
import argparse,os,secrets,subprocess,time,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];COMPOSE=ROOT/'deploy/compose';ENV=COMPOSE/'.env'
p=argparse.ArgumentParser();p.add_argument('action',choices=['up','demo','integration','management','routing','web','bootstrap','status','stop','test']);p.add_argument('--evidence',type=Path);p.add_argument('--username');a=p.parse_args()
if not ENV.exists():
 data={'POSTGRES_PASSWORD':secrets.token_urlsafe(32),'PARKVISION_PUBLIC_PASSWORD':secrets.token_urlsafe(32),'PARKVISION_DB_PORT':'55440','PARKVISION_API_PORT':'5186','PARKVISION_AUDIENCE':'live'}
 fd=os.open(ENV,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
 with os.fdopen(fd,'w') as f:f.write(''.join(f'{k}={v}\n' for k,v in data.items()))
data=dict(line.split('=',1) for line in ENV.read_text().splitlines() if line and not line.startswith('#'));env=os.environ.copy();env.update(data)
def run(args,**kw):return subprocess.run(args,cwd=ROOT,env=env,check=True,**kw)
def compose(*args,**kw):
 files=['-f',str(COMPOSE/'compose.yaml')]
 # Persisted integration profile also governs status/stop; never accidentally
 # replace an integrated host with the catalog-only environment.
 if data.get('PARKVISION_INTEGRATION')=='true':files+=['-f',str(COMPOSE/'compose.integration.yaml')]
 if data.get('PARKVISION_MANAGEMENT')=='true':files+=['-f',str(COMPOSE/'compose.management.yaml')]
 if data.get('PARKVISION_ROUTING')=='true':files+=['-f',str(COMPOSE/'compose.routing.yaml')]
 if data.get('PARKVISION_WEB')=='true':files+=['-f',str(COMPOSE/'compose.web.yaml')]
 return run(['podman-compose','--env-file',str(ENV),*files,'--profile','tools',*args],**kw)
if a.action=='integration':
 required=['PARKVISION_INSTALLATION_EPOCH','PARKVISION_TLS_DIRECTORY','PARKVISION_CLOCK_DIRECTORY']
 if any(not data.get(k) for k in required):raise SystemExit('Provision external epoch, PEM directory and clock proof directory in private deploy/compose/.env; see docs/operations/PUBLIC-AVAILABILITY.md')
 import uuid
 if uuid.UUID(data['PARKVISION_INSTALLATION_EPOCH']).int==0:raise SystemExit('Nonempty installation epoch required')
 for key in ['PARKVISION_INGEST_PASSWORD','PARKVISION_HISTORY_PASSWORD']:data.setdefault(key,secrets.token_urlsafe(32))
 data['PARKVISION_INTEGRATION']='true';ENV.write_text(''.join(f'{k}={v}\n' for k,v in data.items()));env.update(data)

if a.action=='management':
 if data.get('PARKVISION_INTEGRATION')!='true':raise SystemExit('Enable the existing integration profile first: local.py integration')
 if any(not data.get(k) for k in ['PARKVISION_OPERATOR_ORIGIN','PARKVISION_OPERATOR_TLS_DIRECTORY']):raise SystemExit('Provision exact HTTPS origin and readable PEM directory in private .env; see docs/operations/OPERATOR-MANAGEMENT.md')
 data.setdefault('PARKVISION_OPERATOR_PASSWORD',secrets.token_urlsafe(32));data['PARKVISION_MANAGEMENT']='true';ENV.write_text(''.join(f'{k}={v}\n' for k,v in data.items()));env.update(data)
if a.action=='routing':
 if data.get('PARKVISION_MANAGEMENT')!='true':raise SystemExit('Enable management first; routing uses approved M4 configurations')
 if any(not data.get(k) for k in ['PARKVISION_OSRM_DIRECTORY','PARKVISION_OSRM_SHA256','PARKVISION_OSRM_AT','PARKVISION_OSRM_WEST','PARKVISION_OSRM_SOUTH','PARKVISION_OSRM_EAST','PARKVISION_OSRM_NORTH']):raise SystemExit('Provision bounded preprocessed OSRM region/dataset pins; see docs/operations/ROUTING.md')
 data['PARKVISION_ROUTING']='true';ENV.write_text(''.join(f'{k}={v}\n' for k,v in data.items()));env.update(data)
if a.action=='bootstrap':
 if data.get('PARKVISION_MANAGEMENT')!='true' or not a.username or not os.environ.get('PARKVISION_BOOTSTRAP_PASSWORD'):raise SystemExit('Enable management and supply --username plus PARKVISION_BOOTSTRAP_PASSWORD in environment; empty Identity DB only')
 compose('run','--rm','-e','PARKVISION_BOOTSTRAP_PASSWORD','migrate','--identity-admin','bootstrap','--username',a.username)
if a.action=='web':
 if data.get('PARKVISION_MANAGEMENT')!='true':raise SystemExit('Enable the accepted management profile first. See docs/operations/FRONTEND.md')
 if not data.get('PARKVISION_WEB_TLS_DIRECTORY'):raise SystemExit('Provision server.crt/server.key/upstream-ca.crt and matching HTTPS browser Origin. See docs/operations/FRONTEND.md')
 run(['npm','--prefix','apps/web','ci']);run(['npm','--prefix','apps/web','run','build'])
 data['PARKVISION_WEB']='true';ENV.write_text(''.join(f'{k}={v}\n' for k,v in data.items()));env.update(data)
if a.action in ['up','demo','integration','management','routing','web']:
 compose('up','-d','db')
 # pg_isready may fail during startup; retry without check=True.
 for _ in range(60):
  ready=subprocess.run(['podman-compose','--env-file',str(ENV),'-f',str(COMPOSE/'compose.yaml'),'exec','-T','db','pg_isready','-h','127.0.0.1','-U','postgres','-d','parkvision'],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  if ready.returncode==0:break
  time.sleep(.5)
 else:raise RuntimeError('Database readiness timeout')
 compose('build','api')
 compose('run','--rm','migrate')
 compose('exec','-T','db','psql','-U','postgres','-d','parkvision','-v','ON_ERROR_STOP=1','-f','-',input=(COMPOSE/'public-role.sql').read_text().replace(":'public_password'","'"+data['PARKVISION_PUBLIC_PASSWORD'].replace("'","''")+"'").encode())
 if data.get('PARKVISION_INTEGRATION')=='true':
  for file,key,param in [('ingest-role.sql','PARKVISION_INGEST_PASSWORD','runtime_password'),('history-role.sql','PARKVISION_HISTORY_PASSWORD','history_password')]:
   sql=(COMPOSE/file).read_text().replace(":'"+param+"'","'"+data[key].replace("'","''")+"'")
   compose('exec','-T','db','psql','-U','postgres','-d','parkvision','-v','ON_ERROR_STOP=1','-f','-',input=sql.encode())
  # Idempotent initialization only; restore/rotation is a separate offline action.
  probe=compose('exec','-T','db','psql','-XAt','-U','postgres','-d','parkvision','-c','SELECT epoch FROM engine_integration.installation WHERE singleton',stdout=subprocess.PIPE)
  persisted=probe.stdout.decode().strip()
  if persisted and persisted!=data['PARKVISION_INSTALLATION_EPOCH']:raise SystemExit('External epoch mismatch. Stop ingress and follow explicit restore/rotation procedure.')
  if not persisted:compose('run','--rm','migrate','--integration-admin','rotate-installation','--epoch',data['PARKVISION_INSTALLATION_EPOCH'])
 if data.get('PARKVISION_MANAGEMENT')=='true':
  compose('run','--rm','migrate','--migrate-management','true')
  sql=(COMPOSE/'management-role.sql').read_text().replace(":'operator_password'","'"+data['PARKVISION_OPERATOR_PASSWORD'].replace("'","''")+"'")
  compose('exec','-T','db','psql','-U','postgres','-d','parkvision','-v','ON_ERROR_STOP=1','-f','-',input=sql.encode())
 if a.action=='demo':
  # Mount only small fixture inputs. Source files are read-only.
  compose('run','--rm','-v',str(ROOT/'contracts/engine-bridge/v1/fixtures')+':/fixtures:ro,z','migrate','--import-map','true','--map','/fixtures/two-independent-parkings.spatialmap.json','--settings','/fixtures/demo-import.json')
  data['PARKVISION_AUDIENCE']='demonstration';ENV.write_text(''.join(f'{k}={v}\n' for k,v in data.items()));env.update(data)
 if data.get('PARKVISION_ROUTING')=='true':compose('up','-d','osrm')
 compose('up','-d','--force-recreate','api')
 for _ in range(60):
  try:
   assert urllib.request.urlopen('http://127.0.0.1:'+data['PARKVISION_API_PORT']+'/health/ready',timeout=1).status==200;break
  except Exception:time.sleep(.5)
 else:raise RuntimeError('API readiness timeout')
 print('API: http://127.0.0.1:'+data['PARKVISION_API_PORT']+'/api/v1/parkings; audience='+data['PARKVISION_AUDIENCE'])
 if data.get('PARKVISION_WEB')=='true':
  compose('build','web');compose('up','-d','web');print('Web: '+data['PARKVISION_OPERATOR_ORIGIN'])
elif a.action=='status':compose('ps')
elif a.action=='stop':
 # Stop and await the API before its DB: concurrent Compose stop raced Npgsql.
 if data.get('PARKVISION_WEB')=='true':compose('stop','web')
 compose('stop','api')
 if data.get('PARKVISION_ROUTING')=='true':compose('stop','osrm')
 compose('stop','db')
elif a.action=='test':
 if not a.evidence:raise SystemExit('--evidence outside repository required')
 evidence=a.evidence.resolve()
 if evidence==ROOT or ROOT in evidence.parents:raise SystemExit('Evidence must be outside repository')
 evidence.mkdir(parents=True,exist_ok=True)
 required=['ConnectionStrings__Catalog','PARKVISION_PUBLIC_CONNECTION','PARKVISION_INGEST_CONNECTION','PARKVISION_HISTORY_TEST_CONNECTION']
 if any(not env.get(k) for k in required):raise SystemExit('Current API suite requires four explicit disposable fixture connections and prior real Engine/Agent E2E. Do not run destructive catalog/history fixtures on the running demonstration DB. See docs/operations/PUBLIC-AVAILABILITY.md')
 run(['dotnet','tool','restore']);run(['dotnet','restore','--locked-mode']);run(['dotnet','test','-c','Release','--no-restore','--logger','trx;LogFileName=integration.trx','--results-directory',str(evidence)])
