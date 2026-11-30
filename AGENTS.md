# Jason AI Engineering Instructions

Before making development changes, read [Jason Engineering Standards](docs/engineering/JASON_ENGINEERING_STANDARDS.md) and the applicable repository instructions. Verify current worktree, branch and revision.

Follow JES-001, JES-002 and JES-003. Preserve unrelated development and reconcile concurrent changes. Work through isolated reviewed branches; never modify production without the required specific approval.

A verbal agreement, a committed file, a passing test, a merged PR and a production-verified capability are different states. Report each honestly.

At any stopping point, report verified completion percentage, a single concrete next action, who owns it and whether approval is required. Continue already-authorized work until a genuine blocker.

When the project owner establishes a new engineering standard, add it to the registry with scope, rationale and enforcement plan in the same authorized development workflow. Do not silently reinterpret prior standards.

## Mandatory parallel-development container isolation (JES-011)

On production Jason, ordinary development, CI, and integration tests must not
use the production Docker socket. Governed development subprocesses use a
user-owned rootless endpoint only; if it is unavailable, Docker-backed tests
must fail closed or run on an independently disposable GitHub-hosted runner.
Keep Root release-control and approved deployments in their separate authority
domain. Never add container-name exceptions to the drift watchdog, redirect
development back to production Docker, or infer production approval from tests.

## Mandatory Jason Owner identity preflight (JES-009)

For every Jason approval, Owner-only task, and authorization troubleshooting operation, first read `config/jason-owner-authorization-profile.json` and establish the **effective deployed** Owner gate. The regular licensed account `al@teamaot.com` is Jason's Owner; `al_admin@teamaot.com` is Microsoft administration only. Never infer the required account from a tool name containing `admin` or from an authorization denial. Independently verify the signed tenant/object ID and active unscoped Jason binding, not an email string. If the deployed policy is absent, legacy, or inconsistent, investigate Jason's source projection and effective configuration before asking the Owner to take any account action. Do not tell the Owner to switch accounts or reconnect merely because a legacy gate rejects access. Only the applicable exact authenticated Owner decision authorizes a production change.

## Mandatory configuration-first preflight (JES-008)

Keep configurable settings in the existing validated configuration or database, not hardcoded values, new per-workflow services, or image rebuilds for routine changes. Reuse existing policy readers, schedulers, workers and audit interfaces. Document approved bounds, validation, live reload/readback, immutable before/after evidence and rollback. Settings outside the approved safety envelope require the existing exact authorization; configuration cannot grant itself production, identity, provider, or client authority.

## Mandatory authenticated approval preflight (JES-010)

Every human approval requires an independently verified identity and auditable
exact-action evidence. The Owner's November 30, 2026 UTC (November 29 Eastern) instruction permits an
authenticated Owner session in ChatGPT when Jason independently verifies the
current regular Owner, records the exact decision, and enforces existing safety
and production controls. Preserve the existing authenticated Teams approval
service and its original signed decisions; Teams is no longer the only permitted
presentation channel. Plain chat text, shell confirmations, caller approval
flags, email addresses and historical/admin identities do not establish Owner
authority. Reuse an unchanged valid approval without demanding another decision.
Verify the effective deployed route, exact scope, expiry, replay protections,
freeze and independent admission before effects. Source support does not approve
or activate production changes or privileged Root staging/invocation. The
consumed one-time initial trust enrollment from November 29, 2026 is preserved
and cannot be reused. Fail closed when the required verified evidence or an
independent safety gate is unavailable; do not fabricate or widen authorization.

The installed ordinary native release and approval-maintenance handlers retain
their original signed Teams proof contract until an independently reviewed
and authorized deployment changes it. A source policy amendment cannot
change that verifier or reuse the consumed initial enrollment.
