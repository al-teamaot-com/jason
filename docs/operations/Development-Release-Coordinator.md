# Development & Release Coordinator

**Status:** Active  
**Owner:** Jason Architecture Authority  
**Authority:** `docs/engineering/Jason-Change-Integration-and-Release-Standard.md`  
**Scope:** Derived development/release visibility and advisory next-work recommendations  
**Canonical source:** Yes — operational procedure and behavior  
**Last reviewed:** 2026-09-28

## Purpose

The Development & Release Coordinator gives Project Jason one live view of parallel development without creating a second roadmap, source-control authority, production authority, or deployment mechanism.

It derives a control board from authoritative sources and publishes the current view to GitHub issue #526.

## Authoritative inputs

The coordinator reads:

- protected GitHub `main` and open pull requests;
- required GitHub check runs;
- implementation-sensitive changed files;
- `SUPPORT.md` for break/fix work;
- `docs/roadmaps/Jason-Roadmap-Status.json`;
- `docs/roadmaps/Project-Jason-TODO-and-Future-Ideas.md`;
- `docs/control/AUTOMATED-CHANGE-STATE.json` for derived production-alignment evidence;
- `config/development-release-coordinator.json` for coordinator policy.

The board is derived evidence. None of these observations grant deployment, provider, roadmap, or execution authority.

## Development states

The coordinator uses the following states:

- **In development** — draft or not yet validated;
- **Validating** — current with main but required checks are still running;
- **Blocked** — a required check failed or is missing;
- **Needs revalidation** — the PR head does not contain current main;
- **CI-ready** — current with main and required checks pass, but no pre-production environment is configured;
- **Pre-prod ready** — reserved for a future configured pre-production environment.

CI-ready MUST NOT be represented as production-ready while pre-production is not configured.

## Parallel-work coordination

Parallel development is expected.

For recently active PRs, the coordinator compares implementation-sensitive changed files and reports overlaps. This is advisory visibility in addition to the fail-closed J-CHANGE-001 merge gate.

An overlap does not automatically prohibit parallel work. It means the workstreams need explicit reconciliation before merge.

## Recommendations

Recommendations are advisory only and intentionally separated into two questions:

- **Release attention** — recently active PRs that are stale or failing and therefore need reconciliation before promotion.
- **Recommended next development** — work that is useful to advance next, independent of release-lane housekeeping.

Development recommendation priority is:

1. open P0/P1 support defects in `SUPPORT.md`;
2. unblocked governed TODO items by priority.

The board shows recently active PRs and summarizes older open PRs rather than allowing historical branches to dominate the working view. Any older PR that resumes must still reconcile with current `main`.

Human roadmap authority remains controlling. The coordinator may recommend; it may not silently reorder or approve work.

### Bounded GitHub evidence and protected operational readback

The board enumerates **all open PRs** so older PR counts and open Support List
repair correlations remain complete. It fetches protected-main comparisons and
required CI checks for **every recently active displayed PR** (currently three
days), and implementation-sensitive file lists for every PR in the independent
overlap window (currently seven days). An older PR that is not checked is marked
**Needs revalidation**, never silently reported as CI-ready or current. Six
bounded concurrent readers preserve GitHub listing order in the published board;
an authoritative read failure still aborts publication rather than fabricating
green evidence. The refresh must not make per-PR verification scale unboundedly
with historical inactive branches.

When the unprivileged coordinator cannot read the root-owned mode-0600 release
control or drift files directly, it consults the existing **root-published
protected-readback snapshots** for advisory status. Missing, invalid, or
unreadable evidence remains explicitly unknown; the board never uses these
snapshots to grant an owner approval, close the breaker, or deploy anything.

The coordinator uses the existing Root-published protected-readback snapshot
as a higher-fidelity **advisory** production observation when it is later than
repository documentation, verifying exact last-known-good and revalidated
revision identity before displaying it. Freshness is based on the original
Root revalidation time and current drift evidence: old revalidation remains
`revalidation_required` even when the last known-good revision is known.
When hosted on Jason, this existing renderer embeds a bounded host-provenance
marker that the **unchanged**, hash-pinned documentation publisher carries to
issue #526. GitHub-only refreshes preserve that later observation, expire
stale breaker/drift assertions, and never obtain deployment authority.
No new service or change to the immutable original publisher is required.

Production documentation closeout is an accepted release gate. Failure to
publish is not a reason to bypass that gate: the release must fail closed,
preserve its rollback evidence, and report a separately remediable publication
or monitoring defect rather than declaring a successful deployment.

## Autonomous TODO engineering readiness

The TODO roadmap is not itself an execution queue. A TODO becomes eligible for autonomous engineering only after an owner-approved readiness record declares the exact scope, dependencies, authority basis, safety class, required capabilities, acceptance test, production path, and `open_questions=none`. Material changes to that approved scope invalidate readiness and return the item to Design Review.

The readiness model is configuration/state-driven. Adding or approving another TODO should normally update the governed readiness record rather than require a new hard-coded runtime branch. Code remains appropriate for generic engine primitives, provider adapters, safety invariants, schema validation, and genuinely new capability families.

For every autonomously admitted TODO, the engineering coordinator must emit owner lifecycle events at three points: **started**, **blocked / needs decision**, and **production accepted**. Those events use the canonical governed Teams owner-notification path. A send is not considered delivered until an exact destination, durable message/correlation identity, and provider/readback verification are present. Transient failures receive bounded retry with duplicate suppression; persistent unverified delivery becomes a support/health condition instead of a silent success. Current Teams reliability is tracked in `SUPPORT-CONN-037`.

A blocked TODO does not expand authority and should not prevent independent approved TODOs from being evaluated. Constitutional change, new permission/secret requirements, client/provider scope expansion, disruptive production action, or unresolved material design ambiguity requires owner decision and returns the item to a non-executable state.

Canonical roadmap design item: `TODO-GOV-006`.

## Autonomous Support List

Approved open `SUPPORT-*` defects are an owner-authorized break/fix work queue, not merely advisory recommendations. When `support_autonomy.enabled=true`, Jason must reconcile the list continuously and may carry an eligible defect through diagnosis, bounded implementation, regression testing, repair PR creation, CI correction, J-CHANGE-002 eligibility, governed autonomous deployment, production acceptance, documentation, and closure without waiting for another owner `proceed` message.

The native implementation boundary is split deliberately:

- the Jason runtime performs bounded structured repair reasoning and has no shell, GitHub credential, or deployment authority;
- the rootless host support-repair worker owns isolated worktree/GitHub mechanics but has no model credential and may apply only exact-text edits that pass deterministic J-CHANGE-002 path, size, regression-test, and merge checks;
- the existing `deployment.repair.apply` capability and autonomous-repair host runner remain the only autonomous production deployment lane;
- support closure requires the item's explicit production acceptance criteria. CI success, merge, deployment, or generic health alone do not prove resolution.

A support item stops automatically only for a genuine governance/capability blocker: constitutional change, broader authority/permission, secret exposure, provider bypass, client-scope expansion, unapproved disruptive behavior, ambiguous evidence, denied repair path, bounded retry exhaustion, or missing acceptance evidence. A blocked item does not consume an active implementation slot; Jason continues other independent support items within the configured active-work limit.

For every autonomously claimed Support List item, the support-repair lane must emit owner lifecycle events through the same canonical governed Teams owner-notification path used for TODO engineering: **repair started**, **blocked / owner action required** when applicable, and **production-verified complete**. The start message identifies the support ID, defect summary, and repair scope. The blocked message identifies the exact blocker and required owner action. The completion message identifies the merged/deployed revision and the production acceptance evidence that proves the defect is resolved. A support fix is not "complete" for notification purposes merely because code was committed, CI passed, or a PR merged. Notification delivery uses the same durable message/correlation identity, provider/readback verification, bounded retry, duplicate suppression, and `SUPPORT-CONN-037` reliability requirements as TODO lifecycle messages.

### No paid AI/API reasoning — current Owner policy

The November 11 Owner decision (reaffirmed November 26) supersedes the earlier
metered-credit recovery procedure. Do not invoke hosted-credit diagnostics,
purchase credits, use API-key reasoning or paid fallbacks, or treat an old
billing receipt as current authorization. Preserve existing failed requests,
usage records and retry lineage; do not fabricate a credit-recovery receipt.
Routine development uses ChatGPT + Desktop Commander + GitHub. J-Man/J-Dev
remain optional under separately approved subscription-only routing. A local
model or subscription adapter must independently meet the applicable existing
reasoning and acceptance contract; neither an available model nor an account
sign-in proves an existing worker can resume a failed repair.

The old credit diagnostic and live semantic benchmark now deny before credential
resolution or provider access. Runtime validation rejects both legacy hosted
API flags. HTTP-runtime Compose disables those flags and removes dedicated
paid-AI credential mounts; future Ticket Core settings and service-manifest
projection also force them off. The installed protected Ticket Core and any
other live runtime/MCP configuration are separate governed activation scopes;
this source-only correction does not change their installed bytes, mounts,
identity, or service state. Verify exact per-component production configuration,
no paid route, unchanged protected peers, and the worker's real non-metered
repair outcome before claiming enforcement or recovery. Source-only work is not
production acceptance.

## Production boundary

Production remains governed by J-CHANGE-001 and the existing J-900/J-901 release pipeline.

The coordinator does not deploy.

Production promotion remains serialized and requires an exact merged main SHA.

The explicit `promote` path and the scheduled promotion path reserve the same
rollback-container headroom under the exclusive transaction lock **before**
root circuit-breaker revalidation or a production mutation. The existing bounded
retention routine removes only the oldest *exited, historically named* rollback
containers, keeping the newest 16, without touching running containers, Docker
images, immutable release records, or the pinned last-known-good release. A
cleanup error must stop promotion before the breaker or deployment. This
prevents a legitimate manual promotion from crossing the drift policy limit of
20 stopped rollback containers after preparing the release.

Normal releases remain human-approved. J-CHANGE-002 defines a narrow Autonomous Repair Release class where a new human production approval is not required when the change only restores previously approved behavior and passes every deterministic eligibility gate. Autonomous repair execution remains blocked until Jason's named governed deployment capability is enabled for that release class; classification alone is not deployment authority.

## Automation

`.github/workflows/development-release-control-board.yml` refreshes the board:

- after pushes to main;
- after meaningful pull-request lifecycle changes;
- after `Validate Jason` completes;
- hourly as a reconciliation backstop;
- on manual dispatch.

The workflow checks out trusted `main` even for pull-request-triggered refreshes. It never executes code from an unmerged PR with issue-write permission.

### Governed PR source integration


A PR is eligible only when it is open, non-draft, from the same repository, authored by an OWNER/MEMBER/COLLABORATOR, and contains the exact opt-in line `Integration automation: enabled`.

For an eligible PR:

1. if it is behind `main`, the host runs GitHub's native `gh pr update-branch` and performs no merge in that cycle;
2. the native update produces the normal PR synchronize event, so protected CI runs in the PR context GitHub requires;
3. a later cycle reads `gh pr checks --required` and separately requires configured additional security checks;
4. immediately before merge, the host rechecks that the PR still contains current `main`;
5. only then may it run `gh pr merge --merge`.

Conflicts, failed/missing/pending checks, ambiguous identity/scope, and infrastructure errors fail closed. One blocked PR does not authorize bypass and does not prevent independent eligible PRs from being evaluated.

The host reconciler is source-control automation only. It does not deploy production or grant runtime/provider authority.

## Failure behavior

If authoritative evidence cannot be retrieved, the refresh fails rather than publishing invented state.

If production evidence is stale, the board displays the recorded observation instead of treating it as live production proof.

A failed board refresh must not affect runtime, provider access, deployment state, or open development branches.

## Future increments

After this first evidence-only version proves reliable, future controlled increments may add:

- a real pre-production environment;
- exact candidate promotion into pre-production;
- pre-production acceptance evidence;
- richer dependency declarations between workstreams;
- dashboard/Teams presentation;
- explicit release-candidate designation.

Those increments must preserve the authority boundary above.


## TODO bridge: authoritative phase and summary integrity (SUPPORT-OPS-059 / #1099)

The TODO release bridge is a derived ledger, not an authority to invent a
development phase, treat PR readiness as completion, or override an owner
acceptance decision. For an owner-approved TODO with no merged development
PR, every bridge pass follows the durable development worker: blocked maps
to development_blocked; waiting_operational_acceptance,
waiting_external_dependency and waiting_sequenced_work remain unchanged.
Only an actual OPEN GitHub PR with an exact Development issue marker and
a matching numeric PR ID can justify waiting_development_merge.
No PR identity, a closed PR, a mismatched issue marker or invalid PR number
fails closed as development_blocked; no merge, release or acceptance is
inferred. The original owner-approved TODO-OPS-001 operational acceptance
state must survive a bridge reconciliation without a new development PR.

Record timestamps change only when record data changes. The final summary
is recomputed from the final item phases just before atomic persistence; a
source phase or summary inconsistency blocks publication. After writing,
the bridge reads back the persisted snapshot and validates the same
authoritative phase and count contract. Repeated no-op scans must preserve
the exact file bytes, including timestamps.

On a verified integrity contradiction, the bridge refuses to publish an
unsafe control-board state and creates a bounded private support defect
receipt under support-repair/todo-release-defects/. It updates existing
GitHub Support issue #1099 once per unique invariant failure. A failed
GitHub comment remains pending for a bounded future retry, without changing
the TODO state or granting a release/provider action.

Mixed-state regression covers blocked, sequenced, operational acceptance,
real awaiting-merge PR, missing PR, new TODO and historically completed
items. Production acceptance additionally requires MCP readback alignment,
no unrelated record regression and a separate exact-verified closeout
release; source-merge alone is not TODO completion.

## Bounded stale clean source recovery (owner-approved development)

When an exact approved development edit-plan response is successfully recorded
but execution reports `EvidenceToolError: stale worktree requires governed
clean-source recovery`, the worker can automatically readmit that blocked item
**once** after verifying the original request hash and successful reply, owner
approval/current focus, current `origin/main`, exact old managed Git identity,
clean tracked/untracked/**ignored** files and ancestry of the old source SHA.
It never reset/fast-forwards/deletes the old worktree or reuses old model edits.

Instead it initializes an independent, shallow Git checkout in the existing
owner-approved worktree sandbox, fetching the *already verified* `origin/main`
commit from the managed source via local Git file transport. It confirms the
fresh SHA, expected branch, remote, and clean status, then queues a completely
new approved `search_plan`. This intentionally avoids writing the protected
engineering source `.git/worktrees` metadata from the rootless systemd unit.
Re-admission respects shared active development/support capacity and excludes
external/dependency/approval blockers; failure leaves the old record blocked.
The new checkout and provenance fields are persisted for idempotent retries.
Existing independent CI, guarded PR integration, CCC and exact-SHA production
release authority remain unchanged. Source-only fixes are not proof of live
Teams approval or disk repair acceptance.

## Source-bound reasoning receipts and historical 429 replay (historical; paid route prohibited)

The content-addressed reasoning queue deduplicates requests by their exact
`kind`, `support_item`, `title`, `evidence`, `acceptance`, and `context` JSON.
A restarted development worker must **not** treat clearing a persisted request
ID as proof that a fresh provider call will run: reissuing an unchanged search
plan can immediately consume a previously failed response, including an old
`credit_balance_exhausted` error from before the independently verified credit
replenishment. This is *not* evidence of a new current billing failure.

The first diagnosing `search_plan` of any stale-clean-source recovery therefore
adds an immutable `stale_clean_source_recovery` context binding the verified
current main revision, previously verified source revision, exact previous
successful edit-plan request ID, and a single-retry limit. It is a new hashed
request even when an older model result used the same owner-approved scope.
New source SHA creates a distinct ID; old model edits are never reused.

For releases that already attempted the initial recovery before this fix,
`readmit_verified_cached_stale_response_replay()` accepts **one** additional
bounded retry only when the existing record proves: current owner approval
and dependency scope; a previously verified clean recovery checkout; an exact
hash-valid `search_plan` request; an attached failed response whose
`primary_provider_error_code=credit_balance_exhausted` and HTTP status 429;
its completion time strictly *before* the original recovery; and remaining
shared support/development capacity. The worker makes a separate current-source
clone, preserves all earlier evidence, and stores a one-use replay key.
A new 429 occurring after recovery, any malformed response, stale/dirty clone,
missing approval, or exhausted slot stays blocked. Provider bills and worker
responses are not rewritten. Source patch acceptance and release/CCC gates
remain independent; only exact-SHA Owner approval allows production activation.

## Finite evidence-budget completion (October 25, 2026)

The read-only source evidence loop is bounded to four turns by the authoritative
`config/engineering-supervisor-policy.json`. The previously deployed worker
allowed the model to request more evidence on its fourth follow-up; the host
correctly blocked a fifth turn, but owner-approved Teams Universal Approver
and purchasing development were left with terminal `source evidence turn
budget exhausted` records and no actionable source proposal.

On the fourth allowed tool response, the source broker now labels the next
`edit_plan` input `final_evidence_turn=true` and
`evidence_turns_remaining=0`. Hosted reasoning receives an explicit
**patch-or-precise-blocker** instruction. Further tool requests remain denied;
models never obtain shell, GitHub, provider, or policy-write authority.

For the two previously exhausted cases, the upgraded owner development worker
may make **one** additional final proposal, but only after independent proof
of an exact current released revision: production symlink SHA, protected
last-known-good SHA, closed Release Manager record with passing post-CCC and
preproduction, closed circuit breaker, fresh clean drift, and a source change
to the affected tools/reasoning worker. The record must still refer to an
Owner-approved open issue without dependency hold or a PR, exact pinned
fourth-turn model request, its immutable hash, a successful response consisting
of read-only evidence requests, and a clean original immutable clone. The
worker creates a **new** clean source clone from the released SHA, re-reads only
Git-tracked J-CHANGE-002-eligible excerpts, creates one new content-addressed
`edit_plan` request, and saves a nonrepeatable completion receipt. It does not
reset the four-turn evidence budget, consume historical model edits, modify
past responses, or promote anything to production. Unauthorized paths, missing
provider or identity proof, owner/dependency hold, missing capacity, incomplete
release verification, or another request for tools leave the job blocked.

A successful model response is still **not** acceptance. Exact-text code
changes, changed tests, protected CI and separate reviewed release/CCC gates
remain required; actual Teams Approve/Deny awaits independent human clicks.

### Governed no-paid-AI release and rollback boundary (November 26)

The live shared deployment path clones the predecessor's effective Docker
configuration, not the Compose defaults. Candidate and rollback must therefore
both project the exact disabled hosted flags and omit the two dedicated
read-only OpenAI AppRole mounts. Canonical runtime/MCP deployment explicitly
requires this existing clone-path profile. An ordinary clone is **not** the
first policy-transition executor: its failure handler restarts the original
container, so it must refuse a predecessor with paid flags or credentials.
No exception may restore that paid-enabled original. New Ticket Core
manifests exclude the two obsolete credentials and both paid flags; its
already accepted exact projection and live protected worker may change only
under its own governed successor. The source-only projection preserves
unrelated mounts, state, permissions and worker resource constraints.

The first no-paid transition needs one reviewed, authenticated exact action
with both host release locks, the active freeze and hold preserved, live
component/image custody, a separately verified non-metered rollback for
each component, unchanged peer service identities, and real health/ticket
scan acceptance. The installed M365-only scoped backport and financial-only
independent-component profile do not authorize this transition. Do not
repurpose them or run an ungoverned Docker replacement. A rehearsal image
or a read-only scope manifest cannot issue Owner authority.

### Exact initial no-paid-AI containment profile

The no_paid_ai_first_transition.py profile extends the existing governed native
container-release machinery with one fixed first-transition policy; it is not
an arbitrary Docker deployment interface. It reuses the root-installed audit
journal Docker engine, independent native protected CI attestor, existing Entra
Owner device-code verifier and both production locks. Source-only until the
exact protected-main candidate and all native required checks pass. Owner
approval is bound to the candidate, current live container IDs/images, config
and recovery hashes, source hashes, freeze/hold bytes, protected peers and
canonical ticket ledger identity. An externally SHA256-pinned root launcher
must use a clean private exact reviewed checkout and isolated Python. The
read-only native preflight must succeed before requesting this decision.

The initial transition retains all three existing immutable images and
source revisions (runtime, MCP and protected Ticket Core), both native
release controls, all unrelated credentials, state mounts, audit bindings,
commands and resource limits. It disables both hosted flags, blanks the
two model selectors (so the old credit diagnostic stops before credential
resolution), and removes only the six dedicated paid-AI AppRole mounts.
Root custody contains only the compliant recreation configuration, not a
restartable paid-enabled rollback configuration.

The exact release consumes one authenticated approval. Before stopping each
predecessor, disable Docker restart and rename it out of the native canonical
service name; remove that exact stopped ID without volume deletion. Validate
the compliant replacement before starting. Lost native responses are
reconciled by exact readback, not by starting the predecessor. Interruption
recovery uses only the existing root-private exact authorization and the
identical safe recreation spec; unexpected scope, foreign container, unrelated
drift or breaker reason fails closed. A failed health check must never
re-enable paid reasoning. It may leave a component unavailable, requiring
compliant recovery; it is not a successful release. Any existing open native
breaker must be independently revalidated by the established native controller
before final acceptance. No standing authorization or generic root execution
is installed by this profile.

Verify actual effective settings without a hosted probe; runtime and MCP local
health, two genuine distinct Ticket Core scans with zero duplicate items,
unchanged ledger identity and protected peers, exact no-paid configuration
and independent native drift must pass. Historical paid diagnostics must
not be invoked. This same-image configuration containment precedes later
ordinary source deployment (which retires the diagnostic in code). No
subscription-only reasoning provider or successful autonomous repair is
implied by disabling the prohibited route.

### Recovery of the interrupted no-paid first transition

The approved same-image transition at 753f25e2f511d0bf83da1b43588a6046bdc5752e
successfully removed the paid runtime route, but the runtime's legacy universal
query composition rejects a non-OpenAI client. Its MCP peer likewise has a
hosted-only investigation cutover. Do not restore the old paid-enabled
configuration. The corrected exact native startup profile derives the new
safe bodies from the immutable prior root-held plan. Only the runtime universal
query flag and MCP investigation-loop flag are additionally disabled. Base
governed local conversation remains enabled; the old Ticket Core body is
unchanged. The actual immutable images successfully constructed their full
runtime/worker compositions in network-disabled synthetic fixtures. This is
startup compatibility evidence, not proof of real provider reasoning quality.
The correction needs its own authenticated exact scope because the prior
approval did not contain the two cutover flags. It preserves the original
receipt, current known open breaker, freeze, hold, image revisions, peer
identities and ticket ledger; it cannot close the breaker. Verify health,
two real scans, no-paid configuration and native revalidation before closure.
The legacy universal query and investigation modes remain unavailable until
a separately governed non-metered reasoning route is implemented and accepted.
