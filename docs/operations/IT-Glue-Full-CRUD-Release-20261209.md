# IT Glue full CRUD — governed release preparation

Date: 2026-12-09. Tracking: [#3041](https://github.com/al-teamaot-com/jason/issues/3041).

**State: engineering preparation with verified isolated candidate images; no native admission, production activation or provider-backed acceptance is established by this document.** The Owner authorized implementation, disposable-record testing, and preparation through the existing governed release process. An exact production release still requires the effective signed Teams Owner decision and native admission controls.

## Scope and existing integration

Extend the existing IT Glue governed writer and its capability registry. Retain the existing read connector, regional API configuration, canonical vendor key, dedicated writer AppRole, J-102 prepared-plan approval, durable mutation claims, client-boundary ledger, audit sink, and release controller. No additional service, database, credential store, connector, or approval mechanism is required.

The new source activation profile is `governed-records-crud-v5`. Profiles v1–v4 retain their existing operation sets; choosing an older profile must not activate a delete or account-wide schema mutation. Source registration is not operational enablement.

| Resource | Existing operations retained | Missing governed operations in this extension |
| --- | --- | --- |
| Documents | Read/search; create/title update; section content creation/update through existing capabilities | Exact document delete; strengthened integrity and verification where necessary |
| Flexible Assets | Read/search; create/update through existing writer | Exact record delete; preserving unrelated traits during update |
| Flexible Asset Types | Read/search | Create, metadata update, exact delete |
| Flexible Asset Fields | Schema discovery through existing type reads | Create, update, exact delete through the same governed writer |

Schema operations affect the shared IT Glue account, rather than only the organization associated with a request. Require independently verified account-wide requester authority and the existing exact approval; an organization write grant alone does not establish schema authority. Keep secret/password handling outside this change under ADR-014.

## Release integration and parallel work

Source baseline of the isolated CRUD branch: `837cd961333435ec2e3722fdf8797216223b7c57`, branch `feature/itglue-full-crud-20261209`. This is an engineering baseline, **not a verified production rollback revision**.

Source is published in [draft PR #3044](https://github.com/al-teamaot-com/jason/pull/3044), where the exact reviewed head, Git tree and hosted checks are recorded. The branch was reconciled with protected main `671477fec087421762438ba0111ed189daef9193` using an explicit merge parent to satisfy the existing ancestry gate. Main's two already-protected QuickBooks review-pointer/documentation changes were retained byte-for-byte. The initial CRUD delta also includes the necessary existing approval-issuer and native admission-contract corrections and tests; protected main is not a substitute for the actual production baseline.

Protected main subsequently advanced to `86905aa9f438c56b234a09d67a68cc120554fb51` when the independent #3039 finance dispatcher merged. This branch retains that five-file protected change unchanged through a second reconciliation. Its optional auxiliary-maintenance additions do not change IT Glue registration, writer construction, invoker registration or existing reads. Current-head CI must include this ancestry; a successful earlier head does not replace that gate.

Protected main then advanced to `2222174ca0e1ad249bf21163007bb145d6c1b2ea` when #3045's finance activation source merged. The isolated branch preserves that three-file change and explicitly reconciles the shared host helper: both complete finance and IT Glue helper bodies remain byte-identical to their respective reviewed parents. This source reconciliation activates neither workflow. Both activation suites and native/mail regressions passed after reconciliation.

The later protected review-pointer change `dd994226ca4d8d19907214541a4b09d1094068bf` (#3046) is also retained byte-for-byte. It belongs to the separate finance dispatcher release and is not used as IT Glue approval or artifact evidence.

Protected main subsequently advanced to `20eff11fea03b9cb4fa7c73db044af3c6e1da863` through #3033. This branch retains its existing installer-lineage correction, disposable tests and existing-workflow selection unchanged. That source merge does not establish an installed Root first-trust transition. Independently, the finance dispatcher was deployed as Runtime source `5117cf9c61035df74fd6bd3004f0c577beb5f223`; the component snapshot and rollback evidence below must preserve that live change. The original Runtime snapshot `c581aabe18ebee683f27218649fe3dd359dec506` is superseded for deployment and must never replace the newer dispatcher baseline.

[PR #2955](https://github.com/al-teamaot-com/jason/pull/2955) was inspected on December 9: open draft, head `9cd98e95d739802e0f106d60bddcae5044c6aaf0`, three changed files, not mergeable at that observation. It prepares the v4 writer activation in the existing coordinated host controller. Its exact v4 scope cannot authorize v5 CRUD automatically.

The existing branch already contains independent mail-read activation changes to `extra_mount_required`, `config_fingerprint`, native argument construction, and live configuration verification. This CRUD branch reconciles #2955's narrow writer hook with those shared functions without importing the historical controller snapshot or modifying the mail-read path. Its source descriptor selects v5 explicitly; the parser continues to accept v4 with its original Runtime-only target. V5 requires both existing `jason-runtime` and `jason-mcp-pilot` targets, because MCP constructs a separate runtime application and must load the new registry, client-context selector and writer itself. The resulting configuration fingerprints and target scope differ, so an old v4 approval cannot stand in for the new release. This is the proposed source successor for the conflicting three-file activation delta in #2955; #2955 itself is not edited, merged, closed, or declared deployed by this preparation. Its independent admission gates remain applicable. Review both scopes together before source integration and run both activation suites.

The seven-day active-overlap review also inspected these independent branches, without importing their unmerged source or authority:

- [#3045](https://github.com/al-teamaot-com/jason/pull/3045), reviewed at head `410fde5a62539ae60ce89ff96a138353ad343054` and now merged as `2222174ca0e1ad249bf21163007bb145d6c1b2ea`, shares the coordinated host helper. Reconciliation preserves its exact Runtime-only finance scope, tenant/service-principal pins and duplicate-key rejection, and this branch's V4/V5 target, credential and shared-storage checks. Its source merge is not evidence of native finance admission or installation. The privileged-file ordering constraint below remains separate from application source reconciliation.
- [#3048](https://github.com/al-teamaot-com/jason/pull/3048), initially reviewed at head `317ff5f6ccae407b8d1f3e4bc4d91128bf9ef84b` and rechecked at `b45eb18d3abe534430b1d2b8384c5211fe4191a6`, is an open source-only PR preparing finance-only controller v2 registration. Its actual three-file patch overlaps `tools/pmv4_objective_controller_upgrade.py`; it is not imported into this branch. Its optional Root-selected v2 contract pins only the finance source transition and exact finance action/schema. The successor changes its prior-release pin to `release-5117cf9c61035df7`, preserving the independently deployed dispatcher. It does not authorize the IT Glue case or provide an installed enrollment route. When integrating the later shared-handler change, rebase against the then-protected source and preserve both distinct exact scopes, original repair behavior, source verification, signed claims and native rollback. Rerun the affected native-contract suites on that reconciled source, including interrupted recovery with the exact retained capability version and action/schema arguments; the current independent results do not establish combined-handler compatibility. This review does not require the finance PR to import unmerged IT Glue source.
- [#2541](https://github.com/al-teamaot-com/jason/pull/2541), head `36ac27ee5d00e93c325d7ea4d6a8c774e6ac0040`, is the older 716-file Autotask Bundle branch. Its five overlapping IT Glue files match this branch's original baseline byte-for-byte. Preserve this incremental CRUD work; do not replace files with older copies. Its independent MCP membership-result additions must later coexist with the current licensed-Owner Product check and new client selector. Preserve #3025's newer coordinator-only receipt rule in the shared host file. That branch's source and native Autotask acceptance remain separate.

The governed writer activation contract remains:

- Include identical `config/integrations/it-glue-governed-write-activation.json` bytes in each signed Runtime/MCP projection's exact changed-file inventory for v5. Missing or differing projection configuration denies admission.
- Use exactly `jason-runtime` and `jason-mcp-pilot` for v5, a non-standing schema-3 signed coordinated release, and `provider_writes_allowed=false` during promotion. The existing v4 profile continues to admit only `jason-runtime`.
- Admit only the reviewed profile and the two read-only mounts from `/run/jason-runtime-credentials/openbao/it-glue-write/{role_id,secret_id}` to `/run/jason-secrets/openbao/it-glue-write/{role_id,secret_id}`.
- Independently check credential-file custody, no conflicting or duplicate mounts, source configuration, exact native arguments, expected configuration fingerprint, and actual configuration readback.
- Verify that Runtime and MCP use the same existing durable mutation-claim storage backing and validated authority/boundary sources. V5 host admission resolves the longest bind covering `/var/lib/jason/authority/itglue-create-claims.sqlite3` in each container, requires a unique read/write directory bind, and compares the canonical mapped host path and parent directory device/inode. Missing, ambiguous, shadowed, read-only or different backing is denied. A database not yet created is allowed only when its shared parent mapping exists; the runtime guard checks the database inode. No storage mounts or defaults are added by activation.
- Reject simultaneous unrelated activation. Preserve QuickBooks, ticket processing, mail reads, Teams, and other production components.
- Complete normal protected-source admission and the installed Root release path. No manual Compose invocation or direct provider-key fallback substitutes for it.

The installed Root controller's attested file closure must contain the reviewed writer hook before it can execute this activation. A new Runtime image cannot change the installed host verifier, and this source amendment is not its own Root authorization. Disclose the exact installation behavior in the bounded work-package and use the existing native release/install infrastructure; no separate approval service is proposed.

**Verified governance boundary:** the installed original signed-Teams `coordinated-controller` route is operational and independent of initial Root first-trust. However, `pmv4_objective_controller_upgrade.profile_for` at verified live source `7bfe76d086a9cb12d3b940e1b71cf0e4a28904fa` describes a controller repair and explicitly excludes policy expansion. The IT Glue hook adds accepted activation configurations, including v5, the writer credential mounts, and the Runtime/MCP combination. It cannot honestly be installed under that unchanged repair-only approval. Establish the specifically governed, accurately disclosed admission for this exact IT Glue activation-policy extension before requesting or consuming an execution approval. Merely replacing two files or obtaining a later Runtime promotion approval does not resolve this contract mismatch.

The first-trust predecessor work under [#2849](https://github.com/al-teamaot-com/jason/issues/2849) and [#3033](https://github.com/al-teamaot-com/jason/pull/3033) is **not a universal prerequisite for the already functioning original controller-maintenance route**. It is, however, a verified prerequisite boundary for refreshing the new trusted contract, as described below. Neither that workstream nor the installed repair contract is bypassed or changed here. The candidate's absence from protected-main history is a separate source-admission gate.

### Prepared activation contract and its specific trust boundary

The Owner's existing authorization covers source preparation of the missing supporting contract. This branch adds one finite, Root-derived `it-glue-governed-write-v5` maintenance case within the same controller-maintenance capability, exact signed Teams profile and two-file native transaction. The original repair profile and its digest remain unchanged. The new case binds the exact ordered controller transitions shown below and the regular Git activation-descriptor blob SHA-256 `bfff2da612a49ed3de7782a2d86811161d0337aeb5b9a7f41e31b3895a382736` into the original signed scope. It truthfully discloses v4 Runtime-only compatibility and v5 Runtime/MCP configuration, fixed read-only writer mounts and shared claim storage. Unknown or stripped declarations, different source artifacts, altered scopes and old repair approvals fail closed. Legacy bearer apply/recovery cannot authorize this case. Installing the controller remains distinct from activating containers or writing to IT Glue.

| Exact controller transition | Before SHA-256 | After SHA-256 |
| --- | --- | --- |
| Historical baseline to pure IT Glue rules | `923ac4e69685c3778a6b2e12a89b600eaa5b7e83bdf67afefe407672ac9f0517` | `d1da4d60eb3451c9581865155c3b8517da83f99802611f84ccfe4ffe3e0f630b` |
| Separately admitted finance rules, adding only IT Glue | `b9e0fe1eab444c3daf4b08661f62b595b9b534d127150c353743ccde8f79b5a1` | `99e051e304a254e57ed12590963d1b276514facf4dc9d489a38a54055f0ef5da` |

These are ordered pairs, not independent sets of permitted before/after values. The current `923…` controller cannot jump to combined `99e…` under an IT Glue-only approval; that would also introduce finance policy. Finance `b9e…` cannot move to pure IT Glue `d1d…`, which would remove finance rules. Both cross-pairs are explicitly denied. Independent comparison found the same 145-line IT Glue delta in both allowed transitions.

**Shared-controller sequencing:** keep this combined-source PR draft until the existing finance workstream has separately admitted and installed its own exact controller while it remains eligible protected source, or an independently authorized combined-scope resolution has been prepared. The existing no-later-controller-change rule would reject the older finance candidate if this combined host reached main first. Do not relax that rule, infer finance authority from its source merge, or present the historical pure IT Glue preview as currently eligible. This is a sequencing dependency on the same privileged file; it does not block isolated source preparation or tests.

The proposed #3048 Root configuration registers one controller contract version at a time. Selecting its finance-only v2 would not select this branch's v1 IT Glue case: v2 requires the exact finance action/schema and rejects the extra IT Glue declaration. Therefore finance admission alone does not establish a subsequent IT Glue approval route. Reconcile the protected handler and explicitly admit the intended Root contract selection through the existing trusted installation process before offering IT Glue's exact decision. Do not change the selector manually, reinterpret a finance vote, silently downgrade Root registration, or add a separate approval mechanism. The three-file trusted-source hashes below describe this branch before any future #3048 integration; that integration requires fresh hashes and review.

The updated typed handler and its two existing native planning helpers belong to the installed trusted approval closure. Ordinary two-file controller maintenance cannot install those three files. Comparing all ten literal `TRUSTED_FILES` against verified live source `7bfe76d086a9cb12d3b940e1b71cf0e4a28904fa` found exactly these three source changes; the other seven files are byte-identical. The existing twelve-target refresh can retain those seven files and change only the three source files plus required source/hash configuration and registration metadata. No unrelated current-main trusted code is required.

| Existing trusted source | Before SHA-256 | Proposed after SHA-256 |
| --- | --- | --- |
| `tools/pmv4_objective_controller_upgrade.py` | `48e268c7655ce8894ae20395e8672ecf5178f59bb08c6d34e49c679a44bcc204` | `fac9c4fffc385030ef836c55d4ba41b81fc6c566cf62dab50cc5a295b3215e52` |
| `tools/scoped_backport_controller_upgrade_root.py` | `de300327ef93b1db1937201a60b32cededf1494a1540d2337a0a9ecf44b320f0` | `4d9db54ad9818cfe4bb9f9e3cce916fc1f7f6cad2c74b7ff3d260a0fd881e1a2` |
| `tools/scoped_backport_controller_upgrade.py` | `e07317fa864d9e1839b8142724bb829da85459ad4c2247a31f77ee728772a2c1` | `3870223e7c505a1f44767052fc7d1dc57cb1ed716533cbc8057a95dbd66703c7` |

The fixed installed anchor's strictly read-only `RefreshHost.predecessor(observed)` was exercised against current protected files and returned **`NATIVE_OBJECTIVE_INSTALL_REFRESH_EXACT_PREDECESSOR`**. A fresh check after #3033's protected-source merge and the finance Runtime deployment repeated the same failure across all twelve exact refresh targets. The installed worker still verifies at source `7bfe76d086a9cb12d3b940e1b71cf0e4a28904fa` with the same policy digest and controller v1 registration; the installed anchor has not been updated by the source merge. No source was staged, no offer or vote was created, and no installer or service action ran. The existing `REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE` requires a canonical signed terminal predecessor matching the current source and all refresh targets. The installed three-file emergency repair does not supply that receipt. Merged PR #3033 supplies the narrowly bounded initial-first-trust lineage correction in protected source; it does not weaken ordinary refresh, install itself or manufacture a prior approval.

Coordinate the already tracked initial-trust transition and seal its accurately disclosed source and required original signed Teams decision. The existing `build_initial_anchor_plan()` can include these same three helpers when its exact reviewed initial scope explicitly covers them; that avoids an unnecessary later refresh. Otherwise, once a valid predecessor exists, install this exact three-file delta through `REFRESH-EXACT-NATIVE-APPROVAL-CLOSURE`. Then obtain the correctly disclosed controller-activation decision, admit the exact Runtime/MCP release and execute the disposable acceptance scope. A successful source review or general development authorization cannot replace those production decisions. This document does not ask for another development approval, require a redundant refresh, or treat an unconsumable repair vote as authorization.

### Observed native baseline and unsigned installation delta

During initial preparation, the installed Root worker's existing `--verify-only` returned `native_approval_worker_verified`, source `7bfe76d086a9cb12d3b940e1b71cf0e4a28904fa`, policy digest `a53234e9881b4c7bf2be342d2e43b07a92e04f3189bf737544f0fdb572e329e7`. Its existing terminal-transaction preflight also passed for the then-current `release-cf1d171d3b639416`, scope `c951cb61584d74bb31045d0551daa5dd69b18be8912dc37cc11d6d4f469409e5`, release-policy digest `057d99dad97a7bcfc9fda90397f06f8850f8f22a6779e1c164af09d5866805b9`. Those historical preflight values must not substitute for the newer finance release. These were read-only native checks, with no new offer, approval, staging, recovery, service change or provider mutation.

After the independent finance deployment, a fresh native `verify_live()` on December 9 verified `release-5117cf9c61035df7` and these actual production identities:

| Component | Source revision | Image ID |
| --- | --- | --- |
| Runtime | `5117cf9c61035df74fd6bd3004f0c577beb5f223` | `sha256:1814b7029f742900bf6fab77c4c2f71434677bcb45fabb6e847a05f1dbe1c481` |
| MCP | `7e8343cfe246419217a9e73b22030c6be1757538` | `sha256:b2ac0e40c03f75a6c49226af30abe6d77d6b23a63782f184aa465142be06745b` |

The corresponding container IDs were Runtime `692a2ca6878c78cc1520c0797c22deff7117520382a7d76266cccc3099b79d9f` and MCP `03c84f89b0fc42bb5cbeab7ff7eb913dc44a09352ad9753fb50fb021a0235bf7`. The installed controller remained `923ac4e69685c3778a6b2e12a89b600eaa5b7e83bdf67afefe407672ac9f0517`. Revalidate these at sealing and execution; this observation does not authorize replacing them.

These live component source trees lack parts of the existing protected writer foundation, including `create_claim_store.py`, `governed_record_write.py` and `it_glue_record_management.py`. Runtime composition also lacks its writer registration. The PR delta alone is therefore not a valid deployment projection. Full-tree replacement would import 1,582 Runtime or 1,581 MCP changed paths at engineering head `ae074ce239e1877cee4a49918f83d232b33ad1a2`. The following bounded source projections include the necessary writer dependencies, v5 changes and composition/MCP approval intake while preserving unrelated baseline code and the shared kernel. They were initially published as source snapshots; the subsequently built and isolated-validated candidate images are recorded below and remain unadmitted. The ticket-core-specific image builder is not substituted, and production Docker was not used for development.

| Component | Exact published source snapshot | Changed paths | Independently verified patch SHA-256 |
| --- | --- | ---: | --- |
| Runtime | `79f9da6bdbfd62a20e02d8c056eea7c6a1f8c883` | 13 | `6ce9b309e1814c3f89fc7ac1279267dd2a02562f87dbf6db2c28a4bdf4433948` |
| MCP | `92896194ac2895ae47efc95db4889856b43badb4` | 20 | `0e545ae4d1fab8e8e68244d0b3326372ea89f79178d9f6046c625e090815e13a` |

The exact prepared refs are `refs/heads/prep/itglue-runtime-crud-v5-r2-20261209` and `refs/heads/prep/itglue-mcp-crud-v5-20261209`. Remote readback, tree equality, patch digest and clean local snapshot verification passed. Complete path, before/after hash, source-provenance and hunk inventories are in [Runtime inventory](IT-Glue-CRUD-runtime-Inventory-20261209.json) and [MCP inventory](IT-Glue-CRUD-mcp-Inventory-20261209.json). Revalidate actual component baselines before sealing; a later finance deployment requires reconciliation, not overwriting its source.

The original Runtime projection checks passed **436 cases**; their unchanged CRUD/security evidence is reused for the refreshed snapshot. Final MCP projection checks passed **147 cases** with one separately documented inherited status fixture deselected: its legacy `owner_reviewed` fixture expects `teams_only_approval=False` but receives `None`, and the same failure was reproduced using exact unmodified baseline server bytes. That unrelated fixture was not altered. Real default-off/v5-on composition checks preserved all **172 existing invoker bindings** and **six IT Glue read/search bindings**, registering the existing and new **19 writer contracts** only under the enabled profile. These are simulated/provider-isolated source tests, not evidence of vendor write permission.

The refreshed Runtime snapshot is parented directly on the independently verified live `5117cf9c61035df74fd6bd3004f0c577beb5f223` source. Its twelve non-composition IT Glue blobs are identical to the prior published snapshot; the complete finance module and composition blocks match the new baseline byte-for-byte. Reversing the original IT Glue patch recovers the exact new baseline tree. Refreshed real composition checks preserved the same 172 existing invokers and six reads, with 19 writers only under v5; six dispatcher unit cases and both actual MCP-to-separate-Runtime approval/continuation cases passed. No real provider call, image build, admission or production effect occurred. The old `c581aabe…` ref remains unchanged as superseded evidence and is not a deployment candidate.

An unrelated inherited finance composition observation was recorded during this preservation check: the deployed source constructs finance maintenance only for `auxiliary`, omits it from that composite and includes its variable only in the `else` composite. This package preserves those bytes and does not claim scheduled finance discovery is working. The finding belongs to the existing finance workstream and does not expand or block IT Glue source preparation.

The observed live controller bytes match protected Git source `9801571003a8004ee37741b93f2f96d8adae6984`. The policy's installer source `92719c6303f633879dbd384e06829b193dad20ea` has different host bytes and must not be mistaken for this rollback. Before finance's protected-source merge, the existing pure two-file planner verified the following **historical unsigned IT Glue-only preview** using observed public policy metadata and the matching before-image. It is retained as evidence, not a currently admitted installation plan:

| File and mode | Observed before SHA-256 | Proposed after SHA-256 |
| --- | --- | --- |
| `/usr/local/lib/jason/scoped-backport/tools/scoped_backport_coordinated_host.py`, `0444` | `923ac4e69685c3778a6b2e12a89b600eaa5b7e83bdf67afefe407672ac9f0517` | `d1da4d60eb3451c9581865155c3b8517da83f99802611f84ccfe4ffe3e0f630b` |
| `/etc/jason-owner-release/scoped-backport-coordinated-installed.json`, `0600` | `636d59c0c8948ff37d14d169bdf794b0e629c2269d527e7fdf25648f17f6f953` | `5b14806f96c1e667457fbe80eca0d9515cdfaea6f29118aec064d666b7a565aa` |

Those historical policy bytes change only the pinned host-file digest. This preview is **not admitted by the existing repair contract** and does not cover the now-combined controller. It is not an execution manifest, approval or installed state. Re-observe the separately admitted predecessor and bind its exact policy images, final source/artifacts and rollback when the sequencing and trusted-install gates are satisfied.

### Verified isolated candidate images

The exact 13-file Runtime and 20-file MCP projections were built as COPY-only overlays in the existing attested rootless builder, `unix:///run/user/1000/jason-mcp-builder-containerd-20261201.sock`. Their corresponding rollback bindings remain Runtime source `5117cf9c61035df74fd6bd3004f0c577beb5f223` / image `sha256:1814b7029f742900bf6fab77c4c2f71434677bcb45fabb6e847a05f1dbe1c481` and MCP source `7e8343cfe246419217a9e73b22030c6be1757538` / image `sha256:b2ac0e40c03f75a6c49226af30abe6d77d6b23a63782f184aa465142be06745b`. Final readback confirmed both rollback images remained available and the existing Root public component record was unchanged. Production daemon operations were limited to exact-base image inspect/save reads through the existing transfer helper; all imports, builds and disposable validation ran on the isolated daemon.

| Component | Exact candidate source | Verified final candidate image |
| --- | --- | --- |
| Runtime | `79f9da6bdbfd62a20e02d8c056eea7c6a1f8c883` | `sha256:d2d0adb4b94344b13b6f60d42005ddb3860130c504734f1f7ed37f1636ac4555` |
| MCP | `92896194ac2895ae47efc95db4889856b43badb4` | `sha256:29263519082bafa78e7cd6d1b5115d05ed5711bbafa4638a7b6f42adce03d661` |

The mode-`0444`, user-owned preparation manifest is `/home/al/jason-evidence/itglue-crud-release-20261209/isolated-images-20261209T203743Z/preparation-result-manifest.json`, SHA-256 `c57b975021ecc3aeb2363d471db670549d4d9c4afc708705a64a967b5c8d99e9`. It records all source/preimage hashes, image IDs, COPY contexts, paths, permissions, configuration fingerprints, validation logs and superseded attempts. It is preparation evidence without native admission or approval authority.

Both final images passed these checks as UID/GID `1000:1000` in disposable, read-only containers without network or production state mounts:

- All 13/20 files match their exact projected Git blobs and hashes; existing parent-directory ownership/modes and all base layers are preserved. Runtime imports from `/app/implementation`; MCP shared modules import from `/opt/jason-src/implementation`, with its active server at `/usr/local/lib/python3.12/site-packages/jason_mcp/server.py`. Composition and entrypoint imports passed.
- Both contain the identical 121-byte activation descriptor, SHA-256 `bfff2da612a49ed3de7782a2d86811161d0337aeb5b9a7f41e31b3895a382736`, at `/app/config/integrations/it-glue-governed-write-activation.json` and `/opt/jason-src/config/integrations/it-glue-governed-write-activation.json` respectively. The complete inherited Docker image Config is unchanged except the two source-revision labels, each set to its exact projection. Final Config SHA-256 values are Runtime `e8deb5a2a25ac9ce5bbd72b3f00fbb237bc5feadc1a14fd6ec204e2f66baaa35` and MCP `73aa1ed08975b1926da70cb6da0cd9f3c9ff63f7371594dd19f57119d801f3af`; native deployed-container configuration remains independently gated.
- The image write profile remains off by default. In-memory registration exposed zero active writers by default and exactly 19 under v5, retaining approval and scope guards; an unknown profile was rejected. Network and protected credential/state-file access attempts were zero. Existing source-test evidence was reused; no dependency installation or provider call occurred.

The first Runtime image `sha256:1000a985e097cf14979933f39e0344a28847ea6fdec0f4629ba1f40a83218333` and MCP image `sha256:56497520b51809736871f5fd4b9329a4197d9f384c213304ac86de322a362fb7` are **superseded and must not be selected**. Runtime smoke caught a descriptor-read permission failure: `COPY --chmod=0644` also created the missing `integrations` directory as `0644`, confirmed in both first images. Omitting that flag only for the descriptor COPY preserves its staged `0644` file mode and creates a traversable `0755` parent. Source bytes were unchanged; the distinct final images above passed file and directory checks.

These artifacts are built and isolated-validated only. No candidate image was loaded into production, no native admission or deployment occurred, and live provider acceptance remains pending.

## Credential and boundary prerequisites

The November 27 successor in [IT Glue Governed Record Writes](IT-Glue-Governed-Record-Writes-20261112.md) controls credential setup:

1. Verify the existing canonical read identity without exposing its credential.
2. Inspect the existing dedicated writer AppRole/policy binding to the **same canonical IT Glue key/KV record**. Use the existing provider-secret lifecycle `reactivate` operation only if needed and normally authorized. Keep the read AppRole and key unchanged; do not reprovision already valid custody merely because the ordinary account cannot inspect its protected directory.
3. Verify both identities and the unchanged KV version. Stage the writer identity through existing governed custody. `it_glue.readwrite` must have no read-identity fallback.
4. Validate the exact forward and reverse boundary `client-aot-internal` → IT Glue organization `5710249`, Atlantic Office Technologies - AOT, through the existing ledger. A successful organization read is not a validated mapping or write grant.
5. Verify the authenticated requester, current capability-specific authority and approvals. The regular licensed Owner approves; Jason's service identity performs provider mutations.

For v5 record requests, the existing MCP execution path consumes the exact `jason_client_id` control argument only when the trusted capability registry opts into that selector and requires client isolation. It does not forward the selector to the provider, change the authenticated binding, create grants, or infer permission. A client-bound requester cannot select a different client. The normal authority evaluation and exact approval retain the selected client throughout execution. Account-wide schema requests remain unscoped and require an account-scoped schema grant. Existing read or other-client grants cannot authorize the write.

A real-issuer rehearsal found that the existing approval issuer rejected an otherwise authorized unscoped human after client selection. The shared issuer correction now accepts that exact context only for an active unscoped human and a trusted capability declaring the selector and client isolation. Per-step exact execute authority, eligible approver authority, signed callback and fresh continuation checks remain mandatory; no binding or grant is rewritten. The bounded application release route is existing generic MCP intake and shared Teams issuance, followed by Runtime signed callback/continuation and J-102 execution. It does not add a new Runtime conversational intake route.

Numeric managed-customer boundaries retain their separately configured active-MSA/native-PSA verifier. This AOT disposable pilot does not enable customer writes or change [#2944](https://github.com/al-teamaot-com/jason/pull/2944).

Provider credential permissions are **unverified for writes** until each relevant operation succeeds through the governed integration. An API key's successful GET, a staged AppRole, source tests, or a registry entry does not prove its mutation rights.

### Live read-only observations during preparation

These are observed operational facts, separate from simulated source tests. No IT Glue provider mutation, credential change, production deployment, or live capability activation was performed during this preparation.

| Observation | Result |
| --- | --- |
| Current authenticated Jason caller | `verified_licensed_jason_owner`; live status was healthy and used the central orchestrator |
| Effective production release route | `signed_teams_owner_only`, with Teams required and the Root-custodied deployment policy current |
| Live IT Glue write registry | No IT Glue writes enabled; discovery still exposed working document read/search |
| AOT client boundary | Exactly one IT Glue provider row: `client-aot-internal` → organization `5710249`, status `validated`, validated December 3, 2026; not offboarded |
| Existing document read | Document `10150745` read successfully; correlation `corr_mcp_4dd7fc93be5a489492a4b6740d5b1cf5` |
| Existing document search | Succeeded in organization `5710249`; correlation `corr_mcp_1f571b6fa78442078bbfe9fe6dd5e70e` |
| Existing Flexible Asset Type search | Succeeded, returning enabled type `244804`; correlation `corr_mcp_2cf47dc1c5354aec935c3a7559620b72` |
| Existing Flexible Asset search | Succeeded with an empty result for organization `5710249` and type `244804`; correlation `corr_mcp_07c502dd76434176ab8daeb7395e5d63`. This does not establish an exact asset-read test. |
| Dedicated writer credential custody | Later authorized Root read-only metadata verified both `role_id` and `secret_id` are present, regular non-symlink files, UID/GID 1000, mode `0400`, one link, beneath a Root-owned `0700` directory. This supersedes ordinary-account `PermissionError`. Credential bytes were never read; alias/key-version equivalence and provider mutation rights remain unverified. |
| Shared durable claim storage | Both components run as `1000:1000` and bind the same `/var/lib/jason/authority` directory read/write. Its parent is UID/GID 1000, mode `0700`, device/inode `66306:10261836`; the claim database does not yet exist. V5 permits this first-use state and adds no mount. Neither component has an IT Glue write profile enabled. |
| Existing ticket worker | Fresh complete scan and running heartbeat observed; no worker or parallel workstream was modified |

The current validated AOT mapping corrects the older investigation's zero-mapping assumption. Requester-specific documentation write grants were not established by the available readback; inspect effective inherited and exact grants through the existing authority service before acceptance. Do not create authority merely to make a test pass.

## Product Champion configuration

The reusable type and field capabilities support a Product Champion template as ordinary IT Glue configuration. Discover the existing type and owner records first; create a type only if the intended type is absent. No product names, people, workflow schedules or client mappings are hardcoded in the implementation.

Use one product-name/title field as the minimal required identifier. Keep primary owner, secondary owner, responsibilities, objectives, procedure/documentation links, last/next review, improvements, lessons learned, onboarding/offboarding standards, risks, opportunities and future priorities optional. Standard Text, Textbox, Date and supported Tag fields cover these values. Lindsey and Adam are record values or independently resolved owner references, rather than separate code paths or mandatory assignments. Populate actual product ownership from authorized business data; this engineering preparation creates no real product records.

## Disposable acceptance sequence

Use a unique test prefix and request IDs within the approved execution scope. Every target below is newly created for acceptance. Existing AOT documentation and all real client records are excluded. Record exact IDs immediately so later failures can be reconciled without creating duplicates.

| Step | Required observation and evidence |
| --- | --- |
| Discover | Independently read the authorized organization, enumerate relevant existing document names/folders and Flexible Asset Types, and resolve one exact target or reject ambiguity. |
| Type create | Create a uniquely named disposable type with a minimal required identifier and optional responsibility/owner/review fields; independently read type and field definitions. Record account scope, type ID, URL if supplied, request ID, plan and audit references. |
| Type maintain | Add an optional field and update safe metadata. Independently verify the intended schema and unchanged unrelated definitions. Reject destructive/incompatible changes when instances or references exist. |
| Asset create | Create one disposable asset in the approved organization using that exact type; independently verify each intended value, record ID, organization ID and provider URL if available. |
| Asset update | Change one trait while retaining unrelated scalar and supported reference values. Independently compare retained values and intended updates. Reject stale preimages and unsafe/unrepresentable traits before dispatch. |
| Document create | Create one uniquely named native document in the approved organization/folder. Independently verify its identity, native-document state and applicable metadata. |
| Content update | Use existing section create/update capabilities for document contents; verify raw content by a separate GET. Update the title and verify content and unrelated metadata remain intact. |
| Negative authorization | Prove absent write authority, absent/invalid exact approval, wrong client or organization, changed target, restricted records, and insufficient account-wide schema authority are rejected before mutation. |
| Retry/conflict | Prove duplicate create intent and replayed destructive intent cannot dispatch twice; changed preimage, uncertain provider outcome, or mismatched readback is explicit and fails closed. |
| Asset delete | Bind the exact newly created asset ID and explicit delete intent to the runtime approval. Require a successful provider response, a fresh GET returning genuine 404, and a successful control read proving the access path remains valid. |
| Document delete | Bind the exact newly created document ID and explicit intent. Use the documented collection DELETE with one ID only; verify absence and access-path health independently. Preserve and check child/link impact before dispatch. |
| Field/type cleanup | Delete only explicitly approved disposable definitions after verifying no remaining instances, dependencies or protected references. A real linked record must never be deleted merely to make schema cleanup succeed. Verify the expected absence through independent reads. |
| Regressions | Read existing authorized IT Glue records through unchanged read capabilities; verify live registry names, callable routing, audit evidence, production health, ticket continuity and representative unaffected operations. |

Unit/integration fixtures use synthetic in-memory or temporary local records. Label their evidence **simulated provider**, never live IT Glue. Live acceptance remains pending until recorded actual provider IDs and independent readbacks exist.

Delete approval is per exact target and intent through the existing authority path. The Owner's development authorization does not cause an approval flag or a successful read to manufacture runtime deletion authority. If a multi-call operation partially succeeds, preserve created IDs and mutation evidence, report the partial state, and reconcile before another effect; do not silently retry or clean up unapproved targets.

## Provider limitations and governed alternatives

The [official API reference](https://api.itglue.com/developer/) documents the following constraints:

- Document deletion is a collection operation with an explicit one-ID array, not a documented `DELETE /documents/{id}` operation.
- Flexible Asset PATCH replaces `traits`; safe updates must preserve unrelated values. Expanded Tag read values need the supported write representation. Reject unrepresentable sensitive/Upload values rather than erase them.
- Flexible Asset Type PATCH rejects relationships. Maintain fields through their field-specific endpoints.
- Folder placement is available at document creation; it is not a documented ordinary PATCH field. Any later relocation needs an independently supported governed operation.
- No documented atomic ETag/If-Match, provider idempotency-key, or API restore mechanism was established. Revision/fingerprint preflight, single-dispatch claims and independent readback reduce risk but cannot eliminate an external writer's race between GET and PATCH.

The vendor's [type-maintenance guidance](https://help.itglue.kaseya.com/help/Content/2-using/flexible-assets/how-do-i-edit-delete-disable-or-enable-flexible-asset-types.html) explains that deleting a field permanently removes its values. Preserve existing schemas through additive optional fields or safe metadata edits; when a breaking migration is required, prepare an exact impact-reviewed migration using the same governed capabilities. A type in use or referenced by another type cannot be silently forced away; disabling it through an approved supported metadata operation is a governed alternative where appropriate.

The vendor documents [Activity Log recovery](https://help.itglue.kaseya.com/help/Content/2-using/miscellaneous/restoring-deleted-items.html), but this does not establish reversibility for these API deletions. Do not promise API soft-delete or automatic recovery. A governed human recovery procedure may be used only after verifying that the particular deleted resource is recoverable.

The current writer intentionally rejects deletion when attachment, image, child-document, linked-record or sensitive-trait impact cannot be proven empty. It also rejects unsafe edits to populated or referenced schemas and unsupported sensitive/Upload trait rewrites. These are implementation safety bounds, not claims that the vendor lacks those operations. If such a record must be changed or deleted, preserve it and prepare an exact impact-reviewed operation using supported existing controls; do not report that request as completed or silently remove linked data. This first acceptance uses native text documents and newly created ordinary disposable assets/types within those bounds.

## Evidence required before the release decision

The final image IDs and their preparation evidence are recorded above. The native release/work-package remains unsealed. A missing required value blocks production admission; it is not permission to substitute the branch tip, an old approval, or a guessed rollback.

| Evidence | Current preparation state |
| --- | --- |
| Exact final source SHA and protected ancestry | Engineering source and current-main ancestry recorded in PR #3044; exact candidate projections and images recorded above. Protected-source admission and the final native work-package remain unsealed. |
| Complete production-baseline-to-candidate inventory and scope digest | Bounded source inventories, exact final image IDs and inherited-image Config comparison verified; signed native scope and deployed-container configuration remain unsealed. |
| Exact immutable Runtime/MCP artifact/image digests | Final images above are built and isolated-validated in the existing rootless builder; neither is natively admitted or imported into production. |
| Focused test and existing-read regression evidence | 757 combined local cases and 632 clean-dependency cases remain source evidence. Exact projection evidence was reused; final image file/import, default-off/v5 and invalid-profile checks passed. Current-head source CI remains required. |
| Independent provider-write/security review | Independent implementation/security review completed with identified defects corrected; final MCP/release review found no material defect. This is agent source review, not a human release approval. |
| Installed Root controller closure includes reviewed activation hook | Current native verifier/terminal preflight pass; the finite truthful extension contract is prepared and tested in source. Its trusted installation is blocked by freshly verified `NATIVE_OBJECTIVE_INSTALL_REFRESH_EXACT_PREDECESSOR`; no Root hook or contract was installed. |
| Production-equivalent isolated preproduction evidence | Packaging, import and profile checks passed in disposable, read-only containers without network. Native production-equivalent preproduction and provider-backed acceptance remain pending. |
| Canonical key version and dedicated writer AppRole verification | Protected writer-file custody verified; canonical alias/version and provider mutation permissions still need governed verification |
| Validated AOT forward/reverse boundary and requester grants | AOT mapping present and validated in current readback; effective write grants and execution-time mapping must still pass existing authority checks |
| Rollback source/image/container identity and readiness | Root public component readback and the exact rollback source/image pairs above remained unchanged after image preparation; both rollback images remain available in production and the isolated builder. Native under-lock revalidation and rollback rehearsal remain pending. |
| Exact signed Teams Owner decision | Pending complete immutable release/work-package |
| Provider-backed acceptance and audit references | Pending; no actual disposable IDs recorded here |

The immutable work-package must disclose the existing Runtime and MCP targets, exact source/artifacts/configuration, new delete/account-wide schema authority, credential mounts, organization test boundary, approved test/cleanup effects, expiry, risk, rollback, and bounded retries/recovery/verification. Preserve incident hold, breaker, protection, native release lock, current health and independent admission. One valid unchanged decision covers its disclosed scope; it does not authorize different artifacts or targets.

### Source activation regression evidence

The combined source run passed **757 tests, zero failures/errors/skips**, covering all IT Glue connector tests, provider resource adapters, runtime registration, information authority, J-102 argument binding/replay, MCP client selection and existing generic/Microsoft-group/read/discovery contracts, and the release suites below. One test-runner deprecation warning was emitted; no product test failed. A separate clean scratch environment with only the CI-declared pytest, cryptography and jsonschema dependencies passed **456 IT Glue/orchestration cases plus 176 release cases**. These are overlapping confirmations, not additional distinct acceptance cases. CI workflow triggers now include the new files and preserve existing check names.

The first hosted CI run passed the CRUD cases but exposed two positive release fixtures that depended on the test account being UID 0 or 1000. The correction changes tests only: the two disposable credential paths explicitly model Root ownership while retaining actual mode/type/link/size/inode metadata. An additional UID 1001 negative case checks the unchanged production custody rejection. All **41 targeted activation cases** then passed under a deterministic nonroot-file-ownership simulation. An independent review accepted this correction without changing any production authorization rule. Final hosted results belong to the exact successor PR head; an earlier failed run must not be presented as a successful run.

After reconciling protected main `86905aa9f438c56b234a09d67a68cc120554fb51`, **8 targeted composition/auxiliary-dispatcher cases passed**. Those checks confirm the newly inherited protected finance change while preserving the IT Glue composition. They do not activate the finance dispatcher or establish a new provider acceptance result.

On December 9, the reconciled activation hook passed **176 local source tests** across `test_it_glue_coordinated_release_activation.py`, `test_scoped_backport_coordinated_host.py`, `test_scoped_backport_coordinated.py`, and `test_mail_read_same_image_scoped_release.py`. These tests use disposable files and simulated native facts, without provider calls, Docker activity, or approvals. They cover distinct v4/v5 selection and configuration fingerprints, exact target scope, identical v5 descriptor bytes in both required projections, shared read/write claim storage, unsafe credential-file metadata, duplicate/malformed configuration, conflicting activations/mounts, native argument preservation, and existing mail-read/native release regressions. This pre-commit evidence must be associated with the final reviewed source before release; it is not live admission or provider acceptance.

The MCP selector and existing generic execution/Microsoft group regression suites passed **62 local cases**, including 18 new selector cases. The new cases call the production authority evaluator through the actual MCP execution path and existing approval handoff, using disposable identities/grants and simulated authentication/delivery. They verify exact execute grants, rejection of read-only/missing/other-client grants, preservation of bound clients, account-scoped schema authorization, and selector removal from provider arguments while retaining it in the approval plan scope. They request no real approval and perform no provider mutation.

The supporting activation-contract successor passed **85 focused tests**, with zero failures/skips, across existing controller-upgrade, typed-objective and registered-native-worker suites. Independent security review and a separate execution of the same suites agreed. These are 85 cases, not 170 distinct cases. Coverage includes unchanged repair-profile material, exact source/descriptor/file-type admission, misleading or stripped scope rejection, old-claim denial, original-Teams execution, failed-write rollback, under-lock drift and interrupted original-Teams recovery. Existing hosted native-security CI already selects these suites; no new workflow or approval engine was added.

After finance source reconciliation, **11 changed ordered-pair cases passed**, explicitly covering both cross-pair denials and preserving the original repair-profile hash. The combined IT Glue activation, finance activation, host and mail regression run passed **145 cases**. These are source checks, with no production activation.

The real approval-issuer correction and related shared-approval regression gate passed **191 cases**. A new test uses the actual capability/authority registry, durable SQLite stores, signed Ed25519 callback and continuation worker; only delivery and the final provider boundary are simulated. It verifies selected client and Entra requester origin preservation, unchanged bindings/grants, both unscoped and matching client-bound requesters, and rejection of mismatched clients, invalid registry opt-in, malformed selectors, inactive identities, insufficient grants, and authority revoked before callback or execution.

The separate component rehearsal passed **two actual split-process cases**: generic MCP tool intake through its real retained issuer and durable plan, then an isolated subprocess loading the Runtime projection for the signed callback and continuation worker, with the completed plan independently read back in MCP. Both an unscoped requester and a matching client-bound requester preserved exact client/arguments; repeating the MCP request retained one approval. MCP did not execute a provider action. Only the final Runtime provider boundary was simulated once, with zero real provider/network calls. Product-module origins were asserted under each exact projection. This establishes source-path compatibility, not IT Glue disposable-record acceptance.

After retaining protected #3033 source unchanged, **103 focused native admission and emergency-lineage cases passed**, with zero failures/skips. These exercise the newly combined source against its existing test fixtures. They neither install the lineage correction nor create a successful native predecessor receipt.

## Rollback and completion

Use the existing native rollback to the independently verified original Runtime and MCP images/configurations, preserving all unrelated targets and the read identity. Disable/deactivate only the writer identity/profile through existing controls when required; do not rotate or remove the shared vendor key. Runtime/MCP rollback does not undo provider mutations. Exact known disposable record cleanup remains separately bound to the approved plan and its live preconditions; retain uncertain effects for reconciliation.

Completion requires actual governed document and asset create/update/delete readbacks, authorized type/schema maintenance, negative authority/client tests, audit receipts, live registry visibility, and functioning existing reads. Report source implemented, tested, merged, deployed, and operational as distinct states. A completed deployment without these outcomes is incomplete.
