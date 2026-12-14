"""Export an already accepted Linux CPython 3.15 ML environment, without upgrading it.

Run with its interpreter. The external context contains no models, sources or keys.
Retain the content manifest alongside the image for offline reproduction.
"""
import argparse
import hashlib
import importlib.metadata as md
import json
from pathlib import Path
import shutil
import sys

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--output', type=Path, required=True)
a = p.parse_args()
if sys.version_info[:2] != (3, 15):
    p.error('Accepted CPython 3.15 environment required')
a.output.mkdir(parents=True, exist_ok=False)
names = ['torch', 'torchvision', 'numpy', 'opencv-python-headless', 'pillow',
         'filelock', 'fsspec', 'jinja2', 'markupsafe', 'networkx', 'sympy',
         'mpmath', 'typing_extensions', 'setuptools']
names += [d.metadata['Name'] for d in md.distributions()
          if d.metadata['Name'].lower().startswith('nvidia-')]
versions = {}
for name in sorted(set(names)):
    dist = md.distribution(name)
    versions[name] = dist.version
    base = Path(dist.locate_file('')).resolve()
    for item in dist.files or []:
        rel = Path(item)
        if '..' in rel.parts or '__pycache__' in rel.parts or rel.suffix == '.pyc':
            continue
        source = Path(dist.locate_file(item))
        if not source.is_file():
            raise ValueError(f'Missing installed distribution file: {name}/{item}')
        target = a.output / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
expected=json.loads((Path(__file__).resolve().parents[2]/'deploy/engine-runtime.json').read_text())['packages']
if versions!=expected:
    raise ValueError('ML environment differs from the accepted runtime pin; no silent substitution')
manifest = {'python': sys.version, 'packages': versions, 'files': {}}
for file in sorted(a.output.rglob('*')):
    if file.is_file():
        manifest['files'][str(file.relative_to(a.output))] = hashlib.file_digest(file.open('rb'), 'sha256').hexdigest()
a.output.with_suffix('.manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
print(json.dumps({'packages': versions, 'files': len(manifest['files'])}))
