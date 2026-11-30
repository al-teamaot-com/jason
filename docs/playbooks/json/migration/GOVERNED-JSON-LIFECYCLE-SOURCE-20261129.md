# Governed JSON lifecycle and finite promotion — source proposal

Date: 2026-11-29

Status: source implementation and isolated verification; no operational acceptance, deployment or activation is established by this document. The all-19 migration acceptance ledger remains authoritative and unchanged.

## Problem and resulting behavior

The existing JSON activate/retire MCP functions wrote the registry after Owner authentication, without the original signed Teams plan. The legacy promotion helper accepted an Owner name and created indefinite permission. Neither route supplied an atomic signed-plan receipt for interrupted JSON administrative operations.

The existing generic governed-capability ingress now requests `playbook.json.manage`. The registered local provider handles activation, retirement, finite version-wide promotion and exact revocation. The existing activate/retire wrappers request that same workflow. The former direct promotion helper and CLI reject before opening a store. Validation, staging and read-only registry inspection retain their existing roles.

No new approval engine, scheduler, identity, provider account or data store is introduced. Absent or disabled independently installed Root policy leaves the new management route unregistered. Source configuration alone grants no authority.

## Exact approval and execution

The authenticated canonical Owner may request an operation; only the existing original signed Teams decision can authorize its execution. The shared verifier rechecks the retained request, original signed transport identity and decision, exact parent/child plan bindings, current Owner/requester authority, policy and consumed concrete execution plan.

New activation and promotion bind the immutable document fingerprint, current target capability contracts, exact lifecycle before-state and independently published Root selections. A combined request promotes first and activates second through one existing bounded plan and one signed decision. Each step retains its own consumed concrete claim and receipt. Removal can proceed after selections or target capability eligibility are withdrawn.

Promotion applies to the exact version's listed write capabilities until the absolute approved expiry. It is version-wide standing permission. Independently governed Root selection and client authority separately constrain actual execution. The card states that distinction. Neither promotion nor activation marks a playbook accepted or grants a provider capability.

The generic card issuer retains every serialized parameter in ordered chunks of at most 600 parameter characters, with explicit step/part labels. The aggregate limit remains at most 32 detail facts and 19,200 UTF-8 parameter bytes. Overflow is rejected before retention, enrollment or delivery. Signing, eligibility and one-use card proof are unchanged. The real existing Teams renderer is tested to preserve the complete bound material.

## Persistence and interruption recovery

Lifecycle changes and their signed context share the existing JSON registry transaction. Finite promotion/revocation and their context share the existing autonomy approval transaction. Exact before-state comparison and unique execution receipts prevent altered or repeated writes.

Promotion holds the registry writer lock while rechecking lifecycle, applying the promotion-store compare-and-set and reading the result, always in registry-to-promotion order. This prevents a concurrent registry change from granting permission against stale reviewed state.

A consumed action with a committed atomic domain receipt can be reconciled through the existing read-only continuation path after interruption or expiry. A separately completed original execution-ledger receipt is also existing authoritative completion evidence. Recovery never redispatches, renews expiry or fabricates a missing effect. A consumed action without either exact receipt remains unresolved. Current policy or domain-state drift can intentionally prevent historical closure.

The composition recovery map covers both finite authority-grant and JSON administrative operations, while preserving native and other existing readback ports.

MCP synchronous calls execute on SDK worker threads. The JSON administration stores and existing shared pending-approval repository use operation-bound connections to their existing concrete stores; each connection is created and closed by the thread using it. Nested registry guards retain the same locked connection. Actual SDK-thread issuance, Runtime-thread execution, a later recovery thread and competing signed decisions are covered by focused tests.

## Installation and live readiness boundaries

The fixed administrative policy is `/etc/jason-owner-release/coordinated-readback/json-playbook-admin-actions.json`. The example is disabled. Activation of this policy, shared route and two exact administrative capability grants requires a separately admitted Root action; these files are not self-installed by the application.

The fixed selection policy is `/etc/jason-owner-release/coordinated-readback/registered-json-selection-policy.json`. Explicit worker configuration is preserved. In the absence of an explicit setting, the fixed file becomes the default only when present. An enrolled administration path rejects a conflicting worker path. Publication of a disabled held selection is a separately governed, grant-free step and can precede administrative enrollment.

Actual Runtime/MCP process health reports the loaded selection path and semantic selection digest independently of administration enrollment. It also reports the loaded administrative policy, registered contracts and shared approval policy. Reading a file from a new helper process is insufficient proof that the live consumers loaded it.

An independently admitted immutable anchor generation is a separate trust boundary. Existing maintenance enrollment does not authorize expanding the anchor, adding administrative grants, publishing selection policy or activating JSON versions. The source changes do not perform those actions.

## Required remaining operational verification

Protected source integration and required hosted checks, exact release approval/deployment, independently admitted administrative controls, approved test scope, selected immutable version, finite client authority, original signed promotion/activation and governed selection enablement must all precede actual provider acceptance. Provider effects, readback, drift/interruption recovery, cleanup and legacy exclusion must then be verified for each playbook. Deployment or a passing isolated test does not satisfy that outcome.

The separately prepared Activity acceptance proposal remains bound to its exact candidate and test scope. No production endpoint is substituted for an approved isolated target. The JSON migration's accepted-for-execution flags remain unchanged.
