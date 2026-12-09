# QuickBooks improvement #3034 — Phase 1 source review

Scope: source-only, read-only financial email discovery. **Disabled; not deployed.**

## Reuse and boundary
- Built on the existing #3031 Microsoft Graph governed mailbox search and continuation. Do not merge this branch as a substitute for separately reviewed #3031.
- Caller injects Jason's governed mail-search, exact-message-read and attachment-metadata capabilities. No standalone Graph client, credentials, polling service or scheduler.
- Uses the existing `SQLiteFinancialStatementState` audit-chain events, **not** a new database/table. `read_daily_business_discovery_report` projects verified business records and one minimal aggregate complete-window summary per scan from the existing audit chain. It does **not** record personal/ambiguous message IDs, sender, subject, balances, transactions or contents; no second report store. Duplicate reruns reuse stable source identity using an atomic source-key append in the existing audit transaction; overlapping runners cannot write the same keyed event twice. Privacy-suppressed and ambiguous documents never enter the audit record.
- Config values (mailboxes, account identities, subject keywords, file extensions, recognized document types, scan hour/size) remain data. Live mailbox authorization and finance account-ownership verification must be enforced independently of editable configuration.
- Existing QuickBooks reads, SharePoint organizer, Teams, and Ticket Core are untouched.
- The Owner's later single-repository decision was rechecked in #3034. Live delegated Microsoft Graph readback confirmed the AOT Accounting Documents SharePoint site, its `Documents` library, the preexisting `Invoices` root and `2026` child folder. Statements remain in the established `Bank Checking Accounts Register/Bank Statements - Organized` folder.
- Invoice records use independently verified vendor + explicit AOT billing entity + number + invoice issue date and require an independently confirmed canonical destination. They emit a metadata-only `canonical_invoice_handoff` pointing to the single approved SharePoint location and owner-approved `Vendor_YYYY-MM-DD_INV-InvoiceNumber.ext` naming convention; this Phase 1 component **does not file anything** or implement a parallel invoice registry.
- Statement records separately require verified issuer, account type, last four, legal owner and exact QBO ledger-account mapping. The two identity checks are intentionally distinct; vendor invoices do not require a bank-account last four.

## Proven gaps and activation holds
- Existing account labels with issuer/last-four are **not** verified AOT ownership, complete issuer/type/last-four/legal owner mappings, or QuickBooks ledger-ID corroboration. Real mappings need independent approved evidence; reject collisions and missing identity. A ledger account ID is not a payment-card/account number.
- Production's currently deployed Microsoft Graph mailbox capability remains **metadata-only**. This source adds a separate existing-connector governed, exact-file, bounded SHA-256 read using the same read-only Graph identity/permission, and only calls it **after** independent AOT business ownership verification. Source tests pass, but neither live provider hash access nor production activation has been proven; no attachment bytes are returned to the caller or persisted in reports. Arbitrary external links are never fetched. Invoice/statement document text extraction remains a separate bounded capability gap.
- The current live reader may return a bounded 50-message sample without proof of full coverage. Source #3031 adds continuation and explicit coverage reporting, but its operational rollout remains separately governed. Scans without an explicit complete result do not append financial audit records.
- Existing financial process scheduling/worker activation and any governed service-to-service mail-reader binding have not been proven. The optional source is **not** wired into an unattended production path.
- `config/financial-document-discovery-v1.json` is an **inactive review example**. Its 17:00 setting is not evidence of a scheduled job. No financial-account mapping is pre-approved.
- Test a real AOT document, same-issuer personal document and ambiguous document before production: only verified AOT must enter finance audit, second scan no duplicate; verify QuickBooks and Ticket Core health before/after.
- Roll out only through the existing exact Root/PMv4 release and provider permissions. No implicit production approval.

## Verified
Focused isolated tests cover the existing connector, financial organizer, QuickBooks read activation, business/personal collision, missing ownership proof, incomplete scan and duplicate audit behavior. Unit tests do not establish live daily discovery.

## Dependency reconciliation — 2026-12-09

- Shared mailbox search PR #3031 completed 9/9 protected checks, merged to protected `main` at `07ea12de6d4ced12260128a6d4c8fefd4d8b1205`, and was independently read back on `main`.
- Phase 1's dependent PR #3035 was then rebased cleanly onto that exact `main`. It contains only the reviewed Phase 1 source, configuration, test, audit and existing-reader hash capability changes. Local focused provider/finance/QuickBooks regression tests passed after the rebase.
- Live Jason's deployed mail registry still advertises only metadata-only attachment search and lacks continuation. This source is **not** a runtime deployment or provider-grant activation; governed deployment, exact authority and live acceptance remain separate.
- No new service, database, scheduler, account/vendor mapping approval, personal statement ingestion, SharePoint filing, QuickBooks mutation, or Ticket Core change is included.

## Concurrent financial-notice source reconciliation

GitHub #3029 is a separate, disabled missing-statements Teams notice draft. It edits
`FinancialStatementMaintenance.__init__` and `run_once` for optional notice
consumption. Phase 1 only adds an atomic keyed event method in the existing
`SQLiteFinancialStatementState` audit class, at a disjoint source hunk.
Both use the same pre-existing audit table with distinct event types; no new
scheduler, provider permission, Teams call, or statement-moving behavior is
introduced here. This file overlap is explicitly coordinated in PR #3035 as
`Integration coordination: #3029` and must be rechecked if either draft changes.
