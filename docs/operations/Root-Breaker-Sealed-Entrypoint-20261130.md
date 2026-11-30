# Sealed Root operator entrypoint for existing native breaker revalidation

## Current installed state (2026-11-30)

This document originally reviewed source **before** the governed Root anchor
installation. The sealed operator entrypoint is now present as a Root-owned
mode-0444 file at the reviewed installed source SHA256
`8f5b2485bd299e3d88108bf05c0a86762bd3d8990c20740b2b249cfb9f5d08ef`.
A separate independent read-only inventory comparison found **14/14** pinned
anchor modules Root-owned, mode 0444, matching the reviewed after-images.
The Owner approval listener is active. See the dated status in
`Governed-Root-Anchor-Rotation-20261130.md` and issue #2849, which records
verified repair scope `4f97cdb7e96d142a51058e2a66a8eceaf8e68026fe01582612c2418361fb281a`.

The historical breaker scope `fc6e6814...` appearing later in this document
is **superseded** and must never be reused. The latest separately inspected
breaker scope is
`76261f96d59a768c52420d788fbca003ac94a92cc3747a2ab142987c21008241`;
it remains **unexecuted and unapproved for a new transition**. Installed Root
code is not equivalent to breaker closeout or production manager activation.
No Root-owned file, service, breaker state or retry budget may be altered on
the strength of this source documentation.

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

**Historical review instruction, now superseded:** When this was originally
source-only, its Root operator entrypoint could not be installed before the
then-current exact `ee281a81314f3f94eda1be4af48472766fb5d1b8`
breaker-revalidation scope
`fc6e6814f69a512bd2a2afcfd3ed02d581d09032489a1cae25f5f0f659bb6bb4`
was consumed or superseded. That scope **was subsequently superseded**, and
the Root anchor installation was independently authorized and verified.
The live breaker remains open; the new exact scope and separate Owner action
are documented in the current-state addendum above. Do not recycle the old
scope, claim the breaker was closed, or merge a new source release without
checking its current protected Main and approval-bound arguments.

The installation and any subsequent revalidation need separate evidence,
fresh preflights, independently reviewed Root source integrity and an
exact-action Owner approval as required by the original native governance.
No production activation is authorized by a source PR.
