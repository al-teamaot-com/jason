# PMv4 JSON — Existing Governed Action Gateway Source Boundary

## Section Goal
Prove an exact JSON-produced modifying intent can be passed through Jason's
**existing** `GovernedAutonomyActionPort` with its exact versioned Owner
promotion, while preventing duplicate provider execution following uncertain
network or process outcomes. This source component is NOT wired into the
production Ticket Core or JSON dispatcher and has no authority to activate
a playbook or grant a provider action.

## Exact initial scope
- Existing legacy `unsupported_triage_human_review` — reviewed source-only
  JSON candidate `1.0.0-migration.1`.
- Only modifying operation: `service.ticket.update`.
- Exact pilot ticket IDs come from the immutable JSON document and remain
  narrow: 143305 or 143272.
- Intended payload: `{"payload":{"id":<exact ticket>,"queueID":"Help Desk I","status":"Human Review"}}`.
- Exact source/target/client/version/step/capability/arguments/readback fields
  bind the stored intent SHA256; tampering rejects before any provider call.
- No customer-facing note or notification, no reboot/network reset/service
  restart, and no other mutation capabilities.

## Existing architecture, not parallel authority
1. The canonical JSON interpreter emits a candidate `remediation` instruction;
   only a modifying, explicitly approval-required step is eligible.
2. The **existing** client-bound governed Observe port obtains the current
   unique Autotask ticket and the managed internal investigation note.
   `playbook_ticket_evidence.handoff_identity_facts` checks the exact ticket,
   company, ownership, source queue/status, resource assignment, source
   snapshot, note title/body, and reviewed pilot allowlist. Untrusted
   preflight booleans cannot replace these reads.
3. An isolated SQLite checkpoint durably claims the exact run, step and
   immutable intent before invoking the existing Owner-promotion-bound
   `GovernedAutonomyActionPort`. Only that gateway uses the existing Central
   Orchestrator and service identity for the actual action.
4. Even a successful gateway acknowledgement is insufficient for completion.
   Fresh `service.ticket.read` via the same client-bound governed read port
   must show the exact ticket/company and expected numeric queueID/statusID
   from the reviewed JSON `expected_state`.
5. After indeterminate response or interruption, the same claim must **never**
   dispatch again. A separate reconciliation step can only confirm the
   mutation through a fresh governed ticket read; it never accepts a caller-
   supplied `readbackVerified` flag and never calls the provider write API.

## Evidence and limits
- `implementation/runtime_service/tests/test_json_governed_mutation_bridge.py`
  covers positive exact promotion and independent readback, no-grant and
  wrong-version denial, synthetic provider denial, missing receipt, missing
  field readback, uncertain-result no-replay, preclaimed crash/restart, fresh
  reconciliation, cross-client identity, stale/missing managed note, and
  modified intent fingerprint/action fields.
- All tests use in-memory mocked Autotask and a synthetic SQLite promotion
  store. No actual Owner approval is granted or consumed.
- **Not production acceptance.** The bridge is source-only; it must be
  wired through a separately governed nonproduction runtime, tested with
  a real authorized read port and provider action/readback, and audited
  under an exact approved release before any production JSON mutation.
- This proof covers ONE narrowly scoped handoff. It does NOT confer reusable
  write authority across other JSON playbooks. Other mutations need their
  own exact, independently verified before/after evidence normalization.
- A document is not considered fully migrated merely because this bridge
  exists; complete legacy-specific retries, note handling, owner state,
  scheduling, and end-to-end behavior parity remain separate acceptance gates.

## Section Goal closure
Source-level one-shot intent and replay safety: PASS only at a passing
CI revision. Environment-bound operational acceptance: NOT VERIFIED.
Production activation or legacy retirement: NOT AUTHORIZED.

## Managed internal-note projection extension (2026-11-29)

The same governed action port and durable one-shot mutation checkpoint
now compose one internal-note intent produced by the existing GPT Insights
or Jason Activity projector. The canonical interpreter selects the exact
create/update step and the gateway checks the version/capability promotion
both before planning and dispatch. The immutable intent binds the exact
ticket, company, creator resource, complete source snapshot, prior and
revised note-body hashes, and ticket lifecycle fields. Fresh governed
ticket/note reads reject stale state, ambiguous or truncated note lists,
foreign notes, changed visibility, and non-append-only Activity updates.
Completion requires the connector receipt and independent exact note
readback; a claimed uncertain outcome permits only fresh readback
reconciliation, never a second write.

This is an internal source composition for a trusted server-owned
projector, not an external arbitrary-note API, dispatcher, new approval
mechanism, or activation. Its tests simulate one note unit (create and
update for each of the two families), stale and foreign evidence, missing
promotion, malformed receipts, and restart/no-replay. Activity rollover
batch execution, real service-identity provider acceptance, and runtime
selection/coexistence with the legacy worker remain unverified.

## Durable declared verification and terminal receipts (2026-11-29)

The existing one-shot mutation checkpoint now binds successful governed
readback to the exact immutable JSON document's declared verification step
and completion branch. The same interpreter validates that missing evidence
cannot reach a successful terminal. Unsupported handoff now uses the existing
declared `service.ticket.search` exact-ID verification instead of a different
undeclared read capability; its complete, unique same-company response is
required. The managed-note compositions use the declared verification
selector and retain their existing owner, visibility, body, and ticket
lifecycle checks.

The checkpoint commits source-bound verification and terminal identifiers
with the evidence digest only after the existing governed readback succeeds.
Historical verified checkpoints remain non-replayable, and their missing
terminal identifiers are not filled with invented evidence. Changed
verification selectors, gates or fallback branches deny before dispatch.
This extends the existing isolated source composition; it is not a
production activation, provider grant, or claim of live parity.

## Activity rollover and historical provenance (2026-11-29)

The isolated batch composition now reads the existing operational work store,
uses the existing JSON diagnostic selectors, and projects each exact Activity
chunk through the existing governed managed-note action and readback checkpoint.
It rechecks the persisted source and provider snapshot between bounded actions.
A pending exact note intent survives restart and must be reconciled without
re-dispatch before any new intent for the same playbook, client and ticket.
Verified note receipts retain identity and hashes, not the pending note body.

New activity rows record the actual company at capture. Older unscoped rows
remain unknown; only an independently verified, unchanged historical prefix
already in the same ticket's Jason-owned internal notes may be retained.
Known foreign history, an unknown row after scoped rows, altered verified notes,
unaccounted rollover chunks and divergent source snapshots deny. No historical
company assignments are inferred.

Focused regression: 233 passing tests. Full isolated matrix: 667 passing tests,
including 207 shared recovery tests, 35 governance boundary tests and 19/19
canonical source and draft-reopen checks. These are source/synthetic checks,
not live Autotask acceptance or production dispatcher selection.
