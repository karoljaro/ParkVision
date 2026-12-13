# ADR 020 — M5 Routing & Navigation

Status: implemented M5 candidate, verification and verdict recorded outside the repository. No independent review or field acceptance is implied.

## Decision

The existing monolith owns `Routing`, with `RoadRouter` → OSRM 26.11.0 MLD/car and a stateless facade of `parkvision.spatial.routing.route_to_available` over the existing outgoing AgentControl stream. No inbound Agent HTTP service, copied pathfinding, ML dependency in the backend, new database schema or broker is introduced. OSRM uses the upstream `v26.11.0-debian` image pinned by digest in `deploy/images.json`; bare tags lack the upstream distribution suffix.

An optional `routing` object in the existing exact `settings_utf8` document contains the Engine schema-v1 graph, entrance road/node bindings and closed edge IDs. The existing M4 draft/hash, authenticated approval and activation bind ALL these values together. The catalog configuration revision and settings SHA256 are also the closure pin. Changing closures creates a new approved map/config revision using the existing immutable workflow. This intentionally keeps a single writer and requires no separate mutable closure store.

Only an active authenticated deployment is eligible. Import-only access points remain proposed. Each enabled binding must name an approved entrance feature and, if internal routing is configured, an entrance node at the same point/area. The explicit reviewed road coordinate can anchor a local frame; it does not transform every local point to WGS84. OSRM gets longitude,latitude, finite snap radii (origin 50m; entry <=50m), entry bearing/range and approach. It is restricted to the configured regional bbox, including returned geometry. No straight-line fallback, geographic bridge or coordinate comparison across frames is allowed.

The Agent receives typed `RoutingQuery` in Command field10, and returns typed `RoutingResult` in CommandResult field7. The query pins the already installed map bytes, current catalog configuration, settings hash, graph, closure set, start and eligible bounded candidates. The facade uses base Engine imports, never models. Failed/stateless routing cannot stop or withdraw CV. Graph limits are128 nodes/512 edges,8 road entries; map/config/import profiles remain unchanged. Control receives at most256KiB, its inbound results remain64KiB. Unknown safety wire fields are rejected, so old Agents reject the new command and the public endpoint degrades to road-only; roll out the M5 Agent before enabling internal routing.

The public service re-reads configuration and Availability after network/computation waits, checks authority safety identity, pins, target eligibility and the earliest ORIGINAL deadline. One race retry is allowed; a second race is409 `availability_changed`. The backend validates returned directed edges, approval, closures, sum of costs, start and target. A protected, audience/parking-bound route token expires in at most30s (earlier for source expiry); revalidation never extends it. It is not a reservation. OSRM requests have3s timeouts, Agent commands6s, overall planning30s, process concurrency4, bounded rate limits and ephemeral command cleanup.

## API and presentation

Three executed endpoints under `/api/v1/parkings/{parkingId}/routing`: GET capabilities/topology/map link; POST `/routes`; POST `/revalidate`. IDs use ADR015 tokens in paths, original IDs in bodies. Real generated OpenAPI/TypeScript are the executable API contract. Public topology removes graph edge `source`; responses never expose camera/private map artifacts, manifests or credentials. Route points retain area/frame/level metadata and units; render local segments in their own frames and explicit cross-frame edges separately.

Qualified FREE live evidence is eligible only in the live audience. Demonstration requires explicit `allow_demonstration`, confirmed non-held estimates and their original UTC expiry. UNKNOWN/stale/occupied/held never become live FREE. Every response is a `travel_plan_demonstration`, including routes to qualified observations: field-safe turn-by-turn navigation is not established by this milestone. Missing geometry/calibration/Agent returns an entrance-only plan. Road failure, no snap, no route, outside-region and no approved entrance have distinct outcomes.

## Evidence boundary

M5 uses a709kB real Monaco OSM extract for road routing and a separate tiny synthetic disconnected network for NoRoute/oneway. The parking graph and injected Availability rows in E2E are explicitly synthetic and are not a real Monaco parking or CV qualification. The existing production Availability reader, M4 HTTPS approval/activation, PostgreSQL roles, mTLS control, OSRM and Engine algorithm execute. No inference/ingest requalification, WAN/GPU/soak/SSE capacity test or full M0–M4 audit is required or claimed.

Collingwood/ClearPix receive no invented entrance, calibration or geographic connection. Their missing prerequisites yield road/internal unavailability until a separately authenticated configuration supplies them. OSRM dataset refresh and operator review of road access/direction remain operational responsibilities, independent of CV map revisions.
