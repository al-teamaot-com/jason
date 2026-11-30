# Registered Offline Context source verification

## Section Goal and scope

Connect the full existing offline-ticket context augmentation to the normal registered JSON ticket worker, including classification, bounded active witness, ten-minute/material-change lifecycle and independently verified internal-note append. This is source verification with synthetic provider transport. It is not provider-connected acceptance or production execution authority.

The immutable successor is `offline_ticket_context_augmentation@0.1.0-migration.4`, fingerprint `7882908a375158f7111795aaf5cb45d7402bae0ef8eb1d7f1c108fc5844ab1dc`. The former migration.3 read-only candidate is retained unchanged as a test fixture; existing staged versions and their historical evidence are not rewritten.

## Existing runtime and behavior

The current normal queue, registered ticket dispatcher, reviewed selection/legacy hold, immutable registry, version promotion, real request factory, governed ports, work store and maintenance cadence remain the execution path. No scheduler, provider identity, approval engine or standalone execution endpoint is added. Technician-owned tickets can receive context without taking an active work slot or changing their lifecycle or assignment.

The JSON graph declares the exact ticket/CI/endpoint reads, optional company-bound DEB lookup, bounded same-site discovery, conditional exact peer refresh, at most one static `Get-NetIPConfiguration` witness and the internal-note action. The existing classifier and canonical Technical Review renderer determine the five site states and material fingerprint. Fresh queue source version is compared with the current authoritative ticket; changed policy, activation, promotion, client or identity prevents a new action.

A complete peer inventory is bounded to 1,000 records. Every returned identity is checked against the exact site, with client tags checked when present; the first 20 records are the existing legacy witness sample. Only this sample permits peer refresh, and only an exact online fixed server can receive the one bounded read-only witness command. The real connector normalization uses `site_id` and omits role/online; source tests exercise that shape and the resulting exact reads. Mobile devices never prove site availability. Optional unavailable evidence is represented as uncertainty; foreign or contradictory identities fail closed.

At this November 29 source checkpoint, the JSON active-witness attempt followed the canonical playbook's explicit one-command limit, while the historical Python loop could try further online servers after failure. The same-fixture results below did not claim equivalence for that historical limit violation. The [November 30 canonical-conformance correction](../../../engineering/reviews/OFFLINE_WITNESS_CANONICAL_LIMIT_20261130.md) makes the legacy loop consume its one attempt before the provider call, including failure or empty output. The JSON candidate remains unchanged.

The existing augmentation store supplies the ten-minute recheck and immediate source-version change path. Required-read failures are remembered and throttled. Material equality avoids a new note. A zero action budget leaves a fresh intent unclaimed and eligible for the next normal tick. A changed classification that later returns to an earlier classification may append a new note while preserving the original history.

## Generic append-note proof and recovery

The existing managed-note checkpoint and original claim/recovery mechanism are reused. The generic append projection stores the complete bounded same-title note-ID/hash baseline and the exact source-version/classification/material fingerprint. It permits only an internal note create (`noteType=3`, `publish=2`) with the reviewed title, exact ticket/client, creator and body.

Preflight requires the unchanged ticket lifecycle and unchanged baseline. Independent post-write readback requires every baseline ID/hash to remain unchanged, exactly one new same-title ID, the exact Jason creator/body/visibility and the matching provider receipt ID. Zero new IDs, multiple new IDs, deletion, replacement, changed baseline or receipt mismatch cannot authorize replay. Pagination uncertainty prevents treating a partial note list as proof.

Original uncertain intents are reconciled before cadence or fresh eligibility, including after Execute promotion expiry while original claim and current Observe authority remain valid. Recovery binds the original immutable version, activation and reviewed selection and does not insert a new claim. An existing verified receipt can repair the ordinary fingerprint/cache after an interruption. A verified note later changed externally is a conflict rather than permission to overwrite or silently adopt it.

## Source evidence

`implementation/runtime_service/tests/test_json_offline_context_worker.py` exercises the actual worker tick and actual composition with the real request factory, private SQLite authority/grants, immutable registry, promotion and checkpoint stores. Only provider transport is synthetic. No authorization guard is disabled.

The affected run passed 505 cases with zero failures or errors, including all 60 offline worker cases, the shared bridge and Activity/GPT worker regressions, and the changed all-19 schema/matrix/generator gates. Four pre-existing structural-draft parameterizations are empty because all 19 entries now have detailed candidates; they were skipped and are not counted as passing. Six of the offline cases compare real legacy and JSON execution on the same synthetic input, with exact note payload, material fingerprint and classification equality for all five site states plus a larger inventory. A subsequent focused run passed 10 cases, including the added full-page DEB regression and the same-fixture comparisons. A full 100-row DEB page is now unknown rather than proof of unique asset selection. Exact commands, source hashes, logs and JUnit are retained in:

`/srv/jason/archive/engineering-artifacts/json-offline-worker-tests-20261129.ch8o19kc/`.

Independent review added raw DEB pagination coverage: short pages with continuation aliases, nested pagination, contradictory totals, malformed metadata or a later-page indicator remain optional unknown evidence. No extra page is fetched. The full normal-worker suite then passed 76 cases with zero failures or skips, including a positive explicitly complete metadata case. The review run is retained as `deb-pagination-review.*` in the same evidence directory.

The existing all-19 matrix and source CI now include the full worker tests alongside the historical read-only tests. Source maps and the acceptance ledger are regenerated by the existing deterministic generators.

## Remaining operational acceptance

The exact source must reach the real executing worker, including the separately hosted Ticket Core, through its reviewed release path. Its effective loaded selection and legacy hold must be independently read back. An exact current JSON version/activation, finite Owner promotion and appropriate client-scoped provider grants remain prerequisites.

Controlled provider-connected acceptance must then demonstrate identity/evidence collection, authoritative internal-note append/readback, cadence and source changes, legacy isolation, and persisted restart/no-duplicate behavior. No live provider call, registry activation, promotion, grant or acceptance bit was changed by this source work. The all-19 operational acceptance count remains zero.
