# Missing accounting documents - standard Teams notice

**Status:** Source-only. Notification delivery is disabled until an approved,
verified activation of the existing Teams workflow and authorized mail read.

The existing daily financial statement scan can supply positively classified
SharePoint statements to `MissingAccountingDocumentNotice`. The approved
Microsoft Graph mailbox reader supplies separate, verified mail evidence.
The existing governed Teams communication service is the **only** sender.
Nothing here creates a new bot, scheduler, Graph consent, approval flow,
messaging queue, or QuickBooks write.

## What staff see

**Missing accounting documents**

Please provide the following statements for reconciliation:

- PNC Bank - Checking 5842 - November 2026
- Fulton Bank - Checking 7313 - November 2026

Please upload the PDFs to AOT Accounting SharePoint or reply with their
location. No action is needed for documents already on file.

AOT's approved mail folders are searched before preparing requests. If the
mail check cannot complete, **no notification is sent**; the run reports a
blocked mail check so staff are not asked for documents they may already have.
A filename or email subject alone does not prove a statement was received.

## Configuration and receipt controls

`config/communications/accounting-missing-documents-v1.json` holds the
account list, exact recipients and exact approved mailboxes. It is disabled
by default. Only accounts with verified institution and last-four identities
may be included. Other active QuickBooks credit cards must be mapped and
their issuer statement evidence positively identified before adding them.
The approved shared Teams event name is `accounting.missing_documents`;
`teams-workflow-policy-v1.json` remains disabled by default.

The existing independent 05:00 ET scanner accepts an optional notice consumer.
It uses that scan's verified results, targets the prior month, and does not
send if the SharePoint scan has errors. Approved mailbox searches and the
actual governed Teams sender must be supplied by the authorized runtime
composition. **There is no active production binding or unattended send.**

Requests are claimed in the existing append-only financial statement event
store **before** sending, separately per recipient and account/month. An
uncertain send is left claimed for manual verification rather than being
blindly resent. A new month's statement or newly missing document can
generate a new notice. Verification requires an exact Teams message readback
from the intended recipient and original bot conversation. Provider
acceptance alone is not human delivery.

## Before activation

1. Confirm the active finance source and the authorized Teams workflow
   policy, plus the exact scope of the existing Lori/Arnold mail reader.
2. Wire the approved mailbox search and existing governed Teams sender
   through the current runtime; do not add direct Graph/Teams credentials to
   the independent SharePoint component.
3. Verify actual issuer-account mappings for remaining credit cards, along
   with statement-cycle due dates; do not ask for a not-yet-issued statement.
4. Obtain the required exact production policy/release approval and verify
   a shadow run has **no** duplicate sends.
5. Send one bounded internal test, then read back the actual Teams message,
   recipient, and sender identity. Repeat without any additional message;
   verify that newly supplied statements suppress subsequent requests.
6. Preserve ticket processing, the independent statement scheduler, all
   current financial permissions, and the existing rollback.
