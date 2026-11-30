# Sealed Root operator entrypoint for existing native breaker revalidation

## Background

The installed Root maintenance anchor added five separately pinned files
beyond the historical `owner_objective_current_install.py` bootstrap set.
The historical CLI's exact bootstrap-closure check therefore correctly
denies that larger installation with
`NATIVE_OBJECTIVE_INSTALL_BOOTSTRAP_CLOSURE`. Never delete, reclassify,
or ignore the extra pinned anchor files to bypass this check.

## Design

Extend the **existing** `tools/owner_objective_manual_revalidation.py`
with a fixed command-line entrypoint. It is executable only from its
exact independently enrolled Root-owned path, in Python isolated mode, with
bytecode writes disabled. It requires the Root-owned maintenance anchor's
complete pinned file ledger and source-closure proof, and independently
attested protected Main required CI.

It calls the **already existing** `run_cli` operation, which enforces:
- Fresh Owner device sign-in using the installed pinned Microsoft verifier.
- Exact one-use action and scope typed by the authenticated Owner.
- A second full Root anchor/source attestation after sign-in.
- The native Root transition worker, durable immutable intent and result.
- Independent Root LKG, drift, native readback, preserved retry budget and
  verified breaker closeout; no source or provider writes by the launcher.

It adds no new generic Root command interpreter, approval authority, retry
permit, provider access, or release manager. The Root-owned source/anchor
pins must be installed together by a **separately authorized** governed
release; do not copy this code over an installed immutable file.

## Source and production boundaries

This draft is **source only**. Do not merge into protected Main until the
currently Owner-approved exact `ee281a81314f3f94eda1be4af48472766fb5d1b8`
breaker-revalidation scope
`fc6e6814f69a512bd2a2afcfd3ed02d581d09032489a1cae25f5f0f659bb6bb4`
has been consumed or explicitly superseded by a new exact Owner decision.
A Main merge changes the candidate and invalidates the existing scope.

The installation and any subsequent revalidation need separate evidence,
fresh preflights, independently reviewed Root source integrity and an
exact-action Owner approval as required by the original native governance.
No production activation is authorized by a source PR.
