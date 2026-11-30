# Root anchor rotation — governed native transaction

**State:** Reviewed engineering source only; no installation or production
execution. The separately enrolled transaction runner does not currently
exist on Jason. An approved three-file Root anchor repair is waiting for
an independently trusted execution path.

## Why this is necessary

The already-installed owner-objective maintenance service verifies a
Root-owned anchor and operates a registered signed approval-infrastructure
transaction. Its `REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE` profile has 12
specified target files. No Root anchor modules and no Root anchor pin manifest
are in that profile. Extending the caller-supplied request, deleting a
pre-existing pin, or editing Root bytes with ad hoc sudo would bypass that
boundary.

This candidate adds a **reusable, narrowly typed Root trust-anchor rotation
transaction**, not a general-purpose Root command runner. Its target set
comes exclusively from the already installed, independently pinned anchor
file inventory and only files with reviewed changes are permitted. Its
own trust-verification, Root maintenance-anchor verifier, native current
install plan, Root owner worker, and native plan/store signers cannot be
changed through the routine rotation transaction. Those need a separate
trust-migration review.

## Independent trust enrollment — not covered by existing approval

The runner can only start from the Root-owned, read-only installed path
`/usr/local/lib/jason/root-anchor-rotation/tools/owner_objective_anchor_rotation.py`
under Python `-I -B` and a Root-owned, mode-0400 exact installed trust
file `/etc/jason-owner-release/root-anchor-rotation-trust.json`.
The policy binds the runner's exact SHA256 and fixed anchor, pin, ledger,
listener and service paths. A source checkout is deliberately nonexecutable
as a privileged operator.

**Both of these are new Root targets, outside the Owner's prior three-target
repair approval.** They require an independent, reviewed Root bootstrap or
approved native enrollment transaction with its own exact-action Owner
authorization, immutable before/after and rollback, not direct shell
execution of a user-writable file. A known-good installed native executor
must not be edited or its target allowlist widened to enroll the runner.
Until enrollment is verified, all rotation execution is blocked.

## Ordinary exact Root rotation

After trust enrollment and any required signed approval-route admission:

1. Verify installed Root code and trust SHA, installed owner-objective
   anchor closure, native Root owner identity, protected Main and required
   CI evidence. Reconstruct every proposed module from immutable reviewed
   Git objects; never execute them from a developer checkout.
2. Derive the only permitted target files from the **existing** signed anchor
   pins and compiled native `ANCHOR_FILES`. Refuse new paths, deleted modules,
   protected verifier changes, source syntax errors, unexpected modes or
   changed before-hashes. Replace the anchor pin manifest **last**.
3. Produce the canonical action scope including all before/after SHA256,
   exact Root uid/modes, predecessor and reviewed source SHAs, immutable
   source review, zero provider writes, zero application releases, zero
   breaker mutation, unchanged retry budget and no standing authority.
4. Require one fresh authenticated Microsoft Entra Owner sign-in and a typed
   exact `ROTATE-EXACT-ROOT-ANCHOR-CLOSURE <scope-SHA256>` decision. Verify the
   source and every before-hash **again after authentication**.
5. Acquire both the existing native anchor mutex and the independent
   rotation ledger mutex. Reject prior uses of the same exact scope, an
   already active native executor, unknown unit states, or pending foreign
   source writes.
6. Fsync an immutable Root-only intent with the exact owner, source, scope,
   before and after images **before mutation**. Remember the listener's
   actual initial state. Pause the existing native executor path (not the
   running production applications), require its service inactive, perform
   atomic per-file replacements, fsync directories and independently read
   back the new pinned Root closure and native executor.
7. Return the listener to its exact prior state. Fsync a separate immutable
   terminal receipt only after independent readback succeeds.
8. On failure, restore all original images in reverse order and verify the
   original Root closure; do not overwrite unknown/foreign bytes. If recovery
   cannot be established, record an incident, **leave the signed intent
   unresolved**, and keep the native listener quiesced until exact Root
   recovery. `--recover` can resolve only that original signed intent,
   never start a new forward release or mint a new Owner approval.

All operations use existing exact Root-owned paths; no new provider,
credential, client or arbitrary-command permission is created.

## Current exact reviewed repair — separate approval already recorded

The reviewed repair package is:
`/srv/jason/archive/engineering-artifacts/parallel-dev-isolation-20261130/operator-review/root-anchor-upgrade-review/review-manifest.json`

Package SHA256:
`d592012305eca95cc544e1f4d820ffdeeda09ba469cccafaabf0952e095ff753`

Protected source: `0d014ea6b3638559ddf2f756ab3176a012765405`.
Its two changed modules and Root pin manifest have separately verified exact
before and after hashes. The old pin manifest can also be independently
reproduced from the earlier protected revision
`53f0c96b11972d0028d13b16b84fdd1baade3320`; the hash matches the
live file, `f7b1379ec5e20c18cf07e5b74e05c7f3340a1f8db9dbd680eba23f6f8d0d7fe0`.
The new canonical pin manifest hash is
`dec422f6370baa5dc9966917c1e19426d5a3257981384693f41e5499ac3ead67`.

This previously authorized repair **does not authorize enrolling a new
Root rotation runner** or activating any breaker or engineering manager.
The old breaker scope was expressly superseded. The read-only candidate
breaker scope will be recomputed **after successful anchor rotation**,
then requires a separate exact Owner authorization and immutable closeout.
The engineering-manager successor installation requires its own exact
Owner approval, rollback and live two-workstream acceptance.

## Acceptance criteria

- Test candidate and Root pin source hashes match the reviewed immutable
  Git object and approved manifest; no change to protected verifier modules.
- Positive normal transaction with exact two-module/one-pin update.
- Negative unknown file, changed before SHA, invalid syntax, duplicate scope,
  forged Root trust, non-Root entrypoint, missing/active native worker,
  non-matching Owner decision, and unexpected listener state.
- Inject failures after the first update, at pin-manifest replacement,
  during independent verification, and in rollback; original files and
  listener must return to their proven initial state, or leave an unresolved
  audited incident without claiming success.
- Recovered interrupted intents require the original signed exact scope,
  original before/after images and recovery-only effects.
- Independent production readback after any approved deployment confirms
  the installed Root anchors, owner-objective service path, existing Root
  release breaker/last-known-good, production drift and all peer containers.

Passing source tests or merging a PR does **not** constitute completion.
