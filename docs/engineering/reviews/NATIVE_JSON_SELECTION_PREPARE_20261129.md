# Exact JSON selection preparation through the existing native transport

Date: 2026-11-29. Source preparation only; no live publication, Root trust admission, approval issuance, grants or provider actions occurred.

## Typed request and immutable binding

The existing `native_objective_issuance.prepare_review` accepts an optional `selection_policy` mapping only when the installed native registration already admits `release.approval.maintenance.refresh@2.0.0` and the caller explicitly selects:

- Action: `PUBLISH-EXACT-REGISTERED-JSON-SELECTION`
- Scope schema: `registered-json-selection-v1`

That exact publication pair requires the mapping. All other actions, omitted selectors and the original maintenance version reject it before requesting Root review.

The mapping uses the existing reviewed-selection document schema. Validation calls `ReviewedShadowPolicyFile.parse_bytes` and `ticket_holds`; it does not write a selection file or create authority. Canonical bytes must fit the existing 131072-byte policy bound. The unchanged existing Root transport also retains its 196608-byte request limit.

Canonical bytes use `json.dumps(mapping, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")`. Array order is retained. The transport sends a detached canonical mapping through the existing `prepare` operation, then re-reads the Root profile through the existing `review` operation.

The reviewed publication step must contain `selection_policy_sha256` matching those exact canonical bytes. Missing, malformed or substituted hashes fail. Every other native action rejects that field. Raw `selection_policy` is never permitted in signed execution arguments. The existing scope, manifest, profile, candidate, rollback, policy and action/schema checks remain in force.

This exact file digest is deliberately distinct from the normalized `selection_bindings_sha256` exposed by actual-process health. The latter sorts entry/capability bindings for consumer comparison; it cannot replace the exact reviewed publication digest.

## Existing CLI

The existing CLI adds `--selection-policy-stdin`, valid only for that exact publication prepare request. It reads a bounded document from standard input, rejecting duplicate keys, malformed policy and oversized input before composing Runtime. It does not accept a new caller-selected Root path, command, provider argument or grant.

Issuance continues to accept only an existing exact scope and stable request ID. Preparation selectors and the new payload flag are rejected on the issuance path. No new tool, queue, staging mechanism or approval engine was added.

## Owner-visible review and activation boundary

The separately governed Root publication handler owns the immutable before/after offer and its exact Owner-visible selection diff, including client, target, version, fingerprint, enabled state, ticket holds, read capabilities and selector context. It must reject material that does not fit the existing bounded review surface; a digest alone is not the human review. This transport independently verifies the digest in the returned and re-read Root profile without constructing or approving a replacement offer.

Source support is not independent admission. The installed old boundary continues to reject unadmitted publication. This unit also recognizes these exact payload-free source selector pairs, only under independently admitted maintenance version 2 and a matching Root-reviewed reply:

- `UPGRADE-EXACT-INDEPENDENT-MAINTENANCE-ANCHOR` / `maintenance-anchor-successor-v1`
- `ENROLL-EXACT-JSON-PLAYBOOK-ADMINISTRATION` / `json-playbook-admin-enrollment-v1`

Both reject `selection_policy` and `selection_policy_sha256`. No installed registration or independently admitted action catalogue changes here. JSON administration enrollment remains dormant while its Root host verification is completed.

Matching reviewed candidate/rollback source is allowed only for exact authority enrollment, JSON administration enrollment and JSON selection publication, whose policy/data effects do not require a source change. Closure refresh and independent-anchor replacement retain distinct candidate/rollback source requirements. Root continues to enforce its own typed profile and independent admission rules.

The prepared Root profile and actual Owner card must both show the complete exact selection transitions. A digest-only profile or card is insufficient. The Root helper tests must prove immutable before/after retention and presentation of every changed client, target, version, fingerprint, enabled/hold state, read capability and selector context before this source is considered ready for governed activation.

## Verification

The focused native preparation/CLI suite and existing native registration/original signed issuance suite passed 70 tests. Tests use synthetic selections and a disposable Root transport; no private operational target identifiers are embedded in source. Coverage includes wrong version/action, omitted required payload, extra fields, invalid holds, duplicate keys, cross-organization policy, both size limits, exact array-order hashing, Root digest substitution, bounded stdin, and rejected payload/selector use on issuance.

Exact commands, environment overrides, source hashes, log and JUnit are retained at:

`/srv/jason/archive/engineering-artifacts/json-governed-admin-20261129.cb59qxfn/native-selection-transport/`

The existing required Runtime workflow runs the complete Runtime tests directory, including the new test module. No extra CI job is required.
