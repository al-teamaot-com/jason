# Offline Context: preserve the approved one-witness limit

## Decision and source scope

The canonical playbook, `docs/playbooks/Jason-Offline-Ticket-Context-Augmentation.md`,
permits exactly one classifier-approved `Get-NetIPConfiguration` command in
section 7, step 4. Section 23 records the September 30 Owner-approved branch as
one fixed-server witness command and one duplicate-suppressed internal note.
The document's only history is the September 30 design and shadow-status
commits (`7842e7776444cb23af19781d858e928081b15bb6` and
`1be5f11139938c10cbe67c00b9d8783b1d0486de`). No later canonical increase was found.

The historical Python loop sampled the first 20 peer records and stopped
probing only after a successful read. A failed or empty result could therefore
cause up to 20 distinct online server attempts, each with a 30-second provider
timeout. This conflicts with the documented one-command limit. The registered
JSON workflow already enforces that limit and keeps lower-confidence site
evidence after an unsuccessful witness.

The source correction makes the existing legacy loop mark the witness attempt
before calling the provider. Failure and empty output consume the attempt.
The next normally due assessment may try again. The same exact-client/site
reads, peer-role handling, static command, provider timeout, ten-minute cadence,
source-version rechecks, promotion requirements, note behavior and JSON holds
remain in place. No new tool, worker, scheduler, approval path or authority is
introduced.

## Immutable JSON and release boundaries

The JSON document remains `offline_ticket_context_augmentation@0.1.0-migration.4`,
fingerprint `7882908a375158f7111795aaf5cb45d7402bae0ef8eb1d7f1c108fc5844ab1dc`.
Its worker, graph, policy limits, source map and selection contract do not change.
A new candidate version would misrepresent an unchanged document; existing
version-specific evidence is preserved. The legacy implementation now follows
its existing canonical contract. A source commit supplies no live release,
selection, promotion, grant or operational acceptance.

## Verification

Private characterization on unchanged source `1cf8ff36841caf338a042e92875d69fa252d5465`
proved the original difference with five cases: timeout or empty first-server
response followed by a reachable second server; the 20-attempt legacy sample
ceiling; cooldown and next-assessment success; and original note recovery with
or without a committed provider effect. This earlier evidence is retained in
`offline-witness-contract-20261130.f0e_vlb6` and is not a passing claim for the
corrected behavior.

The new regression cases use the actual legacy function and normal JSON worker
with real governed request factories, scoped grants, promotions, private stores
and synthetic provider transport. They require one active attempt on both
paths after failure, identical note payload and classification, no repeated
probe inside the cadence, a successful next due assessment, the unchanged
20-peer sample, and original uncertain-note recovery without another probe or
note dispatch. The complete affected run passed **94 cases with no failures, errors or skips**:
the normal registered worker, legacy runtime, classifier and unchanged journal
loop-contract validation. The run used the pinned disposable dependency image,
UID1000, read-only source and no network or production mounts. Production and
test source hashes remained unchanged. All four existing migration generators
completed successfully and left all 42 generated/candidate files unchanged.
The verified JSON version and fingerprint are the unchanged values above.
Exact commands, logs, JUnit XML, source hashes and generator readbacks are retained
in `offline-witness-contract-20261130.f0e_vlb6/corrected/`.

All 19 operational acceptance claims remain false. This correction resolves
only the canonical witness-attempt discrepancy; provider-connected acceptance
and the separate remaining deployment and governance prerequisites remain.
