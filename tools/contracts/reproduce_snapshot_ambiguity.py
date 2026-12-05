"""Run against unchanged Engine sources; output directory must be disposable."""
import argparse,json,sys
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--engine-src',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
sys.path.insert(0,str(a.engine_src))
from parkvision.capture.occupancy_output import LiveOutput
s={'schema_version':1,'value':'same'}
results=[]
for crash in [True,False]:
 d=a.output/('crash' if crash else 'complete');d.mkdir(parents=True,exist_ok=False)
 with LiveOutput(d) as writer:
  writer.publish({'event_index':0,'snapshot':s},s)
  checks=0
  def guard():
   global checks
   checks+=1
   if crash and checks==2:raise OSError('simulated stop after journal fsync, before replace')
  try:writer.publish({'event_index':1,'snapshot':s},s,check_current=guard)
  except OSError:pass
 results.append({'snapshot':(d/'snapshot.json').read_bytes(),'journal':(d/'events.jsonl').read_bytes(),'last_replaced_event_index':0 if crash else 1})
assert results[0]['snapshot']==results[1]['snapshot'] and results[0]['journal']==results[1]['journal']
print(json.dumps({'identical_snapshot_bytes':True,'identical_journal_bytes':True,'matching_indices':[0,1],'actual_last_replace_indices':[0,1],'conclusion':'snapshot/journal content alone cannot identify completed atomic publication'}))
