# JSON administration ingress, consumer proof and thread ownership

Date: 2026-11-29
Scope: source preparation in `engineering/json-playbook-governed-admin-20261129`. This note does not assert live installation, Owner approval, provider authority, playbook acceptance or operational readiness.

## Existing request surface

The existing `execute_governed_capability` method recognizes `playbook.json.manage` as a request for the shared signed Owner plan. Its operation-specific allowlists accept only identifiers, an optional exact document fingerprint, a finite duration, or a revocation reason. Supported operations are `activate`, `retire`, `promote`, `revoke_promotion` and `promote_and_activate`. The last operation requests the exact promotion and activation pair in one plan.

The existing activate/retire wrappers use that same request helper. Canonical Owner authentication runs before workflow access. The helper rejects arbitrary proof, signed-context, approval flags, before-state and effect material. The Runtime derives exact immutable document, selection, contracts and state. Absent enrollment rejects without a direct registry fallback. Legacy `autonomy_admin` promotion and its CLI now reject before opening a store; an `--approved-by` string cannot supply a signed decision.

The requested plan leaves registry and promotion state unchanged until the original signed decision and consumed child claim pass the existing verification pipeline. The lifecycle/promotion stores and provider execution boundary remain separate.

## Selection and actual consumer readback

Explicit `JASON_REGISTERED_JSON_SHADOW_POLICY` configuration is preserved. Otherwise the existing fixed Root file is selected only if present, including a dangling link that must subsequently fail custody validation. Enabled JSON administration rejects any non-null effective path different from `/etc/jason-owner-release/coordinated-readback/registered-json-selection-policy.json`.

A process that captured no effective fixed path cannot gain selection authority merely because a file appears later. Its workflow selection loader denies until governed recompose/restart loads that path. Retire/revoke do not require current selection eligibility.

The existing Runtime and MCP `/healthz` routes report the same cached application's `json_playbook_admin_enrollment` probe. Alongside loaded/current administrative and shared approval policy fingerprints and exact contract tokens, it exposes `effective_selection_path`, `required_selection_path`, `selection_status` and `selection_bindings_sha256`.

Selection proof remains available while administration is inactive, allowing independently governed selection publication before action enrollment. The semantic digest hashes the complete validated entries, ordered by playbook/client/target, with sorted read capabilities and canonical JSON keys. Missing or different effective paths report `not_loaded`; invalid fixed policy reports `unavailable`. No custom-file fallback or second application composition creates readiness.

## Shared issuer thread correction

The actual MCP 2.x SDK invokes synchronous tools through `anyio.to_thread.run_sync`. Its async health route may initialize the cached application on another thread. Runtime deliberately retains its single-thread HTTPServer and same-thread maintenance loop.

The new JSON integration therefore retains paths, not startup-owned SQLite connections. `OperationBoundStore` opens the existing concrete store in the thread performing each bounded operation and closes it afterward. Nested registry checks, promotion commit and receipt readback reuse the same transaction-bound connection while `JsonAdminRegistry._atomic_change` holds the existing registry writer lock. This preserves the registry-to-promotion lock ordering and original store CAS/audit behavior.

An actual SDK request regression also exposed the same ownership defect in the shared `SQLiteApprovalRequestRepository` used by the universal issuer. `OperationBoundApprovalRequestRepository` now adapts that unchanged repository at the existing universal composition point. Its original pending transition, decision receipt and compare-and-set transactions are unchanged. This correction serves both exact-authority and JSON plans. No `check_same_thread=False` flag, new approval engine or new persistent store was introduced.

The composition recovery map covers both authority grant actions and JSON administration in mixed plans, preserving existing native/other readback ports. Historical callbacks remain typed, read-only and bound to original consumed claims and atomic effects.

## Verification and required workflow coverage

The final focused commands produced 39 passing Runtime/composition/actual atomic-decision race tests and 75 passing MCP/SDK-thread/authority/CLI/read-only tests. The SDK test issues on a worker thread, executes the original signed plan on the Runtime thread, and reads original receipts from another worker without replay. The shared repository race proves one winner across two competing clicks and verifies every connection closes on its owning thread.

Evidence, exact argument vectors/environment overrides, JUnit, source hashes and earlier failure logs are retained in:

`/srv/jason/archive/engineering-artifacts/json-governed-admin-20261129.cb59qxfn/surfaces/`

`validate.yml` already runs the complete Runtime test directory. The existing security regression job now explicitly includes the MCP JSON surface, legacy promotion denial and affected PMv4 read-only suite beside its authority ingress tests. No additional CI job was added.

Source review also confirmed that the generic card detail chunking checks the total fact/byte budget before retention or delivery, preserves all exact argument content, and uses the existing renderer without truncating facts. Live activation and final operational acceptance remain separately governed and unverified by these source tests.
