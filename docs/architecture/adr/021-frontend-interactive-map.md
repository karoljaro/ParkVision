# ADR 021 — M6 driver and operator frontend

Status: implemented under the explicit M6 assignment, 13 December 2026. Verification
and the milestone verdict are recorded outside the repository. No independent
review, field navigation approval, M7 or Analytics is implied.

Use the installed Angular CLI 22.3.1 and Node 24.22.2 to build Angular 22.3.3,
TypeScript 6.0.3, strict/strictTemplates, standalone lazy feature routes and CSR
in `apps/web`. The npm registry was checked for the stable Angular release and
compiler peer range: TypeScript 7.0.2 is newer but incompatible; Angular 22
requires >=6.0 <6.1. Exact direct pins and package-lock.json are authoritative.
[Angular compatibility](https://angular.dev/reference/versions).

Signals and feature-scoped services own view state. The API adapter imports
the existing generated `public-v1.d.ts`; it does not invent DTOs or accept the
historical design OpenAPI as implemented endpoints. Native accessible controls,
forms and CSS tokens provide the UI without a second component framework or a
large global state library. This assignment explicitly permits alternatives to
the earlier Material/MapLibre proposals. No comparison experiment was necessary.

Use Leaflet 1.9.4's ESM build, dynamically imported only for geographic maps,
with standard OpenStreetMap raster tiles. No WebGL requirement, token or paid
service is necessary. A failed tile provider leaves markers, the list and the
local plan operational. Browser HTTP caching and normal attribution/referrer
behavior are retained; there is no offline prefetch, scraping or bulk download.
The public tile service is best effort, subject to its
[usage policy](https://operations.osmfoundation.org/policies/tiles/); use an
appropriate self-hosted/provider adapter before substantial traffic. Data is
[ODbL](https://www.openstreetmap.org/copyright). Opening geographic maps sends
tile requests to OSM; exact geolocation is only requested by an explicit action,
kept in memory, and never written to storage or logs.

The SVG adapter renders the actual public SpatialMap features, slots, areas,
frames, levels and M5 topology. Display one area in its declared frame; invert
the Y axis only for the declared up-oriented frame. Never project image pixels
to GPS. Draw internal route edges only between adjacent points in the same
area/frame/level; list explicit cross-area links separately. State labels,
symbols and dashed patterns accompany colors. Preserve full source labels for
accessible names and show bounded labels inside polygons. Geometry editing is
an operator view over the existing exact Engine documents, not a second schema.
Imported bytes remain exact until the operator explicitly applies edits.

The safety clock is independent of the renderer. REST establishes a conservative
server-clock upper bound using the full measured RTT plus 150ms margin. Positive
rows pass both their original absolute deadline and a monotonic timer. SSE full
replacements require matching parking/audience/map/config/epoch, exact id/cursor
and contiguous decimal-string sequences (BigInt). Duplicate sequences are
ignored. A mismatch/reset/map change/disconnect/offline/background/sleep clears
positives before a fresh GET → matching immutable map → subscribe-after-cursor
handoff. Heartbeats never renew evidence. Wall/monotonic discontinuities are
checked every 250ms and before accepting SSE; the bound is refreshed within a
minute and missing heartbeats trigger resync. Unfocused OS scheduling cannot
guarantee physical wake-to-paint latency; every processed resume event clears
state first. No service worker caches positive availability.

Travel plans use the M5 road and internal services. Explicit opt-in is required
for demonstration targets. Revalidation never extends the original deadline.
Availability/configuration changes, failed revalidation, expiry and background
remove the displayed target and route. The driver deliberately requests a new
target; the UI always describes a travel-plan demonstration, never a reservation.

Identity uses the existing HTTPS same-origin HttpOnly/Secure/Strict cookies and
in-memory CSRF token. Every management mutation includes the current ETag and
an actor-scoped idempotency key. A transport-failed exact retry keeps its key in
memory; a definitive HTTP result releases it. No credential, precise location,
CSRF token or MFA setup key is stored in browser storage, URLs or frontend logs.
Route guards are convenience only; backend scope/RLS remain authoritative.
An observed 401 on a private surface ends the private view. A stale authentication
response cannot overwrite a newer sign-in generation.

The existing M4 exact-byte draft → runtime package → authenticated approval →
activation workflow is exposed directly. Catalog, desired pins and observed
durable commit remain distinct. Add one bounded, authorized GET of the latest
50 deployments per parking so a reload can recover desired/observed status
without persisting operation IDs or requiring history permission. It reuses
`ManagementService.Begin(...,"read")`, RLS and `DeploymentView`. No new writer,
table or configuration model is introduced.

Browser integration exposed a timestamp precision bug in locally produced M4
commands: `DateTime.UtcNow` can contain 100ns ticks, while the strict control-wire
parser requires microseconds. Floor newly created apply/lifecycle deadlines to
microseconds before writing BOTH wire and database values. Regressions replay
the rejected inputs and verify a non-extending strict-parser round trip. Source
timestamp validation and accepted Engine qualification remain unchanged.

Serve the production files using digest-pinned Nginx 1.30.9 and the existing
Podman stack. The HTTPS gateway verifies the API's HTTPS certificate and forwards
the original Origin. SSE buffering/cache are disabled; private operations ports
are never proxied. Angular critical CSS inlining is disabled because its inline
load handler conflicts with `script-src 'self'`. Runtime Angular/Leaflet styles
require `style-src 'unsafe-inline'`; scripts require neither inline nor eval.
No Node server or SSR process is deployed. See [the runbook](../../operations/FRONTEND.md).

Licenses: Angular/TypeScript MIT, Leaflet BSD-2-Clause, RxJS Apache-2.0,
tslib 0BSD, Nginx BSD-2-Clause. `3rdpartylicenses.txt` from the production build
is retained with the static deployment. Vitest, Playwright and axe are development
tools. No runtime font CDN, icon CDN, telemetry SDK or paid map dependency is used.
