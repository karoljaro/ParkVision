"""Scoped M6 browser fixture: real Agent/CPU Engine + real stateless routing facade.

The road runner has a pinned synthetic map and injected test-only authority,
exactly as in accepted M5 tests. It never simulates runtime configuration ACKs.
The separate real unit handles all browser-driven package/lifecycle operations.
"""
import argparse,asyncio,hashlib,json,signal
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
from parkvision_agent.config import load
from parkvision_agent.runtime import Agent
from parkvision_agent import integration_pb2 as p
ap=argparse.ArgumentParser();ap.add_argument('--work',type=Path,required=True);a=ap.parse_args();W=a.work
async def main():
 doc,units=load(W/'runtime/agent.json');agent=await Agent.create(doc,units);done=asyncio.Event()
 for sig in [signal.SIGTERM,signal.SIGINT]:asyncio.get_running_loop().add_signal_handler(sig,done.set)
 async def clock():
  while not done.is_set():
   temporary=W/'clock.next';temporary.write_text(json.dumps(dict(uncertainty_ms=1,observed_at_utc=datetime.now(timezone.utc).isoformat())));temporary.replace(W/'clock.json');await asyncio.sleep(.2)
 proof=asyncio.create_task(clock());await asyncio.sleep(.05);await agent.recover()
 real=list(agent.runners.values());spatial=json.loads((W/'road-map.json').read_text())
 agent.runners['m6-road-fixture']=SimpleNamespace(unit=SimpleNamespace(spatial=spatial,map_hash=hashlib.sha256((W/'road-map.json').read_bytes()).digest()),recovery_blocked=False,publication=SimpleNamespace(grant=p.SessionGrant(fencing_generation=1)))
 agent.command_locks['m6-road-fixture']=asyncio.Lock()
 control=asyncio.create_task(agent.control());tasks=[asyncio.create_task(r.run())for r in real]
 print('M6 fixture Agent ready: genuine configuration unit + synthetic routing unit',flush=True)
 try:await done.wait()
 finally:
  for r in real:r.shutdown.set();r.reset.set()
  for t in tasks:
   try:await asyncio.wait_for(asyncio.shield(t),25)
   except(TimeoutError,asyncio.CancelledError):t.cancel()
  control.cancel();proof.cancel();await asyncio.gather(control,proof,*tasks,return_exceptions=True);await agent.publication_channel.close();await agent.control_channel.close();agent.spool.close()
asyncio.run(main())
