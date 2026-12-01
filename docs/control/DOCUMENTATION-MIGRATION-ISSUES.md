# Project Jason Documentation Migration Issues

**Status:** Active documentation reconciliation register  
**Owner:** Jason Architecture Authority  
**Purpose:** Preserve documentation conflicts, ambiguities, cleanup work, and their dispositions so consolidation does not silently discard institutional history or create competing authority.

## Rules

- Do not resolve an authority conflict by deleting the inconvenient document.
- Do not renumber governed identifiers without preserving history and rationale.
- Do not maintain two editable canonical copies.
- Do not treat a file as authoritative merely because it is under `docs/`.
- Record material reconciliation before retiring conflicting authority.

## Open issues

No unresolved Foundation document-authority conflict remains under the approved December 1 decisions. Record any newly evidenced conflicts here; do not silently discard their history.

## Resolved / controlled issues

### MIG-DOC-015 — Release-channel policy resolved; operational enforcement separately tracked

**State:** RESOLVED for documentation authority by the Owner's December 1 decision and [merged PR #2893](https://github.com/al-teamaot-com/jason/pull/2893) (`5cafcaf021a9f67729e300858e92218720d637e2`). **Live enforcement is separately deferred/unverified under existing [#2337](https://github.com/al-teamaot-com/jason/issues/2337) and [#2878](https://github.com/al-teamaot-com/jason/issues/2878)**; this is not a remaining documentary precedence conflict.

- **Governing channel decision:** JES-010 now requires authenticated signed **Microsoft Teams Owner approval for production releases**. Independently authenticated ChatGPT approvals remain authorized for other eligible actions, using the existing exact-action issuer; the Owner's eventual all-Teams goal is a phased transition, not immediate global exclusivity. Earlier November 29 universal-Teams wording in historical work items (including [#2637](https://github.com/al-teamaot-com/jason/issues/2637)) is superseded to this extent. Preserve historical receipts, original decision intent, tenant/client checks, all independently required approval classes, and deployed safeguards. See [#2337](https://github.com/al-teamaot-com/jason/issues/2337) for the shared per-workflow migration, not another governance system.
- **Historical December 1 runtime diagnostic (superseded for breaker state):** The then-observed release manifest has `mobile_release_approval_mode=owner_reviewed`, not a verified Teams-only enforcement mode. An earlier live MCP readback was `unknown` because the protected circuit breaker was **OPEN**, `reason=continuous_production_drift_detected`, `problem_kinds=[undeclared_running_container]`, opened 2026-12-01 14:51:56 UTC. Protected per-container drift evidence was unreadable under ordinary account permissions; a source allowlist comparison points to running `jason-pmv4-ticket-core` as a **candidate** discrepancy, not independently verified Root evidence. The Owner subsequently supplied Root drift `pass` (2026-12-01 15:38:13 UTC); independent MCP/Root projection verified breaker **CLOSED** with `root_verified_revalidate`, matching LKG. The earlier suspected offender was never confirmed as the root cause. Future Root drift or release convergence belongs to existing [#2878](https://github.com/al-teamaot-com/jason/issues/2878) and Ticket Core owners. Do not stop the container, edit Root inventory, bypass the breaker, or change OpenClaw access/network/gateway/authentication/deployment configuration under Foundation.
- **Historical-current documentation:** [CURRENT.md](CURRENT.md) preserves September 27 observations as historical and indexes current Foundation work. Read-only Root operating configuration had `production_freeze=false`; the temporary default freeze is already retired, distinct from the independent incident hold and per-release signed consent. Neither this document nor a GitHub merge supplies installed policy or recovery authority.
- **Separate operational acceptance (not a condition for documentary closure):** After an independently approved and exact scoped implementation using existing #2337/#2878 release mechanisms, demonstrate real signed Teams Owner approve and deny, wrong identity/tenant and modified-plan denial, expiration/replay prevention, actual Root admission/readback, rollback, live runtime `teams_required=true`, and no collateral regression. Record effective version, provider/host evidence and decision before marking operationally complete.

**Owner's Foundation scope clarification, December 1:** Complete constitutional, procedural, governance and configuration-first source policy without waiting for live Teams functionality. Retain the approved JES-010 Teams-only *production-release target* and independently authenticated ChatGPT option for eligible non-release decisions. Do not bypass any currently effective production gate; Teams UAT and release-channel activation are deferred to their own already open issues. Neither the source record nor this transfer is proof of operational enforcement.


### MIG-DOC-014 — Competing ten-article Canon in November Handbook versus J-002

**State:** Resolved by explicit Owner constitutional reconciliation decision on December 1, 2026; incorporated into authoritative J-002 v0.5 by protected PR #2886 merge `d46ba370431916f05b7089af41a375272c54a105`. Historical reason the earlier Canon was reintroduced remains undocumented.
**Workstream:** [Foundation Update #2885](https://github.com/al-teamaot-com/jason/issues/2885), [merged PR #2886](https://github.com/al-teamaot-com/jason/pull/2886). This entry retains conflicting evidence and records the Owner's explicit resolution; the governed J-002 amendment was verified on main after protected merge.

**Verified source lineage (not a substitute for approval):**

- [J-002 introduction](https://github.com/al-teamaot-com/jason/commit/0e670a4adcdecfc395f1e524687ef7daffab83dd): original July 30, 2026 approved *foundation draft*, then 15 articles. Subsequent [expanded constitutional text](https://github.com/al-teamaot-com/jason/commit/a3663c7b966b7bd98ace9dd4bc110d13d8341f24) and [Article XIX](https://github.com/al-teamaot-com/jason/commit/7a98f13014098f0b7ce26ebe7335b75b5e24a7d2) led to the 19-article J-002. The original version was **Approved foundation draft**, Draft 0.4; the operative version is now J-002 v0.5.
- [August 11 Article VII reconciliation](https://github.com/al-teamaot-com/jason/commit/2ab956bf17a986d7c261aa4a8c06a15483933671) and the [governance authority map](../governance/README.md) identify J-002's Article VII (Knowledge as an Asset) as canonical over a separate historical Platform Integrity article. This is evidence of the repository's intended J-002 authority, but does not directly adjudicate the later Handbook.
- The supplied **Jason V1.odt** Canon contains ten articles, starting with Human Governance and Deterministic Runtime. The **November 3, 2026 Project_Jason_Governance_Handbook_Updated.docx**, Part I, reproduces that same ten-article constitutional passage (verified by normalized passage comparison, ignoring dash typography and whitespace). The Handbook labels itself a governing consolidation and says named parts retain their original function and authority. Its Part II explicitly instructs that documentary conflicts be exposed and missing history not invented. Thus *where the ten-article wording came from is established*, but *why it was reintroduced* and *whether a specific Owner approval made it replace J-002* remain unproved.
- [September 26 certification review](../governance/CONSTITUTIONAL-CERTIFICATION-2026-09-26.md), [closeout commit](https://github.com/al-teamaot-com/jason/commit/487adceb904a27127dab99af1832ebb3b1544feb), and [issue #382](https://github.com/al-teamaot-com/jason/issues/382) explicitly certified the **19 J-002 articles** as of that historical baseline, not current December production.
- [ADR-014](../decisions/ADR-014-Outcome-Centered-Reasoning-and-Governed-Execution.md) was Owner-approved November 25 and [merged in PR #2732](https://github.com/al-teamaot-com/jason/pull/2732). It supports intent-based AI reasoning, cross-provider orchestration, and deterministic execution authority. It does not itself authorize constitutional supersession or new production policy.

**Historical material conflicts / compatibility:** The ten-article Canon narrowly frames Jason as a security-knowledge platform and states that generative AI shall not influence runtime decisions. J-002 frames a broader MSP service mission; ADR-014 explicitly supports AI reasoning at runtime while retaining deterministic identity, plan, client-boundary, approval and execution gates. This conflict was subsequently resolved by the explicit December 1 Owner decision below; historic uncertainty remains documented, not treated as a current competing constitutional command.

**Owner decision — December 1, 2026 (Foundation Update #1):** The Owner explicitly approved the proposed resolution in the active Foundation Update conversation, after review of source chronology and the GitHub draft. J-002 remains the single controlling **19-article Jason Constitution**. The ten-article text in the November 3 Handbook Part I is retained as a **historical Canon reproduction**, not a parallel operative Constitution and not an amendment or supersession of J-002. The Handbook's compatible Operating Agreement, Communication Agreement, PMv3/production safeguards, audit requirements, and other independently approved subordinate obligations remain in force until separately amended. The earlier Canon's blanket statement that generative AI must not influence runtime decisions is not adopted as a restriction on Jason's authorized AI reasoning and orchestration: independently enforced identity, permission, tenant/client scope, approval, safety, exact-plan and audit gates still control consequential execution, consistent with approved ADR-014. No provider or production authority is conferred.

**Amendment disposition:** Owner also approved the reviewed narrow J-002 Article I/II/VI mission clarification for constitutional adoption, and incorporated through protected GitHub PR #2886; J-002's article numbering, Article VII meaning, and remaining 16 articles are unchanged. This decision is not Owner approval to alter Teams workflows, remove a production freeze, deploy software, change a gateway, or modify OpenClaw access/configuration. Historical uncertainty about why the Handbook republished the older text remains preserved as provenance, not an unresolved precedence question.

**Verification boundary:** The December source review and protected CI check constitutional documentation only. A separate runtime/provider readback and separately approved release are required to claim operational implementation of broader Foundation Update objectives #2–#5.

### MIG-DOC-001 — Duplicate ADR-004 identifier

**State:** Resolved structurally.

Historical order established that Datto RMM Managed-Device Authority was accepted first as ADR-004. Teams proactive messaging was created later using the same identifier.

Resolution:

- Datto RMM Managed-Device Authority retains `ADR-004`;
- Teams proactive messaging is corrected to `ADR-007`;
- ADR-007 contains an explicit identifier-correction note stating that architectural meaning was not changed;
- ADR-005 and ADR-006 remain unchanged;
- all project ADRs are consolidated under `docs/decisions/`.

### MIG-DOC-002 — Architecture authority overlap

**State:** Controlled/resolved for migration.

J-100 through J-103 were moved into `docs/architecture/` and `docs/architecture/README.md` now defines their canonical subject ownership.

Earlier blueprint/catalog/core-services/deployment/foundation-build records remain as supporting foundational references and cannot silently override the Constitution, J-series architecture, approved ADRs, component specifications, or System Registry state.

### MIG-DOC-003 — Historical Platform Integrity “Article VII” conflict

**State:** Resolved through deliberate governance disposition on 2026-08-11.

The historical `ARTICLE_VII_PLATFORM_INTEGRITY.md` labeled itself an approved constitutional Article VII, while the authoritative `docs/foundation/J-002-Constitution.md` defines Article VII as **Knowledge as an Asset**.

Resolution:

- the current J-002 Constitution and its Article VII remain unchanged;
- the historical Platform Integrity record was preserved as `docs/archive/governance/ARTICLE_VII_PLATFORM_INTEGRITY-Historical.md` with its original text retained as institutional evidence;
- its former constitutional label is explicitly historical and has no current constitutional authority;
- durable platform-integrity and boundary-enforcement requirements were extracted into `docs/standards/J-405-Platform-Integrity-and-Boundary-Enforcement.md` beneath the Constitution;
- J-405 preserves central orchestration, approved platform-contract, secrets, policy-separation, provider-boundary, client-isolation, integrate-before-innovate, exception, and production-readiness requirements at the correct standards layer;
- the reconciliation does not renumber, amend, or create a second Article VII.

### MIG-DOC-004 — Duplicate roadmap roots

**State:** Resolved.

The active capability register is now `docs/roadmaps/Jason-Capability-Register.md`.

Machine-readable roadmap status is now `docs/roadmaps/Jason-Roadmap-Status.json`.

The older narrative `07-Roadmap/Jason-Roadmap.md` was preserved as `docs/archive/roadmaps/Jason-Roadmap-Historical.md` with explicit Historical/Superseded classification.

### MIG-DOC-005 — Operations and historical proof classification

**State:** Resolved/controlled — semantic classification completed.

Resolution:

- `docs/operations/README.md` now defines the authority and classification boundary for operational documentation;
- repeatable runbooks, checklists, deployment/recovery procedures, deployment records, and the generated System Registry human view remain under `docs/operations/` with explicit authority boundaries;
- `OPS-ITGLUE-DATTO-LIVE-CONVERGENCE-PROOF.md` remains in operations because its primary content is a reusable observe-only proof/runbook with prerequisites, bounded discovery, positive and negative cases, evidence handling, and success criteria despite its historical filename;
- `CAP-007-Live-Pilot-Proof-2026-08-11.md` moved to `docs/sessions/` because its primary purpose is preserving point-in-time pilot and Teams integration evidence;
- the CAP-007 move preserved the proof's date, evidence identifiers, hashes, conclusions, and governance limitation while correcting only the current repository path to its related Teams proof;
- future point-in-time host proofs, pilot evidence, and reconciliation records belong in `docs/sessions/`; reusable procedures remain in `docs/operations/`;
- no documentation-classification change alters the authority or factual meaning of historical evidence.

### MIG-DOC-006 — Legacy CURRENT checkpoint

**State:** Resolved structurally.

`docs/control/CURRENT.md` is the only canonical current resume point.

The former session checkpoint is preserved as:

`docs/sessions/Legacy-CURRENT-2026-08-11.md`

It is historical context, not current runtime authority.

### MIG-DOC-007 — Inbound-reference and plain-text path audit

**State:** Resolved — current-use path audit is enforced and green.

All historical numbered human-documentation roots and the former top-level engineering `architecture/` tree are physically retired. The documentation validator now audits current-use text under `tools/`, `.github/workflows/`, and `docs/operations/` for retired path roots in addition to strict MkDocs link/navigation validation.

Resolution:

- stale operator/tool defaults were moved to the current `docs/operations/` and `docs/control/` paths;
- operational evidence references were moved to current `docs/sessions/` paths;
- CAP-007, Microsoft, OpenBao, Autotask, readiness, CatchMeUp, and System Registry runbook references were corrected;
- obsolete documentation-assembly instruction in the INF-001 checklist was replaced by direct documentation-control validation and strict build from `docs/`;
- strict MkDocs and the strengthened documentation-control validator passed after the cleanup;
- the one intentional legacy-path translation in `tools/system_registry_docs.py` remains narrowly allowed because append-only lifecycle events preserve immutable historical `08-Session-Records/...` evidence references and the generator maps those references to current `docs/sessions/...` locations without rewriting event history;
- the validator allows only that exact file/prefix compatibility case rather than excluding the file from current-use auditing;
- historical path text outside current-use operational/tooling scope may remain where it accurately documents former repository state.

### MIG-DOC-008 — Documentation tooling transition

**State:** Resolved structurally.

- all governed human-facing documentation roots are now under `docs/`;
- MkDocs uses `docs_dir: docs` directly;
- `tools/assemble_docs.py` has been retired;
- documentation CI validates the control plane and builds directly from `docs/`;
- the validator rejects recreation of retired numbered documentation roots and the former top-level engineering `architecture/` tree;
- `tools/documentation_readiness.py` uses `docs/milestones/`.

### MIG-DOC-009 — Implementation-local documentation index

**State:** Resolved/controlled.

Implementation-local README files may remain beside code, connectors, deployment packages, and schemas when adjacency is useful, but they are supporting implementation documentation rather than hidden governance or architecture authority.

Resolution:

- `docs/control/IMPLEMENTATION-DOCUMENTATION-INDEX.md` is the single discovery/control index for package-adjacent README files;
- the index names the governed human-facing owner or related records for each implementation-local document;
- `docs/index.md`, MkDocs navigation, the Documentation Register, and the documentation authoring guide expose the index;
- `tools/validate_documentation_control.py` inventories every `README.md` beneath `implementation/` and `infrastructure/` and fails if its repository-relative path is missing from the index;
- index presence proves discoverability only and does not grant governance, architecture, security, or current-state authority to a README.

Future implementation README additions must update the index in the same governed change.

### MIG-DOC-010 — Historical documentation-layout ADR conflict

**State:** Resolved through explicit supersession.

ADR-002 required the numbered top-level documentation hierarchy to remain canonical. Operational continuity evidence later demonstrated that repository fragmentation itself created reconstruction risk.

ADR-008 — Documentation Control Plane Consolidation — explicitly supersedes ADR-002 while retaining ADR-002's durable invariants:

- one authoritative source per material fact;
- no duplicate editable canonical copies;
- generated outputs remain disposable;
- documentation tools remain replaceable;
- institutional memory must be preserved during migration.

### MIG-DOC-011 — Separate top-level engineering architecture tree

**State:** Resolved structurally and by authority classification.

The historical repository-root `architecture/` tree contained JIS engineering guidance, provider engineering references, detailed capability/execution-policy/resolution design, and an engineering `ADR-000x` namespace.

Resolution:

- the complete engineering tree moved to `docs/engineering/`;
- `docs/engineering/README.md` defines it as detailed implementation-engineering architecture subordinate to the Constitution, project ADRs, and canonical J-series platform architecture;
- the historical engineering `ADR-000x` namespace is explicitly distinct from project ADRs under `docs/decisions/`;
- the old top-level `architecture/` tree is retired and CI rejects its re-creation.

### MIG-DOC-012 — Root governed TODO/backlog

**State:** Resolved structurally.

The repository-root `TODO.md` contained governed future work and therefore belonged in the documentation control plane rather than at repository root.

Resolution:

- moved to `docs/roadmaps/Project-Jason-TODO-and-Future-Ideas.md`;
- root `TODO.md` retired;
- documentation CI rejects re-creation of root `TODO.md`;
- MkDocs/navigation exposes the governed backlog from the roadmap section.

### MIG-DOC-013 — Conventional root README/CONTRIBUTING/SECURITY boundary

**State:** Controlled.

`README.md`, `CONTRIBUTING.md`, and `SECURITY.md` remain at repository root because they are conventional repository entry/control files used by GitHub and contributors.

They are not parallel durable documentation authorities:

- README directs readers to `docs/index.md`;
- CONTRIBUTING requires the governed documentation process and `HOW-TO-DOCUMENT-JASON.md`;
- SECURITY handles reporting/security invariants while directing durable architecture/current-state questions to governed documentation and System Registry evidence.
