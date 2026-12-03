# JSON-only runbook revision and rollback acceptance

## Section Goal

Prove that an existing supported runbook can change its declared business
eligibility through JSON on the same running worker, with no interpreter,
worker, provider or application-code change. This is source acceptance, not
production or live-provider acceptance for any of the 19 migrations.

## Existing mechanism and exact scope

The existing immutable JSON registry, validated selection policy, finite
version-specific promotion store, normal ticket-worker cadence, interpreter,
Central Orchestrator request factory and durable mutation checkpoint are reused.
Only private fixture registry/policy/authority stores and synthetic provider
transport are used. No runtime implementation was added for this proof.

The original handoff workflow accepts the fixture's needs_human_review reason.
A second immutable JSON version narrows state_gate to read_only_assessed.
Its selected version and fingerprint are published in the fixture policy and
its finite promotion is independently issued by the test authority fixture.
The existing worker observes the new definition on its next normal tick,
reads the scoped evidence and returns needs_human_review without a mutation.
The original ticket remains unchanged and no mutation claim is created.

The test then reactivates the original immutable JSON and restores its exact
selection. Its still-valid original promotion is reused. The same worker and
dispatcher objects perform one independently verified queue/status handoff.
Executable hashes are checked before and after the whole sequence. No worker
replacement, application reload or rebuild occurs.

A separate negative case selects the new JSON version without its own matching
promotion. It must fail closed without a provider mutation or a legacy fallback.
The original version's still-valid approval cannot authorize the successor.

## Verification

Targeted source proof: two tests passed. The combined migration and affected
runtime gates are recorded separately by exact source snapshot; their result
must not be inferred from this focused run.

Tests:
- test_json_only_gate_change_and_rollback_use_same_running_worker
- test_json_version_selection_cannot_reuse_previous_version_promotion

Both are in the existing test_json_registered_ticket_worker.py module and
therefore run in the migration CI and isolated all-19 matrix.

## Completion limits and required operational proof

This proves one supported JSON decision change, hot selection and rollback.
It does not prove arbitrary new capabilities, new provider data reducers,
unimplemented scheduling/remediation, all runbook-specific branches, live
provider behavior, deployment, authority enrollment or any production cutover.

The operational pilot must repeat this evidence through the existing approved
lifecycle and normal worker with an exact controlled target. It must retain the
actual version/fingerprint, original approval, worker identity, independent
provider readback and rollback evidence. All 19 acceptance flags remain false.
