# Retained journal drain and Ticket Core local completion

Status: source implementation for independent review. Nothing in this unit installs trust, changes the production freeze, pauses a live journal, stops a container, publishes a policy, or grants operational authority. The separately typed production@2 scope must explicitly include this temporary global effect. Provider playbook acceptance remains outstanding.

## Exact shared interface

The domain host binds `evidence["journal_admission"] = inspect_before()` and includes `scope_effect(before)` in its retained scope. The Owner presentation explicitly states that all new governed requests pause, admitted work and original durable outcomes drain, and admission is restored before actual consumer readiness. Provider drain and the local completion fence each have a bounded 300-second wait. A crash can leave the owned pause retained for recovery; a timeout never authorizes a stop.

`RetainedJournalAdmission(scope_sha256, reference, before, require_original_claim)` is a Python host port, not an approval ingress. Its callback must verify the domain's original signed claim, independent boundary and held shared release lock before every effect.

- `arm_and_drain()` atomically installs or recovers only this scope's admission trigger, waits for zero reservations, and reconciles original pending outcomes without provider replay.
- `fence_ticket_core(container_id=..., owner_lock_inode=..., original_fence=None)` proves local completion for the exact running child before any Ticket Core stop. A same-cycle replacement requires the domain's exact retained startup intent and the original fence; a new cycle always performs a fresh ordinary fence.
- `continuously_blocked_since(original_fence)` proves that the original fence still belongs to this continuously paused cycle; the domain must separately prove its exact new container/start/configuration intent.
- `fenced_container_start(container_id=..., container_started_at=...)` reads a previously retained fence for exactly that container start.
- `resume()` restores only this scope's exact prior barrier state after all three actual producers are running and re-probed.
- `assert_restored()` supplies the read-only terminal proof.
- `close()` releases only the existing journal maintenance serialization lock. Keep the same adapter open through actual consumer readback.

The pure `before_material()` and private real-journal fixture in `tools/tests/test_owner_objective_journal_admission.py` supply the final test schema to other domain suites.

The existing `deploy_live_container.main(argv, lifecycle=...)` accepts a frozen Python-only `DeploymentLifecycle` with before-original-stop, after-candidate-start, before-rollback-stop and after-original-restore callbacks. These have no CLI equivalents. The normal single-consumer release resumes admission before configured health and then verifies the actual child. A retained group may own rollback and readiness to keep all writers paused until every replacement is prepared. In that mode the helper reports `DEPLOYMENT=STARTED_AWAITING_CALLER_READBACK`, never verified success, and cannot promote image aliases.

## Journal authority and recovery

The adapter reuses the existing canonical segmented journal and admission trigger names. SQLite compare-and-swap verifies the database inode, owner/mode, epoch and schema and permits only absent-to-this-scope or this-scope-to-absent transitions. The trigger contains a deterministic token bound to the exact scope, original claim and cycle. A delayed prior-cycle drop cannot remove a later rollback pause. A foreign or pre-existing maintenance pause is rejected; this action cannot borrow it or remove it during cleanup.

A Root-custodied atomic retained record binds the full original claim, immutable before state, cycle and phase history. Intent precedes each effect; a lost effect receipt is recovered by exact SQL readback. The existing journal maintenance lock prevents storage rotation while admitted executions retain their ordinary shared gate, avoiding a drain deadlock. Database contents are never restored or copied by this adapter. The finite SQL writer inherits that same existing lock and installs a Linux parent-death kill fence. Timeout handling kills and joins the writer; if the Root parent dies, a surviving writer still excludes a second transaction until it exits. This prevents a delayed SQL effect from racing recovery.

A successful release result includes exact admission-restoration proof before the original native claim can close. A verified result lost before canonical completion can close that same historical claim after expiry. An incomplete or changed effect is held or rolled back under its original claim; no replacement is reissued.

## Actual producer proof

The global barrier is meaningful only when every producer uses it. The adapter reuses the existing audit release's finite `ROLES`, `FILES` and `readonly_binds` projection from `audit_journal_container_release.py`.

Review binds Runtime, MCP and Ticket Core container IDs, images, starts and private configuration hashes. Each must select the canonical database and adopted profile, retain the exact Root-owned read-only factory modules and control/archive mounts, and have no overriding database-file mount. A bounded read-only probe checks the actual running Python producers' selected environment, the exact adopted source bytes, the segmented factory type, profile digest and canonical inode. It does not compose an application, migrate a schema or append an event.

The first arm requires the reviewed producer identities. Later exact replacements are validated by the domain's retained-claim callback while the shared adapter continues to enforce journal semantics. Every new container or restarted original is re-probed before admission resumes; the cache is keyed by ID, image, start and configuration. Stopped or temporarily absent fixed roles are permitted only after the transaction exists, allowing exact group recovery without inventing a running producer. All three must be running and successfully re-probed before the owned barrier is removed.

The two permitted journal module bundles have identical admission/reservation/outcome semantics. The deployed adopted bundle retains archive handles; the source successor closes those read-only handles explicitly. Unknown source bundles are denied. The Root adoption policy still supplies the exact installed hashes and custody.

## Local completion beyond provider outcomes

A completed provider event can remove its reservation before the ticket worker saves its local post-result projection. A previous `completed` heartbeat is therefore insufficient; it also precedes owner-attention/reflection work.

The fixed local fence requires all of the following:

1. The owned global barrier and zero reservations/pending outcomes.
2. A reviewed synchronous worker-loop fingerprint read from the actual container.
3. A retained unchanged exclusive child PID, start ticks, boot identity, container and owner-lock inode.
4. A new `failed` scan whose start is strictly later than both this cycle's confirmed barrier-arm time and this exact child's retained fencing intent.
5. A final recheck of the same child, actual loop source, owned barrier and zero reservations.

In the reviewed loop, only the initial holds/queue-read exception path records that failed scan and returns. The previous synchronous scan, its provider-result projection and preceding targeted work have therefore returned. The global barrier prevents subsequent provider admission. The host never writes a heartbeat. If the old loop is unknown, the child changes or no qualifying scan appears within the bound, the stop remains denied.

The existing exclusive-owner reader has a Python-only `require_healthy=False` option for this deliberate admission pause. It still proves the running child and kernel lock ownership. Its default healthy requirement and all terminal readiness checks remain unchanged.

## Startup failure and cold recovery

The Ticket Core host retains an exact clone or original-restart intent before starting a new process. The intent binds the original fence and signed claim. A stopped failed candidate may be removed only when its exact image, configuration, scope label and creation/start timestamps match that intent and the original cycle remains continuously blocked with zero reservations/outcomes. No stopped-container exemption survives an actual admission resume.

A running replacement still needs a new failed-scan fence. The optional original fence permits a new retained child only in the same continuously blocked cycle after the domain verifies its startup intent; an old child's heartbeat cannot satisfy the new intent. Ordinary arbitrary PID/start/boot drift remains denied. A first fence after a real resume uses the current child in a new cycle and does not borrow the predecessor proof.

An unexecuted resume intent with the exact cycle trigger still present can recover without starting a failed producer merely to resume admission. A committed drop with a lost receipt has no continuous-pause proof: recovery first records that exact resume and then installs a new cycle. Every later stop again requires a current local fence. Cold rollback can restart the exact retained original after a failed original start under the same bounded intent.

## Verified historical baseline

Read-only observation on 2026-11-29 verified the actual Ticket Core image:

`sha256:a949be281262b94da02c7438f7a2cd97521d83749a8e27f0c01768b3d0353185`.

It has no revision labels. Its `JASON_SOURCE_REVISION` is `13917410bb0ea1d5d37a314b3a3f131d416bf154`. The actual worker/store, Composite and maintenance-process source bytes match that protected Git source. The original-source reader accepts absent historical labels only when every present revision value agrees; installed files are compared with the preserved source.

The baseline also includes the separately adopted journal mounts. The release now preserves that exact existing projection instead of incorrectly rejecting it as an unrecognized mount delta.

Read-only probes of all three actual containers selected `orchestrator.segmented_journal.SegmentedOrchestrationEventStore` with the same canonical device/inode and profile digest. No live admission or container effect was performed.

Evidence is under `/srv/jason/archive/engineering-artifacts/ticket-core-governed-release-20261129.eymu9t0t`: `legacy-loop-observation.json`, `actual-adopted-journal-source.json`, `actual-producer-journal-observation.json`, `actual-baseline-validation.log`, and the exact test commands/logs/JUnit.

## Ordering and independent boundary

The new source cannot admit itself. The independently selected schema-3 closure must pin the complete `SOURCE_FILES` tuple in the adapter, including the existing owner-lock and audit projection helpers. Production@1 and maintenance authority retain their prior exclusions.

If Runtime/MCP need their source update through the existing production@1 coordinated release, that separately approved release must precede registration switching to production@2. Then the independently admitted exact registry-alignment profile must establish preserved canonical store parity before the Ticket Core policy-consumer image release. Registry alignment uses this drain and old-loop proof; it does not require the new worker readback module to be installed first.

External selection publication is a separate production profile and must prove all three actual consumers. The Runtime/MCP-only publisher retains its external-ticket denial. A final live playbook acceptance also requires the exact immutable version, finite promotion, exact client authority, reviewed selection/holds and provider-connected result/readback. Source tests do not establish that outcome.

## Tests

The focused private tests exercise the real journal reservation/terminal mechanism, original durable outcome reconciliation, scoped trigger ownership, retained SQL-effect crashes, foreign barrier and inode/epoch/schema drift, the actual initial-read failure heartbeat path, unchanged child identity, unknown source denial, producer configuration/factory drift, restarted-producer reprobe, exact deploy ordering, group deferral without false success, and original signed Root-claim recovery after approval expiry.

The test that holds a local post-provider projection unfinished proves that zero reservations cannot authorize a stop. It completes that original local write and runs the actual worker's blocked initial read before the fence can pass. Existing deploy, archive-handle and journal-executor regressions verify unchanged default behavior. A real private Linux subprocess test closes the parent's lock descriptor, proves the SQL child alone still blocks another owner, kills that parent, and proves the child cannot perform a later effect. Final counts and source revision are recorded in the archived command/JUnit manifest.
