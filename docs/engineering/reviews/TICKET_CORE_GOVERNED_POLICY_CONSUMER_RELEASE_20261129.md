# Governed Ticket Core policy-consumer release

Status: source preparation under independent review. The shared retained journal drain, actual producer proof and bounded old-worker local-completion fence are implemented in `TICKET_CORE_RETAINED_DRAIN_20261129.md`. No live image, container, admission barrier, policy, database, grant, registration, independent trust or production-freeze change is authorized by this document. This unit does not establish acceptance of any provider playbook.

## Problem and exact scope

The production ticket dispatcher is a separate Ticket Core process. A Runtime or MCP health response cannot prove that this process loaded the selected JSON document or applies its legacy hold. The existing coordinated production release excludes Ticket Core; the existing JSON policy transaction covers only Runtime and MCP and correctly denies external-hosted ticket selections, including disabled holds and removals.

This unit adds one separately typed action through the existing native Owner prepare/issue/queue/handoff mechanism:

| Field | Exact identity |
| --- | --- |
| Component | `coordinated-release` |
| Capability | `release.production.native.promote` |
| Version | `2.0.0` |
| Action | `RELEASE-EXACT-TICKET-CORE-POLICY-CONSUMER` |
| Scope schema | `ticket-core-policy-consumer-release-v1` |
| Target | `jason-pmv4-ticket-core` |

The existing production version 1 contract and its target exclusions are unchanged. Approval-infrastructure maintenance authority cannot select this production action. Schema 3 must independently admit the complete component/capability/version/action/schema identity and pinned implementation closure. Native configuration must explicitly select production version 2, with the same public registration. Source declarations cannot supply that trust.

## Existing path, exact material and durable execution

The existing native prepare transport accepts only the exact component and selectors plus reviewed candidate/rollback source identities. It accepts no image identifier, path, environment, mount, policy, grant, command or credential supplied by the caller. Root obtains the candidate image from the existing retained coordinated image offer and independently verifies its immutable source. The existing issuer creates the Owner plan from Root's retained exact review.

`owner_objective_ticket_core_release.py` binds the original and candidate image IDs, configuration hashes, exact source identities, fixed read-only policy mount, two path environment values, canonical database inodes, existing worker-owner lock inode, protected peer identities, existing policy content hash and the active global-freeze hash. The human review discloses the exact image replacement, fixed mount, temporary global admission pause/drain/restore (including the fresh local-completion fence) and exact-action exception while the global freeze remains active.

The host uses the existing shared release locks and breaker, original authenticated Owner decision, consumed Root claim, immutable intent, deploy helper and retained rollback container. It verifies current material again under the shared lock before writing intent or replacing the container. The deployment does not grant authority, change provider credentials, edit policy content, copy databases or seed work history.

The exact original container is retained. Failure rolls back to that same container ID and configuration. Recovery after an interrupted result reads the original intent and signed decision; it verifies the existing effect or restores the retained original. It never starts a replacement again. A durable verified result can close the original claim after its expiry without extending approval. Failure before the original container is renamed never deletes that original container.

## Proof from the actual dispatch child

`TicketWorkerReadbackPublisher` is constructed from the existing composed maintenance object inside the process holding `exclusive_ticket_worker_owner`. It uses the same operational worker, registry, promotion store, configured selection adapters and actual legacy-hold loader. It writes a small readback row into the existing operational work database on the existing cadence; it creates no service, endpoint, scheduler or separate state authority.

The proof includes the PID, process start ticks, boot identity, current selection path, digest of normalized exact selection bindings, effective holds, actual binding IDs, registry/promotion paths and fresh scan state. A recent scan from the prior process cannot validate a newly started child. An absent policy is reported as not loaded, and policy/store/hold drift is degraded. A failed heartbeat or a service exception contained by the existing Composite invalidates readiness immediately, including within the publication throttle. No-op cadence ticks cannot clear that failure; a later successful full scan is required.

The existing `python -m jason_runtime.ticket_worker_health --policy-readback` command reads that row in SQLite read-only mode and verifies freshness and process identity. It does not compose a replacement application or create a database. The Root host independently checks the kernel lock owner and container identity, maps the reported child PID to the host PID, and compares process start/boot identity before and after readback. Docker running/healthy state by itself is insufficient.

All selected JSON entries must remain disabled during this image/configuration release. Their existing holds must still be consumed by the executing worker. Enabling a selection remains a distinct reviewed policy effect with the actual worker included in that effect's consumer scope.

## Canonical stores and remaining activation requirements

The transaction requires Runtime and MCP administration to use the same canonical promotion and JSON registry stores as Ticket Core. It verifies existing purpose-specific directory mounts and file custody. A default or configured mismatch is rejected before an offer. It does not add a broad OpenClaw mount, bind a lone SQLite file, replace an inode or silently migrate data.

The fixed worker promotion database is `/var/lib/jason/ticket-core/playbook-autonomy.sqlite3`; the existing work database remains `/var/lib/jason/ticket-core/autonomy-operational-work.sqlite3`. Read-only container metadata confirms these two paths already agree across Runtime, MCP and Ticket Core. The actual registry setting is `JASON_JSON_PLAYBOOK_DB`, consumed by `RuntimeSettings.from_env`; the deployer test passes its exact arguments through that real parser. The registry setting is currently absent in all three containers, leaving the existing OpenClaw registry default, whose directory is unavailable to Ticket Core. Both allowed narrow target registry files are absent. Registry alignment therefore needs a separately reviewed preserved-data operation, not an assumed new empty store. The retained release plan records the actual paths and file identities.

These are separate prerequisites, not effects of this action:

1. Reviewed source and required protected CI evidence, with an existing immutable staged Runtime image from that source.
2. Independently approved schema-3 production-version-2 admission and matching protected configuration/public registration. An ordinary maintenance refresh or the old production contract cannot install this admission.
3. Verified canonical store/mount parity between the actual administration and worker consumers. Any needed alignment requires its own exact governed scope; this action rejects a mismatch.
4. An existing Root-custodied disabled selection policy. The current Runtime/MCP-only publisher still cannot change external-hosted ticket holds. A publication profile that explicitly includes Ticket Core and validates its actual child proof is required for those changes.
5. A fresh exact Owner release decision that explicitly includes the protected production effect and freeze exception. Initial trust and production approval cannot be inferred from source completion.

After this release, playbook activation, finite promotion, exact client authority, selection enablement, and provider-specific end-to-end evidence are still required. The child readback proves loaded policy consumption and exclusive ownership, not provider success or all-19 operational readiness.

## Verification

The focused tests exercise the actual worker loop and owner lock with private stores; the real Root objective store and original signed decision; exact prepare transport and single-version registration; concrete host methods with simulated Docker; current-policy/PID/store/config drift; retained-container rollback; and crash/expiry recovery without redispatch. Existing affected native, maintenance, JSON-policy and lifecycle regressions are run alongside the new cases. Test fixtures do not use real provider services, live databases, production credentials or live container mutations.

The final focused run passed 228 cases with zero failures or skips. The affected existing native/maintenance/JSON-policy run passed 258 cases with two pre-existing Root-only skips; after the final explicit host-guard closure pin was added, the focused run repeated its affected generation/admission cases. The corrected lifecycle/readback subset also passed 25 cases. After correcting the registry environment key against the real consumer parser, the signed-release and concrete-host suites passed 50 cases. These are overlapping evidence groups, not an additive acceptance count.

Evidence is archived separately with exact commands, source diff, private test environment, logs and JUnit. Runtime cases are selected by the existing full Runtime workflow. The three new tools suites are added to the existing native receipt job; no additional CI job or test framework is introduced.
