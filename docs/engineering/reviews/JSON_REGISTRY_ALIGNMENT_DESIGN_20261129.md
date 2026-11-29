# Preserved JSON registry alignment — reviewed source design

Status: source preparation only. This document does not record a live admission,
approval, registry copy, container replacement or operational acceptance.

## Exact existing control path

The separately typed production action is
**ALIGN-EXACT-JSON-REGISTRY-CONSUMERS / json-registry-consumer-alignment-v1**,
under release.production.native.promote@2.0.0, component coordinated-release.
It uses the existing Root reviewed offer, original signed Owner claim, fixed
executor, release mutex, terminal receipt and canonical plan completion. It accepts
no caller database, SQL, path, image, environment, executable or payload.

The domain is tools/owner_objective_json_registry_alignment.py. Shared routing
is supplied by the existing Root worker and independently admitted action
catalogue. Source support does not create that admission. Older boundaries reject
the action. Equal candidate and rollback source revisions are allowed only for
this explicit configuration/data profile; consumer images remain unchanged.

## Fixed projection and preserved state

| Item | Exact behavior |
| --- | --- |
| Original registry | /var/lib/jason/openclaw/json-playbooks.sqlite3 |
| Shared registry | /var/lib/jason/governed-ticket-shared/json-playbooks.sqlite3 |
| Consumers | jason-runtime, jason-mcp-pilot, jason-pmv4-ticket-core |
| Configuration | Set only JASON_JSON_PLAYBOOK_DB to the shared registry; declare the existing deployer's exact source/audit-label projection |
| Images | Preserve each exact existing image and its original JASON_SOURCE_REVISION; historical missing revision labels are allowed, conflicting labels are denied |
| Work/promotion stores | Preserve the existing shared files, inodes, settings and mounts |
| Authority and policies | No grants, provider credentials, policy publication, playbook lifecycle or promotion effects |
| Before/after inventory | Bind exact container IDs/images/config fingerprints, original labels, canonical files, independent boundary, protected files/peers, active freeze and journal producers |
| Storage bounds | Fixed source/destination, strict UID1000/mode0600/no aliases, complete database at most 256 MiB; destination and private Root staging must share a filesystem for atomic no-replace publication |

The shared destination must be absent. All three consumers already need the
existing narrow shared-directory mount. This action does not mount the broader
OpenClaw state directory into Ticket Core.

## Data preservation and cutover

A complete logical digest covers every table, row multiplicity, rowid where
applicable, table metadata, schema objects, SQLite sequence state and relevant
database properties. Unknown ordinary tables are preserved. Unsupported virtual
tables, incomplete journals, unsafe custody or unverifiable schemas deny review.
Nonempty WAL uses SQLite's WAL-aware read-only mode and the existing index,
never immutable=1. When WAL is absent or empty, a bounded private main-image
snapshot prevents SQLite's read-only opener from creating canonical WAL/SHM
sidecars. Exact image and complete-family checks before and after reject any
concurrent commit or missing WAL data. Private scratch is removed after use.

After the original exact claim is retained, the shared
RetainedJournalAdmission adapter pauses new governed requests, drains original
outcomes and fences a fresh failed Ticket Core scan from the same exclusive
owner. Root retains that fence before the exact child stop. All three writers
stop before the copy.

The existing UID1000 data owner creates a complete SQLite backup, including
committed WAL data. Root retains an immutable closed snapshot and the full
logical proof before a Linux atomic no-replace rename publishes the destination.
The published image is produced through SQLite backup. Filesystem copying is
limited to closed retained images and the verified no-WAL private read snapshot;
it is never used to omit a live database's committed WAL.

The existing deploy_live_container helper clones each unchanged image through
its typed group lifecycle ports. The original containers remain available,
stopped, under deterministic scope-bound rollback names. Root independently
checks each exact replacement and the shared adapter re-probes the actual
segmented journal producers before restoring admission.

## Actual verification and prerequisite order

Readiness here means configuration and storage alignment. It requires the same
approved images, exact projected configuration, normal existing health, the actual
process's registry environment, the mounted canonical inode, complete read-only
database integrity and the existing kernel-verified Ticket Core lock owner.

Runtime and MCP must pass their real settings parser for the fixed destination.
The exact legacy Ticket Core source
13917410bb0ea1d5d37a314b3a3f131d416bf154 has no registered_json_shadow_registry
field or JASON_JSON_PLAYBOOK_DB parser. Reordering the existing releases does not
resolve this: the Ticket Core image-release profile already requires registry
alignment. Alignment therefore recognizes one explicit storage/configuration-only
legacy contract, restricted to that exact Ticket Core source revision and installed
composition.py SHA256
12f837359df38d17788dea195efbb1790a6727abd40e8e4d22a6c240cbf2d5ff.

The read-only probe uses standard-library file/AST inspection, not a fresh
application or settings instance. Root verifies those installed bytes against the
exact source blob and proves that source is an ancestor of the already admitted
review candidate. The probe targets the exact container ID and compares its
image, complete configuration, source, PID and start identity before and after.
The signed scope and complete Owner summary name Ticket Core as a registry
nonconsumer until its separate reviewed image release. Every other missing-parser
source, including Runtime/MCP, remains denied. A legacy revision cannot instead
be presented as a parsing consumer.

After cloning the same image, the actual lock-owning child must still prove its
exact registry environment, canonical mounted inode and unchanged source contract.
The durable result retains explicit nonconsumption, and rollback restores the
same original limitation without implying that the old process loaded a registry.
Neither a current nor historical result can discard that limitation or turn it
into readiness. Actual JSON registry/policy consumption and normal worker scan
readback remain mandatory in the separately reviewed Ticket Core image release.
No playbook becomes operationally accepted through this compatibility path.

The practical sequence is:

1. Put compatible reviewed Runtime/MCP images in place through the existing
   coordinated release path if their current images lack the pure registry
   settings contract.
2. Separately prepare, review and approve the initial schema-3 independent
   boundary admission for these exact production profiles. This source snapshot
   does not yet include that first-admission installer. Ordinary refresh, the
   schema-3 successor, or a consumed enrollment receipt cannot supply it.
3. Review and approve this exact registry alignment.
4. Separately review and approve the Ticket Core image/read-only-policy-mount
   release, which proves actual policy loading and normal worker scan behavior.
5. Separately approve exact selection publication, lifecycle and promotion
   transitions, then verify the original operational acceptance criteria.

## Recovery and rollback

All effects stay under the original retained signed claim and held shared release
lock. Recovery does not dispatch a new forward cutover or extend approval time.

Before rollback, admission is paused and drained again and the exact executing
Ticket Core child is fenced. All three writers stop. The inactive original
registry must still match its retained quiescent state. Any foreign source,
container, policy, mount, file identity or destination state holds recovery.

A newly created Ticket Core process that fails during startup can be removed
only while the original retained cycle was continuously blocked with zero
reservations. A running replacement must obtain its own fresh failed-scan fence.
The original clone intent, exact replacement identity and predecessor fence are
required. This exception never applies after admission resumed.

Rollback snapshots the **latest** canonical destination, including writes made
after cutover, and retains an immutable Root copy before a restore intent. SQLite
backup restores that latest state into the original inode. An interrupted restore
may resolve only to the retained before state or the exact latest state; an
unrelated third state is never overwritten.

After exact restoration and durable proof, cleanup removes only this operation's
owned destination family. The immutable latest snapshot remains. Original
containers resume with their original IDs and settings, then admission and actual
original-process health/storage are verified.

If the originals already resumed before a response was lost, recovery recognizes
the retained restore proof and never recopies the old snapshot over their later
writes. A durable successful forward receipt similarly leads only to historical
canonical completion, not a new rollback.

## Isolated verification

tools/tests/test_json_registry_preservation.py uses a real staged registry with
multiple immutable versions, activation/lifecycle rows, additional tables,
triggers, indexes, a view, blobs, Unicode, sequences and committed WAL data.

tools/tests/test_owner_objective_json_registry_alignment.py exercises the real
Root signed claim/store, domain dispatcher, host transaction, data-owner port,
SQLite backups and retained recovery, with private Docker/process boundaries and
the shared real journal adapter over a private journal. It includes exact
same-image projections, consumer drift, partial group stops, publication/restore/
cleanup response loss, approval expiry, later-write preservation, actual private
process environment/inode evidence and arbitrary data-port argument denial.

tools/tests/test_json_registry_legacy_ticket_core.py also reads the real immutable
legacy composition blob from repository history and exercises the exact source
pin, absence of the parser, process/source drift, misapplied legacy contracts,
signed queue execution, canonical-data preservation, rollback, historical receipt
integrity and recovery without redispatch after expiry. This requires complete Git
history in the source gate; it does not fetch or compose a live application.

Final executed commands, source hashes, XML and logs are retained separately in
the engineering evidence archive. Passing source tests do not establish live
admission, deployment, policy consumption or operational acceptance.

### Executed source gate

The coherent two-module gate passed **43 tests, zero failures and zero skips**
in 24.99 seconds after merging shared dependency
2063377f067c1df967979d5a06ebfe55bc5d87e6. This includes ten real SQLite
preservation cases and 33 signed-host, process, settings and boundary cases.
Evidence is retained at
/srv/jason/archive/engineering-artifacts/json-registry-alignment-20261129.43_qt3h0
(coherent-final.log, coherent-final.xml and coherent-final-command.json).
Earlier development-overlay runs are explicitly labeled and are not the final gate.

### Actual data-owner credential boundary

The earlier 43-case gate substituted the data-owner UID for its unprivileged
fixture and therefore did not prove access beneath the real Root-only ledger
ancestors. A separate real UID0-to-UID1000 observation reproduced two failures:
absolute cwd metadata lookup was denied, and SQLite canonicalized a relative
snapshot name into an inaccessible absolute path.

The correction keeps the original Root-private staging location, mode0700
ancestors, UID1000 working directory and atomic same-filesystem publication.
Directory metadata and fsync use the inherited relative cwd. SQLite first creates
a complete, closed, no-sidecar backup in a private UID1000 temporary directory.
The existing logical/family proof verifies that image before a bounded relative
file-descriptor copy into the retained working snapshot. The byte count, inode,
image hash and complete snapshot proof are checked again; empty or interrupted
copies cannot become publication authority. Restore reads its retained image
through the existing guarded reader and continues to preserve the original inode.
The live source remains on the WAL-aware reader whenever committed WAL exists.

The fixed data port also uses the existing journal writer lifetime boundary:
a direct UID1000/GID1000 child, no supplementary groups, the existing parent-death
guard, and the held existing journal serialization descriptor for every mutating
operation. Recovery reacquires that descriptor under the original claim without
arming or resuming admission. Timeout or interruption kills the process group
and joins the writer before control returns. Read-only evidence does not acquire
mutation authority. No new executor, approval mechanism, directory permission,
operation, scope or production admission is introduced.

Three real-credential regression cases exercise the unchanged data port against
private paths: full capture/publication/latest-write restoration below Root-only
ancestors, death of the actual mutating child with its exact Root parent while it
owns the inherited lock, and timeout kill/join before recovery may proceed.
They run in the existing disposable UID0 gate; unprivileged host runs explicitly
exclude them and cannot stand in for their result.

The corrected coherent gate passed **43 tests, zero failures or skips** (three
actual-UID cases deliberately deselected) in 24.30 seconds. The separate pinned,
network-disabled disposable UID0 container then passed **all three actual-UID
cases, zero failures or skips**, in 8.94 seconds. Together these verify 46 distinct
cases. The independent reviewer accepted both corrected code paths and checked
the source/test hashes before and after the credential-boundary run. Commands,
logs, JUnit and source hashes are retained at
/srv/jason/archive/engineering-artifacts/json-registry-uid-correction-20261129.1k8iy9vk.
These are source/private-fixture results, not production acceptance.

### MCP readiness without a Docker healthcheck

The actual MCP container is running without a configured Docker HEALTHCHECK or
State.Health. Its existing fixed loopback HTTP route returns the application
readiness response. Registry review and resumed-consumer verification use the
shared fixed MCP readiness helper from owner_objective_authority_enrollment:
HTTP200 on port8000 /healthz, a bounded JSON response with the expected service,
MCP path, mode and consistent capability fields, and unchanged exact container
ID/image/configuration/PID/start time around the probe. The probe executes inside
the exact inspected container ID. Restart polling reuses the existing deployment
helper and then requires the complete shared response/identity proof.

Runtime and Ticket Core continue to require their configured Docker healthchecks.
No container healthcheck, environment, image, mount, approved effect or admission
is added or changed by this compatibility correction. This proves the existing
MCP application is ready; registry settings and canonical data/process identity
remain separately verified by the existing storage proof.

With shared helper commit7b5a6f5c integrated, the coherent registry/SQLite gate
passed **68 tests, zero failures or skips**, in 28.90 seconds. Its three actual-UID
cases were deliberately deselected because they were separately verified for the
preceding credential correction; the final aggregate UID0 gate remains distinct.
The new tests cover both real MCP response modes without Docker health,
malformed/duplicate/oversized/unready responses, current container/image/process/
configuration drift, fixed HTTP status/body bounds and preservation of Runtime
and Ticket Core Docker-health requirements. Independent review accepted the
shared-helper wiring. Final command/source hashes, log and JUnit are retained at
/srv/jason/archive/engineering-artifacts/json-registry-mcp-health-20261129.rsrkml9x
(coherent-health-command.json, coherent-health.log and coherent-health.xml).
The earlier focused run used the local precursor helper and is not the final
shared-helper gate. Production configuration and source admission remain unchanged.


### Exact legacy Ticket Core compatibility verification

The affected source gate for the exact old-source compatibility correction passed
97 tests, with zero failures/errors and three existing UID0-only credential tests
reserved for the separate privileged gate. The new compatibility module contributes
29 passing cases. Its full production-path Owner impact is 721 of the existing
800-character limit with 24 versions and three registry tables; no scope values
are truncated.

The unchanged fixed standard-library probe also ran in a disposable container
from the exact old image a949be281262b94da02c7438f7a2cd97521d83749a8e27f0c01768b3d0353185,
with network disabled, a read-only root filesystem, UID1000, no capabilities and no
production mounts. It reproduced the exact legacy composition hash above and
reported a null parsed registry destination and explicit nonconsumption. No
application was composed and no production container was changed. Local ancestry
checks bind the legacy source to both independently verified public main
ad0996735cb8d2ae609bde3eb5b76e162edbbc64 and the frozen source baseline
214159d247c1fbcead2ea5a5996a724e414325ab.

Commands, exact source hashes, XML, logs, the real-image proof and complete
Owner presentation are retained in
/srv/jason/archive/engineering-artifacts/json-registry-legacy-tc-20261129.zteqkc5u.
The evidence describes source compatibility and isolated verification only.
