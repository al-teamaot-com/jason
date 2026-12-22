# Retired Release Manager: native signed controller refresh

**Status:** source development only. No Root installation, Owner production approval, signed controller cutover, or MCP canary promotion has occurred.

## Problem and selected smallest authorized design

The pre-existing Root retirement receipt permanently retired the autonomous engineering timer/service and retained the independent self-heal watchdog. The protected-main MCP builder now supports the running Root-attested component image, but its updated Release Manager source cannot simply be copied over the installed controller. Both the Root engineering-manager guard and the independently pinned coordinated-release host enforce the old exact runner identity. Altering only one file would deliberately fail closed.

A bounded maintenance profile is added to the **existing native engineering-manager installer**. It reuses the exact protected-main Git/CI review, pinned native Root helpers, canonical licensed Entra Owner verifier, production locks, immutable before/after images, atomic file replacement and one-use accepted receipt. No additional daemon, timer, generic privileged API, source build workflow, publisher, or permanent new approval channel is created.

## Immutable update scope

The seven file changes are the existing operator-owned Release Manager runner and manager-routing client; the existing Root-owned manager guard; the existing Root-owned coordinated-release host; the existing Root policy's single host file-hash field; and two immutable Root-custodied copies of the new runner and client under the source revision. The client validates precisely those two newer artifact paths from the signed Root guard, while every other artifact stays rooted in the unchanged original retirement receipt.

One new Root-owned accepted successor receipt is published **after** these changes, bound to the original unmodified retirement receipt, exact source SHA, approved scope, licensed Owner object ID and immutable artifact hashes. All other receipt, historical code, component image, source revision, unit and security paths remain untouched.

The historical immutable host-fingerprint reader remains untouched. This new controller-only maintenance preflight independently requires a verified signed Root retirement and projects **only** the removed `jason-pmv4-engineering.timer` from the old LKG schedule; it rejects any other schedule change or changed host fingerprint. Ordinary legacy operations retain their original strict baseline check.

The watchdog timer and the two coordinated-release triggers may be briefly stopped then restored while their service processes finish naturally. The retired engineering units stay absent. Application containers, Ticket Core, Teams Gateway, production freeze, credentials, provider data and business workflows are not modified.

The operation writes an exact Owner approval and before/after journal before changing any file; a failed mutation rolls back only expected bytes. A separate **rollback-only** recovery mode accepts only an existing, fully matched Owner journal. Foreign values and concurrent state changes deny rollback instead of overwriting them. Original signed history is preserved.

## Acceptance and remaining authority

The tests must prove the exact policy delta, Owner identity rejection, altered predecessor receipt/host/runner rejection, no synthetic authority, successful atomic rollback and refusal to overwrite foreign rollback bytes. CI for the reviewed source must pass on protected main.

Read-only Root preflight must derive the exact entire scope and confirm the installed watchdog-only guard, idle release listeners, protected component identities and effective policy. The source-only PR, tests and GitHub checks do **not** authorize privileged installation.

A separately authenticated **licensed Owner** decision for the resulting exact Root scope is required before calling the native apply operation. Historical Owner approvals, ordinary chat assent and Microsoft administrative identity are not replacement evidence. The installed Root signer must independently bind the actor and scope and run the native rollback/health gates.

Only after Root installation and postflight can the existing updated Release Manager build the three-line MCP canary from the current Root-attested MCP image. The eventual promotion still requires an exact eligible governed release and independent live verification of source, image, API, ticket health, watchdog, drift and rollback readiness.

## December 1 continuation: accepted successor, repeatable versioned controller, Teams-only channel

**Historical correction.** The initial Root-signed controller refresh **was** installed
and independently accepted on Jason at 2026-12-01T10:38:50Z, receipt
`/etc/jason-owner-release/pmv4-e/release-manager-controller-successor-accepted.json`,
source `9f7b36c50de8277ab1a0f2035164acb4db8637b3`. The earlier section
above describes its original source-only proposal, not its current operational
state. That one-time receipt remains an immutable historical predecessor: the
old installer correctly refuses a second first-refresh transaction. The later
retirement-safe breaker correction was protected-merged in PR #2910 and passed
its isolated read-only host precheck, but the updated controller bytes were **not**
installed by that merge. Root's drift watchdog recovered to PASS, and the
breaker subsequently closed through its existing governed recovery procedure.

### Exact v2 controller successor (source-only until approved)

The existing Root-isolated `--retired-manager-refresh` maintenance operation
selects a **v2 advance** only after an already accepted first Root receipt.
It does not create a daemon, queue, approval issuer, recovery mechanism, or
second controller. It retains all previous Root receipts and appends only a
Root-owned, 0444 file beneath the bounded
`/etc/jason-owner-release/pmv4-e/release-manager-controller-advances/`
revision chain. The current Root manager guard and independent coordinated
host must both verify the same linear chain, the exact prior receipt digest,
old/new runner and client identities, immutable retirement anchor, no fork,
no gap, no replays, Owner identity and non-production authority flags. The
transaction reuses pinned CI, exact source review, signed licensed Owner
scope, shared lock, bounded listener pause, full before/after images,
independent health/readback and compare-and-swap rollback. Foreign rollback
bytes fail closed. The retired engineering timer is never reinstated.

The v2 signed scope now includes the synchronized Root-pinned proof closure:
`scoped_backport_coordinated_host.py`, `scoped_backport_coordinated_root.py`,
Root's installed `implementation/kernel/signed_owner_release_v2.py`, the
separate native `owner_signed_release_v2.py`, the immutable Root installation
policy's corresponding three digests, the Root manager guard, the
operator-owned Release Manager and client, and immutable Root revision copies
of the runner and client. Both proof copies are *byte-identical*, and the
operator's independent native verifier pin must match their reviewed digest.
A partially changed host, proof, dispatcher or legacy manager must fail
closed rather than offer an alternate release channel.

### One Teams Owner decision, only after explicit policy activation

JES-010 adopts **one signed Microsoft Teams Owner decision per exact bounded
production release**. The existing Root-native
`CoordinatedReleaseObjective` already independently validates the original
signed Teams plan, exact component/source/rollback scope, active licensed Owner,
nonce/expiry/replay, and reauthorization under the release lock. This is the
only accepted release transaction when the separately authorized Root setting
`release_approval_channel` is `signed_teams_owner_only`.

The existing Root-owned 0644 deployment JSON remains the *only* common
operating setting for the old Release Manager and coordinated Root controller:
`/etc/jason-owner-release/normal-release-policy/deployment.json`. The parser
accepts the current schema1.0 `{schema_version, production_freeze}` exactly,
or the same two keys plus `release_approval_channel` with an enumerated value.
The reviewed source candidate is
`config/production-release-channel-teams-only-candidate.json`, **not selected
or installed**. The current `production_freeze=false` default-retirement policy
is preserved. An unknown setting or changed file custody fails closed. When
signed Teams-only is enabled under an exact approved Root policy transaction:

- The legacy/unfrozen Release Manager denies MCP OAuth-only production
  approvals even if an old signed grant is still present;
- The native coordinated CLI rejects that old bearer promotion path;
- The native Root host refuses to journal a non-Teams decision even if an
  alternate caller reaches the underlying promotion helper;
- The original Teams-plan claim is independently verified *again* by the
  Root worker and coordinated host, then consumed exactly once.

This does **not** change the Teams policy for unrelated non-release actions,
allow a ChatGPT message/processed marker as release authority, or waive
release source, rollback, breaker, drift, CCC or Root policy gates.

### Operational admission still required

1. Protected-main review and CI, including positive/negative chain, Teams
   channel, forged claim, expiry/replay, rollback and retained legacy tests.
2. Read-only current-revision Root/native preflight for the exact **v2** chain
   and synchronized proof files. No first-refresh replay.
3. One separately authenticated Owner decision over the full immutable bounded
   installation scope; install through the **existing** native mechanism, then
   independently verify Root manager, both proof copies, timed services and
   rollback. A source merge is not permission to run Root apply.
4. Adopt `signed_teams_owner_only` through a separately reviewed and authenticated
   bounded Root configuration transaction using the existing governed
   publication/release infrastructure. Do **not** directly edit the Root
   configuration or assume the inert candidate is active.
5. Complete actual licensed-Owner Teams Approve/Deny, wrong identity, expired
   card, replay, changed scope, Root admission and application release
   acceptance. Independently read back `teams_required=true` and one signed
   release with clean drift and intact rollback.

**Current outcome is implementation/source validation only** until steps 2–5
are independently proven in the installed environment.

**Repeatable update rule:** Later accepted v2 revisions require a genuine changed
runner and/or routing client, not a gratuitous rewrite of every Root-pinned
component. When the already signed proof, native dispatcher, host worker or
Root policy digest is unchanged, the transaction records the same exact
before/after image and **does not replace that file**. Only changed, Root-pinned
bytes are atomically swapped. This distinction is covered by source regressions
and preserves unrelated installed hardening during future controller-only
maintenance.

## December 2 source-only follow-up: registered Root deployment-policy transaction

The existing signed controller revision is installed and independently verified.
The Owner-approved target `signed_teams_owner_only` remains **inactive** in the
effective Root-owned `normal-release-policy/deployment.json`. A source JSON
candidate does not authorize an in-place Root edit. The existing generic
Root JSON publisher is scoped to a different, initially absent policy
under `coordinated-readback`; do not redirect it to deployment.json or
change its security/custody contract implicitly.

This change **reuses the established native engineering-manager install
entrypoint** with a typed `--normal-release-channel` configuration profile.
It does not install a second worker, token issuer, scheduler, queue, new
approval service, arbitrary file writer, or standing provider permission.
The only permitted target is the existing Root-owned 0644 deployment JSON.
The exact reviewed before-image must retain `production_freeze=false` and
the existing legacy release channel. The reviewed source candidate has
the same schema and freeze value, with the single additional validated
`release_approval_channel=signed_teams_owner_only` setting.

Read-only preflight binds the **current signed protected-main SHA and CI**,
canonical licensed Owner profile, both identical installed Root release-proof
copies, their existing coordinated policy pin, the current Root enforcement
readback, fresh closed-breaker production health, unchanged incident hold,
and before/after bytes and custody into one SHA-256 scope. No Owner proof
is requested for a preflight.

A separately approved **exact authenticated licensed Owner** action
`ADOPT-EXACT-NORMAL-RELEASE-CHANNEL` may reuse the existing installed
Entra challenge and shared native Root locks. After rechecking that scope
and current source, it seals the original policy and Owner approval to
an immutable Root ledger, performs one atomic compare-and-swap of the
fixed deployment file, requires independent installed Root proof/host
readback of the newly selected channel, rechecks drift/breaker/hold,
then records a terminal result. It performs **zero container or service
restarts**, no provider write, no new release approval, and no freeze
or incident-hold change. Failures restore only the exact approved original
bytes; foreign bytes halt closed. Interrupted attempts can only recover
to the original policy under the original immutable Owner evidence.

### Operational rollout prerequisites and exclusions

This is **source review only** until a distinct exact-main protected merge,
native read-only preflight and fresh licensed Owner action are accepted.
The transaction does not by itself send Teams messages or grant a signed
Teams release. The existing canonical Teams plan issuer and coordinated
Root release objective are separate: genuine licensed Owner Approve/Deny,
wrong identity, expiry, replay, changed scope, exact Root admission,
outcome/rollback and one actually verified MCP release remain mandatory.

The running MCP container was independently observed on December 2 using
an older packaged `signed_owner_release_v2.py` without
`read_normal_release_approval_channel()`. The **installed Root controller**
has the checked, updated reader and is the production admission boundary.
The MCP `jason_mcp_status.release_approval_policy.teams_required` field
currently reflects an older protected-LKG `owner_reviewed` status and must
not be misrepresented as the new Root channel. Before claiming operational
activation, verify the actual mounted Root channel, host/dispatcher denial
of legacy bearer promotion, Teams signed claim admission and MCP-facing
status alignment in a separately reviewed release.

Finally, the original `release-51ac2fb902ae1346` MCP canary has an
immutable terminal `rollback_verified` transaction and consumed historical
Owner proof. It is **not eligible for another first attempt** under the
same release ID. A fresh governed release offer must have its own exact
manifest/rollback, checked capacity and newly authenticated Teams decision.
Do not delete or rewrite the historical transaction to make it eligible.


## December 12 Owner directive: restore signed Entra Owner release channel

The Owner explicitly superseded the Teams-exclusive release requirement for Autotask Full Owner API #3080. The existing native `--normal-release-channel` profile can publish the reverse exact policy image: root-owned `deployment.json` changes from `signed_teams_owner_only` to `legacy_oauth_owner`, with `production_freeze=false` unchanged. The same fixed, two-target Root transaction also replaces the exact previously pinned first-trust launcher with the reviewed Entra Owner-capable launcher; it preserves the original launcher's bytes in the same Root rollback ledger. A new immutable candidate source retains the historical Teams candidate for audit.

This transition retains the same protected-main CI attestation, original canonical Entra Owner identity, exact reviewed two-file scope, Root locks, compare-and-swap before/after images, common rollback and independent installed Root reader. No provider mutation, service restart, standing grant or release activation is permitted by this policy transaction. Old Teams approvals and expired MCP receipts cannot be reused. The separate first-trust Root installer must admit a newly issued, signed, exact one-use Owner MCP proof only after the effective channel has changed, followed by production readback. Until both gates are updated, the live Teams restriction remains effective.
