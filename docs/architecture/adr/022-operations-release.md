# ADR 022 — M7 local operations and academic release

Use the existing Compose overlays and `tools/backend/local.py`. A `--work` selector
adds an isolated private installation; old `.env` installations keep their entry
point. Do not invent a second deployment system. Persist external inputs, keys,
profiles and DB between restarts. All public ports bind loopback.

Agent and its supervised unchanged Engine share one container cgroup and use
separate Python environments. Export the accepted ML dependency snapshot with
file hashes and install the accepted Engine/current Agent wheels. The local
single-RTX4070 profile mounts NVIDIA device nodes and read-only user-space driver
libraries; no global driver/toolkit change, CPU fallback or new ML version occurs.
The explicit CPU profile uses the same accepted packages. Device/profile changes
remain immutable configuration choices requiring the existing approved workflow.

The existing host chronyd is the clock authority for control deadlines. A single
owned native proof monitor reads actual chrony tracking and computes a bounded
uncertainty; it removes proof on invalid/stale/unsynchronized data. It has no
authority to qualify CV. Launcher process identity includes host PID/start ticks
and exact argv. Containers have installation-scoped labels; stop verifies their
actual host process identities and ordered exit before stopping DB.

Rootless keep-id permits API/Agent/offline tools to read 0600 keys, without
world-readable private material. Data Protection uses persistent private storage
and independently retained protection PEMs, separate from renewal of server TLS.
Backup requires stopped writers, complete consistent DB and private-state copies;
restore targets a new DB, restores scoped roles and encryption material, rotates
the external installation epoch, quarantines old Agent state, then starts without
the Agent for expiry checks. Fresh source evidence follows explicit recovery.
General restore does not authorize history cleanup or weaken proof2/fencing.

No additional monitoring stack is required: existing private status/metrics,
Agent diagnostics and desired/observed UI are authoritative within their freshness
limits. Log rotation is bounded; permanent audit/history/identity growth remains
explicit. [Runbook](../../operations/SYSTEM.md),
[release inventory](../../operations/RELEASE.md). Academic acceptance and field
qualification remain distinct; no Analytics, HA, external deployment or tag.
