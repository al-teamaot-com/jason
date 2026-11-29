# Signed Teams authority enrollment — source proposal

Status: source implementation and isolated verification; not enrolled or deployed.

## Purpose and boundary

The existing exact-grant MCP methods directly modified authority state after an
Owner sign-in. JES-010 requires the original authenticated Teams decision for
these changes. This proposal connects those existing methods to the shared plan
issuer, retained request/proposal, signed card callback, continuation worker,
execution ledger, authority store and audit. There is no additional approval
service, scheduler, database, provider account or general host executor.

The reusable action supports finite client-scoped Observe and Execute grants.
An Execute grant always retains subsequent execution approval. It cannot grant
Owner roles, organization-wide permission, `administer`, native/critical actions,
or the grant actions themselves. Target capabilities must fit the reviewed
registry metadata routes and exact current capability contract. Owner identity
comes from the same Root-custodied canonical profile used by MCP; its reader is
shared through `kernel.owner_authorization_policy` without duplicating identities.

A grant is client-scoped. It does not intrinsically restrict a ticket ID. The
JSON acceptance runner separately retains its exact target, legacy hold,
provider attempt budget and approved mutation scope.

## Reachable request and execution

1. The existing `grant_exact_authority` method independently checks the current
   Owner gate, then calls `RuntimeHttpApplication.authority_grant_workflow`.
   The existing revoke method uses the same port. An absent enrollment rejects
   both methods; there is no direct-write or catalog-self-grant fallback.
2. The workflow validates the complete proposed batch before issuing anything.
   It uses the existing service principal and `UniversalPlanIssuer.submit_service_plan`.
   Requester and approver grants must already exist. Configuration cannot supply them.
3. A single Teams card displays every subject, capability, client, permission,
   approval requirement and expiry. The existing card also contains each exact
   immutable step. Duplicate scopes and material too large for the shared card
   are rejected. `additional_grants` extends the existing tool to a bounded batch;
   the original single-grant inputs retain their meanings.
4. The existing callback verifies the original signed card response. The worker
   derives a distinct child claim per reviewed step. The typed local invoker
   rechecks retained request equality, original signed Owner tenant/object,
   current identity and authority, policy/contract fingerprints, plan lifetime,
   and the concrete consumed execution plan.
5. The existing authority database changes the exact grant and inserts its audit
   in one transaction. Compare-and-set cannot overwrite or reactivate a conflicting
   grant. Exact current readback supplies the result; the result identifies whether
   the grant is effective at verification time.
6. Revocation binds the complete existing finite grant. Subject disablement,
   target capability retirement, expired grants or tighter create settings do
   not prevent removal. It cannot edit a grant into a different scope.

The new capabilities are `authority.grant.create@1.0.0` and
`authority.grant.revoke@1.0.0`. The internal provider registration only connects
the orchestrator to its existing authority store. MCP cannot call the invoker
directly, and capability registration creates no authority grants.

## Interruption and read-only recovery

The existing continuation worker has an explicitly selected typed read-only
receipt port for these actions. It revisits their indeterminate plans. After an
interruption, the original signed decision and original consumed concrete child
claim must match an atomic grant audit and exact persisted grant state. The
receipt binds parent ID, child ID, execution ID, approved plan fingerprint and
concrete execution fingerprint. A plain mapping or mismatched receipt is denied.

This can reconcile a previously committed effect after the original approval
expires. It cannot reserve another claim, extend an expiry, re-run the action,
or create a missing effect. Missing or conflicting audit/state remains
indeterminate. A previously completed child result is recovered through the
existing exact-result path. This avoids repeating a successful grant while
preserving the original decision and execution records.

## Dormant activation material

`config/authority-grant-actions.example.json` is disabled. Its reviewed copy must
be installed at the fixed path
`/etc/jason-owner-release/coordinated-readback/authority-grant-actions.json`.
The file and all parents are independently checked for Root custody, read-only
mode, regular-file identity and no symlinks. It is reloaded for each decision.
Changing its digest invalidates pending execution material.

`config/authority-grant-approval-route.example.json` is a route fragment for the
existing registry approval policy. It is not an independently active policy.
A separately reviewed enrollment must:

- Add the explicit finite-authority route to the existing policy while preserving
  other routes, and permit critical risk only through reviewed route selection.
- Add that route to the existing service requester's allowed route IDs; its
  grant-management request has organization context (`client_id: null`). The
  target client's exact ID is retained in each signed step's arguments.
- Enroll the service requester's exact approval-required Execute grants for
  create/revoke and the canonical Owner's current approval authority for those
  same operations, through the independently governed maintenance boundary.
- Install the exact approved code and disabled-to-enabled policy transition,
  retain immutable before/after scope and rollback, then verify the actual
  effective registry, workflow, grants and Teams card path.

No source initialization, example policy or test fixture performs this enrollment.
Rollback disables the activation policy and restores the reviewed prior source;
existing finite grants remain auditable and must expire or be revoked through an
appropriate approved path. Disabling a route does not silently delete authority.

## Existing trust admission remains insufficient

Inspection of `tools/owner_objective_current_install_plan.py` shows that
`build_refresh_plan` preserves existing grants (`REFRESH_GRANTS_PRESERVED`) and
only changes its predeclared trusted files/configuration/registration.
`refresh_profile` excludes new grant and policy expansion. Initial maintenance
enrollment adds only that maintenance action's own requester/Owner grants.
The independently pinned `tools/owner_objective_maintenance_anchor.py` also
requires `REFRESH_ACTION` and its exact `REFRESH_TARGETS`; it builds the review
using its own pinned installer. Updating a mutable helper cannot expand it.

Consequently, the existing Runtime compatibility release and ordinary refresh
cannot activate this route. An executable, narrowly typed enrollment preparation
and explicit independent-boundary admission are still required. That preparation
must include fixed policy/route bytes, the exact four action grants, before-images,
rollback, audit and consumer readback. The old installed anchor must continue to
reject the new action. Any anchor upgrade needs its own exact reviewed authority;
this proposal never relabels the expansion as an unchanged refresh.

## First Activity acceptance grant request

Once the separately approved enrollment is verified, one call to the existing
MCP method can request these four grants in one signed plan. The policy supports
the existing ticket read and notes read metadata, including the notes read
catalog's exact `service_ticket_note,ticket_note,ticket` string.

```json
{
  "subject_id": "jason-autonomy-worker",
  "capability": "service.ticket.search",
  "permission": "observe",
  "approval_required": false,
  "client_id": "1158",
  "duration_seconds": 1800,
  "additional_grants": [
    {
      "subject_id": "jason-autonomy-worker",
      "capability": "service.ticket.notes.search",
      "permission": "observe",
      "approval_required": false,
      "client_id": "1158",
      "duration_seconds": 1800
    },
    {
      "subject_id": "jason-autonomy-worker",
      "capability": "service.ticket.note.create",
      "permission": "execute",
      "approval_required": true,
      "client_id": "1158",
      "duration_seconds": 1800
    },
    {
      "subject_id": "jason-autonomy-worker",
      "capability": "service.ticket.note.update",
      "permission": "execute",
      "approval_required": true,
      "client_id": "1158",
      "duration_seconds": 1800
    }
  ]
}
```

This request grants no provider action by itself. The Activity acceptance still
needs the reviewed deployed JSON worker, test-target hold, exact approved note
operations and provider readback. No live grant or acceptance has been claimed.

## Verification and integration coordination

The isolated suite uses real Ed25519 Teams evidence, the shared durable approval
service, child execution claims, and disposable SQLite authority/audit state.
It covers valid Observe and approval-preserving Execute grants, one-card batches,
full invalid-batch rejection, replay, owner/tenant/subject/client/contract/policy
boundaries, missing audit rollback, revocation after eligibility changes,
restart recovery before both receipt boundaries, expired decisions, no-effect
unknown outcomes, absent/mismatched atomic audit and typed receipt tampering.
The existing configured/licensed Owner tests and affected MCP tests are included.
No production database, environment, credentials or network are mounted in tests.

The source starts at `53f0c96b11972d0028d13b16b84fdd1baade3320` in an isolated branch.
The existing draft shared-ingress PR #2820 at
`d7650b1a3b90e518437a015c02b01e23a73969ba` rejects the two legacy authority
methods; this proposal replaces only those rejection/direct-write bodies with
the actual signed workflow. Its other ingress changes remain independently owned.
The continuation change overlaps a protected path of the separately reviewed
Runtime compatibility candidate `665d376d1927fa542ae76b6592deb40adca3ef44`.
Keep this proposal unmerged until that offer is deployed or its exact successor
is reviewed. Source tests do not authorize changing the existing offer.

### Recorded source verification

- Affected runtime/MCP/Owner suite: **154 passed**, zero failed or skipped, in a
  disposable MCP dependency image with network disabled, source read-only and
  private temporary state. The canonical Root-custody fixture ran inside this
  disposable container, with no host privilege or production mount.
- Shared approval/identity/native regression selection: **251 cases completed**.
  The MCP image ran 249 successfully. Its missing Node runtime and UID0 exclude
  two environment-specific fixtures: the actual gateway parser passed separately
  under isolated host settings (1 passed), and the real UID1000 Unix peer-identity
  fixture passed with a private short temporary path (1 passed). Neither required
  a change to application behavior or an authority bypass.
- The shared selection includes the exact four existing Activity catalog
  definitions against the disabled example's reviewed target routes.
- Evidence directory:
  `/srv/jason/archive/engineering-artifacts/teams-authority-grants-20261129.lpd4zs2y`.
  Primary logs: `affected-tests-final.log`, `shared-regression.log`,
  `gateway-parser.log`, `socket-identity-final.log`. Initial failed environment
  probes remain retained; no live provider evidence is claimed.
