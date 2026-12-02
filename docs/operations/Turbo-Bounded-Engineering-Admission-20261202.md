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
