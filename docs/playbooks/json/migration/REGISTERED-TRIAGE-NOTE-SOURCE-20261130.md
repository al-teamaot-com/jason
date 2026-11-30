# Registered read-only triage and dependent handoff

## Section Goal

Connect the existing unsupported-ticket triage investigation, durable recheck and managed internal note to the normal JSON ticket worker. Preserve the original two-ticket pilot, existing governed identities and capabilities, and exact note and handoff evidence across restart. This is source engineering; neither candidate is accepted for operational use.

## Exact candidates

| Candidate | Version | Canonical fingerprint |
| --- | --- | --- |
| unsupported_readonly_triage_note | 1.0.0-migration.2 | bf299c5db367ecbff576801f5117a3095cac2aa4efc456f1462c5e7804851770 |
| unsupported_triage_human_review | 1.0.0-migration.3 | e26b90fffec87b97bddc92769fd81aa76e55a02f86528e0e677f153d2226e680 |

The only eligible ticket IDs remain 143305 and 143272. No additional client, ticket or endpoint action is admitted. The handoff still changes only the existing declared queue and status. A version or activation change cannot reuse an earlier producer run or unknown mutation claim.

## Normal worker and trusted source admission

`OperationalAutonomyMaintenance` passes the original held queue candidate and a private source-admission callback to the existing registered dispatcher. That callback uses the worker's current queue/status, ownership, supported-scope and promotion classifiers. It performs no provider action. A supported promoted remediation, changed fresh snapshot, foreign company or missing callback cannot authorize triage. Selected tickets stay excluded from legacy dispatch and targeted wakes.

`json_triage_note_worker.py` reuses the existing triage classifier, gatherer, safe note renderer, operational work store, due times and delivery backoff. The binding interprets and verifies the declared JSON read graph and supplies facts only from exact governed reads. It checks ticket, contact, CI, endpoint and hostname identity; optional hostname search and note collections require bounded complete results. Endpoint evidence remains passive device/audit reads. No command, remediation, notification or new scheduler is introduced.

Same-source investigations retain the existing due time. A material source change triggers fresh investigation. The existing read-failure backoff and bounded human-review state are persisted before any note write. Both pilot tickets share the dispatcher action budget; an exhausted budget preserves the draft without reserving a provider action.

## Observe authority and managed note evidence

The binding explicitly permits Observe-only investigation when Execute promotion is absent or expired. Current selection, immutable activation, exact declared read capabilities and Central Orchestrator Observe authority remain mandatory. The entire observed promotion scope is pinned during the scan. Every note mutation still requires the current exact finite Execute promotion and existing action gateway.

The optional contact read uses only the existing `autonomous-ticket-contact-context-read-v1` policy when composition has loaded `JASON_TICKET_CONTACT_CONTEXT_PROFILE=approved-v1`. Missing configuration yields unavailable contact evidence and makes no contact-provider request. It never substitutes the ordinary read policy or claims a verified contact. Actual composition is tested with this profile both present and absent.

A fresh read-only host observation at 2026-11-30 00:44:28 UTC found that profile absent on Runtime, MCP and Ticket Core, with their previously observed images and process identities unchanged. Contact-dependent live evidence therefore remains a separate prerequisite. Evidence: `/srv/jason/archive/engineering-artifacts/json-governed-final-validation-20261129.6zu2698l/contact-profile-observation.json`, SHA-256 `c77f07fcf8c77722873bf968736179114f52a5861af2d089938a8d5e7b7fddf5`. This source unit changes no deployed configuration.

The generic managed-note projection permits create, exact owned update or current. It verifies the same ticket, canonical title, creator, internal visibility and last-owned body fingerprint. Deleted/replaced notes and external edits remain denied. Original intent is retained before dispatch; independently verified completion binds the original source, note and evidence. An uncertain effect blocks all new claims. Recovery can use current Observe authority after Execute expiry, but cannot redispatch or change the selected activation.

An already-correct legacy-owned note is adopted without rewriting it. Fresh ticket/note/ticket governed reads produce a separate immutable content-addressed observation in the existing JSON shadow-state table. That observation binds producer run, activation-derived selection identity, version, fingerprint, ticket/client, source, note creator/body/visibility and read correlation/evidence hashes. Ordinary run upserts cannot replace it. It is explicitly an observation, never a provider-write receipt.

## Dependent handoff

The existing handoff binding resolves the current producer through a generic internal prerequisite port. Whenever that producer is selected or persisted JSON provenance exists, the consumer requires the exact current producer activation plus its verified mutation receipt or immutable current-note observation. Disabled, retired, removed or reselected producers cannot fall back to the mutable legacy cache. Compatibility is retained only for genuinely legacy provenance with no JSON producer selection.

Fresh handoff admission rechecks the producer source version and complete source fields, current note identity and body, and current producer selection. Original unknown handoff recovery rechecks these dependencies and the ticket's non-effect source fields; only its own declared queue/status change is allowed. A later contact, CI, assignment, title or description change cannot close the old claim. Tests cover both binding orders and one-action scans: the existing cadence completes producer then consumer across restart without a second scheduler.

## Verification and limits

Tests use the actual normal worker tick, composed registered factory, real governed request factory, private SQLite registry/promotion/authority/checkpoint/work stores and synthetic provider transport. Existing legacy payload tests compare the real legacy note path at the unchanged pilot ID. The test matrix includes the new `implementation/runtime_service/tests/test_json_triage_note_worker.py` for both producer and handoff.

Retained commands, environment, JUnit, logs and generated metadata are under `/srv/jason/archive/engineering-artifacts/json-triage-note-worker-20261130.zu5r96kt`. The coherent review-corrections gate passed 337 tests without failures, errors or skips. The final focused triage/candidate/trace/ledger/source-map/inventory gate passed 145 tests without failures, errors or skips. The intervening worker compatibility gate passed every existing worker, targeted-wake and unsupported-reason case; its two new fixture errors were corrected and included in the final focused gate. Exact commands, XML and immutable source hashes are retained in that directory.

Candidate/source maps, the acceptance ledger and all six synthetic trace artifacts are regenerated through the existing tools. Synthetic traces execute no provider capability and do not grant authority. All 19 full-parity, operational-acceptance, production-activation and legacy-retirement flags remain false. Exact deployed source, reviewed selection/holds, immutable activation, finite authority and controlled real note/handoff readback and recovery remain required.
