# Shared approval request intake v1

## Scope and status

This change prepares ordinary MCP actions for the existing canonical approval
service. It creates no approval, grant, deployment authority, new database, or
scheduler. Source/test acceptance is separate from deployment and live acceptance.
The current Owner approval policy and each deployed consumer's proof contract
remain authoritative; native release enrollment and its signed evidence are unchanged.

## Request provenance and retries

A shared MCP action retains one exact request across retries and process restarts.
The semantic key binds the authenticated actor, organization, client, capability,
permission mode, and canonical provider arguments. A separate review digest binds
current capability version, policy, risk, safeguards, presentation, and lifetime.
Transient execution/correlation identifiers never mint a second action.

Omitting `arguments.jason_request_key` returns the latest retained exact-intent
request. For a deliberately new business operation, Jason may generate a fresh
opaque key of 1–128 letters, digits, dots, underscores, colons, or hyphens. Users do
not need to type keys or hashes. The same key must be reused on retry; reusing it
for changed intent/review is rejected. Its namespace binds the authenticated
actor, organization, and client. The key is removed before capability argument
validation, provider arguments, and semantic intent hashing. It is never an
approval flag. Each admitted new operation still requires its normal new decision.

The direct internal-note convenience interface retains the existing request.
A deliberate identical note may use the existing generic execute interface with
its own request key; no additional tool is introduced.

## Evidence required for renewal

| Prior condition | New explicit request key |
| --- | --- |
| Completed | Requires the original authenticated signed decision/audit chain, immutable plan binding, every successful step receipt, and the exact successful child execution-ledger result. |
| Denied | Requires the original authenticated signed deny receipt/audit chain and no execution claim/result. |
| Expired without a decision | Requires the retained original expiration, unstarted canonical state, and no decision, result, or child execution claim. |
| Interrupted before card publication | Only after its original durably bound deadline, with no pending card, accepted decision, closeout/step result, possible-execution progress, or child execution claim. A new key creates a separate request; the old request is never resent. |
| Pending, running, unknown delivery, uncertain provider effect | Held. A new key cannot bypass the existing request or manufacture terminal evidence. Unknown delivery may become provably unstarted only after the original card has expired and all no-effect checks pass. |

Intake reservation is serialized in the existing canonical issuance table.
Matching older ordinary canonical plans are checked even when no intake-index row
exists. Default retries adopt the retained request; explicit renewal requires every
matching predecessor to have terminal proof. The legacy execution ledger is also
checked: consumed/uncertain or still-live reservations remain held, expired
never-consumed reservations can prove no effect, and a known successful legacy
operation requires explicit new provenance. Existing rows are not deleted or reset.
The creator rechecks current time before publishing/sending so a paused process
cannot deliver an old card after its retained deadline.

## Complete bounded review

All immutable arguments remain in the canonical plan fingerprint. Ordinary unknown
argument sets larger than the existing 600-character review bound still fail
closed. Existing typed ticket-work transitions use the same validator as execution
and closeout to present exact ticket/client/status effects, full root cause and
final resolution, confirmed historical evidence summary, the retained evidence
digest, and the explicit resolution-memory persistence effect. These facts are
limited to 16 per step, 600 characters per value, 8 KiB per typed step, and 16 KiB
for the plan's step facts. Material targets/effects are not truncated; an action
that cannot be completely represented within those bounds is rejected before
request reservation. This introduces no alternate evidence store.

## Current activation coverage gaps

Keep this source change inactive/draft for global MCP activation until the exact
operation coverage is reviewed. A source test does not establish that all
previously working Owner actions can use the installed shared policy.

| Existing Owner operation | Current shared-route boundary |
| --- | --- |
| Owner-class ordinary actions requested by the sole production Owner, including per-run component execution and approval-requiring ticket/note writes | The inspected November 29 policy has only that Owner in its owner role. Canonical routing excludes the requester from approver candidates. There is no independent eligible approver for the human Owner's own request. Native service-requested approvals do not grant permission to impersonate that service for ordinary human requests. |
| `identity.group.create`, `identity.group.member.add` | The existing trusted AOT pilot resolver derives a client scope from an unscoped Owner. The shared issuer requires the actual Microsoft binding's exact client scope, so these requests currently reject. No client/identity or group authority check is widened by this change. |
| Ordinary internal notes and other untyped actions whose complete canonical arguments exceed 600 characters | The bounded ordinary card review rejects them. The typed ticket-transition presentation does not introduce a generic truncation or large-argument exception. |

The existing v2 policy routes are selectors over registered approval classes,
risk, data classes, and metadata. A unique route's existence does not prove
requester/approver separation, client coverage, or review presentation readiness.
Selecting a route first cannot safely convert a later binding/authority failure
into an Owner fallback. No separate ordinary-operation enrollment record currently
authorizes that fallback. Existing independently verified direct Owner contracts
remain separate; their preservation does not activate unsupported generic routes.

The positive unscoped-Owner-shaped ticket integration fixture uses a distinct,
independently authorized test approver to prove source plumbing and provider
company verification. It must not be reported as current production approver
availability. A matching sole-Owner policy must continue to fail closed.

## Activation and migration gate

A coordinated release must include the matching MCP intake, Runtime issuer,
canonical repository, execution-ledger guard, and typed ticket closeout sources.
Before activation, inventory retained canonical plans and exact legacy ledger
states and preserve all unknown-effect holds. Stop/drain or replace old ordinary
ingress consumers before accepting new requests through this version. A read-only
migration check cannot serialize a separate old process that creates a new legacy
reservation after the check. Do not enable mixed old/new ordinary intake as a
workaround. Existing native contracts, production approval, source/image review,
rollback, policy/identity checks, and provider verification remain required.

## Verification

`implementation/runtime_service/tests/test_shared_mcp_approval_intake.py` exercises
real canonical request storage, Ed25519 decisions, the existing worker, and the
concrete execution ledger at a substituted provider boundary. Coverage includes
retry/restart single delivery and dispatch, actor-scoped keys, changed-intent
rejection, terminal renewal, denial/expiry, delivery/provider uncertainty, legacy
fences, earlier canonical plans, concurrent reservation, and pre-publication
interruptions. Existing issuer/gateway-parser, universal approval, and MCP Datto
policy tests remain regression gates. Ticket acceptance additionally requires the
actual issuer/card/signed-decision/closeout path using the production unscoped
Owner identity shape and independently verified ticket company evidence.

No test result or documentation change constitutes a production deployment or a
live signed maintenance acceptance result.
