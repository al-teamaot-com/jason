# Current-mode native Owner approval bootstrap recovery

Status: source repair and isolated evidence only. Existing workstream #2337.
This is not an authorization to install, promote a release, reset a breaker,
or reactivate a revoked grant.

## Observed failure and recovery

The exact authenticated initial enrollment at protected source
`78a552a800ab3b82e46a06746b17b5a409722ba9`, scope
`7717993964832c53a4d9e8f2eac9b8d2994b1d09e8dddb93e2c560ed3d081628`,
failed when systemd started the new Root executor for its empty-queue
acceptance probe. The installer accepted the independently authenticated
Owner decision and retained its Root-custodied intent before effects.

The actual installed service returned `ScopedBackportDenied`.
A read-only transient diagnostic using the same sandbox independently
reproduced `SCOPED_BACKPORT_TRUSTED_COMMAND_FAILED` in the existing
manager-guard `runuser -u al -- ... --status` call. Both runuser and
Python's direct UID drop failed with EPERM. The Root process's effective
CAP_SETUID was absent despite the capability remaining in the bounding
set. The existing native service sandbox without the additional address
family restriction allowed the fixed UID drop. An isolated diagnostic
retaining that restriction, NoNewPrivileges, strict filesystem protection,
read-only home, private tmp and existing write-path boundaries succeeded
with an explicit CAP_SETUID ambient setting. The child running as UID/GID
1000 retained **zero** permitted, effective and ambient capabilities and
NoNewPrivileges=1; the actual native installed-policy verifier passed.
No production service configuration was changed by these diagnostics.

The installer restored all 21 exact before-images and revoked its two
created grants. Systemd retained the failed state of the removed
executor, which the existing drift watchdog observed. Its failure also
temporarily prevented independent rollback verification. The stale failed
executor record was cleared only after verifying the actual unit and
registration were absent. The existing watchdog returned to clean drift.
The original installed rollback-only command independently confirmed the
restored native readback, all before-images, revoked grants and clean drift,
and recorded `interrupted_rollback_verified` for the original scope.
No breaker state was written or retry budget reset. The resulting separate
drift breaker incident remains governed by the existing recovery manager.
Runtime and Ticket Core were preserved.

## Source corrections

- Keep the existing address-family allowlist and all other unit restrictions.
  Explicitly retain CAP_SETUID in the Root executor so its existing fixed
  UID-drop verification works. The existing disposable Root CI job
  validates the actual systemd identity transition and absence of child
  capabilities; static tests check the unchanged sandbox settings.
- During authorized rollback, clear a failed state only for the exact
  verified newly installed executor. An interrupted rollback may clear
  its removed-unit record only when systemd proves it has no loaded unit,
  fragment or drop-ins. Never reset the release breaker here.
- Preserve revoked historical grant records. Subsequent initial enrollments
  derive fresh IDs for the same exact two grants from the prior immutable,
  verified rollback scope. Require a single Root-custodied terminal
  rollback lineage; deny incomplete, forked, foreign or active history.
  Bind the lineage and new grant IDs into the exact new plan, deny duplicate
  active subject/capability authority, and retain legacy first-enrollment
  IDs and historical recovery compatibility. Do not revive a revoked grant,
  reuse a consumed decision, introduce standing approval, or enlarge the
  original requester/approver/action scope.

## Acceptance boundary

The authenticated failed enrollment remains closed by its verified rollback.
Source/CI acceptance, clean live drift and closed breaker, fresh exact
protected source and independently authenticated successor enrollment are
required before the corrected service can be installed. The actual executor
must pass its startup/readback, and the prepared combined Runtime/MCP
release still requires its own original verified decision and live
readback. Use the existing Teams route only after its installed native
issuer and executor have been independently verified; do not assume that
the initial enrollment itself deploys that Runtime/MCP handler. No bootstrap trust is inferred from a prior rollback, a generic
Teams ticket approval, an email address, or source test success.

Reuse the existing canonical policy, native controller, Root executor,
Teams gateway and identity store. No new service, approval engine or
authority store is introduced by this repair.
