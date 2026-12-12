"""Bounded local soak on verify_ingest.py's disposable work layout.
PARKVISION_M3_PUBLIC_URL / PARKVISION_M3_OPERATIONS_URL select existing listeners.
PARKVISION_SOAK_SECONDS defaults to 1800. Synthetic transport inputs; not CV soak.
"""
import sys,importlib.util,asyncio,time,json,urllib.request,base64,uuid
from pathlib import Path
R=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('fixture',Path(__file__).with_name('verify_ingest.py'));h=importlib.util.module_from_spec(spec);spec.loader.exec_module(h)
W=h.W
import os
BASE=os.environ.get('PARKVISION_M3_PUBLIC_URL','http://127.0.0.1:5186').rstrip('/')
OPS=os.environ.get('PARKVISION_M3_OPERATIONS_URL','http://127.0.0.1:9191').rstrip('/')
DURATION=int(os.environ.get('PARKVISION_SOAK_SECONDS','1800'))
if not 60<=DURATION<=86400:raise ValueError('soak duration outside 60..86400 seconds')
policies=[json.loads((W/f'policy-{i}.json').read_text()) for i in [1,2]]
def get(path,operations=False):return json.load(urllib.request.urlopen((OPS if operations else BASE)+path,timeout=4))
async def main():
 start=time.monotonic();end=start+DURATION;counts=[0,0];errors=[];samples=[]
 async def publisher(i):
  call=None;grant=None;run=None;index=0;heartbeat=0;last=0;c=h.channel()
  try:
   while time.monotonic()<end:
    try:
     h.policy=policies[i];h.parking=h.policy['parking_id']
     if call is None:
      call=h.rpc.PublicationIngestStub(c).Connect(timeout=3600)
      await call.write(h.p.AgentFrame(open=h.p.OpenSession(agent_id=h.config['agent_id'],parking_id=h.parking,installation_epoch=h.config['installation_epoch'],transport_version=1)))
      frame=await call.read();assert frame.WhichOneof('body')=='grant';grant=frame.grant
      run=uuid.uuid4().hex;index=0;heartbeat=0
     h.policy=policies[i];h.parking=h.policy['parking_id']
     item=h.frozen(grant,run,index,previous=index-1 if index else None)
     receipt=await h.send(call,item)
     if receipt.disposition not in (h.p.ACCEPTED,h.p.DUPLICATE):raise RuntimeError('disposition '+str(receipt.disposition))
     counts[i]+=1;index+=1
     if time.monotonic()-last>2:
      heartbeat+=1;await call.write(h.p.AgentFrame(heartbeat=h.p.Heartbeat(lease_id=grant.lease_id,run_id=run,fencing_generation=grant.fencing_generation,heartbeat_sequence=heartbeat)))
      frame=await call.read();assert frame.WhichOneof('body')=='lease' and not frame.lease.fenced;last=time.monotonic()
     await asyncio.sleep(.5)
    except Exception as e:
     errors.append({'t':round(time.monotonic()-start,3),'component':f'publisher{i}','type':type(e).__name__})
     if call:call.cancel()
     call=None;await asyncio.sleep(1)
  finally:
   if call:call.cancel()
   await c.close()
 async def sampler():
  while time.monotonic()<end:
   row={'t':round(time.monotonic()-start,3),'accepted':counts.copy()}
   try:
    row['ops']=await asyncio.to_thread(get,'/operations/status',True)
    for policy in policies:
     token='~'+base64.urlsafe_b64encode(policy['parking_id'].encode()).decode().rstrip('=')
     snap=await asyncio.to_thread(get,'/api/v1/parkings/'+token+'/availability');assert snap['counts']['free']==0 and snap['quality']=='demonstration'
    row['http']='PASS'
   except Exception as e:row['http']=type(e).__name__
   samples.append(row);(W/'soak-progress.json').write_text(json.dumps({'elapsed_seconds':row['t'],'accepted':counts,'errors':errors[-20:],'samples':len(samples)}))
   await asyncio.sleep(10)
 await asyncio.gather(publisher(0),publisher(1),sampler())
 result={'classification':'Local transport/DB/public HTTP soak, two synthetic demonstration streams; no WAN/GPU/field claim','elapsed_seconds':time.monotonic()-start,'accepted':counts,'errors':errors,'samples':samples}
 (W/'soak-result.json').write_text(json.dumps(result,indent=2));print(json.dumps({k:v for k,v in result.items() if k!='samples'}))
asyncio.run(main())
