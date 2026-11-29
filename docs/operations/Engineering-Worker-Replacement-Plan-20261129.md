# Exact engineering worker replacement preparation

Status: source-only plan, pending review. Related work: SUPPORT-OPS-054 / #1304 remains open.

## Purpose and configuration

The merged support repair and JAR recovery logic are absent from the installed
native workers. Prepare their exact replacement bytes before requesting any
production authority. Reuse the existing engineering-manager receipt validator,
image encoding and scope hashing. No new scheduler, service, approval store,
capability, grant, installation mode or production executor is added.

`config/operations/engineering-worker-replacement-plan.json` selects the immutable
worker source, exact predecessor receipt and before/after digests. Its initial
source is protected-main revision
`cdf1076e32f81ccc897023ff23f4f87affdb9855`; the observed installed manager candidate
is `a027db56dff24e7adbad056e68038fb02ca9f126`.

Only the existing support repair worker and engineering supervisor may be
selected, and each must already appear in the accepted receipt. Selection can
be reduced through configuration. Unknown targets, additional fields, changed
predecessor/receipt bytes, invalid hashes, byte or custody drift, changed source
revision and invalid Python source deny planning. Configuration cannot grant
authority. Scheduled acceptance is configurable from two through five distinct
cycles; the initial record requires two.

## Plan contract and reproduction

Call `build_worker_replacement_plan` in
`tools/pmv4_e_engineering_manager_install.py` with the parsed profile, the existing
`snapshot()` results for its two native targets and receipt, the exact source
SHA, and source bytes read from that Git object. The accompanying guard function
validates the profile against the existing receipt without changing receipt
validation or accepted source pins.

The result includes canonical scope/profile hashes, exact worker before/after
images, the unchanged receipt image, and reverse restoration order. Re-read
the observed files after preparation to prove they were not modified. Verify
protected-main ancestry and CI independently; the pure builder does not claim
native source admission or live installation readiness. The builder receives
snapshot metadata and a source SHA as inputs; it does not independently attest
operating-system custody or Git provenance. Those claims require the existing
native admission checks before any future execution.

There is deliberately no command-line apply route. The existing native
`PipelineSuccessor.apply` rejects this planning action before invoking Owner
authorization. The plan's status is `source_only_not_production_eligible`.

## Verification and remaining work

The successor, guard and installer test selection passes 223 tests, including
19 new cases. A persisted-plan fixture reloads the actual image record, makes
one partial write in a temporary directory and restores the exact before bytes.
This is rollback-plan evidence, not an installed Root transaction acceptance.

The existing CI workflow now watches this configuration path, so a later
profile-only change still runs the same native source tests. No jobs, assertions,
required checks, authority guards or production admission checks were removed.

Engineering owns the next step: review this plan together with the existing
native successor and runtime JAR configuration scope, reconcile the active
Teams maintenance workstream, and prepare one exact admitted operational
objective. PR #2840 owns overlapping immutable-anchor/authority enrollment
preparation; this change edits none of those approval files.

The existing native manager receipt needs a separately reviewed successor and
original signed Teams admission before either worker can be replaced. Runtime
JAR provisioning and acceptance remain separate missing components of that
same objective. No production receipt, source pin, runtime configuration,
worker, service, approval policy or grant changed during this preparation.
