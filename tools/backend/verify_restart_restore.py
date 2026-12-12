"""Targeted local restart/full-restore/partial-restore fencing checks, not a DR drill."""
import asyncio,importlib.util,json,os,signal,subprocess,sys,time,urllib.request,uuid
from pathlib import Path
import grpc
# Keep the common fixture arguments small and explicit.
extra={}
for option in ['--backend-pid','--restore-database']:
 i=sys.argv.index(option);extra[option]=sys.argv[i+1];del sys.argv[i:i+2]
spec=importlib.util.spec_from_file_location('fixture',Path(__file__).with_name('verify_ingest.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
W=h.W;R=Path(__file__).resolve().parents[2];dll=str(R/'apps/api/bin/Release/net11.0/ParkVision.Api.dll');children=[];checks=[]
def check(n,v):
 if not v:raise AssertionError(n)
 checks.append(n)
def env(database,epoch,port=57443,http=55186):
 cs=f'Host=127.0.0.1;Port=55442;Database={database};'
 return dict(os.environ,ConnectionStrings__Catalog=cs+'Username=parkvision_public;Password=m22-public-local',ConnectionStrings__Integration=cs+'Username=parkvision_ingest;Password=m22-runtime-local',Integration__Enabled='true',Integration__InstallationEpoch=epoch,Integration__BindAddress='127.0.0.1',Integration__Port=str(port),Integration__CatalogPort=str(http),Integration__Certificate=str(W/'pki/server.crt'),Integration__PrivateKey=str(W/'pki/server.key'),Integration__ClientCA=str(W/'pki/ca.crt'),History__WorkerEnabled='false')
def launch(settings,label):
 p=subprocess.Popen(['dotnet',dll],cwd=R,env=settings,stdout=(W/'logs'/f'{label}.log').open('w'),stderr=subprocess.STDOUT);children.append(p);return p
async def ready(p):
 for _ in range(100):
  if p.poll() is not None:raise AssertionError('backend failed startup')
  try:
   with urllib.request.urlopen('http://127.0.0.1:55186/health/integration',timeout=.3) as r:
    if r.status==200:return
  except Exception:pass
  await asyncio.sleep(.05)
 raise AssertionError('readiness timed out')
def withdraw(g,run):return h.p.WithdrawRequest(request_id=uuid.uuid4().hex,agent_id=h.config['agent_id'],installation_epoch=h.config['installation_epoch'],parking_id=h.parking,fencing_generation=g.fencing_generation,lease_id=g.lease_id,agent_session_id=g.agent_session_id,run_id=run,reason=h.p.OPERATOR_STOP)
async def main():
 old_epoch=h.config['installation_epoch'];source=h.args.disposable_database
 p=launch(env(source,old_epoch,57444,55187),'second-host');await asyncio.to_thread(p.wait,10);check('concurrent_host_cannot_own_ingress',p.returncode!=0 and 'already owns ingress' in (W/'logs/second-host.log').read_text())
 async with h.channel() as channel:
  call,g=await h.open_call(channel);run=uuid.uuid4().hex;check('pre_restart_publication',(await h.send(call,h.frozen(g,run,0))).disposition==h.p.ACCEPTED)
  oldrow=json.loads(h.sql(f'SELECT row_to_json(a)::text FROM engine_integration.authority a WHERE parking_id={h.literal(h.parking)}'))
  os.kill(int(extra['--backend-pid']),signal.SIGTERM);call.cancel();await asyncio.sleep(.5)
  primary=launch(env(source,old_epoch),'restart-host');await ready(primary)
  await h.error_status(lambda:h.open_call(channel,g),grpc.StatusCode.FAILED_PRECONDITION,'old_resume_fenced_after_restart');checks.append('old_resume_fenced_after_restart')
  check('restart_removes_current_before_ready',h.sql(f'SELECT count(*) FROM engine_integration.current_state WHERE parking_id={h.literal(h.parking)}')=='0')
  call,g2=await h.open_call(channel);r2=uuid.uuid4().hex;check('new_generation_after_restart',g2.fencing_generation>g.fencing_generation and (await h.send(call,h.frozen(g2,r2,0))).disposition==h.p.ACCEPTED)
  delayed=await h.rpc.AgentControlStub(channel).Withdraw(withdraw(g,run));check('pre_restart_withdrawal_cannot_remove_new_state',delayed.disposition==h.p.TARGET_FENCED and h.sql(f'SELECT run_id FROM engine_integration.current_state WHERE parking_id={h.literal(h.parking)}')==r2)
  new_epoch=str(uuid.uuid4());restored=extra['--restore-database']
  candidate=launch(env(restored,new_epoch,57444,55187),'old-full-restore');await asyncio.to_thread(candidate.wait,10);check('full_restore_old_epoch_fails_startup',candidate.returncode!=0 and 'installation_epoch mismatch' in (W/'logs/old-full-restore.log').read_text())
  owner=f'Host=127.0.0.1;Port=55442;Database={source};Username=postgres;Password=m22-disposable-local'
  subprocess.run(['dotnet',dll,'--integration-admin','rotate-installation','--epoch',new_epoch],cwd=R,env=dict(os.environ,ConnectionStrings__IntegrationAdmin=owner),check=True,stdout=subprocess.DEVNULL)
  await h.error_status(lambda:h.send(call,h.frozen(g2,r2,1,previous=0)),grpc.StatusCode.UNAVAILABLE,'old_host_fenced_after_epoch_rotation');checks.append('old_host_fenced_after_epoch_rotation');call.cancel();primary.terminate();await asyncio.to_thread(primary.wait,10)
  stale=launch(env(source,old_epoch,57444,55187),'old-source-host');await asyncio.to_thread(stale.wait,10);check('original_host_old_external_epoch_fails_startup',stale.returncode!=0 and 'installation_epoch mismatch' in (W/'logs/old-source-host.log').read_text())
  h.config['installation_epoch']=new_epoch;(W/'epoch.txt').write_text(new_epoch);(W/'agent-config.json').write_text(json.dumps(h.config,indent=2))
  primary=launch(env(source,new_epoch),'new-epoch-host');await ready(primary)
  call,g3=await h.open_call(channel);r3=uuid.uuid4().hex;check('new_epoch_publication',(await h.send(call,h.frozen(g3,r3,0))).disposition==h.p.ACCEPTED)
  newrow=h.sql(f'SELECT row_to_json(a)::text FROM engine_integration.authority a WHERE parking_id={h.literal(h.parking)}')
  def restore_row(raw):
   cols=list(oldrow);assign=','.join(cols);values=','.join('b.'+c for c in cols)
   h.sql(f'UPDATE engine_integration.authority SET ({assign})=(SELECT {values} FROM json_populate_record(NULL::engine_integration.authority,{h.literal(raw)}::json) b) WHERE parking_id={h.literal(h.parking)}')
  restore_row(json.dumps(oldrow));check('partial_restore_stale_authority_cannot_commit',(await h.send(call,h.frozen(g3,r3,1,previous=0))).disposition==h.p.FENCED)
  restore_row(newrow);await h.rpc.AgentControlStub(channel).Withdraw(withdraw(g3,r3));call.cancel()
 result=dict(classification=__doc__,checks=checks,passed=len(checks),external_epoch_rotated=True);(W/'restart-restore-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
try:asyncio.run(main())
finally:
 for p in children:
  if p.poll() is None:p.terminate()
 for p in children:
  try:p.wait(timeout=10)
  except subprocess.TimeoutExpired:p.kill();p.wait()
