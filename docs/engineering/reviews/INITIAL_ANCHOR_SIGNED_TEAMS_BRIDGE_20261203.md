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

## Reuse existing mechanisms, no second approver

`tools/owner_objective_initial_anchor_teams.py` is a **read-only adapter**
between the original exact plan builder and the existing
`ReviewedNativeProfile` / `RootObjectiveStore` / signed Teams claim logic.
It creates exactly one typed approval-infrastructure review for the previously
defined `ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR` action and
`initial-independent-anchor-admission-v1` schema, with original source,
rollback, manifest and immutable full scope hashes. It explicitly retains
existing native grants and forbids provider or arbitrary file effects.

The reference reader accepts only the canonical RootObjectiveStore, a signed
gateway verifier, a claim whose complete original step equals that reviewed
profile, a verified current licensed regular Owner binding, the pinned original
Owner policy bytes and an independently registered exact profile. Immediately
before reading any approval claim, it re-reads the *current installed*
Root-owned 0644 release policy, rejects any other channel, altered schema,
non-Boolean freeze or absence of the file, and never trusts caller JSON. A
read-only test against the actual Jason Root policy verified the file identity
and digest without changing it. Historical
signature, provider-message correlation, card challenge, expiry-at-acceptance
and immutable root claim are verified by the existing Root store; no caller
boolean or unverified JSON proof is treated as authentication. Already terminal
claims are refused for fresh readmission. The adapter has **no approval issuer,
Root executor, staging, installation or production write entrypoint**.

The existing v1 `release.approval.maintenance.refresh@1` catalog name is
retained ONLY to express the independently reviewable current-v1 operation
profile. **This DOES NOT permit repurposing the installed v1 refresh handler**
to execute a different action; the initial-anchor action/schema still requires
a separately reviewed and installed typed Root action binding. A mere matching
capability name, source merge or signed Teams card is not authority.

## Remaining exact engineering and deployment work

1. Extend the existing pinned Root native objective registrar and fixed
   initial-anchor installer to admit this *distinct* reviewed action/schema
   through the original signed Teams `RootObjectiveStore` path. Integrate
   independent current-Owner, signed gateway, source/CI, protected-LKG,
   original freeze/hold/breaker, immutable source and exact v1 before-image
   checks **before** a one-use Root claim is accepted. Do not route it through
   generic refresh, a client/provider capability, or an alternate Root shell.
2. Change **fresh forward** initial-anchor installation to consume one current,
   originally signed Teams claim and retain its reference. Preserve historical
   legacy MCP receipt and interrupted rollback recovery as immutable evidence;
   never let a historical/expired/terminal MCP receipt authorize a new install.
   Continue to use the original transaction ledger, journal pause/drain/restore,
   before/after byte custody, same two consumer reloads and exact rollback.
3. Independently review and integrate source with all protected CI, disposable
   real UID0 tests and current-main checks. Prepare the complete exact Root
   source installation and original Teams work-package card; approve through
   the independently authenticated licensed Owner in Microsoft Teams.
   No source-only approval grants production or privileged Root invocation.
4. Verify live registered v2 contracts and Root readback without collateral
   regression. Then separately review the bounded SUPPORT-OPS-054 action in
   PR #2936, retain its independent original Teams scope, execute the two
   actual claimed cycles, verify real diagnostic progress and governed timer
   closeout. Preserve the old retired engineering units.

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
