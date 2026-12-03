# Registered JSON ticket dispatcher — source integration

## Section Goal

Connect reviewed JSON ticket definitions to the existing worker without adding
a scheduler, provider authority, approval engine or alternate interpreter.
Keep source connectivity separate from deployment and operational acceptance.

## Implemented source boundary

The existing `OperationalAutonomyMaintenance` cadence now supplies the original
queue candidates, before held-ticket filtering, to
`RegisteredJsonTicketDispatcher`. The same Root-reviewed selection and legacy
hold machinery excludes selected tickets from legacy writes and targeted wakes.

`default_registered_ticket_bindings()` is the pure installed binding factory
used by actual worker composition and the independently governed publication
probe. Its bindings are frozen records with exact read/action capability sets,
a reviewed-context validator, a trusted read-selector validator and a domain
executor. Unknown selected ticket playbooks stay held with
`binding_unavailable`; a registry row alone cannot make them executable.

The shared dispatcher checks the exact selected document fingerprint and active
registry identity, declared read/write sets, held ticket/company and quiescent
legacy work. Normal ports recheck current exact version promotion before and
after each call. The triage binding explicitly permits scoped Observe-only
evidence while retaining the exact promotion-scope identity; every write still
requires the current finite Execute promotion. The existing request factory and Central Orchestrator enforce
client-bound Observe/Execute authority. A binding cannot supply approval flags
or bypass the action gateway.

Registered bindings share a per-scan action-attempt ceiling derived from the
worker's existing `max_active_work_items`. `context.can_start_action()` lets a
binding defer fresh work before a mutation claim. The guarded action port counts
attempts even if the provider result or subsequent projection fails. This
ceiling applies to the new shared binding lane; existing Activity/VulScan
executors and their existing bounds are unchanged.

## Human-review handoff binding

`json_handoff_worker.py` implements the exact existing
`unsupported_triage_human_review@1.0.0-migration.3` declaration. It does not
expand the pilot's reviewed targets or write fields.

A new action requires the actual current Jason-owned queue candidate, an exact
source-version-matched persisted triage record, the existing verified managed
note fingerprint, and fresh same-client ticket/note evidence. It executes the
document's read/decision graph using `JsonPlaybookInterpreter`, then uses the
existing handoff preflight, governed action port and independent queue/status
readback. Fresh lifecycle fields are checked again immediately before mutation
so intervening technician changes cannot be overwritten.

When the JSON triage producer is selected or JSON provenance already exists,
the handoff requires that exact current producer activation plus its immutable
mutation receipt or distinct read-only current-note observation. Disabled,
removed or reselected producers cannot fall back to mutable legacy cache.
Original handoff recovery also verifies the unchanged ticket source fields,
allowing only the queue/status changes from its own declared action.

The handoff changes only the declared queue/status. Its terminal means the
handoff was independently verified; it does not mean the incident was resolved.

## Durable recovery

The existing `json_mutation_checkpoints` table in the existing worker database
now retains the original handoff intent atomically with its one-shot claim.
GPT continues using its existing retained managed-note intent. No additional
approval or execution database is introduced.

An uncertain original claim is recovered before planning any new action.
`context.recovery_reads(plan)` exposes only a governed read port after proving
the exact retained intent and current reviewed selection/activation. Current
Observe authority remains mandatory. Expired or revoked Execute promotion
cannot strand read-only reconciliation and cannot authorize a new mutation.
A changed handoff activation/run identity remains held for explicit review.

The new `existing_claim(plan, document)` helper only reads the retained row.
It checks immutable identity/intent and, for completed rows, the exact declared
verifier, terminal and evidence digest. It never invokes the insertion-capable
`claim()` method. Row deletion or corruption during recovery therefore cannot
create a replacement claim or permit redispatch. Final completion remains an
atomic conditional update against the original claim.

## Current 19-definition source inventory

This updates the earlier immutable call-site inventory at
`/srv/jason/archive/engineering-artifacts/json-governed-admin-20261129.cb59qxfn/runtime-inventory/`.
The earlier observation is retained unchanged. “Connected” below describes
integrated source, not a deployed or provider-accepted playbook.

| Candidate | Current candidate version | Normal source path / remaining work |
|---|---|---|
| backupiq_endpoint_backup | 1.3.0-migration.2 | Unconnected classifier; trusted backup facts, reinstall/job continuation and provider verification remain. |
| client_information_request | 1.0.0-migration.4 | No selected JSON binding; delivery correlation and originating continuation remain unproved. |
| datto_edr_av | 1.3.0-migration.2 | Unconnected source-plan projection; persisted run/job and provider verification need JSON binding. |
| disk_bad_block_event_7 | 1.0.0-migration.2 | Unconnected hardware assessment; exact diagnostic evidence, note and handoff continuation remain. |
| dns_agent_diagnostic | 1.0.0-migration.2 | Unconnected classifier; controlled component/job lifecycle and exact verifier remain. |
| drmm_recent_alert_reconciliation | 1.0.0-migration.1 | Existing daily Python sweep does not consume this JSON version. |
| gpt_insights_tech_assist | 0.2.1-migration.3 | Connected by the peer GPT binding through the shared factory; current queue/CI/device/read-command and managed-note proofs are enforced in that binding. |
| idle_log_off | 1.1.0-migration.2 | Unconnected classifier; setter job, refresh wait and exact completion readback remain. |
| jason_activity_log | 1.0.0-migration.3 | Existing registered Activity adapter on normal worker; persisted activity and managed-note readback. |
| low_disk_space | 1.1.0-migration.2 | Unconnected classifier; trusted cleanup/job/recheck continuation remains. |
| offline_ticket_context_augmentation | 0.1.0-migration.4 | Connected Offline Context lifecycle and exact append receipt; the canonical one-witness bound differs from the legacy fallback loop. |
| post_error_investigation | 1.0.0-migration.2 | Unconnected hardware assessment; trusted POST evidence, note and human handoff remain. |
| security_log_self_heal | 1.0.0-migration.2 | Unconnected classifier; exact sensitive repair approval, component/job lifecycle and verification remain. |
| unexpected_shutdown | 1.1.0-migration.2 | Unconnected classifier; current ownership and note/ticket action verification remain. |
| unsupported_readonly_triage_note | 1.0.0-migration.2 | Connected existing triage gather/render/scheduling with exact pilot scope, managed note and immutable read-only current-note adoption. |
| unsupported_triage_human_review | 1.0.0-migration.3 | Connected original claim and exact producer/note provenance, including current selection and source checks after restart. |
| vulscan_missing_patch | 1.1.0-migration.2 | Unconnected classifier; trusted job facts and note/notification/ticket continuation remain. |
| vulscan_multi_device_split | 1.0.0-migration.3 | Existing registered split adapter on normal worker, using the durable TicketSplitExecutor. |
| windows_time_source | 0.1.0-migration.1 | Existing registered read-only classifier on the Windows Time cadence. |

At this source checkpoint there are **six connected ticket mutation bindings/
adapters, one connected read-only cadence, and twelve unconnected candidates**.
The shared runner is not a generic endpoint mutation executor. Source-specific
trusted reducers and existing component/job continuations are still necessary;
the bridge's ticket/note verifier must not be relabelled as endpoint proof.

## Verification and limits

Focused evidence is retained at
`/srv/jason/archive/engineering-artifacts/json-governed-admin-20261129.cb59qxfn/registered-ticket-dispatch/`
with exact commands, private environment, JUnit and logs. The tests use real
private authority/promotion/registry stores, the real request factory and
governed ports, actual normal worker ticks and actual worker composition; only
provider transport is synthetic.

The original shared-dispatcher affected suite passed **181 tests with zero failures, errors or skips**.
The later triage producer and dependent handoff evidence is recorded separately in
`REGISTERED-TRIAGE-NOTE-SOURCE-20261130.md`.

Coverage includes changed identity/scope/activation/promotion, source and note
drift, unknown/disabled bindings, original-intent recovery with no redispatch,
expired/revoked Execute promotion with independent Observe authority, deleted
or corrupted receipts, and shared action-budget deferral before a new claim.

No production grant, registry activation, selection publication, provider
mutation or deployment was performed by this source work. All 19 require their
remaining source work where listed and their own governed provider-connected
acceptance evidence. Source tests and this inventory are not operational
acceptance.
