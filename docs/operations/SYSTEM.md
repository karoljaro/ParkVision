# ParkVision v0.4 academic release candidate

`tools/backend/local.py` is the common interface. `--work` selects a NEW private
installation outside Git; omitting it preserves the older Compose interface.
The same five Compose files provide PostGIS, ASP.NET, OSRM and Angular/Nginx.
One additional local service contains the Agent and its supervised CV processes,
with separate Python environments: the Agent never imports Torch. No inbound
Agent port, external VPS, public bind, broker or monitoring service is added.

## First preparation

Requirements: Linux x86_64, rootless Podman/podman-compose, CPython 3.15.2,
Node 24.22.2/npm 11, OpenSSL, and the accepted Engine 0.3.3 ML installation.
Builds use the pinned .NET SDK/runtime images, npm lock and Agent hash locks.
Keep the accepted Engine wheel (SHA256 in Agent README), models, source material
and original configurations outside Git. Set paths to your retained artifacts:

```sh
python3 tools/backend/local.py prepare --work "$NEW_INSTALLATION" \
  --profile gpu --port-base 54870 \
  --manifest "$COLLINGWOOD_SINGLE_PARKING_MANIFEST" \
  --manifest "$CLEARPIX_SINGLE_PARKING_MANIFEST" \
  --recordings-manifest "$ACCEPTED_FULL_RECORDINGS_MANIFEST" \
  --osrm-directory "$PINNED_MONACO_OSRM_DIRECTORY" \
  --engine-python "$ACCEPTED_ML_PYTHON" --engine-wheel "$ACCEPTED_ENGINE_WHEEL"
python3 tools/backend/local.py up --work "$NEW_INSTALLATION" --build
python3 tools/backend/local.py activate --work "$NEW_INSTALLATION"
```

`prepare` refuses an existing installation. It reuses `tools/agent/bundle.py`,
builds the CURRENT Agent wheel, exports the accepted ML dependencies with exact
file hashes, and builds the local combined image. Existing image users may omit
both `--engine-*` arguments and supply `--agent-image` with the retained image ID.
`deploy/engine-runtime.json` lists the accepted ML package versions; no resolver
upgrades them. The external context and `runtime-site.manifest.json` are required
offline release artifacts. Exported files include original package license notices.
Models and media are mounted persistently, outside the image. Disk space must
accommodate the ML context/image, source copies, DB, logs and backup.

Supply one manifest per parking, prepared BEFORE inference by the existing
Engine `map_from_camera`/map tools. Exact original map/config/reference/source
pins are verified. The optional recordings manifest selects a full existing
recording only when camera and configuration hash match; it replaces the short
transport-test clip, never geometry, thresholds or observations. No source frames
are repeated or counters injected. `prepare` selects `paced` and the explicit
device and freezes these as a new deployment profile. To select CPU use a separate
`prepare --profile cpu` installation/port range. Changing device on an activated
profile requires a new approved source package; do not edit immutable manifests.

Monaco input is the bounded real OSM region from [ROUTING.md](ROUTING.md).
Its source PBF and all preprocessed-file pins must match `manifest.json`.
The default bbox is Monaco only. The filesystem build-record time is a build
timestamp, not an asserted OSM replication timestamp. This service is available
for separate synthetic routing demonstrations; it adds no road entrances or GPS
to Collingwood/ClearPix.

`prepare` creates local CA/server/client PEMs, strong random passwords and an
external epoch. The private root is 0700, key files 0600. The signing key stays in
`authority/` outside runtime mounts; the gateway receives only `web-pki/`.
The independently generated Data Protection key is mounted only into API. Rootless keep-id maps
the non-root API/migrator/Agent to the current host user (profile UID 1000).
The Nginx rootless master reads the private TLS key before dropping worker UID.
Trust ONLY the generated public `pki/client-ca.crt` in the demonstration browser,
or supply institution-managed certificates through a new private installation.
Never distribute the private CA or `.env`. TLS certs expire after 365 days;
renew before expiry, retaining the independent `protection.crt/key` that decrypt
Data Protection and the receipt commitment. Provisioning does not renew them
automatically. `openssl x509 -checkend 604800 -noout -in FILE` checks the next week.

GPU mode uses the existing NVIDIA devices and copies only host user-space driver
libraries to a private read-only mount. No driver/toolkit or system config is
installed. This is the verified RTX4070 single-GPU profile, not a generic MIG or
multi-vendor installer. Reprepare the driver mount after a host driver upgrade,
with the stack stopped. [NVIDIA CDI](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/cdi-support.html)
is an alternative for hosts where the administrator has already provisioned it;
this candidate does not assume that global toolkit installation exists.
GPU mode has no automatic CPU fallback: inferencing failures remain failures.

## Daily operation

```sh
python3 tools/backend/local.py up      --work "$INSTALLATION"
python3 tools/backend/local.py status  --work "$INSTALLATION"
python3 tools/backend/local.py logs    --work "$INSTALLATION" --service agent
python3 tools/backend/local.py restart --work "$INSTALLATION"
python3 tools/backend/local.py stop    --work "$INSTALLATION"
```

The web origin is `https://localhost:54875` with the default base port. Six
loopback ports in order are DB, catalog/health, gRPC/mTLS, private operations,
management HTTPS and browser HTTPS. The public gateway proxies `/api/` only.
Do not expose the DB, operations, management or gRPC ports to the Internet.
Internal TLS hostname and CA verification stay enabled. Readiness is distinct
from fresh occupancy. Startup checks DB, migrations, runtime roles, external
epoch, API/availability, real OSRM HTTP and verified HTTPS before the Agent.
An already running workspace is stopped in order before migration/replacement.
The operation lock prevents overlapping lifecycle/backup commands.

`activate` performs the empty-Identity bootstrap if necessary, enrolls the
private client certificate, and uses authenticated M4 draft/package/approval/
activation for the two recorded demonstrations. The generated `admin` password
is only in the private `.env`; do not paste it into reports or command arguments.
These are explicit academic configuration decisions, not field operator or
LIVE qualification. Subsequent accounts/roles/grants use the existing admin UI.
Driver, operator and administrator responsibilities are described in
[FRONTEND.md](FRONTEND.md) and [OPERATOR-MANAGEMENT.md](OPERATOR-MANAGEMENT.md).

The source is a finite recording: EOF safely withdraws its contribution.
The existing desired-running recovery can restart a finite recording after EOF;
its unchanged three-starts/five-minutes budget can then produce activation_failed.
For a bounded presentation, explicitly stop desired runtime after the walkthrough
before leaving a finite recording unattended. After the budget interval, use
Runtime & diagnostics → start/restart (or reconcile) for a new run. Desired and observed pins/commit must match before `active`; APPLIED alone
does not qualify availability. The panel and driver keep demonstration/estimate/
held labels. Qualified free remains zero for these recordings. A restart of the
stack recovers a desired-running deployment through the existing M4 mechanism;
explicit desired-stop is preserved. No synthetic clock proof is generated. The unchanged Agent requires proof for
control deadlines even in a demonstration. The launcher owns one native host
clock monitor (separate from the containerized Agent/Engine), reading the existing
`chronyc -c tracking` every two seconds. It requires Normal leap status, a recent
reference, and at most 125ms per-endpoint root-distance/correction/query/margin
bound. A failed measurement removes proof and commands fail closed. Its host PID
and start time are verified on stop. No chronyd or host time configuration is
changed. LIVE would additionally require approved RTSP sources and source
qualification; measured clock health alone does not supply them.

Stop order: web → Agent/Engine → API (wait for exit) → OSRM → DB. The launcher
selects only its installation label and records actual exit codes, container PID
zero and host PID/start-time identity disappearance in `shutdown.json`. Run the
launcher in the host PID namespace, not a restricted sandbox. Engine descendants
remain in the owned container cgroup even though they have separate process
groups. Do not equate an empty sandbox `ps` or stopped DB with stopped Engine.
The old simultaneous API/DB teardown is unsupported; DB stays up throughout API
shutdown. No catch-all backend rewrite is used to hide shutdown errors.

## Backup and restore

```sh
python3 tools/backend/local.py backup --work "$INSTALLATION" --backup "$NEW_BACKUP"
python3 tools/backend/local.py restore --work "$NEW_RESTORE_INSTALLATION" \
  --backup "$NEW_BACKUP" --port-base 54900
```

Backup first stops every writer, starts only its DB, then saves consistent custom
`pg_dump`, role definitions, the encrypted key ring/receipt key, private PKI,
deployment configuration, original map/configuration files and complete stopped
Agent state (including spool/ledger). It hashes all archive parts and stops DB.
Keep all archive parts together with access control/encrypted storage; role SQL
and the private archive contain secrets. Export/copy to a secure separate medium
is an operator responsibility. Do not publish this directory as release evidence.
Models, recordings, OSRM, installed dependencies and binaries can be regenerated
from retained pins, but the self-contained private archive also retains the small
local demonstration's runtime input assets for a direct restore. Monitor backup
size before copying a larger deployment. Installation epoch is external authority,
not an archived writer capability.

Restore requires a NEW workspace and separate DB volume. It verifies all hashes,
holds the target's operations.lock through extraction, startup and failure cleanup,
and unpacks private inputs into a staging directory. Archived installation IDs
are never used to select resources for cleanup. Only a newly generated identity
is published as the target workspace before its first service is created. An
incomplete backup is rejected without stopping any source installation. The
archive cannot replace the held operation lock. The restore then
restores the full schema/data (catalog/revisions, history, Identity and audit),
recreates the four scoped roles from private settings, restores key material and
rotates to a NEW epoch using the existing offline administrator. It never restores
the cluster superuser role wholesale. Old Agent state is kept in an explicitly
quarantined directory; a fresh Agent state uses the new epoch. It starts the
application without the Agent so unknown/withdrawn state can be checked first.
Old cursors and writer epoch cannot authorize renewed availability. Inspect restored
accounts/configuration/history, then `up --work "$NEW_RESTORE_INSTALLATION"` to
collect NEW inference. Stop the original installation before promoting a restored
one; partial authority/current-row transplant is not a supported recovery method.

Retain compatible old binaries/images. A schema rollback uses a distinct restore
with the matching binary and a new epoch, never destructive Down migrations.
This procedure does not enable history cleanup: the independent proof2 bucket
witness/reproduction requirements in [ENGINE-INGEST.md](ENGINE-INGEST.md) still
apply. A successful general restore is not a retention authorization.

## Monitoring and resource limits

Use `status`, private `http://127.0.0.1:54873/operations/status` and
`/operations/metrics`; health endpoints are on catalog port 54871. Agent
`runtime/state/diagnostics.json` includes run/process/ACK/spool/camera diagnostic
state with its observation timestamp. A diagnostic older than 10s is stale.
The existing Meter/ActivitySource remain `ParkVision.System`. See
[PUBLIC-AVAILABILITY.md](PUBLIC-AVAILABILITY.md) for instruments and bounded labels.
Use the operator runtime panel for desired/observed/reconcile and the driver
connection indicator for SSE synchronization; transport connectivity cannot renew
evidence. A quiet source is diagnosed by source age and original deadlines.

Check DB volume usage with owned `podman volume inspect`, `podman stats --no-stream`
for the installation containers and `df` on the actual volume filesystem; the API
filesystem's free space is not necessarily the DB's. Inspect database_bytes,
history dirty/error/backlog, source expiry, outbox checkpoint, spool rows/bytes,
oldest ACK wait and source successful-inference counts. OSRM failure must degrade
routing; it must not alter CV qualification. No precise driver coordinates,
credentials, camera URL or payload body belongs in monitoring labels or logs.

Per-container log rotation is 10MiB with `k8s-file`; preserve incident evidence
before it rolls. Full `podman inspect` output is not written to operations.log:
its environment contains credentials. Historical logs from the initial M7
candidate can contain passwords even with mode0600. Keep those originals private;
share only a separately scrubbed diagnostic copy. The correction does not rewrite
historical evidence or silently rotate credentials in existing installations.
Container logs should likewise be reviewed before sharing.
Agent memory is 6GiB/4CPUs in this local profile, OSRM 512MiB/2CPUs.
Spool: 128MiB/parking, 512MiB global, 1024 rows/parking. Runs: 128MiB/unit,
512MiB total (polling quota). Deployment artifacts: 256MiB logical bytes.
Ledger: 4096 identities, no timestamp-only deletion. Permanent history metadata,
audit and fencing identities still grow; there is no claimed total disk bound.
Before a disk/quota limit: stop ingestion safely, preserve/archive complete stopped
state with hashes, verify the archive, expand space or retire the deployment via
the established epoch recovery procedure. Never truncate an active journal, erase
pending spool, delete command IDs, recycle fencing tokens, or enable automatic
history DROP as an emergency cleanup. Quarantine maintenance remains archive-first.
