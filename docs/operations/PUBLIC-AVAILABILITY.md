# Public availability and M3 operations

The existing ASP.NET modular monolith owns REST/SSE; the independent Engine owns
qualification and Agent owns supervision and exact-byte delivery. No new broker,
cache service, frontend, inference or configuration workflow is introduced.
This document describes the implemented candidate, not independent acceptance or
field readiness. Read alongside [ingest/history](ENGINE-INGEST.md) and
[ADR015](../architecture/adr/015-contract-hardening.md).

## Public read contract

All paths use ADR015 `~base64url(UTF-8 ID)` tokens without padding. Audience is a
host setting (`Catalog__Audience=live|demonstration`), never a query parameter.

| Endpoint | Behavior |
| --- | --- |
| `GET /api/v1/parkings` and `/{parkingId}` | Existing catalog, with current `coverage`, `quality`, and `availability` counts. A concurrent revision mismatch omits the availability summary. |
| `GET /api/v1/parkings/{parkingId}/availability` | Complete current membership, map/config revision, map URL, opaque stream cursor, server time, qualified counts, slot rows, areas and levels. Optional `map_revision` and `configuration_revision`: mismatch 409. |
| `GET /api/v1/parkings/{parkingId}/availability/stream` | SSE snapshot replacements/replay/reset. Optional `after`, overridden by nonempty `Last-Event-ID`. |

Unpublished/wrong-audience parking is 404. No source is HTTP200 with unknown and
zero qualified counts. Dependency/clock failure is 503, admission pressure 429
with Retry-After. Every response is no-store. There is deliberately no reusable
availability ETag: time and qualification must be checked on each GET. Immutable
map ETags and audience projection remain as in M1. If integration is disabled,
the catalog and full unknown snapshot work, and SSE/readiness return 503.

Slots expose `parking_id`, `slot_id`, optional area/level/sector, `state`,
`qualified`, original `effective_at`, absolute `valid_until`, freshly calculated
`remaining_ttl_ms`, `reason`, and optional demonstration estimate. Main free and
occupied require currently qualified live evidence. Estimates (including held)
never enter qualified counts. Controlled-replay time is not host UTC and is not
translated into a fabricated current public estimate. Expiry is exclusive.
Authority/source expiry, withdrawal, restart and fencing remove positive evidence.
Catalog/map/configuration and evidence are read in one repeatable-read transaction;
current state from an incompatible revision is never joined to new slots.

DTOs are explicit allowlists. No camera, authority, enrollment, certificate,
source envelope, session/generation, RTSP URL or private policy leaves public HTTP.
Runtime OpenAPI `/openapi/v1.json` is exported to
`contracts/public/v1/openapi.json`; `contracts/generated/public-v1.d.ts` is generated
from that export. Design OpenAPI remains a separate future contract.

## SSE synchronization

The implemented minimal profile uses **full `snapshot` replacements**, not deltas.
It also sends `heartbeat`, `map_changed`, and `reset`. A snapshot is capped at
8MiB plus framing. The optional design `availability_changed` delta (256KiB) is
not emitted by this profile. A client replaces the entire state; it never adds
`free +1`. All state events carry their opaque cursor as SSE `id` and as
`stream.cursor`. Sequence is a decimal string, scoped to parking, audience,
backend process epoch and projection version. Delivery is at least once, never
exactly once. Clients ignore duplicate sequences in the same epoch.

1. GET the snapshot and immutable map matching its pin.
2. Subscribe with its cursor (`after` or Last-Event-ID). Registration precedes the
   first stream read. Durable DB replay, not an in-memory notification, decides
   which sequence comes next, so a commit between GET and subscription is retained.
3. With no cursor the server emits the current full snapshot. Retained cursors
   replay successive stored full replacements, then continue live. Multiple ingest
   commits observed in one projection pass may be coalesced into one replacement;
   business history retains all accepted facts independently.
4. Before serializing replay, intersect positive rows with current evidence and
   apply the original deadlines again. Superseded/expired FREE is never revived.
   Context changes that cannot safely replay cause reset instead.
5. A changed map/config, missing sequence, expired/foreign/invalid cursor, restart
   or continuity loss requires full resync. `map_changed`/`reset` includes reason
   and `snapshot_url` and closes the stream. Close EventSource, clear positives,
   fetch map and snapshot, then open a fresh connection. Do not retry the same bad
   Last-Event-ID forever. The advertised floor cursor may itself require a full
   fetch if its base event has been compacted.

Heartbeats every 10s have server time and no state ID. They never renew evidence.
Connections rotate after 30min and close on shutdown. Both long-lived gRPC RPCs
also link reads/auth/writes to ApplicationStopping, so an idle RPC does not force
the container's SIGTERM grace to end with SIGKILL. Each write has a 5s deadline;
slow or disconnected clients are aborted. Per-client wake-up state is one marker,
not a document queue. A missed/coalesced wakeup is recovered by the next durable
sequence check. The shared projector is refreshed every 250ms; an unavailable
projector invalidates stream cache after 2s. GET independently reads the DB and
filters deadlines; serialization always filters time again.

For GET measure monotonic RTT and subtract the full RTT plus clock budget from
TTL. For SSE establish a server/client clock-error bound from GET and use absolute
deadlines with monotonic timers. No reliable bound means unknown. After
background/sleep/disconnect clear positive state before resynchronizing. Retained
JSON, ACK and heartbeats are not freshness. Reference client:

The reference client compares wall-clock and monotonic progression before presenting
positive state or accepting buffered SSE data. A discontinuity clears its snapshot,
cursor and clock bound and requires a fresh sync. Positive rows must pass both the
original absolute deadline and their monotonic timer; heartbeat never renews either.

```sh
python3 tools/backend/availability_client.py \
  --base http://127.0.0.1:5186 --parking collingwood-hurontario --seconds 60
```

This is a synchronization probe, not the future frontend. It clears state on
failure and resynchronizes its clock bound at least every minute. A delayed or
out-of-order event cannot restart a full positive TTL.

## Transactional outbox and cleanup

Migration `20261212150000_PublicAvailability` is the sixth migration after the
accepted five. `availability_streams` owns per-parking process epoch, sequence,
resume floor, signature and **outbox checkpoint**. `availability_changes` stores
public snapshots with absolute deadlines; stored TTLs are not reusable. The same
transaction reads authoritative current state and history high-water, stores the
public replacement, advances checkpoint and performs a bounded cleanup. Source
outbox/history sequences remain separate from public stream sequences. Projection
polling also creates expiry changes without a new Engine publication.

Replay retention is 15min, or 1024 rows, or 32MiB per parking, whichever is reached
first. Cleanup deletes a contiguous prefix and advances its resume floor atomically.
A slow client cannot hold retention, an ingest lock or a history-worker checkpoint.
There is a separate four-connection availability pool, 16 snapshot admissions,
2048 default SSE admissions and eight simultaneous serialized SSE writers (64MiB
of capped serialized documents). Source/replay DTOs also consume bounded memory
per admitted connection; the 64MiB reservation is not a total-process RSS claim.
Public slots are capped at 10,000. Profile and set `Availability__MaxClients` for
actual document sizes and host resources before production rollout.

After public checkpoint COMMIT, at most 128 consumed source outbox rows per pass
are removed. Their deduplicated private contexts and sequence-to-context index
are retained in `outbox_contexts` / `outbox_context_index`; the existing
`history_source_context` view remains valid for late unresolved corrections even
when detailed history/outbox payload has gone. This index, run fences and retry
identities still need a capacity budget. No unsafe age-only identity deletion is
performed. History still consumes facts and obeys its independent restore-gated
72h + 24h policy; v1 history does not become verified.

Offline `--integration-admin compact-identities --agent ID` removes up to 1000
retired inbox identities per pass only after the public checkpoint and a permanent
authority fence/generation/epoch/run boundary. Such requests already fail the
publish target check before dedup. Run-reuse fences remain. Withdrawal request
wire can be compacted; fingerprint/receipt remain indefinitely so duplicate and
conflicting request IDs preserve their previous behavior. Never truncate these
tables manually or repurpose request IDs.

## Run the existing environment

Use the existing compose environment; do not start a parallel production stack.
Prerequisites and dependency/image pins remain those in README and
`deploy/images.json`. Stop the previous backend/history worker before migration.

1. Keep `deploy/compose/.env` private (0600, ignored by Git). Set external
   `PARKVISION_INSTALLATION_EPOCH`, `PARKVISION_TLS_DIRECTORY`, and
   `PARKVISION_CLOCK_DIRECTORY`. TLS directory contains `server.crt`, `server.key`,
   `client-ca.crt`, readable by the image's non-root UID. The clock directory is a
   directory mount so atomic proof replacement is visible in the container.
   Do not generate an uncertainty assertion from `datetime.now()` in production:
   obtain a fresh bound from the actual host's synchronization monitor. Live
   publications and remote lifecycle commands require that external proof. A
   recorded demonstration may publish without it, but remote commands then reject;
   local SIGTERM remains available.
2. Run `python3 tools/backend/local.py integration`. It uses
   `compose.yaml` + `compose.integration.yaml`, builds the existing API, migrates,
   applies public/ingest/history roles, initializes an empty installation once,
   and starts the integrated host. An existing mismatched epoch is an error;
   this command never silently rotates a restored installation. Status/stop
   preserve the integration profile recorded in the private `.env`.
3. Import the existing single-parking maps/settings using the existing migrator
   command described in ENGINE-INGEST. Enroll each exact policy/certificate with
   the existing offline administrative command. Import/enrollment never approves
   a camera or changes demonstration into qualified live.
4. Configure the independent Agent with two units: the existing Collingwood and
   ClearPix **separate immutable manifests**, their pinned map/config assets and
   Engine0.3.3 interpreter. Set the actual externally provisioned installation
   epoch and outgoing gRPC address. Use `Catalog__Audience=demonstration` for this
   demonstration host. Do not combine their maps/runs into a fictitious field site.
5. Validate and run the already installed Agent independently:

   ```sh
   parkvision-agent --config /private/agent.json --check
   parkvision-agent --config /private/agent.json
   ```

   The accepted Engine CLI can still run independently; no new dependency on the
   backend/Agent was added to Engine. Launch reference REST/SSE probes separately
   for each parking. Stop Agent with SIGTERM; withdrawal precedes bounded Engine
   process-group shutdown. Stop backend with `local.py stop`, preserving volumes.
   The API compose grace is40s around the framework's30s shutdown budget; an ad hoc
   5s stop is not a guarantee under dependency failure or a larger in-flight workload.

Default public HTTP is loopback 5186, gRPC/mTLS 7443, operations loopback 9191.
A real deployment needs an approved TLS reverse-proxy/public binding; keep the
operations listener off the public proxy. Disable SSE buffering and compression
that delays flush; choose idle timeout above heartbeat. Do not cache availability.
Set filesystem/container quotas and leave room for PostgreSQL WAL, backup/restore,
SQLite rollback journal and archived Engine output. The sample is one backend,
not HA. Agent/spool and backend/history have independent failure boundaries.

## Health, diagnostics, metrics and tracing

| Surface | Meaning |
| --- | --- |
| `/health/live` | API process responds; no source qualification claim. |
| `/health/ready` | Catalog database connected and migrations current. |
| `/health/integration` | Current ingress leader, installation and monotonic clock valid. |
| `/health/availability` | Integration DB/runtime and recently advancing projector loop; no promise of fresh slots. |
| Private `/operations/status` | Process PID/RSS/CPU/disk, worker successes/errors, source/lease deadlines, outbox/replay/identity bytes, history dirty/work/error state, parking→camera diagnostics. |
| Private `/operations/metrics` | Low-cardinality Prometheus text for process, SSE, source expiry, outbox/backlog, DB size and history lag/errors. No parking/camera/agent label explosion. |
| Agent `state/diagnostics.json` / `parkvision-agent --config ... --status` | Fresh private measurement, engine process/phase/exit, parking→camera trust, source age, lease remaining, in-flight bytes/oldest ACK wait, spool/quarantine/commands and disk. Older than10s is rejected. |

`Operations__Port` is optional and its default bind address is loopback. Paths on
that listener are physically separated from public/gRPC listeners; requesting an
operations path on public HTTP returns404. Do not expose it through a proxy or a
host firewall rule. It has no new IAM and is for the trusted local operator.
`tools/backend/operations_snapshot.py --operations http://127.0.0.1:9191
--agent-state /private/agent-state` combines existing local measurements.

JSON logs carry timestamps/scopes/trace IDs and stable failure codes, never raw
publication or command payloads. `ActivitySource` and `Meter` are named
`ParkVision.System`. Instruments include `parkvision.ingest.commit_ms`,
`parkvision.ingest.receipts`, `parkvision.failures`, `parkvision.sse.clients` and
`parkvision.sse.resets`; disposition/component/reason tags are bounded enums/codes.
The ASP.NET `Microsoft.AspNetCore.Hosting` meter and framework trace context remain
available to an existing external diagnostics/OpenTelemetry collector. No new
collector service/package is required for the local metrics endpoint. Framework
metrics reference: [ASP.NET HTTP metrics](https://learn.microsoft.com/en-us/aspnet/core/metrics/http?view=aspnetcore-11.0).

Actionable checks: projector success older than5s, source age beyond its deadline,
nonzero dirty-window errors, increasing oldest dirty window/ACK wait/backlog,
repeated SSE resets, storage growth or low free space. Infrastructural alarms do
not alter Engine CV qualification. An offline/silent camera remains visible through
its latest source diagnostic plus publication age; a stale diagnostic is never
presented as a new camera observation. Monitor DB-volume free space at the host
as well as the API filesystem (they are different mounts).

## Recovery, certificates and bounded local state

* Reconnect may resume a still-valid lease and identical frozen bytes. It never
  renews evidence. Backend restart fences all old leases before listening and
  generates a new public stream epoch. Source/Agent restart starts unknown with a
  new run; source state is not reconstructed from a retained stale snapshot.
* The small Agent receipt-watermark fix prevents a pre-ACK spool query result from
  being resent after durable deletion. It is cleared on reconnect; SQLite remains
  the durable checkpoint and conflicting/unaccepted receipts retain their bytes.
* For client certificate rotation, enroll the new CA-signed certificate/policy
  during overlap. Enrollment fences the affected current unit; restart that unit
  with the new local PEM and fresh grant. Revoke the old certificate using
  `--integration-admin revoke-certificate --agent ID --certificate OLD.crt`.
  Enrollment is checked on every operation and at most1s apart on an idle stream,
  so an already open old stream is rejected too. Revoke is conservatively scoped
  to all current authority for that Agent. Server certificate/CA rotation uses a
  controlled backend restart, Agent trust update and the same safe reset path;
  hot reload is not claimed. Protect keys and Data Protection storage separately.
* Spool quotas are 128MiB/parking,512MiB global,1024 rows/parking; SQLite reserves
  space for its rollback journal. Quarantine from retired sessions counts against
  those limits. Command ledger stops at4096 identities; an incomplete command is
  INDETERMINATE and must not execute a second time. No timestamp-only pruning.
* For spool quarantine, stop the Agent and confirm durable withdrawal/fencing.
  Run `python -m parkvision_agent.maintenance --config /private/agent.json
  --archive-directory /private-archive/agent`. It takes the existing exclusive flock,
  requires no local authority and confirmed withdrawal for every affected parking,
  writes/fsyncs and hashes a complete SQLite backup plus manifest, then atomically
  records retirement and deletes quarantined frozen bytes. Checkpoints, observation
  markers, commands and withdrawal identities remain; VACUUM is after archive proof.
  A crash leaves either the old spool or a verified archive plus committed audit.
* Closed Engine run artifacts are preserved. Their existing polling quotas stop
  the affected unit (128MiB/unit,512MiB total); they are not hard filesystem quotas.
  Archive only after proving the writer is stopped, verify source hashes, then
  remove the archived closed directory under an operator retention policy. Never
  truncate an active journal. Before command-ledger exhaustion, export the complete
  stopped state and retire the deployment identity/epoch through the explicit
  operator recovery procedure; do not wipe command IDs and restart the same identity.

## Upgrade and backup/restore

Stop Agent/ingress and the old history worker, save the previous binary and make a
consistent `pg_dump -Fc`. Apply all six migrations, then the updated role scripts;
start matching API binary. The new migration is additive to v2 history and does
not recertify or rebuild legacy v1 summaries. Do not run older binaries against a
new schema/compacted wire; rollback means restoring a compatible backup to a new
DB, rotating the external epoch and reapplying matching binaries/roles. Automatic
history cleanup remains disabled; keep the existing independent verification-v2
restore proof, complete bucket witnesses and 72h+24h guarantees.

Back up DB and original immutable config/map assets. Separately protect Data
Protection keys, TLS/configuration secrets, Agent state/archives and the external
installation-epoch authority. The external epoch must not be rolled back together
with a DB dump. Stop/fence the old installation, restore into a distinct database,
restore roles, generate a **new external UUID**, run the existing offline
`rotate-installation --epoch NEW_UUID`, and deploy that UUID to the new host/Agent.
An old backup epoch must fail startup against the new external UUID. Partial
restoration of authority/current rows is not a supported repair workflow: restore
a consistent installation and its history, fence/reconcile first, then collect
fresh source evidence. Test the old Agent, old cursor, exact accepted fact/hash,
new unknown snapshot, history reconstruction/proofs and both parking scopes.

Reproduce focused tests on disposable databases/PKI with the existing fixture work
layout: `verify_availability.py`, `verify_operations.py`, `soak_availability.py`
and `benchmark_sse.py`. Unit tests use PostgreSQL/PostGIS and the actual runtime
role; set `PARKVISION_HISTORY_TEST_CONNECTION` for the separate destructive history
fixture. Reference report records exact arguments/environment and raw results.
Local TCP interruption/container restart/dump restore are not WAN, physical
power-loss or site DR. Remaining mandatory roadmap profiles must retain their
explicit NOT EXECUTED/BLOCKED status until run on suitable hosts.
