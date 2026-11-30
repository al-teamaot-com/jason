# Exact initial empty JSON selection foundation

Status: isolated source correction from frozen aggregate
`214159d247c1fbcead2ea5a5996a724e414325ab`. This review records no live trust
admission, approval, policy publication, consumer restart, grant or operational
acceptance.

## Reproduced dependency gap

The fixed Root selection file is absent in the read-only observation retained at
`/srv/jason/archive/engineering-artifacts/json-release-dependency-audit-20261129.9drrecbq/fixed-selection-policy-observation.json`.
The existing maintenance publisher required at least one initial selected entry,
while correctly rejecting ticket selections and legacy-ticket holds when the
actual worker is external. The external publisher requires Ticket Core already
to have its separately reviewed policy-consumer image and read-only policy mount.
That image-release profile itself requires an existing disabled policy. An empty
foundation is the only initial publication in this sequence that selects no work
and claims no executing-worker hold, but the builder and Owner review renderer
previously rejected it.

The shared parser, actual Runtime/MCP selection readback, native prepare payload
validator, and Ticket Core release policy validator already support an empty
entry list. This correction changes only the narrow initial plan guard and its
complete Owner-visible explanation.

## Exact admitted effect

The existing action remains
`PUBLISH-EXACT-REGISTERED-JSON-SELECTION / registered-json-selection-v1`, under
`release.approval.maintenance.refresh@2.0.0`. Source recognition does not install
or admit this contract.

When the fixed policy file is absent, the zero-entry case requires exactly:

```json
{"schema_version":"1.0","organization_id":"aot","entries":[]}
```

The validated proof must contain no bindings, no staged version identities and
no ticket holds. Extra policy keys, a forged nonempty proof, a prior policy proof
or an already-loaded consumer baseline are denied. Shared parsing and the actual
read-only registry proof still run in both exact reviewed consumers; the action
does not create a registry to satisfy its own prerequisite.

The original signed scope retains one absent-to-present, Root-owned mode0444
file change at
`/etc/jason-owner-release/coordinated-readback/registered-json-selection-policy.json`.
It retains the exact current images and container identities for the existing
Runtime/MCP pause/restart, plus the original policy, native registration,
authority and protected-file observations. It creates no grants and permits no
provider mutation, playbook activation, version promotion, acceptance marker or
independent trust update.

The prepared Owner review explicitly says:

> CREATE policy: absent -> empty; selected entries=0; legacy ticket holds=0.

The same prepared profile carries the exact scope and canonical policy digests.
It is not a digest-only approval. Existing nonempty initial selections must still
be disabled and retain their applicable ticket holds. Existing-empty to
existing-empty formatting changes still fail the semantic-change requirement;
this exception cannot be used for a later removal or replacement.

## Actual loaded-state and recovery proof

The concrete existing queue and host transaction preserve the original signed
claim, retain recovery before effects, stop/start the same two consumers, and
require their actual cached readback to report the fixed selection path and the
semantic SHA-256 of the empty binding list. Administrative status remains
inactive with no registered manage contract or workflow. Runtime's external
hosting setting may remain unchanged because this foundation makes no work or
legacy-hold claim.

Registry bytes and existing authority rows must remain unchanged. Failure after
the file write restores absence and reloads consumers into their original
not-loaded state. Loss of the ready response is reconciled under the original
claim, including after its execution deadline, without another publication or
grant operation.

The Runtime/MCP-only publisher continues to reject both proposed and prior ticket
holds when actual hosting is external. Publishing a disabled held ticket,
enabling it, or removing its hold requires the separate exact three-consumer
production profile. This correction does not change that boundary.

## Correct prerequisite order and remaining preparation

The following is a dependency order, not evidence that any future action has
already been approved or performed:

1. Integrate the reviewed source and required verification, then use the existing
   exact coordinated release route to install compatible Runtime/MCP source if
   their current images lack the fixed-path, native contract or storage proofs.
2. Independently establish the exact new immutable schema3 trust generation,
   maintenance@2 and production@2 registrations and admitted action catalogue.
   Current schema1 maintenance refresh preserves its existing authority and
   cannot perform this transition. The old one-time enrollment/rebind exception
   is consumed. The successor handler in this source starts from an already
   admitted schema3 generation; an initial executable trust-transition path
   remains a separate preparation/authorization requirement.
3. Review and approve this exact empty foundation publication. It needs no
   Ticket Core policy mount or JSON admin enrollment and creates no target hold.
4. Review and approve preserved registry alignment, then the exact Ticket Core
   image/read-only-policy-mount release. Registry alignment must have a verified
   storage/configuration-only compatibility proof for the old Ticket Core
   source, which lacks the new registry parser; it must not claim that old code
   loaded a JSON registry. That separate source correction is required before
   this order is executable.
5. Stage or verify the selected immutable version, then use the external
   production publisher to add the exact disabled held target. Runtime/MCP's
   absent selection environment key must be validated through their actual
   fixed-default loaded path; explicit empty/conflicting settings remain denied.
   Correcting the external publisher's overly strict explicit-key prerequisite
   is a separate narrow source unit. Ticket Core retains its explicit setting.
6. Separately enroll the local administration/finite-authority actions, approve
   the exact finite client grants and the exact version promotion/activation,
   then review the external enable transition. JSON admin enrollment can follow
   the already-loaded empty foundation without selecting a ticket. Provider
   authority and version promotion remain distinct requirements.
7. Verify the selected playbook through its real normal worker, exact provider
   effects, original receipts, recovery behavior and acceptance criteria. These
   source tests do not make any of the 19 playbooks operationally accepted.

The empty foundation removes the file/mount ordering cycle without granting an
executing worker any new permission. Initial trust admission and the separately
tracked old-image/effective-path compatibility corrections remain explicit.

## Verification

The focused new gate passed 10 tests with 77 deselected. The full affected gate
passed **100 tests, zero failures, errors or skips**, in 157.80 seconds with exit0
and unchanged source hashes. Counts overlap and must not be added.

The focused new tests exercise the shared native payload validator, exact empty
scope and Owner-visible review, adversarial proof/material checks, subsequent
admin enrollment, real retained signed queue dispatch, actual loaded empty
readback, unchanged registry/grants, write-loss rollback and expired original-claim
ready recovery. The complete affected policy and external-hosting suites also
retain their prior selection, drift, scope, rollback and external ticket-hold
denials. Exact commands, source hashes, logs and XML are retained under
`/srv/jason/archive/engineering-artifacts/json-empty-selection-foundation-20261129._xrcl03s`.
