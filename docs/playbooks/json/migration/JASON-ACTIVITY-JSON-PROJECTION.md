# Jason Activity Log — JSON worker integration candidate

## Section Goal

Preserve the existing append-only Jason Activity Log through the existing JSON
interpreter, governed action port, operational-work database and ticket worker.
One reviewed selection must reach the JSON implementation on normal worker
cycles, with independent readback and no duplicate legacy processing.

## Source and status

- Legacy source: `jason_activity_log@1.0.0`, `docs/playbooks/Jason-Activity-Log.md`.
- Legacy source blob: `727db8ae9808c3464e1f4eb348944ee4542c64c5`.
- Candidate: `candidates/jason_activity_log.v1.json`, version
  `1.0.0-migration.3`, fingerprint
  `d8e812e5d15bc33613d62b6b44d9b91fe478ac5a871faa3e09c202a246467fa9`.
- The original `1.0.0-migration.2` definition is retained as an immutable
  recovery fixture. A pending original-version action retains its original
  ticket-read capability and selector.
- Source integration is disabled without a reviewed policy. This document
  grants no activation, promotion, client authority, provider access or release
  approval. Live acceptance and production adoption remain unverified.

## Existing deterministic behavior

`plan_activity_projection` reuses `render_activity_chunks`,
`managed_note_mutation` and `exact_named_note`. It plans deterministic internal
note create, append or no-op operations from persisted activity and independently
read current ticket/notes.

`execute_activity_projection_batch` executes that plan through the existing JSON
interpreter and `SQLiteJsonMutationCheckpoint`. It reads actual
`SQLiteOperationalWorkStore` rows, reconciles any prior uncertain action before
new source material, verifies each chunk before advancing, and preserves
before/after revision hashes. Historical activity without company attribution
may only be carried forward as an independently verified unchanged note prefix.

Consecutive identical state/reason rows are suppressed. Rollover boundaries
remain stable as history grows. Duplicate titles, foreign ticket/company,
non-Jason creator, external visibility, incomplete reads, shortened history,
non-prefix updates and drift of previously verified notes fail closed.

## Existing-worker selection

`RegisteredJsonActivityProjection` is called by
`OperationalAutonomyMaintenance` after normal remediation processing, on the
same cadence. It introduces no scheduler, provider connector, account or approval
service.

The adapter reuses `JASON_REGISTERED_JSON_SHADOW_POLICY` and
`JASON_JSON_PLAYBOOK_DB`. The selected immutable document remains
a shadow migration candidate; executing its specific note actions additionally
requires the independent exact-version promotion and current client-bound
authority. The read-only JSON runner remains read-only.

Each reviewed Activity entry uses the existing entry fields and this exact
`selector_context` shape:

```json
{
  "target_type": "ticket",
  "legacy_ticket_hold": "true",
  "creator_resource_id": "<verified Jason Autotask resource ID>",
  "max_actions": "8"
}
```

The exact ticket, company, document version/fingerprint and two read capabilities
are independently reviewed in the entry. Identity values must be positive
canonical numeric strings. The action bound is 1–20 and cannot grant authority.
The number of selected tickets must fit the worker's existing candidate limit.

The selected tickets stay excluded from legacy admission, remediation,
augmentation, wakes and notifications under the existing hold mechanism.
Activity explicitly reads their existing persisted work rows even if queue
discovery does not return them. A disabled, inactive, retired, denied, malformed
or changed selection never falls back to legacy processing during that scan.

The adapter rechecks current policy, exact registry activation, document
fingerprint and company binding around each provider read and write. Every
mutation passes the existing exact JSON-version promotion and Central
Orchestrator authority checks. Legacy `1.0.0` promotion is insufficient.
Checkpoint tables live in the existing operational-work database.

## Exact ticket read and recovery

The successor declares `service.ticket.search` with the exact ticket
`resource_id` and `page_size=2`. The existing exact-ticket completeness validator
requires one matching ticket with the reviewed company and complete pagination.

Each new managed-note intent durably includes that reviewed read selector.
Dispatch and recovery validate it against the immutable document before provider
access. Original pending intents continue to use their original
`service.ticket.read`; they cannot silently adopt the successor's search.
No mutation is retried after an uncertain outcome merely because the process,
source history or document version changed.

## Verification and remaining operational acceptance

Source tests cover original-version recovery, successor search binding,
create/current/append/rollover, exact creator/internal visibility, foreign and
incomplete evidence, persistent restart, uncertain response recovery and
selected-ticket worker execution. Test providers and approvals are synthetic.

Before operational acceptance, the exact reviewed live test scope must establish:

1. Effective deployed selection and observed exclusion of every competing legacy
   lane, including outstanding work already dispatched before the hold.
2. Current client-bound Observe and Execute authority, exact-version promotion,
   verified Jason creator resource and original signed approval evidence.
3. Truthful attributable persisted test activity in the approved isolated work
   store; no fabricated production history.
4. Actual provider create, unchanged no-op, same-note append and bounded rollover,
   with exact title, body, note ID, creator and internal visibility readback.
5. Independent restart and uncertain-outcome recovery, immutable revision audit
   and ordinary worker cadence verification.

The receipt compatibility Runtime release and its original signed Teams approval
flow are separate prerequisites; a source merge does not satisfy them.

## Section Goal closure

**Source integration: implemented; validation evidence is recorded with the PR.**
**Full provider-connected operational acceptance: NOT VERIFIED.**
**Production JSON activation and legacy retirement: NOT AUTHORIZED by this change.**
