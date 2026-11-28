# Configurable rollback retention

Owner direction (JES-008, 2026-11-27): use configuration and established
records, not per-release cleanup scripts.

The existing native manager entrypoint has a typed rollback-retention operation.
It takes an already reviewed coordinated release ID, derives the needed slots
from its validated manifest and the live protected desired-state limit, and
uses `config/operations/rollback-retention-v1.json` to select only the
minimum number of eligible historical containers. Policy parameters are data,
not incident-specific code. Invalid/missing configuration fails closed; policy
cannot grant itself production authority or increase the native capacity limit.
The archival policy is unchanged; the separately authenticated reservation
operation below is the only new capacity path.

A historical container must be stopped, old enough, an ordinary timestamped
rollback of a supported service, and have an independently retained same-image,
same-source sibling with equivalent host configuration and bind mounts.
The reviewed policy may permit differences in the saved environment or
image-tag spelling only when the exact original configuration and complete
bounded root filesystem are archived in root-private custody. This does not
make the two original containers identical. A retained sibling and archive do
not restore the removed Docker container ID. Named volumes, recent, unique,
scoped and audit rollback originals are excluded. Active rollback references
deny retirement; accepted audit inventory history is preserved unchanged.

Preflight is read-only with respect to production containers, data, configuration
and authorization. It refreshes only the existing trusted source cache. It
binds actual inventory and IDs, every selected exact original and sibling,
reviewed source/configuration, protected release manifest, root policy,
protected peers and incident hold into one authenticated Owner scope.
Execution reuses the existing Owner verifier and shared production locks.
A root-private approval record and independently readable checksummed archive
must exist before exact non-force removal. No image, volume, bind-mounted
data, live peer, freeze setting, provider write or automatic promotion is
authorized. Native capacity and independent live health must pass afterward.
Root-private receipt records provide exact-scope continuation and verify
an interrupted removal without selecting another target or minting authority.
Never report rollback retention complete from a source-only merge.

The older audit-journal exact historical archival helper is not changed;
its previous pinned bytes and immutable approval evidence remain intact.

## Capacity lifecycle and reservation

Before staging any reviewed release, use the existing native manager entrypoint
with `--rollback-retention --release-id <reviewed-release-id> --assess-capacity`.
This read-only assessment reports the effective limit, occupied/available slots,
release demand and eligible duplicates without exposing saved container environments.
It distinguishes capacity available, duplicate archival available, bounded
reservation review required and a genuine policy-ceiling blocker. A suggested
reservation is not storage admission or authorization.

If duplicate archival cannot meet the reviewed demand, the separate
`--reserve-capacity` mode derives the minimum exact increase from live inventory
and the offer. `config/operations/rollback-capacity-reservation-v1.json` bounds
this operation (initial ceiling 29, with a reviewed 30-slot ceiling for the single-target Teams execution acceptance, at most two additional slots per transaction,
10 GiB minimum free space on both the Docker and archive filesystems). It uses
the same protected-source and CI checks, Owner verifier, release locks, pending
transaction checks, atomic replacement, protected live component readback and
native release admission. Only the stopped rollback container capacity field
in the root-owned effective desired-state policy and its exact dependent
`file_sha256.desired_state` controller pin may change. All existing
containers, images, volumes, data and unrelated settings remain intact.

The exact preflight binds both files' before/after hashes, full normalized
inventory digest, reviewed manifest, source and configuration. `--apply` requires
the exact preflight scope SHA and authenticated Owner decision. An immutable
root-private receipt and both before-images precede the change. Afterward the full installed
controller policy verifier, existing native gate and independent production drift evaluator must pass, and the same
inventory and protected peers must be observed. Otherwise both exact before-images
are restored. `--resume` accepts only an unresolved, still-valid exact approval
and matching before/after images; if interrupted between the two writes, it
first restores the approved pair under native locks. A completed operation
cannot be replayed.

Legacy reservations with a successful immutable receipt but no approved
controller pin update require a separate `--reconcile-capacity-binding
--reservation-source <approved-reservation-source-sha>` exact Owner decision.
It accepts only the previously approved capacity before/after bytes, unchanged
inventory/protected peers, a terminal preceding release and a single stale
controller pin; every unrelated installed hash and reader binding must match.
It changes only that dependent pin, then runs the full native installed-policy
verifier and independent drift guard. Prior receipts and the effective capacity
policy remain unchanged; no application release is approved by this operation.

If the stale legacy pin already caused the scheduled recovery service to fail,
`--recover-binding-fault` adds an explicit maintenance-only scope. It accepts
only the root-recorded failed recovery service fault, its exact current
systemd invocation error and the derived pinned watchdog failure, with fresh
independent evaluation, immutable LKG, all prior evidence and no pending
transaction. It never waives an unrelated fault or changes release admission.
After verifying the exact repaired pin, release the native locks, run the
existing recovery and drift watchdog one-shots and use the existing native
root breaker revalidation. The breaker must independently close and the final
normal native gate and exact scope must pass. If revalidation is interrupted,
retain the verified binding and continue the original approved scope; do not
write a success receipt or reintroduce the known stale pin. No application
containers, rollback artifacts, freeze, or Owner approval records are changed.
The release itself still requires its own approval.

The reviewed ceiling is a bounded headroom decision, not an indefinite increase
or permission to delete unique rollback identities. Future exhaustion must first
be assessed using the existing lifecycle; no automatic ceiling escalation.
Any future archive-and-retire policy for unique originals must prove recoverability
and preserve active rollback references before retirement is admitted. Do not
claim restoration of an original Docker container ID from a filesystem archive.

### Teams execution acceptance headroom

The reviewed Runtime-only acceptance release needs one slot. Live inventory
was 29/29 with zero eligible duplicates; eight historical unique originals
lacked detected active references but their full cold restoration has not
been established. Do not retire them on that basis. To avoid delaying Teams
acceptance for a separate archival development workstream, review a minimum
29-to-30 reservation using the existing two-file authenticated native
reservation transaction. This is bounded temporary headroom, not authorization
to delete originals or indefinitely raise the ceiling. Preserve the live
rollback identities and run full native integrity and independent drift
verification before staging the release. Both the exact reservation and
exact release require their existing independently authenticated evidence;
reviewing this source does not authorize either production action.

### Registry-driven approval release headroom

The generalized approval Runtime-only release has a reviewed exact source
candidate and one required rollback slot. Live inventory was 30/30 with zero
eligible duplicate retirements and 52.9 GiB free Docker storage. Preserve all
existing rollback identities rather than risk an unproven cold restoration.
The reviewed reservation ceiling is 31 for this minimum one-slot reservation;
the existing authenticated native dual-file transaction, disk floors and
independent integrity gates remain required. This is not a permanent solution
to retention exhaustion, automatic authorization to increase limits, or a
permission to remove unique originals. The exact release additionally includes
one-time creation of the private registry approval policy and its initialization
receipt in the existing approval database. The initial policy does not grant
new provider, financial, disruption or production-release authority.

## Verified per-service historical retention (policy 2.0)

The successor policy in `config/operations/rollback-retention-v2.json` retains
at least two independently verified stopped rollback points for each service.
The two newest observed points are also preserved if verification is
incomplete. A verified point must match the exact original container ID,
image, revision and successful root-custodied coordinated release receipt.
The existing native reference scanner continues to protect all unresolved or
otherwise referenced identities. Legacy timestamp-named historical containers
are the first cold-retirement scope; special recovery containers remain
protected pending their own reference-schema reconciliation.

When the verified floor and reference checks permit it, the planner selects
oldest eligible containers in bounded batches, even before capacity is full.
The old aggregate age-only removal path is replaced by an inventory review
signal. The existing native source/approval/lock/health transaction remains
the sole removal port. Existing exact authenticated approval per batch is
unchanged; the policy is not standing authority for unattended deletion.

Before removal, retain the private exact inspect metadata, flattened rootfs
archive and original Docker image archive on the separate archive filesystem.
Verify the original image configuration and layers; containerd OCI-index
identities additionally require the native platform manifest and its exact
compressed layer digests. A disposable stopped Docker reconstruction must
match the complete filesystem contents and metadata (excluding the archive
root entry and timestamps), with no live mounts, no network and no start.
Verify cleanup of those exact test artifacts and seal the receipt. Recheck
the receipt, exact target, retained points, live references and native health
before the existing non-force removal. An interrupted or unknown rehearsal
fails closed; it does not authorize deletion.

Cold archives preserve image/configuration/filesystem recovery material; they
do not recreate the original Docker ID, copy live bind-mounted databases, or
establish historical live-service health. Existing provider/data and recovery
controls govern any later operational restore. No original image or volume is
deleted. The native stopped-container capacity limit is unchanged.

Automatic inventory review is distinct from automatic deletion. Protected
host activation, native post-deployment scheduling and exact Owner-approved
retirement acceptance must be verified in production before claiming the
retention lifecycle operational.

### Historical OCI image depth and failed-attempt reconciliation

The first V2 production batch preserved all original containers: the oldest
MCP Pilot image has 136 verified layer descriptors, exceeding the initial
128-layer assumption. Historical images on the host span 8–151 layers.
The reviewed V2 policy now sets maximum_image_layers to 512 (validated
128–1024). Every layer, configuration identity, OCI descriptor, layer order,
archive byte limit and total decompressed byte limit remains enforced. This
is not a waiver of verification. The original failed archive and exact
signed approval remain immutable.

The same native manager supports --reconcile-failed-retention-source with
an exact earlier protected source SHA, the existing reviewed release ID,
and current exact protected main. Under the normal native lock and health
gates it can append a root-private terminal no-removal result only if the
prior approval is exact, no retirement receipts exist, every original ID
and selected target/sibling configuration is unchanged, and no prior cold
rehearsal object remains. This records a failed attempt, not a successful
retirement or fresh authority. A completed or partially removed batch is
not eligible. The old plan and archive stay immutable; later scans disregard
only the verified aborted plan's historical inventory/intent, retaining all
other independently discovered recovery references. A fresh source and
scope require a new authenticated exact approval before any removal.

### Native post-release retention assessment

The existing coordinated recovery scheduler may assess one completed exact
production release after its terminal verified outcome, current component
readback, fresh native health, verified retained points and protected
reference scan all pass. The optional installed root artifact closure must
pin the existing retention planner, native assessor and reviewed V2
configuration in addition to the current coordinator files. A legacy
closure does not activate the assessor. No new timer, provider permission,
approval signer or deletion path is introduced.

The report is an immutable advisory receipt per release and policy digest
under the coordinator's root-private retention-reviews directory. It lists
the bounded oldest eligible batch, current capacity and retained verified
service floors; it is not a recovery reference or execution authorization.
Unknown, stale or unhealthy state defers review, never relaxes the breaker.
The next actual retirement must revalidate through the existing native
exact-batch preflight, authenticated Owner approval and archive restoration.
No standing deletion permission or capacity increase is conferred.

Production activation requires separately reviewed native installation of
the extended file closure and its updated exact installed policy, followed
by scheduled acceptance. Source-only tests and a previous successful
manual retirement do not establish scheduled activation.

Activation uses the same existing authenticated native engineering manager,
with the typed rollback-retention-scheduler profile and exact current
protected-main candidate and completed release ID. The preflight projects
only the two installed coordinator modules, the existing planner/native
assessor and reviewed V2 policy, and the root installed file-digest closure.
The prior installed source/reader receipt remains the rollback anchor; the
new maintenance source is independently recorded with its exact before and
after bytes. The approved transaction temporarily pauses only the existing
recovery timer and request path, verifies the services are quiescent, uses
the existing exact file replacement and rollback helpers, resumes the
triggers outside the native mutation lock, and verifies the installed
closure. No service/container restart, capacity change, provider write or
removal is in scope. Resume reuses the same immutable approval and refuses
any foreign file identity.

Final acceptance requires a new actual scheduled timer trigger, successful
native recovery unit result, exact sealed advisory report, unchanged
protected components, rollback inventory and clean native health. If the
receipt is delayed, resume the same transaction; never treat installation
alone as scheduled verification.

### Terminal recovery contention

A normal maintenance operation may hold the shared native host transaction
lease when the periodic recovery worker wakes. The observed November 28
failure occurred while attempting to re-read an already verified terminal
release. The controller may report an explicit deferred/no-mutation outcome
only on exact lock-acquisition contention and independently read root-
custodied terminal journal identity. This is not a recovery-success or
health receipt. The existing periodic scheduler retries. Unresolved or
changed journals, untrusted locks and failures inside actual recovery
continue to fail closed; no breaker is closed by this path.
