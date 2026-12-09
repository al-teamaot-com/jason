# IT Glue full CRUD — governed release preparation

Date: 2026-12-09. Tracking: [#3041](https://github.com/al-teamaot-com/jason/issues/3041).

**State: engineering preparation; no production activation or provider-backed acceptance is established by this document.** The Owner authorized implementation, disposable-record testing, and preparation through the existing governed release process. An exact production release still requires the effective signed Teams Owner decision and native admission controls.

## Scope and existing integration

Extend the existing IT Glue governed writer and its capability registry. Retain the existing read connector, regional API configuration, canonical vendor key, dedicated writer AppRole, J-102 prepared-plan approval, durable mutation claims, client-boundary ledger, audit sink, and release controller. No additional service, database, credential store, connector, or approval mechanism is required.

The new source activation profile is `governed-records-crud-v5`. Profiles v1–v4 retain their existing operation sets; choosing an older profile must not activate a delete or account-wide schema mutation. Source registration is not operational enablement.

| Resource | Existing operations retained | Missing governed operations in this extension |
| --- | --- | --- |
| Documents | Read/search; create/title update; section content creation/update through existing capabilities | Exact document delete; strengthened integrity and verification where necessary |
| Flexible Assets | Read/search; create/update through existing writer | Exact record delete; preserving unrelated traits during update |
| Flexible Asset Types | Read/search | Create, metadata update, exact delete |
| Flexible Asset Fields | Schema discovery through existing type reads | Create, update, exact delete through the same governed writer |

Schema operations affect the shared IT Glue account, rather than only the organization associated with a request. Require independently verified account-wide requester authority and the existing exact approval; an organization write grant alone does not establish schema authority. Keep secret/password handling outside this change under ADR-014.

## Release integration and parallel work

Source baseline of the isolated CRUD branch: `837cd961333435ec2e3722fdf8797216223b7c57`, branch `feature/itglue-full-crud-20261209`. This is an engineering baseline, **not a verified production rollback revision**.

Source is published in [draft PR #3044](https://github.com/al-teamaot-com/jason/pull/3044), where the exact reviewed head, Git tree and hosted checks are recorded. The branch was reconciled with protected main `671477fec087421762438ba0111ed189daef9193` using an explicit merge parent to satisfy the existing ancestry gate. Main's two already-protected QuickBooks review-pointer/documentation changes were retained byte-for-byte. The PR delta remains the same 19 IT Glue/integration/test/release-plan files; protected main is not a substitute for the actual production baseline.

Protected main subsequently advanced to `86905aa9f438c56b234a09d67a68cc120554fb51` when the independent #3039 finance dispatcher merged. This branch retains that five-file protected change unchanged through a second reconciliation. Its optional auxiliary-maintenance additions do not change IT Glue registration, writer construction, invoker registration or existing reads. Current-head CI must include this ancestry; a successful earlier head does not replace that gate.

[PR #2955](https://github.com/al-teamaot-com/jason/pull/2955) was inspected on December 9: open draft, head `9cd98e95d739802e0f106d60bddcae5044c6aaf0`, three changed files, not mergeable at that observation. It prepares the v4 writer activation in the existing coordinated host controller. Its exact v4 scope cannot authorize v5 CRUD automatically.

The existing branch already contains independent mail-read activation changes to `extra_mount_required`, `config_fingerprint`, native argument construction, and live configuration verification. This CRUD branch reconciles #2955's narrow writer hook with those shared functions without importing the historical controller snapshot or modifying the mail-read path. Its source descriptor selects v5 explicitly; the parser continues to accept v4 with its original Runtime-only target. V5 requires both existing `jason-runtime` and `jason-mcp-pilot` targets, because MCP constructs a separate runtime application and must load the new registry, client-context selector and writer itself. The resulting configuration fingerprints and target scope differ, so an old v4 approval cannot stand in for the new release. This is the proposed source successor for the conflicting three-file activation delta in #2955; #2955 itself is not edited, merged, closed, or declared deployed by this preparation. Its independent admission gates remain applicable. Review both scopes together before source integration and run both activation suites.

The seven-day active-overlap review also inspected these independent branches, without importing their unmerged source or authority:

- [#3045](https://github.com/al-teamaot-com/jason/pull/3045), re-reviewed at head `410fde5a62539ae60ce89ff96a138353ad343054`, shares only the coordinated host helper. Its Lori-only finance-mail helper/constants and activation-selection branch can coexist with IT Glue's later bindings. Future integration must preserve its exact Runtime-only finance scope, tenant/service-principal pins and duplicate-key rejection, and this branch's V4/V5 target, credential and shared-storage checks. Reconcile insertion conflicts explicitly and run both activation suites plus native/mail regressions before any reviewed Root successor. The earlier head `3137a3e27f86c0c3bdc0ee2bb2a1349bc9d52f91` is historical review evidence only.
- [#2541](https://github.com/al-teamaot-com/jason/pull/2541), head `36ac27ee5d00e93c325d7ea4d6a8c774e6ac0040`, is the older 716-file Autotask Bundle branch. Its five overlapping IT Glue files match this branch's original baseline byte-for-byte. Preserve this incremental CRUD work; do not replace files with older copies. Its independent MCP membership-result additions must later coexist with the current licensed-Owner Product check and new client selector. Preserve #3025's newer coordinator-only receipt rule in the shared host file. That branch's source and native Autotask acceptance remain separate.

The governed writer activation contract remains:

- Include identical `config/integrations/it-glue-governed-write-activation.json` bytes in each signed Runtime/MCP projection's exact changed-file inventory for v5. Missing or differing projection configuration denies admission.
- Use exactly `jason-runtime` and `jason-mcp-pilot` for v5, a non-standing schema-3 signed coordinated release, and `provider_writes_allowed=false` during promotion. The existing v4 profile continues to admit only `jason-runtime`.
- Admit only the reviewed profile and the two read-only mounts from `/run/jason-runtime-credentials/openbao/it-glue-write/{role_id,secret_id}` to `/run/jason-secrets/openbao/it-glue-write/{role_id,secret_id}`.
- Independently check credential-file custody, no conflicting or duplicate mounts, source configuration, exact native arguments, expected configuration fingerprint, and actual configuration readback.
- Verify that Runtime and MCP use the same existing durable mutation-claim storage backing and validated authority/boundary sources. V5 host admission resolves the longest bind covering `/var/lib/jason/authority/itglue-create-claims.sqlite3` in each container, requires a unique read/write directory bind, and compares the canonical mapped host path and parent directory device/inode. Missing, ambiguous, shadowed, read-only or different backing is denied. A database not yet created is allowed only when its shared parent mapping exists; the runtime guard checks the database inode. No storage mounts or defaults are added by activation.
- Reject simultaneous unrelated activation. Preserve QuickBooks, ticket processing, mail reads, Teams, and other production components.
- Complete normal protected-source admission and the installed Root release path. No manual Compose invocation or direct provider-key fallback substitutes for it.

The installed Root controller's attested file closure must contain the reviewed writer hook before it can execute this activation. A new Runtime image cannot change the installed host verifier, and this source amendment is not its own Root authorization. Disclose the exact installation behavior in the bounded work-package and use the existing native release/install infrastructure; no separate approval service is proposed.

**Verified governance boundary:** the installed original signed-Teams `coordinated-controller` route is operational and independent of initial Root first-trust. However, `pmv4_objective_controller_upgrade.profile_for` at verified live source `7bfe76d086a9cb12d3b940e1b71cf0e4a28904fa` describes a controller repair and explicitly excludes policy expansion. The IT Glue hook adds accepted activation configurations, including v5, the writer credential mounts, and the Runtime/MCP combination. It cannot honestly be installed under that unchanged repair-only approval. Establish the specifically governed, accurately disclosed admission for this exact IT Glue activation-policy extension before requesting or consuming an execution approval. Merely replacing two files or obtaining a later Runtime promotion approval does not resolve this contract mismatch.

The first-trust predecessor work under [#2849](https://github.com/al-teamaot-com/jason/issues/2849) and [#3033](https://github.com/al-teamaot-com/jason/pull/3033) is therefore **not a demonstrated universal prerequisite** for IT Glue. This corrects the earlier preparation assumption. Neither that workstream nor the installed repair contract is bypassed or changed here. The candidate's absence from protected-main history is a separate source-admission gate.

### Observed native baseline and unsigned installation delta

The installed Root worker's existing `--verify-only` returned `native_approval_worker_verified`, source `7bfe76d086a9cb12d3b940e1b71cf0e4a28904fa`, policy digest `a53234e9881b4c7bf2be342d2e43b07a92e04f3189bf737544f0fdb572e329e7`. Its existing terminal-transaction preflight also passed for `release-cf1d171d3b639416`, scope `c951cb61584d74bb31045d0551daa5dd69b18be8912dc37cc11d6d4f469409e5`, release-policy digest `057d99dad97a7bcfc9fda90397f06f8850f8f22a6779e1c164af09d5866805b9`. These were read-only native checks, with no new offer, approval, staging, recovery, service change or provider mutation.

Independent native readback verified these actual production identities:

| Component | Source revision | Image ID |
| --- | --- | --- |
| Runtime | `cf1d171d3b63941688b0d7a44713a5d9cf1ece54` | `sha256:290c4c39b1f62d26cc5fcd5dd141d182d08b35fcc4c4cb44a05b1df8db6c745f` |
| MCP | `7e8343cfe246419217a9e73b22030c6be1757538` | `sha256:b2ac0e40c03f75a6c49226af30abe6d77d6b23a63782f184aa465142be06745b` |

The corresponding container IDs were Runtime `2d6de76858679546bc25ead6f8ec1ef8c03016ae762a038e06981d5166b9e782` and MCP `03c84f89b0fc42bb5cbeab7ff7eb913dc44a09352ad9753fb50fb021a0235bf7`. Revalidate these at sealing and execution; this observation does not authorize replacing them.

The live controller bytes match protected Git source `9801571003a8004ee37741b93f2f96d8adae6984`. The policy's installer source `92719c6303f633879dbd384e06829b193dad20ea` has different host bytes and must not be mistaken for this rollback. The existing pure two-file planner, exercised locally with the observed public policy metadata and matching Git before-image, verified this **unsigned file-delta preview**:

| File and mode | Observed before SHA-256 | Proposed after SHA-256 |
| --- | --- | --- |
| `/usr/local/lib/jason/scoped-backport/tools/scoped_backport_coordinated_host.py`, `0444` | `923ac4e69685c3778a6b2e12a89b600eaa5b7e83bdf67afefe407672ac9f0517` | `d1da4d60eb3451c9581865155c3b8517da83f99802611f84ccfe4ffe3e0f630b` |
| `/etc/jason-owner-release/scoped-backport-coordinated-installed.json`, `0600` | `636d59c0c8948ff37d14d169bdf794b0e629c2269d527e7fdf25648f17f6f953` | `5b14806f96c1e667457fbe80eca0d9515cdfaea6f29118aec064d666b7a565aa` |

The proposed policy bytes change only the pinned host-file digest. The host's accepted activation behavior expands as disclosed above, so this mechanical preview is **not admitted by the existing repair contract**. It is not an execution manifest, approval or installed state. Final source admission, the correct governed contract, exact artifacts and current rollback still need binding before production effects.

## Credential and boundary prerequisites

The November 27 successor in [IT Glue Governed Record Writes](IT-Glue-Governed-Record-Writes-20261112.md) controls credential setup:

1. Verify the existing canonical read identity without exposing its credential.
2. Inspect the existing dedicated writer AppRole/policy binding to the **same canonical IT Glue key/KV record**. Use the existing provider-secret lifecycle `reactivate` operation only if needed and normally authorized. Keep the read AppRole and key unchanged; do not reprovision already valid custody merely because the ordinary account cannot inspect its protected directory.
3. Verify both identities and the unchanged KV version. Stage the writer identity through existing governed custody. `it_glue.readwrite` must have no read-identity fallback.
4. Validate the exact forward and reverse boundary `client-aot-internal` → IT Glue organization `5710249`, Atlantic Office Technologies - AOT, through the existing ledger. A successful organization read is not a validated mapping or write grant.
5. Verify the authenticated requester, current capability-specific authority and approvals. The regular licensed Owner approves; Jason's service identity performs provider mutations.

For v5 record requests, the existing MCP execution path consumes the exact `jason_client_id` control argument only when the trusted capability registry opts into that selector and requires client isolation. It does not forward the selector to the provider, change the authenticated binding, create grants, or infer permission. A client-bound requester cannot select a different client. The normal authority evaluation and exact approval retain the selected client throughout execution. Account-wide schema requests remain unscoped and require an account-scoped schema grant. Existing read or other-client grants cannot authorize the write.

Numeric managed-customer boundaries retain their separately configured active-MSA/native-PSA verifier. This AOT disposable pilot does not enable customer writes or change [#2944](https://github.com/al-teamaot-com/jason/pull/2944).

Provider credential permissions are **unverified for writes** until each relevant operation succeeds through the governed integration. An API key's successful GET, a staged AppRole, source tests, or a registry entry does not prove its mutation rights.

### Live read-only observations during preparation

These are observed operational facts, separate from simulated source tests. No IT Glue provider mutation, credential change, production deployment, or live capability activation was performed during this preparation.

| Observation | Result |
| --- | --- |
| Current authenticated Jason caller | `verified_licensed_jason_owner`; live status was healthy and used the central orchestrator |
| Effective production release route | `signed_teams_owner_only`, with Teams required and the Root-custodied deployment policy current |
| Live IT Glue write registry | No IT Glue writes enabled; discovery still exposed working document read/search |
| AOT client boundary | Exactly one IT Glue provider row: `client-aot-internal` → organization `5710249`, status `validated`, validated December 3, 2026; not offboarded |
| Existing document read | Document `10150745` read successfully; correlation `corr_mcp_4dd7fc93be5a489492a4b6740d5b1cf5` |
| Existing document search | Succeeded in organization `5710249`; correlation `corr_mcp_1f571b6fa78442078bbfe9fe6dd5e70e` |
| Existing Flexible Asset Type search | Succeeded, returning enabled type `244804`; correlation `corr_mcp_2cf47dc1c5354aec935c3a7559620b72` |
| Existing Flexible Asset search | Succeeded with an empty result for organization `5710249` and type `244804`; correlation `corr_mcp_07c502dd76434176ab8daeb7395e5d63`. This does not establish an exact asset-read test. |
| Dedicated writer credential custody | Later authorized Root read-only metadata verified both `role_id` and `secret_id` are present, regular non-symlink files, UID/GID 1000, mode `0400`, one link, beneath a Root-owned `0700` directory. This supersedes ordinary-account `PermissionError`. Credential bytes were never read; alias/key-version equivalence and provider mutation rights remain unverified. |
| Shared durable claim storage | Both components run as `1000:1000` and bind the same `/var/lib/jason/authority` directory read/write. Its parent is UID/GID 1000, mode `0700`, device/inode `66306:10261836`; the claim database does not yet exist. V5 permits this first-use state and adds no mount. Neither component has an IT Glue write profile enabled. |
| Existing ticket worker | Fresh complete scan and running heartbeat observed; no worker or parallel workstream was modified |

The current validated AOT mapping corrects the older investigation's zero-mapping assumption. Requester-specific documentation write grants were not established by the available readback; inspect effective inherited and exact grants through the existing authority service before acceptance. Do not create authority merely to make a test pass.

## Product Champion configuration

The reusable type and field capabilities support a Product Champion template as ordinary IT Glue configuration. Discover the existing type and owner records first; create a type only if the intended type is absent. No product names, people, workflow schedules or client mappings are hardcoded in the implementation.

Use one product-name/title field as the minimal required identifier. Keep primary owner, secondary owner, responsibilities, objectives, procedure/documentation links, last/next review, improvements, lessons learned, onboarding/offboarding standards, risks, opportunities and future priorities optional. Standard Text, Textbox, Date and supported Tag fields cover these values. Lindsey and Adam are record values or independently resolved owner references, rather than separate code paths or mandatory assignments. Populate actual product ownership from authorized business data; this engineering preparation creates no real product records.

## Disposable acceptance sequence

Use a unique test prefix and request IDs within the approved execution scope. Every target below is newly created for acceptance. Existing AOT documentation and all real client records are excluded. Record exact IDs immediately so later failures can be reconciled without creating duplicates.

| Step | Required observation and evidence |
| --- | --- |
| Discover | Independently read the authorized organization, enumerate relevant existing document names/folders and Flexible Asset Types, and resolve one exact target or reject ambiguity. |
| Type create | Create a uniquely named disposable type with a minimal required identifier and optional responsibility/owner/review fields; independently read type and field definitions. Record account scope, type ID, URL if supplied, request ID, plan and audit references. |
| Type maintain | Add an optional field and update safe metadata. Independently verify the intended schema and unchanged unrelated definitions. Reject destructive/incompatible changes when instances or references exist. |
| Asset create | Create one disposable asset in the approved organization using that exact type; independently verify each intended value, record ID, organization ID and provider URL if available. |
| Asset update | Change one trait while retaining unrelated scalar and supported reference values. Independently compare retained values and intended updates. Reject stale preimages and unsafe/unrepresentable traits before dispatch. |
| Document create | Create one uniquely named native document in the approved organization/folder. Independently verify its identity, native-document state and applicable metadata. |
| Content update | Use existing section create/update capabilities for document contents; verify raw content by a separate GET. Update the title and verify content and unrelated metadata remain intact. |
| Negative authorization | Prove absent write authority, absent/invalid exact approval, wrong client or organization, changed target, restricted records, and insufficient account-wide schema authority are rejected before mutation. |
| Retry/conflict | Prove duplicate create intent and replayed destructive intent cannot dispatch twice; changed preimage, uncertain provider outcome, or mismatched readback is explicit and fails closed. |
| Asset delete | Bind the exact newly created asset ID and explicit delete intent to the runtime approval. Require a successful provider response, a fresh GET returning genuine 404, and a successful control read proving the access path remains valid. |
| Document delete | Bind the exact newly created document ID and explicit intent. Use the documented collection DELETE with one ID only; verify absence and access-path health independently. Preserve and check child/link impact before dispatch. |
| Field/type cleanup | Delete only explicitly approved disposable definitions after verifying no remaining instances, dependencies or protected references. A real linked record must never be deleted merely to make schema cleanup succeed. Verify the expected absence through independent reads. |
| Regressions | Read existing authorized IT Glue records through unchanged read capabilities; verify live registry names, callable routing, audit evidence, production health, ticket continuity and representative unaffected operations. |

Unit/integration fixtures use synthetic in-memory or temporary local records. Label their evidence **simulated provider**, never live IT Glue. Live acceptance remains pending until recorded actual provider IDs and independent readbacks exist.

Delete approval is per exact target and intent through the existing authority path. The Owner's development authorization does not cause an approval flag or a successful read to manufacture runtime deletion authority. If a multi-call operation partially succeeds, preserve created IDs and mutation evidence, report the partial state, and reconcile before another effect; do not silently retry or clean up unapproved targets.

## Provider limitations and governed alternatives

The [official API reference](https://api.itglue.com/developer/) documents the following constraints:

- Document deletion is a collection operation with an explicit one-ID array, not a documented `DELETE /documents/{id}` operation.
- Flexible Asset PATCH replaces `traits`; safe updates must preserve unrelated values. Expanded Tag read values need the supported write representation. Reject unrepresentable sensitive/Upload values rather than erase them.
- Flexible Asset Type PATCH rejects relationships. Maintain fields through their field-specific endpoints.
- Folder placement is available at document creation; it is not a documented ordinary PATCH field. Any later relocation needs an independently supported governed operation.
- No documented atomic ETag/If-Match, provider idempotency-key, or API restore mechanism was established. Revision/fingerprint preflight, single-dispatch claims and independent readback reduce risk but cannot eliminate an external writer's race between GET and PATCH.

The vendor's [type-maintenance guidance](https://help.itglue.kaseya.com/help/Content/2-using/flexible-assets/how-do-i-edit-delete-disable-or-enable-flexible-asset-types.html) explains that deleting a field permanently removes its values. Preserve existing schemas through additive optional fields or safe metadata edits; when a breaking migration is required, prepare an exact impact-reviewed migration using the same governed capabilities. A type in use or referenced by another type cannot be silently forced away; disabling it through an approved supported metadata operation is a governed alternative where appropriate.

The vendor documents [Activity Log recovery](https://help.itglue.kaseya.com/help/Content/2-using/miscellaneous/restoring-deleted-items.html), but this does not establish reversibility for these API deletions. Do not promise API soft-delete or automatic recovery. A governed human recovery procedure may be used only after verifying that the particular deleted resource is recoverable.

The current writer intentionally rejects deletion when attachment, image, child-document, linked-record or sensitive-trait impact cannot be proven empty. It also rejects unsafe edits to populated or referenced schemas and unsupported sensitive/Upload trait rewrites. These are implementation safety bounds, not claims that the vendor lacks those operations. If such a record must be changed or deleted, preserve it and prepare an exact impact-reviewed operation using supported existing controls; do not report that request as completed or silently remove linked data. This first acceptance uses native text documents and newly created ordinary disposable assets/types within those bounds.

## Evidence required before the release decision

These fields are intentionally unsealed at engineering preparation. A missing value blocks production admission; it is not permission to substitute the branch tip, an old approval, or a guessed rollback.

| Evidence | Current preparation state |
| --- | --- |
| Exact final source SHA and protected ancestry | Engineering source and current-main ancestry recorded in PR #3044; final production projection and artifact scope not yet sealed |
| Complete production-baseline-to-candidate inventory and scope digest | Not yet sealed |
| Exact immutable runtime artifact/image digest | Not yet built or admitted by this document |
| Focused test and existing-read regression evidence | 757 combined local cases passed; clean CI dependency verification passed 632 selected cases; associate this source evidence with the final published candidate |
| Independent provider-write/security review | Independent implementation/security review completed with identified defects corrected; final MCP/release review found no material defect. This is agent source review, not a human release approval. |
| Installed Root controller closure includes reviewed activation hook | Current native verifier/terminal preflight pass; an accurately admitted activation-policy extension is required because the existing repair-only contract excludes it. No Root hook was installed. |
| Production-equivalent isolated preproduction evidence | Not established by source-only tests |
| Canonical key version and dedicated writer AppRole verification | Protected writer-file custody verified; canonical alias/version and provider mutation permissions still need governed verification |
| Validated AOT forward/reverse boundary and requester grants | AOT mapping present and validated in current readback; effective write grants and execution-time mapping must still pass existing authority checks |
| Rollback source/image/container identity and readiness | Current native component identities and matching controller before-image captured above; exact release projection, artifacts and rollback rehearsal remain unsealed |
| Exact signed Teams Owner decision | Pending complete immutable release/work-package |
| Provider-backed acceptance and audit references | Pending; no actual disposable IDs recorded here |

The immutable work-package must disclose the existing Runtime and MCP targets, exact source/artifacts/configuration, new delete/account-wide schema authority, credential mounts, organization test boundary, approved test/cleanup effects, expiry, risk, rollback, and bounded retries/recovery/verification. Preserve incident hold, breaker, protection, native release lock, current health and independent admission. One valid unchanged decision covers its disclosed scope; it does not authorize different artifacts or targets.

### Source activation regression evidence

The combined source run passed **757 tests, zero failures/errors/skips**, covering all IT Glue connector tests, provider resource adapters, runtime registration, information authority, J-102 argument binding/replay, MCP client selection and existing generic/Microsoft-group/read/discovery contracts, and the release suites below. One test-runner deprecation warning was emitted; no product test failed. A separate clean scratch environment with only the CI-declared pytest, cryptography and jsonschema dependencies passed **456 IT Glue/orchestration cases plus 176 release cases**. These are overlapping confirmations, not additional distinct acceptance cases. CI workflow triggers now include the new files and preserve existing check names.

The first hosted CI run passed the CRUD cases but exposed two positive release fixtures that depended on the test account being UID 0 or 1000. The correction changes tests only: the two disposable credential paths explicitly model Root ownership while retaining actual mode/type/link/size/inode metadata. An additional UID 1001 negative case checks the unchanged production custody rejection. All **41 targeted activation cases** then passed under a deterministic nonroot-file-ownership simulation. An independent review accepted this correction without changing any production authorization rule. Final hosted results belong to the exact successor PR head; an earlier failed run must not be presented as a successful run.

After reconciling protected main `86905aa9f438c56b234a09d67a68cc120554fb51`, **8 targeted composition/auxiliary-dispatcher cases passed**. Those checks confirm the newly inherited protected finance change while preserving the IT Glue composition. They do not activate the finance dispatcher or establish a new provider acceptance result.

On December 9, the reconciled activation hook passed **176 local source tests** across `test_it_glue_coordinated_release_activation.py`, `test_scoped_backport_coordinated_host.py`, `test_scoped_backport_coordinated.py`, and `test_mail_read_same_image_scoped_release.py`. These tests use disposable files and simulated native facts, without provider calls, Docker activity, or approvals. They cover distinct v4/v5 selection and configuration fingerprints, exact target scope, identical v5 descriptor bytes in both required projections, shared read/write claim storage, unsafe credential-file metadata, duplicate/malformed configuration, conflicting activations/mounts, native argument preservation, and existing mail-read/native release regressions. This pre-commit evidence must be associated with the final reviewed source before release; it is not live admission or provider acceptance.

The MCP selector and existing generic execution/Microsoft group regression suites passed **62 local cases**, including 18 new selector cases. The new cases call the production authority evaluator through the actual MCP execution path and existing approval handoff, using disposable identities/grants and simulated authentication/delivery. They verify exact execute grants, rejection of read-only/missing/other-client grants, preservation of bound clients, account-scoped schema authorization, and selector removal from provider arguments while retaining it in the approval plan scope. They request no real approval and perform no provider mutation.

## Rollback and completion

Use the existing native rollback to the independently verified original Runtime and MCP images/configurations, preserving all unrelated targets and the read identity. Disable/deactivate only the writer identity/profile through existing controls when required; do not rotate or remove the shared vendor key. Runtime/MCP rollback does not undo provider mutations. Exact known disposable record cleanup remains separately bound to the approved plan and its live preconditions; retain uncertain effects for reconciliation.

Completion requires actual governed document and asset create/update/delete readbacks, authorized type/schema maintenance, negative authority/client tests, audit receipts, live registry visibility, and functioning existing reads. Report source implemented, tested, merged, deployed, and operational as distinct states. A completed deployment without these outcomes is incomplete.
