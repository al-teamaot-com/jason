# Exact initial-anchor approval through the existing authenticated MCP issuer

Date: 2026-11-30 UTC (2026-11-29 Eastern session). Status: source preparation and isolated SDK verification.
No production approval, Root staging, deployment, admission or operational
acceptance is established by this record.

## Governing instruction and implementation boundary

The Owner's current instruction permits authenticated ChatGPT approval when
Jason independently verifies the Owner and retains auditable exact-action
evidence under the existing safety and production controls. The AGENTS preflight
and JES-010 preserve the prior November 29 Teams-only direction as history and
record this explicit successor. Existing Teams decisions and their execution
contracts remain unchanged. Ordinary chat, email, caller flags and historical
administrator identities remain insufficient evidence.

This unit extends the existing `jason_mcp_status` review and
`approve_release_candidate` -> `queue_release_approval_request` issuance path.
It adds no approval endpoint, scheduler, database, Root launcher, provider
permission or execution channel. It does not change the kernel signature
format or the independently pinned Root verifier.

## Exact review and decision

Both public branches call the existing `_licensed_jason_owner` gate directly.
That gate verifies middleware token identity against the current Root Owner
profile, the active unscoped Entra binding and the active canonical human
identity. The normal licensed Owner is required; the older release/admin/JIT
fallback is never consulted for this action.

The explicit review selectors on `jason_mcp_status` are:

```json
{
  "review_action_id": "ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR",
  "review_scope_schema_id": "initial-independent-anchor-admission-v1"
}
```

Review reads only the fixed Root-owned, non-writable offer at
`/etc/jason-owner-release/coordinated-readback/initial-independent-anchor-offer.json`.
It returns the complete bounded offer, original full scope and manifest,
recomputed hashes, and exact arguments for the existing approval tool. It
returns `reviewed_not_approved`, reads no signer and creates no receipt.
The current offer is required; a release ID alone never selects this branch.

The Owner can inspect all source/baseline pins, immutable before/after files,
independent schema and admitted-action changes, native contract changes,
preserved grants, retained journal pause/drain/restore and same-container
Runtime/MCP reload. The full scope explicitly excludes provider mutations,
new authority grants, image/configuration changes, production container
replacement, standing authority and reuse of the consumed enrollment.

The approval tool requires the exact action/schema, release/candidate/reviewed/
rollback identities, scope/manifest/freeze/offer hashes, an explicit
`approval_request_id` of 32 lowercase hexadecimal characters, and
`affirmative_decision=APPROVE_EXACT_INITIAL_INDEPENDENT_ANCHOR_ADMISSION`.
That affirmative text records the decision; it has no authority without the
independently verified current Owner and exact Root offer. No caller-selected
executable, file path, grant, key, policy or arbitrary payload is accepted.

The issuer recomputes scope and manifest hashes using the Root plan's canonical
JSON convention, verifies the exact initial schema and prohibited-effect flags,
and re-reads both the Owner profile and the complete offer before recording.
It signs the existing exact-owner-release envelope with the existing service
key. Root independently re-verifies the pinned signature, exact full retained
offer, original current before-state, freeze, Owner, scope and replay history
before any separately authorized effects.

## Existing spool, retries and expiry

The receipt remains in the existing service-owned approval spool:

`/var/lib/jason/authority/scoped-backport-release/owner-approvals/initial-independent-anchor-<scope_sha256>-owner-mcp-<approval_request_id>.json`

The filename namespace is distinct from ordinary `release-<sha>.json` files.
Old consumers cannot select the new action by release ID. Creation first writes and fsyncs a complete private no-follow temporary file,
then reuses the existing atomic no-overwrite rename primitive and fsyncs the
spool. The final filename is never visible with a partial payload or temporary
hardlink. No existing decision is overwritten and no execution is dispatched.

A retry of the same ID verifies and returns the original immutable proof,
including its original expiry. Expired proof returns a rejection; the issuer
does not renew or replace it. A new explicit Owner decision can use a new ID
only while the exact current Root offer still exists. Root's corresponding
transaction must retire the public offer after durable proof/intent retention
and retain private original evidence. A new review after rollback reconstructs
current observations and consumed history; an old offer or new random ID does
not reactivate a consumed decision.

## Concrete sequence and separate privileged boundary

1. Review and release compatible Runtime/MCP source through the existing
   production@1 path, initially retaining the old installed registration.
2. Separately authorize and stage the exact protected-source existing Root
   installer. Its read-only preparation produces the fixed complete offer.
3. Use the existing authenticated MCP review, then record the exact fresh
   regular-Owner decision with the existing signed issuer.
4. The separately authorized Root invocation consumes that exact immutable
   receipt and performs the retained initial transition with its existing
   freeze, quiescence, rollback and actual loaded-contract verification gates.

Steps 1 or 3 do not authorize step 2 or 4. The old anchor cannot admit its own
expanded contract. The consumed November 29 initial trust exception and its
ledger history remain unchanged. This source unit does not claim the installer
has been staged, any decision has been issued, or schema3 is live.

## Verification

`implementation/mcp_service/tests/test_initial_anchor_release_approval.py`
uses the actual MCP SDK `Tool.run` path for explicit review and approval,
real Ed25519 signing/verifying, private Root-owned files and actual custody
checks in the isolated UID0 gate. It covers wrong/missing selectors and hashes,
admin/legacy/scoped/revoked/inactive/nonhuman identities, malformed/widened Root
offers, symlinks/hardlinks/permissions/size/duplicate keys, unchanged retries,
expiry, offer retirement, ordinary-release isolation and the Root Unicode
canonicalization convention. The durability follow-up also injects short writes,
private-file sync failures, publication/directory-sync response loss and a real
concurrent same-ID race. It proves the final receipt is complete and single-link,
retries return the published original expiry, and missing atomic no-overwrite
support has no unsafe fallback. No production filesystem, network or provider is
mounted or contacted.

The focused actual MCP 2.2.0 run passed 43 tests with zero failures or skips;
the command, XML, log and unchanged source hashes are archived under
`/srv/jason/archive/engineering-artifacts/initial-anchor-mcp-issuer-20261130.bz0wlyti`.
The affected existing issuer/status/identity/standards gate and its
`durable-final` follow-up are recorded in the same directory. Source evidence remains distinct from production verification.
