# M2.0 compatibility laboratory

This is an isolated experiment, not the Engine Agent or production backend ingest. The production API project, Engine source, migrations and public REST/SSE contracts are unchanged. The only implemented gRPC service is `CompatibilityProbe`. The two planned services in `integration.proto` are not registered or implemented.

Tested pins: Python3.15.2; grpcio/grpcio-tools1.86.0; protobuf7.37.0; .NET SDK11.0.100/runtime11.0.0/C#15; Grpc.AspNetCore2.85.0, Google.Protobuf3.37.0 and Grpc.Tools2.86.0. Both protoc binaries report35.1. Python requirements.lock includes exact Linux x86_64 wheel hashes. The .NET project has its own NuGet lock and does not change central production pins.

## Local reproduction

Run from the repository root, using a new empty work directory outside Git:

```sh
python3.15 -m venv /tmp/pv-m20-review-venv
/tmp/pv-m20-review-venv/bin/python -m pip install --only-binary=:all: --require-hashes -r experiments/m20-grpc/requirements.lock
/tmp/pv-m20-review-venv/bin/python -m pip check
/tmp/pv-m20-review-venv/bin/python experiments/m20-grpc/run_local.py \
  --work /tmp/pv-m20-review \
  --engine-output '/path/to/original/Engine/output' \
  --map contracts/engine-bridge/v1/fixtures/two-independent-parkings.spatialmap.json
```

The original Engine output must contain a complete successful `snapshot.json` and matching `events.jsonl`. The execution report records the actual accepted v0.3.3 PI01 replay output used in this run. Its terminal snapshot is an **original captured file**. The second benchmark uses the accepted source-v2 observation fixture, whose provenance explicitly says it was selected from a journal and pretty formatted; that fixture is not claimed to be an originally captured intermediate atomic file. Both have two parkings and are demonstration data. This transport fixture deliberately exercises the full accepted C# source validator and both parking scopes. It is not proof of acceptance by the future single-parking production profile. The probe's application enrollment authorizes only `m20-agent`; it checks actual map/configuration hashes but omits production lease/authority/freshness policies.

`prepare.py` generates a disposable CA, server cert, enrolled agent cert, CA-trusted unenrolled agent and rogue self-signed client. Private keys stay in the work/certs directory with0600 permissions. It refuses to overwrite an existing certificate directory. The server requires client certificates, validates the custom CA/EKU chain and maps exact SAN URI to enrollment; the trusted-but-unenrolled client is denied separately from TLS trust. RevocationMode.NoCheck is test PKI behavior, not a production revocation strategy. No real secrets are needed or stored in this repository.

`run_local.py` generates Python code into work/generated, invokes Grpc.Tools during C# build from the **same** integration.proto, checks the descriptor baseline, publishes, waits for real mTLS readiness, runs the test suite, and stops its own server. Tests cover unary/client/server/bidirectional streaming; original byte/hash/uint64/Unicode roundtrip; bad hashes/identity/presence/pins/enums/scopes; reconnect and stream cancellation/deadlines; actual HTTP/2 blocking with a slow consumer; bounded application queue; max message rejection; actual gRPC gzip request compression. The remote status injected for stream interruption is followed by opening a new stream/channel; this is not a WAN packet-loss test.

The checker is a conservative structural gate for this package, not a semantic compatibility oracle. It detects field type/number/name/presence/oneof changes, unreserved removals/reuse, enum renumber/reuse and RPC signature/streaming changes. Additive ignorable fields are allowed. Deleted fields/enums must reserve both names and numbers. Unknown Protobuf fields remain in frozen bytes/fingerprint; unknown safety enums are rejected. Required behavior changes require a new negotiated version and review even when the descriptor gate passes. Suggested CI: locked restore → generate both languages → descriptor gate/negative controls → build → local mTLS tests → actual PostgreSQL commit test. The repository's default application CI/solution is not modified to run an experiment implicitly.

## PostgreSQL commit boundary

Create a **disposable** PostgreSQL18/PostGIS3.7 database with disk storage (not tmpfs) and this table:

```sql
CREATE TABLE m20_transport_receipts(
  seq bigint GENERATED ALWAYS AS IDENTITY,
  probe_key text PRIMARY KEY,
  envelope_wire bytea NOT NULL,
  hash bytea NOT NULL
);
SHOW fsync;
SHOW synchronous_commit;
SHOW full_page_writes;
```

Set `M20_DB` to its Npgsql connection string before running `run_local.py`. Use only test credentials; do not put production connection strings in commands or logs. `CommitProbe` uses real transactions: exception before commit rolls back; exception after commit before reply produces duplicate on identical retry; changed frozen metadata under the same test key conflicts. The reply is sent after CommitAsync. This ledger **does not** implement production publication identity keys, lease/fencing, projection/history/outbox or permissions. Its test key and fault injection are outside the frozen envelope, exclusively for the laboratory. A successful ledger reply must not be reported as a verified production durable ACK.

To time the fixture path with a running probe server and the accepted Engine environment:

```sh
PYTHONPATH=/tmp/pv-m20-review/generated:/path/to/grpc-venv/lib64/python3.15/site-packages:apps/engine/src \
  apps/engine/.venv/bin/python experiments/m20-grpc/pipeline_probe.py \
  --target localhost:58447 --certs /tmp/pv-m20-review/certs \
  --evidence /tmp/pv-m20-review/evidence
```

This path uses the unmodified accepted LiveOutput writer on a full fixture with a new **synthetic test identity** and a real filesystem. A wrapper records monotonic time immediately after actual os.replace returns. It includes directory fsync, current read, envelope, spool fsync, mTLS and COMMIT/reply of the isolated ledger; it excludes inference and the unimplemented production Agent/authority/projections. The measured reply time bounds commit completion from above. Neither this test nor a process restart simulates device power loss.

## Container reproduction

Use `run_containers.sh WORK` after the local runner prepared WORK (certs/generated/server/evidence). It downloads only pinned wheels, uses pinned Python/ASP.NET/PostGIS image digests, creates an isolated network and a disposable disk DB volume, runs the same client suite and ledger cases, restarts server and DB, and checks duplicate again. The two application containers use a shared network namespace for the localhost SAN, as in a pod; this proves container interoperability, not real remote-network performance. Mounts are read-only except evidence/tmp; applications run with the invoking UID via rootless keep-id. Generated private keys are never copied into an image or the repository. The script cleans up only its own containers/network/volume. The size experiment `history.sql` can run separately against a new disposable database; it creates schema m20 and must not run against production.

Exact execution commands, initial failures/corrections, raw results, image IDs/digests, resource observations, SHA256 manifests and verdict are in the external M2.0 report. The laboratory's small payload/burst benchmarks are not pilot capacity claims. History oracle `history_model.py` checks a hand-derived25s timeline and Warsaw DST23/25h; it is not the M2.3 worker.
