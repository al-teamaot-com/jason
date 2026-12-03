# IT Glue — MSA Client Matching (Grafana)

**Status:** Source-only. No production installation, client mapping, identity grant, provider write, service restart or Grafana setting change has occurred.

## Goal and scope

Create a dedicated Grafana page where the authenticated AOT Owner can review and manually map an **active Autotask managed services agreement (MSA) customer** to exactly one active IT Glue organization. The mapping is stored only in Jason's existing canonical `client_boundaries` ledger, not a new provider integration or parallel mapping database.

Other clients are not eligible. AOT's own `client-aot-internal` service identity is **not an MSA customer** and requires its own separately reviewed internal mapping, if needed. The existing IT Glue RW draft PR #2734 must not be merged/activated by this task.

## Authoritative inputs and classification

- Existing Autotask read connector: bounded company search or exact company ID, exact company read, and **complete** contract inventory for that company.
- Existing IT Glue read connector: bounded organization name search or exact organization ID read.
- Existing Jason canonical `SQLiteClientBoundaryRepository`: existing active mapping and reverse mapping; both enforced one-to-one.
- Configurable `policy.json`: active Autotask company type, current MSA category/type/status, effective dates (optional whole-word MSA name check is **disabled** by default because real qualifying AOT service-plan contract names need not include that word). No hard-coded client IDs or organization IDs.
- Two independent live read-only Autotask examples were verified with managed-services contract category **11**, type **7**, status **1** and current dates, alongside separate Microsoft 365 contracts in category **10**. One qualifying managed-services contract name does **not** contain the word MSA; a name-required default would wrongly exclude it. This is **not** global certification of AOT's classification policy. No real customer names, company IDs, provider organization IDs or contract identifiers are committed in this public source; tests use fully synthetic IDs and names.
- This initial category/type policy must be validated against other actual AOT MSA contracts before production activation, then updated through reviewed configuration rather than code.
- **Provider-backed Autotask account-status verification (2026-12-03):** Direct live governed Company API reads confirmed the AOT `Status` UDF is **`Active`** for two active clients, and **`Credit Hold`** for an on-hold inactive client. The Company API does not expose a separate dependable `creditHold` field. The mapping policy now **requires an explicitly present Autotask Status UDF** equal to the configuration allowlist (`eligible_company_udf_statuses: ["Active"]`). Missing/unexpected/hold status, inactive account, credit-hold name marker, or an explicit hold field all fail closed; an absent top-level `creditHold` alone cannot mask that verified UDF status. The data source is Autotask's own maintained Company Status field, **not** a universal independent accounting-ledger clearance. Confirm AOT's operational policy for maintaining this Status UDF before the exact production release.
- Two read-only live provider comparisons showed a native **PSA identity cross-reference**: Autotask `companyNumber` equals IT Glue `short-name`, with `psa-integration=enabled` and `sync-active=true`. The mapping control now requires this exact link even with manual review; it does not trust matching names alone. A mismatch requires a separately governed exception.

## Owner workflow

1. Open **Jason IT Glue — MSA Client Matching** (dashboard UID `jason-itglue-msa-matching`).
2. Find the customer by partial name or exact Autotask company ID. Only current MSA customers are returned. Review the qualifying contract ID.
3. Find the active IT Glue organization by name and select its exact ID. Compare the provider-native Autotask PSA number to IT Glue short-name, and verify IT Glue sync is active. Names alone never establish mapping authority.
4. Enter both IDs in the form and **Review exact MSA mapping**. Server obtains provider metadata again, checks both IDs and absence of conflicts, and binds the complete state into a short-lived SHA-256 preview.
5. The Grafana panel is **review-only**. It does not collect a Teams approval reference, cache a browser-side review token, or provide a misleading direct `Apply` button. The currently unactivated internal `GovernedMsaPlanRequester` must request one exact customer/org/SHA approval through Jason's existing service identity. The authenticated Owner approves via Microsoft Teams.
6. Only the separately governed, activated J-102 runtime can execute the signed, exact plan as Jason's service identity. It rechecks the same source, adds at most one canonical boundary and independently reads back both directions. The read-only Grafana sidecar cannot authorize or perform this step.
7. A mapping is never a provider write grant. IT Glue create/update capability still requires the separate approved write AppRole, request authority, information release and release profile.

**Important:** the supplied server launcher is explicitly **read-only** (`write_enabled=False`, denied approval verifier, canonical ledger `:ro`). The form can review, but it cannot yet confirm a live match. Turning on writes requires a separate, exact, governed runtime integration with authenticated approval verifier and the canonical boundary writer. Do not change a boolean, mount the DB read/write, or substitute a local approval callback to bypass that process.

## Runtime MSA enforcement

`MsaEligibleBoundaryReader` rechecks the current managed-services contract and the live IT Glue PSA synchronization identity on every attempted boundary use. This matters because a once-validated IT Glue mapping must cease authorizing access if the MSA expires or customer becomes inactive. The exposed `verified_msa_client(client_id, itglue_org_id)` method is the exact, fail-closed provider-read-backed port for the existing IT Glue J-102 write authority (PR #2734). **Integration of this adapter into the existing IT Glue write-authority composition is a mandatory release gate**; merely creating a `VALIDATED` row does not prove ongoing eligibility. The wrapper deliberately rejects the non-MSA `client-aot-internal` case, which needs a separate internal policy.

## Standalone, additive Grafana package

- Dashboard: `grafana/jason-itglue-msa-matching.json`, sourced only through Infinity datasource UID `jason-itglue-msa-mapping`.
- Data facade: `server.py` with explicit Owner allowlist, independent datasource proxy bearer and server-injected authenticated `X-Grafana-User`; no caller-selected identity.
- Existing separate least-privilege **Autotask read** and **IT Glue read** OpenBao AppRoles; never combine providers under one read identity.
- Canonical boundary ledger mounted **read-only** and handler creation rejects every `write_enabled=True` attempt. Connector/approved mapping metadata is appended to a **separate durable ORCH-001 event-store volume** using Jason's existing audit format; it never stores raw provider bodies, secrets, client notes, or approval text. If the audit volume is missing or unwritable, provider reads fail closed. No credential data is sent to the browser. HTTP paths: `GET /itglue-msa/clients`, `GET /itglue-msa/organizations`, `POST /itglue-msa/preview`, `POST /itglue-msa/confirm`. The last route is **403 in this package**.
- New opt-in sidecar `compose.release.yaml` uses a pinned approved image at deployment, private observability network, no published host port, non-root UID, read-only filesystem and dropped capabilities.
- Source installer `tools/itglue_msa_grafana_install.py --check-only` validates dashboard offline. `--preflight` uses authenticated Grafana read-only APIs to validate plugins, Jason folder and existing UID ownership. `--apply` is **intentionally blocked** by the standalone CLI until the protected canonical Release Manager authenticates an exact-scope action and invokes the separately tested create-only `install()` function as part of that release. Neither a SHA nor a Grafana token alone is production authority.
- **Verified read-only on Jason 2026-12-03:** `jason-grafana` runs Grafana **12.2.1** on the existing `jason-core` and `jason-observability` networks. The installed plugins are **Business Forms 6.2.0** and **Infinity 3.11.1**, matching this source profile. No new plugin installation or change to an existing container is required. The standard Grafana API health check passed; authenticated dashboard/datasource readback remains unavailable without a governed Grafana service credential.
- **Verified production identity blocker:** the running Grafana container has no `GF_DATAPROXY_SEND_USER_HEADER` override and its `[dataproxy]` config retains the default commented `send_user_header = false`. This page's *current browser-to-Grafana-proxy* POST/GET design requires a **server-sourced authenticated `X-Grafana-User`**, not a browser-supplied identity. The existing backend rejects requests without that header. Do **not** install the page expecting it to work under the current setting.
- Enabling `GF_DATAPROXY_SEND_USER_HEADER=true` is a **global Grafana data-proxy change** that affects other datasources and requires an approved Grafana release/restart and collateral privacy review. This source does not change the setting. Grafana's Infinity plugin documents per-instance trusted metadata headers as an alternative that may avoid a global change; that alternative **has not been verified for this form's core-proxy POST path** and must never replace server-side identity proof without acceptance tests.
- Grafana source installation verifies the exact plugin IDs, dashboard UID, narrow datasource base/allowed host, disabled dangerous HTTP methods, presence of a secured header, and existing resource collision safety. The Grafana API masks secret values, so installed secret presence is **not proof of a matching bearer token**; only a signed Owner login, successful readback and negative identity tests can establish operational success.
- Keep this new Grafana dashboard **out of the existing global autoprovision manifest** until a separately approved isolated installation; do not disturb PMv4, Teams, Ticket Core or unrelated Grafana dashboards.

## Verification and release gates

Source-only tests: MSA date/category/type/company eligibility, company and organization ID binding, no inferred match, exact preview and expiry, one-to-one conflicts, SQL canonical write/readback, independently verified **continuous** MSA check after contract expiry, HTTP bearer/owner rejection, source metadata sanitization, safe pagination and plugin installer create-only behavior. No vendor or production write acceptance.

Before any production install/mapping:
1. Verify broader live AOT MSA classification and reliable credit-hold status via authorized provider sources.
2. Confirm existing Grafana folder/plugin install, datasource service token, exact Owner login, server-side Grafana user header, private network, persistent ORCH-001 audit volume with restricted ownership/readback, and pinned image.
3. Integrate the existing governed exact-action approval verifier, trusted identity, durable audit and read/write canonical boundary repository, **without parallel approval engines** or granting provider API access to Grafana.
4. Wire active-MSA **runtime read-time enforcement** into PR #2734 writer before any customer mapping can grant IT Glue RW scope.
5. Obtain exact authenticated production release approval (revision, scope, risk, rollback), then install/read back the dashboard and sidecar, verify unauthorized/negative cases and one approved disposable mapping against both provider APIs.
6. Validate no regression to unrelated dashboard UIDs, protected runtime, ticket processing, Teams approval or other client boundaries. Rollback disables the new mapping control/release profile and preserves audit and canonical existing mappings; never blindly delete mappings.

**Risk:** Mapping confirmation is a sensitive authority write; do not treat Owner access to Grafana alone as sufficient authorization or allow automatic broad matching.


## Canonical Teams exact-plan approval adapter (source only)

`jason_runtime.itglue_msa_plan_approval.CanonicalMsaTeamsPlanApproval`
uses **only existing Jason authority stores**: a canonical signed approval
decision receipt (authenticated Teams, exact AOT Owner identity, evidence
hash), the original immutable one-step plan request, and a nonrevoked
`PlanGrantLedger` scope/fingerprint. Every check is bound to the exact
Owner Grafana login, requester identity, company ID, IT Glue organization
ID, current approval expiry, source-derived SHA-256 preview digest, and
specific `documentation.organization.mapping.create` production capability.
A browser-supplied approval ID is a lookup key only. Other clients,
capabilities, issuers, approvals or tampered stored requests are denied.

The existing reviewed mapping `confirm()` checks that signed plan
**after a fresh provider re-read and exact preview match**, then uses
the canonical `ClientBoundaryRepository` and independently verifies both
mapping directions. A second use of the plan cannot create a second active
mapping because the canonical boundary ledger rejects any existing
client/organization relationship. This does not constitute a new approval
engine, Teams callback, or provider identity.

The **standalone read facade categorically refuses write activation at construction and contains no direct mapping mutation path**. Its
mapping write route returns 403 even when supplied with a signed plan reference. Enabling a production writing endpoint requires the
separate trusted runtime provider-write executor, the existing exact
approval stores under their current root custody, authenticated
Grafana Owner identity, current production release policy and safe
rollback. Never expose the authority databases via a generic datasource
or change the sidecar's read-only boundary mount merely to enable writes.


## Existing-runtime J-102 mapping action (source integration)

The **separate** optional `compose.runtime-msa-mapping.yaml` overlays the
existing `jason-runtime` container, not Grafana. It registers the default-OFF
`documentation.organization.mapping.create` high-risk capability under the
exact reviewed `JASON_ITGLUE_MSA_MAPPING_RUNTIME_PROFILE=teams-exact-boundary-v1`.
The source uses the existing OpenBao **read** AppRoles, existing provider
connectors, current managed-contract + Autotask `Status` UDF + PSA association,
canonical client-boundary SQLite repository, canonical signed Teams + JKD-001
plan/approval/step stores, and the shared ORCH-001 event journal. No IT Glue
vendor write key is required for **mapping**; record editing is a separately
reviewed write profile with its own write AppRole.

**Requester/approver separation is mandatory.** Read-only live Jason
identity-store inspection showed the AOT Owner's current Microsoft-to-Jason
binding has `client_id=None`. The existing universal human issuer rightly
rejects requests whose `client_id` differs from that binding; a direct human
request scoped to customer Autotask IDs therefore **cannot be issued** by
pretending the Owner has those client identities. Instead, this release
requires a separate **active Jason service identity**
(`JASON_ITGLUE_MSA_REQUESTER_SERVICE_IDENTITY_ID`) to issue the **one exact
customer-scoped plan** through `UniversalPlanIssuer.submit_service_plan()`
under a reviewed `service_requesters`/client/capability/arguments allowlist,
live JKD grant and authenticated `AutonomousPrincipal`. That service
identity, not the Owner's login, performs the subsequent canonical ledger
mutation. The authenticated Owner alone approves the submitted request
through the original signed Microsoft Teams flow. Neither the Owner's
Entra binding nor any unrelated service principal receives a new client
scope.

The original authenticated Teams Owner decision binds one exact
`company_id`, `itglue_org_id` and SHA-256 source-review digest **and the
distinct requesting service identity**. Jason's existing one-shot child
execution ledger independently resolves the immutable parent Teams plan;
the source never trusts a browser-provided parent ID or reroutes a changed
action. The Central Orchestrator re-fetches vendor
eligibility/PSA details twice, binds an immutable J-102 execution plan, then
re-fetches again before at most one canonical ledger insertion. Both forward
and reverse mapping readback must agree. A missing, changed, lapsed,
unapproved or non-Owner plan fails closed. Any crash or ambiguous write is
a normal consumed J-102 claim requiring authoritative readback, not an
authorization to blindly repeat the action.

The production read-only Grafana service **never receives** this action's
approval storage, idempotency claims, write-enabled boundary ledger or
root custody. Its preview and table are advisory; the real mapping mutation
must be a fresh signed, queued plan executed inside the existing runtime.
Its current `/confirm` endpoint continues to deny all writes. The source
approval adapter and J-102 runtime invoker **must be enabled only under an
exact protected release**; a source PR or Docker Compose overlay does not
grant authority by itself.

**Unresolved acceptance:** the read-only Grafana page still requires
trusted authenticated user identity; current core data proxy does not
forward that header. The canonical approval **issuer** must be enrolled
for the new capability in the current Owner/Teams approval policy. The
root-protected release policy is currently reported as `owner_reviewed`
(**not an exact release authorization**) and the exact
merge/deploy/rollback and live provider-backed acceptance have not been
authorized or verified. Do not activate a workaround or expose a generic
datasource credential as authorization.


## Jason's configuration-first approval request entrypoint (dormant)

`GovernedMsaPlanRequester.request_exact_match(company_id, itglue_org_id)`
is a pure shared runtime component for a **trusted internal Jason
requester**, not an unauthenticated Grafana form or a second script. It
reuses the same provider-read-based `exact_source_scope()` as the Owner
preview and creates the one exact `OrchestrationRequest` with MSA,
Autotask-account-status, PSA, company and IT Glue IDs hashed into the
reviewed source scope. It delegates without modification to the existing
`UniversalPlanIssuer.submit_service_plan()` with the pre-enrolled
`AutonomousPrincipal` and receives the canonical Teams approval ID and
delivery result. **It never writes a client boundary or IT Glue document,
never supplies an approval decision, and never impersonates the Owner.**

It is deliberately not exposed as a public HTTP/MCP/Grafana action until
a trusted requester ingress and active service-principal/capability
allowlist/JKD authority have been individually verified. A provider
validation failure or missing exact service approval policy fails closed.
A signed Owner Teams card must be independently accepted and the child
J-102 execution consumed before the separate `GovernedMsaBoundaryInvoker`
can update the canonical client-boundary ledger.


## Integration coordination with existing J-102 writer (#2734)

The two existing draft branches were merged **only inside an isolated
temporary QA worktree** at their reviewed Git SHAs; the combined tests,
owner-signed Microsoft Teams approval (with distinct Jason service
requester), original J-102 one-shot child, exact MSA/PSA provider check
and provider readback passed. The integration overlap in shared
`composition.py` was reconciled by preserving separate default-OFF
registration and avoiding changes to unrelated activation paths. This
work is recorded in the PR body's `Integration coordination: #2734`
line for Jason's required concurrent-change gate. Neither source
branch was merged into protected main or deployed.

Current production preflight still shows no validated IT Glue customer
boundaries, no dedicated general IT Glue WRITE AppRole on the live
runtime, no deployed MSA matching runtime action and no
`GF_DATAPROXY_SEND_USER_HEADER` on the live Grafana proxy. The separate
root-protected release policy currently reports `owner_reviewed`, but
no exact source/revision/rollback approval exists. Existing PMv4
ticket-core root-policy test hash drift is an upstream release-control
issue, not a reason to weaken the root gate. A successful CI check,
source merge or synthetic test is not operational completion.
