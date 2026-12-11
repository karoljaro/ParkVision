#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
WORK=$(realpath "${1:?Pass prepared work directory}")
NAME="pv-m20-review-$$"
PYTHON_IMAGE='docker.io/library/python:3.15.2-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e'
RUNTIME_IMAGE='mcr.microsoft.com/dotnet/aspnet:11.0.0-resolute@sha256:3723d866fb35d0169bb7725184bd20cffe7dc90f0a20c24669db0086b53fbabc'
DB_IMAGE='docker.io/postgis/postgis:18-3.7@sha256:ec3880869c4bfcb3d395ccd36093e7105d8af7f0508b7fe162683aaafb97083e'
cleanup() {
  podman rm -f "$NAME-client" "$NAME-retry" >/dev/null 2>&1 || true
  podman rm -f "$NAME-server" "$NAME-db" >/dev/null 2>&1 || true
  podman network rm "$NAME-net" >/dev/null 2>&1 || true
  podman volume rm "$NAME-data" >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM
: "${M20_PYTHON:?Set M20_PYTHON to pinned Python 3.15 venv interpreter}"
"$M20_PYTHON" -m pip download --only-binary=:all: --require-hashes -r "$ROOT/experiments/m20-grpc/requirements.lock" -d "$WORK/wheels"
podman network create "$NAME-net"
podman run -d --name "$NAME-db" --network "$NAME-net" -e POSTGRES_PASSWORD=m20-disposable-only -v "$NAME-data:/var/lib/postgresql:Z" "$DB_IMAGE"
i=0
until podman exec "$NAME-db" pg_isready -U postgres >/dev/null 2>&1; do
  i=$((i+1)); [ "$i" -lt 30 ] || exit 1; sleep 1
done
podman exec "$NAME-db" psql -U postgres -v ON_ERROR_STOP=1 -c 'CREATE TABLE m20_transport_receipts(seq bigint GENERATED ALWAYS AS IDENTITY,probe_key text PRIMARY KEY,envelope_wire bytea NOT NULL,hash bytea NOT NULL); SHOW fsync; SHOW synchronous_commit;'
podman run -d --name "$NAME-server" --network "$NAME-net" --userns keep-id --user "$(id -u):$(id -g)" --read-only --tmpfs /tmp:rw \
  -e M20_CERTS=/certs -e M20_MAP=/inputs/engine.map.json -e M20_PORT=58447 -e Logging__LogLevel__Default=Warning \
  -e "M20_DB=Host=$NAME-db;Database=postgres;Username=postgres;Password=m20-disposable-only" \
  -v "$WORK/certs:/certs:ro,z" -v "$WORK/server:/app:ro,z" -v "$WORK/evidence:/inputs:ro,z" "$RUNTIME_IMAGE" dotnet /app/Probe.dll
client() {
  CONTAINER=$1; shift
  podman run --name "$CONTAINER" --network "container:$NAME-server" --userns keep-id --user "$(id -u):$(id -g)" --read-only --tmpfs /tmp:rw,exec \
    -e PYTHONPATH=/tmp/site:/generated -v "$WORK/wheels:/wheels:ro,z" -v "$WORK/generated:/generated:ro,z" -v "$WORK/certs:/certs:ro,z" \
    -v "$ROOT/experiments/m20-grpc:/probe:ro,z" -v "$WORK/evidence:/evidence:rw,z" "$PYTHON_IMAGE" sh -c "$*"
}
# The enrolled client awaits real mTLS channel readiness; this sleep only avoids an immediate startup race.
sleep 1
client "$NAME-client" 'python -m pip install --no-index --find-links=/wheels --require-hashes --target /tmp/site -r /probe/requirements.lock && python /probe/client.py --target localhost:58447 --certs /certs --evidence /evidence --label container && python /probe/commit_client.py --target localhost:58447 --certs /certs --evidence /evidence --label container'
podman restart "$NAME-db" "$NAME-server"
i=0
until podman exec "$NAME-db" pg_isready -U postgres >/dev/null 2>&1; do
  i=$((i+1)); [ "$i" -lt 30 ] || exit 1; sleep 1
done
sleep 1
client "$NAME-retry" 'python -m pip install --no-index --find-links=/wheels --require-hashes --target /tmp/site -r /probe/requirements.lock && python /probe/commit_client.py --target localhost:58447 --certs /certs --evidence /evidence --label restart --retry-key "$(cat /evidence/container-retry-key.txt)"'
podman logs "$NAME-server" > "$WORK/evidence/container-server.log" 2>&1
podman inspect "$NAME-server" "$NAME-db" --format '{{.Name}} {{.ImageName}} {{.Image}}' > "$WORK/evidence/container-images.txt"
