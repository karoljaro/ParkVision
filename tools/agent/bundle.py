"""Build an offline container context, verifying the accepted Engine wheel."""

import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--work", type=Path, required=True)
p.add_argument("--engine-wheel", type=Path, required=True)
a = p.parse_args()
if (
    hashlib.sha256(a.engine_wheel.read_bytes()).hexdigest()
    != "880019a2eb6ee745ffb2986f9c954232a86e9a6e6f77a80d646f759b7df8019e"
):
    p.error("Expected accepted Engine 0.3.3 wheel; no silent rebuild/substitution")
a.work.mkdir(parents=True, exist_ok=False)
wheels = a.work / "wheels"
wheels.mkdir()
subprocess.run(
    [
        sys.executable,
        "-m",
        "pip",
        "download",
        "--only-binary=:all:",
        "--require-hashes",
        "-r",
        str(ROOT / "apps/engine-agent/requirements.lock"),
        "-d",
        str(wheels),
    ],
    check=True,
)
subprocess.run(
    [sys.executable, "-m", "hatchling", "build", "-t", "wheel", "-d", str(wheels)],
    cwd=ROOT / "apps/engine-agent",
    check=True,
)
shutil.copy2(a.engine_wheel, wheels / a.engine_wheel.name)
for name in ["Containerfile", "requirements.lock"]:
    shutil.copy2(ROOT / "apps/engine-agent" / name, a.work / name)
manifest = {
    str(f.relative_to(a.work)): hashlib.sha256(f.read_bytes()).hexdigest()
    for f in a.work.rglob("*")
    if f.is_file()
}
import json

(a.work / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
