# ADR 019 — M4 Identity and authenticated configuration activation

Status: implemented candidate under the M4 assignment, 13 December 2026;
independent review and user acceptance remain separate.

Use ASP.NET Core Identity with its official EF provider in the same PostgreSQL
installation and monolith. Cookie sessions use HTTPS, CSRF, exact Origin,
standard hashing/lockout, rate limits, per-request security stamps and optional
TOTP (required for administrators by a target-deployment switch). Initial
bootstrap is offline, empty-database only. Subsequent account/grant decisions
are authenticated and audited. No external IAM or public registration is added.
Identity/required EF packages and dotnet-ef use 11.0.1 because NuGet audit rejects
Identity 11.0.0. SDK stays 11.0.100; the ASP.NET runtime image is digest-pinned to 11.0.1. Because the SDK prunes framework-provided Identity assemblies, M4 also checks the loaded Identity Core version and refuses startup below 11.0.1. No audit suppression is used.

The `management` schema stores drafts, exact document hashes, authenticated
approvals, deployments, idempotency receipts and append-only audit separately
from active catalog revisions. A draft can be edited only before approval.
Approval binds actor, server time, draft version, exact source/settings bytes
and a comment. A source's approval declaration is provenance, not that decision.
Activation alone creates a new catalog/configuration revision. Previous
revisions stay immutable and become superseded. No geometry detection or CV
qualification is copied into the backend. The existing Engine proposal/LabelMe
and SpatialMap export tools produce the importable drafts.

Before these writers, close N01 (location in cursor fingerprint), N02 (full
composite pins/FKs), and N03 (transaction-bound revision building/sealing).
Do not introduce a reusable mutable 'building' flag. Map and configuration
children can only be appended by the transaction that creates their roots;
a new configuration cannot attach itself later to an old sealed map.

Management uses a dedicated non-owner/NOBYPASSRLS connection. Public catalog
remains read-only and runtime/history retain their accepted separate identities.
Request-local RLS scope is set inside transactions and disappears on pool reuse.
This installation has parking assignments, not a new tenant model. All catalog,
management and integration connections must point at the same database endpoint.

Serialize management mutations, grant changes and importer operations with the
existing catalog advisory lock. In a shared PostgreSQL transaction, recheck
permission and preconditions, fence/withdraw old runtime, create the full new
catalog/membership/projections, sync configuration/gap history, and commit audit,
deployment and receipt. There is no positive ACK before durable commit. Exact
retries replay receipts for 24 hours; changed bodies conflict. Failed activation
rolls everything back; a successful activation never restores incompatible FREE.
Public REST/SSE derive their revisions from the same committed catalog.

Catalog commit is independent of Agent reachability, and has its own
`catalog_status`. It is not runtime `active`. Before approval the operator
uploads a typed geometry package (exact map/config bytes, camera trust and slot
authorities, enrolled Agent and original local source-profile hash). Approval
binds the package SHA256 as well as the draft. Both are immutable after approval.
Activation commits desired generation, typed APPLY_CONFIGURATION control row,
withdrawal/history/catalog/audit/receipt together. Commands are the durable outbox.
The existing mTLS AgentControl service delivers a bounded 32 KiB chunk RPC for
the approved package, capped at 16 MiB. No URLs, executable, source credentials,
interpreter or arbitrary commands can be supplied by this contract.

Agent validates exact hashes, parking/camera scope and the original local
profile's source/trust ceiling. It synthesizes a pinned manifest using only
trusted local sources, stops the old process and starts the unchanged Engine
with a fresh grant/run. Engine's geometry and qualification validators remain
authoritative. A reference tied to old geometry cannot qualify a new revision;
when its config hash changes the old integrity reference is omitted, leaving
live evidence unverified until separately provisioned valid reference material.
Geometry changes never imply field qualification. Relative LabelMe image names
can only select a copy of that camera's already pinned local reference.

`active` requires matched deployment/package/generation/map/camera/config/session/
run pins and a commit sequence found in the durable ingest inbox for the current
authority. APPLIED alone is insufficient. Failed/mismatched/expired deployment
is `activation_failed` and fenced. An offline peer stays `reconciling` up to
180 seconds; expiry is persisted by the existing process worker. Retry creates
a fresh generation. A previously observed desired-running unit is reconciled
after Agent/backend restart while enrollment, parking and grant remain enabled;
explicit stop, grant revoke and failed attempts do not auto-restart. Historic
catalog-only activation has `awaiting_configuration`, never runtime `active`.
Legacy runtime binding cannot override a package-managed deployment. ROUTE and
opaque request bytes remain unsupported.

Logout rotates the Identity security stamp, deliberately ending all sessions,
including copied tickets. Stamp is rechecked after the mutation serialization
lock as well as by cookie validation. Idempotency receipts use a domain-separated
HMAC commitment, with a random key outside the DB, protected in the existing
certificate-encrypted Data Protection key volume. The upgrade removes historical
create/reset-password receipts containing cheap SHA256 verifiers; retained
noncredential receipts remain compatible. Existing backups require normal
restricted handling; migrations do not rewrite historical backups.

Executed API export and generated TypeScript describe the implemented workflow;
`contracts/design` retains the historical broader design. No Angular or M5 is
started. Operational details and exact limits are in
[the M4 instruction](../../operations/OPERATOR-MANAGEMENT.md).
