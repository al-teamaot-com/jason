# Turbo Jason — governed post-retirement engineering-resume review

**Status:** source implementation / read-only review only. **Not approved for
installation or activation.** This document and its accompanying source changes
do not amend any accepted Root receipt or Owner decision.

## Verified predecessor and reason for this scope

The Dec 1 signed Root transaction
`RETIRE-EXACT-AUTONOMOUS-ENGINEERING-KEEP-WATCHDOG` is accepted. Its immutable
receipt is `/etc/jason-owner-release/pmv4-e/engineering-timer-retirement-accepted.json`.
The previous `jason-pmv4-engineering.timer` and `.service` are intentionally
absent. The five-minute `jason-self-heal-watchdog.timer` remains in production.
The independent lanes from November were removed from current protected main
by the accepted retirement source; their archived files are not installation
authority.

The Nov 30 Owner pause at
`/var/lib/jason/openclaw/support-repair/pmv3-engineering-owner-pause.json`
remains effective. The earlier signed Teams MCP release completed, but its
success alone neither deletes the pause nor authorizes restoring the retired
timer. The engineering integration queue retains other unrelated PRs.

The two installed unprivileged support workers still have the original
before-bytes recorded in the previously reviewed, source-only replacement
plan. Current source has their reviewed after-bytes, but the existing Root
installer cannot admit or apply that plan. A direct
`install_support_repair_host_worker.py` invocation would bypass native
receipt and topology safeguards and is expressly **not** the recovery path.

## Reusable review capability implemented

The existing native manager's
`build_retired_engineering_resume_review` reuses its existing immutable
worker-replacement planner and the existing Root guard's
`review_retired_worker_resume_evidence`. The versioned configuration is
`config/operations/engineering-resume-review-v1.json`.

The review enforces the exact accepted retirement predecessor and digest,
the exact existing Owner pause digest, the matching before/after worker
image and source hashes, the known two worker names, two distinct future
scheduled acceptance cycles, and unchanged read-only authority. A missing,
foreign or changed value fails closed. Worker/root receipts must retain
correct UID and mode metadata in the source review. The actual installed
Root transaction must **independently** validate OS custody, exact latest
protected-main signed CI, signed Owner identity and release receipts; a
user-owned JSON or an unprivileged review record never establishes those.

The result binds the review-policy and worker-plan hashes and reports
`status=source_review_only_not_production_eligible`,
`native_installation_route_available=false` and
`apply_authorized=false`. It emits no signed approval, installs no bytes,
does not enable timers, issues no provider requests, and leaves the
accepted retirement and Owner pause intact.

## Required next native successor (not yet implemented or authorized)

1. Reuse the **existing** Root-native manager transaction, original authenticated
   licensed Owner/Teams route, transaction mutex, before-image store,
   bounded retries and rollback. Create one exact, explicitly reviewed
   successor to the accepted **retired** manager; do not select the former
   `--reviewed-worker-successor` profile, whose predecessor was retired.
2. Pin the actual current Root policy, accepted retirement, chained
   controller receipts, approved pause, candidate revision, worker image
   hashes and immutable rollback. Verify one current protected main and
   genuine required CI plus signed Root job before generating the action.
3. Explicitly update the independently governed Root manager guard,
   release-host fingerprint and desired-state unit inventory **together**
   for any *new* approved engineering scheduling state. Do not resurrect
   removed legacy/independent units, reintroduce retired approval paths,
   or silently delete the pause. Until signed activation, any new unit
   must remain inert and outside default work-item admission.
4. One original Owner Teams decision must bind the complete fixed target,
   source/artifact, enabled schedule, operator identity, rollback and
   authorized verification/retry envelope. No previous Teams claim,
   chat-only statement, approval-marker text or source test can be replayed.
5. Positive and negative tests must cover wrong source, wrong Owner,
   changed pause, missing/foreign receipt, staged/active service mismatch,
   racing main/Root controls, untrusted files, replay, interruption,
   rollback and drift/breaker failure. Preserve all protected services.
6. Admit **one bounded** engineering objective first, without enabling the
   stale four-entry source queue. Verify the same objective progresses on two
   independent scheduled observations: claim -> diagnosis -> execution/review
   -> provider/runtime readback or explicit, accurate external block.
   Document progress timestamps, original source, actual worker identity,
   retry limits, no duplicate claims and no unauthorized production writes.
7. Only after Root and provider/worker health acceptance, close the bounded
   objective and authorize any broader standing autonomous work.

A source merge is not an installed transaction. A signed release is not
operational acceptance. This review is intentionally insufficient for
production until that successor passes its independently authenticated gates.

## Negative-test contract

The local source acceptance tests reject changed hashes, foreign image mode
or owner, altered receipt or pause, arbitrary new targets, missing selected
workers, unsafe service-restore/activation booleans, untrusted source code,
over-budget acceptance cycles and missing signed-release requirements.
They also prove the pure review never calls a native Root entry point.

**Related owners:** #1304 (JAR/SUPPORT-OPS-054), #2300 (governed independent
operation), #2337 (one signed Teams approval per release), #2878/#2925
(MCP status), and #2929 (real GitHub checks).
