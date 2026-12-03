# Legacy Markdown/Python to JSON migration — source-only tracking

## Section Goal
Migrate the verified legacy registry to canonical PMv4 JSON without production activation, bypassing legacy paths, or colliding with PMv4 Stage E. Success means each legacy source is reconciled to an independently schema/semantic/branch/approval/retry/recovery/parity/shadow-tested version with immutable source and target evidence.

## Scope and baseline
- Legacy registry: `implementation/autonomous_remediation/playbook_registry.json`. On the inspected source revision it contains **19 enabled records** (18 Markdown, 1 Python). The exact source hashes and source-mapping signals are in `legacy-inventory-20261119.json` and `source-audit-20261119.json`.
- The installed production JSON registry was separately read through Jason MCP on 2026-11-19; returned **generation 0, no playbooks**. No draft staging, JSON activation, retirement, or provider mutation is authorized by this source-only workstream.
- The production Ticket Core is protected, and existing legacy dispatch must remain unchanged. PMv4 Stage E and its root authority, release control, and systemd configuration are out of scope.
- GitHub branch: `feat/legacy-json-migration-20261119` (independent from PMv4 Stage E).

## Current gates and outstanding incompatibilities
The existing `playbook-v1.schema.json`, `playbook_document.py`, and `playbook_runtime.py` provide versioned deterministic instruction interpretation, not complete execution semantics:
1. A decision step consumes externally supplied fact values; the interpreter neither obtains fresh facts nor verifies provenance. An authorized caller must populate facts from exact same-company and same-ticket governed operations. A synthetic true value is **not** proof of identity or Owner authorization.
2. No state machine executor is provided by the interpreter to persist every step, track action IDs, derive provider readback facts, enforce dedupe, retry backoff, or recover after interruption. These are shared runtime obligations; per-playbook JSON annotation alone does not implement them.
3. The graph validator expressly rejects cycles. Many legacy workflows need repeated wait/recheck and bounded remedial retry. A scheduled re-entry/persisted resume contract must be proven in the existing worker/JSON runtime before parity.
4. JSON metadata can name approval classifications, but only existing service-identity Central Orchestrator and exact Owner-bound policy grants can authorize an action. Do not elevate draft metadata, a caller-supplied Boolean, or a source-defined allowlist to execution authority.
5. Built-in graph `complete` means terminal instruction emitted, not independently proven PSA ticket resolution. Protected process, provider, and client readbacks are still required.
6. Python-driven Datto EDR/AV logic, conditional multi-provider correlations, ticket-note ownership, client notifications, and multi-device fanout must be individually traced to governed capabilities or a reusable, separately tested adapter—not replaced with invented provider calls.

## Candidate status
- `candidates/unsupported_readonly_triage_note.v1.json`: **source-only, NOT migration accepted**. Version `1.0.0-migration.2` is connected to the normal registered worker through the existing triage gatherer, renderer and durable schedule. Exact pilot scope, current source admission, managed internal note create/update/current, original-claim recovery and immutable read-only adoption are source-tested. The existing contact-read profile remains a separate prerequisite for contact-dependent evidence; exact deployed activation, authority and provider acceptance remain outstanding.
- `candidates/drmm_recent_alert_reconciliation.v1.json`: **source-only, NOT migration accepted**. Mapped the implemented daily DRMM security-alert verifier and exact alert/ticket actions. Controlled same-fixture legacy-worker-vs-JSON tests cover older-than-24-hours, unsupported alert class, offline device, active detection, and exact successful alert/ticket action intents. A new source-only read-only adapter reuses that verifier with strict same-client device, AV/EDR identity and complete active-detection evidence checks. An independent exact linked-ticket search guard rejects ambiguous, incomplete or cross-client results without making updates; ticket/device association and source note readback are still open. The current interpreter still does not implement durable daily cadence, multi-alert iteration, trusted JSON fact injection or receipt-backed authorization, so this remains unaccepted. No alert or ticket was mutated.
- `candidates/unsupported_triage_human_review.v1.json`: **source-only, NOT migration accepted**. Version `1.0.0-migration.3` retains the exact existing queue/status mutation and now binds the current triage producer activation and its immutable note proof. Real worker tests cover both dispatch orders, shared action-budget deferral and restart without replay. Live provider parity and exact operational activation remain unaccepted.
- Candidate synthetic tests are in `tests/test_legacy_json_migration_candidate.py`. Controlled same-fixture intent comparisons against the **actual existing legacy worker** are in `tests/test_legacy_json_behavioral_parity.py` (positive and negative handoff conditions, plus exact internal note-create payload). The historical handoff fixtures rewrite IDs only in an in-memory test copy. The note comparison and new normal-worker tests use the unchanged exact pilot IDs; versioned candidate target scope is not expanded. This is **narrow action-intent parity**, not a full end-to-end workflow, interrupted-recovery, or operational shadow acceptance. Passing these tests does not promote `autonomy.activation`.

## Required acceptance, each independently recorded
For each original playbook ID:
1. Freeze the exact legacy source revision and compare it to the registry entry, including client-override/conditional paths.
2. Preserve trigger, Section Goal, target identity, expected state, state transitions, dependencies, retries, wait/rechecks, note/audit, authority, escalation, and independent verification.
3. Confirm every invoked capability is registered and actually governed. Treat missing capability or unsupported interpreter syntax as blocking, not silently discard.
4. Validate canonical JSON with Draft 2020-12 schema and Python semantic validator against the exact registered capability set.
5. Run positive, negative, identity/tenant/approval denial, idempotency, interrupted-resume, stale-read, and exact-terminal-readback tests.
6. Compare the same synthetic fixtures against legacy and JSON paths; capture matched decisions, arguments, side-effect intents, persisted state transitions, notes, and terminal conditions.
7. Isolated shadow acceptance must demonstrate no provider writes, exact context identity, verified output, safe recovery, and no duplicate active dispatch path.
8. Record immutable candidate SHA, source SHA, test results, acceptance disposition, and remaining gaps. Count accepted **only after all gates pass**.

## Production activation / rollback plan (not authorized)
- Keep the legacy playbook enabled during candidate conversion, tests, draft staging, and shadow execution.
- After exact-scope acceptance and verified Owner approval, atomically select the JSON version in the existing production registry under the service identity, verify generation/audit/readback, and ensure the old legacy dispatcher does **not** concurrently execute it.
- Canary one playbook at a time, with verified ticket and provider readbacks, and verify protected Ticket Core and unrelated workflows remain healthy.
- If acceptance or health fails, restore the previous selection and dispatch policy using exact authorized rollback, verify active versions and audit history, preserve the legacy definition, and document the incident. Registry rollback alone does not prove the legacy dispatch control was restored.
- Retire legacy definitions only after separately approved sustained parity and rollback evidence. Never delete historical artifacts as part of candidate source migration.

## Reconciliation and progress accounting
- **19/19** registry source records independently located and hashed.
- **0/19** playbooks accepted as behaviorally equivalent; acceptance requires runtime-path integration and shadow evidence, not only passing tests.
- No production JSON activation, main merge, legacy retirement, Stage E modification, or core restart.
- Remaining status is tracked as explicit incomplete work, not implicitly promoted.

## Follow-up engineering
Implement/verify a **single reusable governed JSON state/fact adapter inside the existing runtime orchestration path** with strict source provenance and immutable exact approval evidence; do not make a parallel engine. Work through one low-risk read-only/shadow candidate, then independently convert and test the entire inventory in batches while Stage E continues.

## Verified current source exceptions and reusable compatibility work
- **BackupIQ version drift**: the enabled legacy registry selects `backupiq_endpoint_backup@1.2.0`, while its source Markdown explicitly declares `1.3.0`. Preserve both exact source and registry hashes. Do not change production selection or silently assume the later text is an approved version. The reproducible inventory audit and source test detect this discrepancy. Other parsable explicit source manifest versions matched registry versions at this source revision.
- `implementation/autonomous_remediation/playbook_ticket_evidence.py` is a new reusable **read-only exact-identity guard** for the two unsupported-triage candidates. It normalizes *existing governed-read response envelopes* and rejects ticket ID, company, queue, status, assignment, ownership, pilot ID, note identity or note body mismatches. It **does not** mint Owner promotion, action authority or successful post-mutation readback evidence. It does not call providers. Source-only tests are in `tests/test_playbook_ticket_evidence.py`.
- `implementation/autonomous_remediation/playbook_document.py` now rejects non-list JSON membership condition operands. `playbook_runtime.py` skips negative-operator decision branches when a fact is absent. These shared fail-closed corrections are source-only and separately regression-tested.
- `tools/json_playbook_isolated_trace.py`, `fixtures/` and `evidence/` record deterministic synthetic traces for the three JSON candidates. The trace utility **never executes a capability**, grants approval, stages a registry or activates a playbook. Six fixtures cover positive and negative branches. These traces are **isolated test evidence**, not authenticated live shadow or operational acceptance.
- All three drafts have been validated through Jason's live **read-only validation endpoint**; the independent production JSON registry remained at **generation 0 with no versions** on the observed readback.

## Mandatory runtime integration boundary
The currently deployed JSON Runbook Management can validate and store immutable JSON definitions, but the inspected source interpreter itself does not supply runtime fact provenance, iterative multi-ticket/multi-alert execution, durable step scheduling/retry state, exact approval binding or provider verification. Reimplementing those ad hoc in each JSON definition would create unsafe duplicate execution paths and violate the project's shared-capability architecture. The reusable fact guard is an initial source-only capability, **not** a complete replacement for those missing services. No production Ticket Core change is authorized. Complete shared JSON execution/fact/state integration through a separately governed component interface and prove it with isolated end-to-end acceptance before any candidate is counted ready; preserve PMv4 Stage E isolation.


## November 19 continuation — exact 19-artifact reconciliation

The live Jason capability catalog was read through governed discovery. The
migration-scoped allowlist of **31 named active capabilities** (name and
lifecycle only) is recorded as `live-capability-snapshot-20261119.json`.
This catalog proves capability *names exist*, not a valid execution grant,
provider implementation health, approved arguments or sufficient semantics.

Every one of the 19 legacy entries now has a corresponding **canonical JSON
source artifact**. Three are detailed but unaccepted candidates:
`unsupported_readonly_triage_note`, `unsupported_triage_human_review`, and
`drmm_recent_alert_reconciliation`. The other sixteen are explicitly
**structural partial drafts** under `drafts/<id>.v1.json`. Their source and
versions, named governed capabilities, primary disposition labels, fail-closed
gates, read-only evidence and one approval-bound write intent are captured;
they **do not implement** the legacy-specific full state machine, user-impact
boundaries, exact provider inputs, retries, fan-out or full readback. They must
not be treated as installed runbooks or deployed into active production.

The generator `tools/legacy_json_conversion_drafts.py` validates all
sixteen against the canonical JSON validator and the recorded live capability
names. `tests/test_legacy_json_conversion_drafts.py` runs per-source schema,
semantic, positive/negative branch, missing approval, bounded wait and
isolated draft-stage/restart checks; these are **source structural tests only**,
not complete per-playbook behavioral parity. The reproducible
`tools/legacy_json_acceptance_ledger.py` reconciles all 19 definitions to
exact source SHAs, JSON fingerprints and explicit incomplete acceptance gates
in `acceptance-ledger-20261119.json`.

**Accepted replacements: 0/19.** The independent source-only read-only
diagnostic pilot is not an original legacy ID and does not count as a
conversion. It passes isolated synthetic acceptance against the existing
interpreter and the actual existing governed Observe Port *with mocked
authority/orchestrator*, but no real preproduction provider session or
production Core integration was exercised. Full migration readiness and source
merge as a completed migration remain prohibited until independently proven.


## Windows Time Source — detailed read-only shadow conversion (additional verified work)

The enabled legacy `windows_time_source@0.1.0` uses `autonomy.activation=shadow`
with no allowed provider mutation capabilities. Source-bound candidate
`candidates/windows_time_source.v1.json` at `0.1.0-migration.1` now contains
a deterministic read-only classification flow using the existing interpreter,
governed ObservePort, source signature/parser, exact device and site identity,
30-day recurring mismatch threshold and persisted 15-minute recheck.

`json_windows_time_facts.py` reuses the actual legacy pure signature/history
classifier. `json_windows_time_projection.py` projects **only verified**
results into the existing legacy-compatible SQLite shadow-state/audit contract.
`json_windows_time_preprod.py` uses the generalized version/fingerprint-bound
read-only preproduction builder. `json_windows_time_sweep.py` is a **disconnected
isolated candidate harness**, not installed as a production worker or second
registry; it reuses the current 15-minute cadence storage and ensures a new
observation in each cycle while deduplicating unchanged evidence.

Isolated acceptance tests compare exact legacy-versus-JSON classifications,
provider-read intents, recurrence counts, fingerprints, audit events, row
contents and full sweep summary across current/recurring/offline/old/unrelated/
multi-alert cases, plus source-change rechecks, duplicate alerts, missing
identity, wrong client/site binding, wrong immutable version, interrupted
recovery, and zero provider mutations. See
`WINDOWS-TIME-SOURCE-SHADOW-PARITY.md` and the three
`implementation/runtime_service/tests/test_json_windows_time_*.py` modules.

**This is proven parity for the currently installed READ-ONLY shadow
implementation, NOT the full authored Windows Time Self-Heal playbook.**
Remediation components, domain-member safety/authority, capped retries, exact
alert auto-resolution and ticket handling are in its Markdown but remain
unimplemented and unaccepted in JSON. The full acceptance ledger therefore
remains **0/19**. The inventory now has **4 detailed candidates and
15 structural partial drafts**, not four fully migrated playbooks.

## Offline ticket augmentation — additional partial read-only classifier

The enabled `offline_ticket_context_augmentation@0.1.0` has a
source-bound `0.1.0-migration.2` JSON read-only classification candidate.
It reuses the existing site-context role/classifier/note-preview functions,
DEB asset selector and exact read-only JSON interpreter/ObservePort with a
client-bound preproduction draft loader. Synthetic tests cover fixed and mobile
peer classifications, expected text/fingerprint, missing CI/company/DRMM
identity, site UID conflict, unsupported trigger and oversized peer inventory.
No actual note, ticket lifecycle or endpoint actions are performed.

This is **partial**. Active fixed-server witness proof, the 10-minute
source-version recheck, optional DEB fallback, managed internal note dedup,
exact owner promotion and provider note readback remain outstanding.
See `OFFLINE-CONTEXT-READONLY-PARITY.md`. It is not an accepted replacement.

The 19-source reconciliation now contains **five detailed candidates,
14 structural partial drafts, 0 fully accepted legacy replacements**.

## November 19 follow-on engineering — source authority gate and advisory note projections

Revalidated the 19 enabled legacy sources and the governing source registry.
The live `discover_capabilities` data for all 32 migration-used capabilities
now records the provider read-only/write classification, not just names.
`legacy_json_acceptance_ledger.py` rejects every JSON declared mutation that
is not authorized in the corresponding original legacy registry entry, and
fails closed if the capability's live risk metadata is unknown.

Three unsafe generic drafts previously named an unauthorized mutation:
`disk_bad_block_event_7` and `post_error_investigation` proposed
`endpoint.alert.resolve`; `vulscan_missing_patch` proposed
`automation.component.execute`. All three now route the attempted
remediation to `human_review` and list the missing exact authority
as an unresolved blocker. Tests cover the negative grant and source
mutation expansion; these are NOT accepted replacements.

Two advisory note workflows now have source-specific JSON definitions:
`jason_activity_log@1.0.0-migration.2` and
`gpt_insights_tech_assist@0.2.1-migration.2`.
They reuse original deployed deterministic pure rendering/classification
logic and authoritatively scoped, source-only note mutation *plans*.
No proposed note write is executed. Test suites include deduplication,
rollover, append-only updates, creation and update branches, source
identity, creator/internal-visibility, stale/ambiguous note rejection,
and missing-promotion/approval guards. See
`JASON-ACTIVITY-JSON-PROJECTION.md` and
`GPT-INSIGHTS-JSON-PROJECTION.md`. Both still need full governed
provider write/readback, durable scheduling and independent preproduction
acceptance before they can replace legacy.

**Ledger:** 19 source-mapped JSON artifacts, 7 detailed partial candidates,
12 structural partial drafts, **0/19 fully accepted**. No production JSON
activation, no legacy retirement, no protected Core/Stage E change.

## Unexpected Shutdown read-only deterministic classification

The source-bound `unexpected_shutdown@1.1.0-migration.2` JSON
candidate preserves current source classifiers for Windows Event 41/6008,
physical-only site correlation, +/-15-minute incident grouping, the
three-physical-device threshold, deterministic site event ID, protected
server guard, WHEA/storage risk and 30-day independent recurrence gate.
`json_shutdown_classification.py` uses the original
`unexpected_shutdown_analysis.py` pure helpers, never a second provider
execution engine. Tests prove synthetic same-source site/risk parity,
virtual-device exclusion, wrong client/site/timestamp, offline devices
and separate note/ticket approval gates.

Cross-endpoint source fanout, five independent Windows telemetry reads,
durable recurrence, governed approval, exact note and ticket post-write
readback and isolated live preproduction acceptance remain incomplete.
See `UNEXPECTED-SHUTDOWN-JSON-CLASSIFICATION.md`.

## Round 1 client-information source catalog conversion

A detailed `client_information_request@1.0.0-migration.2` JSON candidate
now preserves deterministic source-controlled selection of all 120 approved
Round 1 questions through the existing legacy catalog and selector.
The pure intent planner validates company, ticket, contact, notifications,
evidence SHA, exact note/history pages and routine-only source class.
Per-question synthetic tests verify the original rendered footer hash,
negative cross-company/profile, duplicate and freeform boundaries, and
the JSON interpreter's exact action authority and post-send readback gates.

The existing `SQLiteClientQuestionLedger` send_uncertain no-replay,
delivery/reply state and diagnostic resumption have **not** yet been
composed and accepted end to end with the JSON interpreter, and no client
notification has been sent. See `CLIENT-QUESTION-JSON-INTENT.md`.

Ledger: **9 detailed partial candidates, 10 structural partial drafts,
0 fully accepted legacy migrations**. Source-only, production inert.

## Storage, hardware and multi-device source-specific candidates

Four more legacy structural drafts are now detailed and independently
source-tested without activating execution:
`low_disk_space` (storage health, safe cleanup eligibility and Autotask
grace), `disk_bad_block_event_7` and
`post_error_investigation` (the deployed conservative diagnostics and
approved internal-note/Human Review actions), and
`vulscan_multi_device_split` (same-company CI/DRMM identity and existing
ticket split request/lineage model).

The authored Event ID 7 and POST documents include possible autonomous
alert resolution, but original registry does not authorize
`endpoint.alert.resolve`; that scope remains explicitly blocked.
The multi-device JSON interpreter still needs the existing provider-neutral
split primitive integrated with safe persisted per-child iteration and
readback. Low disk remains blocked from actual cleanup until governed job,
monitor and free-space verification passes. See
`HARDWARE-STORAGE-SPLIT-SOURCE-BATCH.md`.

Ledger: **13 detailed partial candidates, 6 structural drafts,
0 of 19 fully accepted.** No production JSON activation or legacy retirement.

## Full 19-source detailed candidate reconciliation — source-only (November 19)

All fourteen originally structural partial JSON drafts now have
source-specific canonical JSON candidate definitions in
`docs/playbooks/json/migration/candidates/`. The original five detailed
candidates remain separate. This moves the **structural conversion**
inventory to **19 detailed candidates and 0 generic structural drafts**.

Every candidate is schema-valid and bound to a verified legacy SHA,
immutable JSON fingerprint and actual live named read/write capability.
A new source reconciliation test stages ALL 19 only in a separate
temporary immutable JSON registry, verifies exactly nineteen draft
receipts and no active versions on restart, tests fail-closed branches,
denies unbound mutation steps and confirms no legacy write expansion.
The private isolated test registry is not the production registry.

The source-specific pure classifiers and planners for EDR/AV, BackupIQ,
VulScan patch, DNS Agent, Windows Idle Log Off, and Security Log Self-Heal
now have synthetic positive/negative tests using the original existing
legacy helpers where applicable. Security Log event clearing requires
exact signed Owner approval and must not be inferred from a standing-safe
classification. Original registry does not authorize `endpoint.alert.resolve`
for DNS Agent or Windows Idle Log Off; their JSON candidates route unresolved
provider alerts to Human Review, never silently assuming completion.
Original registry likewise does not authorize VulScan patch install.

**None of these read-only classifiers is a complete executable replacement.**
Each current candidate still has unresolved full legacy behavior parity,
independent full provider readback/retry/interrupt acceptance and real
preproduction service-identity client-bound execution gates. The
`ALL-19-ACCEPTANCE-MATRIX.md` lists exact source versions and remaining
gaps; production activation and legacy retirement remain **0**.

## November 30 source-only reusable governed read-fact contract

The existing `GovernedJsonShadowIntegration` now accepts an optional, server-owned
`fact_sources` configuration mapping **fact name to exact governed Observe
capability**. In configured mode it rejects unreviewed outputs and authority
facts, keeps only selector/provider-evidence hashes plus fact names in the
existing SQLite read history, and binds the reviewed contract digest to the
resume identity. Changing or removing that policy cannot inherit earlier
assertions. No additional provider, worker, registry or action path is created.

The generic preproduction builder forwards this configuration. The DRMM
read-only pilot uses `fact_source_policies/drmm_recent_alert_readonly_shadow_pilot.v1.json`
in isolated tests; its reviewed identity, document fingerprint and read scope
are checked by the test fixture before use. Existing unconfigured callers keep
their previous semantics, pending their own separately reviewed fact-source
policies. Source normalization still requires independently governed provider
identity, freshness, completeness and tenant proof; a fact-source map does
**not** create that proof or grant Owner approval.

The acceptance count remains **0/19**. A separately governed service-identity
consumer, real provider readback, signed activation, exact approvals and
independent operational parity are still prerequisites.
