# Review only: exact prior-verifier trust admission

**Not an execution procedure or authorization. Do not merge this review packet.**
This branch requests a separate independent review of the blocked trust
admission, rather than another review of the already-accepted successor code.

## Facts and boundary

- Protected source 35d959339bf683077dcc23f0041fba6389f2ad0e includes the
  reviewed successor correction from #3181. Its frozen offline projection
  harness passes. That is source evidence only.
- The currently enrolled bootstrap source is
  44b4e954626283db4ae31b5ef6f29d62a09d292b. Its original native
  observation fails before successor review with
  NATIVE_OBJECTIVE_INSTALL_COMMAND_python3 because historical native
  component observations cannot be interpreted by that verifier.
- The three-file offline prior projection in
  tools/owner_objective_prior_verifier.py has the deterministic 45-file
  map 610fd0ab37b5a85ecd56dd9d05ba07177215baeb8e4f4050d09b07abcc805448.
  Its baseline map is
  16e86043bef34446269e25089dd174caab8a16df2b0c860ea3ece79b975ecc3b.
  The successor closure has 46 files and its reviewed map is
  c5109aa142c14bddd5f1c14c824aabee48dd9c1ade53b2df73feef493d1446f7.
  No source map is a production admission or a protected-main identity
  for the projected bytes.
- Ordinary root-anchor rotation excludes the relevant protected Root
  verifier members. The existing first-trust action cannot be reused.
  Native successor inspection runs the original verifier, which fails.
  The projected verifier cannot authorize its own admission.

## Request for independent technical decision

Identify the shortest existing independently trusted admission operation,
if any, that can authorize and enroll the exact projected prior under
the effective governance described in
docs/operations/Governed-Root-Anchor-Rotation-20261130.md and
docs/operations/PMV3-Minimal-Production-Release.md. Name the actual
already trusted entrypoint and contract, how it establishes independent
trust of the exact projected bytes, and how it obtains a real authenticated
exact Owner decision, preserves immutable bootstrap and native history,
and provides verified rollback.

If that entrypoint does not exist, state that explicitly and identify
the minimal separately reviewed one-time trust-migration implementation
that is necessary before operational approval. Prefer existing registered
signed approval, release locking, rollback and independent readback
capabilities. Avoid additional persistent services, generic privilege,
new credentials or release architecture.

Reject direct unreviewed edits to protected files, fake source ancestry,
reusing consumed first trust, candidate self-authorization, relaxing
native admission checks or manufacturing audit/approval receipts.
Require exact root custody before and after, verified independent source
provenance, an authenticated exact Owner decision bound to the full
before/after/rollback inventory, a one-use immutable decision/intent,
existing exclusive locks, no active conflicting jobs, clean actual
production gates, retained exact original state, and independent readback.
Fail closed on changed custody, wrong source/map/identity, stale or
replayed decision, open breaker, active executor or incompatible history.
Test interrupted admission and rollback without overwriting foreign
bytes. Preserve every existing application and provider boundary.

No changes to production, approvals, deployment or the code in #3181
are requested in this PR. A review of this document by itself does not
certify any not-yet-implemented or not-reviewed executable migration.
Please return a specific supported path or a bounded design/negative
test finding, not merely a generic clean source-review receipt.

## Follow-up: exact source identity and protected ancestry (P1 accepted; unresolved)

The separately reviewed one-use migration from the P1 finding is necessary.
There is an additional specific constraint: the unchanged schema-3 generation
pins contain a source SHA and generation ID bound to that SHA; they have no
field to distinguish an offline projection from a real Git revision. The
ordinary subsequent successor review requires the incumbent source SHA to be
an ancestor of the proposed protected source.

An isolated Git object holding the actual three-file projection on the
original baseline has been verified to contain exactly the 45-file projected
map; it is **not** an ancestor of 35d959339bf683077dcc23f0041fba6389f2ad0e.
No published or protected revision acceptance is asserted for that object.
Do not label the projected bytes as the original baseline or current main, or
create an ancestry-only merge.

Please assess the minimal lawful resolution:

1. Is a **final-generation-only**, independently authenticated one-use
   administrative migration admissible under the existing maintenance
   contract? The offline independently reviewed prior would remain an
   independent, separately sealed **read-only observation verifier**, never
   a selected generation, never an approval issuer, and never a substitute
   Git identity. A separately reviewed migration authority would validate
   the actual historical observations and the exact final protected source
   and complete before/after/rollback inventory independently, with
   immutable bootstrap and all normal safety gates unchanged. It would
   require its own authenticated exact Owner decision, durable intent,
   locks, rollback, and independent cold-start verification. This is a
   design question, not permission to bypass the current verifier.
2. If the existing contract cannot support that, identify whether an actual
   protected source-history integration or an explicit separately reviewed
   authority/provenance contract change is unavoidable. Identify the
   specific contract or check and why.
3. Explain what needs to be implemented and tested to prove that the
   procedure cannot admit a change beyond the exact final generation,
   falsely attribute historical evidence, select a projection under a
   mismatched source SHA, mint an approval, or continue after a safety
   failure.

Do not treat a clean documentation check as executable migration approval.
No source or production modification is requested from the reviewer.

## Follow-up: admissibility of existing non-admin authenticated sign-in

The isolated admission/recovery transaction contract on #3188 (commit
118d87cd9f653135e8c9b695a803506bdc36a8da) passed its 17 fixture tests and
independent code/security reviews. It has no production host adapter or
approval issuer. Review receipts do not establish either.

Read-only evidence from the existing deployed installation:

- The independent Microsoft Teams connector fetches actual message objects
  with verified Entra author IDs matching the root-published Owner policy;
  its current logged-in profile matches the regular licensed Owner. The
  authoritative binding readback has exactly one active unscoped matching
  regular Owner binding. The admin identity has no Owner authority.
- This externally authenticated Teams connector output is not a
  cryptographically authenticated Root input. The currently registered
  Graph credentials have directory/mail logical scopes; no live direct
  Teams message reader on the host has yet been established. Do not export
  tokens, grant Graph permissions, or turn caller JSON into approval.
- The installed independently pinned identity-verification helper
  `owner_signer_recovery.py` matches SHA256
  24d3632a4b0aa60851a1c82ccb15539eb823dd26afa5a1a2cc8c7afc54d72153.
  Its `jwt_owner` verifies Microsoft signature, issuer, audience, token
  validity, tenant, object ID and Jason.Read scope. The legacy helper
  accepts both the regular Owner and the historical admin identity.
  **It must not be called as a production operation or taken as sufficient
  authorization.** A separately reviewed caller would have to enforce
  the current exact regular Owner policy and active unscoped binding,
  explicitly deny the historical admin identity, and bind a fresh exact
  decision to the complete administrative packet. The existing recovery
  prompt and operation are unrelated; do not reuse them or the existing
  scoped-release signer.

The Owner authorized review of this non-admin alternative only, not
production installation or an authority amendment.

**Specific independent judgment requested:** Under JES-009/010 and PMv3
administrator-led maintenance, does a separately reviewed one-use fresh
non-admin Entra device-code proof plus exact decision in the authenticated
session satisfy the decision channel requirement for this administrative
scope, *if expressly authorized* as such? Or must the decision itself be
captured by an independently authenticated Teams/Jason channel, with a
trusted transport that Root can verify? Distinguish identity verification
from approval, and identify any explicit policy adoption necessary before
implementing/enrolling a live adapter. Specify the smallest authentic
decision transport that avoids new standing grants, token export,
untrusted file/flag input, or native receipt substitution. If no current
approved route can supply this exact decision, say so. No login, code
modification, authority amendment, or production action is requested.

## Follow-up: Owner-selected Teams administrative handoff

The Owner has explicitly selected the existing Teams policy and an exact
one-use administrative evidence handoff, not a device-code policy exception
and not an operational approval. The corrected isolated handoff and recovery
contract on #3188 at f14267e5df84af7fc08cbc02f5035df85d8a40cd passed 26
fixture tests: direct message/Owner/tenant, edit/deletion, original expiry,
channel/operator and packet binding, replay and interrupted recovery. It
still has no trusted host or issuer.

Read-only data reconstruction matches the actual root-published original
bootstrap and selector hashes and all 45 live immutable bootstrap file
hashes. The static proposed final-only selector has all 46 exact reviewed
protected-source file hashes; its action catalogue is byte-equivalent to the
original 12 actions. The static selector proposal is not an eligible
operational packet; Root custody, live observation, source, gates, the full
scope and admission/recovery executable require independent review.

### Proposed concrete evidence trust boundary for decision

1. From a separately reviewed, independently sealed read-only observer and
   immutable source, the fixed administrative review procedure produces the
   precise operational packet and its digest with actual before/after,
   preserved protected observations, original listener, locks, exact
   rollback and original Owner policy/binding. It records the exact
   authorized conversation, initial approval window and designated existing
   local administrator in the immutable handoff digest.
2. The regular Owner posts the **exact** packet plus handoff digest decision
   into that existing approved Teams conversation. The designated authorized
   administrator independently obtains the actual Microsoft message through
   the existing authorized Teams readback, verifies the regular Owner's
   actual tenant/object identity and active unscoped binding, message ID,
   conversation, unedited/undeleted original content, time and unexpired
   window. An independent connector readback may corroborate; not a pasted
   message, screenshot, caller JSON or generated native receipt.
3. The separately enrolled, fixed local administrator-to-Root procedure
   requires the designated existing administrator's authenticated local
   administrative session, records its actual audit identity and explicitly
   attested direct Microsoft observation, and seals the **exact** complete
   evidence and scope in a distinct Root-custody one-use administrative
   record. The proposed trust is the established accountable administrator's
   direct provider readback and trusted session as authorized by PMv3, not
   the intrinsic cryptographic authenticity of a serialized connector
   response. No unprivileged input alone suffices. No new credential or
   service; no generic Root action. The trusted handoff and executable
   custody procedure must themselves be explicitly independently reviewed
   and admitted before action.
4. Under both existing release/anchor locks, the fixed executable rechecks
   exact original root custody, active Owner binding, sealed operator
   evidence, source and observer, protected history, actual safety gates,
   absence of other jobs/unresolved intents, original scope and freshness;
   retains durable one-use intent before staging any immutable final
   generation; selects the pins last; cold readback and exact rollback
   follow the separately reviewed administrative recovery contract (not
   native signed Teams intent). Do not overwrite foreign state. Preserve
   original receipts, immutable bootstrap, other jobs and application
   components. Failure to establish trust or readback means no effect.

**Targeted admission review request:** Is this exact trust model of
administrator-attested independent direct Teams readback via the existing
designated administrator's authenticated local session valid under the
already adopted PMv3 administrator-led contract, or does it require a
separate protected authority amendment or additional trusted direct
provider transport? Identify *specific mandatory* Root session/custody
evidence and review/negative tests for the executable handoff, including
how the genuine Microsoft decision must get to the Root boundary without
accepting unauthenticated caller bytes. Do not silently equate a Root-owned
user-supplied file with a verified provider message or accept shell
confirmation alone. No action, code edits, approval or deployment requested.
