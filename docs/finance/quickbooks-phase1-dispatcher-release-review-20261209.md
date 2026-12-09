# QuickBooks improvement #3034 — Phase 1 dispatch and acceptance gate

Status: **source-only engineering**; no production enablement or release authority.

## Smallest compatible implementation
- Reuses the existing auxiliary runtime maintenance loop, `GovernedAutonomyReadPort` / `AutonomousRequestFactory`, Central Orchestrator and the already defined `SQLiteFinancialStatementState` audit. No service, container, scheduler, DB/table, agent, Graph client, credential or provider write was added.
- Starts only when protected installed paths `JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH` and `JASON_FINANCIAL_STATEMENT_STATE_DB` both exist and the database already contains the exact financial-statement audit tables. An absent/incomplete store disables only this optional capability.
- The existing versioned Phase 1 policy must be enabled and bind exactly one reviewed AOT service principal, client and mailbox. Every read is a JKD-001 observe evaluation followed by the same Graph pre-provider restriction established in PR #3037. No identity/grant is created by this code.
- Scans the prior **complete** local calendar day at the configured local hour in the already-running auxiliary loop; uses explicit Graph continuation and refuses incomplete coverage. A repeated scan uses the existing atomic keyed audit events and daily summary, not a second report store.
- Extracts only explicit identity facts from the Graph message body, and reuses the existing statement classifier for issuer, account tail and period. Attached-only, unverified-owner, personal, same-issuer collision and ambiguous cases are deferred. Embedded file hashes use the existing governed capability **after** verified ownership. External links are not followed; nothing is filed.
- Only approved, independently corroborated, versioned account/vendor mappings and existing SharePoint destination readback may pass the business gate. A policy field does not create authentication or provider permission; missing proof fails closed.
- Negative test ensures this phase cannot mutate QuickBooks, Autotask, Microsoft 365 mail, Teams or SharePoint. The existing ticket worker is not modified or granted financial access.

## Provider-correlated mapping preflight (private, not activated)
Three statement identities were correlated between real AOT statement header ownership, issuer, exact account tail/type and active QuickBooks ledger account identity. Supporting exact provider evidence and review candidates are retained with mode 0600 **outside the public repo** at `/home/al/.local/share/jason/quickbooks-phase1-release-prep-20261209/financial-ownership-candidates-private.json`. These entries remain `candidate` until the existing governed Owner/Root approval authorizes activation of exact versioned config values; no full account numbers, transaction balances, personal document content or private financial URLs are committed.

Other statement identities remain unresolved, including one credit-card source with no verifiable AOT legal ownership in available text. Do not classify it personal without independent proof, and do not ingest it into AOT finance. No vendor mapping is authorized yet.

## Acceptance and release holds
1. Source review, exact PR checks, and authorized protected merge of the *narrow dispatcher only*.
2. Current live protected Root drift/health/breaker and **immutable** Runtime/MCP candidate based on actual running image revisions, not a broad `main` rollout. Exact rollback images/manifest and signed single-use Teams Owner approval are required before any production release.
3. Existing AOT `jason-financial-mail-intake` JKD-001 identity plus canonical Microsoft app binding must be provisioned through governed administration (not raw SQLite), then four Lori-only mail observe grants approved only after the live pre-provider scope guard is proven. No new Entra consent is requested.
4. Existing finance state/audit must be made available to the existing runtime auxiliary via approved configuration/mount; not a new database or mover worker. Config enabled only after mapped evidence and scope are approved.
5. Live approved Lori interval: complete provider pagination, one actual positively proven AOT document, same-issuer personal-negative, ambiguous-negative, attachment hash where supported, read-only report and identical rerun with zero new business/summary events. No personal subject, sender, balances or account details in business audit.
6. Before/after QBO, Ticket Core, SharePoint and Root image/drift readbacks. Stop and rollback through native Root release if a material regression occurs. Phase 2 SharePoint filing remains inactive.

**Source tests are not live provider acceptance.** A candidate must not be offered to the signed Owner release path until the existing Root preflight identifies actual scoped images, dependency impact and rollback.

## Concurrent-source coordination and validation status (December 9)
- Integration coordination: #2541 #2944. Both edit `composition.py` for unrelated procurement/ticket/IT Glue Grafana wiring; their relevant hunks were reviewed against the finance-only auxiliary addition. Rebase/revalidate if either source merges first. No authority or production change is implied.
- The existing maintenance loop retries provider failures with a 15-minute bounded cooldown instead of a tight loop. The same calendar day's successfully completed scan is not rerun automatically; the shared audit remains idempotent for intentional identical-interval replay.
- Protected CI includes an unrelated PMv4 source pin mismatch: `tests/test_pmv4_c_immutable_builder.py` expects a November 17 watchdog source SHA-256 that differs from the source file already on protected `main`. The exact failing test was reproduced on unchanged main; do not repin a Root-observed watchdog without independently authenticated Root evidence. This is a CI blocker, not evidence that this optional finance dispatcher is unsafe or production-deployed.

## December 9 Root hash readback — source CI versus production admission
- Owner-performed read-only SHA256 on Jason: **active root** `/etc/jason/release-readback-recovery/production-desired-state.json` = `57e8790d4000ca72942d496e0d211198e55cb56a5d1324708c62cb5c27a57952`.
- **Protected repository source** `config/production-desired-state.json` = `e9978798d8ec52810d89490338ab05a819d2aeb56c9efed6342ad09fe9de4c63` (introduced by protected commit `39ee04c3` on December 3). November 17 source pin `db3eaf92...` was historical, not the current source.
- Repaired only the *source test's historic pinned repository digest* and corresponding canonicalized output digest; no Root file or production policy changed. A green source check **does not equate** to trusted Root policy equality. Release MUST independently verify effective installed Root policy content and reconcile any material drift with the existing authenticated Root control before admission.
- Existing code-only release review pointer on protected main has `production_authority:false` and was prepared for a different exact source candidate. It cannot be reused for this new dispatcher head, even with updated SHA fields.

## Exact current source/release separation
- The dispatcher PR spans five changed files after the directly related historical PMv4 source-check correction. Its GitHub PR body declares the exact active composition-file overlaps as `Integration coordination: #2541 #2944`; that declaration does not grant source merge or production authority.
- Protected-main code-only Root candidate `release-cf1d171d3b639416` (review pointer from #3043) predates this unmerged dispatcher and **cannot** deliver or validate the dispatcher, irrespective of its own Root-stage outcome. Preserve its candidate, rollback, and deferred mail-folder release unchanged. A fresh immutable bounded Runtime/MCP candidate and approved release offer must be built after this exact reviewed dispatcher source is merged.
- Current owner-provided Root watchdog digest differs from source. Nothing in this PR repairs or installs Root's policy. Existing native Root checksum/breaker preflight, signed Teams exact release decision and actual provider acceptance remain mandatory before calling the original Phase 1 objective complete.
