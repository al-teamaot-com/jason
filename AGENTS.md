# Jason AI Engineering Instructions

Before making development changes, read [Jason Engineering Standards](docs/engineering/JASON_ENGINEERING_STANDARDS.md) and the applicable repository instructions. Verify current worktree, branch and revision.

Follow JES-001, JES-002 and JES-003. Preserve unrelated development and reconcile concurrent changes. Work through isolated reviewed branches; never modify production without the required specific approval.

A verbal agreement, a committed file, a passing test, a merged PR and a production-verified capability are different states. Report each honestly.

At any stopping point, report verified completion percentage, a single concrete next action, who owns it and whether approval is required. Continue already-authorized work until a genuine blocker.

When the project owner establishes a new engineering standard, add it to the registry with scope, rationale and enforcement plan in the same authorized development workflow. Do not silently reinterpret prior standards.

## Mandatory Jason Owner identity preflight (JES-009)

For every Jason approval, Owner-only task, and authorization troubleshooting operation, first read `config/jason-owner-authorization-profile.json` and establish the **effective deployed** Owner gate. The regular licensed account `al@teamaot.com` is Jason's Owner; `al_admin@teamaot.com` is Microsoft administration only. Never infer the required account from a tool name containing `admin` or from an authorization denial. Independently verify the signed tenant/object ID and active unscoped Jason binding, not an email string. If the deployed policy is absent, legacy, or inconsistent, investigate Jason's source projection and effective configuration before asking the Owner to take any account action. Do not tell the Owner to switch accounts or reconnect merely because a legacy gate rejects access. Only the applicable exact authenticated Owner decision authorizes a production change.

## Mandatory configuration-first preflight (JES-008)

Keep configurable settings in the existing validated configuration or database, not hardcoded values, new per-workflow services, or image rebuilds for routine changes. Reuse existing policy readers, schedulers, workers and audit interfaces. Document approved bounds, validation, live reload/readback, immutable before/after evidence and rollback. Settings outside the approved safety envelope require the existing exact authorization; configuration cannot grant itself production, identity, provider, or client authority.

## Mandatory authenticated approval preflight (JES-010)

For every human approval, establish the effective deployed identity and decision
contract. An authenticated Owner session in ChatGPT may approve when Jason
independently verifies the Owner, retains auditable evidence for the exact action,
and enforces existing safety and production controls. Current Owner policy does
not require Teams. Plain chat text, a terminal confirmation, or a caller approval
flag alone does not establish verified identity or exact-action approval evidence.

The existing native release and approval-infrastructure maintenance handlers
require their original authenticated Teams approval evidence. Preserve that
deployed proof contract until a separately reviewed and authorized implementation
supports another route. A source policy amendment does not change a production
verifier, grant authority, or authorize deployment. The one-time initial trust
setup does not create standing approval authority.

Reuse the existing canonical approval service, registry and audit. Honor an
unchanged valid approved objective without repeated decisions. Assess each route
against the assigned objective, independent identity, exact scope, audit, expiry,
replay prevention and current safety gates; do not require migration to Teams
solely because an otherwise valid Owner route originates in ChatGPT. If no
verified deployed route can establish the required proof, fail closed and identify
the specific missing capability. Never fabricate or widen authorization.
