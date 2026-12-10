"""Independent original Engine map validator; requires Engine base deps, never ML extras."""
import argparse,sys,json,hashlib
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--engine-src',type=Path,required=True);a=p.parse_args();sys.path.insert(0,str(a.engine_src))
from parkvision.spatial.model import load_map
root=Path(__file__).resolve().parents[2]
for file in sorted((root/'contracts/engine-bridge/v1/fixtures').glob('*.spatialmap.json')):
 m=load_map(file);print(json.dumps({'file':file.name,'sha256':hashlib.sha256(file.read_bytes()).hexdigest(),'parkings':len(m['parkings']),'features':len(m['features']),'valid':True}))
assert 'torch' not in sys.modules

# Validate the actual new runtime fixture separately; never rewrite v1 evidence.
from parkvision.publication import identity,read_document,validate_event
source=root/'contracts/engine-source/v2/fixtures'
snapshot=read_document((source/'runtime.snapshot.json').read_bytes())
event=read_document((source/'runtime.event.json').read_bytes())
assert validate_event(event,snapshot,allow_legacy=False)==identity(snapshot,allow_legacy=False)
print(json.dumps({'source_schema':2,'publication':snapshot['publication'],'valid_pair':True}))
assert 'torch' not in sys.modules
