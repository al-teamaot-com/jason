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
and are NOT connected to production installation, desired-state inventory,
recovery scheduler, service manager or GitHub deployment.
They intentionally have no systemd [Install] target. The service requires a
FUTURE missing Root-owned activation receipt and the existing manager's
currently unsupported --require-bounded-review admission mode. It also calls
the existing governed release gate and checks the old pause remains absent.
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

## Missing signed successor and live operational acceptance

A NEW post-retirement Root transaction path must still be implemented and
reviewed. It must reuse existing Root locks, current protected main and CI,
immutable release history, licensed Owner Teams issuer and signed claim,
accepted retirement and pause escrow, worker+unit source hashes, observed
custody and complete exact rollback. It must update Root guard,
desired-state/health/readback and immutable unit inventory together.
No old timer may be restored. One original signed Teams Owner decision
must bind the complete exact fixed install/activation envelope.

The first bound service install must be disabled/inert until that admission
completes. After independent Root/rollback and breaker checks, enable only
the fixed bounded schedule; verify two distinct real cycles, one actual
support diagnostic progression, no duplicate claims, and no unrelated PR,
provider, container or Ticket Core side effects. An inactive or foreign
receipt must fail closed.

This source does not itself implement the authenticated Root successor.
Its tests do not prove operational autonomous work. Keep issue #1304 open.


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
manager_guard.py is pinned by the December 1 engineering retirement receipt.
Changing it directly would invalidate the existing accepted retirement chain
even for a perfectly well-intentioned read-only flag. The candidate therefore
restores the original manager_guard.py BYTE FOR BYTE from protected main and
puts the optional read-only admission under an independently pinned and
root-installed bounded_review_guard.py. It executes the existing immutable
Root manager status() first via a fixed absolute Root-installed file, validates
its own absolute execution entry, and requires its new original-signed-Teams
activation receipt to pin its own image SHA256. The new bounded systemd
service must invoke that optional file, not mutate or bypass the old guard.
The inert image plan explicitly covers its ABSENT before-image and exact
root:root 0444 after-image. No existing Root receipt is overwritten.
