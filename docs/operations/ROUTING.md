# M5 routing operations

M5 requires the existing Integration + Management profiles, patched ASP.NET11.0.1, the accepted Engine0.3.3 base wheel and updated M5 Agent. No Torch import occurs in the routing facade. Keep the existing TLS/enrollment/clock proof and non-owner role setup from OPERATOR-MANAGEMENT.md. Reapply `management-role.sql` as owner when upgrading: M5 adds restricted machine reads of approved draft settings/access points and ephemeral command DELETE. The public connection still cannot read originals. There is no new migration.

## Small repeatable OSRM dataset

Use a local real OSM PBF <=5MiB (Monaco is sufficient for tests), keep it and its license/provenance outside Git. Download explicitly, then run:

```bash
python3 tools/routing/osrm_fixture.py \
  --pbf /absolute/external/monaco.osm.pbf \
  --output /absolute/external/osrm-region \
  --source-url https://download.geofabrik.de/europe/monaco-latest.osm.pbf
```

This builds MLD/car under Podman with2CPUs/2GiB preprocessing, starts a loopback-only OSRM (default55005) with512MiB, and records the exact input SHA256/image/build hashes in `manifest.json`. Retain the PBF, generated files and manifest for replay. `latest` source URLs are acquisition locations; the persisted bytes/hash are the reproducible input. For larger regions, prepare and measure a separate regional build; do not download a country/world map for academic checks.

The image is pinned in `deploy/images.json`. Upstream build procedure: [OSRM README at v26.11.0](https://github.com/Project-OSRM/osrm-backend/blob/v26.11.0/README.md), protocol options: [OSRM HTTP API](https://project-osrm.org/docs/v5.24.0/api/). Real pinned-version tests verify radiuses/bearings/approaches, GeoJSON order and failure codes. OSM is [ODbL](https://www.openstreetmap.org/copyright); clients displaying road geography must retain OpenStreetMap attribution. OSRM does not provide live traffic or guarantee current private access.

For the separate disconnected/oneway fixture, copy `contracts/routing/v1/fixtures/synthetic-disconnected.osm` to ANOTHER external directory; run the same pinned `osrm-extract -p /opt/car.lua`, `osrm-partition`, `osrm-customize`, then `osrm-routed --algorithm mld`. All take the same `/data/synthetic.osrm` base. Expose a separate loopback port55006. These coordinates and roads are entirely synthetic and must never be merged into the real dataset.

## Enable in the existing stack

In the private ignored `deploy/compose/.env`, set `PARKVISION_OSRM_DIRECTORY` to the prepared directory (`region.osrm.*`), `PARKVISION_OSRM_SHA256` to the source PBF hash, `PARKVISION_OSRM_AT` to the UTC dataset/build timestamp, and `PARKVISION_OSRM_WEST/SOUTH/EAST/NORTH` to the accepted region. Supply the actual dataset timestamp; it is not the driver's request time. For the Monaco fixture the accepted bbox is7.40,43.71,7.46,43.76. Then:

```bash
python3 tools/backend/local.py routing
```

The helper preserves routing/integration/management overlays for later status/stop/up operations. OSRM is private on the compose network; no public demo OSRM fallback. The adapter URL is a fixed configured origin, with redirects disabled; users cannot provide URLs, profiles or datasets. Set `Routing__RequestsPerMinute` (1..120; default20 per source IP/minute) if required by the trusted proxy deployment. Planning concurrency is4/process. Responses are `Cache-Control: no-store`; do not log bodies/location/tokens at a proxy.

RoadRouter registration removes the default HttpClient loggers, including their URI scopes, independently of the configured log level. OSRM encodes driver coordinates in the path, so query redaction alone cannot protect location. Do not re-enable URI/request loggers for this client. Other application logging remains available. Malformed provider geometry, including a null coordinate array or null point, returns `osrm_unavailable` without route geometry.

Publish a new preprocessed region to a versioned external directory, verify known routes and the hash, atomically switch the mount/pin and recreate OSRM/API. Retain the previous directory for rollback. The API process holds one dataset pin for its lifetime. Do not update OSRM in place while leaving the API on an old dataset pin. Road dataset updates are independent from approved parking map/configuration revisions.

## Configure a parking

Keep canonical SpatialMap bytes. Add optional `routing` to exact M4 settings; `contracts/routing/v1/fixtures/synthetic.settings.json` is a synthetic example. Graph schema is the existing Engine graph1: directed nodes/edges, explicit cross-frame/ramp cost, status/provenance. Road bindings use existing entrance feature IDs, an optional same-point local entrance node, reviewed WGS84 road location, bearing/range, curb/unrestricted approach and max snap radius. Disabled entries are closed. Exits cannot serve as incoming entrances.

The existing authenticated draft→approve→activate workflow binds source and settings hashes. A new closure set requires a new map/config revision and approval. Do not change immutable tables directly. No script approves Collingwood/ClearPix or upgrades their source qualification. Internal geometry requires metric/geographic frame declarations and positioned slot access in the slot's own area; image/schematic plans remain `missing_calibration`. Each requested Agent already needs the exact installed map. Do not start a GPU/Engine job just to serve routing.

## Public use

`GET /api/v1/parkings/{token}/routing` provides pins, the public map URL, enabled approved bindings, closure IDs and public topology without private provenance sources. `POST .../routing/routes` accepts:

```json
{"origin":{"longitude":7.4219,"latitude":43.7367},"slot_id":null,"allow_demonstration":false}
```

Omit `slot_id` for eligible-target selection. Demonstrations require explicit opt-in and retain `trust_mode=demonstration`. A road success with missing internal prerequisites returns `entrance_only` plus the internal reason. A combined success returns frame/level-aware points, directed edges, cost and weight units. Road coordinates alone are WGS84 longitude,latitude; local points never become guessed GPS. `guidance=travel_plan_demonstration`, `reservation=false` apply to every plan.

Call `POST .../routing/revalidate` with `{"token":"<revalidation_token>"}` before displaying/continuing toward a target and on availability/map changes. Stop displaying a target at original `valid_until` even if disconnected. Revalidation can return `expired`, `target_unavailable`, `configuration_changed` or `availability_changed`. A changed goal requires a new planning request and an explicit UI message; there is no reservation, implicit extension or promised availability on arrival. Hidden/unknown parking is404, no approved deployment409, dependency/clock/DB failure503, limits429; state races use409 `availability_changed` after at most one retry.

## Verification

Use a NEW disposable `_m5` PostgreSQL database with both migration sets, public/ingest/operator roles, bootstrap test administrator, test PKI (`server.crt/key`, `agent.crt/key`), external `clock.json`, current API and the two separate OSRM fixtures. A bootstrap administrator and synthetic test approval have no authority over real field configurations. `tools/backend/verify_routing.py` accepts the prepared work directory, HTTPS base, gRPC target, DB container/name and optional owned `parkvision-m5-*` OSRM container for the actual outage check. Set `PARKVISION_TEST_ADMIN_PASSWORD` in the environment. It uses synthetic geometry and explicitly injected disposable Availability/history context; the real Agent control loop and existing Engine routing algorithm execute without inference. It also fault-injects an unapproved access point ONLY in the disposable DB with a transaction that restores the immutable trigger.

```bash
PYTHONPATH=apps/engine-agent/src:apps/engine/src \
  python tools/backend/verify_routing.py --work /absolute/external/m5 \
  --base-url https://localhost:58545 --grpc-target localhost:57545 \
  --container parkvision-m5-db --disposable-database parkvision_m5 \
  --osrm-container parkvision-m5-osrm
PARKVISION_M5_OSRM=http://localhost:55005/ \
PARKVISION_M5_DISCONNECTED_OSRM=http://localhost:55006/ \
  dotnet test tests/api -c Release --filter FullyQualifiedName~RoutingTests
PYTHONPATH=apps/engine-agent/src:apps/engine/src:apps/engine-agent/tests \
  python -m unittest test_routing test_configuration_reconcile -v
```

The E2E harness is intentionally pinned to its disposable test epoch `8d275ac1-3f39-4c54-adef-2ac5e74b4522`, demonstration audience and configured Monaco bbox. Provision those values in the test API; normal deployments use their own epoch. Evidence/logs, PKI, build outputs, datasets and results stay outside Git. This is academic verification of M5 behavior, not field-safe navigation, live CV certification or production capacity qualification.
