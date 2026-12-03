# Turbo Jason — exactly bounded engineering recovery source

**Status:** Source-only and uninstalled. No Root activation or production authority.
Tracking: SUPPORT-OPS-054 / issue #1304. Existing draft PR #2936 is separate.

## Predecessor and safety case

On December 1, Root accepted RETIRE-EXACT-AUTONOMOUS-ENGINEERING-KEEP-WATCHDOG
and deliberately removed the original jason-pmv4-engineering.timer/service.
On December 2, after the completed signed Teams release, the Owner removed the
temporary November 30 pause. Both the original pause bytes and its retirement
audit receipt remain preserved; Root's retirement receipt is unchanged.

The old PMv3 controller first reconciles its global source integration queue
(four stale entries) BEFORE support work. Re-enabling that controller could
permit unrelated PR actions. It is not the safe bounded initial recovery.

## Existing support worker; configuration-first admission

The existing tools/support_repair_host_worker.py now accepts --bounded-review
and loads one policy only from
/etc/jason-owner-release/engineering-resume/bounded-admission.json.
The policy must be root:root, mode 0444, regular, single-linked, non-symlink,
with the strict v1 schema. Ordinary repository JSON is not runtime authority.

The source-only template is
config/operations/engineering-bounded-admission-v1.json.
For the first evaluation the configured allowed support ID is SUPPORT-OPS-054,
with one active item, two durable claimed cycles, and only identified, diagnosing and bounded_readmission_waiting
phases (the last may only originate from exact verified source-starvation recovery). Source publication/merge, production release and provider writes are
all false. The ID is a configuration value rather than hard-coded in code.

Both cycle claims are durably saved before any external GitHub read/reasoning.
Changing the profile cannot reset a spent budget. The scoped worker uses the existing canonical SUPPORT/GitHub identity
checks, governed source read and reasoning APIs. For an exact historical
source-evidence-starvation blocker, it reuses the already verified one-time
readmission check with diagnosis_only=true and records
bounded_readmission_waiting rather than implementing. On a matching response
it persists only the evidence disposition and edit-count metadata; it never
applies the suggested edits. Every unrelated readmission strategy, source PR,
merge or deployment branch is bypassed. Global admission audit and unrelated
item state are preserved. Other blocked or stale PR phases stay held.

## Inert, never-installed systemd templates

Two NEW names, distinct from the separately retired original service:
  jason-bounded-engineering-review.service
  jason-bounded-engineering-review.timer

The two templates live under infrastructure/isolated-services/bounded-engineering/
and are NOT installed or enabled in production. They are now *source-connected*
to an explicitly typed, separately Root-approved native activation transaction,
which is itself NOT installed or admitted in the live Root catalog.
They intentionally have no systemd [Install] target. The service requires a
FUTURE missing Root-owned activation receipt and the distinct Root sidecar
bounded_review_guard.py --require-bounded-review mode, which is absent.
It also calls the existing governed release gate and checks the old pause
remains absent.
Directly copying or starting these files must NOT be used to work around Root.

The service runs as UID1000 with strict sandbox and explicit diagnostic
write paths; Docker routing is rootless-only. No auto source merge or provider
execution is supported by the bounded worker.

The pure build_inert_bounded_engineering_unit_plan helper in the EXISTING
Root manager calculates exact fixed before/after unit images and a scope hash.
It requires the verified post-pause review, absent unit targets, safe policy
and different old/new worker images. It returns source-only not Root-eligible,
enable_timer=false, root_successor_installed=false, no provider or production
authority, and zero observed scheduled cycles.

## Native signed-Teams transaction SOURCE — still not activated

The subsequent Dec 2 engineering source adds an exact typed Root action to
the EXISTING shared native Teams Objective registry:

- action_id: ACTIVATE-EXACT-BOUNDED-POSTRETIREMENT-ENGINEERING-REVIEW
- scope_schema_id: bounded-engineering-activation-v1
- component: coordinated-release
- capability: release.production.native.promote@2.0.0

This is reviewed SOURCE ONLY. The installed Root native registration is still
production@1 and does not admit the new typed v2 action. The live independent
Root manager and its accepted retirement are NOT modified by source publication.

The added tools/owner_objective_bounded_engineering_release.py adapter uses the
original licensed Owner service principal, original authenticated signed Teams
card, original Root objective store, Root generation/action admission, the
existing transaction locks and the existing native Root source-CI verifier.
There is no second approval service, database, Root interpreter, scheduler
controller, or alternate human owner identity. It cannot select a release
until a separate governed installation of a NEW independently source-pinned
generation admits this exact action under the current signed Teams policy.

The exact native transaction source binds seven fixed file targets:
(1) existing support worker with exact original before-image;
(2) a NEW independent Root bounded admission guard (old manager_guard
remains untouched);
(3) new Root-owned bounded policy;
(4-5) NEW static bounded-review .service and .timer;
(6) immutable Root original Teams-plan proof;
(7) immutable accepted Root activation receipt.
It also explicitly binds creation/rollback of the sole new Root-owned
policy directory. The source manager is Root-versioned and the support item
ID is policy-configured, never selected from caller-provided arbitrary paths.

The native Root transaction keeps a durable immutable original signed
intent with complete before AND after images before the first mutation.
It installs the exact seven reviewed images, systemd daemon-reloads, verifies
the new STATIC timer is initially stopped, starts ONLY the new bounded timer,
and independently verifies protected Runtime, MCP, Teams gateway and Ticket
Core identities plus the original manager and retirement. A failure at any
file write/start/readback boundary stops only the new bounded unit names,
reverts the exact previous image set, removes the new Root directory only
if empty, and persists a rollback receipt. Interrupted work can read the
already retained original signed Teams claim and original byte images;
it must never reissue/replay authorization or treat a rollback as success.

**Still required before real engineering execution:** This source must pass
real protected-main CI, receive normal source review/authorized merge, and
be independently admitted through the current installed signed Teams Root
generation upgrade. The fully disclosed exact Root activation requires its
original signed licensed Owner Teams decision and independent one-use claim.
Only after that can the new Root timer be installed and started. After the
first actual scheduled run, verify a second separate observed cycle and real
source evidence/diagnostic progression, without duplicate model calls,
source merges, provider writes, service restarts or Ticket Core regression.

As of this draft source, no original Teams release claim for this action has
been issued/consumed, no Root install has run, no new unit exists, and the
production SUPPORT-OPS-054 record remains blocked. Source test success is
NOT operational acceptance. Keep issue #1304 open.


## Additional Root guard source reader (same existing manager, no new issuer)

The existing manager is preserved byte-for-byte. A SEPARATE
Root-custodied bounded_review_guard.py source has the typed
--require-bounded-review read-only admission. Its production use requires
a new root-custodied
/etc/jason-owner-release/pmv4-e/bounded-engineering-activation-accepted.json
issued by a FUTURE approved native transaction, plus a Root-owned original
Teams-claim proof and the installed Root-owned bounded policy. No such
receipt or authorized tool path exists in production as of this source
review. The separately accepted Root retirement continues pinning the unchanged
manager_guard.py. The new optional guard file is uninstalled and does not
exist at the Root path, so the inert service cannot start.

The proposed separate guard calls the unchanged accepted Root manager status first.
It denies wrong service identity or cgroup, a recreated Owner pause, a
missing/changed receipt or Root receipt directory, mismatched original
retirement/pause escrow hashes, changed Teams-claim proof, root policy,
installed worker bytes, either fixed unit hash or activation context.
It requires the bounded service actually be activating within the intended
systemd unit and the distinct new timer active but STATIC, not enabled
persistently across reboot. That matches deliberately inert source templates
with no [Install] target. It cannot grant the normal engineering work queue,
restore the old timer or start an arbitrary service.

**Critical authorization boundary:** The Root-custodied Teams-claim proof is
a record created ONLY after a future independently authenticated original
Teams decision has been cryptographically verified and consumed by Jason's
existing original signed-Teams approval service and Root-native transaction.
The guard verifies its exact Root binding and hashes but does not itself
verify signatures or issue a decision. A mutable JSON file, source test,
draft PR, terminal prompt or the historically available Entra device-code
verifier is NOT a substitute for a newly approved original Teams release.
No Teams enrollment, claim, transaction, Root receipt or service start
has occurred under this source-only work.

## Existing SUPPORT-OPS-054 evidence and safe pilot-read readiness

A further reusable bounded branch recognizes a *previously consumed*
evidence-starvation request on the already blocked support record. It
verifies the exact content-addressed request, corresponding successful
response, one-time source-upgrade ancestry and current permitted tracked
source bytes. It does not issue another reasoning request, reset an
exhausted budget, perform an edit or merge code. A read-only dry run
against the actual live SUPPORT-OPS-054 record and current protected main
validated this path; the original production record stayed blocked.
This is a real source-read preflight but NOT a scheduled worker cycle,
production repair, or permission to re-open exhausted AI calls.


### Corrected Root trust boundary — immutable manager guard

The Dec 2 continuation independently established that
manager_guard.py is pinned by the accepted Root manager receipt lineage.
Changing it directly would invalidate the current accepted Root manager
chain even for a perfectly well-intentioned read-only flag. The candidate
preserves the existing source guard's post-retirement review functions and
does not root-install or overwrite the actual running manager_guard.py.
It instead puts the optional read-only admission under an independently pinned
and separately Root-installed bounded_review_guard.py. It executes the existing immutable
Root manager status() first via a fixed absolute Root-installed file, validates
its own absolute execution entry, and requires its new original-signed-Teams
activation receipt to pin its own image SHA256. The new bounded systemd
service must invoke that optional file, not mutate or bypass the old guard.
The inert image plan explicitly covers its ABSENT before-image and exact
root:root 0444 after-image. No existing Root receipt is overwritten.
