"""Collect private operations state without a monitoring service or credentials in logs."""
import argparse
import json
from pathlib import Path
import time
import urllib.request

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--operations',required=True,help='Private loopback operations URL, e.g. http://127.0.0.1:9191')
p.add_argument('--agent-state',type=Path,action='append',default=[])
a=p.parse_args()
with urllib.request.urlopen(a.operations.rstrip('/')+'/operations/status',timeout=5) as r:
    backend=json.load(r)
agents=[]
for directory in a.agent_state:
    path=directory/'diagnostics.json'
    if path.is_symlink() or path.stat().st_size>131072:raise ValueError('invalid private diagnostic file')
    value=json.loads(path.read_bytes());value['measurement_stale']=not 0<=time.time()-value['observed_at_unix']<10
    agents.append(value)
print(json.dumps({'backend':backend,'agents':agents},indent=2))
