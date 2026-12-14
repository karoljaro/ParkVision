# M6 — driver and operator application

The Angular application lives in `apps/web`. Read ADR021 for the frontend stack,
privacy, coordinate frames and freshness contract. It calls the actual M1/M3/M4/M5
API; no production mock backend, fixture toggle or browser persistence exists.
Collingwood and ClearPix are separate recorded demonstrators without invented GPS,
approved road entrances, cross-parking bridges or metric calibration.

## Build and local development

Use Node 24.22.2 and the existing Angular CLI. Dependencies are exact and locked:

```sh
npm --prefix apps/web ci
npm --prefix apps/web run typecheck
npm --prefix apps/web test
npm --prefix apps/web run build
```

The output is `apps/web/dist/parkvision-web/browser`. Maps/Identity/operator
features are lazy routes; Leaflet's ESM module loads only when Area map is opened.
The build includes a third-party license notice. Do not copy source maps,
credentials, private SpatialMap originals or Engine assets into this directory.

For `ng serve`, prepare an external private proxy file targeting the actual
Management HTTPS listener and a trusted local certificate. Match
`Management__Origin` to the exact browser origin, retain the API's HTTPS scheme,
and verify the upstream certificate. The supported demonstrator uses the
production HTTPS gateway below, which exercises the same files as deployment.

## Add the frontend to the accepted Podman environment

Keep the accepted integration/management/routing setup, migrations, roles,
installation epoch, source profiles and clock proof from the existing runbooks.
This adds a web service to that stack, never a parallel production database.

1. Provision a private `PARKVISION_WEB_TLS_DIRECTORY` (ignored `.env`, mode 0600).
   It contains `server.crt`/`server.key` for the BROWSER hostname and
   `upstream-ca.crt` trusting the Management listener's certificate chain. Protect
   the private key and ensure the container can read it. Trust the browser
   certificate on the demonstration computer; do not bypass certificate validation
   in the deployed gateway.
2. Set `PARKVISION_WEB_PORT=8444` (default),
   `PARKVISION_OPERATOR_ORIGIN=https://localhost:8444`, and
   `PARKVISION_API_TLS_NAME=localhost` (or the actual upstream certificate SAN).
   The exact Origin is deliberately the frontend origin. `api:8443` remains the
   encrypted upstream service address; the TLS name verifies its certificate.
3. Run `python3 tools/backend/local.py web`. It builds the pinned Angular app,
   preserves the existing enabled overlays, migrates through the existing helper,
   rebuilds the API and starts the digest-pinned static HTTPS gateway. Existing
   `.env` profile flags govern subsequent `status`, `up` and `stop` as before.
4. Open `https://localhost:8444`. Local plans and the catalog work without GPS or
   tiles. Operator access uses the already bootstrapped Identity account. No
   additional public registration or demo password is shipped in the application.

The Compose overlay is `deploy/compose/compose.web.yaml`. To build the web image
manually, after the npm build: `podman build -t localhost/parkvision-local-web:0.4-m6
-f apps/web/Containerfile apps/web`. The context includes only built public files
and the gateway template. The gateway forwards `/api/` only, verifies upstream
TLS, preserves Origin/cookies, supports 18MiB management bodies, disables API/SSE
buffering/cache, and has a 45s read timeout above the 10s heartbeat. It does not
expose `/operations`, private metrics, gRPC or health endpoints. No route body,
GPS, cookie or token is logged by it. API logging restrictions remain in force.

## Demonstration walkthrough

* Explore Collingwood and ClearPix, select a real polygon, inspect its exact
  source label and switch areas/levels. With no fresh source, unknown is expected;
  zero verified free never means the entire parking is full. Geographic maps list
  only parking locations actually supplied by the backend.
* Use Area map for geographic locations; attribution stays visible. Request
  geolocation explicitly or enter a starting point. Select a space or Choose for
  me. Opt in separately to confirmed demonstration estimates. Road/internal
  capabilities depend on authenticated M5 settings, source eligibility, Agent
  reachability and real calibration. Missing prerequisites are explained.
* Sign in through Operator access. The workspace lists only assigned parking.
  Review permissions and configuration. Import exact SpatialMap/settings files,
  inspect/edit spatial elements, validate and save a draft. Advanced graph,
  entrance and closure edits modify the existing exact settings document.
* Prepare the runtime package with the enrolled Agent, ORIGINAL local profile
  hash, exact camera configuration documents and slot authorities. Review the
  draft hash/package commitment, enter a decision comment and explicitly approve.
  Activate in a separate action. Observe catalog/desired/observed runtime;
  reconcile requires matching pins and a durable ingest commit before active.
* Retry a failed reconciliation or use allowed start/stop/restart. Re-entering
  the workspace reloads the deployment list from the API. Configuration history
  and security audit require their respective permissions. Administration manages
  accounts/roles/grants; Account security handles password changes and TOTP.

Approval/activation in the real workspace is an authenticated operator decision.
Importing a source declaration never supplies that decision or CV qualification.
All routing remains a travel-plan demonstration, not a reservation or field-safe
turn-by-turn guidance. Exact driver location is memory-only and route expiry is
not extended by revalidation or reconnection.

## Reproduce the scoped browser verification

Use a NEW external directory, a disposable `parkvision_m6` PostGIS database and
the current API publish. Never run these fixture helpers on a real installation.
`tools/frontend/provision_m6.py` refuses existing credentials unless explicitly
resuming its own interrupted setup. It creates only `parkvision-m6-*` containers,
test PKI/accounts and original recorded map imports. It reuses an existing pinned
Monaco OSRM dataset; no M5 benchmark is repeated. `prepare_m6_e2e.py` creates
explicitly synthetic road geometry and an isolated configuration workflow using
an existing accepted local source profile/CPU Engine. These are test fixtures,
not newly qualified or approved field geometry.

Run the helpers with `--help` for their exact arguments. Start the test gateway
at the fixture's exact browser Origin with its private PKI and verified HTTPS
upstream. `run_m6_agent.py` uses the real Agent/Engine for configuration/lifecycle
operations and the real stateless Engine routing algorithm for a separately
declared synthetic road unit. Its local 1ms clock proof is ONLY a synthetic test
assertion; do not use that clock loop as a real synchronization monitor.

```sh
PARKVISION_M6_WORK=/absolute/external/m6 \
PLAYWRIGHT_BROWSERS_PATH=/absolute/external/browser-cache \
  npm --prefix apps/web run e2e
```

Playwright uses production files, real HTTPS/PostGIS/OSRM/mTLS and backend auth.
`m6_state.py` changes ONLY the owned disposable road fixture's synthetic evidence
to test SSE/expiry/target loss without inference. It is not a simulator replacing
the production API. No browser trace/HAR/video captures authentication bodies.
Representative screenshots and JSON results go outside the repository.
Automated mobile browser emulation is not a physical Android/iOS device test.
WebGL loss does not apply to the selected raster/SVG renderers.

Stop the fixture Agent gracefully first, then its own web/API/OSRM/database
containers. Preserve the external evidence/PKI/private configuration with
restricted permissions. Do not stop or delete unrelated containers or volumes.


### M6 findings resolution

The availability clock records wall and monotonic timestamps before every fetch and
again after body decoding. Availability, card counts and travel plans use the full
conservative request age against the server clock. A discontinuity rejects the
reply. Offline, background and page lifecycle transitions invalidate card request
generations and clear positive counts, filters, tooltips and route plans. Reconnect
requires fresh evidence. SSE transport status is separate from slot freshness;
heartbeats cannot renew deadlines or remove the demonstration label.

The runtime editor keeps the saved server package separately from the editable
copy. Every field, camera, authority and exact configuration string participates
in dirty detection. Editing invalidates confirmation. Save or explicitly discard
package edits before approval or switching drafts/parking. Approval reloads the
immutable server artifact. Late file/request replies cannot populate another
parking or draft. Command polling errors do not erase deployments; failed runtime
reads show an explicit last-known-state notice.

Account security reads `mfa_enabled` from authenticated `/auth/me` on entry, including
reloads. Setup secrets are never persisted by the frontend. A password response
`password_changed_sign_in_required` clears session/CSRF/pending keys and opens
sign-in with the appropriate message.

The mobile destination picker keeps the selection visible; the map links directly
to journey actions without changing the route. Short plan aliases are unique
within each map; accessible names retain full source labels and IDs. Geometry
revision/parking/frame changes reset the viewport; availability updates preserve
zoom. Operator navigation wraps on small screens. Plan infrastructure and directed
graph previews use only supplied geometry/settings. A valid road-only plan remains
available without an internal graph. Advanced vertex editing/undo is outside M6.

Regression browser runs can set `PARKVISION_M6_HELPERS` to an isolated copy of the
existing fixture helpers, and `PARKVISION_E2E_RUN` to a safe run name to retain
separate JSON/results. `freshness-findings.spec.ts` uses
`PARKVISION_M6_AUDIENCE=live` only with the two explicit synthetic LIVE protocol
fixtures; this does not establish CV or field qualification.

### Routing revisions and fixture shutdown

Driver routing capabilities are valid only for the current snapshot's exact
parking, map ID/revision and configuration revision. A pin change withdraws the
previous graph/actions, aborts the old request and fetches matching capabilities.
Late replies cannot populate a newer context. Occupancy-only updates do not fetch
routing again or reset the viewport. The renderer independently checks the pins;
operator graph previews remain views of the explicit settings being edited.

Stopping fixture containers does not stop a separately launched native Agent.
Inspect the host PID namespace and exact NUL-separated arguments (paths may
contain spaces), including the harness path and its `--work` directory. Record the
identified PID/executable before signalling, wait for that process to exit, then
verify its absence and that its clock proof no longer changes. An empty process
search inside the sandbox is not evidence that a known host Agent stopped. Keep
corrections and shutdown evidence in a new external report; do not rewrite old
clock proofs or restart a workflow solely to clean it up.

For fixture shutdown, stop the frontend, then stop and inspect the API while its
database remains running; stop the database and routing dependency afterwards.
Record each actual exit code. Concurrent dependency shutdown can obscure whether
the API completed its own shutdown successfully.
