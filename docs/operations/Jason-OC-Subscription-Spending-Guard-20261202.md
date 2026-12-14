# Jason OC subscription-only AI spending: incident and release requirements

Owner decision: December 2, 2026. Source issue #2931. This source record is
not a production spending gate, a new approval issuer, a spending authorization,
or a release approval.

## Operational evidence

The December 2 OpenClaw 2026.11.13 production gateway was healthy while native
Codex returned usage_limit_exceeded with workspace_owner_usage_limit_reached
and the explicit message "You hit your spend cap set in your workspace."
The 5-hour included allowance was 100% used, with a provider-supplied reset
of 2026-12-02 14:33:30 EST. The gateway reported one OAuth profile, zero
API keys, and no model fallback. Separate evidence showed workspace credits
decreasing during successful model runs while the included 5-hour window was
exhausted. OAuth identity alone does not guarantee non-chargeable activity.
Do not use token refresh, cooldown deletion, API keys, or a different
provider to evade a genuine allowance limit.

## Required admission and approval contract

- All AI model inference is subscription-only by default. A paid or
  credit-funded request, including a fallback or native subturn, is denied
  until a fresh exact-task approval is independently verified.
- Use existing Jason Teams approval service, canonical work identity, policy
  controls, immutable plan fingerprint, expiry/revocation and audit. One
  approval covers only one task, provider, account, model, maximum charges,
  bounded retry set and approved lifetime. Never infer permission from OAuth,
  a broad chat statement, a previous approval or a monthly workspace limit.
- A pre-dispatch control MUST be inside the actual provider call boundary,
  including tool-followup turns, cron, Teams, dashboard, J-Man and J-Dev.
  OpenClaw before_model_resolve and before_agent_start plugin hooks are
  NOT enforcement points: their exceptions are caught and ignored by the
  installed runner. Do not deploy a plugin-only spending guard.
- A quota percentage cannot alone prove that a long-running turn will remain
  inside the included allowance. Use a verified provider-side credit-spending
  block as the independent backstop. If the provider zero-extra-credit limit
  cannot be verified or safely combined with task-scoped paid authorization,
  fail closed, preserve work and request an exact task-specific decision.
- Use provider workspace/member credit controls to prohibit unapproved extra
  usage; disabling auto reload is an additional protection against purchases.
  Do not silently alter global workspace spending controls that could affect
  unrelated people. Any paid exception must preserve task isolation and a
  hard provider-side ceiling.
- An exhausted or unknown included allowance enters
  WAITING_INCLUDED_ALLOWANCE_RESET; retain tasks and attempt receipts.
  Poll read-only quota state conservatively; resume only when verified
  included access is available. Never burn credit-funded turns to test limits.
- Classify WORKSPACE_OWNER_USAGE_LIMIT_REACHED and
  WORKSPACE_MEMBER_USAGE_LIMIT_REACHED as terminal billing restrictions,
  never transient rate limits with rapid retry. The associated provider
  classifier source patch is stored in infrastructure/openclaw/patches.

## Review and operational completion

The classifier patch came from the pinned production image:
ghcr.io/openclaw/openclaw@sha256:b32d439d8814f1390e47aaa2cdae93c1afc1d3f2ccaa6638a3fc852babf635b2.
It passed seven focused classifier tests in an isolated source-only snapshot.
The entire retry path and full upstream suites remain unverified. Applying
this patch alone does NOT enforce subscription-only usage.

Before release, implement the shared native pre-call gate (not a fail-open
hook), integrate with the existing plan-grant ledger, validate against a
reliable provider credit-spending lock, and prove accounting separation.
Test included success, exhausted allowance, unknown/stale usage, wrong task,
expired/revoked grant, concurrent calls, fallback and retry, credit caps and
provider readback. Follow exact immutable revision, protected checks,
independent release gates and authenticated signed Teams release approval.
Do not declare production fixed until an actual Jason OC assistant reply is
observed with no unapproved credit use.

Source-only artifact. No production configuration is modified by this file.
