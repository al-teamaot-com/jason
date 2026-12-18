# Governed reviewed-worker successor — November 30, 2026

This candidate projects a reviewed engineering pipeline source change through the
existing Root-owned PMv4 native manager successor and immutable rollback
mechanism. It introduces **no** new provider authority and no direct file-copy
exception to the installed manager guard.

The current accepted manager receipt has candidate
`a027db56dff24e7adbad056e68038fb02ca9f126`, source checkout
`1a7e7c1b03fce7dffa3ac6aab26480d614327e69`, and last-known-good rollback
`d1b8c196dadd4b672ec8ba47075f27bb61c98d63`.
The successor reuses the same review of protected Main, existing canonical
Root and Entra Owner trust, dual scheduled-acceptance cycles, protected
component health, preserved freeze/holds, stable provider write boundaries,
source integration mutex, and immutable receipt/rollback images.

## Bounded source projection

- The only mutable installed worker is `engineering_pipeline.py`.
- The reviewed manager installer and guard are new root-approved bytes and
  remain bound by the native receipt, not a live patch.
- Supporting transaction, relocation and systemd source files must be
  byte-for-byte unchanged since the accepted predecessor.
- The retired controller's separately governed client source has advanced since
  that predecessor. Review only its current exact SHA-256
  `41f7c7b543722d7beda73ced869588e1a5bc3abe4d9ce2323fa620ed42393ba5`;
  it is **not** an installed worker target. Any subsequent change fails closed.
- Every other source change is explicitly inventoried as excluded from the
  installation target set. Changes to any supporting protected manager or
  native release boundary fail admission.
- Open PR #2541 overlaps the manager-installer source inventory for a separate
  Autotask catalog objective. Its later integration must reconcile this exact
  review gate; neither PR authorizes the other's production action.
- The pipeline stages `support_repair`, `todo_intake`, `development` and
  `integration` receive the non-root per-user Docker endpoint;
  `release_bridge`, `engineering_supervisor`, and
  `release_breaker_recovery` preserve their independently governed
  execution environments.

## Release gates

1. The Root breaker must be closed by a separate exact native Owner-approved
   revalidation with unchanged retry limits and protected LKG.
2. Validate protected Main, candidate source closure, acceptance CI,
   predecessor receipt/approval/activation, Root health and immutable rollback.
3. Obtain a new exact-action Owner authorization for the generated successor
   scope; no previous chat/source approval is substitute.
4. Apply only through `pmv4_e_engineering_manager_install.py
   --reviewed-worker-successor --candidate <reviewed-main> --scope-sha
   <Root-reviewed-scope> --apply`.
5. Verify the protected manager guard and two scheduled worker cycles; check
   that development Docker cannot reach rootful production, and that source
   integration and release-control stages remain operational.
6. Test two actual independently admitted workstreams using their existing
   source/authority policies and the separate disposable GitHub Docker CI;
   verify no newly undeclared production container or drift.

This source-only PR does **not** deploy or authorize a new manager, restart
services, change provider authority, reset the protected breaker, create a
Docker daemon, or activate a production release.


## Post-retirement compatibility closure

A read-only preflight of the first source candidate found that the formerly
required legacy `production-deployment-freeze` file is correctly absent.
The amended successor therefore uses the existing component-aware post-
retirement health and Root migration-reader attestation rather than
reintroducing an obsolete file. The signed native reader migration and
coordinated-policy digest must be re-bound from the accepted manager's
`jason_self_heal_watchdog.py` path to the next immutable release path.
The extra scoped release request/recovery triggers are quiesced only inside
the same authenticated Root successor transaction. No old freeze, retry
budget or provider authority is created or reset.

The source closure now includes the unchanged `production_freeze_retirement.py`
and `owner_approved_development_worker.py` dependencies to permit the existing
component-aware protected readback. The protected source delta requires these
to be byte-identical to the accepted predecessor; they are not deployed.


## Completed release pointer versus active release transaction

The first post-retirement Root preflight exposed a retained active-offer pointer
for an **already completed** independent Runtime component release. Root's
protected journal reports `production_components_verified` with
`status=outcome_recorded`, matching manifest and scope hashes; the live
component readback has that exact release ID. The pointer is not automatically
removed after a completed normal release.

The reader accepts such an existing pointer **only** if Root validates the
immutable active offer, the matching journal is completed, the manifest and
scope digests agree, and the live component release ID is identical. The
existing check that **every** release journal is resolved remains mandatory.
A pending, missing, changed, rolled-back or unmatched release still fails
closed. No pointer is deleted, replaced, or bypassed, and Root's normal
transaction lock remains authoritative for any subsequent production action.
