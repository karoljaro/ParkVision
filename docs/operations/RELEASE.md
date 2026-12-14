# ParkVision v0.4 — academic release candidate

This candidate completes the existing driver/operator system and its local
operational interface. It is prepared for independent academic acceptance;
no Git tag, published release or registry upload is performed by M7.

## Delivered system

M0–M6 provide the immutable catalog/SpatialMap projection, real supervised CV
publication, outgoing gRPC/mTLS Agent, commit-backed PostgreSQL ingest,
fencing/expiry/history, REST/SSE, Identity and operator configuration workflows,
OSRM/Engine routing and Angular driver/operator UI. M7 extends the existing
Compose/local.py mechanism with isolated private workspaces, containerized
Agent/CV with separate interpreters, explicit GPU/CPU profiles, measured host
clock proof, ordered lifecycle, private diagnostics and backup/restore.

The system solves the display and safe withdrawal of camera-derived parking
information. A driver reads a plan and may request a travel plan. An operator
reviews and activates exact configurations and inspects desired/observed runtime;
an administrator controls Identity and parking assignments. Unknown is never
interpreted as free or full. Geometry approval is distinct from CV qualification.

## Versions and reproducible artifacts

| Artifact | Version/source of truth |
|---|---|
| Whole system | ParkVision v0.4 candidate; M7 source manifest accompanies external report |
| Engine | 0.3.3, accepted wheel SHA256 `880019a2eb6ee745ffb2986f9c954232a86e9a6e6f77a80d646f759b7df8019e` |
| Agent | 0.4.0, wheel built from current `apps/engine-agent`; no automatic component renumbering |
| Frontend | 0.4.0, `apps/web/package.json` + npm lock |
| Public REST/SSE | Executed v1 OpenAPI + generated TypeScript |
| Agent transport | `parkvision.integration.v1` Protobuf, envelope version 1 |
| Engine source | Publication schema 2; geometry/config schema 1 |
| Infrastructure | `deploy/images.json`, digest-pinned linux/amd64 |
| ML dependencies | `deploy/engine-runtime.json`, exported exact-file manifest outside Git |

Retain the external build contexts, current Agent wheel, accepted Engine wheel,
`runtime-site.manifest.json`, local image IDs (and offline `podman save` archives
when transferring to an offline host), production Angular license notice,
source manifest/patch and model/data/OSRM manifests. `tools/agent/bundle.py`
remains the Agent installer; `tools/runtime/image_context.py` composes that bundle
with the accepted ML environment. No large artifact is committed. Fresh builds
need registry/package access unless their pinned inputs/images are already cached.

The source-equivalent ML export is a retained installation snapshot, not an
instruction to resolve today's latest Torch. It preserves license files and hashes
every exported runtime file. It supports the existing CPython3.15/cu126 profile;
installing another Python/CUDA combination requires its own compatible evidence.
The GPU driver is external to the image and is neither installed nor upgraded.

## Acquisition and licensing

Use the original pinned Engine asset descriptions and hashes in
[Engine installation](../../apps/engine/README.md) and
[occupancy provenance](../../research/occupancy/README.md). ACPDS source is pinned
to commit `17da2c8b33055be8019483260f0efbcbdfda0478`; retain its MIT notice from
the local source bundle. TorchVision's code is
[BSD-3-Clause](https://github.com/pytorch/vision/blob/main/LICENSE).
Code licenses alone do not establish redistribution permission for every training
image, model weight or video. The accepted local model files and provenance are
inputs to this academic demonstration, not redistributed release contents.

Collingwood/ClearPix are retained recordings from the existing documented academic
source acquisitions, with original hashes. Keep their source URLs, capture/extract
method and usage provenance beside the private input manifests. Public visibility
is not an open redistribution license. Acquire legally from the original owner
or use the already retained authorized material; do not bundle the recordings in
a public release or silently replace vanished sources under an old hash.

The bounded Monaco road data comes from Geofabrik with exact PBF/build pins,
documented in [ROUTING.md](ROUTING.md). OSM is
[ODbL, with attribution requirements](https://www.openstreetmap.org/copyright).
Keep its manifest and notices with any distributed road-data artifact. The
frontend preserves map attribution and its generated `3rdpartylicenses.txt`.
Component licenses and package notices are retained in the pinned distributions;
NVIDIA libraries retain their own redistribution terms. Images remain local.

## Operations and known limits

Follow [SYSTEM.md](SYSTEM.md) for first setup, daily one-command operation,
measured chrony proof, metrics, resource limits and a distinct-instance restore.
Nginx uses its special `stderr` logging target and normalizes public file read
permissions when building from a private umask; it does not log driver request
URIs/bodies. API shutdown precedes DB shutdown; Agent/Engine shutdown precedes API.
Original M0–M6 safety contracts are preserved.

This is a finite recorded demonstration with source-derived estimates, held states
and withdrawals, not field/LIVE certification, HA, a commercial SLA, a capacity
claim or a new CV generalization result. Local dependency outage/restore drills
have their measured scope; no new WAN/soak/GPU benchmark is claimed. Historical
accepted milestone evidence remains separate from M7 executions. Analytics,
advanced graphical polygon editing and operational rollout to an external server
are explicitly deferred. Permanent metadata/command identities have no automatic
destructive cleanup; operators must monitor capacity and archive safely.
