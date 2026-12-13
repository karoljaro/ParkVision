"""Build a small reproducible MLD dataset, never a public OSRM demo service.

Input PBF must be a predownloaded real OSM extract (e.g. Monaco); records exact
bytes/hash and OSRM digest. Output/evidence must be outside the repository.
"""
import argparse, hashlib, json, os, shutil, subprocess
from pathlib import Path
IMAGE='ghcr.io/project-osrm/osrm-backend:v26.11.0-debian@sha256:641770fc71eb46209353a547143b13237bb63bd984cc38ddaa20f6c666bda8dd'
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('--pbf',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
p.add_argument('--source-url',required=True);p.add_argument('--container',default='parkvision-m5-osrm');p.add_argument('--port',type=int,default=55005)
a=p.parse_args();root=Path(__file__).resolve().parents[2];out=a.output.resolve()
if out==root or root in out.parents or not 1<=a.pbf.stat().st_size<=5*1024**2:raise SystemExit('External output and real extract <=5 MiB required')
out.mkdir(parents=True,exist_ok=True)
if a.pbf.resolve()!=out/'region.osm.pbf':shutil.copyfile(a.pbf,out/'region.osm.pbf')
pod=['podman']
if os.environ.get('CONTAINER_HOST'):pod+=['--remote','--url',os.environ['CONTAINER_HOST']]
for binary,options in [('osrm-extract',['-p','/opt/car.lua','/data/region.osm.pbf']),('osrm-partition',['/data/region.osrm']),('osrm-customize',['/data/region.osrm'])]:
    with (out/(binary+'.log')).open('w') as log:
        subprocess.run(pod+['run','--rm','--cpus','2','--memory','2g','-v',str(out)+':/data:Z',IMAGE,binary,'--threads','2',*options],check=True,stdout=log,stderr=subprocess.STDOUT)
subprocess.run(pod+['run','-d','--name',a.container,'--cpus','2','--memory','512m','--read-only','--cap-drop=ALL','--security-opt=no-new-privileges','-p',f'127.0.0.1:{a.port}:5000','-v',str(out)+':/data:ro,Z',IMAGE,'osrm-routed','--algorithm','mld','--threads','2','/data/region.osrm'],check=True)
manifest={'classification':'real_osm_extract','source_url':a.source_url,'input_sha256':hashlib.sha256(a.pbf.read_bytes()).hexdigest(),'input_bytes':a.pbf.stat().st_size,'image':IMAGE,'profile':'car.lua','pipeline':'MLD','files':{x.name:hashlib.sha256(x.read_bytes()).hexdigest() for x in out.glob('region.osrm.*')}}
(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps({k:v for k,v in manifest.items() if k!='files'}))
