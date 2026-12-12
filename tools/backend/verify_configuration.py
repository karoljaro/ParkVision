"""Concurrent ingest versus the existing immutable catalog importer, real row locks."""
import asyncio,copy,hashlib,importlib.util,json,os,subprocess,time,uuid
from pathlib import Path
import grpc
spec=importlib.util.spec_from_file_location('fixture',Path(__file__).with_name('verify_ingest.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
W=h.W;R=Path(__file__).resolve().parents[2];checks=[]
def check(n,v):
 if not v:raise AssertionError(n)
 checks.append(n)
def admin(*args):
 p=subprocess.run(['dotnet',str(R/'apps/api/bin/Release/net11.0/ParkVision.Api.dll'),*args],cwd=R,env=dict(os.environ,ConnectionStrings__Catalog=os.environ["ConnectionStrings__Catalog"]+";Application Name=parkvision-config-test"),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
 if p.returncode:raise RuntimeError(p.stdout)
async def main():
 folder=W/'benchmark-worker-off-500';h.policy=json.loads((folder/'policy.json').read_bytes());h.parking=h.policy['parking_id'];mp=json.loads((folder/'map.json').read_bytes());oldmap=copy.deepcopy(mp)
 policy=copy.deepcopy(h.policy);pp=folder/'revision-2-policy.json';mp['revision']=2;removed=mp['slots'].pop()['id']
 for c in mp['cameras']:c['projections']=[p for p in c['projections'] if p['slot_id']!=removed]
 path=folder/'revision-2-map.json';path.write_text(json.dumps(mp));policy.update(map_revision=2,map_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),configuration_revision=2);policy['slots']=[s for s in policy['slots'] if s['slot_id']!=removed];pp.write_text(json.dumps(policy))
 async with h.channel() as channel:
  call,g=await h.open_call(channel,target=h.parking);run=uuid.uuid4().hex;check('old_revision_accepted',(await h.send(call,h.frozen(g,run,0))).disposition==h.p.ACCEPTED)
  locker=subprocess.Popen(['podman','exec',h.args.container,'psql','-XAt','-U','postgres','-d',h.args.disposable_database,'-c',f"BEGIN; SELECT parking_id FROM engine_integration.authority WHERE parking_id={h.literal(h.parking)} FOR UPDATE; SELECT pg_sleep(3); COMMIT"],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
  await asyncio.sleep(.2)
  importer=asyncio.create_task(asyncio.to_thread(admin,'--import-map','true','--map',str(path),'--settings',str(folder/'settings.json')))
  for _ in range(50):
   if h.sql("SELECT count(*) FROM pg_stat_activity WHERE application_name='parkvision-config-test' AND wait_event_type='Lock'")=='1':break
   await asyncio.sleep(.03)
  else:raise AssertionError('Importer did not enter the expected authority lock wait')
  try:
   check('old_publication_fenced_after_configuration_lock_wait',(await h.send(call,h.frozen(g,run,1,previous=0))).disposition==h.p.FENCED)
   await importer;locker.communicate(timeout=10)
   check('configuration_fences_old_current',h.sql(f"SELECT count(*) FROM engine_integration.current_state WHERE parking_id={h.literal(h.parking)}")=='0')
   check('old_writer_has_no_new_effect',h.effects(run).split('|')[0]=='1')
   check('configuration_and_gap_commit_together',h.sql(f"SELECT count(*) FROM engine_integration.history_facts WHERE parking_id={h.literal(h.parking)} AND kind='configuration_activated' AND context->'policy'->>'configuration_revision'='2' AND jsonb_array_length(rows)=499")=='1')
  finally:call.cancel()
  admin('--integration-admin','enroll','--agent',h.config['agent_id'],'--certificate',str(W/'pki/agent.crt'),'--policy',str(pp));h.policy=policy
  call,g2=await h.open_call(channel,target=h.parking)
  try:check('new_membership_new_generation_accepted',g2.fencing_generation>g.fencing_generation and (await h.send(call,h.frozen(g2,uuid.uuid4().hex,0))).disposition==h.p.ACCEPTED)
  finally:call.cancel()
 result=dict(classification=__doc__,checks=checks,passed=len(checks));(W/'configuration-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))
asyncio.run(main())
