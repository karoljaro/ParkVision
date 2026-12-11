"""Generate the production client's package from the single integration.proto."""

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
p = argparse.ArgumentParser(description=__doc__)
p.add_argument(
    "--descriptor", type=Path, default=Path("/tmp/parkvision-agent-integration.pb")
)
p.add_argument(
    "--output", type=Path, default=ROOT / "apps/engine-agent/src/parkvision_agent"
)
a = p.parse_args()
a.output.mkdir(parents=True, exist_ok=True)
subprocess.run(
    [
        sys.executable,
        "-m",
        "grpc_tools.protoc",
        "-I",
        str(ROOT / "contracts/engine-grpc/v1"),
        "--python_out=" + str(a.output),
        "--grpc_python_out=" + str(a.output),
        "--descriptor_set_out=" + str(a.descriptor),
        str(ROOT / "contracts/engine-grpc/v1/integration.proto"),
    ],
    check=True,
)
generated = a.output / "integration_pb2_grpc.py"
# grpc_tools emits an absolute sibling import; package it without sys.path hacks.
generated.write_text(
    generated.read_text().replace(
        "import integration_pb2 as integration__pb2",
        "from . import integration_pb2 as integration__pb2",
    )
)
