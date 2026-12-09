# Phase 1 — AOT financial-mail service identity boundary

**State:** source-only review; no production identity, grant, binding, deployment,
mail read, or provider change performed by this package.
**Objective:** Owner-approved read-only unattended AOT financial-mail access for
the one mailbox `lori@teamaot.com`, using current Jason and Microsoft Graph
identity, governance, and service/runtime facilities. Tracked in #3034.

## Read-only live preflight evidence (2026-12-09)

- Existing AOT Graph `microsoft_graph_mail/mail-read` client boundary is
  **validated**, including an already provisioned app service-principal ID.
  There is no need to create another Entra app or request new Graph consent
  for this narrowly scoped engineering design.
- Live identity-authority read-only query finds no
  `jason-financial-mail-intake` service subject. The existing Microsoft/Jason
  binding store has no active `jason-*` service binding and no record for the
  current Graph mail-read service principal; existing human bindings remain.
- `jason-autonomy-worker` has zero active mail observe grants. DO NOT add
  financial mail capabilities to that broader Ticket Core-related identity.
- Live Graph mailbox provider allows additional approved human mailboxes;
  an exact observe grant alone does NOT encode a mailbox target. Service
  access must be narrowed before any grant. Existing Microsoft Graph
  information release currently requires human requester evidence.
- Source merge #3035 is not yet on the live Runtime/MCP images, and the
  existing Phase 1 discovery worker caller/schedule is not operational.

## Source design (existing components only)

- Reuse `config/financial-document-discovery-v1.json` as the sole versioned
  data-defined Phase 1 scope, with one dedicated Jason subject, existing AOT
  mail-read Graph tenant/service principal, AOT client boundary, and one
  canonical approved mailbox. Default remains `enabled=false`.
- `JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH` references a protected,
  validated configuration file in the **existing** production runtime.
  Re-reading the policy on each request allows approved changes without
  introducing a settings server, new application, new database, or new job.
  Missing/malformed policy fails closed for unattended service access.
- The shared Graph connector checks authenticated requester type, exact
  principal, AOT organization/client, unique active Microsoft identity binding,
  existing global mailbox allowlist, configured exact mailbox, and policy
  enabled before ANY provider GET. Other service or agent identities cannot
  exploit the existing broad human mailbox allowlist.
- The shared Graph information authorization layer releases service data only
  when JKD-001 observe authority/context, exact permitted mailbox, active
  unique bound Microsoft service principal, and AOT client match. It does not
  grant directory reads, provider writes, Teams sends or QuickBooks access.
- Human read paths and their existing AOT/Entra controls are unchanged.
- This policy alone never creates an identity, grants authority, changes
  Graph consent, turns on a scheduler, or authorizes production deployment.
  Changing service mailbox scope requires its existing governed configuration
  approval; the config must be protected from unapproved edits.

## Native activation prerequisites (not performed)

1. Protected main merge and independent security/CI review of the service
   information-release and connector prefetch guard (this is a real trust
   boundary change).
2. Native Root-scoped deployment of the reviewed Runtime/MCP source using an
   immutable image manifest, fresh protected health/drift readback, exact
   image rollback and separately signed Owner production release.
3. Use existing governed identity administration to establish exactly one
   JKD-001 active **service** subject `jason-financial-mail-intake` and exactly
   one matching AOT Microsoft identity binding to the already validated
   `microsoft_graph_mail/mail-read` service principal; read back that binding.
   Do not use Owner's human identity or copy human mail credentials.
4. Only after the exact mailbox guard is observed live, use Jason's existing
   Owner-only grant administration for `observe` on:
   `communication.mail.message.search`,
   `communication.mail.message.read`,
   `communication.mail.attachment.search`,
   `communication.mail.attachment.hash.read`.
   Do not enable `execute`, share a general ticket-worker grant, add
   other Graph capabilities or change Entra consent.
5. Prove positive Lori mailbox read through that service identity and negative
   other-mailbox and wrong-tenant requests with ZERO provider calls before
   integrating the already approved discovery adapter with existing audit and
   scheduler. Preserve disabled-by-default policy until required evidence.
6. Continue #3034 complete-window, real AOT/personal/ambiguous examples,
   duplicate audit, QuickBooks/SharePoint/Ticket Core baseline and end readback.

**STOP:** Source tests are not live authority, and the Owner's authorization
for the single service identity/binding does not authorize a new production
release or unapproved read-grant expansion. No Phase 1 acceptance claim until
provider-backed end-to-end verification succeeds.

## Native scoped production-release candidate — December 9, 2026

The single existing Root coordinated-release controller supports a normal
code-only, non-standing-authority Runtime/MCP pair with no new environment,
mounts, service, database, or provider write. The two exact reviewed source
projections are `cf1d171d3b63941688b0d7a44713a5d9cf1ece54` (Runtime,
rollback `ecfdfae541dd0136342f2fd7b9ed1fba5ba22f88`) and
`7e8343cfe246419217a9e73b22030c6be1757538` (MCP, rollback
`15ac35c058d3a011e3d38d0bcb6ede62bd771018`). The privately staged
native manifest digest is
`62be7385ab75fa70a81fb154281dd2bb0492d128aba60aaf253c2406db162711`;
exact signed scope digest is
`996532f3ae9f337c98ce6944f65ad0656a64de4550f89410cd8ce75495600841`.
Both offline-built candidate images passed source-byte/permission verification
and isolated import tests. Native disposable coordinated rollback rehearsal
passed, including a deliberately interrupted second-component transition,
restoration of original disposable container IDs, and identical readback of
six protected production components, including PMv4 Ticket Core. Tests do
**not** establish provider acceptance or production eligibility.

**Integration coordination: #2541** — both that open PR and the separate
review-pointer PR #3040 modify `config/coordinated-scoped-release-review.json`
for different releases. The preexisting mail-folder offer remains native
eligible but unapproved. Do not displace that active reviewed release until
the Owner explicitly resolves the ordering and grants exact #3040 source-only
approval. The actual production release still requires fresh Root-owned
native staging, drift/rollback/health admission, and one-use signed Teams
Owner approval. Phase 1 remains disabled without a verified service identity,
account mappings, and accepted live daily discovery/report execution.
