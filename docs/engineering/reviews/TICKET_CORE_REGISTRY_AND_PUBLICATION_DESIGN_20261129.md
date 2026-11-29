# Ticket Core: retained registry alignment and external publication design

Status: source design only. No action in this document is installed or admitted. The shared provider drain, local-completion fence and producer provenance are now implemented and documented in `TICKET_CORE_RETAINED_DRAIN_20261129.md`; their independent review and exact trust admission remain required. This note does not authorize a production pause, database copy, new action registration or policy publication.

## Verified starting state

Read-only Docker metadata shows that Runtime, MCP and Ticket Core already use `/var/lib/jason/ticket-core/autonomy-operational-work.sqlite3` and `/var/lib/jason/ticket-core/playbook-autonomy.sqlite3`. All three mount `/var/lib/jason/ticket-core` and `/var/lib/jason/governed-ticket-shared` read-write. Their actual `JASON_JSON_PLAYBOOK_DB` setting is absent. The existing default registry `/var/lib/jason/openclaw/json-playbooks.sqlite3` exists as UID/GID1000, mode0600; Ticket Core lacks the containing directory mount. Neither narrow candidate registry file exists. No database contents were read to establish these facts.

The preferred new canonical registry is `/var/lib/jason/governed-ticket-shared/json-playbooks.sqlite3`, using an already shared purpose-specific directory. The original registry must be retained, and all immutable versions, activation/retirement records and action/audit receipts must survive. A new empty registry, file-only SQLite bind, symlink alias or broad OpenClaw mount is insufficient.

The current JSON publisher has an exact Runtime/MCP consumer scope. Its external-ticket rejection remains unchanged. Ticket Core is a protected production consumer, so registry relocation and external selection publication should be explicit production-version-2 profiles, not implicit expansion of the old maintenance or production-version-1 actions.

## First prerequisite: existing producer barrier and drain

`IndependentHostGuard.host_mutation_quiescent()` proves release exclusion and a closed fresh protected breaker. It does not drain the dispatch child. `TicketWorkerSupervisor.stop()` terminates its child, and the existing guard permits a running scan. Canonical work persistence alone does not prove recovery of every interrupted legacy provider write.

The existing audit infrastructure provides the needed primitive:

- `implementation/orchestrator/journal_sql.py::admission_barrier` prevents new orchestration requests while allowing existing outcomes to finish.
- `tools/audit_journal_release_executor.py::ExactRelease.drain` waits for zero current reservations and reconciles pending outcomes through the existing receipt mechanism.
- The existing release locks serialize host changes. The original signed Owner plan and retained Root intent remain the sole release authority.

This is a global producer-admission barrier. It also blocks reads and therefore cannot stay armed while a newly started Ticket Core proves a successful scan. Its use must appear as a temporary effect in the Owner review; the prior audit-release decision cannot authorize this new release.

The implemented reusable path is `RetainedJournalAdmission` plus the trusted `DeploymentLifecycle` port in the existing deploy helper. No caller-supplied commands or generic CLI hook are accepted. The adapter records the exact before trigger definitions and canonical journal identity under the original claim. An already foreign/unknown barrier is denied; it must not be dropped as cleanup.

Required phases are: retain intent; arm the existing admission barrier; drain current reservations/outcomes; replace the exact original container; independently prove the new image/configuration and lock-owning process; restore the owned prior barrier state; verify fresh worker policy/scan evidence; retain the result and close the original claim. If verification fails after admission resumes, re-arm and drain before stopping the candidate, then restore the exact retained original and prior barrier state. Recovery uses those retained phases and original claim, without redispatching a replacement or extending approval.

The underlying SQL helper and barrier definitions must be pinned in the independent closure, not imported from a mutable checkout. Unknown or unresolved outcomes, barrier drift, time-budget expiry or unrelated container identity keep the transaction held; they are not permission to kill an in-flight write.

## Registry alignment profile

Proposed exact identity: component `coordinated-release`, capability `release.production.native.promote@2.0.0`, action `ALIGN-EXACT-JSON-REGISTRY-CONSUMERS`, schema `json-registry-consumer-alignment-v1`. These identifiers are proposed and remain denied until implementation and separate independent admission.

Root constructs the complete source/destination and three-consumer delta. The caller supplies no paths, SQL, database bytes, environment values or images. The existing prepare/issuer/queue carries only reviewed source and immutable scope identities. Any same-source/configuration-only exception is restricted to this exact profile; it must not relax the Ticket Core image-release or general production contract.

The retained scope binds the existing registry file and WAL-family identity, complete logical schema/table evidence, original consumer IDs/images/configuration, fixed destination directory custody, unchanged work/promotion stores, protected peers and prior barrier state. SQLite's backup API runs as the existing UID1000 data owner after all affected writers are quiescent; a filesystem copy of only the main database is not a valid snapshot.

The transaction pauses the three exact consumers under the governed barrier/drain, captures an immutable complete before-image, creates the fixed destination from the committed source, verifies schema and complete logical contents, changes only `JASON_JSON_PLAYBOOK_DB`, and starts the exact consumers through the existing deployer. Both administration processes and the actual Ticket Core child must report the same destination. Policy/grants/active versions are preserved, not newly created by migration.

Rollback must preserve authorized writes that may occur after resumption. Restoring an old snapshot would lose those writes. Under a re-armed barrier and stopped writers, verify the original source has remained unchanged, snapshot the current canonical destination, and copy that complete latest state back into the original registry using the SQLite backup transaction before restoring the original container configurations. Preserve both immutable migration snapshots and audit lineage. If source/destination drift cannot be attributed to this migration, hold for recovery instead of overwriting either database. Crashes must resume from exact retained source/destination identities and complete logical hashes, never choose the apparently newer file heuristically.

This reuses SQLite and existing stores; it does not introduce replication, a new database service or a second active registry. The required tests use private real registry databases with multiple immutable versions and lifecycle/audit records, including a legitimate post-cutover write followed by rollback, interrupted backup, foreign destination, stale source, and lost-result recovery.

## External Ticket Core selection publication profile

Proposed exact identity: component `coordinated-release`, capability `release.production.native.promote@2.0.0`, action `PUBLISH-EXACT-EXTERNAL-TICKET-JSON-SELECTION`, schema `external-ticket-json-selection-v1`. Existing Runtime/MCP-only publication keeps its current consumer scope and denial.

Reuse the existing bounded `selection_policy` prepare payload, shared `ReviewedShadowPolicyFile.parse_bytes` and ticket-hold validation, exact private Root offer retention, complete Owner-visible transitions and canonical policy digest. Bind `selection_policy_sha256` only for this exact payload-carrying action. The caller supplies no filesystem path or authority data.

Admission requires the three consumers already share the canonical registry and promotion store, all use the fixed Root policy path, and the actual external worker runs the reviewed shared binding factory. Enabled entries must match the actual binding's exact read/action capabilities, context validation, immutable document, activation and finite promotion. Unknown bindings remain unavailable. A publisher probe constructed in a fresh application is not proof that the running worker consumed the policy.

For each target newly entering the hold set, publish a disabled hold first. A later enable transition can then roll back to that same disabled hold without reopening the legacy path. Removal is a separate exact reviewed transition and must reject unresolved original JSON claims; rollback must never silently remove a hold around an uncertain effect.

The existing global barrier/drain prevents new provider effects during the atomic policy compare-and-swap. Restore only this transaction's prior barrier state before requiring actual-consumer readback. If rollback is needed after resumption, re-arm and drain before changing policy. The exact before/after policy and target holds are retained in the original scope; no hidden synthetic policy may be substituted during recovery.

Runtime/MCP must prove fixed-path and registry/promotion parity through their actual health objects. Ticket Core must prove the new normalized selection digest, current hold set, binding catalogue, source, PID/start/boot identity and fresh completed scan through the dispatch-child row and independent kernel lock-owner check. The newly corrected readback invalidates readiness immediately on a failed scan or contained maintenance exception and remains degraded through no-op cadence ticks until a successful full scan follows.

## Completion order and tests

Implement and test the shared barrier/drain lifecycle first; then prepare registry alignment; release the reviewed Ticket Core image with an empty disabled policy; publish exact disabled holds; enroll/administer the selected immutable version and finite client authority; enable through the new explicit external publication profile; perform provider-connected acceptance. Existing valid exact approvals are reused only where their immutable scope still matches.

Concrete new safety tests must cover active reservations preventing stop, pending outcome reconciliation, barrier ownership/drift, crash at each retained phase, re-drain before rollback, real parser/store parity, post-migration writes preserved on rollback, all three actual consumer proofs, policy/activation/hold drift and no legacy fallback after an uncertain JSON effect. Source tests and container health do not establish operational playbook acceptance.
