# Exact external Ticket Core JSON selection publication

Date: 2026-11-29
Status: source implementation and isolated verification; no production publication or operational acceptance.

## Purpose and authority

The fixed Runtime/MCP maintenance publisher denies external Ticket Core hosting. This separate domain supplies the reviewed three-consumer production operation after canonical registry alignment and the independently admitted production@2 boundary are present. It reuses the existing native issuer, Root objective store, signed original claim, host release lock, admission journal, normal worker, policy parser and registered ticket factory.

The exact action is `PUBLISH-EXACT-EXTERNAL-TICKET-JSON-SELECTION`, schema `external-ticket-json-selection-v1`, component `coordinated-release`, capability `release.production.native.promote@2.0.0`. No new approval engine, scheduler, provider identity, grant or autonomous dispatch path is introduced. The unchanged two-consumer publisher still rejects external hosting.

`tools/owner_objective_external_json_policy.py` exposes `admission`, `profile`, `review_publication`, `exact_before_scope` and `dispatch_publication_handoff` to the existing Root routing. Preparation retains the exact selection bytes and semantic before/after proof. The native action binds `selection_policy_sha256` as well as the complete scope digest. Same-source configuration publication is distinct from a Ticket Core image release.

## Fixed consumers and stores

The domain observes and restarts the same existing `jason-runtime`, `jason-mcp-pilot` and `jason-pmv4-ticket-core` containers. It preserves their container IDs, images, configuration hashes, source revisions, mounts, native Owner policy and active release freeze. Runtime and Ticket Core must be configured for external hosting. Ticket Core must have its existing worker enabled.

All three actual consumer images execute the installed shared parser/validator against the mounted canonical registry, promotion and work databases. The validator opens existing SQLite stores read-only; it does not initialize or migrate them, build an application, dispatch a provider read, or manufacture authority. Each consumer must return identical immutable registry identities, policy semantics, current finite promotions and original-claim observations.

MCP's existing image does not declare a Docker health check. Its readiness uses the one shared fixed `127.0.0.1:8000/healthz` validator and compares the actual container ID, image, canonical configuration, running state, PID and start time before and after the exact-ID probe. Runtime and Ticket Core continue to require Docker health `healthy`. This readiness check is separate from, and does not replace, the complete admin-policy and worker readback below; no health check or configuration is added.

Runtime and MCP report registry/promotion paths captured from their actual composed settings and instances. The existing Ticket Core publisher adds the actual sorted static and dynamic hold mapping to its existing readback. Host verification retains the existing exclusive child PID/start/boot/lock proof, checks fresh Docker start identities for all three consumers, then checks the actual loaded policy digest, binding catalogue, selection count and hold mapping. Namespace PID 1 alone is not treated as evidence of a failed restart.

The finite child readback bound is 262144 bytes so ordinary dynamic split-child holds can be represented. The selection file, native scope, Owner impact and card parameter budgets remain unchanged.

## Selection transitions

Only changed ticket scopes belong to this domain; unchanged selections in other domains are preserved. Each changed ticket scope requires an exact positive client and ticket ID, immutable staged version/fingerprint and `legacy_ticket_hold=true`. The same ticket cannot be rebound to another client within a publication.

A new selection must first be published disabled. Enabling requires the identical disabled selection apart from its enabled flag, the exact current activation and a finite unambiguous promotion for all action capabilities. Runtime's existing promotion lookup is reused on a read-only connection, including its ambiguity rules. An additional active wider or subset approval cannot be hidden behind one exact record.

Disabling retains the hold. A material change or removal is denied while an original JSON claim, split plan or related question remains uncertain. An enable/disable-only change may retain such a claim under the identical hold, allowing its original worker recovery without creating new authority. Removing an enabled entry is denied; disable and observe its original claims first. The rollback for an enable restores the exact prior disabled held entry.

## Original write evidence

The existing JSON mutation checkpoint now atomically records `verified_scope_sha256` with verified completion and evidence. Its canonical digest binds original run, client, target, playbook, immutable version/fingerprint, step, intent fingerprint, capability, verified state, evidence hash, verification step and terminal step. Existing claim verification checks the new digest when present; older readers and old exact-plan recovery remain compatible.

The publisher uses SELECT-only validation of that completion binding and the immutable document graph. It also validates managed-note receipt content/identity bindings. Truthy terminal fields alone never release a hold. Historical rows without reconstructable exact completion scope remain held; no fake receipt, migration backfill or production data deletion is used to bypass that limitation. JSON-bound client-question rows also remain held, including historical `resumed` labels: the current provider contract does not prove question-specific delivery and original JSON continuation, so those labels are not accepted as completion receipts.

## Transaction and recovery

| Phase | Required evidence and effect |
|---|---|
| Admit | Independent pinned action, current exact reviewed scope, authenticated original Owner claim, shared release lock. |
| Retain | Immutable original plan, exact before/after bytes and original consumed claim. |
| Quiesce | Arm the existing scoped admission barrier, reconcile original outcomes, reach zero reservations, prove a later failed scan of the exact original child after the arm. |
| Recheck | Re-read immutable registry, current activation/promotion and original claim state under the pause. |
| Publish | Stop the same three consumers; compare-and-swap only the fixed Root-owned policy; retain its applied digest. |
| Reload | Restart the same consumers, restore the prior admission state and prove actual fresh loaded policy/worker state. |
| Complete | Recheck retained custody immediately before writing the actual-consumer receipt; close the original claim from that receipt. |
| Roll back | Re-arm and drain before stopping consumers, restore exact before-policy bytes, restart and verify the original held policy. |

The shared admission adapter stays open through consumer readback, retaining the existing journal maintenance lock. The protected peer observation preserves the intentionally stopped shadow gateway exactly; required live peers must remain running.

Before each Ticket Core start, the host retains an exact original process/start intent under the original claim, selected policy digest and original local fence. It observes the resulting same-container `StartedAt` separately. A newly started child that dies before admission can resume is recoverable only from this retained intent plus the adapter's continuous owned-pause proof. A running replacement always passes the shared exact-child fence again and must finish its own failed scan after the new child intent; its predecessor's failed heartbeat is insufficient. A foreign container, future/ambiguous start, changed claim, changed policy, mismatched observation or missing original fence denies the exemption. Once admission has actually resumed, a stopped child cannot borrow the old pause proof. The shared adapter independently verifies its exact token, cycle, retained history, zero reservations and zero pending outcomes.

Cold recovery reauthenticates the original signed consumed claim. It may use a durable actual-consumer result to close that claim after its original decision or execution promotion expires. An unresolved applied effect may be verified or rolled back. Recovery never calls the publication operation again and never requests a replacement decision for the unchanged original effect.

## Complete Owner-visible scope within existing limits

The shared selection renderer uses explicit `ADD`, `REMOVE` or `CHANGE`. An addition/removal states absence once rather than repeating null arrows. Every playbook/client/target, version, full fingerprint, enabled value, read capability and named selector context field remains visible. A change displays both changed values and each unchanged value once. Oversized complete reviews fail before retention; nothing is truncated or reduced to a hash-only scope.

Measured impacts use the actual five ticket candidates and normal selector validators, full read capability lists, synthetic eight-digit queue/resource IDs and a 36-character site UUID. These are source fixtures, not live client or authorization evidence.

| Normal path | Add | Remove | Enable | One context change |
|---|---:|---:|---:|---:|
| Activity log | 413 | 416 | 424 | 430 |
| VulScan split | 763 | 766 | 774 | 786 |
| GPT Insights | 480 | 483 | 491 | 497 |
| Offline context | 547 | 550 | 558 | 564 |
| Human-review handoff | 375 | 378 | 386 | — |

All are within the existing 800-character impact limit. Two ordinary complete VulScan changes exceed the bound and are rejected, requiring a smaller exact reviewed scope.

## Isolated evidence and remaining operational gates

The coherent consumer/domain/bridge gate passed 277 cases with zero failures, errors or skips. The final retained-claim regression passed 97 cases, including three new historical question cases. Independent review found and resolved the running-replacement fence gap; the shared barrier/domain gate then passed 95 cases, including the new lost-response and stale-scan cases. The reviewer accepted that correction. These three gates cover 319 distinct passing cases with no failures, errors or skips. No live result is inferred from these tests.

Evidence is retained at `/srv/jason/archive/engineering-artifacts/json-external-publication-20261129.v7llj9eq`. `coherent-final-command.json` records the exact private HOME/TMPDIR/PYTHONPATH and focused command; `coherent-final.log` and XML record the result. `review-lengths-after-renderer.json` retains every measured impact. Actual host restart tests use the real shared journal SQLite adapter and original signed Root claim with private filesystem/Docker ports. Additional tests cover current promotion ambiguity, receipt tampering, atomic interrupted completion, read-only stores, actual installed consumer probes, full renderer values, signed queue dispatch, expired original recovery and no replay.

The MCP readiness follow-up passed all 21 targeted cases and the complete 79-case external domain suite, with no failures, errors or skips. It includes actual-domain cases for absent/null Docker health, failed or invalid HTTP response, process drift, changed policy/store proof, missing holds and retained Runtime/Ticket Core Docker checks. It reuses shared helper commit `7b5a6f5cbe9d316fb19dc3f322870c9cbc3abe14`; that helper's separate prerequisite gate passed 152 cases. Follow-up command, XML and logs are retained in the `mcp-readiness` subdirectory of the same evidence directory.

No production source, policy, authority or registry was changed by these tests. Registry alignment, exact successor admission, reviewed releases, exact publication/enable decisions, real authority, live provider evidence and operational acceptance remain separately governed gates. This source change does not increase the accepted-playbook count.


## Existing fixed policy default

Runtime and MCP deliberately use the fixed Root selection file after restart when their policy environment setting is absent. The maintenance foundation publishes that file and preserves both containers' environment. Registry alignment changes only the registry setting; the separate Ticket Core release supplies its explicit policy setting.

External publication now preserves this intended chain: Runtime/MCP may retain an absent policy setting, while their actual process health must still report the fixed effective path, ready selection, exact digest, canonical registry and promotion store. An explicit empty value or any alternate path remains denied. Ticket Core must retain its explicit fixed policy setting and independent dispatch-child readback. The same-container configuration digest still binds the original environment throughout publication and recovery.
