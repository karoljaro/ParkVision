# ADR 023 — Local guidance and operator views

The global M6 view remains the entry point for geographic search and OSRM.
Angular also accepts `/drive/{parkingToken}.{configurationRevision}.{key}`.
The first component uses ADR 015. The key is public, case sensitive and unique
within the settings document. A revision invalidates all prior addresses.

## Approval and navigation

Optional `routing.links` in the exact M4 settings document binds key, start
(entrance node ID), display name, enabled and demonstration flags. No new
persistence table or session is needed. The operator edits the graph, closures
and links in Geometry & configuration, applies edits, saves and submits the
ordinary runtime package and approval. Activation is required. Parking views
lists enabled addresses from the active published configuration. Road entries
remain separate. Local starts require no geographic feature or road binding.

GET `/api/v1/parkings/{parkingId}/routing/drive/{revision}/{key}` returns
allowlisted topology, link, pins and the current internal plan. Optional
`keep` requests a new calculation for an existing target. Every request
rechecks eligibility. No candidate can be reserved. The public SSE snapshot
and original clock deadlines independently gate route display. Losing a
target requires a new request from the original entrance. There is no
position tracking. The public map supplies labels, areas and levels.

RoutingQuery field 9, local_guidance, defaults false. Deploy the updated Agent
before enabling links. Only local guidance with relative weights can opt into
schematic routing without metric or geographic calibration. Directed approved
edges, explicit inter-area joins, closures, eligibility, the original Engine
algorithm and M5 result checks still apply. The image-frame graph uses its own
schematic layout. Never draw this graph on camera pixels. Where spatial
coordinates exist, use features and axes of the associated area. Never join
different frames by interpolating points. The existing Engine spatial export
can supply transformed features from calibrated geometry. A camera projection
alone gives neither a metric transform nor a traversable aisle. Review obstacle
clearance when approving edges. Engine does not model vehicle swept paths.

## Local operator frames

Only an opted-in M7 installation mounts a dedicated directory writable by
the Agent and read-only by the API. No new network listener. Engine submits
accepted observations to a non-queued JPEG worker (one per process, at most
one attempt per second per camera). Vehicle boxes, normalized projections,
temporal states, PTS and image hash belong to that observation. The last
atomic file per camera is keyed by SHA256 of parking, NUL and camera.
JPEG limit 180000 bytes and 960 × 720. Stop removes these previews.
No frame is part of public SSE, routing, ingest or the map. This transport
requires colocated containers and a trusted Agent. Remote preview is outside
this deployment profile.

Operator GET endpoints under `/api/v1/operator/parkings/{parkingId}` require
Identity and parking scope. `/links` needs read and `/frames/{cameraId}`
needs operate. The latter also requires a published active configuration,
matching camera and map hashes, current run, enabled grant, lease and source
validity. Recorded demo has no LIVE source deadline. Captures over five
seconds old are rejected. UI polls every 1.6 seconds while visible, marks the
last frame and clears it on failure or after 3.5 seconds without a response.

## Reproduction

Build the guidance overlay from the retained M7 Agent image and current
source before running the new profile. Use an empty ignore file for this
local COPY build because the root ignore list selects only API sources.

```sh
podman build --pull=never --ignorefile /dev/null -f deploy/compose/Containerfile.guidance -t localhost/parkvision-drive-agent:0.4 .
```

For a **new** installation use the [M7 launcher](../../operations/SYSTEM.md)
with prepare flags `--guidance --agent-image localhost/parkvision-drive-agent:0.4`
and retained manifests, recordings, OSRM and separate ports. Omit the
engine build flags. Then use up --build and one-time activate. Normal up
reuses that installation. The M7 profile without guidance remains unchanged.

[Collingwood configuration](../../../contracts/routing/v1/collingwood-demo.json)
preserves the six physical IDs and observed order R03–R08. The start beside
R03, one-way aisle, branches, equal relative costs and diagram coordinates
are a manual academic scenario. They carry no field approval. ClearPix
remains independent. No new LIVE qualification.
