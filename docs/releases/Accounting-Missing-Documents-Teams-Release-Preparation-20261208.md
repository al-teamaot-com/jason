# Missing Accounting Documents — exact release preparation

**Release status:** SOURCE REVIEW ONLY — **NOT production eligible or approved**.

## Objective and boundaries

Use the existing daily financial statement scan and existing governed
mail/Teams capabilities to ask Lori, Arnold, and Al for only the bank,
card, and line-of-credit statements still needed for reconciliation.
Keep messages short and business-focused. No QuickBooks writes, file
deletes, new scheduler, Teams bot, Microsoft authorization grant, or
changes to unrelated runtime services.

This is NOT a standalone production release. It is one candidate
addition to a currently deployed and authorized finance scanner.
The current source only provides the optional notice hook: the
independent finance process does not yet construct the approved mailbox
reader, resolve staff identities, or bind the canonical Teams sender.
Do not mistake passing fake-provider tests for an operational path.

## Controlled scope

- `config/communications/accounting-missing-documents-v1.json`:
  seven bank/LOC/Amex identities, named recipients and approved mailbox
  names; **enabled: false**. Other card issuers are not yet mapped.
- `config/communications/teams-workflow-policy-v1.json`:
  one informational `accounting.missing_documents` event;
  the shared policy remains **enabled: false**.
- Reuse `financial_statement_maintenance.py` and its composition:
  optional hook after an error-free scan, previous-month scope, verified
  statement identities, no separate scan or timer.
- `accounting_missing_documents.py`:
  bounded list, SharePoint/mail evidence, plain-language notice,
  existing audit database per recipient/month idempotent claim,
  service-injected sender and exact-message readback verifier.
- Focused tests and operating instructions.

The event does not grant sending/approval authority. Sending must
remain governed by the existing canonical audience/identity, active
Microsoft binding, provider transport, and audit. A human-signed Owner
approval for the exact production action remains separately required.

## Evidence and release gates

At source review, the local suite exercised the accounting notice,
statement classifier and scheduler, existing Teams communication,
existing mailbox reader, and read-only reconciliation (119 tests
passed). Protected CI must pass on the FINAL source SHA after any
changes. Reviews include current-main reconciliation and active
overlaps #3012 (classifier) and #2541 (Teams policy).

**Before promotion, do not omit any of these independent facts:**

1. The final exact source SHA must be reachable from protected
   `main`, with all required CI jobs green; an unmerged PR SHA is NOT
   a production target.
2. Independently verify current production source, deployed finance
   component/image, Root policy, release breaker, exact client/site,
   provider credentials, release lane lock, and known-good rollback.
3. An incomplete or failed approved mailbox search must block the
   missing-document request. An uncertain Teams send remains claimed
   for manual readback rather than risking repeat requests.
4. Verify the already-approved finance SharePoint scanner is
   operational and its provider readback is complete. If not, do NOT
   install a second scheduler as a shortcut.
5. Wire the notice callback inside the authorized existing runtime to
   the approved Exchange mailbox reader and canonical governed Teams
   service. This source packet deliberately does NOT add credentials
   or transport code to the independent finance component.
6. Verify exact mailbox grants for Lori and Arnold through the SERVICE
   identity, not merely the interactive ChatGPT user. Positively
   identify statement PDFs by issuer, account ending, and statement
   period. A subject-line match alone is not proof.
7. Confirm registered recipients have active Microsoft Teams bindings
   and exact route/authority for internal financial notices. Do not
   assume a Group Chat created by the interactive admin is the
   canonical channel.
8. Confirm all active bank/credit-card/LOC account mappings and
   statement closing cycles. Do not request statements not yet due.
9. Run shadow/no-send first. Compare sources and list exact missing
   items; identify every recipient and rendered text before promotion.
10. Obtain ONE authenticated signed Teams Owner decision for the
   resulting exact, bounded SHA, manifest, activation, rollback and
   permitted verification. No self-approval or chat-only substitute.
11. Activate only the approved scope through native locked release
    controls, preserving Ticket Core, PMv4 and live accounting
    processing. Verify actual Teams sender and recipient readback,
    exactly one request per account/month/recipient, zero second-run
    duplicates, suppression of newly supplied statements, and the
    exact running image/source. Fail closed or use verified rollback.

## Baseline and rollback

As observed on 2026-12-08: the Jason release status reported
production_lkg_sha `d1b8c196dadd4b672ec8ba47075f27bb61c98d63`
and release approvals `signed_teams_owner_only`. The host
`/opt/jason/current` symlink resolved to that same source revision.
These observations are NOT sufficient proof of actual running
container identity, health, or release eligibility. Re-read them under
the native release lock at the time of promotion.

For a **first disabled** notice release, rollback consists of
returning to the verified prior immutable runtime/image and original
Root/Teams/finance policy bytes. If a later separately approved notice
activation fails, restore only the notice config and running
component(s) permitted in that exact release, while preserving the
financial audit/dedup claims and delivered Teams messages. Never
delete claims to force resend, reverse accounting data, delete a
statement, change unrelated services, or broaden permissions.

## Release disposition

No production release ID, active signed approval, exact protected-main
candidate SHA, exact installed image, or verified live Teams message is
established by this source-only packet. Keep the PR in draft until its
real runtime integration, current-main and protected CI, signed-Teams
approval and live acceptance requirements can be met.
