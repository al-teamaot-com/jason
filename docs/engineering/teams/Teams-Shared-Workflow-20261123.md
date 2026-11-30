# Shared Teams notifications and approvals — November 23, 2026

Status: isolated engineering candidate. No merge, production activation, provider
writes, real notifications, role changes or PMv4/audit recovery changes authorized
by this record. Today's explicit Owner decisions supersede conflicting older UX,
notification, routing and scheduling requirements; production safety remains.

## Owner-confirmed contract

- One shared communications/approval capability for procurement, technician,
  playbook and release workflows; each retains existing business/authority rules.
- Procurement owns Autotask reads, limits, amounts, PO/invoice validation and
  execution. Teams is the presentation channel, not financial authority.
- An explicit in-limit purchase request needs no second human approval. Check
  total including tax, freight and fees. Missing/ambiguous limits fail closed.
- Above-limit requests follow Supervisor contact relationships until sufficient
  authority is found. Missing/unavailable/invalid routing falls back to Al Davis.
- One decision covers the bounded reviewed purchase and ceiling. Material changes
  require amended scope; ordinary internal steps must not demand repeat consent.
- Remind hourly during 08:00–18:00 America/New_York Monday–Friday. Escalate after
  600 accumulated business minutes. Holidays are configurable; no holiday dates
  were supplied, so the supplied calendar excludes weekends only.
- Approval/action-required, escalation, verified completion and human blockers
  notify both requester and current approver. No routine progress stream.
- Requester copies carry no approval buttons; current approval authority stays
  independently enforced. No self-approval permission is added.
- An authenticated Jason interface, including ChatGPT, may accept decisions under
  the same independently verified identity/scope/audit rules when Teams is down.
  Queue/reconcile Teams notifications; never equate provider acceptance with read.
- Supervisor is an active Contact Text (Single Line) UDF. Use the supervisor's
  email address and resolve one active same-company contact plus trusted binding.
- Cards must be concise, mobile-readable and free of internal jargon. The request
  supplies actual facts; centrally configured templates choose labels and fields.
- Business settings and additional presentation templates use configuration or DB
  entries, with validation, auditable versions and safe reload, without rebuilding.

## Reuse and implementation

Extends existing `TeamsGatewayPlaybookApprovalSender`, canonical signed approval
requests/callbacks, procurement maintenance, submission store and composition.
No new bot, approval ledger, scheduler, credential or provider endpoint.

`JASON_TEAMS_WORKFLOW_POLICY_PATH` is optional; absent means unchanged legacy
behavior. The supplied `config/communications/teams-workflow-policy-v1.json` is
**disabled**. An explicitly supplied invalid file fails closed. Reads reload at
each operation. Apply edits by atomic file replacement, through an authorized
configuration change path. Full config digest supports evidence; the routing
scope digest pins fallback routing independently of presentation and timing.
Changing labels/reminder intervals does not demand new purchase consent. The
existing supervisor policy also reloads its file for decisions and revalidation;
policy changes cannot be hidden by an old in-memory snapshot. Existing granted
authority still bounds the eligible recipient set.

The common renderer chooses an existing capability/mode and reads facts only
from its persisted approval. It copies existing signed action IDs/nonces rather
than letting configuration invent callbacks, grants, amounts or approvers. A
second existing approval type is proven by adding one template in a test.
Purchase item, vendor, requester, quantity and total cannot be omitted.

Supervisor lookup uses existing governed Contact search and trusted Microsoft
bindings. The relationship is routing evidence, never a grant. Candidates must
already be in the approved procurement authority set; insufficient limits are
skipped, loops/cross-company/ambiguous/inactive entries fall back safely. New
supervisor privileges still require the existing authorized role configuration.

Durable notification attempt claims are atomically stored in the **existing**
submission row. They survive process restarts; partial/unknown sends stay claimed
for reconciliation. No blind retry can duplicate the same event. Requester and
approver each receive one initial notice (action card vs non-action copy), rather
than an action card plus duplicate status message to the approver.

Business timing is independent of the short-lived card challenge. Expired
procurement offers are cancelled through canonical compare-and-set and replaced
with a new nonce/request for the same business digest; the business clock is not
reset. A simultaneous valid decision races against that existing atomic terminal
transition, not against an ad hoc approval database write. The old request remains
immutable history. A late click that already marked it EXPIRED does not strand
the business request; only an undecided offer may be renewed. Al receives continued hourly reminders at the final fallback;
there is no self-escalation and silence never approves anything.

## Additional canonical integration

The disabled-by-default `workflow_approval` MCP action reviews an existing
configured purchase and accepts an explicit Approve/Deny with its exact reviewed
scope. The server independently derives tenant/OID/principal and assurance from
validated Entra OAuth; none are tool inputs. It audits a token fingerprint plus
exact decision/scope/response/time evidence through the existing authority audit
before consuming the **same** canonical one-use receipt. Raw bearers are not
logged. Live binding, organization, current Supervisor relationship, spending
policy, material digest, expiry and no-self-approval gates remain. The new channel
`jason_mcp_entra` is accepted only for configured purchases; legacy purchase
receipts retain their Teams-only guard. No global Owner-admin role or release
permission is granted. A provider-execution or notification failure cannot erase
an already durable human decision or demand a duplicate decision.

The existing gateway records real issued-card references in its existing decision
store. A canonical terminal receipt can replace only the original bot messages
bound to that tenant, recipient, conversation and approval. Editable callback data
cannot select another message. Configured terminal cards have no hidden or visible
vote actions. The reactive Teams callback and authenticated MCP fallback both
reuse the existing bot update API. Existing procurement maintenance queues and
reconciles terminal presentation separately from purchase execution. Old replaced
offers show a configured inactive-link state. An update failure retains the
canonical decision and a reconciliation requirement, never a repeat purchase.
Untracked pre-upgrade or synthetic-message references remain unverified.

Configured sends carry stable per-approval/event/recipient communication IDs.
The existing gateway store claims the send before provider message execution,
retains real acceptance receipts and returns an identical saved receipt on a
matching retry. A changed payload is denied. An interrupted provider outcome
without a stored receipt remains blocked; synthetic IDs never prove delivery.
The internal receipt-read route performs no send or approval. Maintenance stores
an exact replacement plan and deterministic approval ID in the existing submission
row before retiring an offer. Canonical CAS and immutable scope checks make
recovery after cancellation, request creation, pointer transition or a partial
fan-out reuse the same request/nonce. Business clocks remain unchanged. Expired
undecided replacements are superseded without invented delivery or consent.
Older claims lacking a persisted recovery plan still require evidence review.

## Acceptance and limits

Latest local verification: **277 Python tests passed** across targeted runtime,
composition, procurement, MCP handoff, canonical approval/security and architecture
suites; **46 Node gateway tests passed**. Engineering standards, documentation
control, syntax/compilation and diff checks PASS. The gateway workflow now runs all
its test files. A packaging regression test found and corrected a missing
`objective-approval-route.mjs` copy; new modules are also explicitly packaged.
The installed SDK's pinned 1.6.1 source confirms `updateActivity` support.

These are source/fixture tests, not provider-backed acceptance. No production
application, credential, authority, service, contact or provider state was changed.
Operational identity, routing, provider, release-health and receipt evidence must
be verified through the governed internal acceptance process. Public source tests
and published repository revisions do not establish those live conditions.

Source tests cover business hours, weekends/holidays/DST, policy reload, stale
routing and scope, exact-cent numeric UDFs, requester non-action copies, a second
configured template, denial/replay/expiry, authenticated alternate-channel
receipts, authority/audit failures, recovery at both cancellation/create
interruption points, unknown provider outcomes, original-message isolation and
terminal card updates without repeat execution.

The following remain operational/integration acceptance:

1. Satisfy the existing native production health, freeze, exact-source and
   serialized-release gates before requesting deployment or activation.
2. Reconcile open core-service changes and prepare an exact reviewed protected
   core release. The independent-component controller explicitly protects runtime,
   MCP and Teams gateway; it must not be repurposed to swap them. Do not deploy
   full current Main as a Teams-only update or transplant unrelated Owner/audit
   changes from the feature branch's complete MCP server file.
3. Deploy the coupled gateway/runtime/MCP interfaces under the existing exact
   source/image/rollback release controls. Keep the policy disabled until the
   controlled canary is approved and the app's tool publication is verified.
4. Real active requester/supervisor/Owner roster/authority review; fresh Contact
   spending/Supervisor readbacks and controlled changed-before-consent rejection.
5. Real Teams mobile/desktop Approve/Deny; ChatGPT fallback with independent OAuth;
   expiry, replay, partial send/restart recovery, original-card update/readback,
   requester visibility, exact provider execution/readback, original detector
   recheck and no PMv4/Ticket Core collateral regression.
6. Complete the existing producer migration and final receiving/invoice matching
   plus service paused/restored integration after core canary acceptance. The
   current PO processor ends at `ordered`; it must not emit whole-purchase
   completion before the owning lifecycle verifies its remaining final gates.

## Integration and release boundary

Original baseline: `2e231c0b5462a2d86abd434ba6074005c4d87c80`.
Reconciled main baseline: `b9274191a79bda16bb687a866b4458bda6bf6361`. Changes touch runtime
composition, existing procurement flow/maintenance and shared approval sender;
these overlap PMv4/identity/procurement consumers. Preserve active source pins.
No automatic merge or promotion. Risk classification: **High-Risk** because
routing and approval continuation are affected. A full-main runtime promotion is
not an isolated Teams deployment merely because this branch is isolated.

Before release, reconcile relevant active PRs and exact current production
component sources, review the complete delta, select immutable tested candidate
and rollback, verify PMv4/audit recovery state and serialize activation through
existing release control. Do not substitute this source branch for another
workstream's release candidate. No production approval is requested by this draft.

Rollback: withhold activation; for a future activated component, restore its
exact prior reviewed artifact/config. Retain immutable approvals, submission
claims and provider evidence. A runtime disable stops configured pending work
for review; it must not quietly revert a configured approval to legacy authority.

Related existing work: #1440, #1566, #2043, #2165, #1306, #2015, #699, #1979.
Do not duplicate these projects or close them based on this candidate.

### November 27 shared producer and release-channel reconciliation

The existing configuration is loaded once in runtime composition and reused by
the existing purchase, playbook, universal-plan and release delivery adapters.
Nonpurchase presentation must retain the entire canonical review and its exact
decision choices. Configured purchase presentation retains canonical actions.

A separately reviewed optional successor to the existing Owner-reviewed release
policy (schema 3.2) permits signed Teams decisions for one exact configured
licensed Entra Owner, alongside the already supported independently signed
MCP Owner decision. It retains the normal/protected-core risk limits, native
health, immutable SHA/manifest/scope, existing freeze transaction and rollback.
It does not restore mandatory Teams, privileged admin Teams roles or a second
CCC approval. The current source and live policy remain 3.1. No activation is
authorized by these source changes. The protected-root policy migration remains
at its separately reviewed contract; selecting or adopting schema 3.2 requires
the existing independent material review and native policy adoption gate.

If a signed Teams receipt arrives after the exact MCP approval was recorded,
the host compares the complete candidate, rollback, manifest and scope binding.
It retains the later receipt as immutable audit-only evidence and neither
replaces the first grant nor creates another unfreeze. A later reconstruction
must never treat audit-only evidence as a release grant. Changed scope or
manifest fails closed. The existing source and live authority paths remain
unchanged for current schema 3.1. This is source/fixture evidence, not a real
Owner decision, live delivery, production release, or root policy adoption.

### November 30 — general-purpose notification event registry and new-workflow proof

A Teams event template is selected by a **configured semantic event ID**, not
by a code-defined list of specific MSP providers, playbooks, tickets, or approval
types. New event names can be registered under the existing versioned
`teams-workflow-policy-v1.json` `events` map without modifying the gateway,
provider endpoint, authority or approval service. Event identifiers are bounded
ASCII lowercase dotted/dashed/underscored tokens; the registry is capped at
128 entries. An unregistered or disabled event cannot render a card. These
notification events are presentation only, never an authorization, actor,
provider write or Teams callback.

The existing universal `Interaction` v1 contract still accepts arbitrary
registered Jason workflow identifiers for `NOTICE` and `PROGRESS`. When a
workflow needs a decision, it must first persist a canonical `ApprovalRequest`
with an exact actor, permitted approvers, scope and expiry; the **same**
`ExistingTeamsInteractionAdapter` then presents it. All signed inbound
decisions remain owned by the existing canonical dispatcher and JKD/CCC gates.
No per-workflow Teams send code or new bot is introduced.

Source-only regression proves a newly introduced AOT asset-audit producer can
send one notice and one independent approval presentation through the identical
channel/adapter without acquiring execution permission. Repeated delivery is
rejected by the existing durable claim. A custom configured backup event renders
a card without action buttons; invalid, missing and disabled event names fail
closed. Existing procurement and playbook notification behavior retains its
configured event IDs.

**Rollout boundary:** This source change is inert until independently deployed.
The current production universal approval service is already enforced and has
independently recorded prior Teams decisions; that does not enable the optional
shared notification presentation policy. Do not activate an example policy or
promote full Main as a shortcut. A later config-only activation must be reviewed,
root-custodied, recipient and audience bound, and initially shadowed without
sending duplicates. Verify the original provider-accepted receipt, actual
licensed-recipient Teams message, signed Approve/Deny receipt, one governed
continuation, terminal notification, rollback and Ticket Core noninterference
before declaring the unified system production-complete. Preserve the current
breaker's open state and concurrent runbook deployment until separately
authorized transition.

### November 29 ticket work continuation (source verification)

The existing universal-plan worker now closes the existing ticket start, handoff
and completion transitions through the canonical execution ledger and durable
work-claim store. Completion records the reviewed, verified resolution package
and closes the exact work epoch before the plan can report completion. This adds
no capability, grant, approval channel, scheduler or approval database.

The approved request pins the ticket, original work claim and complete resolution
package. A typed review shows the actual company, ticket-status change, full root
cause and final resolution, historical evidence counts, explicit resolution-memory
effect and retained-package digest. The complete package remains in the immutable
request fingerprint. Material review text that exceeds the visible fact bounds
is rejected; unknown oversized ordinary arguments retain their existing limit.

Owner execution scope remains unchanged. The MCP canonicalizer pins the company
from its existing authoritative ticket read as expected_before. The existing
provider precondition independently reads that ticket/company before PATCH.
Post-mutation readback must prove the same ticket, status and company. Resolution
memory uses that proven company; an unscoped Owner request remains unscoped and
does not gain a derived client execution context. A scoped request must also match
the proven company.

A short cross-process lock protects every JSON-store mutation. A separate
per-ticket lock spans provider admission and outcome recording, so unrelated
tickets are not blocked behind one provider call. Durable transition holds exclude
competing start/handoff/completion actions after an unknown outcome. Cancellation
releases an unstarted hold only after an exact ledger compare-and-set has made
that child non-executable. The same-plan loser cannot cancel an active winner or
overwrite the winner's completed progress.

Recovery accepts an exact canonical successful result and performs local closeout
only, including after the original execution approval expires. It cannot replay a
provider mutation. Direct MCP recovery runs before legacy approval reservation can
replace expired successful evidence. Changed actor, client, payload, work epoch,
resolution evidence or provider-company proof fails closed. A denied or expired
unstarted decision performs no provider action.

The completed closeout receipt is durable before the terminal reservation is
released. A new start may then create a new work epoch. Fresh MCP resolution case
identifiers include that epoch's fingerprint; prior approved packages and immutable
case records remain readable. A second completion of the completed old epoch is
not executable, and reading old completion evidence never modifies a new epoch.

Claim readers accept the previous JSON record format. New optional transition
fields and per-ticket locks require compatible MCP and Runtime consumers sharing
the configured JASON_TICKET_WORK_CLAIMS_PATH. A Runtime-only activation against an
older MCP writer is not verified compatible. Source rollback must preserve retained
decisions, transition holds, closeout receipts and successful provider evidence.

Isolated source tests cover actual Entra/MCP intake and rendered review, signed
decision, canonical provider dispatch, exact company proof, interrupted local
publication, expiry recovery, cross-process exclusion, same-plan races, new work
epochs and the existing direct route. They substitute external provider transport
and do not establish live acceptance. The current sole-Owner-role case remains
denied when the requester is that sole eligible approver; these changes neither
relax self-approval policy nor invent a service requester or additional authority.
Production deployment, configured route activation and live end-to-end acceptance
remain separate governed work.

### Root-custodied, hot-reloadable shared workflow policy (2026-11-30)

The existing `JASON_TEAMS_WORKFLOW_POLICY_PATH` selector continues to work as
before. If it is empty, normal runtime startup selects the *already existing*
`/etc/jason-owner-release/coordinated-readback/teams-workflow-policy-v1.json`
only after a separately reviewed Root installation. A missing file preserves
the prior disabled behavior. This directory is already mounted read-only
inside the runtime and is Root-owned end-to-end; unlike the writable authority
volume, no runtime principal can swap or replay a Root-owned configuration
through a writable parent. No new Teams bot, environment mutation, mount,
provider credential, scheduler, or approval system is required.

The automatic path requires a regular, single-linked, Root:Root-owned, mode
0444 file **and Root-owned non-writable ancestry**. Contents are read under
an O_NOFOLLOW descriptor and checked with fstat of that descriptor on every
operation. Broken links, non-Root substitutions, malformed policies, oversized
policies, or concurrent in-place edits fail closed rather than enabling a
default notification or substituting authorization. Changes to presentation
or reminder intervals can be applied
by atomic, separately governed Root-owned replacement and are then reloaded
on the next operation. Sending a notification never creates an approval or
grants permission to execute an action.

Production sequence requires an exact, separately authorized Root seed of a
**disabled** policy before installing the reviewed runtime-only image. An
explicitly authorized activation may replace that policy with an enabled,
bounded, versioned file after deployment. Both stages need immutable before
and after evidence, exact hashes, original rollback, and live delivery,
decision and one-continuation acceptance. The native coordinated image
release protects MCP, Teams Gateway, Ticket Core, OpenBao and the stopped
shadow and cannot itself authorize policy modification. No production
installation or activation is claimed by this source change.
