# All 19 source-specific JSON candidates — evidence and open gates

## Section Goal
Show independently what is accepted, what is source-tested, and what remains unproven. This is NOT a production activation request.

## Canonical source reconciliation

| Legacy ID | Candidate version | Source-only validation | Full behavioral parity | Isolated live provider |
|---|---|---|---|---|
| backupiq_endpoint_backup | `1.3.0-migration.2` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| client_information_request | `1.0.0-migration.2` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| datto_edr_av | `1.3.0-migration.2` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| disk_bad_block_event_7 | `1.0.0-migration.2` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| dns_agent_diagnostic | `1.0.0-migration.2` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| drmm_recent_alert_reconciliation | `1.0.0-migration.1` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| gpt_insights_tech_assist | `0.2.1-migration.3` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| idle_log_off | `1.1.0-migration.2` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| jason_activity_log | `1.0.0-migration.3` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| low_disk_space | `1.1.0-migration.2` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| offline_ticket_context_augmentation | `0.1.0-migration.4` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| post_error_investigation | `1.0.0-migration.2` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| security_log_self_heal | `1.0.0-migration.2` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| unexpected_shutdown | `1.1.0-migration.2` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| unsupported_readonly_triage_note | `1.0.0-migration.1` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| unsupported_triage_human_review | `1.0.0-migration.1` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| vulscan_missing_patch | `1.1.0-migration.2` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| vulscan_multi_device_split | `1.0.0-migration.3` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |
| windows_time_source | `0.1.0-migration.1` | Schema, interpreter and exact legacy authority PASS | NOT ACCEPTED | NOT VERIFIED |

## Staged-registry reconciliation (2026-11-29)

The historical generation-zero boundary described in
`GOVERNED-PREPROD-PARITY-RECOVERY-20261119.md` was a correct observation
at that time, not a permanent prerequisite. The live governed registry
read now returns generation 21, 21 immutable draft versions (19 canonical
migration fingerprints plus two BackupIQ release-candidate drafts),
and no active or retired versions.

The preproduction boundary accepts a nonempty registry only when an
independently reviewed manifest contains an exact
`production_registry_baseline` object with integer `generation`, integer
`count`, and `drafts_sha256`. Compute that digest using
`tools.legacy_json_preprod_boundary.draft_registry_baseline` on the
fresh governed registry read, not on an inferred count or a fabricated
record. The digest covers the sorted identifier/version/fingerprint
triples; every canonical migration version must match the source ledger.
Every row must remain an unactivated shadow draft, and registry generation
must equal the draft count. Duplicate versions, missing canonical rows,
changed fingerprints, activation, retirement, missing readback, or an
unreviewed generation change fail closed. A subsequent reviewed draft-only
baseline can be recorded without changing this source code.

The independently observed baseline digest at this checkpoint is
`b571bb28dfefa5a3e9df67f6436a5ad214e77c749aa92672f6d17d95d15421c2`.
This observation is not an approval manifest, and the historical
manifest and report remain unchanged. In-memory reconciliation against
the observed registry matched all 19 source candidates while preserving
19/19 live-provider denials (`ADMIN_OWNER_SESSION_NOT_VERIFIED` and
`EXACT_PLAYBOOK_CASE_NOT_PRESENT`). No execution permission was created,
no provider was mutated, and no playbook was activated or retired.
The independent Owner, approved isolated target, exact-action receipt,
legacy-dispatch isolation and real readback gates remain mandatory.

## Unresolved per-source gates

### backupiq_endpoint_backup
Source: `docs/playbooks/Jason-BackupIQ-Datto-Endpoint-Backup.md`
Candidate: `docs/playbooks/json/migration/candidates/backupiq_endpoint_backup.v1.json`
Immutable candidate fingerprint: `18d2ab42682ac126e346b9d34adb758e1340e8b9f28edc647de348d435906562`
The following are **unresolved** and must not be counted as passing acceptance:
- OpenBao-backed verified backup_net customer-to-Autotask company binding and zero-asset customer proof not yet connected to JSON runtime
- Original provider asset, backup success and alert result parser normalization, existing agent components/site variable reads and linked job output not fully wired
- Durable one-reinstall job and 1-hour/10-day waiting state and reverse-recheck/readback continuation must be proven
- Exact one authorized reinstall and post-install new backup/current alert verification plus ticket note/provider readback not accepted in isolated preproduction
- Potential BackupIQ false-positive provider statuses and protected asset exceptions need independent synthetic/live acceptance

### client_information_request
Source: `docs/playbooks/Jason-Client-Information-Requests-Round1.md`
Candidate: `docs/playbooks/json/migration/candidates/client_information_request.v1.json`
Immutable candidate fingerprint: `a1848fe643728391707e1dc35096811cffcc7749d49738835ca0ae4d193430f5`
The following are **unresolved** and must not be counted as passing acceptance:
- Exact resumed originating playbook authority from persisted worker state not fully composed with JSON runtime
- Existing SQLiteClientQuestionLedger reservation, uncertain-send reconciliation, reply verifier and 10-day expiration not wired to JSON interpreter
- External notification provider write, independent new same-contact recipient history and note readback not accepted in isolated live preproduction
- Server-side immutable catalog body reconstruction and client profile/Owner promotion must be independently verified for source version and exact action
- One send per ticket/question/evidence fingerprint across crashes and duplicates needs full end-to-end acceptance

### datto_edr_av
Source: `implementation/autonomous_remediation/datto_edr_av_playbook.py`
Candidate: `docs/playbooks/json/migration/candidates/datto_edr_av.v1.json`
Immutable candidate fingerprint: `08cca798a22392ad71c94ce95a49ff988c735a30a6e9d13c982b9676c95d967c`
The following are **unresolved** and must not be counted as passing acceptance:
- Normal Python PlaybookRun persisted state and step-specific job identity not yet wired to canonical JSON interpreter
- Existing Python security threat classifier, clean-scan/detection/recurrence requirements need end-to-end JSON evidence normalization and approval integration
- Governed AV Force Update predefined command and recovery clean uninstall policy-gated branches are not executable by approved JSON capabilities
- 02:30 scheduled reboot/03:30 verification remain separately exact Owner-approved and MUST NOT be auto-dispatched
- Job reconciliation, protected source/JSON takeover, Autotask ticket notes and provider-connected preproduction acceptance not done

### disk_bad_block_event_7
Source: `docs/playbooks/Jason-Windows-Disk-Bad-Block-Event-ID-7.md`
Candidate: `docs/playbooks/json/migration/candidates/disk_bad_block_event_7.v1.json`
Immutable candidate fingerprint: `6bde35361a6732af1dd75e6ffe4ceef86f8a96ca91079a577a1edebb414ac427`
The following are **unresolved** and must not be counted as passing acceptance:
- Full original authored playbook includes alert resolution but original registry does NOT authorize endpoint.alert.resolve; exact-scope governed approval and source change needed
- Exact physical disk model/serial/HarddiskX mapping (Event 7) or POST firmware/WHEA/boot evidence requires independent controlled diagnostic job and source-scoped normalization
- Bounded provider component job status and useful StdOut readback, no duplicate execution, and available safe diagnostic capability must be independently validated
- Owner-promoted note/handoff and provider readback plus full outcome/restart tests pending
- Isolated provider-connected live preproduction acceptance pending

### dns_agent_diagnostic
Source: `docs/playbooks/Jason-DNSFilter-DNS-Agent-Diagnostic.md`
Candidate: `docs/playbooks/json/migration/candidates/dns_agent_diagnostic.v1.json`
Immutable candidate fingerprint: `a0f12074057afef7a1583a0f0f849ce88aef3980ec1bf96051df73d3b6b17a55`
The following are **unresolved** and must not be counted as passing acceptance:
- Dedicated diagnostic component stdout and both service states exact parser, native client-safe DNSFilter site/agent/policy posture integration incomplete
- Existing standing-approved diagnostic component UID is bound in persisted state but provider job execution/orchestrator/authorization must be independently validated
- Exact registered install/reinstall component versions, customer-scoped OpenBao keys, one uninstall/install cycle and no network changes need side-effect readback and explicit promotion
- Full post install/reinstall service-manager DNS health check, DRMM exact alert resolution and ticket readback not yet independently accepted
- Failure/retry/reboot denial, restart and cross-tenant scenario tests need isolated real provider preproduction
- Original legacy registry does not authorize endpoint.alert.resolve; healthy state cannot complete the original alert/ticket until separate exact-scope authorization and source amendment. The JSON healthy branch currently goes to Human Review.

### drmm_recent_alert_reconciliation
Source: `docs/playbooks/Jason-DRMM-Recent-Alert-Reconciliation.md`
Candidate: `docs/playbooks/json/migration/candidates/drmm_recent_alert_reconciliation.v1.json`
Immutable candidate fingerprint: `53753e4f1d69f243f614c52b82de44384626a06e16d3686b0762c99127507055`
The following are **unresolved** and must not be counted as passing acceptance:
- Single registered endpoint_security_threat_ctx verifier relies on existing Python verifier and trusted normalized facts from Datto provider; no JSON-bound governed verifier capability proven.
- The current JSON interpreter cannot provide durable 24-hour sweep scheduling, alert-item iteration, provider result-to-fact mapping or multi-alert fanout.
- After creating an internal resolution note the legacy worker immediately updates the ticket without independent note readback; broader new readback requirement must be defined and parity-tested before acceptance.
- The existing worker does not expose general exact-owner promotion as an explicit internal gate; the JSON candidate adds a conservative gate and requires existing Central Orchestrator enforcement.
- No actual isolated end-to-end shadow, provider write, nor unattended ticket completion acceptance has been performed.

### gpt_insights_tech_assist
Source: `docs/playbooks/Jason-GPT-Insights-Tech-Assist.md`
Candidate: `docs/playbooks/json/migration/candidates/gpt_insights_tech_assist.v1.json`
Immutable candidate fingerprint: `719adbf00155de21e63faff2caa2a0d41399ab2f5cc25b734fa3833b25b355cc`
Source evidence: `REGISTERED-GPT-INSIGHTS-SOURCE-20261129.md` and
`implementation/runtime_service/tests/test_json_gpt_insights_worker.py`.
The normal registered worker now binds source-label/Recurring eligibility, exact same-company CI/device reads, optional static network evidence, bounded related-ticket uncertainty, existing augmentation state and exact managed-note create/current/update/recovery. The source tests use the real request factory and actual worker/composition with synthetic provider transport.
The following are **unresolved** and must not be counted as passing acceptance:
- Exact reviewed executing-worker deployment and effective loaded selection/legacy hold, including the separately hosted Ticket Core
- Exact current JSON version, activation, finite Owner promotion and client-scoped provider grants
- Fresh provider-connected acceptance of creator-bound internal-note create/update, authoritative readback, cadence and restart/no-duplicate behavior

### idle_log_off
Source: `docs/playbooks/Jason-Windows-Idle-Log-Off-Compliance-Repair.md`
Candidate: `docs/playbooks/json/migration/candidates/idle_log_off.v1.json`
Immutable candidate fingerprint: `6520da707d310448b15de77d01b4fbc92e5fdaaf7c4156c83297737665884cf4`
The following are **unresolved** and must not be counted as passing acceptance:
- Source original registry does NOT authorize endpoint.alert.resolve, despite authored document; exact separate approved grant/source amendment needed
- Exact current client/site required idle duration, component version and variables must be bound through live governed site policy and Owner promotion
- Monitor provider output/UID/cadence and setter job/error response must be fully parsed into trusted JSON source facts
- One setter lifecycle, existing job polling, monitor normal 15-minute refresh and exact completion readback require end-to-end isolated acceptance
- No provider-connected preproduction or live confirmation of same client/role/CI and no production dispatcher selection tested

### jason_activity_log
Source: `docs/playbooks/Jason-Activity-Log.md`
Candidate: `docs/playbooks/json/migration/candidates/jason_activity_log.v1.json`
Immutable candidate fingerprint: `d8e812e5d15bc33613d62b6b44d9b91fe478ac5a871faa3e09c202a246467fa9`
The following are **unresolved** and must not be counted as passing acceptance:
- Source composition now connects the existing persisted Activity batch to the normal ticket worker, including held targets absent from queue discovery; exact document-bound ticket search and original-version recovery are implemented. Effective deployment and provider-connected acceptance remain open
- No exact owner-promoted provider write/readback acceptance of create/update through this candidate
- No independent continued/changed source-state and reboot recovery acceptance with real Autotask session

### low_disk_space
Source: `docs/playbooks/Jason-Windows-Low-Disk-Space.md`
Candidate: `docs/playbooks/json/migration/candidates/low_disk_space.v1.json`
Immutable candidate fingerprint: `8ddfe6f27137480d72b22e750ad9b1b8953e1cd73309b73a46ab12b632622959`
The following are **unresolved** and must not be counted as passing acceptance:
- Trusted read-only multi-command volume/large-file/VSS/physical disk evidence collection and parser fanout incomplete
- Exact 15-minute existing Autotask cleanup grace and DRMM alert scoping plus current volume policy threshold
- Only approved versioned Sysmon component after individual job plan and durable one-attempt lock
- Complete job status and output read, per-device monitor/current free-space evidence, ticket note and terminal readback
- Full restart/recheck, provider failure, protected role and live isolated preproduction acceptance

### offline_ticket_context_augmentation
Source: `docs/playbooks/Jason-Offline-Ticket-Context-Augmentation.md`
Candidate: `docs/playbooks/json/migration/candidates/offline_ticket_context_augmentation.v1.json`
Immutable candidate fingerprint: `7882908a375158f7111795aaf5cb45d7402bae0ef8eb1d7f1c108fc5844ab1dc`
Source evidence: `REGISTERED-OFFLINE-CONTEXT-SOURCE-20261129.md` and
`implementation/runtime_service/tests/test_json_offline_context_worker.py`.
The normal registered ticket worker now implements the existing ten-minute/source-version lifecycle, exact same-company CI and endpoint correlation, optional DEB evidence, bounded same-site refresh and one fixed-server read-only witness. Existing classification and technical-note rendering are shared with the legacy worker. The append-only internal-note intent binds a complete baseline, creator, visibility, body and independent exact-new-ID readback; uncertain intents recover without replay. These are source and synthetic-provider results, not operational acceptance.
The following are **unresolved** and must not be counted as passing acceptance:
- Exact reviewed executing-worker deployment and effective loaded selection/legacy hold, including the separately hosted Ticket Core
- Exact current JSON version, activation, finite Owner promotion and client-scoped read/write grants for a controlled target
- Fresh provider-connected acceptance of all required evidence and exact internal-note append/readback on that target
- Independent live cadence/material-change, legacy isolation and restart/no-duplicate acceptance; no acceptance bit is enabled by the source tests

### post_error_investigation
Source: `docs/playbooks/Jason-Windows-POST-Error-Investigation.md`
Candidate: `docs/playbooks/json/migration/candidates/post_error_investigation.v1.json`
Immutable candidate fingerprint: `6d93920c32e13583c40a74fee13d31d72dc7d2c7f3744a645836d390a0b2f9cc`
The following are **unresolved** and must not be counted as passing acceptance:
- Full original authored playbook includes alert resolution but original registry does NOT authorize endpoint.alert.resolve; exact-scope governed approval and source change needed
- Exact physical disk model/serial/HarddiskX mapping (Event 7) or POST firmware/WHEA/boot evidence requires independent controlled diagnostic job and source-scoped normalization
- Bounded provider component job status and useful StdOut readback, no duplicate execution, and available safe diagnostic capability must be independently validated
- Owner-promoted note/handoff and provider readback plus full outcome/restart tests pending
- Isolated provider-connected live preproduction acceptance pending

### security_log_self_heal
Source: `docs/playbooks/Security-Log-Self-Heal-Playbook.md`
Candidate: `docs/playbooks/json/migration/candidates/security_log_self_heal.v1.json`
Immutable candidate fingerprint: `76e458c394689a153fb43bfd3b911b341324528231344058e9811f5e1f7ca959`
The following are **unresolved** and must not be counted as passing acceptance:
- Security Log self-heal clears security audit history and requires exact authenticated Owner approval bound to production-sensitive component and current incident, not merely a generic standing-safe label
- Original registry does NOT authorize endpoint.alert.resolve or SOC/EDR alert cleanup; full authored side-effect cleanup and original-alert resolution cannot execute without separately governed source amendment
- Secure exact SOC correlation of all event-log-cleared side effects and original ticket closure must be implemented through existing governed provider readback
- Independent fresh Quick Test after one Security Log Self-Heal job requires separately persisted job identity and output, no speculative command replay
- No isolated real-provider preproduction approval, safe target or production Core coexistence acceptance has been verified

### unexpected_shutdown
Source: `docs/playbooks/Jason-Windows-Unexpected-Shutdown-Site-Correlation.md`
Candidate: `docs/playbooks/json/migration/candidates/unexpected_shutdown.v1.json`
Immutable candidate fingerprint: `c23b8ed6c8091e291704daa5ec18a2696715af6a89780f0030d8d6efd1f40e61`
The following are **unresolved** and must not be counted as passing acceptance:
- Bounded all-same-company site peer enumeration and exact ±15 minute grouping is not wired into the JSON runtime
- Read-only five-command per-device event/WHEA/physical disk/reliability/volume telemetry and parser fanout is not connected end-to-end
- All device health observations and protected host branch need independently reviewed current source fingerprints
- Durable 30-day recurrence and 15-minute site incident recheck not wired into existing JSON scheduler
- Approved exact note and ticket actions and provider readbacks not independently validated in live isolated preproduction

### unsupported_readonly_triage_note
Source: `docs/playbooks/Jason-Unsupported-ReadOnly-Triage-Note-Pilot.md`
Candidate: `docs/playbooks/json/migration/candidates/unsupported_readonly_triage_note.v1.json`
Immutable candidate fingerprint: `d0b54b17155b7126226242d462ccb8db3180654a244a5ce92ab8e1bb219f7ad7`
The following are **unresolved** and must not be counted as passing acceptance:
- Legacy gather_unsupported_triage classification and note rendering remain Python worker logic and have not yet been migrated as reusable registered capabilities.
- Existing interpreter has no durable next_due_at/throttled retry/recheck scheduler, so blocked step does not implement legacy waiting state.
- Trusted adapter must derive source-version, company identity, fingerprint ownership, note history and promotion from governed results; externally supplied facts are not authority.
- Current candidate covers note publication/update path only; no claim of complete legacy-vs-JSON behavioral parity or live shadow acceptance.

### unsupported_triage_human_review
Source: `docs/playbooks/Jason-Unsupported-Triage-Human-Review-Handoff-Pilot.md`
Candidate: `docs/playbooks/json/migration/candidates/unsupported_triage_human_review.v1.json`
Immutable candidate fingerprint: `5c8388351ff72d0cbe8e8bac7950c8b99f27bff310f61ff7ae7c2197ade2c662`
The following are **unresolved** and must not be counted as passing acceptance:
- Current interpreter does not persist or enforce the declared workflow state, retries, queue/status field allowlist or live readback.
- A trusted orchestrator must supply fresh facts after each capability call; synthetic facts alone do not prove provider integration.
- No live acceptance or behavioral parity against production ticket write has been performed.
- Source action arguments now match the legacy worker: payload.id/queueID/status; pre-read uses resource_id and page_size=2. Actual returned jasonVerification.verifiedFields remains an external trusted fact and has not been mapped from adapter output.

### vulscan_missing_patch
Source: `docs/playbooks/Jason-Windows-Update-VulScan-Missing-Patch.md`
Candidate: `docs/playbooks/json/migration/candidates/vulscan_missing_patch.v1.json`
Immutable candidate fingerprint: `a486a0561d85d6fa3b3af90f61512ea6b43d927d5f0670ba79fe2c1bcdb44022`
The following are **unresolved** and must not be counted as passing acceptance:
- The authored Windows Update repair and patch install require automation.component.execute, which original registry does NOT authorize; cannot make that JSON action executable without separately governed authority
- Exact KB supersedence and update install-error data parse, Patch Window policy and 10-day persisted state must be integrated with JSON interpreter
- Normal user session, safe reboot timing and protected servers require separately approved action and source
- Multi-device VulScan source must use existing ticket split primitive and verified child creation instead of direct JSON fanout
- Owner-promoted exact note/optional client notification/terminal ticket readback and real isolated preproduction acceptance remain incomplete

### vulscan_multi_device_split
Source: `docs/playbooks/Jason-VulScan-Multi-Device-Split.md`
Candidate: `docs/playbooks/json/migration/candidates/vulscan_multi_device_split.v1.json`
Immutable candidate fingerprint: `7a127da8623aa5bc4131e7527dfdccdb17a21c1f46a53cc22c7c4660402d507c`
The successor `1.0.0-migration.3` declares the actual governed source, CI,
endpoint, existing-child and verification reads and exact source claim.
The existing TicketSplitExecutor/SQLiteTicketSplitStore now own one immutable
source plan and durable pre-dispatch claims for all five modifying steps.
Independent same-client, exact CI/marker/payload child readback, internal-note
creator/visibility/body verification and source completion are required.
No uncertain effect may be re-dispatched. A generated child cannot be
recursively split. Existing synthetic provider fixtures prove the complete
two-node workflow and recovery after every individual committed or unproven
effect, without duplicate writes.

The following remain **unresolved**:
- The normal-worker source composition is implemented below. Independently
  reviewed deployment, actual client/site/picklist/creator selection, live
  legacy exclusion and child isolation remain unverified.
- Real isolated provider-connected acceptance for all modifying steps and
  restart/partial failure paths, using existing service identities and
  exact signed Owner approval.
- Production activation, full operational parity and legacy retirement.

### windows_time_source
Source: `docs/playbooks/Jason-Windows-Time-Source-Self-Heal.md`
Candidate: `docs/playbooks/json/migration/candidates/windows_time_source.v1.json`
Immutable candidate fingerprint: `b75a183d829f7cb98c4b53a8813919e47ece77698d4fd8d6a5a8ee98ea983b44`
The following are **unresolved** and must not be counted as passing acceptance:
- Full Windows Time Self-Heal definition includes governed diagnostic component, domain-member remediation, per-action Owner approvals, bounded jobs/retries, exact alert and ticket readback, and protected DC/security branches; these are not represented in read-only shadow JSON.
- The current isolated preproduction composition is synthetic and has not been deployed or tested with a real client-bound provider session.
- No source-to-runtime activation/cutover or coexistence acceptance is authorized.

## Isolated source acceptance (not provider-connected)

All 19 canonical source documents are staged only as **drafts** in the same existing JSON SQLite registry, under a separate temporary test directory. Zero active JSON versions, zero new action grants, zero production dispatcher wiring, zero provider mutations. The shared source gate tests source SHA mapping, canonical schema, interpreter decision defaults, exact mutation allowlists, immutable staging/restart and synthetic classifiers. Passing these tests is **not** equivalence to per-source complete positive/negative/retry/readback/approval acceptance.

## Production boundary

Before activation: independently verify source-specific trusted client/provider fact adapters and a real isolated preproduction target, approved exact user/Owner authority, durable per-step retry/recovery/no-replay, exact action/readback, audit and rollback, and no duplicate legacy execution paths. Protected PMv4 Ticket Core and Stage E remain untouched.

**Totals: 19 detailed candidates, 0 structural drafts, 0/19 full parity accepted, 0 production activations, 0 legacy retirements.**

## Client-bound governed action composition (source review, 2026-11-29)

The existing governed action gateway now accepts an optional exact client
binding. The isolated JSON mutation bridge requires that binding before
claiming or dispatching an intent. The existing authority request factory
carries the same client through the ordinary Central Orchestrator
permission and approval reservation path; a changed or missing client in
the constructed request denies before provider dispatch. Indeterminate
ticket-update recovery independently verifies the read request and returned
ticket company against that client before recording success. The legacy
organization-wide composition retains its existing behavior. These changes
do not add a grant, authorize an isolated target, or activate a JSON
playbook.

Isolated source evidence: 180 focused/shared runtime tests passed; the
all-19 matrix passed 578 tests, with 128 shared recovery and 35 governance
boundary tests, zero failures/errors/skips and 19/19 draft-reopen checks.
The source-only matrix performed zero live provider calls and does not
alter the recorded full-parity or live-acceptance counts. Full execution
and real isolated provider verification remain required.

## Shared governed diagnostic planning (2026-11-29)

The existing isolated JSON composition now has an explicit planning-only
mode for documents with remediation steps. Its reviewed read-capability
allowlist must exactly equal the declared diagnostic/verification set,
remain disjoint from modifying/document steps, and use a fingerprinted
immutable draft with no active version. Every read goes through the
existing client-bound request factory and Central Orchestrator. Dropped
client, capability or argument selectors deny before dispatch. Initial
ticket-search and endpoint-read selectors can now be derived from the
exact run target, without caller-supplied health or approval facts, and
may not change during observation or recovery.

All 19 canonical candidates are exercised through the same constructor
with their actual immutable source and independently catalogued read
scope: an exact first governed request is formed, a simulated denial
fails closed, and restarting the run does not replay that request. A
positive simulated DRMM reconciliation reaches the exact proposed action
under a synthetic version-bound promotion and then stops, with no
provider mutation. The prior strict read-only mode remains the default.
No provider-specific normalizer, action, authorization or full-parity
acceptance is inferred from these entry tests.

The existing fresh-evidence matrix repair from PR #2749 is integrated
with this source review so all required modules and the new mixed-plan
composition tests are run and receipt-bound together. No separate
execution service or additional source acceptance matrix is introduced.

## Shared internal-note execution composition (2026-11-29)

The existing GPT Insights and Jason Activity projection functions now
compose an exact one-note JSON intent through the existing client-bound
governed action gateway and shared durable mutation checkpoint. Source
tests cover both create and update for both families, exact promotion
denial, stale/cross-client/foreign note evidence, append-only Activity
updates, connector proof and independent provider readback, and
indeterminate outcome reconciliation without another dispatch.

This is synthetic source acceptance only: no live note write, new
promotion, production dispatcher connection, multi-note rollover
execution, active JSON version, or legacy retirement. Full behavior
parity and isolated service-identity provider acceptance remain 0/19.

## Declared verifier and terminal checkpoint binding (2026-11-29)

Three existing modifying compositions now persist the exact JSON
verification/terminal transition after authoritative readback: unsupported
Human Review handoff, GPT Insights single internal note and Jason Activity
single internal note. Handoff readback reuses the declared exact ticket
search (already present in the existing autonomous service's Observe
authority) rather than requesting a different capability. No new provider
account, privilege, secret or approval mechanism. The current real Autotask
requester read of controlled closed ticket 8870 verified the search response
shape: one record, requested maximum two, complete page, exact company 1158.
This does not constitute a live action or service-principal acceptance.
90 focused projection, checkpoint, source-graph and recovery tests pass.

## Existing authorized ticket-search contract (2026-11-29)

The offline-context successor `0.1.0-migration.3` declares the existing
legacy worker's exact Autotask ticket search (resource_id from the immutable
ticket identity, page_size=2). The existing worker has active organization-
scoped Observe grants for all five read capabilities, but the actual
IdentityAuthorityService requires an exact client_id match. Independently
read live authority state confirms zero matching XYZ (1158) client-bound
grants. The new candidate does not confer authority or weaken client binding;
client-scoped autonomous acceptance remains held to the existing approval
process. The shared evidence guard requires a unique same-company record
and complete consistent provider pagination; missing, ambiguous, foreign or
truncated evidence denies. The former immutable `0.1.0-migration.2` draft and
its historical read receipt are preserved. No hidden capability substitution,
new grant, provider credential or write authority. The successor has no
provider mutations and remains shadow-only; live autonomous acceptance and
full parity are still separate gates.

## Registry-driven read-only worker composition (2026-11-29)

The existing audited JSON registry is now a source-level runtime selector for
independently reviewed read-only scopes. The existing interpreter and governed
Observe port consume the active definition, with a version/fingerprint, exact
client, target and independent read-selector envelope. A lifecycle event must
account for the active row, its actor and activation timestamp. The interpreter
binds its checkpoint to that activation. Retirement, replacement or reactivation
cannot silently return a previous activation's terminal receipt. Revalidate
before and after each provider observation; discard a result if its activation
changed while the read was in flight. No registry setting creates authority.

The same in-process adapter was tested with the DRMM read-only and offline
ticket context families. The existing Windows Time maintenance worker accepts
an optional registered classifier for exact reviewed alert scopes, keeping the
same cadence, classification state and audit projection. Other alerts retain
their existing legacy path. Once an exact scope is selected for JSON, a denied,
retired or inconclusive version does not fall back to legacy. The source
composition remains unconfigured by default; no second scheduler, registry,
approval engine or provider connector is introduced.

110 focused tests and 658 full isolated matrix tests passed (198 shared
recovery, 35 governance, zero failures/errors/skips, 19/19 source and immutable
draft reopens). All source generators rerun without changing candidate
definitions. Isolated fixtures prove activation/version/review changes,
retirement, exact read scope, same-worker cadence, and equivalence of the
existing operational read-only Windows Time outcomes. No production activation,
provider credentials, provider mutation or live autonomous acceptance. The
independent approved-scope configuration, actual deployed composition, provider
test authority and full legacy acceptance remain open; this source seam does
not claim completion of the broader authored self-heal behavior.

## Configured registry selection in the existing Runtime composition (2026-11-29)

The existing Windows Time worker now constructs the shared registered JSON
classifier directly from RuntimeSettings when an independently governed
selection policy is configured. This closes the prior source-only injection
seam. JASON_REGISTERED_JSON_SHADOW_POLICY selects a Root-custodied 0444 JSON
policy; JASON_JSON_PLAYBOOK_DB is the existing registry location and
JASON_REGISTERED_JSON_SHADOW_STATE_DB selects private run checkpoint state.
Default absent policy preserves the existing worker. No new scheduler or
provider is created. The canonical policy contains schema_version=1.0,
organization_id=aot and bounded entries, each with playbook_id, version,
fingerprint, client_id, target_id, allowed_read_capabilities, enabled and
selector_context. Windows Time requires its independently verified site,
device UID and hostname. Policy entries are not authority grants.

Every configured selection reloads the policy, checks exact registry
activation and client/target/selector scope, and uses the existing Central
Orchestrator Observe port. Invalid, missing, duplicated, writable or symlinked
policy fails closed. A disabled selected entry never falls back to legacy;
a policy change during a read discards the classification. Remove or change
a scope only through the existing reviewed policy process; no such change
has been deployed or approved by these tests.

77 focused composition/selection tests and the complete 668-test isolated
matrix passed, with zero errors/failures/skips and 19/19 canonical draft
reopens. The actual worker constructor was exercised with synthetic governed
provider evidence; activation, exact test-client authority and real provider
acceptance remain unverified. No production configuration or provider
mutation performed.

## Exact legacy ticket exclusion for isolated provider acceptance (2026-11-29)

Use the existing independently reviewed, Root-custodied JSON selection policy
to exclude an exact ticket from the legacy worker before provider acceptance.
The entry's selector_context must contain target_type=ticket and
legacy_ticket_hold=true (both strings). The target and client IDs must be
canonical positive numeric IDs. Disabled entries still hold; conflicting
client declarations and invalid policies fail closed. A same-ticket company
mismatch does not permit legacy dispatch. Removing the reviewed hold is the
explicit release operation; disabling JSON is not a release.

The existing ticket worker, targeted wake, client-question reconciliation and
owner-notification drain honor the same hold. Held records and pending work
are preserved, and held wakes/outbox rows are excluded before bounded selection.
Unrelated eligible tickets retain their existing processing path. No scheduler,
registry, approval engine, provider connection or authority is added.

Before a real provider acceptance run, independently verify the exact target
and client, publish the reviewed policy through its authorized process, verify
the running worker has observed the hold, and read back quiescence of any
previously admitted work, provider jobs and pending wakes, questions and
notifications. A hold cannot cancel an already dispatched action or establish
that independent alert-sweep or other provider processing lanes are quiescent.
Verify those separately for the chosen test target. The hold is not an
authority grant, and its source tests do not prove live deployment, provider
acceptance, full legacy behavior parity or legacy retirement.

Verification: 25 dedicated ticket-hold tests passed, including the actual
existing worker composition and a hold published during discovery. The broader
runtime regression suite passed 246 tests. The complete isolated matrix passed
731 tests (239 shared recovery, 35 governance boundary), with zero failures,
errors or skips and 19/19 source and immutable draft reopens. Matrix receipt
SHA-256: 2c5eafc70d0fadc3b2ed05b07d02ed52cd4063de1f0f9714f31368691a3ace47.


## November 29 Activity worker integration evidence

The Activity successor `1.0.0-migration.3` now reaches the existing worker
cadence, including reviewed held targets absent from queue discovery. It uses
the existing exact ticket-search completeness contract and binds that original
selector in durable mutation/recovery evidence. The previous immutable
`migration.2` definition remains available for its original pending receipts.

The source validation run recorded **761 passed, zero failures/errors/skips**;
all 19 candidate source checks and all 19 interrupted draft reopen checks passed.
Shared recovery contributed 250 passing tests and the governance boundary 35.
The 19 new worker integration tests use the real autonomous request factory,
identity authority service, governed ports, private ledgers and actual worker
tick with a synthetic provider. The existing worker regression suite also passed.

Evidence directory:
`/srv/jason/archive/engineering-artifacts/json-activity-worker-20261129.x8b4ij6c`

Matrix receipt SHA-256:
`3024a70425b623afbb6d0743e6828561294d8257e883a73b3c4b4546f5a0d616`

The test result does not establish live provider acceptance, deployment,
activation, current client grants, exact Owner promotion or legacy retirement.
No live approval, grant, registry activation or production execution was
performed by these source tests.

## Registered VulScan split worker composition (source only, 2026-11-29)

The existing ticket worker can now select the immutable VulScan JSON candidate
through the same reviewed registry selection policy used by Activity. It invokes
the existing JSON splitter and TicketSplitExecutor on its existing cadence and
retains the existing ticket-split database. The shared selection guard checks the
exact policy entry and registry activation before and after governed reads and
actions. Exact JSON-version promotion and current client-bound authority remain
independent requirements. Default absence of configuration preserves legacy work.

Each reviewed split entry must declare the existing four diagnostic read
capabilities and these string-valued selector fields: target_type=ticket,
legacy_ticket_hold=true, source_ticket_number, site_uids, source_queue_ids,
allowed_assignees, jason_queue_id, new_status_id, in_progress_status_id,
complete_status_id, remote_support_billing_id, and jason_creator_id. The three
plural fields contain bounded JSON arrays. All identities and picklist values
require independent current evidence; these fields confer no authority.

The existing source-plan table now retains its canonical plan material and hash,
including the exact selection and activation binding. A prior completion receipt
cannot release children after a changed client, source, reviewed definition or
activation. Uncertain actions retain their original claims and cannot be
dispatched again.

One shared hold loader protects normal work, targeted wakes, client-question
reconciliation and the auxiliary owner-notification drain. Known children remain
held until the matching source-completion receipt is verified. For a child whose
create response was lost, the loader reuses the same declared child search and
exact same-client, CI, payload, lineage and complete-page verifier as the split
flow. Only an already-claimed child may be resolved; the sequential executor can
have at most one unknown child per source. Failed read authority, ambiguous
evidence, drift and historical hash-only plans fail closed. Auxiliary resolution
uses read-only access to the existing split store and cannot dispatch or amend it.

The local work phase/job check is only a local admission safeguard. Independent
live quiescence of already-dispatched provider jobs, approvals, other provider
lanes and pending communication remains mandatory before controlled activation.
The new integration tests use private stores, real authority/request factories
and governed ports with a synthetic provider. They exercise the actual worker,
restart and the wake/question/outbox exclusion paths. They provide no live
provider acceptance, production activation or legacy retirement. Full operational
acceptance remains 0/19.


Focused source verification passed **281 tests, zero failures/errors/skips** in
41.220 seconds, including 32 new VulScan worker and cross-lane integration cases,
existing Activity/split/recovery/worker tests, and migration source-map, ledger
and matrix regressions. The test environment used only private stores and a
synthetic provider; no full application build or production default store was used.
Evidence directory:
`/srv/jason/archive/engineering-artifacts/json-vulscan-worker-20261129.llb2yn6q`
JUnit receipt SHA-256:
`62b77ac94d399951010a879abd26c86f2fb17837c3887f5f9c4145a261965a1b`

The final review added denial for a claimed child absent from current provider
reads, since its create can still be in flight, and matched the registry's
read-only store custody checks. The changed worker/store rerun passed **50 tests,
zero failures/errors/skips** in 15.872 seconds, including the zero-match hold,
untrusted files, current WAL readback and historical schema preservation.
Final review receipt SHA-256 (`final-review.xml` in the same evidence directory):
`387534317ddc93660b983497dd5af24c998d1bbda5502fe9b623a73b72360daa`
