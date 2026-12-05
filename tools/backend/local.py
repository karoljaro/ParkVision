"""Reproducible, loopback-only Podman environment. Never touches Engine or Git."""
import argparse,os,secrets,subprocess,time,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];COMPOSE=ROOT/'deploy/compose';ENV=COMPOSE/'.env'
p=argparse.ArgumentParser();p.add_argument('action',choices=['up','demo','status','stop','test']);p.add_argument('--evidence',type=Path);a=p.parse_args()
if not ENV.exists():
 data={'POSTGRES_PASSWORD':secrets.token_urlsafe(32),'PARKVISION_PUBLIC_PASSWORD':secrets.token_urlsafe(32),'PARKVISION_DB_PORT':'55440','PARKVISION_API_PORT':'5186','PARKVISION_AUDIENCE':'live'}
 fd=os.open(ENV,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
 with os.fdopen(fd,'w') as f:f.write(''.join(f'{k}={v}\n' for k,v in data.items()))
data=dict(line.split('=',1) for line in ENV.read_text().splitlines() if line and not line.startswith('#'));env=os.environ.copy();env.update(data)
def run(args,**kw):return subprocess.run(args,cwd=ROOT,env=env,check=True,**kw)
def compose(*args,**kw):return run(['podman-compose','--env-file',str(ENV),'-f',str(COMPOSE/'compose.yaml'),'--profile','tools',*args],**kw)
if a.action in ['up','demo']:
 compose('up','-d','db')
 # pg_isready may fail during startup; retry without check=True.
 for _ in range(60):
  ready=subprocess.run(['podman-compose','--env-file',str(ENV),'-f',str(COMPOSE/'compose.yaml'),'exec','-T','db','pg_isready','-U','postgres','-d','parkvision'],cwd=ROOT,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
  if ready.returncode==0:break
  time.sleep(.5)
 else:raise RuntimeError('Database readiness timeout')
 compose('build','api')
 compose('run','--rm','migrate')
 compose('exec','-T','db','psql','-U','postgres','-d','parkvision','-v','ON_ERROR_STOP=1','-f','-',input=(COMPOSE/'public-role.sql').read_text().replace(":'public_password'","'"+data['PARKVISION_PUBLIC_PASSWORD'].replace("'","''")+"'").encode())
 if a.action=='demo':
  # Mount only small fixture inputs. Source files are read-only.
  compose('run','--rm','-v',str(ROOT/'contracts/engine-bridge/v1/fixtures')+':/fixtures:ro,z','migrate','--import-map','true','--map','/fixtures/two-independent-parkings.spatialmap.json','--settings','/fixtures/demo-import.json')
  data['PARKVISION_AUDIENCE']='demonstration';ENV.write_text(''.join(f'{k}={v}\n' for k,v in data.items()));env.update(data)
 compose('up','-d','--force-recreate','api')
 for _ in range(60):
  try:
   assert urllib.request.urlopen('http://127.0.0.1:'+data['PARKVISION_API_PORT']+'/health/ready',timeout=1).status==200;break
  except Exception:time.sleep(.5)
 else:raise RuntimeError('API readiness timeout')
 print('API: http://127.0.0.1:'+data['PARKVISION_API_PORT']+'/api/v1/parkings; audience='+data['PARKVISION_AUDIENCE'])
elif a.action=='status':compose('ps')
elif a.action=='stop':compose('stop')
elif a.action=='test':
 if not a.evidence:raise SystemExit('--evidence outside repository required')
 evidence=a.evidence.resolve()
 if evidence==ROOT or ROOT in evidence.parents:raise SystemExit('Evidence must be outside repository')
 evidence.mkdir(parents=True,exist_ok=True)
 env['ConnectionStrings__Catalog']='Host=127.0.0.1;Port='+data['PARKVISION_DB_PORT']+';Database=parkvision;Username=postgres;Password='+data['POSTGRES_PASSWORD']
 env['PARKVISION_PUBLIC_CONNECTION']='Host=127.0.0.1;Port='+data['PARKVISION_DB_PORT']+';Database=parkvision;Username=parkvision_public;Password='+data['PARKVISION_PUBLIC_PASSWORD']
 run(['dotnet','tool','restore']);run(['dotnet','restore','--locked-mode']);run(['dotnet','test','-c','Release','--no-restore','--logger','trx;LogFileName=integration.trx','--results-directory',str(evidence)])
