# Initial independent anchor admission — November 30, 2026 UTC

## Delivery and authority boundary

This source prepares a distinct initial schema-1 to schema-3 transition in the
existing Root-sealed current installer. It is not installed or approved by
committing this change. It does not reuse the consumed November 29 initial
maintenance enrollment, and the existing maintenance contract at version 1
continues to reject this action.

The exact new pair is:

- Action: `ADMIT-EXACT-INITIAL-INDEPENDENT-ANCHOR`
- Scope schema: `initial-independent-anchor-admission-v1`

The existing authenticated MCP release issuer carries the fresh regular Owner
decision. The existing independently pinned Root verifier and key verify the
signature. An application release does not confer authority to stage or invoke
new privileged installer code. Independently authorized Root sealing and
invocation remain a separate activation boundary.

## Executable sequence

1. Use the existing governed production release at version 1 to deploy compatible
   Runtime and MCP source. Preserve Ticket Core and the existing source/config/
   authority protections. Application source must match the candidate; the
   pre-transition native readback must still match the old Root registration.
2. Independently review and authorize Root sealing/invocation of the exact
   protected source closure. The new mode verifies protected Main/CI, Root-owned
   immutable bytes, exact complete inventory, and unchanged installed Owner
   verifier, public-key policy and canonical regular Owner profile.
3. Run the existing installer's `--inspect-initial-anchor` or
   `--prepare-initial-anchor` mode with exact candidate/reviewed revisions.
   Preparation reconstructs current state and publishes the bounded complete
   Root-owned offer. It does not admit the action or mutate production authority.
4. The regular Owner reviews the existing authenticated
   `jason_mcp_status` typed view and submits the explicit action/schema,
   scope/manifest confirmations and affirmative decision through the existing
   release approval method. The same request ID returns its original immutable
   proof; it does not renew expiry.
5. The independently authorized Root invocation uses
   `--apply-initial-anchor --scope ... --approval-id ...`. It reconstructs
   the exact current offer, independently verifies the original signature and
   active unscoped regular Owner binding, and durably consumes that proof before
   any transaction effect.
6. The retained transaction pauses the existing Root listener, uses the existing
   global journal admission barrier and producer drain, proves completion of the
   existing synchronous Ticket Core scan, and stops only the exact Runtime and
   MCP containers. It preserves Ticket Core, its owner lock and all provider
   authority. It switches only the reviewed files and then reloads those same
   two containers.
7. Both actual retained applications must report the exact new native
   registration, policy digests, requester, ordered contracts and registered
   contracts before the transaction records readiness. It then restores the
   original admission/listener state and records the terminal result.

No placeholder revision or digest in this document is an executable approval.
The concrete values come from a fresh reconstructed Root offer after the
required source and staging decisions.

## Exact effects and preserved state

The plan contains complete before/after byte hashes and retained before-images
for the existing trusted source, fixed independent bootstrap closure and
descriptor, selected schema-3 anchor pins, exact executor generation-directory
allowance, native configuration, and public registration. Registration is
published last.

The native registration changes maintenance and protected production contracts
to version 2. The literal admitted action catalogue and its complete code closure
come from the exact reviewed candidate. The initial immutable generation remains
the bootstrap; later successor updates use the already prepared independently
enforced generation mechanism.

The signed scope explicitly includes the temporary global journal admission
pause and the same-container Runtime/MCP reload. It preserves:

- The successful original enrollment and all of its retained records.
- Existing native grants, policy, canonical databases, provider credentials and
  identity bindings.
- Container IDs, images, normalized security/configuration/mount projections and
  application source. The only expected process difference is the explicitly
  reviewed restart.
- Existing production freeze, protected native release/control state and peers.
- Existing Root ledger, shared host lock, listener, journal and Ticket Core owner
  lock. No second scheduler, issuer, deployment service or approval engine is
  introduced.

Ordinary pending business approvals are outside the native-contract settlement
gate. Pending native claims or unverified native counterparts prevent a forward
contract switch. If an original old-contract request arrives after review, the
transaction restores the old consumers and preserves that request for the
existing executor; rollback never deletes it or marks it completed.

## Original decision and crash recovery

The fixed private receipt namespace includes both scope and original approval
ID. Root compares the complete issuer envelope and Root offer, independently
verifies the unchanged signature implementation, restricts the raw historical
verifier to the current canonical regular Owner, and passes the existing
consumed IDs into fresh verification.

The Root consumed record is published before effects. New records use atomic
Linux no-replace rename of a completed fsynced file, avoiding the hard-link
window that could leave an unreadable two-link record. Nonterminal recovery
completes file/directory durability before continuing its original recovery
obligations.

The public offer is retired after private proof and intent retention. A new
approval ID cannot revive a consumed or stale public offer. A fresh attempt after
verified rollback must rebuild all before-state, including the retained earlier
result history, and produces a new exact scope.

The journal records this authority under `owner_release_claim` with its explicit
kind. Existing Teams records and token bytes remain unchanged.

Recovery revalidates the original signature at its retained acceptance time and
the exact original scope. It cannot perform fresh forward source installation
after expiry. Before a verified loaded-ready receipt, recovery restores exact
before-images. After that receipt, it completes only the original owned
readback/admission/listener restoration.

A terminal success or rollback receipt is checked first. Subsequent recovery is
strictly read-only. It does not restart a service deliberately stopped later,
resume a listener for an unrelated action, publish another offer or reinstall
files under old consent. Later drift requires a new appropriate action.

## Source custody and readback

The declaration parser and existing closure constants reside in the already
sealed stdlib-only `owner_objective_current_scope.py`. The installer loads that
verified file by exact path before checking the complete bundle inventory. An
extra package initializer cannot run before the inventory rejects it. Ordinary
plan/successor consumers import the same parser and retain its failure codes.

Only pure Python syntax compilation is cached, keyed by exact immutable source
bytes, with a finite 64-entry bound and the existing 1 MB per-file bound. No
identity, signature, retained record, scope or current-state authorization result
is cached.

Loaded proof uses the actual Runtime/MCP application health callback. It requires
loaded and current source/policy/requester/contracts, both approval-policy
digests, registered contracts in authoritative order, workflow readiness and
actual process identity. It does not build a fresh application and present that
as evidence of a running process.

Terminal verified initial admission is an explicit authenticated predecessor for
a later ordinary closure refresh. The predecessor reader requires its original
consumed proof, exact terminal/ready evidence and exact current files; a
successful initial transaction does not strand future governed maintenance.

## Validation and remaining activation requirements

Focused tests are in:

- `tools/tests/test_owner_objective_initial_anchor.py`
- `tools/tests/test_owner_objective_initial_anchor_boundary.py`
- `tools/tests/test_owner_objective_initial_anchor_host.py`
- `tools/tests/test_owner_objective_initial_anchor_journal.py`
- `tools/tests/test_initial_anchor_issuer_interop.py`

The actual host tests use real signature verification, Root/private file custody,
UID1000 receipts, private SQLite stores, the existing journal transaction, and
private fixed external transport ports. They run as UID0 only in the isolated
pinned container, with read-only source, no production mounts and no network.

The recorded focused gates are green:

| Gate | Verified result | Engineering artifact directory |
| --- | --- | --- |
| Planner, cold source boundary, original-proof transaction and crash matrix | 63 passed, 0 failures/errors/skips; 425.08 seconds | `initial-anchor-host-20261130.51zxpvyi` |
| Read-only Root-store observation and expiry before forward start with real rollback | 2 passed, 0 failures/errors/skips; 62.18 seconds | `initial-anchor-host-20261130.1pyvhjk6` |
| Expiry during exact container inspection, rechecked immediately before start | 1 passed, 0 failures/errors/skips; 2.77 seconds | `initial-anchor-host-20261130.0t7qn4pr` |
| Existing journal plus initial Owner-reference/callback cases | 60 passed, 0 failures/errors/skips | `initial-owner-journal-final-20261129.xb8yeqj4` |
| Real UID1000 issuer to UID0 Root consumption and post-expiry lost-result recovery | 1 passed, 0 failures/errors/skips; 45.20 seconds | `initial-anchor-issuer-interop-20261130.gcasfti8` |

All directories are under `/srv/jason/archive/engineering-artifacts/` and retain
exact commands, logs, JUnit and source hashes. The 63-case matrix and issuer
interoperability precede the final read-only/expiry corrections. The three
additional cases exercise those corrections; the coherent required aggregate
gate must cover the final committed snapshot. After the functional tests, the module overview was corrected to describe the
new original-proof recovery mode and an extra parser trailing blank line was
removed; neither change alters behavior. These receipts
are source evidence, not evidence of live admission or playbook acceptance.

Real systemd executor identity/drop-in validation remains a separate existing
CI-only gate in this container environment:
`test_real_systemd_executor_identity_drop_in_disposable_ci`.

This work does not grant production approval, approve public repository
publication, install schema 3, deploy the compatible applications, enable JSON
selection, issue client grants, or establish operational acceptance for any
playbook. Those are separate governed steps with their own exact current
evidence.
