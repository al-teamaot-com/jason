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
