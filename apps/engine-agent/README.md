# ParkVision Engine Agent (M2.1 candidate)

Linux x86_64, CPython 3.15.2, grpcio 1.86.0, Protobuf 7.37.0. This separate package
supervises the accepted Engine 0.3.3 CLI and initiates outgoing mTLS connections.
It contains no inference, HTTP server or production backend. The backend remains
M2.2. Engine remains independently runnable. This candidate requires independent
review; it does not qualify a parking for live operation.

## Build and installation

From the repository root, create a private environment outside the checkout:

```sh
python3.15 -m venv /tmp/parkvision-agent-build
/tmp/parkvision-agent-build/bin/python -m pip install --only-binary=:all: --require-hashes -r apps/engine-agent/requirements-build.lock
/tmp/parkvision-agent-build/bin/python tools/agent/generate.py --descriptor /tmp/parkvision-integration.pb
cd apps/engine-agent
/tmp/parkvision-agent-build/bin/python -m hatchling build -t wheel -d /tmp/parkvision-agent-dist
```

Install hash-locked `requirements.lock` into a separate runtime environment, then
the accepted Engine wheel and Agent wheel with `pip install --no-deps`. `pip check`
must pass. The accepted Engine wheel SHA256 is
`880019a2eb6ee745ffb2986f9c954232a86e9a6e6f77a80d646f759b7df8019e`.
The Agent runtime uses Engine's pure publication/ID validation and its base map
validator (NumPy/OpenCV); Torch is neither installed nor imported by the Agent.
Provide a **separate** Engine interpreter with the accepted wheel and its pinned
ML dependencies. The CLI bootstrap enables Linux parent-death SIGKILL and then
runs the unchanged Engine CLI. systemd/container cgroups are the outer boundary.

Generate Python from the single proto; the generator fixes only its sibling
package import. Re-generating must reproduce both committed generated files.
`check_contract.py` is a structural gate; API build and semantic tests are still
mandatory. C# consumers use the same proto and accepted Grpc.Tools 2.86.0 /
Google.Protobuf 3.37.0; the M2.1 review evidence includes an actual C# build/run.

## Provisioned configuration

Configuration and pins are local immutable deployment inputs. Remote commands
never supply paths, URLs, source JSON, executable names or shell fragments.
Example shape (all paths are absolute; use actual hashes):

```json
{
  "agent_id": "agent-01",
  "installation_epoch": "provisioned-installation-uuid",
  "target": "ingest.example.internal:7443",
  "ca": "/etc/parkvision/pki/ca.crt",
  "certificate": "/etc/parkvision/pki/agent.crt",
  "private_key": "/etc/parkvision/pki/agent.key",
  "state": "/var/lib/parkvision-agent",
  "clock_proof": null,
  "units": [{
    "parking_id": "parking-01",
    "manifest": {"path": "/etc/parkvision/units/parking-01.json", "sha256": "EXACT_MANIFEST_SHA256"},
    "engine_python": "/opt/parkvision/engine/bin/python"
  }]
}
```

Each manifest uses the existing `parkvision-multi-camera` schema, with one parking
map and the exact camera/configuration pins. One camera still uses that CLI's
multi-camera publication kind. The standalone `parkvision_live_occupancy` producer
is not an activated deployment profile; it is rejected explicitly. Never split a
multi-parking opaque snapshot. Build a single-parking map from its configuration
**before** starting Engine; keep derivation and source provenance. The two real
single-parking demonstration executions and their original journal/current pairs
are in the external M2.1 evidence, not in this repository.

```sh
parkvision-agent --config /etc/parkvision/agent.json --check
parkvision-agent --config /etc/parkvision/agent.json
```

`--check` validates pins and credentials without opening channels or starting
Engine. State directories must belong to the service UID and have mode0700;
private keys require0600. Mount PKI read-only. No TLS target-name override or
verification bypass exists. Server certificate/hostname trust is enforced by
C-core; backend must map the client SAN URI to enrollment and full grants.
Never put credentials, private keys or real RTSP manifests in Git.

For live or state-changing control, `clock_proof` must reference a private file
maintained by a trusted local synchronization/provisioning component:
`{"observed_at_utc":"...+00:00","uncertainty_ms":100}`. The bound is the approved
**combined** Engine/backend uncertainty, not a configured claim of NTP precision.
It expires after10s, must be0..250ms, and cannot be future dated. Without that
attestation live forwarding and control commands are denied. A UTC/monotonic jump
latches failure; restart with a new run/authority after correcting the clock.
Tests explicitly label their generated clock attestation as synthetic.

## Lifecycle and delivery

A grant is backend authority. M2.1 requires `withdrawal_supported=true`, correlated
heartbeat responses and exact parking/epoch/session/lease/generation on resume.
Fresh process startup withdraws persisted old authority before obtaining new
grants; it never restores Engine registry or rewrites old envelope bytes. Session
ownership/run are durable before first send. Old-session spool remains private
quarantine; it cannot be rebound to a new grant. Archive/remove it only in a
separate controlled operational procedure after reconciliation; this release has
no automatic forensic deletion.

The reader scans complete journal lines incrementally with bounded memory and
32MiB work per pass, one retained current candidate, 16MiB line /4MiB snapshot
limits. It validates every new complete record, explicit source v2 identity,
full snapshot equality, scope/session/pins and source context. It never uses the
last write-ahead record as commit proof. Incomplete tails wait up to1s. Full-line
corruption, lost/replaced/truncated journal, rollback/current reuse, unexpected
run change or symlink fail the unit closed. Recovery is an explicit new grant/run,
not repair of Engine's files. Uncaptured indexes produce persistent envelope gaps;
a later full current does not erase those gaps. Journal record hash excludes its
LF delimiter, consistent with the accepted transport fixtures.

SQLite is **only the local Agent spool**, never the future ingest store. It uses
FULL synchronous rollback-journal transactions. Frozen exact Protobuf bytes/hash
are committed before send. ACKs are correlated to in-flight scope/run/index/hash.
Only ACCEPTED/DUPLICATE with commit_sequence acknowledge delivery. Out-of-order
receipts are stored; checkpoints/deletion drain only the contiguous local prefix.
Checkpoint and deletion are one durable transaction, at most one row per commit.
Crashes cannot produce deletion without checkpoint. CONFLICT/STALE/FENCED/REJECTED,
malformed/foreign ACK and transport ambiguity retain the original bytes.

Limits:128MiB and1024 frozen rows per parking,512MiB payload total;496MiB main DB
page cap reserves room for rollback journals. Max4 and16MiB in-flight per parking,
further reduced by backend credits.32 parking units maximum. Run artifacts have
128MiB/unit and512MiB/global stop thresholds, checked off-loop. These polling
thresholds are not filesystem hard quotas: provision a dedicated bounded state
filesystem with space for one16MiB append per active unit, journal rollback and
safety metadata. No automatic history truncation. Source/queue quota errors stop
the affected unit; they never convert stale data to current/free.

Publication and control use separate HTTP/2 channels. A third *service* is not
introduced: the bounded unary `AgentControl.Withdraw` shares the independent
control channel and bypasses publication credits. Its exact request is durable and
hash correlated; disk failure still permits a bounded in-memory safety attempt.
Failure to confirm withdrawal leaves the unit stopped; source/lease deadlines at
the future backend remain mandatory. No safety guarantee under a network partition
is represented as a successful remote withdrawal.

Heartbeat every3s renews only lease, conservatively from its correlated send time;
lease maximum15s. ACK progress timeout5s, stream deadline30min, reconnect backoff
with jitter capped30s and by active lease. Send/read are independent; I/O and JSON
validation run off-loop. Source bytes/deadlines/qualification are never refreshed
by heartbeat, ACK, retry, reconnect or event index.

START/STOP/RESTART accept an empty request, exact local manifest hash as
`desired_revision`, epoch/parking/generation, command ID and deadline <=60s.
A fresh START must obtain its requested generation from backend. Restart requires
fresh higher backend generation/session. Duplicate command IDs return their
persisted result; conflicting bytes reject; crash-in-progress returns
INDETERMINATE without repeating the action. Four bounded handlers, at most one active handler per parking, and per-parking
serialization isolate slow units. Recovery is independently bounded per parking;
a failed old target leaves only that unit stopped and control remains active. No configuration/routing/opaque shell commands.
Engine stop: withdrawal attempt first, SIGTERM,15s grace, process-group SIGKILL.
Startup/restart attempts are capped3 per5min; source failure leaves the unit
stopped until an authorized control operation, rather than a restart loop.

## M2.1 review corrections

The immutable deployment policy pins mode, camera trust/source kind and slot
authorities. Both current and journal records must agree with it; source JSON
cannot upgrade a demonstration deployment to LIVE. Qualified free/occupied rows
require a qualified pinned authority; boolean configuration revisions are denied.
Engine remains the qualification owner; the Agent only rejects inconsistencies.

A reader and its in-progress capture survive publication reconnect. A bounded
durable marker per parking binds the last source identity to its source proof and
original envelope fingerprint. Marker and frozen bytes commit atomically. ACK
deletion preserves the marker: rereading the same current never freezes a second
envelope, and changed bytes or identity rollback fail closed.

START has a monotonic activation deadline, checked during capture and before
publication. Control-handler cancellation disables the unit and records FAILED
when storage remains available. Local process cleanup survives repeated caller
cancellation; remote withdrawal is bounded independently of TERM/KILL and reap.

Command state stores the original request and a result hash bound to that request.
Startup and replay check integrity and command ID/parking/generation/status.
An older candidate DB containing command rows without these integrity fields is
rejected as `unsupported_command_state`. Preserve that DB and reconcile its
authority and pending commands before provisioning replacement state. Do not
delete it automatically or backfill hashes over unverified results. Empty legacy
command tables can be upgraded transactionally.

## Tests and containers

Use `python -B -m unittest discover -s apps/engine-agent/tests -v` with the installed
wheels. Set `M21_CERTS` to a disposable test CA/server/enrolled-agent/unenrolled/
rogue certificate directory generated by the existing M2.0 `prepare.py` tool;
the external M2.1 scripts show complete reproduction. Without that variable,
transport tests are **NOT EXECUTED**, not passed. The transport harness simulates
ACK/authority/faults in memory; it is never evidence of M2.2 durable ingest.

`tools/agent/bundle.py --work NEW_EXTERNAL_DIRECTORY --engine-wheel ACCEPTED_WHEEL`
creates the offline Containerfile context with verified dependency hashes. Build
with `podman build --network=none`. Run as the service UID with read-only root/PKI,
a persistent private state mount and bounded resources; tests ran under1GiB /
128pids, network-none loopback. The base image contains the Agent and base Engine;
an ML host/container adds its separately verified Engine interpreter/assets. The
full real ML E2E was executed on the local host; the container test verifies the
base writer/Agent/mTLS/spool profile, not GPU or container ML parity.

Use [systemd template](../../deploy/systemd/parkvision-agent.service) for a host
install; size CPU/RAM/cgroup/filesystem budgets for the actual Engine deployment.
Logs contain fixed reason codes/parking IDs, never raw source, certificate keys,
Engine stderr or RTSP credentials. Process exit and queue/spool are inspectable
from private state and the service journal. Full OTel/operations, certificate
rotation/revocation drills and WAN/field capacity remain M3.2 gates.

## M3 operational additions

The independent v0.4.0 Agent gains a private `state/diagnostics.json` measurement
and `--status` reader, with process/parking/camera/source/spool/ACK/disk diagnostics.
It contains no source bytes or credentials and is never a clock proof. The receipt
watermark prevents a stale pre-ACK pending query from resending an already removed
row; reconnect clears it and still uses the durable SQLite checkpoint.

Offline archive-first quarantine maintenance:
`python -m parkvision_agent.maintenance --config /private/agent.json --archive-directory /private-archive/agent`.
Stop the Agent first; confirmed withdrawals and absence of local authority are
required. The complete fsynced/hash-verified SQLite archive precedes retirement.
Command identities, observation markers, checkpoints and run artifacts remain.
[Full operations, quotas, PKI rotation and recovery](../../docs/operations/PUBLIC-AVAILABILITY.md).

M5 adds read-only typed ROUTE commands on the existing outgoing AgentControl
stream. `parkvision_agent.routing` calls the installed Engine base routing API on
its pinned local map; no models/Torch are loaded. Configuration and publication
commands keep their existing behavior. Deploy the updated Agent before enabling
internal routes; old strict clients reject the new safety field and the public
API falls back to the road plan. See [routing runbook](../../docs/operations/ROUTING.md).
