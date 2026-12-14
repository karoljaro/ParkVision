"""Prepare the existing Agent bundle with a separate accepted Engine ML runtime."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]

def build(work, engine_python, engine_wheel):
    work=work.resolve()
    if work==ROOT or ROOT in work.parents:
        raise ValueError('External build directory required')
    work.mkdir(parents=True,exist_ok=False,mode=0o700)
    subprocess.run([sys.executable,'-m','venv',str(work/'build-env')],check=True)
    python=str(work/'build-env/bin/python')
    subprocess.run([python,'-m','pip','install','--only-binary=:all:','--require-hashes','-r',str(ROOT/'apps/engine-agent/requirements-build.lock')],check=True)
    context=work/'context'
    subprocess.run([python,str(ROOT/'tools/agent/bundle.py'),'--work',str(context),'--engine-wheel',str(engine_wheel.resolve())],check=True)
    # Preserve the venv interpreter path; resolving its symlink selects system Python.
    subprocess.run([str(engine_python.absolute()),str(ROOT/'tools/runtime/export_engine.py'),'--output',str(context/'runtime-site')],check=True)
    shutil.copyfile(ROOT/'deploy/compose/Containerfile.engine-agent',context/'Containerfile')
    shutil.copytree(ROOT/'apps/engine-agent/src/parkvision_agent',context/'agent-source',ignore=shutil.ignore_patterns('__pycache__'))
    return context

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--work',type=Path,required=True)
    p.add_argument('--engine-python',type=Path,required=True)
    p.add_argument('--engine-wheel',type=Path,required=True)
    a=p.parse_args();print(build(a.work,a.engine_python,a.engine_wheel))
