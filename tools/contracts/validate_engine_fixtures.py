"""Independent original Engine map validator; requires Engine base deps, never ML extras."""
import argparse,sys,json,hashlib
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--engine-src',type=Path,required=True);a=p.parse_args();sys.path.insert(0,str(a.engine_src))
from parkvision.spatial.model import load_map
root=Path(__file__).resolve().parents[2]
for file in sorted((root/'contracts/engine-bridge/v1/fixtures').glob('*.spatialmap.json')):
 m=load_map(file);print(json.dumps({'file':file.name,'sha256':hashlib.sha256(file.read_bytes()).hexdigest(),'parkings':len(m['parkings']),'features':len(m['features']),'valid':True}))
assert 'torch' not in sys.modules
