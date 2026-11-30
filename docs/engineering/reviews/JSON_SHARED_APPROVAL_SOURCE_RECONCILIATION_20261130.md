# Shared approval and JSON migration source reconciliation

## Section Goal

Reconcile migration source 8ce3fd1491e6e08c1e86e951cd03b7442d730d24 with
shared approval intake e1e76090f01839d5870e47d3d7b72f6c4147c4d0, preserving
both control sets. This is isolated source integration; it authorizes no
public merge, deployment, Root enrollment, grant or provider action.

## Preserved contracts

- Authenticated ordinary intake, durable intent deduplication and ticket
  closeout use the existing shared stores and original provider receipts.
- Finite-authority and JSON lifecycle actions retain their exact signed plans,
  typed read-only recovery and current version/policy checks.
- The explicit initial-anchor selector retains its independently authenticated
  regular Owner signer. Ordinary installed native releases retain their
  original admitted approval route; an unavailable or mismatched registration
  cannot fall back to an older signer.
- Native release selection must support whichever single version the
  independent registration actually admitted, including production version 2.
  Request material cannot select or upgrade that version.
- Ticket closeout recovery and typed local/native readback recovery remain
  separate bounded checks. Neither path can repeat an uncertain provider write.
- Complete JSON parameters retain the existing bounded multi-part rendering.
  The new typed ticket summaries and all generic review material are validated
  before retaining or sending an ordinary intake intent. No parameter is
  silently truncated to make a card fit.
- Current authenticated Owner policy and the JSON-only revision acceptance
  standard are preserved. Documentation does not change installed verifiers.

The incoming IT Glue PR remains separate; its exact merge-tree simulation was
conflict-free. The earlier finite-authority head is already an ancestor of the
migration source. No separate draft PR is closed or merged by this work.

## Required verification

Run both original approval intake/closeout suites and migration authority,
JSON administration, rendering, current native registration, actual MCP SDK,
Root recovery and normal-worker regressions. The new version-2 route cases
must prove exact admitted selection and denial after changing admission.
Record results against the clean integrated commit, including failures and
permitted environment-specific skips. Until those checks pass this integration
is unverified. Operational acceptance remains 0 of 19.
