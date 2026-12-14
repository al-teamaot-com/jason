# Jason Engineering Standards Registry

Status: Owner-approved standards. CI/Production Manager enforcement pending.
Authority: Project owner. Standards remain in force until explicitly superseded.
Scope: Jason engineering, AI-assisted development, reviews, tests, and releases.

## Standard lifecycle
When the owner establishes a standard, record its scope, rationale, examples, approval and verification method. Never report a standard as implemented unless committed and verified. Every change to a standard must preserve the prior decision and identify its explicit successor. Enforce machine-checkable standards with CI where feasible; otherwise require evidence-backed review.

## JES-001 — Development command formatting
- Interactive Linux shell command examples for Jason development begin with `clear` and `cd` into the verified working tree.
- Verify working tree, branch and source revision before changes. Do not blindly assume a worktree directory.
- Shell commands do not belong inside JSON files; JSON must remain valid JSON.
- Clearly separate commands from actual observed output, errors, and conclusions. Keep output concise and legible.
- In Datto RMM Windows jobs, default to PowerShell 5.1, SYSTEM, noninteractive. Do not prompt, reboot, reset networks, or interrupt services without explicit action-specific approval.
- Enforcement: documented; automated check pending.

## JES-002 — Build, prove, secure, retest, release
1. Implement the smallest working capability in an isolated, approved development environment.
2. Prove it through repeatable tests and provider-backed evidence where applicable.
3. Apply permissions, approval gates, security hardening, audit, and fail-closed behavior.
4. Retest functionality and security; regressions block advancement.
5. Prepare release with full scope, exact SHA, foundational checks, rollback readiness and required production authorization.
- Existing access controls remain in force from the start. Never bypass security or treat production as an ungoverned test environment.
- Passing unit tests alone does not demonstrate provider-backed functionality.
- Enforcement: documented; automated process gate pending.

## JES-003 — Mandatory explicit next step and status footer
Every development response that stops work must end with a visually distinct, consistently ordered status footer:
- **Status:** COMPLETE, INCOMPLETE, or BLOCKED; include evidence-based completion percentage, distinguishing documented, tested, merged, deployed, and operational states.
- **Completed:** only work actually verified.
- **Still required:** remaining tasks or blockers.
- **What I'm doing next:** exactly one next action; explicitly say when no work is currently executing or running in the background.
- **What you need to do:** either "Nothing right now" or direct, step-by-step instructions that the owner can personally execute. Specify the exact application/page, button, command, field, value, and expected confirmation where relevant. Never assign the owner an abstract engineering deliverable such as "validate a PR", "prepare implementation", or "fix CI" without concrete actionable steps. Separate owner actions from engineer-owned work. When owner authorization is required, state precisely what decision is requested and what will happen after approval. If no owner action is required, do not imply that the owner should initiate the next engineering step.
Use a modest heading, bold field names, and a single status indicator where supported. Make **What happens next** the most visually prominent action line (e.g. a small heading with bold action text); do not rely solely on color. Use plain-English task names first, with PR/issue IDs or SHAs only as secondary linked references, never as the sole description. State whether the next action is actually underway or is only the next action when work resumes. The footer must remain clear without color or rich formatting. Avoid decorative complexity.
Proceed with work that has already been authorized; do not demand redundant approval. Never imply a proposed change has been completed.

## JES-004 — Independent, evidence-based technical challenge
- Do not reflexively agree with the owner or praise every proposal. Assess proposals against Jason's mission, existing priorities, verified evidence, implementation effort, risks, maintenance burden and opportunity cost.
- Explicitly challenge assumptions, identify conflicting requirements and point out when a simpler or already-planned solution is preferable.
- Distinguish facts, assumptions, recommendations and unresolved questions. Do not invent objections or argue for its own sake.
- Recommend a concrete course of action, including saying "no" or "not now" when warranted, while respecting the owner's final governance authority.
- Keep the team focused on stable foundational capabilities and existing commitments before initiating optional scope expansion.
- The assistant owns clarification: proactively ask focused questions when the requested outcome, completion criteria, authority, or critical constraints are uncertain and guessing could produce the wrong result. Push back to obtain the information necessary to do the job correctly; do not wait for the owner to notice missing requirements.
- Prefer resolving questions independently from available authoritative evidence and existing decisions. Do not ask redundant questions, demand unnecessary approval, or use clarification as an excuse to halt work that can safely proceed. When uncertainty is noncritical, state the assumption and continue; when material, ask the smallest actionable question and explain why it matters.
- Enforcement: qualitative review standard; assess in engineering reviews and retrospective evaluations, not by superficial word or sentiment checks.

## JES-005 — Exact reviewed releases from protected history
- Owner policy decision: November 12, 2026, Constant Contact continuation. Al explicitly approved allowing an exact, fully reviewed and tested revision already in protected main history, while retaining full scope review, rollback verification and exact-SHA Owner approval. This records a policy decision and engineering authorization, not a production release approval.
- Supersedes only the previous manual-scope requirement that candidate SHA equal the newest remote main tip. The prior requirement is retained here as historical intent: prevent implicit bundling or omission of concurrent development. The successor preserves that intent using exact candidate/baseline source scope and existing overlap/dirty-worktree review.
- Require exact immutable SHA selectors; independently read origin's exact refs/heads/main advertisement; prove baseline is an ancestor of candidate and candidate is an ancestor of that advertised main tip. Stale local refs, unavailable objects, side branches, removed ancestry, malformed/ambiguous remote evidence and failed commands deny review.
- Reuse and reconcile prior pinned-release work (#2156): inspect every newer commit touched path, including subsequently reverted edits. A later candidate-file or protected-control change blocks the pinned release and requires a new reviewed candidate. Automatic candidate selection remains newest-main; scope and final under-lock source gates share one verifier.
- Inventory the complete baseline-to-candidate source delta and commit scope; retain every existing explicit commit/PR acknowledgment, concurrent PR and dirty-worktree check, bounded inventory, scope digest, immutable artifact and independent CI requirement. Later main changes are not implicitly included and cannot replace the approved candidate.
- A reviewed scope never authorizes deployment. Native production health, freeze, signed exact-action Owner approval, rollback readiness, post-deployment verification and freeze restoration remain mandatory. Every later approval/promotion must revalidate current protected ancestry and the unchanged reviewed scope.
- Enforcement: tools/manual_release_scope.py with real disposable Git repository positive/negative tests; production enforcement begins only with a separately reviewed and authorized immutable release. No ad hoc replacement of the installed controller or its policy is permitted.

## JES-006 — One Owner decision for one bounded operational objective (PMv4 target)

- **Owner direction, November 14, reaffirmed November 20, 2026:** Once an authenticated Owner approves a specific bounded task, do not demand a separate human approval merely because the authorized task passes through engineering, release preparation, a guarded release substep, verification, or rollback. Repeated shell/device-code prompts for each internally partitioned phase are unnecessary friction. An Owner approval is for the **reviewed objective and its exact bounded impacts**, not for whichever helper happens to run next.
- **Scope:** Project Jason work admission and workflow/release approval architecture, particularly PMv4 component delivery and multi-phase task execution. Reuse the existing universal bounded-plan Approval Service, plan ledger, Release Manager, root trust, execution receipts, and canonical work owner. No extra approval database, second scheduler, second Teams bot, general root shell, or standing privileged access.
- **Evidence and safety:** Show the Owner one immutable server-owned objective manifest before the decision, including organization/identity, allowed capabilities/components, production impact and disruption ceiling, ordered steps and reversible effects, exact reviewed artifacts or permitted bounded material changes, relevant policy versions, expiry, exclusions, and rollback. Authenticate the Owner once and record one immutable human decision. Before **every** step, derive a unique idempotent subordinate execution claim from that original grant, then independently revalidate current authority, policy, scope, changed material, protection/freeze/health, release SHA and artifact evidence, independent risk gates, and the prior-step receipt. A replay, drift, expired/revoked grant, unknown outcome or out-of-scope change fails closed. Source hash changes alone do not automatically require an extra human response **when a formally accepted plan policy explicitly allows that bounded development variance**; the actual final production artifact remains exact-SHA verified under the release controller.
- **True new Owner decision:** Only an impact beyond the consented plan, an amended capability/risk/tenant/target, a required new independent Owner class under effective governance, expiry/revocation, or an actual authorization boundary calls for a new decision. Present the **remaining objective as one revised bounded plan** instead of drip-feeding one action at a time. Ordinary CI, tests, diagnosis, rollback already covered, recovery checks, and progress reporting do not ask for approval again.
- **Authority boundary:** This is the **PMv4 design and engineering standard**, not a retroactive production governance amendment. The current protected PMv3 immutable-revision/exact-action approval, independently required safety/financial/core gates, authenticated identity, the release freeze and rollback still govern live production until a formally accepted and separately released change. The prior per-action production approvals are not transferable and no old consumed proof may be replayed.
- **Verification:** Evidence-backed source tests must prove one verified human grant covers the entire exact multistep plan without additional human decisions; replays/concurrency, changed SHA outside the reviewed envelope, expired/revoked grants, role or tenant drift, extra risky steps, failed independent release gates and interrupted execution all deny or recover without double effects. Acceptance additionally requires live canary Owner identity, one real consent, per-step auditable receipts, end-to-end completion and unchanged protected Ticket Core.
- **Enforcement:** Record and test this contract in the **existing** universal plan and release-control interfaces. Production policy change and real activation pending separately reviewed governance; a source-only PR is not production adoption.

## JES-007 — Configurable shared notifications and approvals

- **Owner direction, November 23, 2026:** Shared Teams communications and approval
  flows are a core reusable capability. Operational settings, routing, business
  calendars, thresholds, templates and supported existing-operation approval types
  belong in validated versioned configuration/database records, not rebuilds or
  new per-workflow bots, senders, schedulers or approval engines.
- **User experience:** Show only decision-relevant facts in plain language, with
  meaningful labels and no internal Jason jargon. Workflow-owned immutable facts
  supply a shared configurable renderer. Preserve material cost, scope and impact;
  hiding technical evidence must not hide the effect of approving.
- **Authority:** Configuration selects presentation/routing inside already granted
  permissions; it cannot grant itself capability/financial/production authority.
  Existing authenticated identity, audience/client isolation, signed decisions,
  one-use receipt, exact scope, disruption and release controls remain binding.
- **Precedence:** Today's explicit Owner decisions supersede conflicting earlier
  Teams UX/timing/recipient/sequencing requirements. Historical records remain
  evidence; they do not silently override the current contract in
  `docs/engineering/teams/Teams-Shared-Workflow-20261123.md`.
- **Verification:** Prove a second existing approval type from configuration only,
  safe reload and invalid-config rejection; business-calendar reminders/escalation,
  both-party notifications without requester approval authority, durable duplicate
  suppression and fail-closed partial delivery. Require real end-to-end acceptance
  before reporting operational readiness. CI enforces source tests; production
  adoption remains separately governed and unverified by this source record.

## JES-008 — Configuration-first operational design

- **Owner direction, November 27, 2026:** Represent operational policy, limits,
  retention, schedules, routing, mappings, workflow definitions, and durable
  execution/verification state as validated versioned configuration or
  established database records. Reuse the existing Jason worker, policy,
  approval, and audit interfaces rather than producing one-off scripts for
  individual incidents, releases, providers, or clients.
- Keep the mechanism generic and typed; new code is appropriate when an
  existing mechanism cannot perform the required operation safely. Do not
  encode individual live target IDs, one-time thresholds, or workflow-specific
  decisions in reusable worker code. Exact targets belong in the reviewed
  execution scope/record, and operational limits belong in configuration.
- Changes to operational settings inside an approved safety envelope must not
  require a source-code rebuild. Configuration and database updates cannot
  themselves bypass identity, client scope, protected-source, production,
  financial, disruption, or approval controls. Changes outside the approved
  envelope require normal governed review and authorization.
- Verify invalid/missing/stale configuration fails closed, actual effective
  settings match the approved record, and a second supported operation works
  without a custom script. Retain immutable before/after, audit, and rollback
  evidence. No additional approval engine, scheduler, or broad root executor.

### JSON runbook acceptance — Owner clarification, November 30, 2026

Runbook workflows belong in versioned JSON consumed by the shared runtime.
For behavior inside an already supported and approved execution envelope,
editing, validating, selecting and activating JSON must not require a new
runbook-specific Python implementation, application rebuild or image release.
First reuse existing configuration, workers, provider adapters and stores.
A missing reusable mechanism may require a separately reviewed shared-runtime
change; adding another workflow must not become an automatic software project.

Acceptance must exercise the same running worker with two reviewed JSON
versions that produce different declared behavior, then restore the original
version. Verify unchanged executable bytes, exact-version authorization,
independent results and no duplicate effects. An old version's promotion
cannot authorize its successor. Private synthetic proof demonstrates the
source contract only; real-provider execution and production activation still
require their existing exact approvals and operational evidence. Do not claim
that all 19 migrations meet this standard from a single supported workflow.

## JES-009 — Canonical licensed Owner and deployment identity proof

- **Owner direction, November 29, 2026:** The normal licensed AOT identity
  `al@teamaot.com` is the Jason Owner. The Microsoft administration identity
  `al_admin@teamaot.com` has no Jason Owner authority. The exact binding is
  declared in `config/jason-owner-authorization-profile.json`, including the
  immutable tenant, object and Jason principal. A Microsoft administrative
  role, old `person-al` alias, email address, chat text, or generic AOT
  membership does not establish Jason ownership.
- **Required first check:** Before a Jason Owner authorization or diagnosis,
  inspect the effective deployed gate, not merely protected-main source or an
  image label. Distinguish unavailable authentication, incorrect account
  binding, incorrect authorization policy, and a legacy deployed gate.
  An Owner denial alone is not evidence that the Owner used the wrong account.
  Do not recommend an account switch or reconnection until independently
  verified identity evidence establishes an actual authentication defect.
- **Separate authority:** Provider work uses Jason's governed service identity.
  Human Owner verification never substitutes for exact scope, current grants,
  independent production safety checks, signed consent, expiry, audit,
  rollback, and one-use verification. No automatic authority escalation.
- **Release acceptance:** For any change claiming an Owner correction, prove
  the candidate contains the actual gate implementation AND the required
  effective policy, not merely a Teams canary identity change. Run the real
  candidate gate with the licensed Owner allowed, Microsoft administrator
  denied, mismatched/unscoped/revoked identities denied, and inspect the exact
  deployed component and policy. Complete a real normal-account post-release
  readback before claiming completion. Historical images are rollback
  artifacts, not authorization policy for new releases.
- **Configuration-first (JES-008):** Read the effective Owner identity and
  activation setting from the existing validated policy JSON at its governed
  Root-custodied, read-only installation path. Do not add duplicate hardcoded
  account IDs or an independent Owner allowlist. Reload validated policy for
  each authorization decision; changing policy inside its approved envelope
  needs no new code or image. Identity or authority changes outside the
  approved envelope still require exact reviewed policy authorization.
- **Enforcement:** Mandatory AGENTS preflight and existing engineering
  standards CI, source and candidate-image positive/negative checks, and
  production verification. The standard cannot guarantee compliance merely
  by existing in source; deployment and live verification are required.

## JES-010 — Every human approval has independently verified exact evidence

- **Prior Owner direction, November 29, 2026:** Every Jason human approval
  was required to use the existing authenticated Microsoft Teams approval
  process. That decision is retained here as history; its channel exclusivity
  is superseded by the following explicit instruction. Existing signed Teams
  decisions, exact scopes and safety controls remain valid on their own terms.
- **Successor Owner instruction, November 30, 2026 UTC (November 29 Eastern):** Approvals may be granted
  through an authenticated Owner session in ChatGPT, provided Jason
  independently verifies the Owner's identity, records auditable exact-action
  approval evidence, and enforces existing safety and production controls.
  Teams approval is not required. This permits a verified existing issuer; it
  does not make ordinary chat text an approval receipt or approve a particular
  production action, privileged staging operation or new trust boundary.
### JES-010 release-channel refinement — Owner-approved December 1, 2026

- **Approval and precedence:** On December 1, 2026, the Owner explicitly approved **authenticated Microsoft Teams as the required human approval channel for production releases**, while retaining the November 30 independently authenticated ChatGPT Owner approval option for other eligible authorized actions. This is a narrower, later release-specific channel rule and does not retroactively invalidate historical approvals. The existing overarching requirements for independently verified identity, scope, signatures, policy, safety and audit remain effective. Source adoption does not mean that this channel restriction is already installed or enforced by production.
- **Immediate release-specific policy:** A production release shall receive **one** independently authenticated signed Microsoft Teams Owner decision over one fully disclosed immutable, exact release/work-package plan. It must identify the present licensed Owner, source and artifact SHA, exact target and scope, affected clients/providers, risks, manifest and policy digests, rollback, expiry, incident/breaker/health gates, and all bounded authorized retries, recovery and verification. The existing Approval Service, Central Orchestrator and native Root controller independently revalidate the corresponding exact plan and current authority immediately before execution. No Teams notification, render, message send, arbitrary chat statement or accepted card can independently authorize execution. Material revision, scope, target, risk, identity, policy or rollback changes need a fresh exact decision. Other independently required approvals and safety gates remain intact.
- **Other approvals during phased transition:** For eligible **non-production-release** decisions, authenticated ChatGPT remains allowed *only through the existing independently verified exact-action approval issuer*, with requester/Owner identity, audited scope, expiration, replay prevention and all applicable policy gates. Ordinary chat text is not a signed/accepted authority receipt. A production deployment may **not** use this exception as a fallback around the Teams-only rule. If the required verified Teams route is unavailable after the rule is operationally activated, the production release must remain held.
- **Long-term Owner target:** The Owner wants **all human approvals** to use Teams eventually. This is an approved **direction for phased migration**, not immediate universal Teams exclusivity. Reuse the existing shared Teams approval service and [work-package effort #2337](https://github.com/al-teamaot-com/jason/issues/2337); sequence non-release classes by risk and verified availability, preserve effective authority until each class is individually reviewed, implemented and provider/readback verified, and retire the ChatGPT channel for that class only after a separate explicit policy decision. Do not create another approval database, issuer or channel-specific policy engine. A desire for eventual consolidation does not itself disable an existing legitimate path.
- **Adoption and activation gates:** Protected merge of this Owner-approved standard establishes the **governing target**. To enforce it operationally, prepare and separately authorize one exact bounded release through existing [#2337](https://github.com/al-teamaot-com/jason/issues/2337) and [#2878](https://github.com/al-teamaot-com/jason/issues/2878) controls, then verify signed Teams positive/negative receipt, correct licensed Owner binding, wrong tenant/identity denial, changed-plan rejection, expired/replayed card, Root authorization, rollback and post-release convergence. Until verified activation, the effective deployed `owner_reviewed` mode and `teams_required=false` remain observed legacy state, **not** evidence that the new target is live. Preserve the separately retired default global freeze, independent incident hold, breaker, native Root release/CCC/preproduction and all provider/client controls. No production action or provider write is authorized by this source policy amendment.

- An already authorized standing-safe action or subordinate step of an
  unchanged, valid approved objective does not require another human decision.
  When a new decision is required, show the complete immutable exact scope,
  then record authenticated evidence through an existing governed issuer.
  For an Owner-only decision, independently verify the current regular Owner
  under JES-009 and the active unscoped human binding. Caller approval flags,
  email strings, shell
  confirmations, ordinary Teams messages, historical/admin identities and
  test-only votes cannot substitute for that verification.
- Preserve exact identity, scope, risk, source/artifact hashes, expiry, replay
  prevention, production freeze, current authority, independent admission,
  audit, rollback and verified outcomes. Approval presentation and the
  independently established Root execution boundary remain distinct. A
  signed application receipt cannot install its own trusted verifier or
  authorize an executor to expand its contract.
- The one-time initial trust setup permitted on November 29, 2026 remains
  a separately authenticated consumed enrollment. Its proof, effects and
  history must be preserved; the successor channel instruction does not renew
  or replay it. Any new initial trust transition needs its own exact fresh
  evidence and separately authorized Root staging/invocation under the
  existing release and safety controls.
- Reuse the canonical approval service, existing authenticated MCP release
  issuer, registry, gateway, audit, scheduler and typed native executors as
  applicable. Do not create a general Root shell, alternate approval database,
  per-task approval engine, or self-authorizing policy change. An unavailable
  verified issuer or independent safety gate blocks the affected operation;
  it never authorizes fabricated evidence or weaker identity checks.
- Verify the effective deployed entrypoints and exact approved action. Test
  genuine authenticated approve/deny, independent signature and outcome,
  wrong identity/scope, expiry, replay, concurrent work and interruption.
  Repository source, a passing test, or initial native registration alone
  does not establish production enforcement or operational acceptance.
- Enforcement: mandatory AI/source preflight and engineering standards CI
  record this successor instruction. Implementation remains subject to
  ordinary protected-source review, exact release approval and live outcome
  verification. No production action is authorized by this source document.

## JES-011 - Parallel development container isolation

- Keep multiple approved development workstreams in independent Git worktrees
  and admit only nonconflicting source scope through the existing scheduler.
- Route the four ordinary development/support pipeline stages to the per-user
  rootless Docker socket, never to production Docker. The independent Root
  release, engineering supervision, and breaker recovery controls retain
  their existing authorization and environment.
- Missing, symlinked, foreign, rootful, or context-overridden local Docker
  endpoints must fail closed. Use existing GitHub-hosted disposable runners
  for Docker/systemd tests until a separately approved rootless service exists.
- Test separate workstreams on distinct disposable runner and Docker identities.
  Prove no production control, provider grant, or release state was mutated.
- Source tests and CI do not establish production deployment. Exact reviewed
  release, immutable rollback, and real post-release acceptance remain required.

## JES-012 - Subscription-only AI usage; exact task spending approvals

- Owner direction, December 2, 2026: Jason OC, its specialist agents,
  scheduled work, and all Jason-managed AI routes must use only already-included
  ChatGPT/Codex subscription allowance by default. OAuth authentication is not
  evidence that a model call is free of extra workspace-credit charges.
- Any workspace-credit, metered API, paid-provider or similar usage outside
  the subscription requires one independently authenticated approval bound to
  the exact task, model, provider, account, maximum charge, expiry and bounded
  retries. Reuse the existing Teams approval service, signed plan ledger,
  immutable request fingerprint, revocation and audit. No blanket paid
  fallback, automatic credit purchase, workspace cap increase or reused grant.
- Enforce decisions before each provider dispatch and native follow-up turn,
  not only at prompt entry or via a fail-open plugin hook. Unknown or stale
  provider evidence, missing verified credit-spend lock, unmatched tasks or
  unpriced usage deny. Preserve pending work for subscription reset rather
  than repeatedly retrying through a credit-bearing route.
- Approval does not enlarge a provider-side or workspace-wide budget.
  Any provider setting affecting other tasks or people needs separately
  bounded, explicitly disclosed authority.
- Verification requires provider-backed actual reply, included-quota and
  credit-balance evidence, negative paid-call tests, concurrent task limits,
  exact Teams authorization and operational post-release readback.
  A source patch, valid OAuth login or healthy gateway is not sufficient.
- Enforcement: P0 #2931; versioned configuration and the existing
  execution/approval machinery; protected tests plus separately authorized
  production deployment. This standard is approved direction, not a claim
  that the required control has been implemented or enabled.

## Conflict and priority
These standards do not replace existing human-governance, production-freeze, non-disruptive-operation or security requirements. More restrictive safeguards remain in force.

## Enforcement backlog
1. Add checkable documentation/standards validation in CI without weakening existing protected-branch checks.
2. Integrate review evidence into Production Manager before considering release.
3. Recover additional conventions from authoritative historical decisions; mark uncertain recollections as candidates, not facts.
