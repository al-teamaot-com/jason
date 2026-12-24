# Owners API V2 — Independent Owner Authority Amendment

**Status:** DRAFT FOR FORMAL OWNER ADOPTION — **NOT EFFECTIVE**
**Prepared:** 2026-12-12
**Owner:** Atlantic Office Technologies
**Tracking:** #3118
**Related:** #3080, PR #3100; Project Jason Governance Handbook (2026-11-03), PMv4 outline (2026-11-11)

## 1. Purpose and legal/operational effect

This proposed amendment defines **Owners API V2**, an independently authenticated, temporary administrative API mode accessible from the Jason/ChatGPT interface. The goal is direct access to the entire provider-supported API surface allowed by AOT's connected credentials, without requiring new Jason capabilities, playbooks or per-operation Jason approvals.

**Until formally adopted and enabled through an independently authenticated, exact-revision production release, this document grants no permission, replaces no policy, changes no provider credential and authorizes no production action.** Its presence in source control, an issue, or a conversation is not adoption.

## 2. Scope of the proposed exception

This exception applies **only** to API operations originating from an authenticated human Owner through the designated Owners API V2 channel while Admin Mode is active. It does **not** apply to Jason's governed agent, technician, scheduler, service identities, background workers, playbooks, ordinary MCP operations, code-release management or Root procedures.

Within that limited scope, the Owner proposes that Jason's operation registry, capability grants, Central Orchestrator, policy evaluation, per-action Teams approval flow, operation allowlists and Jason-imposed provider-action freeze **not be consulted as an authorization or execution gate**. Operation availability is determined by the selected provider's actual API, the authorized credential's provider permissions, and the provider's technical and contractual restrictions.

**No Jason approval is requested per provider API call, per objective, or per endpoint while an Owner V2 session is valid.** A single interactive Owner login/elevation is authentication, **not** a Jason approval workflow. This exception must be explicitly approved before it becomes operative; it must not be implemented by silently disabling the current approval system.

This exception **does not** waive external law, provider-side access control, regulatory obligations, security of client/tenant credentials, or organizational obligations outside Jason. Disruptive infrastructure actions, financial transfers, sensitive client-impacting operations and Jason's own privileged/Root changes remain subject to any independently mandatory safety and authorization requirements unless those are separately and explicitly amended through valid authority. Nothing in V2 makes provider privileges broader than the actual provider account grants.

## 3. Identity, activation and expiration

- Eligibility is the existing Entra **AOT_Jason_Owners** security group, object ID `214d9ad6-848c-46e4-8e9e-4e2e0a625f02`, in AOT tenant `f7054323-d52b-4863-8c2f-1898f0b6077c`. Do not hard-code a particular member.
- Independently validate the current signed-in human identity, active Entra account and live effective group membership. Honor Microsoft Entra’s normal sign-in and Conditional Access requirements, including MFA when required by Microsoft. An authorization code, if used, is a time-limited additional proof, never a substitute for trusted identity.
- Normal Jason Mode is the default. Admin Mode requires an explicit interactive activation in a secure interface; a prompt saying `enable admin` or an AI/agent request cannot elevate permissions by itself.
- Proposed default elevation is **60 minutes**, configurable downward by the Owner; no Admin Mode session may exceed 60 minutes without a subsequent formally adopted policy change. Early logout, session expiry, sign-out, membership revocation and identity/session failures immediately prevent further V2 requests. No autonomous/background renewal.
- Authorize each operation against the authenticated Owner V2 session and the bound provider credential, not against an untrusted chat string, agent claim or browser flag.

## 4. Existing credentials, isolation and logging

- Prefer AOT's existing, authorized **RW provider accounts**, OpenBao-managed secrets and trusted provider-zone/tenant configuration. No credential copying, arbitrary endpoint forwarding, chat-visible secret material, hard-coded users or creation of parallel API identities without a documented provider need and applicable authorization.
- Independent Owner V2 authority must be enforced at the API boundary. The Jason UI may present or invoke V2 tools but must not lend its autonomous identity or approval system to execute a V2 request.
- Bind every request to the selected configured provider, account/tenant, authenticated human and session. Prevent arbitrary-host/token exfiltration and cross-tenant credential mixing.
- Maintain an independent attributable, tamper-resistant audit of activation, operations, targets, provider responses, errors and deactivation. Auditing is evidence, not an additional approval or capability restriction.
- Failed identity validation or expired elevation fails closed. Existing Jason technician and automation rights must not increase.

## 5. Adaptive API operation model

- **Integrate providers, not individual actions.** Resolve supported methods, resources, fields, queries, paging, relationships and special operations from authoritative live machine-readable schemas when present; use versioned declarative vendor descriptions where they are not.
- No Jason named-capability inventory, manually curated per-operation allowlist, one-off scripts or release for each ordinary newly published vendor endpoint.
- Detect newly declared operations from refreshed trusted schema without a source change. If a provider introduces a new protocol, authentication method, missing schema, unsupported payload/stream format, or material incompatible semantics, record a genuine provider-integration development need.
- Preserve complete provider responses and continuation semantics; classify writes as **accepted** until provider readback proves actual state. Never claim 100% operational coverage merely because operations were enumerated.
- Target 100% coverage of the current AOT-authorized provider API surface across all configured AOT integrations, with evidence-backed inventories and clearly recorded provider limitations.

## 6. Autotask V2 foundation — reuse, do not clone

Existing merged Autotask source from #3080 / PR #3100 supplies the first reusable implementation:

| Existing source | V2 use |
| --- | --- |
| `implementation/connectors/autotask/swagger_operation.py` | Directly reuse `resolve_swagger_operation` to compile vendor-declared `operationId`, exact method, typed path/query/body, route and transitive schema signature. |
| `implementation/connectors/autotask/connector.py` and core connector/transport | Reuse provider zone discovery, trusted HTTP transport and established pagination where applicable. |
| `implementation/runtime_service/src/jason_runtime/autotask_procurement.py` | Reuse provider-account preparation and proven write/readback mechanics **only after separating reusable provider mechanics from Jason's governed execution route**. |
| Existing OpenBao logical `autotask.write` credential | Reuse only through an independently authorized Owner V2 secret consumer; do not expose raw credentials to ChatGPT. |
| Current test suite `test_autotask_owner_swagger_api.py` | Reuse synthetic provider models and coverage patterns for typed routes, schema drift and readback acceptance. |

The existing `AutotaskProductionProcurementConnector.prepare_governed_execution` and `execute_governed_execution` remain governed entry points. **Do not call them as a covert V2 bypass.** Introduce only the minimum independently authenticated execution boundary necessary to invoke the **same trusted provider machinery** after the amendment is effective.

The source-only foundation now includes passive vendor discovery in `implementation/connectors/autotask/swagger_discovery.py`, the existing `swagger_operation.py` compiler, the independent `owners_api_v2_adapter.py` provider transport, and a default-disabled Owner-only session gateway. The gateway uses `owners_api_v2_bridge.py` to keep session secrets out of chat/model-facing tool responses, `owners_api_v2_step_up.py` for one-time verification of the signed browser response, and `owners_api_v2_audit.py` to reuse the existing append-only event-store schema. No existing Jason governed mutation entry point is used.

The standalone `owners_api_v2_authority.py` reads only a fixed Root-custodied installed policy path. `config/owners-api-v2-independent-authority.DRAFT.json` is **disabled** and is not automatically loaded. No source-tree document, environment variable, chat message or tool argument can activate the proposed authority. This Root custody is a one-time policy/release trust boundary; once duly adopted, ordinary Owner V2 provider requests are *not* sent through Root, Teams, Jason's capability registry, Central Orchestrator or per-operation approvals. Provider security and independent audit remain mandatory.

### Existing Entra session and interactive verification

The same MCP host offers a short-lived link only to a verified Owner with a signed Jason.Read access token. The browser asks the Owner to continue. A same-origin POST initiates OIDC sign-in with the existing ChatGPT client, asking Entra for identity only. The registered HTTPS callback accepts a bounded form POST with one-time state, a secure HttpOnly cookie and a signed nonce. No app secret, authorization code redemption, additional Graph permission, certificate, AppRole or new service is involved. The ID token cannot authorize an API request. Existing provider credential resolution is unchanged.

The existing Entra verifier checks the signature, issuer, time and exact audience separately for the MCP resource and the browser client. Require the same AOT tenant, user, OAuth client and signed session ID. Microsoft decides whether MFA or another interaction is required. V2 requests no authentication method, authentication context, forced login or maximum SSO age. A Microsoft denial, cancellation or unresolved challenge never grants access. An existing SSO session can be reused. The signed response to this particular confirmation must be less than five minutes old. The journal records the challenge digest once, so replaying a token or refreshing it against the same challenge cannot activate another session. Explicit activation is required within three minutes of verification and before the response expires. A fixed session of at most 60 minutes is bound to the same signed identity and session. Discovery and execution recheck Root authority and live membership. Deactivation ends the lease.

**Configuration and release hold.** The disabled example leaves `oauth_client_id` empty. Bind only the reviewed existing ChatGPT client under the existing Root policy. The client must differ from the MCP audience. A changed binding invalidates the cached runtime. Keep the prior policy and release revision for rollback. Do not enable or change Entra settings as part of this draft.

Before any release, independently verify that the existing registration permits OIDC ID-token sign-in at `https://mcp-jason.teamaot.com/owner-api-v2/callback`. In an authorized nonproduction flow, verify signed session ID continuity, normal SSO and denial on cancelled or blocked sign-in. Where Microsoft requests MFA, verify that sign-in can only complete after the challenge succeeds. Never record tokens. Missing evidence, changed session, unsupported token issuance or incompatible claims keep activation blocked. A simulated issuer cannot prove tenant compatibility. Keep the original ChatGPT redirect and normal production configuration unchanged. Obtain formal adoption and exact authenticated release approval separately. Require provider readback and normal-service health checks for operational acceptance.

Only the Autotask provider currently has a complete V2-specific schema-based adapter in this branch. Datto RMM adaptive source remains independent in #3101 and IT Glue work in #3044/#3070; do not duplicate or merge these unrelated changes. Remaining AOT provider parity and real read/write/permitted operation acceptance still require an evidence-backed inventory. Vendor exceptions must be reported, not falsely represented as universal completion.

## 7. Relation to current governance — explicit proposed exception

The Project Jason Governance Handbook's PMv3 requires authenticated, exact-revision approvals for production releases and prohibits bypasses. This draft proposes a **specific additional authority** for direct Owner V2 provider API activity. It does not silently repeal the Handbook or PMv3. Upon valid adoption, the section 2 exemption should take precedence **only for qualifying V2 provider API requests**, not for releases, Root controls, provider credentials, technician access or other Jason activity. Conflicts involving higher-authority project-specific agreements, client obligations and mandatory action restrictions must be resolved explicitly before activation. Where ambiguity remains, the existing stricter rule controls.

The PMv4 outline's independent Owner authentication, short-lived activation, no permanent backdoor and audit provisions inform this proposal. The outline's proposed single-approval and override changes are **not** treated as previously effective amendments.

## 8. Implementation and verification gates

1. Record formally adopted text, effective scope and authenticated approval reference. Map each superseded clause precisely; establish the independent authorization boundary before privileges can be activated.
2. Reuse the existing Autotask schema resolver and connector transport; develop the minimum independent session and execution entry point, disabled by default until authorization.
3. Verify Owners group member success, technician/nonmember failure, expiry/revocation failure, no agent elevation, tenant and credential binding, and audit attribution.
4. Demonstrate a previously unenumerated Autotask operation becoming available through trusted schema discovery without source edits; verify read/query/relationship/create/update/delete/binary cases with safe provider fixtures and authoritative readback. Inventory genuine provider-denied operations.
5. Validate unchanged normal Jason operation, ticket-processing health, protected production controls and rollback. Only perform the authorized, exact-SHA production rollout through the existing legitimate release process.

## 9. Approval and effect record (intentionally blank)

- **Proposed version:** 0.1
- **Review disposition:** DRAFT — not approved
- **Authorized approver and identity:** NOT RECORDED
- **Authenticated approval channel/reference:** NOT RECORDED
- **Effective time:** NOT ESTABLISHED
- **Exact implementing release revision and rollback:** NOT ESTABLISHED
- **Provider scope and documented exceptions:** NOT VERIFIED
- **Production status:** OFF / NOT VERIFIED

An approval of this amendment's **policy** does not automatically authorize a later unspecified deployment revision. Neither this draft nor a source-only pull request is an authorization to operate Admin Mode.
