# M4 — Identity, operator and configuration

M6 adds the actual [frontend workspace](FRONTEND.md). It uses the M4 workflow
below; the authenticated deployments-list GET returns the latest 50 projections
per parking so desired/observed state survives a browser reload. Source timestamps
remain strict; newly created command deadlines are serialized at microsecond
precision to match PostgreSQL and the existing control-wire parser.

The existing ASP.NET Core monolith owns Identity, parking grants, drafts,
authenticated decisions, activation and the append-only audit. There is no
public registration, external IAM, Angular application, routing implementation
or CV inference in the backend. A source declaration of `operator_approved`
is retained as provenance; only a local authenticated decision can approve a
backend draft. Neither approval nor activation qualifies a source as live.

## Start with Podman

Keep the existing pinned database and integration overlay. After provisioning
integration epoch, mTLS and clock proof as described in `ENGINE-INGEST.md`:

```sh
python3 tools/backend/local.py integration
```

In the private `deploy/compose/.env`, add the exact browser origin, for example
`PARKVISION_OPERATOR_ORIGIN=https://localhost:8443`, and an absolute
`PARKVISION_OPERATOR_TLS_DIRECTORY` containing `server.crt` and `server.key`.
The certificate must match the browser hostname and be trusted by the client.
The non-root container user needs read access to these files; keep the private
key restricted to that deployment identity. Then:

```sh
python3 tools/backend/local.py management
read -rs PARKVISION_BOOTSTRAP_PASSWORD
export PARKVISION_BOOTSTRAP_PASSWORD
python3 tools/backend/local.py bootstrap --username administrator
unset PARKVISION_BOOTSTRAP_PASSWORD
```

Bootstrap works only on an empty Identity database. It records an offline
bootstrap event and does not approve any geometry. Subsequent accounts,
parking assignments and account access are managed by authenticated admin API.
Passwords require at least 12 characters, upper/lower case, a digit and a symbol;
the API caps passwords at 256 characters and usernames at 128. No password or
recovery token is returned by account administration. Admin password reset and
user password change invalidate other sessions; disabling an account or changing
its grants/security stamp invalidates existing cookies on their next request.
Removing the final enabled administrator is refused.

The helper performs both migration contexts as explicit jobs before starting
API, applies public/ingest/history roles, then `management-role.sql`. That order
is required: the RLS policies refer to those existing identities. Reapply the
role script after introducing a new runtime/history role. The API's public
connection stays read-only; `ConnectionStrings__Management` uses the non-owner,
NOBYPASSRLS `parkvision_operator` role. No runtime migrations or owner credentials
are needed by HTTP. For direct execution, run `--migrate true`, then
`--migrate-management true`, with owner credentials before applying role scripts.

The HTTPS management listener is in the same process, on port 8443 by default.
The original HTTP listener remains useful for anonymous catalog/health reads.
Authentication mutations over HTTP are rejected. Integration gRPC remains on
its existing private mTLS listener. An HTTPS proxy may instead terminate TLS
only when the application is configured to establish the trusted HTTPS scheme;
arbitrary forwarded headers are never trusted by this implementation.

## Sessions and account security

`GET /api/v1/auth/csrf` sets a Secure, HttpOnly, SameSite=Strict antiforgery
cookie and returns a request token. Send the token as `X-CSRF-TOKEN` and the
exact configured `Origin` on every POST/PUT/PATCH/DELETE, including login.
Refresh the token after login/logout. `POST /auth/login` accepts `username`,
`password` and optional `two_factor_code`; `GET /auth/me` returns the current
identity and role. `POST /auth/logout` rotates the security stamp and ends ALL sessions of that account, including copied cookies. Session cookies use
`__Host-`, Secure, HttpOnly, SameSite=Strict, path `/`, eight-hour maximum and
no sliding lifetime. Responses are `no-store`. Do not persist tokens in URLs
or localStorage. Public registration and cross-origin credential sharing are
not enabled.

The standard Identity hasher, five-attempt/15-minute durable lockout, per-IP
and per-auth-action ten-attempt/minute rate limit, and per-request security
stamp validation are enabled. TOTP can be enrolled using authenticated
`POST /auth/mfa/setup` (password reauthentication), then `/auth/mfa/enable`
with an authenticator code. The returned shared key is private and is shown
only over authenticated HTTPS. Once enabled, login without the second factor
returns `401 mfa_required` and does not issue a session. Incorrect factors
participate in lockout. There are no passkey, recovery-email or unauthenticated
reset endpoints. Before a target deployment, enroll administrator TOTP and
set `Management__RequireAdministratorMfa=true`. The academic local profile
allows initial password-only onboarding; it is not a commercial IAM assessment.

Data Protection keys persist in `Catalog__DataProtectionPath`, with a restricted
directory and certificate encryption. By default the operator TLS certificate
protects the keys. For independent key lifetimes set
`Management__KeyProtectionCertificate` and `Management__KeyProtectionPrivateKey`
to a dedicated PEM certificate/key. Back up the DB, key directory and this
private key separately and protect them. Losing the certificate/key invalidates
sessions; rotating a key-protection certificate requires a controlled session
reset or retention of the decryption material. TLS rotation should use an
independent key-protection certificate. Restore still requires the existing
external installation-epoch rotation and runtime fencing procedure.

Identity's EF provider and required EF Core dependencies are pinned at 11.0.1;
the CLI tool matches. Identity 11.0.0 was rejected by NuGet audit (December 2026
advisories [GHSA-47j5-f64q-w7xc](https://github.com/advisories/GHSA-47j5-f64q-w7xc) and [GHSA-fq9x-gv3c-8fxr](https://github.com/advisories/GHSA-fq9x-gv3c-8fxr)). The SDK prunes framework-provided Identity assemblies from publish, so the
ASP.NET runtime image is also pinned to 11.0.1 (digest in `deploy/images.json`).
M4 refuses startup with an Identity Core runtime older than 11.0.1. SDK 11.0.100
remains pinned for compilation; direct native M4 execution additionally requires
the patched runtime. This is not a claim that the entire infrastructure was certified.

## Complete configuration workflow

1. An administrator creates a private parking via `POST /api/v1/admin/parkings`
   with its immutable audience (`live` or `demonstration`). The administrator
   creates operator accounts and assigns `configure`, `approve`, `operate`,
   and `history` permissions using `/admin/users/{userId}/grants/{parkingId}`.
   An assignment permits a private read even when the four mutation/history
   flags are false; DELETE removes the assignment. Operators list their
   parkings and inspect `/operator/parkings/{parkingId}/permissions`.
2. Prepare geometry with the existing Engine `geometry_setup propose` or
   `propose-sequence`, optionally using operator row corridors/LabelMe. Export
   a SpatialMap with `parkvision-spatial-map`; see
   [Engine spatial mapping](../../apps/engine/docs/spatial-mapping.md).
   A manually prepared SpatialMap follows the same import. Backend code does
   not rerun detection, homography, Camera Integrity or occupancy algorithms.
3. `POST /operator/parkings/{parkingId}/drafts/validate` validates exact
   `source_utf8` and `settings_utf8` strings without writing a revision. The
   existing Engine source schema and reference/geometry/pin checks are reused.
   Each operator draft contains exactly one parking; shared historical maps
   remain immutable. The old offline multi-parking demonstration importer
   remains compatible. Source bytes are limited to 8 MiB, settings to 64 KiB,
   projections to 8 MiB; encoded HTTP bodies have an 18 MiB bound and no
   content encoding. Imports contain documents, never URLs or filesystem paths.
4. `POST /drafts` saves the private validated draft. Listing drafts returns bounded metadata summaries; exact source documents are fetched individually. `PUT /drafts/{draftId}`
   replaces its exact documents and increments the draft version. Invalid
   geometry is 422. Original bytes and their combined, length-safe SHA256
   commitment are retained. The source's approval claims are not rewritten.
5. Before approval, PUT `/drafts/{draftId}/runtime-package` with the draft
   ETag. Supply `agent_id`, `source_profile_sha256` (the ORIGINAL local unit
   manifest hash), `mode`, `source_class`, `cameras` and `slots`. Each camera has
   `camera_id`, `configuration_kind` (`approved`/`labelme`), `trust_mode` and exact
   `configuration_utf8`; each slot has `slot_id` and optional
   `authority_camera_id`. The map/config pins and authority projections must
   match the draft. This increments its version/ETag. GET the same endpoint
   to inspect the full private package before approval. The server returns its
   SHA256. No source URL, executable or secret is accepted as a package field.
   LabelMe must reference that camera's pinned local image (a plain filename
   is copied safely, or the exact already trusted absolute reference path).
   The encoded body limit is 18 MiB, total protobuf package 16 MiB.
6. A user with `approve` posts `{sha256,runtime_package_sha256,comment}` to
   `/drafts/{draftId}/approve`, using the exact draft ETag. Actor/time come from
   Identity/server time. The decision binds draft ID, version and both exact
   documents. The approved draft is immutable, including against direct SQL
   UPDATE/DELETE. Editing it requires a new draft. Approval does not change
   active catalog pins or public availability.
7. A user with `operate` posts `{draft_id,sha256}` to `/deployments`, using
   the private parking ETag. Activation imports a new immutable map/config
   revision, slot membership and audience-scoped projections; fences the old
   runtime and deletes its current state; writes configuration/gap history,
   audit, deployment record and idempotency receipt in one durable transaction.
   Entrance/exit records in that approved package receive local approved status; offline imports retain proposed status and source provenance is unchanged.
   A failure rolls all those effects back. The previous revision remains
   readable as history and is `superseded`. The response has separate
   `catalog_status`, desired target, observed pins and runtime `status`.
8. The same transaction queues typed APPLY_CONFIGURATION for that approved
   package. The updated Agent fetches bounded chunks over the existing mTLS
   control channel, verifies them against its ORIGINAL local source profile,
   prepares a private immutable manifest, stops the previous Engine, and starts
   the unchanged Engine with fresh generation/session/run. Local source URLs,
   assets, reference images, interpreter and credentials stay provisioned
   locally; new geometry needs no manual Agent manifest replacement/restart.
   Mode cannot change and camera trust cannot exceed the local profile.
   A stale integrity reference is never reused for changed configuration.
   Without a valid reference Engine cannot qualify live availability.
9. `/operations/{operationId}` stays `reconciling` until the backend verifies
   observed deployment/package/map/config/session/run and a real durable ingest
   commit sequence. Only then it reports `active`; this is runtime agreement,
   not live CV qualification. Rejection, failed start, bad observed or expiry
   gives `activation_failed`, a failure code and fencing. The 180-second deadline
   is checked by RPC/open/status and persisted by a 2-second bounded worker.
   A previously observed unit lost to restart is requeued automatically only
   while its parking is published, enrollment and grant enabled, desired running.
   Explicit stop and failed attempts require operator action.
10. Retry POST `/deployments/{deploymentId}/reconcile` with current parking ETag
    and a NEW idempotency key. It creates a new generation and command; reusing
    an old key replays the original receipt. Managed `/commands` accepts
    `start`/`restart` (reconcile) or `stop` with `agent_id` and package hash in
    `manifest_sha256`. Stop fences before waiting for Agent; recovery will not
    undo it. `/commands/{commandId}` exposes the durable command result.

A draft without a runtime package can still be approved/imported for catalog
compatibility, but its operation is `awaiting_configuration`, never `active`.
Add runtime artifacts through a NEW draft and explicit approval. Approved
packages cannot be edited or rebound. Legacy `/runtime-binding` remains for
preprovisioned units; it requires approve+operate and exact active policy pins,
and cannot override a package-managed deployment. Opaque commands, ROUTE, Engine
hot reload and remote source/executable installation remain outside M4.
Keep the updated Agent with the new generated Protobuf consumer for this workflow;
older Agents reject the new typed command and deployments fail closed.

Private Agent `state/deployments` has a shared 256 MiB limit on the sum of
logical file lengths, including temporary files; filesystem metadata/allocation
rounding and original local source assets are outside this metric. Installation
plans all missing map/config/reference/manifest bytes before writing. A persistent
zero-byte `.cache.lock` serializes planning and writes across parking units,
threads and processes. Matching immutable files are reused without charging them
a second time, so an exact retry can succeed at the limit. Files are staged in
`.staging` and atomically renamed within their reserved budget. After process
failure, the next locked installation removes only recognized uncommitted staging
files, preserving every published package.

Existing content-addressed files are never overwritten or automatically evicted.
If the complete plan does not fit, installation fails before writing payloads.
A legacy cache already above the limit also fails closed; it is not repaired by
deleting an active package. When this quota is reached, stop the Agent, archive
its diagnostics and remove obsolete deployment directories/remnants (never an
active manifest/config/reference directory), then reconcile with a fresh
generation. Do not remove the persistent lock while the Agent is running.
Existing run/spool quotas and restart budget still apply.

`settings_utf8` uses the existing `ImportPlan`: schema version 1, audience,
classification, parking timezone/address/location/publication, sectors and area
sectors. Demonstration accepts `synthetic_fixture`/`recorded_demonstration`;
this authenticated workflow additionally accepts `live`/`operator_reviewed`
only for an already live parking. That label is not a CV quality claim.
Timezone changes go through a new configuration revision. PATCH parking edits
name/address/location/publication and requires `configure`. Unpublishing
withdraws the current projection and closes public SSE; publishing again cannot
recover a retired free state.

## Preconditions, RLS and audit

Domain path IDs use canonical ADR015 `~base64url(UTF-8 ID)` tokens. User IDs and
UUID draft/deployment IDs are separate identity/operation keys. Reads return
ETags; configuration/admin writes use exact `If-Match` and an
`Idempotency-Key` scoped to actor + parking + operation. First parking/user
creation needs only the idempotency key. A missing precondition is 428,
ETag conflict 412, changed body under a retained key 409. Successful exact retry
returns the committed response, even if its old ETag is now stale. Receipts
expire after 24 hours; request processing cleans expired receipts in bounded
batches. Create-user/reset receipts use a domain-separated HMAC, including actor,
parking and operation. Its random key is stored as `receipt-commitment.v2` in
`Catalog__DataProtectionPath`, encrypted by the existing certificate-backed
Data Protection provider; back up this private volume with its certificate
material separately from the DB. Do not copy it into DB backups or rotate it
independently while retries are retained. The migration purges old credential
SHA256 receipts; exact retries of those old keys are intentionally no longer
available. Restrict/retire older backups by the existing backup policy.
Authentication/password-change endpoints retain their Identity semantics.

N01 includes location in the catalog fingerprint, including spatial cursors.
N02 adds full composite active/catalog/area/feature/access-point pins and a
feature-to-slot-membership FK. N03 permits inserts into map/config children
only in the creating PostgreSQL transaction (`xid8`), without a reusable
'building' flag; creating a configuration also requires its new map transaction.
Existing immutable UPDATE/DELETE guards remain. Migration fails on inconsistent
legacy data rather than silently repairing or approving it. Back up before
migration; sealed revision/approval migrations intentionally refuse destructive
Down operations.

Each mutation serializes with grant changes using the existing catalog advisory
lock. It rechecks current account and parking permission within that transaction.
It uses the same installation/authority locks and fencing/history hooks as the
accepted importer. PostgreSQL RLS restricts operator catalog, draft, approval,
deployment and runtime-binding rows to transaction-local parking/map scope.
Unscoped pooled connections see no private catalog/drafts. Public RLS exposes
published catalog rows; machine and history identities retain their existing
separate permissions. Scope is set by authenticated application code, never
from an unauthenticated parking ID. This is one installation with parking
assignments; no tenant model, tenant claims or cross-organization deployment
is claimed. RLS does not protect against possession of the operator SQL login
and arbitrary session-setting SQL.

Audit records successful configuration/admin mutations in their transaction,
authentication outcomes, MFA/password operations and authorization denials.
The operator DB role cannot UPDATE/DELETE approvals, deployments or audit;
triggers guard them even for an accidental privileged write. History permission
allows only that parking's configuration audit (`after` exclusive monotonically
increasing audit ID, `limit` 1–100); global identity/security audit is admin-only.
No password, authenticator key, source URL, raw frame or arbitrary command
payload enters audit. Configuration originals remain private operator data.

Runtime OpenAPI `/openapi/v1.json` is the implemented contract. The checked-in
export and `contracts/generated/public-v1.d.ts` include Identity/operator DTOs,
cookie security, CSRF/Origin, preconditions and idempotency headers. The old
`contracts/design` remains historical design, not additional implemented APIs.

## Focused verification

Use a disposable PostGIS DB, explicit role scripts and a TLS-enabled host; no
SQLite, skipped DB prerequisites or real geometry approval. The Python drivers
use synthetic fixture accounts/geometry and write evidence outside the repo:

- `verify_configuration_reconcile.py`: real Agent/unchanged CPU Engine,
  HTTPS/PostGIS/mTLS package switch, observed after durable ACK, failure/retry,
  stop/restart, copied-ticket logout and keyed credential receipts. Requires
  an explicit disposable `_m4` DB, local source profile and accepted Engine Python.
- `verify_management.py`: HTTP roles, isolation, draft/edit/approve/activation,
  preconditions/retries, revision sealing, RLS and concurrent activation.
- `verify_management_runtime.py`: typed control and real ingest/ACK with a
  synthetic mTLS protocol peer, injected activation rollback, fencing and SSE
  map reset. `--live` creates explicitly synthetic live-protocol fixtures to
  check that a previously visible FREE is withdrawn. It proves backend safety,
  not CV qualification or actual Agent artifact installation.
- `verify_management_security.py`: authenticated TOTP enrollment and required
  factor, account lockout, rate limiting, password reset and last-admin guard.

Provide `PARKVISION_TEST_ADMIN_PASSWORD` in the environment. The runtime driver
also needs owner `PARKVISION_TEST_ADMIN_CONNECTION` only for disposable test
setup/fault injection, the Agent's pinned Python environment, and test PKI.
No secrets belong in Git, command output or public contracts. Existing unit and
catalog/availability tests are run only for affected behavior; accepted transport,
GPU, WAN, soak and SSE capacity experiments are not repeated.
