# IT Glue governed record create/update — release preparation

Date: 2026-11-25 (source rebase and review)
Branch: feature/itglue-governed-records-rw-20261112
GitHub PR: https://github.com/al-teamaot-com/jason/pull/2455
Status: REBASED SOURCE ONLY. The current candidate is not provider-accepted, deployed, or active.

## Current source status — 2026-11-25

- Rebased the seven IT Glue write commits onto protected `main` at `4716797aee516140ab31f7f3add63effb61f4a2f`, which includes ADR-014.
- The exact rebase completed without conflicts. `git diff --check` passed and the five focused IT Glue source suites passed (62 tests).
- The live Jason capability registry currently reports no active IT Glue capabilities. This source remains a bounded create/update implementation for three ordinary record families; it is not the complete IT Glue CRUD target described by ADR-014.
- No production or provider action was performed. The PR must remain a draft until separate write credentials, a validated disposable test organization, provider-backed acceptance, and exact release controls are verified. The former credential and rollback observations below are historical and must be refreshed before use.

ADR-014: `docs/decisions/ADR-014-Outcome-Centered-Reasoning-and-Governed-Execution.md`. This candidate supplies a first reusable, governed write slice; it does not satisfy the ADR's broader implementation acceptance criteria by itself.

## Components and exact scope

- implementation/connectors/it_glue/governed_record_write.py: J-102 prepared execution only; flexible assets create/trait updates; document metadata creation/rename; configuration creation. No delete, credential, attachment, ACL, unrestricted mutation, or bulk capability.
- implementation/connectors/it_glue/configuration_note_update.py: pre-existing separately governed source-only notes-only configuration update, not activated by this change.
- implementation/connectors/it_glue/create_claim_store.py: durable SQLite creation claims. Claim first, one POST maximum; verify by independent GET. No automatic POST retries after ambiguous failures. Creation claim is verified in database after successful provider readback.
- implementation/runtime_service/src/jason_runtime/it_glue_record_management.py: five named canonical capabilities and one dedicated provider; only an exact explicit release-controlled profile can activate, otherwise BUILDING/PLANNED and unregistered invocation.
- implementation/runtime_service/src/jason_runtime/composition.py: guarded registration and conditional J-102 invoker wiring; no effect on default production runtime when profile absent.
- implementation/connectors/core/openbao_secrets.py: separate readwrite logical secret points only to secret/data/connectors/it-glue/production/write with api_key field.
- tools/provider_secret_provision.py: add distinct it_glue_write provider policy/role/secret to existing root-governed tool; not executed.
- tools/stage_it_glue_write_runtime_credentials.py: reuse root-only role credential staging with explicit --stage (optional, separately authorized --replace-existing); no secret printing; never invoked on real credentials during development.
- infrastructure/jason-runtime/compose.it-glue-write.yaml: optional Compose override to bind only the separate write AppRole and activate an explicitly selected profile. Not part of the default Compose path.

## Governance and authorization

All writes remain on the Central Orchestrator J-102 prepared plan and the existing JKD-001 authority boundary. A client_id and principal identity are required; a trusted active Microsoft/Jason identity binding is verified. The existing SQLiteClientBoundaryRepository must prove one exact client to one IT Glue org mapping with status VALIDATED, an actual validation timestamp, and consistent reverse lookup. Cross-client, restricted, ambiguous, or stale records are rejected.

IT Glue API keys represent service-level rights, not native per-request impersonation of each technician. Jason’s existing exact-action/role/client authority remains compulsory and provider API-key rights are the ceiling of what the actual API permits; a verified Microsoft identity alone does NOT grant execution authority.

One-off provider POST may not be retried after an ambiguous result. A governed operator reconciliation workflow using provider evidence is still required before claiming production recovery readiness. The durable claim store itself is connected to the runtime authority volume only if explicit write activation occurs.

## Vendor REST provider contracts and restrictions

Documented IT Glue API routes include organization relationships for POST flexible assets, documents and configurations, and GET organization relationship document-folder by folder ID; record PATCH requests use the provider resource endpoint. The document code only creates bounded metadata (not rich document bodies). Document folder is pre-read and verified to belong to the same organization and to be unrestricted. Flexible asset PATCH replaces all traits, so this implementation merges only safe simple scalar/list traits and fails closed for complex, credential-like, linked or restricted existing fields. Successful mock transport tests are NOT a live provider acceptance test.

IT Glue API documentation: https://api.itglue.com/developer/

## Read-access recovery — separate exact release

Live IT Glue read continues failing with OPENBAO_AUTH_FAILED. Root-managed jason-boot-recovery currently reports staged credentials ALREADY_READY without checking source freshness. Source regression 88283d358 removed the previous safe freshness check. Separate draft recovery PR https://github.com/al-teamaot-com/jason/pull/2457 restores the previously verified root-managed local-source vs staged credential comparison and narrowly scoped exact-image runtime remount. This does not rotate AppRole. If the protected AppRole itself is revoked, a further governed root AppRole identity recovery is required under issue #2228. No direct shell workaround, secret exposure, or read key reuse for writes.

## Required preproduction/provider acceptance

1. Authoritatively verify a deliberately controlled IT Glue test organization/client mapped through the existing client boundary and identity systems. Record only IDs/metadata; do not expose credentials.
2. Through root-governed provisioning, create/store a distinct write API credential and least-privilege IT Glue write AppRole. Confirm preflight and staging; no fallback to read key.
3. Execute provider-backed reads under governed requester; then one isolated approved create and update in a disposable, non-restricted test resource; verify native response shapes and independent readback, negative ACL/403, cross-client denials, idempotency, reconciliation, client matching and no collateral effects.
4. Complete security and dependency review, static tests, CI, exact immutable source revision, rollback revision/artifact and independent production health canary plan.
5. Seek a new authenticated exact-SHA production release approval under existing freeze/PMV3 rules. Do not infer release authority from engineering authorization or this document.
6. Deploy only approved isolated components and verify both IT Glue functions and unaffected autonomous ticket processing and other protected-core services. Restore freeze exactly; roll back on validation failure.

## Known unresolved limitations

- Production read AppRole authentication fails. Existing root recovery may need a privileged exact-action approval beyond code deployment.
- No live write API credential or validated test organization was independently verified.
- No provider-side create/update or production rollback can be claimed.
- Activation is tested only in source and deliberately disabled in current production.
- The optional Compose overlay must pass isolated deployment checks and exact release packaging.
- Document body editing/attachments and configuration field update other than pre-existing notes-only source adapter are separate capabilities and not yet implemented.

## Test evidence and acceptance

Focused IT Glue connector and runtime composition/source tests have passed, including read regression, core write operations, schema deny rules, separate credential paths, durable claim concurrency and restricted/cross-client records. Test data are simulated; production live write acceptance has not passed. Preserve deterministic J-102 plan fingerprints, audit proof and last known good rollback.

## Reviewed concurrent integration (2026-11-12)

Integration coordination: #2454 #2441 #2438 #2405 #2395 #2393 #2336 #2373 #2439 #2445

PR #2454 adds Microsoft Graph group-read/group-write OpenBao mappings and provider profiles and extends only the Microsoft Graph credential-input dispatch. IT Glue writes use distinct it_glue.readwrite mapping and it_glue_write provisioner profile. The changes are additive, use different secret paths and logical names, and do not overwrite one another. Preserve both scopes at merge, and re-review if either PR changes. This coordination is not an activation approval.

The exact installed rollback baseline must be re-read at release preparation; the former 690250b4 source has already been superseded in production by signed release d1b8c196. No code or production activation follows from this documentation acknowledgement.

CI event binding: The reviewed unified Integration coordination line must be present in the PR description before the source synchronization event. Re-running a job from a prior event may retain the earlier PR-body snapshot; the post-review CI run must assess the final overlap set. This does not waive any repository-hygiene check.

## November 27 — AOT controlled acceptance target and initial credential custody

The requesting Owner designated IT Glue organization 5710249, Atlantic Office
Technologies - AOT, for controlled write testing. This is a scope decision,
not an independently authenticated exact production-release receipt. AOT is a
real organization, not a disposable whole organization. Only newly designated
non-restricted synthetic test records may be created or updated in this
acceptance run; all pre-existing records, credential records, ACLs, deletes and
cross-client writes remain excluded. Verify the exact organization and a
validated client boundary through provider-backed evidence before any write.
The read-only live boundary inventory contains no IT Glue mapping for this
organization and the live governed organization capability is not registered.
Do not infer a client ID from the supplied vendor organization ID.

Root custody inspection found the existing separate IT Glue read and
configuration-notes-write identities, but no general-write AppRole. The
general-write secret must be newly supplied at a local masked credential
prompt using a distinct vendor write key; never collect it in chat or reuse a
read/notes key. The existing provisioner now applies its create-only CAS=0
contract to this exact write secret path. Do not rotate or overwrite an
existing credential on a failed first provisioning attempt. Protected source
review, exact native provisioning authorization and verified readback remain
required before use. No live provisioning or provider write occurred in this
review.

## November 27 — Owner-directed shared vendor-key successor

The Owner selected reuse of the already provisioned IT Glue API key for both
read and write while retaining distinct Jason authorization, client boundaries
and auditing. This explicitly supersedes the earlier requirement for a second
vendor key and a separate stored copy of that key for this IT Glue integration
only. It is a policy/design direction, not an authenticated exact deployment
or credential-mutation receipt.

Independent live verification resolved the existing it_glue.readonly credential
with its existing read AppRole, without disclosing a value. The historical
configuration-notes-write identity could not resolve the proposed separate
production/write secret (HTTP 403). The new general-write role does not yet
exist. Vendor write permission of the existing key has NOT been demonstrated
by a provider mutation.

Keep the existing canonical KV path and read AppRole unchanged. The dedicated
write AppRole receives read access to that exact existing KV record, with its
own policy, role, staging directory and runtime mount. Only the dedicated
writer receives the explicit it_glue.readwrite logical mapping; the default
resolver does not expose that alias. There is no fallback from the write
resolver to the read runtime identity. Use the existing governed
provider-secret lifecycle reactivate action to bind an identity to an existing
credential. Both ordinary provisioning entrypoints and direct lifecycle/CAS
value mutations fail closed for the alias; key lifecycle remains under the
canonical it_glue profile. Deactivating the write identity preserves the
canonical record and existing read identity. No second API key, key re-entry,
copy, rotation or deletion is needed. Existing active read behavior is
unchanged. Keep default production write activation disabled.

This is authorization isolation inside Jason, not separate vendor credentials:
the vendor sees the same integration key, its rights are shared and rotating
or revoking that key affects both routes. Provider-native per-technician
credential attribution remains unverified; ADR-014 continues to prohibit
credential disclosure, creation and updates. Retain J-102 exact-plan,
requester binding, validated forward/reverse client mapping, restricted-record
denials, one-shot claim and independent readback. AOT 5710249 remains the only
designated test organization; do not modify existing records. Actual vendor
write rights, exact client mapping and authorized test-record acceptance
remain to be verified. Source review does not grant production access.

### Independently verified AOT target and remaining gates

2026-11-27 governed live documentation.organization.read succeeded for
5710249 (correlation corr_mcp_e4b4d34aad6c4606adb6be019bbf554c); exact
name Atlantic Office Technologies - AOT, status Active, short-name 250.
This also proves live read access works. A matching Autotask search
(correlation corr_mcp_afa7118f76144eecba3981ca7b3ef33a) found the exact name
and companyNumber 250 at company 1156, but that PSA record has isActive=false
and the IT Glue organization reports orphaned PSA integration. Do not infer
a live PSA relationship or substitute the different active child test company.
Existing validated Microsoft boundaries and the canonical pilot documents
identify client-aot-internal as AOT's internal client. Propose that exact
internal client for the authorized IT Glue test, subject to the existing
governed boundary bootstrap and independent security review. No IT Glue
client-boundary entry currently exists; a successful vendor read does not
write or validate the boundary ledger.

The lifecycle reactivate path verifies the canonical read identity before
granting the dedicated write identity access. It verifies both identities
after configuration and rejects a changed canonical KV version. The
operation never writes the key. Production activation is not established;
independent review is required for credential and client-boundary changes.
If write-role verification fails, use only governed write-identity
deactivation/rollback; never rotate, remove, or overwrite the canonical
credential to recover the write profile.

## December 3, 2026 - current-main integration and live authorization verification

- Reconciled the existing PR #2734 source onto protected main `ee74c46847a36bf18645a81bf8f3bd8b4c13246f` in a separate engineering worktree by merging main into the existing draft history. Merge completed without conflicts; no production components were changed.
- The 17-file IT Glue delta passed `git diff --check`. A locally executed combined regression set of IT Glue connectors, J-102 writes, source identity-binding release, runtime composition, OpenBao credential/profile safeguards, and document ACL tests exited 0 (213 passing tests). These are source tests, not provider-write acceptance.
- Governed `documentation.organization.search` succeeded against the live IT Glue provider (correlation `corr_mcp_74ddb90d73174dc9b1df079a3731ccaf`), and governed `documentation.document.search` returned 28 documents in six pages for verified AOT organization `5710249` (correlation `corr_mcp_ce1c11579dfc4806b45fb72ce8e84278`).
- A governed `documentation.document.read` for an explicitly unrestricted AOT document was denied with `INFORMATION_RELEASE_DENIED / SOURCE_PRINCIPAL_EMAIL_REQUIRED` (correlation `corr_mcp_9074a7ca17ff459da04e21e5c02274c3`). This is a real identity/source-authorization dependency, not proof of invalid IT Glue read credentials. Do not disable this deny or use a caller-supplied email alias.
- Read-only host inspection found no `/var/lib/jason/openclaw/teams-identity-bindings.sqlite3` at the path specified by the standard runtime Compose source. A separate existing `/var/lib/jason/governed-ticket-shared/teams-identity-bindings.sqlite3` contains eight active email-bearing bindings. The active MCP deployment's actual binding mount/env requires independent authoritative verification; this observation alone does not authorize copying, relinking or replacing identity databases.
- The source PR intentionally implements five ordinary record create/update operations and still excludes native document sections, images, rich body editing, deletes, credential records, arbitrary provider routes and attachment writes. Current IT Glue developer documentation describes dedicated Document Sections and Document Images APIs; these remain future governed capabilities under ADR-014 rather than implicitly enabled by this candidate.
- The AOT `client-aot-internal -> IT Glue 5710249` mapping has not been independently validated in the live client-boundary ledger; no provider-backed IT Glue write, dedicated writer AppRole provisioning, activation profile, production deployment, or rollback was performed.
- Continue on this exact draft PR. Before live writes: prove the active requester binding; independently validate the exact AOT client/organization mapping; provision the separate write AppRole as a read-only alias to the canonical existing IT Glue API-key KV record using governed root custody; prepare a non-restricted synthetic test record; obtain the necessary exact bounded release/test authorization; and independently verify live write/readback, denial scenarios, audit, safety, production health, and rollback. The AOT organization is real and all existing records are excluded from acceptance mutations. Default production activation remains OFF.

## December 3, 2026 - separately gated document content and inline images

The existing draft continues to implement the original five ordinary record operations behind `JASON_IT_GLUE_RECORDS_RW_PROFILE=governed-records-v1`. A new, **separate exact-release trust profile** `governed-records-content-v2` is required before any additional document-content capability can activate. With the original v1 profile, these additions remain BUILDING and the provider adapter independently denies execution. Production defaults remain OFF.

New bounded source-only operations reuse the same existing IT Glue connector, requester authority, exact validated client mapping, OpenBao write-only AppRole mapping, J-102 immutable prepared-plan path, durable one-shot creation claims, audit logging and independent IT Glue provider readback:

- `documentation.document.section.create` - create plain-text Text, Heading, and Step sections, with server-generated escaped HTML; an optional already-uploaded inline image reference must be confirmed to belong to the same authorized document by independent provider GET.
- `documentation.document.section.update` - replace the content of an existing simple Text/Heading/Step section after a current revision/digest preflight and fresh parent-document authorization. Rich HTML, existing images and ambiguous/restricted sections are explicitly denied rather than overwritten.
- `documentation.document.image.create` - upload one bounded PNG/JPEG inline document image using validated Base64, filename and magic bytes; payload bytes are never stored in the durable plan or audit. A claim is persisted before the single permitted POST; an independent GET must confirm document/target/filename/byte-size/inline-path metadata. The provider does not expose a native cryptographic content digest in that GET, so provider-backed byte-for-byte acceptance remains an independent future verification gate.

Vendor contracts: `https://api.itglue.com/developer/` (POST /documents/:document_id/relationships/sections; PATCH /documents/:document_id/relationships/sections/:id; POST and GET /document_images). These are provider-specific adapters to Jason's existing common execution path, not new autonomous workflows or a direct API proxy.

Safety boundaries: no deletes, bulk edits, credential writes, access-control changes, rich-HTML overwrites, arbitrary external image URLs or cross-client uploads. Existing read behavior and all other provider activities remain unchanged. Protected production release, separate write AppRole and client-boundary changes are still not authorized by this source update.

Source verification on isolated worktree: expanded IT Glue+runtime regression tests pass, with explicit negative coverage proving original v1 cannot activate any content/image operation. AOT internal requester is present in the existing shared binding database with an active email-bearing identity, but governed document read still fails `SOURCE_PRINCIPAL_EMAIL_REQUIRED`; actual live runtime binding-source resolution requires independent authoritative inspection. The canonical IT Glue client mapping remains absent in the live boundary ledger. No provider write or production change was performed.

Remaining ADR-014 scope: provider-backed acceptance against a newly created AOT synthetic test record, trusted reader identity path, scoped client mapping, dedicated write AppRole lifecycle, rich content preservation and reordering, attachments other than inline images, all supported additional ordinary IT Glue resources, deletions with bounded approval and compensating recovery, and *credential operations only if the vendor's own logs and Kaseya alerting can independently attribute the authenticated requester as well as Jason*. No claimed 100% production operation until every accepted requirement is independently verified.

## December 3, 2026 - reusable bounded attachment operations (source only)

The existing draft's governed write adapter now includes resource-neutral attachment create and display-name update for documents, configurations and flexible assets, using the IT Glue provider's documented nested `/:resource_type/:resource_id/relationships/attachments` endpoints. This is **not** a second integration or a raw API proxy.

- `documentation.attachment.create` / `it_glue.attachment.create`: one non-credential parent with independently verified exact client organization and unrestricted status. Only PDF/PNG/JPEG/UTF-8 plain text files, <=4 MiB, with valid encoded content/signature and safe filenames. The provider receives Base64 content; only SHA-256/byte-count metadata enters the execution plan and audit. Durable creation claim precedes a single POST, with no automatic retry after an ambiguous response. Independent nested GET verifies attachment ID, type, and displayed name.
- `documentation.attachment.update` / `it_glue.attachment.update`: change only the displayed attachment name; pre-read exact parent and attachment, require a provider updated-at revision, compare its immutable preimage digest and recheck on execution. Deny stale, restricted, wrong-client, and wrong-parent cases. No deletion or binary overwrite.
- **New exact activation gate**: `governed-records-attachments-v3` is required for these two additional operations. Neither the original `governed-records-v1` nor document content `governed-records-content-v2` permits them; the v3 profile includes earlier bounded operations only when separately reviewed and activated. No production profile was changed.
- This does not claim byte-for-byte provider readback because the nested metadata API does not return an authoritative file digest. Production acceptance must verify content through a permitted provider content-read path when supported, or explicitly qualify the limitation.
- Vendor API specification: https://api.itglue.com/developer/ (Attachments, single-object POST and PATCH). The provider also supports attachments on credential records, but this adapter deliberately excludes those because ADR-014 requires independent vendor attribution and alerting before credentials are writable.

Local source-only regression covers valid create/rename, immutable J-102 plan tampering, scope and restricted denials, parent changes, stale preimage, no-op updates, invalid file types/contents, one-shot creation and ambiguous provider errors. No provider write, credential change, validated boundary change, merge, deployment, or production activation occurred.

Remaining before full operational RW: source review/CI, provider acceptance on an approved new synthetic record, exact validated AOT client-to-IT Glue mapping, separately governed write AppRole to the *existing* canonical vendor key, exact authenticated release and rollback controls, and unimplemented ADR-014 resource/credential/deletion acceptance. The draft stays OFF by default.

## December 3, 2026 - protected-main sync and provider-contract correction

Source-only continuation, isolated from production and other feature work:
- Refreshed protected `main` to `3843dbca7182dd81bdbddfdda29ba6b662d870dc` and merged it into this draft worktree with **no conflicts**. The newly merged main scope concerned independent Root component-readback evidence, not this connector; no unrelated work was changed.
- Independently rechecked IT Glue's current developer API contract. For `PATCH /:resource_type/:resource_id/relationships/attachments/:id`, the JSON object requires `data.attributes.id` as well as `data.attributes.name`. Earlier source lacked the ID; this revision includes it, with a test asserting the complete request body.
- The original `documentation.document.create` operation unconditionally created `is_uploaded=true`, which is not an editable native document suitable for the new section API. It now creates `is_uploaded=false`. The shared document-section/image preflight refuses existing uploaded documents and those with an unknown `is-uploaded` value, rather than attempting a mismatched section or inline image write.
- Positive/negative source tests for correct attachment PATCH body, editable document creation, and uploaded/unknown document-section denial were added. Combined focused IT Glue connector, runtime composition, trusted binding, and credential-resolution suites passed on the refreshed branch; the absence of provider-backed acceptance remains explicitly acknowledged.
- All production and vendor writes remain OFF; no boundary ledger, OpenBao AppRole, active Jason runtime, release breaker, or unrelated PR was modified.

Acceptance remains gated on a separately authenticated exact release scope with a validated AOT IT Glue boundary, the existing-key dedicated writer AppRole, bounded fresh synthetic test records, provider-backed create/content/readback and deny checks, production service health, rollback and ADR-014 requester/audit controls. This source change does not waive the remaining full CRUD scope.

## December 3, 2026 - native root-level document creation for bounded acceptance

The vendor API documents `document_folder_id` as optional on document creation. The original source unnecessarily required a preexisting folder even for a new native root document. `it_glue.document.create` now accepts either exactly `{name,request_id}` for root creation or `{name,folder_id,request_id}` for a selected folder, rejecting all other keys. A supplied folder ID is still independently read and checked against the exact client organization and unrestricted folder status. Root creation still independently reads/verifies the organization itself, uses `is_uploaded=false` for a native editable document, requires a durable one-shot POST claim, and independently reads back the new document.

Source-only positive tests cover new root creation and provider readback; negative tests cover invalid specified folder types/IDs. This change creates no provider object in production. The Owner-designated AOT 5710249 acceptance remains limited to a newly authorized synthetic record after exact release authorization.

## December 3, 2026 - provider-native readback hardening

The source-only draft now fails closed if an IT Glue document-create POST returns an uploaded document or a missing/unknown `is-uploaded` field on independent provider GET. For document create, native `is-uploaded=false` remains a required readback field rather than being silently removed from verification. This prevents claiming success for a document that could not be edited with the subsequently approved section API.

The existing shared `_existing` preflight also rejects archived, public or MyGlue records for routine metadata updates and as parents for mutation, without expanding ACL rights. New negative tests prove these conditions block writes before a provider PATCH and that failed create readback consumes the one-shot claim without an unsafe retry. The expanded IT Glue connector/runtime/composition/security regression suite passed with these changes, and `git diff --check` passed. No provider records, credentials, authority mappings, production containers or active release controls were changed.

Still blocked for operational completion: validated client-to-provider boundary, governed writer AppRole, independently approved exact release, provider-backed synthetic acceptance, restricted and cross-client negative cases, native audit attribution for sensitive records, full ADR-014 CRUD/credential coverage, and rollback verification. Keep the PR draft and production profile disabled.

## December 3, 2026 - continuous synthetic nonproduction acceptance

Added a single stateful synthetic provider contract test exercising the **existing** J-102 IT Glue writer across a complete ordinary documentation sequence: create an editable root document, create/replace safe Text content, upload a bounded inline PNG, insert its verified document-local URL into a Step, upload a PDF attachment, and rename its displayed name. The same simulated organization, document and provider state persist across operations; independent GET readback, audit redaction and one-shot creation claims are checked at every step. A duplicate request cannot create extra resources, and newly restricted documents deny subsequent section/attachment changes. This is a **deterministic synthetic test, not provider-backed acceptance or production activation**.

**Credential scope remains disabled.** Public IT Glue API documentation describes API-key authentication at account/integration identity; its logs API exposes user-id but does not establish a requesting technician's identity for every API-key action. Independent SIEM documentation confirms API-key activity does not contain individual user details. Under ADR-014, ordinary JSON API writes may proceed only after exact production authorization, but **credential creation, modification, or disclosure must remain fail-closed** unless native IT Glue/Kaseya logs and alerts independently attribute both Jason and the authenticated requester. A Jason-only audit journal cannot substitute for that condition. Do not imply that a future ordinary document-write activation enables password/credential operations.

Authoritative references: https://api.itglue.com/developer/ ; https://help.itglue.kaseya.com/help/Content/1-admin/it-glue-api/getting-started-with-the-it-glue-api.html ; https://support.huntress.io/hc/en-us/articles/56150760395539-SIEM-API-IT-Glue . Vendor attribution is a documented capability limitation; changing project governance or obtaining an approved vendor-supported attribution mechanism is separate from this PR.

Current production gates remain: zero validated IT Glue client-boundary mappings, no staged dedicated writer AppRole, explicit release profile OFF, no live synthetic provider write/readback/rollback acceptance, and unimplemented high-risk/bulk/delete resource operations. No production writes or changes to unrelated work were made.

## December 3, 2026 - existing configuration notes adapter integrated under v4

The already tested source-only `ItGlueConfigurationNoteUpdateConnector` is now reused by the **same** governed IT Glue J-102 writer rather than adding a second integration. Canonical `documentation.configuration.update` is exposed **only** when the separately reviewed `JASON_IT_GLUE_RECORDS_RW_PROFILE=governed-records-notes-v4` profile is active. The earlier five-operation v1, content v2 and attachment v3 profiles remain unchanged and independently reject configuration-notes write attempts. The original standalone notes-only profile continues to be recognized solely by its preexisting source-only adapter; the consolidated writer additionally requires its own v4 gate and trusted requester/client mapping.

The new path accepts exactly one configuration ID and bounded `notes` text, requires an unrestricted/unaltered non-public non-archived configuration in the exact validated client organization, binds original notes hash and revision to the J-102 plan, performs at most one PATCH, and independently verifies provider notes readback. Raw notes and keys remain outside the immutable plan and audit. Regional IT Glue API destinations (US/EU/AU) share the main writer's fixed allowlist; arbitrary hosts are rejected. Focused tests prove positive update, v1/v2/v3 denial, restricted/public/archived/MyGlue denial and EU/AU routing.

No new service or provider connector was deployed. General document, image, attachment and notes writes remain disabled in production. The exact protected release, validated organization mapping, separate writer AppRole, synthetic provider write/readback acceptance and ADR-014 sensitive-resource audit limitation remain outstanding.


## December 3 — MSA-only customer authority is a mandatory runtime gate

Source-only current draft #2734 now defines `CurrentMsaClientVerifier` as a
provider-neutral, deny-by-default port in the existing
`ValidatedClientItGlueWriteAuthority`, and exposes the same gate via
`build_it_glue_write_invoker(msa_verifier=...)`. When an Autotask customer
client_id is numeric, **no IT Glue record mutation may proceed without a
current positive verification of the exact customer-to-organization pairing,
its active MSA contract, active/clear account state, and the independently
read native IT Glue PSA sync**. A missing gate, expired agreement, changed
provider sync, verification error or wrong organization fails closed.

The same project's isolated Grafana MSA mapping draft PR #2944 exposes
`MsaEligibleBoundaryReader.verified_msa_client(client_id, itglue_org_id)`
as the concrete read-backed provider gate. The original AOT internal pilot
`client-aot-internal` remains a distinct, explicitly validated exception
and is not treated as an MSA customer. Arbitrary nonnumeric client IDs are
denied.

**December 3 — source composition wiring completed (NOT DEPLOYED):** The
original J-102 runtime composition now calls
`current_msa_write_gate_from_environment()` only when the exact IT Glue
write profile is active. Its `active-contract-psa-v1` optional gate resolves
the separately reviewed MSA policy and provider-backed
`MsaEligibleBoundaryReader` from mapping PR #2944 and injects that port into
the existing `ValidatedClientItGlueWriteAuthority`. Only the existing
Autotask and IT Glue read AppRoles are accepted; the verified native
provider PSA numbers, status UDF, active MSA dates and reverse mapping must
agree at **every** customer mutation. The verifier never borrows the write
credential and cannot write or approve a mapping. The new *optional* Compose
file `infrastructure/jason-runtime/compose.it-glue-msa-gate.yaml` binds only
one read-only policy file and explicit reader service identity; no new
container/service or altered default runtime.

Without the gate, **numeric customer writes are still denied**; the original
separately authorized `client-aot-internal` pilot remains distinct and
never becomes a customer MSA exception. With the gate activated, missing
source, policy, AppRole, provider read, current MSA, active Autotask account
Status UDF, PSA sync or exact mapping causes a hard denial, not fallback.

Live AOT Autotask Company reads independently confirmed `Status` UDF
`Active` for active managed clients and `Credit Hold` for an inactive
on-hold customer; that existing provider-owned field is now configured as a
positive customer account status attestation rather than relying on the
nonexistent top-level `creditHold` field. This must remain under the
existing Autotask billing-account maintenance rules. It is not a claim
that an independent accounting provider has cleared an account.

**Cross-PR integration coordination (reviewed #2944):** The matching source
now provides the canonical `documentation.organization.mapping.create`
J-102 invoker, current MSA/PSA reader, and original signed Teams grant
verification. Owner and provider-writer identities remain distinct: an
explicitly enrolled Jason service principal requests and executes the exact
client-bound operation; the Owner approves it through authenticated Teams.
The two draft branches were merged only into an isolated temporary
worktree and their combined regression suite, real issuer/card and
source-level authorization checks passed. Both branches remain separate
and unmerged; no production containers or credentials were changed.
`Integration coordination: #2944` is also recorded in this PR's
metadata for Jason's active-overlap CI gate.

**Unresolved production release controls:** the protected native Release
Manager reported current policy `owner_reviewed` on December 3, which is
**not** an exact candidate approval. A separate root-managed IT Glue WRITE
AppRole is still absent, current runtime write profile remains OFF, the
customer mapping source is not installed, trusted Grafana Owner identity
forwarding is OFF, and no live provider mutation/readback or rollback
acceptance has occurred. An independent root-policy desired-state SHA
drift in the PMv4 ticket-core CI belongs to the upstream root-policy
workstream; do not rewrite its expected root hash as an IT Glue shortcut.
Source tests and a draft PR never confer operational authorization.
