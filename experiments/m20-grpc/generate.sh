#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
: "${M20_PYTHON:?Set M20_PYTHON to isolated Python 3.15 interpreter}"
: "${M20_GENERATED:?Set M20_GENERATED to output directory outside source tree}"
mkdir -p "$M20_GENERATED"
"$M20_PYTHON" -m grpc_tools.protoc -I "$ROOT/contracts/engine-grpc/v1" -I "$ROOT/experiments/m20-grpc" --python_out="$M20_GENERATED" --grpc_python_out="$M20_GENERATED" --descriptor_set_out="$M20_GENERATED/contracts.pb" --include_imports "$ROOT/contracts/engine-grpc/v1/integration.proto" "$ROOT/experiments/m20-grpc/probe.proto"
