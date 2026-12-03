# Initial Root anchor: original signed Teams review adapter

Date: December 3, 2026. **SOURCE-ONLY REVIEW. NOT AN INSTALLED ROOT ACTION, SIGNED APPROVAL OR PRODUCTION RELEASE.**

## Observed baseline and reason

The independently read live Jason Root release-channel file is Root:Root mode 0644,
`release_approval_channel=signed_teams_owner_only`, `production_freeze=false`.
The live native registration still contains approval-maintenance.refresh@1,
controller-maintenance.upgrade@1 and production.native.promote@1.

Existing initial-anchor preparation and `InitialAnchorHost.apply_initial` in
`tools/owner_objective_current_install*.py` were authored for a pre-December
MCP Owner proof: `owner-mcp-...`, `authenticated_owner_exact_release` and
a separately pinned legacy service signing key. This proof is not the original
signed Teams Owner decision required for a **new** production release or Root
trust upgrade under the currently adopted policy. The old receipt and its
rollback history must remain verifiable as history, never fresh authority.

## Same native infrastructure, original Teams proof, no second approver

The original Root initial-anchor plan, original RootObjectiveStore, original
Ed25519 verified Teams gateway, existing licensed Owner policy, original Root
lock and immutable journal, and the existing V1 worker/listener are reused.
No independent approval engine, duplicate database, generic script runner,
human identity substitution, standing Root authority or provider write exists.

- tools/owner_objective_initial_anchor_teams.py binds the exact existing initial
  anchor source, rollback revision, before/after Root file images, manifest,
  immutable scope, native profile, Owner and source protection to one original
  Microsoft Teams signed decision. The sealed first-trust admission differs
  from ordinary schema3 action admission: the first upgrade cannot require
  schema3 to preexist. It requires the independently installed UID0 sealed
  source verifier, protected main, genuine GitHub CI, Root bundle closure
  and exact signed-only Root policy hash.
- The existing maintenance anchor source declares the distinct first-trust
  action/schema, with fixed review/preflight and Root handoff. The V1 native
  worker recognizes only that exact typed initial action, still denying
  unrelated or arbitrary V1 typed actions.
- The fixed Teams initial Root host reuses the ORIGINAL InitialAnchorHost
  transaction, durably recording consumed original signed-Teams claim and all
  before/after images BEFORE any production file effects. Existing Root file,
  listener, journal, two consumer health and rollback ports remain unchanged.
  The original RootStore receives separate verified success and rollback
  receipts; terminal or altered claims never authorize a new effect.
- Historical MCP receipts remain readable only to verify older transactions,
  never for a new Root upgrade. Post-crash recovery can revalidate its original
  source and retained Root journal without relying on latest GitHub CI or
  protected main. A post-schema3 restart can only finish the previously
  consumed exact Teams upgrade using its original V1 before-config; it cannot
  start another first-trust action.

## Remaining governed work and release boundary

1. Complete current-head hosted disposable real UID0 native tests and all
   protected GitHub checks; resolve source failures under this same draft PR.
2. Review/authorize protected source merge and exact independently source-pinned
   first Root source installation. A passing PR or chat consent cannot be
   relabeled an original Teams Owner signed production release.
3. Obtain one ORIGINAL signed licensed Owner Teams decision for the fully
   disclosed exact root source/rollback/consumer transition. Under the original
   held native Root lock, execute and verify actual live v2 admission, source
   receipts, two protected consumers and no collateral regression. No generic
   script, old MCP approval, unbounded shell or standing authority is permitted.
4. Separately approve reviewed bounded activation PR #2936 and verify two REAL
   SUPPORT-OPS-054 distinct scheduled diagnostic cycles, meaningful source
   progression and exact bounded timer closeout while preserving old retirement.

The current installed schema1 Root still lacks this source. It cannot execute
until independently reviewed, source-pinned and separately signed-release
authorized. Issue #2337 and #1304 remain open until actual operational
readback meets acceptance criteria.

## Tests and explicit exclusions

The new tests cover exact single-step profile binding, current licensed Owner,
recorded original gateway parameters, incorrect old MCP reference, modified
action/schema/capability/version/scope/manifest, owner-policy hash mismatch,
missing registration and terminal replay. The direct integration case signs
an actual Ed25519 original Teams envelope in a disposable RootObjectiveStore,
uses the real Root stage/delivery/claim/historical verification (not a mocked
verification method), rejects a modified signed response, records a test-only
native outcome and proves that its old consumed claim cannot be readmitted.
They assert the adapter itself performs no staging, claim, send, approval or
production operation. Surrounding
original signed-Teams, native initial-anchor and journal regression tests
continue to run, including the existing disposable UID0 native suite in the
Owner Objective Completion workflow.

**Not yet demonstrated:** a real original Microsoft Teams Owner click for this
specific initial upgrade, native Root registration of its distinct action,
initial v1-to-v2 source transaction, authenticated production release, actual
support repair progression or timer closure. Issue #2337 and #1304 remain open.
