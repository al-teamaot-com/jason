"""Reusable exact-scope archive action for the existing native release entrypoint.

Policy is supplied by protected versioned configuration. The requested capacity
comes from the existing reviewed coordinated release offer, never a shell command
or caller-selected container. Use the existing Entra verifier, native release
locks, source attestation, readback and root-private receipt custody. This
operation is maintenance, not approval or promotion of the application release.
"""
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tarfile
import tempfile

INSTALL = Path("/usr/local/lib/jason/scoped-backport")
LEDGER = Path("/var/lib/jason-owner-release/rollback-retention")
ARCHIVE_MOUNT = Path("/srv/jason/archive")
ARCHIVE = ARCHIVE_MOUNT / "governed-audit/retired-rollback-containers"
DESIRED = Path("/etc/jason/release-readback-recovery/production-desired-state.json")
NORMAL = Path("/etc/jason-owner-release/normal-release-policy")
MANAGER = Path("/var/lib/jason/openclaw/release-manager")
AUDIT = Path("/var/lib/jason-audit-journal")
DOCKER = "/usr/bin/docker"
ACTION = "ARCHIVE-EXACT-HISTORICAL-ROLLBACK-CAPACITY"
# Exact Owner binding is independently enforced by the existing native issuer.
# Use the one current bound identity throughout prior/current transactions.
OWNER_OID = "bee80bdc-ffb0-4c50-b453-c09d4d411f5f"
CONFIG = "config/operations/rollback-retention-v1.json"
CONFIG_V2 = "config/operations/rollback-retention-v2.json"
RESERVATION_CONFIG = "config/operations/rollback-capacity-reservation-v1.json"
RESERVATION_ACTION = "RESERVE-EXACT-ROLLBACK-CAPACITY"
RESERVATION_LEDGER = Path("/var/lib/jason-owner-release") / "rollback-capacity-reservations"
BINDING = Path("/etc/jason-owner-release/scoped-backport-coordinated-installed.json")
SCHEDULER_LEDGER = Path("/var/lib/jason-owner-release/rollback-retention-scheduler")
BINDING_ACTION = "RECONCILE-EXACT-ROLLBACK-CAPACITY-BINDING"
BINDING_LEDGER = Path("/var/lib/jason-owner-release") / "rollback-capacity-bindings"
OWNER_RECORDS = Path("/var/lib/jason-owner-release")
REFERENCE_ROOTS = (
    MANAGER/"records", MANAGER/"protected-readback",
    Path("/var/lib/jason-scoped-backport/transactions"),
    Path("/var/lib/jason-scoped-backport/coordinated/transactions"),
    Path("/var/lib/jason-scoped-backport/coordinated/offers"),
    Path("/var/lib/jason-catalog-scoped-promotion/transactions"),
    Path("/var/lib/jason/independent-component-release/releases"),
    OWNER_RECORDS, AUDIT/"private", AUDIT/"control",
)
HEX = re.compile(r"[0-9a-f]{64}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")


def need(ok, reason):
    if not ok:
        raise PermissionError("ROLLBACK_RETENTION_NATIVE_" + reason)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else canonical(value)).hexdigest()


def now():
    return datetime.now(timezone.utc)


def read(path, *, private=False, maximum=16_000_000):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        m = os.fstat(stream.fileno())
        need(stat.S_ISREG(m.st_mode) and m.st_nlink == 1 and 0 < m.st_size <= maximum,
             "RECORD_CUSTODY")
        if private:
            need(m.st_uid == m.st_gid == 0 and stat.S_IMODE(m.st_mode) == 0o400,
                 "PRIVATE_RECORD_CUSTODY")
        raw = stream.read(maximum + 1)
        after = os.fstat(stream.fileno())
        need(len(raw) == m.st_size and (m.st_size,m.st_mtime_ns) ==
             (after.st_size,after.st_mtime_ns), "RECORD_CHANGED")
    return raw


def private_directory(path, native, *, create=False):
    if create and not os.path.lexists(path):
        path.mkdir(mode=0o700)
        native["sync_dir"](path.parent)
    m = path.lstat()
    need(not path.is_symlink() and stat.S_ISDIR(m.st_mode) and
         m.st_uid == m.st_gid == 0 and stat.S_IMODE(m.st_mode) == 0o700,
         "PRIVATE_DIRECTORY_CUSTODY")


def immutable_record(native, path, value):
    raw = canonical(value)
    if os.path.lexists(path):
        need(read(path, private=True) == raw, "EXISTING_RECORD_CHANGED")
    else:
        native["write"](path, raw, 0o400)


def all_stopped(command, prefixes):
    need(isinstance(prefixes, list) and prefixes and len(prefixes) == len(set(prefixes))
         and all(isinstance(x,str) and re.fullmatch(r"jason-[A-Za-z0-9_.-]+-rollback-[A-Za-z0-9_.-]*",x)
                 for x in prefixes), "NATIVE_PREFIX_POLICY")
    lines = command([DOCKER,"ps","-a","--filter","status=exited","--format","{{.Names}}"]).decode().splitlines()
    need(len(lines)==len(set(lines)) and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*",x)
                                           for x in lines),"STOPPED_INVENTORY")
    names=sorted(x for x in lines if x.startswith(tuple(prefixes)))
    rows = json.loads(command([DOCKER,"inspect","--type","container","--size",*names])) if names else []
    need(sorted(r["Name"][1:] for r in rows)==names and
         len({r["Id"] for r in rows})==len(names) and
         all(HEX.fullmatch(r["Id"]) for r in rows),"EXACT_INVENTORY")
    return names, {r["Name"][1:]:r for r in rows}


def verified_rollback_points(host_module, policy):
    """Root-custodied successful coordinated receipts; no caller asserts verification.

    Protect historical references independently. A retained point need not be
    an eligible retirement target. A receipt must bind the actual old component
    ID, image, revision and exact successful terminal transaction.
    """
    if policy["schema_version"] != "2.0":
        return None
    folder = host_module.PRIVATE / "offers"
    transactions = host_module.PRIVATE / "transactions"
    host_module.trusted_directory(folder)
    host_module.trusted_directory(transactions)
    points = {}
    for path in sorted(folder.glob("release-*.json")):
        need(re.fullmatch(r"release-[0-9a-f]{16}\.json", path.name), "VERIFIED_OFFER_NAME")
        offer = host_module.validate_staged_offer(host_module.root_json(path,max_size=2_000_000))
        manifest = offer["manifest"]
        need(path.stem == manifest["release_id"], "VERIFIED_OFFER_ID")
        jpath = transactions / path.name
        if not jpath.exists():
            continue
        journal = host_module.root_json(jpath,max_size=2_000_000)
        need(journal.get("release_id") == manifest["release_id"]
             and journal.get("manifest_sha256") == digest(manifest)
             and journal.get("scope_sha256") == manifest["scope_sha256"], "VERIFIED_JOURNAL_SCOPE")
        if (journal.get("status") != "outcome_recorded"
                or journal.get("outcome") != "production_components_verified"
                or journal.get("mutation_attempted") is not True):
            continue
        for target in manifest["targets"]:
            role = target["name"]
            expected = {"container_id":target["rollback_container_id"],
                "image_id":target["rollback_image"],"revision":target["rollback_revision"]}
            need(journal["original_components"].get(role) == expected,
                 "VERIFIED_ORIGINAL_COMPONENT")
            proof = {"role":role,"image":expected["image_id"],"revision":expected["revision"],
                "receipt_sha256":digest({"offer":offer,"journal":journal})}
            old = points.get(expected["container_id"])
            need(old is None or all(old[k]==proof[k] for k in ("role","image","revision")),
                 "VERIFIED_POINT_CONFLICT")
            points[expected["container_id"]] = proof
    return points


def verified_kwargs(host_module, policy):
    points = verified_rollback_points(host_module, policy)
    return {} if points is None else {"verified_points":points}


def completed_historical_retained_sibling(path, target, fields):
    """Classify only exact, terminal, sealed prior retention sibling proofs.

    This is a *proposal for a fresh Owner-authorized cold-archive successor*,
    never an exemption to a live rollback, unresolved action, or foreign
    recovery reference. Original approvals/receipts are left byte-identical.
    """
    prefix = ("scope.plan.retirements.[].retained_siblings.[].",
              "retirement.retained_siblings.[].")
    allowed = {pre + field for pre in prefix for field in ("id", "name")}
    if not (fields and set(fields) <= allowed and path.is_relative_to(LEDGER)):
        return None
    parts = path.relative_to(LEDGER).parts
    if (len(parts) != 3 or not SHA.fullmatch(parts[0])
            or not re.fullmatch(r"release-[0-9a-f]{16}", parts[1])
            or (parts[2] != "approval.json" and not re.fullmatch(r"[0-9a-f]{64}\.json", parts[2]))):
        return None
    record = path.parent
    if not (record / "approval.json").is_file() or not (record / "result.json").is_file():
        return None
    approval_raw = read(record / "approval.json", private=True)
    result_raw = read(record / "result.json", private=True)
    approval = json.loads(approval_raw)
    result = json.loads(result_raw)
    scope = approval.get("scope", {})
    retirements = scope.get("plan", {}).get("retirements", [])
    need(approval.get("scope_sha256") == digest(scope)
         and scope.get("action") == ACTION
         and scope.get("policy", {}).get("candidate_sha") == parts[0]
         and scope.get("release_id") == parts[1]
         and approval.get("owner_oid") == OWNER_OID
         and result.get("scope_sha256") == approval["scope_sha256"]
         and result.get("status") == "historical_rollback_capacity_verified"
         and result.get("removed") == len(retirements) and bool(retirements),
         "HISTORICAL_SUCCESSOR_TERMINAL_CUSTODY")
    matched = []
    for retirement in retirements:
        predecessors = retirement.get("retained_siblings", [])
        if not any(isinstance(v, dict) and v.get("id") == target["id"]
                   and v.get("name") == target["name"]
                   and v.get("image") == target["image"]
                   and v.get("revision") == target["revision"]
                   for v in predecessors):
            continue
        old = retirement["target"]["id"]
        need(HEX.fullmatch(old) and old != target["id"]
             and retirement["target"].get("role")==target["role"]
             and retirement["target"].get("image")==target["image"]
             and retirement["target"].get("revision")==target["revision"],
             "HISTORICAL_SUCCESSOR_PREDECESSOR")
        receipt_file = record / (old + ".json")
        need(receipt_file.is_file() and not receipt_file.is_symlink(),
             "HISTORICAL_SUCCESSOR_PREDECESSOR_RECEIPT_MISSING")
        receipt = json.loads(read(receipt_file, private=True))
        need(receipt.get("scope_sha256") == approval["scope_sha256"]
             and receipt.get("status") == "archived_and_retired"
             and receipt.get("retirement") == retirement
             and HEX.fullmatch(receipt.get("archive_receipt_sha256", "")),
             "HISTORICAL_SUCCESSOR_ARCHIVED_PREDECESSOR")
        matched.append({"archived_predecessor_id": old,
                        "retirement_receipt_sha256": digest(read(receipt_file, private=True))})
    if not matched:
        return None
    if path.name != "approval.json":
        prior = json.loads(read(path, private=True))
        need(prior.get("status") == "archived_and_retired"
             and prior.get("retirement") in retirements
             and path.stem == prior["retirement"]["target"]["id"]
             and any(v["archived_predecessor_id"] == path.stem for v in matched),
             "HISTORICAL_SUCCESSOR_EXACT_RECEIPT")
    return {"record": str(path), "record_sha256": digest(read(path,private=True)),
            "approval_sha256":digest(approval_raw),"result_sha256":digest(result_raw),
            "fields":sorted(fields),"archived_predecessors":matched}


def exact_scheduler_recovery_reference(path, target, fields, current_record, binding):
    """The verified recovery scope may refer to itself, not to a new dependency.

    Only the two exact identity fields in a Root-custodied, signed maintenance
    approval that binds this same immutable pending retirement are metadata.
    Prior unsuccessful maintenance attempts can carry the same binding, but
    confer no retirement authority. Fresh planning and foreign/operative
    references are never exempted. The caller separately verifies the current
    installed executor and original approval under the native release lock.
    """
    if (binding is None or current_record is None
            or sorted(fields) != ["scope.approved_inflight_retention.target_id",
                                  "scope.approved_inflight_retention.target_name"]
            or not path.is_relative_to(SCHEDULER_LEDGER)
            or not current_record.is_relative_to(LEDGER)):
        return False
    parts=path.relative_to(SCHEDULER_LEDGER).parts
    old_parts=current_record.relative_to(LEDGER).parts
    if (len(parts)!=3 or len(old_parts)!=2 or parts[2]!="approval.json"
            or not SHA.fullmatch(parts[0]) or not SHA.fullmatch(old_parts[0])
            or not re.fullmatch(r"release-[0-9a-f]{16}",parts[1])
            or parts[1]!=old_parts[1] or parts[0]==old_parts[0]
            or binding.get("original_source_sha")!=old_parts[0]
            or binding.get("target_id")!=target["id"]
            or binding.get("target_name")!=target["name"]):
        return False
    for directory in (SCHEDULER_LEDGER,path.parent.parent,path.parent,
                      LEDGER,current_record.parent,current_record):
        private_directory(directory,{})
    original=json.loads(read(current_record/"approval.json",private=True))
    old=original["scope"]
    old_retirements=old.get("plan",{}).get("retirements",[])
    if (os.path.lexists(current_record/"result.json")
            or original.get("owner_oid")!=OWNER_OID
            or original.get("scope_sha256")!=digest(old)
            or original["scope_sha256"]!=binding.get("original_scope_sha256")
            or digest(original)!=binding.get("original_approval_sha256")
            or old.get("action")!=ACTION or old.get("release_id")!=parts[1]
            or old.get("policy",{}).get("candidate_sha")!=old_parts[0]
            or old.get("manifest_sha256")!=binding.get("manifest_sha256")
            or len(old_retirements)!=1 or old_retirements[0].get("target")!=target
            or not 0<=(now()-datetime.fromisoformat(original["approved_at"])).total_seconds()<=28800):
        return False
    approval=json.loads(read(path,private=True))
    scope=approval["scope"]
    return (approval.get("owner_oid")==OWNER_OID
            and approval.get("scope_sha256")==digest(scope)
            and scope.get("schema_version")=="1.0"
            and scope.get("action")=="INSTALL-EXACT-POST-RELEASE-RETENTION-REVIEW"
            and scope.get("policy",{}).get("candidate_sha")==parts[0]
            and scope.get("release_id")==parts[1]
            and scope.get("manifest_sha256")==old["manifest_sha256"]
            and HEX.fullmatch(old.get("release_scope_sha256", "")) is not None
            and scope.get("release_scope_sha256")==old["release_scope_sha256"]
            and scope.get("approved_inflight_retention")==binding
            and scope.get("existing_review_upgrade") is True
            and scope.get("rollback_authorized") is True
            and all(scope.get(flag) is False for flag in (
                "queue_cutover","production_release_approved","provider_writes",
                "retirement_authorized","standing_authority","runtime_or_mcp_restart_allowed")))


def exact_aborted_scheduler_reference(path, target, fields):
    """A sealed no-removal outcome terminates only its exact maintenance link.

    This is not permission to retire anything. A fresh historical-successor
    plan must independently select the actual stopped target, verify the
    retained points and predecessor archives, obtain new Owner consent and
    perform its own cold restore. Pending, foreign and completed-removal
    approvals are not classified by this path.
    """
    if (sorted(fields) != ["scope.approved_inflight_retention.target_id",
                           "scope.approved_inflight_retention.target_name"]
            or not path.is_relative_to(SCHEDULER_LEDGER)):
        return False
    parts=path.relative_to(SCHEDULER_LEDGER).parts
    if (len(parts)!=3 or parts[2]!="approval.json"
            or not SHA.fullmatch(parts[0])
            or not re.fullmatch(r"release-[0-9a-f]{16}",parts[1])):
        return False
    for directory in (SCHEDULER_LEDGER,path.parent.parent,path.parent):
        private_directory(directory,{})
    approval=json.loads(read(path,private=True))
    scope=approval["scope"]
    binding=scope.get("approved_inflight_retention")
    if not isinstance(binding,dict):
        return False
    source=binding.get("original_source_sha")
    if not isinstance(source,str) or not SHA.fullmatch(source) or source==parts[0]:
        return False
    record=LEDGER/source/parts[1]
    if not os.path.lexists(record/"result.json"):
        return False
    for directory in (LEDGER,record.parent,record):
        private_directory(directory,{})
    original=json.loads(read(record/"approval.json",private=True))
    result=json.loads(read(record/"result.json",private=True))
    if result.get("status")!="historical_rollback_retention_aborted_before_removal":
        return False
    validate_aborted_retention(original,result)
    old=original["scope"]
    retirements=old.get("plan",{}).get("retirements",[])
    hashes=old.get("source_files_sha256")
    archived=binding.get("archive_target_directory_present")
    if (old.get("policy",{}).get("candidate_sha")!=source
            or old.get("release_id")!=parts[1]
            or not HEX.fullmatch(old.get("manifest_sha256",""))
            or not HEX.fullmatch(old.get("release_scope_sha256",""))
            or old.get("image_or_volume_removal_allowed") is not False
            or old.get("provider_writes") is not False
            or old.get("retention_policy",{}).get("schema_version")!="2.0"
            or old.get("retention_policy",{}).get("cold_restore_required") is not True
            or old.get("cold_restore_rehearsal",{}).get("container_start_allowed") is not False
            or len(retirements)!=1 or retirements[0].get("target")!=target
            or old["plan"].get("before_ids",{}).get(target["name"])!=target["id"]
            or not isinstance(hashes,dict) or not hashes
            or not all(isinstance(v,str) and HEX.fullmatch(v) for v in hashes.values())
            or type(archived) is not bool
            or (now()-datetime.fromisoformat(original["approved_at"])).total_seconds()<0):
        return False
    expected={"version":"1.0","mode":"exact-pending-retention-source-continuation",
              "original_source_sha":source,"manifest_sha256":old["manifest_sha256"],
              "original_scope_sha256":original["scope_sha256"],
              "original_approval_sha256":digest(original),"approved_at":original["approved_at"],
              "target_id":target["id"],"target_name":target["name"],
              "archive_target_directory_present":archived,"source_files_sha256":hashes,
              "new_authenticated_approval_required_for_executor_revision":True,
              "existing_retirement_approval_reused_after_exact_refresh":True}
    if archived:
        archive=ARCHIVE/source/parts[1]
        for directory in (archive,archive/target["id"]):
            private_directory(directory,{})
        if {x.name for x in archive.iterdir()}!={target["id"]}:
            return False
    return (binding==expected
            and approval.get("owner_oid")==OWNER_OID
            and approval.get("scope_sha256")==digest(scope)
            and scope.get("schema_version")=="1.0"
            and scope.get("action")=="INSTALL-EXACT-POST-RELEASE-RETENTION-REVIEW"
            and scope.get("policy",{}).get("candidate_sha")==parts[0]
            and scope.get("release_id")==parts[1]
            and scope.get("manifest_sha256")==old["manifest_sha256"]
            and scope.get("release_scope_sha256")==old["release_scope_sha256"]
            and scope.get("existing_review_upgrade") is True
            and scope.get("rollback_authorized") is True
            and all(scope.get(flag) is False for flag in (
                "queue_cutover","production_release_approved","provider_writes",
                "retirement_authorized","standing_authority","runtime_or_mcp_restart_allowed")))


def normalize_aborted_successor_keys(value, approved):
    """Discard only the aborted plan's exact historical proposal map keys.

    Keep ALL proposal values and other fields so a foreign reference, even
    inside an aborted record, still blocks. The earlier immutable predecessor
    receipts are scanned and independently verified in the new approval.
    """
    successors=value["scope"].get("historical_sibling_successors")
    if not isinstance(successors,dict):
        return
    refs=successors.get("references_by_target")
    ids={r["target"]["id"] for r in approved["scope"]["plan"]["retirements"]}
    expected={"version","mode","references_by_target","original_ids_recreated",
              "root_cold_restore_before_retirement","requires_fresh_owner_scope"}
    if (set(successors)==expected and successors["version"]=="1.0"
            and successors["mode"]=="terminal-root-history-replaced-by-exact-cold-archive"
            and successors["original_ids_recreated"] is False
            and successors["root_cold_restore_before_retirement"] is True
            and successors["requires_fresh_owner_scope"] is True
            and isinstance(refs,dict) and bool(refs) and set(refs)<=ids
            and all(isinstance(v,list) and bool(v) for v in refs.values())):
        successors["references_by_target"]=[refs[k] for k in sorted(refs)]


def scan_references(planner, targets, *, roots=REFERENCE_ROOTS, historical_audit_accepted=False,
                    current_record=None, historical_successor_review=None,
                    recovery_binding=None):
    """Bounded native scan. Optional successor classification needs exact new
    Owner approval and later verified original-image cold archive before removal.
    The default remains fail-closed and preserves every historic reference.
    """
    blocked=set()
    for root in roots:
        if not root.exists():
            continue
        need(not root.is_symlink() and root.is_dir(),"REFERENCE_ROOT_CUSTODY")
        for directory,dirs,files in os.walk(root,followlinks=False):
            # The current exact approval is independently verified by the
            # caller; it is not an unrelated recovery dependency.
            if current_record is not None and Path(directory)==current_record:
                dirs[:]=[]
                continue
            # Immutable source copies are not execution ledgers. Secret/key
            # custody is a separate authority store; it has no container IDs.
            dirs[:]=[x for x in dirs if x not in ("source","trusted","native","secrets","keys","__pycache__")]
            need(not any((Path(directory)/x).is_symlink() for x in dirs),"REFERENCE_DIRECTORY_SYMLINK")
            for name in files:
                if not name.endswith(".json") or any(x in name.lower() for x in ("credential","secret","private-key","token")):
                    continue
                path=Path(directory)/name
                raw=read(path)
                possible=[d for d in targets if any(x.encode() in raw for x in (d["name"],d["id"],d["id"][:12]))]
                if not possible:
                    continue
                value=json.loads(raw)
                # Preserve all prior retirement and retained-sibling
                # identities. Only terminal, root-custodied prior inventory
                # snapshots are non-operative historical references.
                if (path.is_relative_to(LEDGER) and path.name=="approval.json"
                        and (path.parent/"result.json").is_file()):
                    approved=json.loads(read(path,private=True))
                    result=json.loads(read(path.parent/"result.json",private=True))
                    need(approved["scope_sha256"]==digest(approved["scope"])
                         and result["scope_sha256"]==approved["scope_sha256"]
                         and approved["scope"]["action"]==ACTION,"HISTORICAL_RETENTION_RECEIPT")
                    value=json.loads(canonical(approved))
                    if result.get("status")=="historical_rollback_retention_aborted_before_removal":
                        validate_aborted_retention(approved,result)
                        # This exact plan terminated with every original still
                        # present; its historical intent is not a live recovery
                        # dependency. Preserve all other fields and every other
                        # independently scanned recovery record.
                        value["scope"].pop("plan")
                        value["scope"].pop("installation_targets")
                        if historical_successor_review is not None:
                            normalize_aborted_successor_keys(value,approved)
                    else:
                        need(result["status"]=="historical_rollback_capacity_verified",
                             "HISTORICAL_RETENTION_RECEIPT")
                        for key in ("before_names","after_names","before_ids"):
                            value["scope"]["plan"].pop(key)
                allowed=historical_audit_accepted and (
                    path.is_relative_to(AUDIT/"private") or
                    (path.is_relative_to(OWNER_RECORDS) and path.relative_to(OWNER_RECORDS).parts[0].startswith("audit-journal")))
                for d in possible:
                    fields = planner["unexpected_references"](value,d,allow_historical_inventory=allowed)
                    if not fields:
                        continue
                    if exact_scheduler_recovery_reference(path,d,fields,current_record,recovery_binding):
                        continue
                    if historical_successor_review is not None:
                        if exact_aborted_scheduler_reference(path,d,fields):
                            continue
                        proof = completed_historical_retained_sibling(path,d,fields)
                        if proof is not None:
                            historical_successor_review.setdefault(d["id"],[]).append(proof)
                            continue
                    blocked.add(d["id"])
    # A checked-in plan describes a future action, never authority to remove
    # a rollback identity that any other live or historical receipt requires.
    return blocked


def tar_proof(path, maximum):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as stream:
        m=os.fstat(stream.fileno())
        need(stat.S_ISREG(m.st_mode) and m.st_nlink==1 and m.st_uid==m.st_gid==0
             and stat.S_IMODE(m.st_mode)==0o400 and 0<m.st_size<=maximum,"ARCHIVE_CUSTODY")
        h=hashlib.sha256()
        for chunk in iter(lambda:stream.read(1024*1024),b""):
            h.update(chunk)
        stream.seek(0)
        count=0
        with tarfile.open(fileobj=stream,mode="r|*") as archive:
            for entry in archive:
                count+=1
                if entry.isfile():
                    member=archive.extractfile(entry)
                    need(member is not None,"ARCHIVE_MEMBER")
                    for _ in iter(lambda:member.read(1024*1024),b""):
                        pass
        need(count>0 and os.fstat(stream.fileno()).st_size==m.st_size,"ARCHIVE_EMPTY_OR_CHANGED")
        return {"sha256":h.hexdigest(),"bytes":m.st_size,"members":count}


def archive_proof(native, planner, directory, scope_sha, retirement, maximum):
    private_directory(directory,native)
    proof=json.loads(read(directory/"archive.json",private=True))
    metadata=read(directory/"container-inspect.json",private=True)
    need(proof=={"schema_version":"1.0","scope_sha256":scope_sha,
                 "retirement":retirement,"metadata_sha256":digest(metadata),
                 "rootfs":tar_proof(directory/"rootfs.tar",maximum)}
         and digest(json.loads(metadata))==retirement["target"]["metadata_sha256"],
         "ARCHIVE_RECEIPT_BINDING")
    return proof


def archive_exact(native, planner, directory, scope_sha, retirement, row, maximum):
    private_directory(directory,native,create=True)
    raw=canonical(planner["normalize_inspect"](row))
    need(digest(json.loads(raw))==retirement["target"]["metadata_sha256"],
         "APPROVED_METADATA_CHANGED")
    metadata=directory/"container-inspect.json"
    immutable_record(native,metadata,json.loads(raw))
    final=directory/"rootfs.tar"
    receipt=directory/"archive.json"
    if not os.path.lexists(receipt):
        temp=directory/".rootfs.tar.incomplete"
        if os.path.lexists(final) and os.path.lexists(temp):
            a,b=final.lstat(),temp.lstat()
            need(not final.is_symlink() and not temp.is_symlink()
                 and stat.S_ISREG(a.st_mode) and (a.st_dev,a.st_ino)==(b.st_dev,b.st_ino)
                 and a.st_nlink==2 and a.st_uid==a.st_gid==0
                 and stat.S_IMODE(a.st_mode)==0o400,"ARCHIVE_INTERRUPTED_LINK_CUSTODY")
            temp.unlink()
            native["sync_dir"](directory)
        if not os.path.lexists(final):
            temp=directory/".rootfs.tar.incomplete"
            if os.path.lexists(temp):
                m=temp.lstat()
                need(stat.S_ISREG(m.st_mode) and not temp.is_symlink() and m.st_nlink==1
                     and m.st_uid==m.st_gid==0 and stat.S_IMODE(m.st_mode) in (0o400,0o600),
                     "ARCHIVE_PARTIAL_CUSTODY")
                temp.unlink()
                native["sync_dir"](directory)
            fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            with os.fdopen(fd,"wb") as stream:
                # Exact stopped container only; no mounted data/volume/image
                # removal. Export is capped and private, never extracted.
                r=subprocess.run(["/usr/bin/prlimit","--fsize="+str(maximum)+":"+str(maximum),"--",
                                  DOCKER,"export",retirement["target"]["id"]],
                                 stdout=stream,stderr=subprocess.DEVNULL,timeout=240,check=False)
                need(r.returncode==0,"EXPORT_FAILED")
                stream.flush()
                os.fchmod(stream.fileno(),0o400)
                os.fsync(stream.fileno())
            tar_proof(temp,maximum)
            os.link(temp,final,follow_symlinks=False)
            temp.unlink()
            native["sync_dir"](directory)
        proof={"schema_version":"1.0","scope_sha256":scope_sha,
               "retirement":retirement,"metadata_sha256":digest(raw),
               "rootfs":tar_proof(final,maximum)}
        immutable_record(native,receipt,proof)
    return archive_proof(native,planner,directory,scope_sha,retirement,maximum)


def rootfs_fingerprint(path, maximum):
    """Canonical filesystem contents/ownership/permissions/link metadata.

    Never extract untrusted paths onto the host. Compare full trees, omitting
    only the archive root entry and timestamps, not application files.
    """
    entries = {}
    total = 0
    with tarfile.open(path, mode="r:*") as archive:
        for member in archive:
            raw = member.name
            name = PurePosixPath(raw)
            need(not name.is_absolute() and ".." not in name.parts, "RESTORE_TAR_PATH")
            key = str(name)
            if key == ".":
                need(member.isdir(), "RESTORE_ROOT_ENTRY")
                continue
            need(key not in entries and len(entries)<250000, "RESTORE_TAR_DUPLICATE_OR_LIMIT")
            kind = member.type.decode("ascii")
            need(member.isfile() or member.isdir() or member.issym() or member.islnk()
                 or member.ischr() or member.isblk() or member.isfifo(), "RESTORE_TAR_TYPE")
            payload = None
            if member.isfile():
                total += member.size
                need(0 <= member.size and total <= maximum, "RESTORE_TAR_SIZE")
                stream = archive.extractfile(member)
                need(stream is not None, "RESTORE_TAR_MEMBER")
                h = hashlib.sha256()
                count = 0
                with stream:
                    for chunk in iter(lambda:stream.read(1024*1024),b""):
                        count += len(chunk);h.update(chunk)
                need(count == member.size,"RESTORE_TAR_MEMBER_SIZE")
                payload = h.hexdigest()
            entries[key] = {"type":kind,"mode":member.mode,"uid":member.uid,"gid":member.gid,
                "size":member.size if member.isfile() else 0,"content":payload,
                "link":member.linkname,"devmajor":member.devmajor,"devminor":member.devminor,
                "xattrs":{k:v for k,v in member.pax_headers.items()
                          if k.startswith(("SCHILY.xattr.","LIBARCHIVE.xattr.","SCHILY.acl."))}}
    need(bool(entries), "RESTORE_TAR_EMPTY")
    return {"tree_sha256":digest(entries),"entries":len(entries),"regular_file_bytes":total}


def image_archive_identity(path, image, maximum, *, maximum_layers=128):
    """Verify the exact image and every layer; the bounded count is policy."""
    need(type(maximum_layers) is int and 128 <= maximum_layers <= 1024,
         "IMAGE_ARCHIVE_LAYER_POLICY")
    with tarfile.open(path, mode="r:*") as archive:
        files = {}
        for member in archive:
            name = PurePosixPath(member.name)
            need(not name.is_absolute() and ".." not in name.parts, "IMAGE_ARCHIVE_PATH")
            key = str(name)
            need(key not in files and len(files)<10000,"IMAGE_ARCHIVE_DUPLICATE_OR_LIMIT")
            files[key] = member
        def member_stream(key):
            need(isinstance(key,str) and key in files and files[key].isfile()
                 and 0 < files[key].size <= maximum, "IMAGE_ARCHIVE_MEMBER")
            value = archive.extractfile(files[key])
            need(value is not None, "IMAGE_ARCHIVE_MEMBER")
            return value
        def small_json(key):
            with member_stream(key) as stream:
                raw = stream.read(4_000_001)
            need(len(raw)<=4_000_000,"IMAGE_ARCHIVE_JSON_SIZE")
            return raw,json.loads(raw)
        _,manifest = small_json("manifest.json")
        need(isinstance(manifest,list) and len(manifest)==1, "IMAGE_ARCHIVE_MANIFEST")
        item = manifest[0]
        raw,config = small_json(item["Config"])
        config_id="sha256:"+digest(raw)
        layers = item["Layers"]
        diffs = config["rootfs"]["diff_ids"]
        need(config["rootfs"]["type"]=="layers" and isinstance(layers,list)
             and isinstance(diffs,list) and len(layers)==len(diffs)
             and 0<len(layers)<=maximum_layers, "IMAGE_ARCHIVE_LAYER_COUNT")
        identity_kind="docker_config"
        selected_manifest=None
        if config_id != image:
            # Docker's containerd image store exposes the OCI index or
            # manifest digest rather than the traditional config digest.
            # Prove the selected host-native manifest is reachable from
            # that exact immutable image identity. Other platforms need
            # not be present in a host-native Docker save.
            need("index.json" in files,"IMAGE_ARCHIVE_IDENTITY")
            _,index=small_json("index.json")
            roots=[x for x in index["manifests"] if x.get("digest")==image]
            need(len(roots)==1,"IMAGE_ARCHIVE_OCI_ROOT_IDENTITY")
            matches=[]
            def blob_json(desc):
                identifier=desc["digest"]
                need(identifier.startswith("sha256:") and HEX.fullmatch(identifier[7:]),
                     "IMAGE_ARCHIVE_OCI_DESCRIPTOR")
                path="blobs/sha256/"+identifier[7:]
                data,value=small_json(path)
                need(type(desc["size"]) is int and desc["size"]==len(data)
                     and "sha256:"+digest(data)==identifier,"IMAGE_ARCHIVE_OCI_BLOB")
                return value
            def visit(desc,depth):
                need(depth<=4,"IMAGE_ARCHIVE_OCI_DEPTH")
                identifier=desc["digest"]
                if "blobs/sha256/"+identifier[7:] not in files:
                    return  # Docker save can omit other platform manifests.
                value=blob_json(desc)
                if "manifests" in value:
                    need(isinstance(value["manifests"],list)
                         and 0<len(value["manifests"])<=128,"IMAGE_ARCHIVE_OCI_CHILDREN")
                    for child in value["manifests"]: visit(child,depth+1)
                elif value.get("config",{}).get("digest")==config_id:
                    expected_layers=["blobs/sha256/"+x["digest"].split(":",1)[1]
                                     for x in value["layers"]]
                    need(expected_layers==layers
                         and item["Config"]=="blobs/sha256/"+config_id[7:],
                         "IMAGE_ARCHIVE_OCI_NATIVE_LAYER_ORDER")
                    need(value["config"]["size"]==len(raw),"IMAGE_ARCHIVE_OCI_CONFIG_SIZE")
                    matches.append((identifier,value["layers"]))
            visit(roots[0],0)
            need(len(matches)==1,"IMAGE_ARCHIVE_OCI_NATIVE_MANIFEST")
            selected_manifest,oci_layers=matches[0]
            for layer,desc in zip(layers,oci_layers):
                with member_stream(layer) as stream:
                    h=hashlib.sha256()
                    size=0
                    for chunk in iter(lambda:stream.read(1024*1024),b""):
                        size+=len(chunk);h.update(chunk)
                need(size==desc["size"] and "sha256:"+h.hexdigest()==desc["digest"],
                     "IMAGE_ARCHIVE_OCI_COMPRESSED_LAYER_DIGEST")
            identity_kind="oci_host_native"
        total = 0
        for layer,expected in zip(layers,diffs):
            with member_stream(layer) as stream:
                magic=stream.read(2);stream.seek(0)
                source=gzip.GzipFile(fileobj=stream) if magic==b"\x1f\x8b" else stream
                h=hashlib.sha256()
                try:
                    for chunk in iter(lambda:source.read(1024*1024),b""):
                        total+=len(chunk)
                        need(total<=maximum*4,"IMAGE_ARCHIVE_EXPANSION_LIMIT")
                        h.update(chunk)
                finally:
                    if source is not stream: source.close()
            need("sha256:"+h.hexdigest()==expected,"IMAGE_ARCHIVE_LAYER_DIGEST")
        return {"image":image,"layers":len(layers),"diff_ids_sha256":digest(diffs),
                "identity_kind":identity_kind,"config_id":config_id,
                "native_manifest":selected_manifest}


def bounded_docker_archive(args, path, maximum):
    """Write a single bounded private archive; caller owns immutable custody."""
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as stream:
        result=subprocess.run(["/usr/bin/prlimit","--fsize="+str(maximum)+":"+str(maximum),
             "--",DOCKER,*args],stdout=stream,stderr=subprocess.DEVNULL,
             timeout=240,check=False)
        need(result.returncode==0,"COLD_ARCHIVE_FAILED")
        stream.flush();os.fchmod(stream.fileno(),0o400);os.fsync(stream.fileno())


def cold_rehearsal(rootfs, maximum, *, command, scope_sha, target_id, scratch):
    """Reconstruct archive in a disposable stopped, networkless Docker fixture.

    No production mounts, no provider calls, no start. Original image/metadata
    remain separate. Never reuse or remove a preexisting object. Exact artifacts
    must be absent before the rehearsal and after successful cleanup.
    """
    need(HEX.fullmatch(scope_sha) and HEX.fullmatch(target_id),"COLD_SCOPE")
    token=scope_sha[:16]+"-"+target_id[:12]
    tag="jason-cold-restore-test:"+token
    name="jason-cold-restore-test-"+token
    expected=rootfs_fingerprint(rootfs,maximum)
    names=command([DOCKER,"ps","-a","--format","{{.Names}}"]).decode().splitlines()
    tags=command([DOCKER,"image","ls","--format","{{.Repository}}:{{.Tag}}"]).decode().splitlines()
    need(name not in names and tag not in tags,"COLD_REHEARSAL_EXISTING_ARTIFACT")
    restored=scratch/"restored-rootfs.tar"
    image_id=None;container_id=None
    try:
        image_id=command([DOCKER,"import","--change","LABEL com.teamaot.jason.cold-restore-scope="+scope_sha,
                          str(rootfs),tag]).decode().strip()
        need(image_id.startswith("sha256:") and HEX.fullmatch(image_id[7:]),"COLD_REHEARSAL_IMAGE")
        info=json.loads(command([DOCKER,"image","inspect",tag]))
        need(len(info)==1 and info[0]["Id"]==image_id and
             info[0]["Config"]["Labels"].get("com.teamaot.jason.cold-restore-scope")==scope_sha,
             "COLD_REHEARSAL_IMAGE_BINDING")
        container_id=command([DOCKER,"create","--name",name,"--network","none","--read-only",
             "--cap-drop","ALL","--security-opt","no-new-privileges:true","--entrypoint","/bin/true",image_id]).decode().strip()
        need(HEX.fullmatch(container_id),"COLD_REHEARSAL_CONTAINER")
        item=json.loads(command([DOCKER,"inspect","--type","container",container_id]))
        need(len(item)==1 and item[0]["Id"]==container_id and item[0]["Image"]==image_id
             and item[0]["Name"]=="/"+name and item[0]["State"]["Status"]=="created"
             and item[0]["State"]["Running"] is False and item[0]["State"]["Pid"]==0
             and item[0]["HostConfig"]["NetworkMode"]=="none"
             and item[0]["HostConfig"]["ReadonlyRootfs"] is True and not item[0]["Mounts"],
             "COLD_REHEARSAL_ISOLATION")
        bounded_docker_archive(["export",container_id],restored,maximum)
        actual=rootfs_fingerprint(restored,maximum)
        need(actual==expected,"COLD_REHEARSAL_FILESYSTEM_MISMATCH")
    finally:
        if container_id is not None and HEX.fullmatch(container_id):
            item=json.loads(command([DOCKER,"inspect","--type","container",container_id]))
            need(len(item)==1 and item[0]["Id"]==container_id and item[0]["Name"]=="/"+name
                 and item[0]["State"]["Running"] is False and item[0]["State"]["Pid"]==0,
                 "COLD_REHEARSAL_CLEANUP_SCOPE")
            command([DOCKER,"rm",container_id])
        if image_id is not None and image_id.startswith("sha256:") and HEX.fullmatch(image_id[7:]):
            info=json.loads(command([DOCKER,"image","inspect",tag]))
            need(len(info)==1 and info[0]["Id"]==image_id and
                 info[0]["Config"]["Labels"].get("com.teamaot.jason.cold-restore-scope")==scope_sha,
                 "COLD_REHEARSAL_IMAGE_CLEANUP_SCOPE")
            # Remove only the newly created test tag, never an original image ID.
            command([DOCKER,"image","rm",tag])
        if restored.exists():
            restored.unlink()
    need(name not in command([DOCKER,"ps","-a","--format","{{.Names}}"]).decode().splitlines()
         and tag not in command([DOCKER,"image","ls","--format","{{.Repository}}:{{.Tag}}"]).decode().splitlines(),
         "COLD_REHEARSAL_CLEANUP_READBACK")
    return {"status":"cold_filesystem_restored_verified","filesystem":expected,
            "container_started":False,"production_mounts":False,
            "original_container_id_recreation_supported":False}


def cold_restore_proof(native, planner, directory, scope_sha, retirement, maximum, *, maximum_layers=128):
    archive=archive_proof(native,planner,directory,scope_sha,retirement,maximum)
    image=retirement["target"]["image"]
    proof=json.loads(read(directory/"cold-restore.json",private=True))
    expected={"schema_version":"2.0","scope_sha256":scope_sha,
        "retirement":retirement,"archive_receipt_sha256":digest(archive),
        "image_archive":tar_proof(directory/"image.tar",maximum),
        "image_identity":image_archive_identity(directory/"image.tar",image,maximum,maximum_layers=maximum_layers),
        "rehearsal":{"status":"cold_filesystem_restored_verified",
            "filesystem":rootfs_fingerprint(directory/"rootfs.tar",maximum),
            "container_started":False,"production_mounts":False,
            "original_container_id_recreation_supported":False}}
    need(proof==expected,"COLD_RESTORE_PROOF_BINDING")
    return proof


def cold_restore_exact(native, command, planner, directory, scope_sha, retirement, maximum, *, maximum_layers=128):
    archive=archive_proof(native,planner,directory,scope_sha,retirement,maximum)
    receipt=directory/"cold-restore.json"
    if not receipt.exists():
        image=retirement["target"]["image"]
        final=directory/"image.tar"
        if not final.exists():
            temp=directory/".image.tar.incomplete"
            # Interrupted output is not accepted as evidence or silently reused.
            need(not os.path.lexists(temp),"COLD_IMAGE_INTERRUPTED_ARCHIVE")
            bounded_docker_archive(["image","save",image],temp,maximum)
            tar_proof(temp,maximum)
            image_archive_identity(temp,image,maximum,maximum_layers=maximum_layers)
            os.link(temp,final,follow_symlinks=False);temp.unlink();native["sync_dir"](directory)
        image_proof=tar_proof(final,maximum)
        identity=image_archive_identity(final,image,maximum,maximum_layers=maximum_layers)
        with tempfile.TemporaryDirectory(prefix=".cold-rehearsal-",dir=directory) as temp:
            rehearsal=cold_rehearsal(directory/"rootfs.tar",maximum,command=command,
                scope_sha=scope_sha,target_id=retirement["target"]["id"],scratch=Path(temp))
        immutable_record(native,receipt,{"schema_version":"2.0","scope_sha256":scope_sha,
            "retirement":retirement,"archive_receipt_sha256":digest(archive),
            "image_archive":image_proof,"image_identity":identity,"rehearsal":rehearsal})
    return cold_restore_proof(native,planner,directory,scope_sha,retirement,maximum,maximum_layers=maximum_layers)


def verify_inventory(plan, names, rows, planner, policy):
    """No new target selection after approval; recognize only exact absences."""
    retired={r["target"]["name"]:r for r in plan["retirements"]}
    need(set(plan["after_names"])<=set(names)<=set(plan["before_names"]),"INVENTORY_CHANGED")
    need(all(plan["before_ids"].get(n)==rows[n]["Id"] for n in names),"CONTAINER_ID_CHANGED")
    for retirement in plan["retirements"]:
        for d in retirement["retained_siblings"]+[retirement["target"]]:
            if d["name"] not in names and d["name"] in retired:
                continue
            options={"retained_point":True} if policy["schema_version"]=="2.0" and d in retirement["retained_siblings"] else {}
            need(d["name"] in rows and planner["descriptor"](rows[d["name"]],now=now(),policy=policy,**options)==d,
                 "APPROVED_CONTAINER_METADATA_CHANGED")
    return sorted(set(plan["before_names"])-set(names))


def validate_aborted_retention(approval,result):
    scope=approval["scope"]
    need(approval["scope_sha256"]==digest(scope) and scope["action"]==ACTION
         and approval["owner_oid"]==OWNER_OID,
         "ABORTED_RETENTION_APPROVAL")
    expected={"schema_version":"1.0","scope_sha256":approval["scope_sha256"],
        "release_id":scope["release_id"],
        "status":"historical_rollback_retention_aborted_before_removal",
        "approval_sha256":digest(approval),
        "verified_original_ids_sha256":digest(scope["plan"]["before_ids"]),
        "removed":0,"provider_writes":False,"production_release_approved":False}
    need(result==expected,"ABORTED_RETENTION_RECEIPT")


def reconcile_failed_retention(native,command,planner,prior_record,manifest, *, require_expired=False):
    """Close only an interrupted no-removal attempt, under the native lock.

    No removal or authority grant; immutable approval and archive bytes remain
    untouched. Unknown/changed inventory and partial removal require recovery,
    never a fresh batch. Caller already verified exact current source/health.
    """
    private_directory(LEDGER,native)
    private_directory(prior_record.parent,native)
    private_directory(prior_record,native)
    need({x.name for x in prior_record.iterdir()} in
         ({"approval.json"},{"approval.json","result.json"}), "FAILED_RETENTION_HAS_OTHER_RECEIPTS")
    approval=json.loads(read(prior_record/"approval.json",private=True))
    scope=approval["scope"]
    need(approval["scope_sha256"]==digest(scope) and scope["action"]==ACTION
         and approval["owner_oid"]==OWNER_OID
         and scope["policy"]["candidate_sha"]==prior_record.parent.name
         and scope["release_id"]==prior_record.name==manifest["release_id"]
         and scope["manifest_sha256"]==digest(manifest),
         "FAILED_RETENTION_SCOPE")
    if require_expired:
        need((now()-datetime.fromisoformat(approval["approved_at"])).total_seconds()>28800,
             "FAILED_RETENTION_APPROVAL_NOT_EXPIRED")
    old_policy=planner["validate_policy"](scope["retention_policy"])
    plan=scope["plan"]
    need(bool(plan["retirements"]),"FAILED_RETENTION_EMPTY")
    names,rows=all_stopped(command,plan["prefixes"])
    need(names==plan["before_names"] and not verify_inventory(plan,names,rows,planner,old_policy),
         "FAILED_RETENTION_ORIGINALS_NOT_INTACT")
    # An unknown temporary rehearsal is not safe to abandon.
    names=command([DOCKER,"ps","-a","--format","{{.Names}}"]).decode().splitlines()
    tags=command([DOCKER,"image","ls","--format","{{.Repository}}:{{.Tag}}"]).decode().splitlines()
    token=approval["scope_sha256"][:16]+"-"
    need(not any(x.startswith("jason-cold-restore-test-"+token) for x in names)
         and not any(x.startswith("jason-cold-restore-test:"+token) for x in tags),
         "FAILED_RETENTION_REHEARSAL_UNRESOLVED")
    result={"schema_version":"1.0","scope_sha256":approval["scope_sha256"],
        "release_id":scope["release_id"],
        "status":"historical_rollback_retention_aborted_before_removal",
        "approval_sha256":digest(approval),
        "verified_original_ids_sha256":digest(plan["before_ids"]),
        "removed":0,"provider_writes":False,"production_release_approved":False}
    validate_aborted_retention(approval,result)
    immutable_record(native,prior_record/"result.json",result)
    return result


def restrict_to_required_retirements(plan,names,required_slots):
    """Reduce a reviewed V2 bounded batch to the exact capacity actually needed."""
    need(type(required_slots) is int and 1<=required_slots<=6
         and isinstance(names,list) and names==sorted(set(names))
         and isinstance(plan,dict) and plan.get("before_names")==names
         and type(plan.get("maximum")) is int,"HISTORICAL_SUCCESSOR_CAPACITY_SCHEMA")
    needed=max(0,len(names)+required_slots-plan["maximum"])
    retirements=plan.get("retirements",[])
    need(0<needed<=len(retirements),"HISTORICAL_SUCCESSOR_EXACT_REQUIRED_CAPACITY")
    selected=retirements[:needed]
    removed={x["target"]["name"] for x in selected}
    need(len(removed)==needed and removed<=set(names),
         "HISTORICAL_SUCCESSOR_TARGET_SET")
    result={**plan,"retirements":selected,
            "after_names":[name for name in names if name not in removed]}
    need(len(result["after_names"])+required_slots<=result["maximum"],
         "HISTORICAL_SUCCESSOR_CAPACITY_CONTRACT")
    return result


def verify_historical_predecessor_archives(native,planner,successors):
    """Revalidate all original terminal predecessor archives before succession.

    A prior Root receipt is not by itself proof that the archived bytes have
    survived. Preserve that older archive and receipt unchanged, and require
    the new successor's verified cold image/rootfs before any removal.
    """
    checked=set()
    for proof in successors:
        original=Path(proof["record"])
        record=original.parent
        need(original.is_relative_to(LEDGER) and len(original.relative_to(LEDGER).parts)==3,
             "HISTORICAL_SUCCESSOR_ROOT_LEDGER")
        approval=json.loads(read(record/"approval.json",private=True))
        scope=approval["scope"]
        policy=planner["validate_policy"](scope["retention_policy"])
        for predecessor in proof["archived_predecessors"]:
            old=predecessor["archived_predecessor_id"]
            key=(str(record),old)
            if key in checked:
                continue
            retirement=next((v for v in scope["plan"]["retirements"]
                             if v["target"]["id"]==old),None)
            need(retirement is not None,"HISTORICAL_SUCCESSOR_ARCHIVE_TARGET")
            destination=ARCHIVE/record.relative_to(LEDGER)/old
            maximum=policy["maximum_archive_bytes_per_container"]
            archive=archive_proof(native,planner,destination,
                                  approval["scope_sha256"],retirement,maximum)
            if policy["schema_version"]=="2.0":
                archive=cold_restore_proof(native,planner,destination,
                       approval["scope_sha256"],retirement,maximum,
                       maximum_layers=policy.get("maximum_image_layers",128))
            receipt=json.loads(read(record/(old+".json"),private=True))
            need(digest(archive)==receipt["archive_receipt_sha256"]
                 and digest(read(record/(old+".json"),private=True))
                     ==predecessor["retirement_receipt_sha256"],
                 "HISTORICAL_SUCCESSOR_ORIGINAL_ARCHIVE_CHANGED")
            checked.add(key)
    need(bool(checked),"HISTORICAL_SUCCESSOR_ARCHIVE_PROOF_MISSING")


def verify_historical_successor_references(planner, target, record, approved, *, recovery_binding=None):
    """Re-scan every Root reference under a new exact approved continuation.

    Missing or newly added records, changed hashes or an unrelated operative
    dependency terminate retirement. No legacy authorization is modified.
    """
    if approved is None:
        need(not scan_references(planner,[target],roots=REFERENCE_ROOTS,
                                 historical_audit_accepted=True,
                                 current_record=record),"REFERENCE_SCOPE_CHANGED")
        return
    need(isinstance(approved,list) and bool(approved),
         "HISTORICAL_SUCCESSOR_APPROVAL_MISSING")
    proposal={}
    blocked=scan_references(planner,[target],roots=REFERENCE_ROOTS,
                            historical_audit_accepted=True,
                            current_record=record,historical_successor_review=proposal,
                            recovery_binding=recovery_binding)
    need(not blocked and proposal.get(target["id"]) is not None
         and sorted(proposal[target["id"]],key=lambda x:x["record"])==approved,
         "HISTORICAL_SUCCESSOR_REFERENCES_CHANGED")


def retire_archived_exact(native, command, planner, policy, record, directory,
                          scope_sha, plan, retirement, current_source, healthy,
                          verified_reader=None, historical_successors=None, recovery_binding=None):
    """The only removal port: sealed exact archive + current approved identity."""
    d=retirement["target"]
    maximum=policy["maximum_archive_bytes_per_container"]
    approval=json.loads(read(record/"approval.json",private=True))
    need(approval["scope_sha256"]==scope_sha==digest(approval["scope"])
         and approval["scope"]["plan"]==plan and approval["scope"]["action"]==ACTION
         and retirement in plan["retirements"]
         and approval["owner_oid"]==OWNER_OID
         and 0<=(now()-datetime.fromisoformat(approval["approved_at"])).total_seconds()<=28800,
         "REMOVAL_EXACT_APPROVAL_REQUIRED")
    proof=archive_proof(native,planner,directory,scope_sha,retirement,maximum)
    if policy["schema_version"]=="2.0":
        need(retirement.get("cold_restore_required") is True and verified_reader is not None,
             "COLD_RESTORE_AND_VERIFIED_RETENTION_REQUIRED")
        proof=cold_restore_proof(native,planner,directory,scope_sha,retirement,maximum,maximum_layers=policy.get("maximum_image_layers",128))
        retained=retirement["retained_siblings"]
        proofs=retirement["retained_verified_receipts"]
        need(len({v["id"] for v in retained})>=policy["minimum_verified_retained_per_service"]
             and set(proofs)=={v["id"] for v in retained}
             and all(v["role"]==d["role"] and v["id"]!=d["id"] for v in retained),
             "VERIFIED_SERVICE_FLOOR")
        latest=verified_reader()
        need(isinstance(latest,dict) and all(latest.get(k)==v for k,v in proofs.items()),
             "RETAINED_VERIFIED_EVIDENCE_CHANGED")
    if historical_successors is not None and d["id"] in historical_successors:
        need(policy["schema_version"]=="2.0" and retirement.get("cold_restore_required") is True,
             "HISTORICAL_SUCCESSOR_REQUIRES_COLD_RESTORE")
        verify_historical_predecessor_archives(native,planner,historical_successors[d["id"]])
    names,rows=all_stopped(command,plan["prefixes"])
    missing=verify_inventory(plan,names,rows,planner,policy)
    if d["name"] not in missing:
        current_source()
        need(audit_accepted() and healthy(),"PRE_REMOVAL_NATIVE_HEALTH")
        verify_historical_successor_references(planner,d,record,
            None if historical_successors is None else historical_successors.get(d["id"]),
            recovery_binding=recovery_binding)
        need(command([DOCKER,"image","inspect","--format","{{.Id}}",d["image"]]).decode().strip()
             ==d["image"],"RETAINED_IMAGE_CHANGED")
        # Re-read the actual inventory and target/siblings immediately
        # before the only non-force removal; a running, renamed, changed
        # or replaced target must never be selected by name.
        names,rows=all_stopped(command,plan["prefixes"])
        missing=verify_inventory(plan,names,rows,planner,policy)
        need(d["name"] not in missing,"TARGET_CHANGED_BEFORE_REMOVAL")
        command([DOCKER,"rm",d["id"]])
    all_names=command([DOCKER,"ps","-a","--no-trunc","--format","{{.ID}}|{{.Names}}"]).decode().splitlines()
    need(all(re.fullmatch(r"[0-9a-f]{64}\|[A-Za-z0-9][A-Za-z0-9_.-]*",line)
             for line in all_names),"ALL_CONTAINER_INVENTORY")
    need(not any(line.startswith(d["id"]+"|") or line.endswith("|"+d["name"])
                 for line in all_names),"RETIREMENT_NOT_VERIFIED")
    immutable_record(native,record/(d["id"]+".json"),{"scope_sha256":scope_sha,
          "retirement":retirement,"archive_receipt_sha256":digest(proof),"status":"archived_and_retired"})


def audit_accepted():
    def control(name):
        path=AUDIT/"control"/name
        m=path.lstat()
        need(not path.is_symlink() and m.st_uid==m.st_gid==0 and
             stat.S_IMODE(m.st_mode)==0o444,"AUDIT_CONTROL_CUSTODY")
        return json.loads(read(path))
    forward=control("forward-release-status.json")
    maintenance=control("maintenance-status.json")
    age=(now()-datetime.fromisoformat(maintenance["observed_at"])).total_seconds()
    return (forward.get("status")=="accepted" and forward.get("no_legacy_rebuild") is True
            and maintenance.get("status")=="scheduled_no_restore_verified"
            and maintenance.get("no_legacy_rebuild") is True and 0<=age<=1200)


def archive_destination(native, count, maximum, policy):
    need(ARCHIVE_MOUNT.is_mount() and ARCHIVE_MOUNT.stat().st_dev!=Path("/").stat().st_dev,
         "ARCHIVE_MOUNT")
    parent=ARCHIVE.parent.lstat()
    need(not ARCHIVE.parent.is_symlink() and stat.S_ISDIR(parent.st_mode) and parent.st_uid==0
         and not parent.st_mode&0o022,"ARCHIVE_PARENT_CUSTODY")
    private_directory(ARCHIVE,native)
    space=os.statvfs(ARCHIVE)
    # V2 holds rootfs + original image and one bounded transient rehearsal.
    required=count*maximum if policy["schema_version"]=="1.0" else (2*count+1)*maximum
    need(space.f_bavail*space.f_frsize>=required+policy["minimum_archive_free_bytes_after_reservation"],
         "ARCHIVE_CAPACITY")
    if policy["schema_version"]=="2.0":
        docker_space=os.statvfs("/var/lib/docker")
        need(docker_space.f_bavail*docker_space.f_frsize>=10*2**30+maximum,
             "COLD_RESTORE_DOCKER_HEADROOM")


def completed_active_offer(host_module, release_id, *, allow_current_terminal=False):
    """Bind the sealed active offer, never overwrite its pointer or audit.

    In the exact post-release retained-sibling workflow, the active offer is
    expected to be the completed release being maintained. Old/predeployment
    users still reject that identity. A current offer is admitted only with
    its immutable successful Root outcome and independent live readback.
    """
    offer = host_module.active_staged_offer()
    if offer is None:
        return None
    manifest = offer["manifest"]
    prior_id = manifest["release_id"]
    is_current = prior_id == release_id
    need(re.fullmatch(r"release-[0-9a-f]{16}", prior_id)
         and (not is_current or allow_current_terminal), "ACTIVE_OFFER_EXISTS")
    path = host_module.PRIVATE / "transactions" / (prior_id + ".json")
    need(path.is_file() and not path.is_symlink(), "ACTIVE_OFFER_UNRESOLVED")
    journal = host_module.root_json(path)
    need(journal.get("release_id") == prior_id
         and journal.get("manifest_sha256") == digest(manifest)
         and journal.get("scope_sha256") == manifest["scope_sha256"]
         and journal.get("outcome") in ("production_components_verified", "rollback_verified",
                                        "failed_before_mutation"),
         "ACTIVE_OFFER_UNRESOLVED")
    if is_current:
        need(journal.get("status") == "outcome_recorded"
             and journal.get("outcome") == "production_components_verified"
             and journal.get("mutation_attempted") is True,
             "CURRENT_OFFER_NOT_VERIFIED_TERMINAL")
        actual = host_module.readback.verify_live()
        need(isinstance(actual, dict)
             and actual.get("release_id") == release_id
             and actual == journal.get("proposed_readback"),
             "CURRENT_OFFER_LIVE_READBACK_CHANGED")
    return {"release_id": prior_id, "offer_sha256": digest(offer),
            "journal_sha256": digest(journal), "outcome": journal["outcome"]}


def post_release_review(host, manifest, policy, planner, host_module, *,
                        command, readback, publish, review_root):
    """Read-only retention selection after one exact verified release.

    The normal recovery scheduler owns timing. No approval, archive, Docker
    mutation, capacity increase, release retry or standing removal authority.
    Reuse the exact native reference and verified-retention checks. Only the
    immutable review receipt is written; native preflight must select again
    against the next actual release and independently authorize removal.
    """
    policy=planner["validate_policy"](policy)
    need(policy["schema_version"]=="2.0" and policy["automatic_assessment_required"],
         "POST_RELEASE_RETENTION_POLICY")
    release_id=manifest["release_id"]
    need(re.fullmatch(r"release-[0-9a-f]{16}",release_id),"POST_RELEASE_RETENTION_ID")
    policy_sha=planner["digest"](policy)
    name=release_id+"-"+policy_sha[:16]+".json"
    path=review_root/name
    identity={"schema_version":"1.0","release_id":release_id,
        "manifest_sha256":digest(manifest),"scope_sha256":manifest["scope_sha256"],
        "retention_policy_sha256":policy_sha,
        "read_only":True,"production_release_approved":False,
        "retirement_authorized":False}
    # A completed receipt is advisory, never live authority. Avoid repeated
    # costly archive/reference scans every recovery timer tick.
    if os.path.lexists(path):
        host_module.trusted_directory(review_root)
        host_module.root_directory(review_root)
        prior=host_module.root_json(path)
        need(all(prior.get(k)==v for k,v in identity.items())
             and prior.get("status") in ("retention_review_required","retention_review_no_eligible_targets"),
             "POST_RELEASE_RETENTION_RECEIPT")
        return {**prior,"reused":True}
    with host.release_lock(manifest):
        host._require_current_staged_scope()
        journal=host._journal(manifest)
        need(journal.get("status")=="outcome_recorded"
             and journal.get("outcome")=="production_components_verified"
             and journal.get("manifest_sha256")==identity["manifest_sha256"]
             and journal.get("scope_sha256")==identity["scope_sha256"],
             "POST_RELEASE_RETENTION_TERMINAL_SCOPE")
        need(host.guard.host_mutation_quiescent() and audit_accepted(),
             "POST_RELEASE_RETENTION_HEALTH")
        actual=readback.verify_live()
        need(actual is not None and actual==journal.get("proposed_readback")
             and actual.get("release_id")==release_id,
             "POST_RELEASE_RETENTION_LIVE_COMPONENTS")
        # Every other unresolved release continues to protect its original IDs.
        for folder in (host_module.PRIVATE/"transactions",
                       host_module.ROOT_STATE/"transactions"):
            for item in folder.glob("release-*.json"):
                prior=host_module.root_json(item)
                need(prior.get("outcome") in ("production_components_verified",
                    "production_pair_verified","rollback_verified","failed_before_mutation"),
                    "POST_RELEASE_RETENTION_UNRESOLVED_RELEASE")
        desired=host_module.root_json(DESIRED)
        names,rows=all_stopped(command,desired["rollback_container_prefixes"])
        targets=[d for row in rows.values()
            if (d:=planner["descriptor"](row,now=now(),policy=policy))]
        excluded=scan_references(planner,targets,historical_audit_accepted=True)
        points=verified_rollback_points(host_module,policy)
        assessment=planner["assess"](list(rows.values()),inventory=names,
            maximum=desired["max_stopped_rollback_containers"],free_slots=1,
            now=now(),policy=policy,excluded_ids=excluded,verified_points=points)
        eligible=assessment["eligible_retirements"]
        selected=eligible[:policy["maximum_retirements_per_approved_transaction"]]
        report={**identity,"status":("retention_review_required" if eligible else
                         "retention_review_no_eligible_targets"),
            "observed_at":now().isoformat(),"retained":len(names),
            "limit":desired["max_stopped_rollback_containers"],
            "available_slots":assessment["available_slots"],
            "eligible_historical_retirements":len(eligible),
            "verified_retained_per_service":assessment["verified_retained_per_service"],
            "proposed_batch":[r["target"]["name"] for r in selected],
            "proposed_batch_sha256":planner["digest"](selected),
            "inventory_sha256":inventory_digest(planner,names,rows),
            "native_preflight_required":True,"owner_exact_approval_required":True}
        # The snapshot is a recommendation, not an authorization or recovery
        # reference. Recheck the current health and actual live component
        # identities immediately before publishing it.
        need(host.guard.host_mutation_quiescent() and readback.verify_live()==actual,
             "POST_RELEASE_RETENTION_STATE_CHANGED")
        if not review_root.exists():
            review_root.mkdir(mode=0o700)
        host_module.trusted_directory(review_root)
        host_module.root_directory(review_root)
        publish(path,report)
        return {**report,"reused":False}


def verify_terminal_coordinated_release(host, manifest, host_module):
    """Independent post-release admission, never a second promotion gate.

    Original identity and an unused rollback name are meaningful only before
    the deployment. For maintenance after an exact verified promotion, require
    the Root-sealed *completed* transaction and unchanged live component
    readback. The legacy predeployment gate remains the default everywhere.
    """
    need(manifest.get("schema_version")=="3.0", "TERMINAL_RELEASE_V3_ONLY")
    host._bound(manifest)
    host._locked()
    host._require_current_staged_scope()
    offer=host_module.active_staged_offer()
    need(offer is not None and offer["manifest"]==manifest
         and offer["profile"]==host.active_profile
         and offer["review_source_sha"]==host.active_review_sha,
         "TERMINAL_ACTIVE_OFFER_CHANGED")
    journal=host._journal(manifest)
    need(journal.get("status")=="outcome_recorded"
         and journal.get("outcome")=="production_components_verified"
         and journal.get("mutation_attempted") is True
         and journal.get("release_id")==manifest["release_id"]
         and journal.get("manifest_sha256")==digest(manifest)
         and journal.get("scope_sha256")==manifest["scope_sha256"],
         "TERMINAL_APPROVED_RELEASE_NOT_VERIFIED")
    actual=host_module.readback.verify_live()
    observed=host_module.readback.inspect_components()
    need(actual is not None and actual==journal.get("proposed_readback")
         and actual.get("release_id")==manifest["release_id"]
         and actual.get("components")==observed,
         "TERMINAL_COMPONENT_READBACK_CHANGED")
    for target in manifest["targets"]:
        name=target["name"]
        current=observed.get(name)
        need(current=={
            "container_id":current.get("container_id") if isinstance(current,dict) else None,
            "image_id":target["candidate_image"],
            "revision":manifest["projections"][target["projection"]]["candidate_sha"],
        } and isinstance(current["container_id"],str)
             and HEX.fullmatch(current["container_id"])
             and current["container_id"]!=target["rollback_container_id"],
             "TERMINAL_TARGET_NOT_PROMOTED")
        need(journal.get("original_components",{}).get(name)=={
            "container_id":target["rollback_container_id"],
            "image_id":target["rollback_image"],
            "revision":target["rollback_revision"],
        },"TERMINAL_ORIGINAL_ROLLBACK_HISTORY")
        # The current release's own rollback must remain available. Never
        # mistake the completed release's old target for an expendable prior.
        retained_name=host._rollback_name(name,manifest)
        retained=host_module.inspect_container(retained_name)
        need(retained is not None and retained.get("Id")==target["rollback_container_id"]
             and retained.get("Name")=="/"+retained_name
             and retained.get("Image")==target["rollback_image"]
             and retained.get("State",{}).get("Status")=="exited",
             "TERMINAL_CURRENT_RELEASE_ROLLBACK_NOT_RETAINED")
        live=host_module.required_container(name)
        need(live["Id"]==current["container_id"]
             and host_module.config_fingerprint(live)==journal.get("candidate_configs",{}).get(name),
             "TERMINAL_TARGET_CONFIG_CHANGED")
    # Reject pending/failed other releases. The current completed release is
    # checked above rather than passed to the *pre-release* unresolved gate.
    for folder in (host_module.ROOT_STATE/"transactions",
                   host_module.PRIVATE/"transactions"):
        for path in folder.glob("release-*.json"):
            prior=host_module.root_json(path)
            if folder==host_module.PRIVATE/"transactions" and path==host._journal_path(manifest):
                need(prior==journal,"TERMINAL_ROOT_JOURNAL_CHANGED")
                continue
            need(prior.get("outcome") in host_module.RESOLVED | {"production_pair_verified"},
                 "TERMINAL_OTHER_RELEASE_UNRESOLVED")
    host.freeze_before=host._frozen(manifest)
    host.previous_readback=actual
    host.original_components=observed
    host.original_configs={target["name"]:journal["candidate_configs"][target["name"]]
                           for target in manifest["targets"]}
    return actual


def validate_unfrozen_release_channel(raw):
    """Accept only the exact historic or separately signed Teams-only policy.

    This config is a release-mode guard, not authority to archive, modify
    capacity or promote. Preserve the strict historical no-extra-keys contract
    and reject integer/other truthiness masquerading as an unfrozen Boolean.
    """
    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            need(key not in result, "FREEZE_POLICY")
            result[key] = value
        return result
    try:
        doc = json.loads(raw, object_pairs_hook=unique_fields)
    except (ValueError, TypeError):
        need(False, "FREEZE_POLICY")
    base = {"schema_version", "production_freeze"}
    need(isinstance(doc, dict)
         and set(doc) in (base, base | {"release_approval_channel"})
         and doc["schema_version"] == "1.0"
         and type(doc["production_freeze"]) is bool
         and doc["production_freeze"] is False
         and ("release_approval_channel" not in doc
              or doc["release_approval_channel"] == "signed_teams_owner_only"),
         "FREEZE_POLICY")
    return doc


def state(host, manifest, p, n, pending, *, completed_release=False, host_module=None):
    if completed_release:
        need(host_module is not None,"TERMINAL_VERIFIER_REQUIRED")
        verify_terminal_coordinated_release(host,manifest,host_module)
    else:
        host.freshly_validate_live_scope(manifest)
        host.deny_unresolved_attempt(manifest)
    need(host.guard.host_mutation_quiescent(),"NATIVE_BREAKER_OR_DRIFT")
    # Reuse the original independent legacy/catalog pending checks.
    class Adapter:
        pass
    adapter=Adapter()
    adapter.p=p
    pending(adapter)
    need(audit_accepted(),"AUDIT_FORWARD_MAINTENANCE_NOT_VERIFIED")
    desired_raw=p["read"](DESIRED,0,0o600)
    desired=json.loads(desired_raw)
    need(type(desired["max_stopped_rollback_containers"]) is int,"NATIVE_LIMIT")
    control=json.loads(p["read"](n["ROOT_CONTROL"],0,0o600))
    baseline=control["last_known_good"]["manifest"]
    need(baseline["complete"] is True, "HOST_ROLLBACK_ANCHOR")
    previous = host.previous_readback
    if previous is None:
        need(baseline["host_revision"] == manifest["rollback_sha"], "HOST_ROLLBACK_ANCHOR")
    else:
        # The retained host LKG and the rollback image of the first target
        # are distinct in a coordinated component release.
        from tools import scoped_backport_component_readback as readback
        readback.verify_legacy_anchor(previous, baseline)
    hold=p["read"](n["HOLD"],1000,0o664)
    need(digest(hold)==n["HOLD_HASH"],"INCIDENT_HOLD_CHANGED")
    config=p["read"](NORMAL/"deployment.json",0,0o644)
    validate_unfrozen_release_channel(config)
    preserved={"desired_policy_sha256":digest(desired_raw),"hold_sha256":digest(hold),
               "deployment_config_sha256":digest(config),"release_policy_sha256":manifest["release_policy_sha256"],
               "components":host.original_components,"protected":host.snapshot_protected(),
               "target_configuration":host.original_configs,"host_anchor":baseline["host_revision"]}
    return desired,preserved


def pending_exact_retention_recovery(p, release_id, current_source, *, manifest_sha256,
                                     expected_source_files):
    """Read and bind one uncompleted exact Owner approval, without changing it.

    Used by the signed native refresh and again at resume. No Source/Owner
    permission is inferred from a directory name, and every historical source
    blob is compared to its immutable approved hash before binding. The
    refresh approval explicitly discloses the prior transaction it will save.
    """
    need(re.fullmatch(r"release-[0-9a-f]{16}", release_id or "")
         and SHA.fullmatch(current_source or "")
         and HEX.fullmatch(manifest_sha256 or ""),"RECOVERY_IDENTITY")
    if not os.path.lexists(LEDGER):
        return None
    private_directory(LEDGER,{})
    old=[]
    directories=sorted(LEDGER.iterdir())
    need(len(directories)<=1500,"RECOVERY_LEDGER_BOUNDS")
    for parent in directories:
        if not SHA.fullmatch(parent.name):
            continue
        record=parent/release_id
        if not os.path.lexists(record):
            continue
        private_directory(parent,{})
        private_directory(record,{})
        if os.path.lexists(record/"result.json"):
            continue
        old.append((parent.name,record))
    need(len(old)<=1,"RECOVERY_AMBIGUOUS_PENDING_SCOPES")
    if not old:
        return None
    source,record=old[0]
    need(source!=current_source,"RECOVERY_MUST_USE_ORIGINAL_SCOPE")
    approval=json.loads(read(record/"approval.json",private=True))
    scope=approval.get("scope",{})
    approved_at=datetime.fromisoformat(approval["approved_at"])
    age=(now()-approved_at).total_seconds()
    need(approval.get("owner_oid")==OWNER_OID
         and digest(scope)==approval.get("scope_sha256")
         and scope.get("action")==ACTION
         and scope.get("release_id")==release_id
         and scope.get("manifest_sha256")==manifest_sha256
         and scope.get("policy",{}).get("candidate_sha")==source
         and scope.get("image_or_volume_removal_allowed") is False
         and scope.get("provider_writes") is False
         and scope.get("retention_policy",{}).get("cold_restore_required") is True
         and scope.get("cold_restore_rehearsal",{}).get("container_start_allowed") is False
         and "historical_sibling_successors" in scope
         and 0<=age<=28800,
         "RECOVERY_ORIGINAL_APPROVAL_INVALID")
    retirement=scope.get("plan",{}).get("retirements",[])
    plan=scope.get("plan",{})
    maximum=plan.get("maximum")
    before=plan.get("before_names",[])
    after=plan.get("after_names",[])
    need(type(retirement) is list and len(retirement)==1
         and scope["retention_policy"]["schema_version"]=="2.0"
         and type(maximum) is int and 1<=maximum<=1000
         and isinstance(before,list) and isinstance(after,list)
         and len(before)==maximum and len(after)==maximum-1
         and len(set(before))==len(before) and len(set(after))==len(after)
         and set(after)<set(before)
         and set(before)-set(after)=={retirement[0]["target"]["name"]},
         "RECOVERY_OLD_SCOPE_NOT_BOUNDED")
    target=retirement[0]["target"]
    need(HEX.fullmatch(target.get("id", "")) and isinstance(target.get("name"),str)
         and scope["plan"].get("before_ids",{}).get(target["name"])==target["id"],
         "RECOVERY_ORIGINAL_TARGET")
    hashes=scope.get("source_files_sha256",{})
    need(type(hashes) is dict and isinstance(expected_source_files,(set,frozenset))
         and bool(expected_source_files)
         and set(hashes)==expected_source_files
         and all(HEX.fullmatch(v) for v in hashes.values()),
         "RECOVERY_SOURCE_HASH_SCHEMA")
    # Verify the original exact Git blobs, not a re-materialized caller file.
    p["command"]([*p["USER"],"/usr/bin/git","-C",str(p["REPO"]),
                  "merge-base","--is-ancestor",source,current_source])
    for name,expected in sorted(hashes.items()):
        actual=p["command"]([*p["USER"],"/usr/bin/git","-C",str(p["REPO"]),
             "show",source+":"+name])
        need(digest(actual)==expected,"RECOVERY_HISTORICAL_SOURCE_CHANGED")
    archive=ARCHIVE/source/release_id
    if os.path.lexists(archive):
        private_directory(archive,{})
        child=archive/target["id"]
        need(os.path.lexists(child),"RECOVERY_ARCHIVE_TARGET_MISSING")
        private_directory(child,{})
        need({x.name for x in archive.iterdir()}=={target["id"]},
             "RECOVERY_ARCHIVE_UNEXPECTED_TARGET")
    return {"version":"1.0", "mode":"exact-pending-retention-source-continuation",
            "original_source_sha":source,
            "manifest_sha256":manifest_sha256,
            "original_scope_sha256":approval["scope_sha256"],
            "original_approval_sha256":digest(approval),
            "approved_at":approval["approved_at"],
            "target_id":target["id"],"target_name":target["name"],
            "archive_target_directory_present":os.path.lexists(archive),
            "source_files_sha256":hashes,
            "new_authenticated_approval_required_for_executor_revision":True,
            "existing_retirement_approval_reused_after_exact_refresh":True}


def verify_recovery_refresh(p, native, current_source, release_id, binding, source_hashes):
    """Require a separately Owner-approved, installed Root executor revision.

    The existing retirement approval remains immutable and authorizes only its
    original target. The new scheduler approval authorizes code compatibility
    for the explicitly listed pending scope, not a new retirement decision.
    """
    need(binding is not None and binding["original_source_sha"]!=current_source,
         "RECOVERY_BINDING_NOT_PRESENT")
    record=SCHEDULER_LEDGER/current_source/release_id
    for directory in (record.parent.parent,record.parent,record):
        private_directory(directory,native)
    approval=json.loads(read(record/"approval.json",private=True))
    scope=approval.get("scope",{})
    need(approval.get("owner_oid")==OWNER_OID
         and digest(scope)==approval.get("scope_sha256")
         and scope.get("action")=="INSTALL-EXACT-POST-RELEASE-RETENTION-REVIEW"
         and scope.get("release_id")==release_id
         and scope.get("policy",{}).get("candidate_sha")==current_source
         and scope.get("approved_inflight_retention")==binding
         and scope.get("retirement_authorized") is False
         and scope.get("provider_writes") is False,
         "RECOVERY_EXECUTOR_APPROVAL_NOT_BOUND")
    pins=scope.get("source_files_sha256",{})
    need(type(pins) is dict and
         all(pins.get(name)==sha for name,sha in source_hashes.items()),
         "RECOVERY_EXECUTOR_SOURCE_NOT_APPROVED")
    installed=json.loads(read(record/"installed.json",private=True))
    need(installed.get("scope_sha256")==approval["scope_sha256"]
         and installed.get("release_id")==release_id
         and installed.get("status") in (
             "retention_native_upgrade_pending_timer_verification",
             "retention_native_upgrade_verified"),
         "RECOVERY_EXECUTOR_NOT_INSTALLED")
    # Pin readback is independent of the upgrade's potentially delayed timer.
    from tools import scoped_backport_coordinated_host as installed_host
    policy=installed_host.verify_installed_policy()
    module=INSTALL/"tools/rollback_retention_native.py"
    need(policy["file_sha256"]["retention_review_native"]==source_hashes["tools/rollback_retention_native.py"]
         and digest(read(module))==source_hashes["tools/rollback_retention_native.py"],
         "RECOVERY_EXECUTOR_ROOT_PIN_MISMATCH")
    return approval["scope_sha256"]


def run_action(args, n, p, code, planner, pending, verify_source, wait_fresh, *,
               replace_policy=None, cleanup_policy=None, replace_binding=None, cleanup_binding=None,
               recover_native=None, reporter_pins=None):
    need(os.geteuid()==0 and sys.flags.isolated==1,"ROOT_ISOLATED_REQUIRED")
    need(SHA.fullmatch(args.candidate) and re.fullmatch(r"release-[0-9a-f]{16}",args.release_id or ""),
         "EXACT_RELEASE_ID")
    policy=planner["validate_policy"](json.loads(code[CONFIG_V2] if CONFIG_V2 in code else code[CONFIG]))
    source_hashes={name:digest(raw) for name,raw in code.items()}
    # Only the existing installed root-owned coordinator supplies the actual
    # release offer, trusted source admission and live Docker identities.
    meta=INSTALL.lstat()
    need(not INSTALL.is_symlink() and meta.st_uid==meta.st_gid==0 and not meta.st_mode&0o022,
         "INSTALLED_COORDINATOR_CUSTODY")
    sys.path.insert(0,str(INSTALL))
    from tools import scoped_backport_coordinated_root as entry
    from tools import scoped_backport_coordinated_host as host_module
    manifest,profile,review_sha=entry.exact_public_offer(args.release_id)
    if getattr(args,"reconcile_capacity_binding",False):
        need(replace_binding is not None and cleanup_binding is not None,"NATIVE_BINDING_REPLACEMENT_PORT")
        return reconcile_binding(args,n,p,code,planner,pending,verify_source,wait_fresh,
                                 host_module,manifest,profile,review_sha,replace_binding,cleanup_binding,
                                 recover_native=recover_native,reporter_pins=reporter_pins)
    if getattr(args,"reserve_capacity",False) and args.resume:
        restore_interrupted_pair(args,n,p,code,planner,pending,verify_source,wait_fresh,
            host_module,manifest,profile,review_sha,replace_policy,cleanup_policy,replace_binding,cleanup_binding)
    host=host_module.CoordinatedHost()
    # A completed release already replaced the original target and retained
    # its rollback name. Treat it through its independently verified sealed
    # outcome, not by rerunning predeployment identity checks.
    successor_mode=bool(getattr(args,"retained_sibling_successor",False))
    if successor_mode:
        host.enforce_installed_root_trust(profile)
        need(host.active_offer==manifest and host.active_review_sha==review_sha,
             "TERMINAL_ROOT_OFFER_IDENTITY")
    else:
        host.bind_for_stage(manifest,profile,review_sha)
    failed_source=getattr(args,"reconcile_failed_retention_source",None)
    if failed_source is not None:
        need(SHA.fullmatch(failed_source) and failed_source!=args.candidate
             and not (args.apply or args.resume or args.scope_sha
                      or args.assess_capacity or args.reserve_capacity
                      or args.reconcile_capacity_binding), "FAILED_RETENTION_MODE")
        wait_fresh()
        with host.release_lock(manifest):
            need(p["command"]([*p["USER"],"/usr/bin/git","ls-remote",
                "https://github.com/al-teamaot-com/jason.git","refs/heads/main"]).decode().split()
                ==[args.candidate,"refs/heads/main"],"PROTECTED_SOURCE_ADVANCED")
            state(host,manifest,p,n,pending,
                  completed_release=successor_mode,host_module=host_module)
            result=reconcile_failed_retention(n,p["command"],planner,
                LEDGER/failed_source/args.release_id,manifest,require_expired=successor_mode)
            print(json.dumps(result,sort_keys=True))
        return
    if getattr(args, "assess_capacity", False):
        need(not (args.apply or args.resume or args.scope_sha),"CAPACITY_ASSESSMENT_READ_ONLY")
        wait_fresh()
        with host.release_lock(manifest):
            need(p["command"]([*p["USER"],"/usr/bin/git","ls-remote",
                "https://github.com/al-teamaot-com/jason.git","refs/heads/main"]).decode().split()
                ==[args.candidate,"refs/heads/main"],"PROTECTED_SOURCE_ADVANCED")
            desired,_=state(host,manifest,p,n,pending)
            completed_active_offer(host_module,manifest["release_id"])
            names,rows=all_stopped(p["command"],desired["rollback_container_prefixes"])
            candidates=[d for r in rows.values() if (d:=planner["descriptor"](r,now=now(),policy=policy))]
            excluded=scan_references(planner,candidates,historical_audit_accepted=True)
            reservation=planner["validate_reservation_policy"](json.loads(code[RESERVATION_CONFIG]))
            report=capacity_report(planner,policy,reservation,desired,names,rows,len(manifest["targets"]),excluded,**verified_kwargs(host_module,policy))
            print(json.dumps({**report,"release_id":args.release_id,"read_only":True,
                "production_release_approved":False},sort_keys=True))
        return
    if getattr(args, "reserve_capacity", False):
        need(replace_policy is not None and cleanup_policy is not None,"NATIVE_POLICY_REPLACEMENT_PORT")
        return run_reservation(args,n,p,code,planner,pending,verify_source,wait_fresh,
                               host,manifest,review_sha,host_module,policy,source_hashes,
                               replace_policy,cleanup_policy,replace_binding=replace_binding,
                               cleanup_binding=cleanup_binding)
    # Source updates are not retroactive action approvals. Resume an older
    # exact scope only when the separately Owner-approved installed Root refresh
    # explicitly binds that immutable pending approval and its original blobs.
    original_source=getattr(args,"retention_resume_source",None)
    if original_source is not None:
        need(bool(args.resume) and successor_mode and SHA.fullmatch(original_source)
             and original_source!=args.candidate
             and not (args.apply or getattr(args,"reserve_capacity",False)
                      or getattr(args,"assess_capacity",False)
                      or getattr(args,"reconcile_capacity_binding",False)),
             "RECOVERY_EXACT_TYPED_RESUME_ONLY")
    source_key=original_source or args.candidate
    record=LEDGER/source_key/args.release_id
    destination=ARCHIVE/source_key/args.release_id
    maximum=policy["maximum_archive_bytes_per_container"]
    def current_source():
        # The approved scope remains exact. An unrelated signed descendant
        # cannot retroactively invalidate an in-flight retirement or recovery.
        # The shared planner checks *every* intervening changed path.
        remote=lambda: p["command"]([*p["USER"],"/usr/bin/git","ls-remote",
             "https://github.com/al-teamaot-com/jason.git","refs/heads/main"]).decode().split()
        pair=remote()
        need(len(pair)==2 and pair[1]=="refs/heads/main" and SHA.fullmatch(pair[0]),
             "PROTECTED_MAIN_UNVERIFIED")
        def git(*argv):
            return p["command"]([*p["USER"],"/usr/bin/git","-C",str(p["REPO"]),*argv])
        def ci(revision):
            helper=p["native_code"](p["NATIVE"]/"pmv4_e_ci_refresh.py",
                str(p["NATIVE"]/"pmv4_e_ci_refresh.py"),0,0o444)
            attestor=helper["load_pinned_attestor"](helper["SOURCE"],production=True)
            helper["paginate_required_checks"](attestor)
            return attestor["verify_ci"](revision)
        def checked():
            result=remote()
            return result[0] if len(result)==2 and result[1]=="refs/heads/main" else ""
        planner["verify_source_continuity"](args.candidate,pair[0],git=git,
            checked_remote=checked,protected_paths=set(source_hashes),verify_ci=ci)
    def inspect():
        desired,preserved=state(host,manifest,p,n,pending,
            completed_release=successor_mode,host_module=host_module)
        prior = completed_active_offer(host_module, manifest["release_id"],
                                       allow_current_terminal=successor_mode)
        if prior is not None:
            preserved["completed_active_offer"] = prior
        names,rows=all_stopped(p["command"],desired["rollback_container_prefixes"])
        candidates=[d for r in rows.values() if (d:=planner["descriptor"](r,now=now(),policy=policy))]
        successor_review=({} if getattr(args,"retained_sibling_successor",False) else None)
        need(successor_review is None or policy["schema_version"]=="2.0",
             "HISTORICAL_SUCCESSOR_V2_ONLY")
        excluded=scan_references(planner,candidates,historical_audit_accepted=True,
                                 historical_successor_review=successor_review)
        plan=planner["choose"](list(rows.values()),inventory=names,
             maximum=desired["max_stopped_rollback_containers"],free_slots=len(manifest["targets"]),
             now=now(),policy=policy,excluded_ids=excluded,**verified_kwargs(host_module,policy))
        if (successor_review is not None or
                (policy["schema_version"] == "2.0" and
                 len(names) + len(manifest["targets"]) > desired["max_stopped_rollback_containers"])):
            # A capacity-blocked v2 release retires exactly its missing slots.
            # Preserve existing proactive review where capacity is sufficient.
            plan=restrict_to_required_retirements(plan,names,len(manifest["targets"]))
        plan["before_ids"]={name:rows[name]["Id"] for name in names}
        plan["prefixes"]=desired["rollback_container_prefixes"]
        archive_destination(n,len(plan["retirements"]),maximum,policy)
        scope={"schema_version":"1.0","action":ACTION,
               "policy":{"candidate_sha":args.candidate,"rollback_sha":manifest["rollback_sha"]},
               "release_id":args.release_id,"manifest_sha256":digest(manifest),
               "release_scope_sha256":manifest["scope_sha256"],"review_source_sha":review_sha,
               "source_files_sha256":source_hashes,"retention_policy":policy,
               "installation_targets":[str(destination/r["target"]["id"]) for r in plan["retirements"]]
                   +[r["target"]["name"] for r in plan["retirements"]]+[str(record)],
               "queue_cutover":False,"plan":plan,"preserved":preserved,
               "image_or_volume_removal_allowed":False,"provider_writes":False,"standing_authority":False,
                "original_container_id_recreation_supported":False}
        if successor_review is not None:
            selected={ret["target"]["id"] for ret in plan["retirements"]}
            refs={identifier:sorted(proofs,key=lambda p:p["record"])
                  for identifier,proofs in successor_review.items() if identifier in selected}
            need(bool(refs),"HISTORICAL_SUCCESSOR_NO_APPROVED_REPLACEMENT")
            # Bind only successors whose earlier sealed archives still read
            # back exactly before soliciting a fresh destructive approval.
            for proofs in refs.values():
                verify_historical_predecessor_archives(n,planner,proofs)
            scope["historical_sibling_successors"]={
                "version":"1.0","mode":"terminal-root-history-replaced-by-exact-cold-archive",
                "references_by_target":refs,"original_ids_recreated":False,
                "root_cold_restore_before_retirement":True,"requires_fresh_owner_scope":True}
        if policy["schema_version"]=="2.0":
            scope["cold_restore_rehearsal"]={"network":"none","container_start_allowed":False,
                 "production_mounts_allowed":False,"only_exact_temporary_artifact_cleanup":True,
                 "original_image_archive_required":True}
        return scope
    if args.resume:
        private_directory(LEDGER,n)
        private_directory(record.parent,n)
        private_directory(record,n)
        need(not os.path.lexists(record/"result.json"),"RETENTION_ALREADY_TERMINAL")
        approval=json.loads(read(record/"approval.json",private=True))
        scope=approval["scope"]
        scope_sha=digest(scope)
        if original_source is not None:
            binding=pending_exact_retention_recovery(p,args.release_id,args.candidate,
                manifest_sha256=digest(manifest),
                expected_source_files=set(source_hashes))
            need(binding is not None and binding["original_source_sha"]==original_source
                 and binding["original_scope_sha256"]==scope_sha
                 and binding["original_approval_sha256"]==digest(approval),
                 "RECOVERY_ORIGINAL_APPROVAL_CHANGED")
            verified_upgrade=verify_recovery_refresh(p,n,args.candidate,args.release_id,
                binding,source_hashes)
            need(HEX.fullmatch(verified_upgrade),"RECOVERY_REFRESH_SCOPE_NOT_PINNED")
            expected_hashes=binding["source_files_sha256"]
            print("EXACT_EXISTING_OWNER_RETIREMENT_APPROVAL_REUSED="+scope_sha,flush=True)
        else:
            expected_hashes=source_hashes
        need(scope_sha==approval["scope_sha256"]==args.scope_sha
             and ("historical_sibling_successors" in scope)==bool(getattr(args,"retained_sibling_successor",False))
             and scope["source_files_sha256"]==expected_hashes and scope["retention_policy"]==policy
             and scope["release_id"]==args.release_id and scope["manifest_sha256"]==digest(manifest)
             and scope["action"]==ACTION and scope["policy"]["candidate_sha"]==source_key
             and approval["owner_oid"]==OWNER_OID
             and 0<=(now()-datetime.fromisoformat(approval["approved_at"])).total_seconds()<=28800,
             "RESUME_EXACT_AUTHENTICATED_SCOPE")
    else:
        need(not os.path.lexists(record) and not os.path.lexists(destination),"EXISTING_RETENTION_TRANSACTION")
        wait_fresh()
        with host.release_lock(manifest):
            current_source()
            scope=inspect()
        scope_sha=digest(scope)
        if not args.apply:
            print(json.dumps({"status":"exact_rollback_retention_preflight_passed",
                              "scope_sha256":scope_sha,"scope":scope},sort_keys=True))
            return
        need(args.scope_sha==scope_sha and bool(scope["plan"]["retirements"]),"EXACT_REVIEWED_SCOPE")
        owner=n["owner"](scope)
        need(owner==OWNER_OID,"OWNER_IDENTITY")
        need(verify_source()==code,"APPROVED_SOURCE_CHANGED")
        wait_fresh()
        with host.release_lock(manifest):
            current_source()
            need(inspect()==scope,"APPROVED_SCOPE_CHANGED")
            private_directory(LEDGER,n,create=True)
            private_directory(record.parent,n,create=True)
            private_directory(record,n,create=True)
            immutable_record(n,record/"approval.json",{"scope":scope,"scope_sha256":scope_sha,
                            "owner_oid":owner,"approved_at":now().isoformat()})
    need(scope_sha==digest(scope) and bool(scope["plan"]["retirements"]),
         "EXACT_APPROVED_RETENTION_PLAN")
    approval=json.loads(read(record/"approval.json",private=True))
    need(approval["scope"]==scope and approval["scope_sha256"]==scope_sha
         and approval["owner_oid"]==OWNER_OID,
         "EXACT_DURABLE_APPROVAL_REQUIRED")
    plan=scope["plan"]
    successors=scope.get("historical_sibling_successors",{}).get("references_by_target")
    need((successors is not None)==bool(getattr(args,"retained_sibling_successor",False)),
         "HISTORICAL_SUCCESSOR_OPERATION_MISMATCH")
    wait_fresh()
    with host.release_lock(manifest):
        current_source()
        if original_source is not None:
            need(pending_exact_retention_recovery(p,args.release_id,args.candidate,
                    manifest_sha256=digest(manifest),
                    expected_source_files=set(source_hashes))==binding,
                 "RECOVERY_APPROVED_SCOPE_CHANGED_DURING_LOCK")
        desired,preserved=state(host,manifest,p,n,pending,
            completed_release=successor_mode,host_module=host_module)
        prior = completed_active_offer(host_module, manifest["release_id"],
                                       allow_current_terminal=successor_mode)
        if prior is not None:
            preserved["completed_active_offer"] = prior
        need(preserved==scope["preserved"] and desired["rollback_container_prefixes"]==plan["prefixes"]
             and desired["max_stopped_rollback_containers"]==plan["maximum"],"PROTECTED_SCOPE_CHANGED")
        archive_destination(n,len(plan["retirements"]),maximum,policy)
        private_directory(destination.parent,n,create=True)
        private_directory(destination,n,create=True)
        names,rows=all_stopped(p["command"],plan["prefixes"])
        missing=verify_inventory(plan,names,rows,planner,policy)
        for retirement in plan["retirements"]:
            d=retirement["target"]
            sub=destination/d["id"]
            # An interrupted removal is recognized only with its exact sealed
            # archive. An unknown absent target or changed sibling denies.
            if d["name"] in missing:
                archive_proof(n,planner,sub,scope_sha,retirement,maximum)
            else:
                verify_historical_successor_references(planner,d,record,
                    None if successors is None else successors.get(d["id"]),
                    recovery_binding=binding if original_source is not None else None)
                archive_exact(n,planner,sub,scope_sha,retirement,rows[d["name"]],maximum)
            if policy["schema_version"]=="2.0":
                if d["name"] in missing:
                    cold_restore_proof(n,planner,sub,scope_sha,retirement,maximum,maximum_layers=policy.get("maximum_image_layers",128))
                else:
                    cold_restore_exact(n,p["command"],planner,sub,scope_sha,retirement,maximum,maximum_layers=policy.get("maximum_image_layers",128))
        for retirement in plan["retirements"]:
            d=retirement["target"]
            sub=destination/d["id"]
            retire_archived_exact(n,p["command"],planner,policy,record,sub,
                                  scope_sha,plan,retirement,current_source,
                                  host.guard.host_mutation_quiescent,
                                  verified_reader=(lambda:verified_rollback_points(host_module,policy))
                                      if policy["schema_version"]=="2.0" else None,
                                  historical_successors=successors,
                                  recovery_binding=binding if original_source is not None else None)
        names,rows=all_stopped(p["command"],plan["prefixes"])
        need(names==plan["after_names"],"AFTER_INVENTORY")
        verify_inventory(plan,names,rows,planner,policy)
        # Now the original native gate must actually pass with the freed
        # capacity, not a fabricated capacity or alternate safety check.
        host.ensure_breaker_closed_and_workers_quiescent()
        need(host.snapshot_protected()==scope["preserved"]["protected"]
             and host_module.readback.inspect_components()==scope["preserved"]["components"]
             and digest(p["read"](DESIRED,0,0o600))==scope["preserved"]["desired_policy_sha256"]
             and digest(p["read"](n["HOLD"],1000,0o664))==scope["preserved"]["hold_sha256"]
             and digest(p["read"](NORMAL/"deployment.json",0,0o644))==scope["preserved"]["deployment_config_sha256"]
             and completed_active_offer(host_module, manifest["release_id"],
                 allow_current_terminal=successor_mode)
                 == scope["preserved"].get("completed_active_offer")
             and host._frozen(manifest)==host.freeze_before,
             "PROTECTED_PEERS_OR_POLICY_CHANGED")
        result={"schema_version":"1.0","scope_sha256":scope_sha,"release_id":args.release_id,
                "status":"historical_rollback_capacity_verified","removed":len(plan["retirements"]),
                "remaining":len(names),"capacity":plan["maximum"],
                "provider_writes":False,"production_release_approved":False}
        immutable_record(n,record/"result.json",result)
        print(json.dumps(result,sort_keys=True))


def reservation_space(policy, command):
    # Space is independently observed at each gate, not embedded as a volatile
    # exact byte count in the approval. No pruning, exports or cleanup here.
    need(ARCHIVE_MOUNT.is_mount() and ARCHIVE_MOUNT.stat().st_dev != Path("/").stat().st_dev,
         "RESERVATION_ARCHIVE_MOUNT")
    docker_root=Path(command([DOCKER,"info","--format","{{.DockerRootDir}}"]).decode().strip())
    need(docker_root.is_absolute() and docker_root.is_dir(),"RESERVATION_DOCKER_STORAGE")
    for path, key in ((docker_root, "minimum_docker_free_bytes"),
                      (ARCHIVE_MOUNT, "minimum_archive_free_bytes")):
        space=os.statvfs(path)
        need(space.f_bavail*space.f_frsize >= policy[key], "RESERVATION_STORAGE_HEADROOM")

def inventory_digest(planner,names,rows):
    # Hash full normalized inspect metadata; never put container environments or
    # old IDs in a capacity receipt or a new historical reference exemption.
    return digest({name:digest(planner["normalize_inspect"](rows[name])) for name in names})

def reservation_plan(planner, policy, retention, desired, names, rows, targets, excluded, *, verified_points=None):
    # Keep the native archival rule intact. A reservation is a separate
    # approved policy operation, only when duplicate archival cannot suffice.
    assessment=planner["assess"](list(rows.values()),inventory=names,
        maximum=desired["max_stopped_rollback_containers"],free_slots=targets,
        now=now(),policy=retention,excluded_ids=excluded,
        **({"verified_points":verified_points} if retention["schema_version"]=="2.0" else {}))
    need(assessment["required_retirements"] > len(assessment["eligible_retirements"]),
         "RESERVATION_USE_EXISTING_CAPACITY_OR_ARCHIVAL")
    return planner["reserve_capacity"](desired,inventory_count=len(names),free_slots=targets,policy=policy)

def run_reservation(args,n,p,code,planner,pending,verify_source,wait_fresh,host,manifest,
                    review_sha,host_module,retention,source_hashes,replace_policy,cleanup_policy,*,
                    replace_binding=None,cleanup_binding=None):
    policy=planner["validate_reservation_policy"](json.loads(code[RESERVATION_CONFIG]))
    need(replace_binding is not None and cleanup_binding is not None,"NATIVE_BINDING_REPLACEMENT_PORT")
    record=RESERVATION_LEDGER/args.candidate/args.release_id
    def current_source():
        remote=lambda: p["command"]([*p["USER"],"/usr/bin/git","ls-remote",
             "https://github.com/al-teamaot-com/jason.git","refs/heads/main"]).decode().split()
        pair=remote()
        need(len(pair)==2 and pair[1]=="refs/heads/main" and SHA.fullmatch(pair[0]),
             "PROTECTED_MAIN_UNVERIFIED")
        def git(*argv):
            return p["command"]([*p["USER"],"/usr/bin/git","-C",str(p["REPO"]),*argv])
        def ci(revision):
            helper=p["native_code"](p["NATIVE"]/"pmv4_e_ci_refresh.py",
                str(p["NATIVE"]/"pmv4_e_ci_refresh.py"),0,0o444)
            attestor=helper["load_pinned_attestor"](helper["SOURCE"],production=True)
            helper["paginate_required_checks"](attestor)
            return attestor["verify_ci"](revision)
        def checked():
            result=remote()
            return result[0] if len(result)==2 and result[1]=="refs/heads/main" else ""
        planner["verify_source_continuity"](args.candidate,pair[0],git=git,
            checked_remote=checked,protected_paths=set(source_hashes),verify_ci=ci)
    def inspect(before=None,binding_before=None):
        desired,preserved=state(host,manifest,p,n,pending)
        raw=p["read"](DESIRED,0,0o600)
        need(json.loads(raw)==desired and digest(raw)==preserved["desired_policy_sha256"],
             "RESERVATION_POLICY_CHANGED")
        prior=completed_active_offer(host_module,manifest["release_id"])
        if prior is not None: preserved["completed_active_offer"]=prior
        reservation_space(policy,p["command"])
        # During authenticated crash recovery the file may already contain the
        # exact approved after-image. Recompute the original plan using the
        # sealed before-image, not a caller's guessed capacity.
        base=raw if before is None else before
        original=json.loads(base)
        need(set(original)==set(desired) and all(original[k]==desired[k] for k in original
             if k!="max_stopped_rollback_containers"),"RESERVATION_FOREIGN_POLICY")
        names,rows=all_stopped(p["command"],original["rollback_container_prefixes"])
        candidates=[d for r in rows.values() if (d:=planner["descriptor"](r,now=now(),policy=retention))]
        excluded=scan_references(planner,candidates,historical_audit_accepted=True)
        target=reservation_plan(planner,policy,retention,original,names,rows,len(manifest["targets"]),excluded,**verified_kwargs(host_module,retention))
        after=(json.dumps(target,sort_keys=True,indent=2)+"\n").encode()
        need(raw in (base,after),"RESERVATION_FOREIGN_POLICY")
        preserved["desired_policy_sha256"]=digest(base)
        current_binding=p["read"](BINDING,0,0o600)
        binding_base=current_binding if binding_before is None else binding_before
        binding_after=capacity_binding_image(binding_base,digest(base),digest(after))
        need(current_binding in (binding_base,binding_after),"RESERVATION_FOREIGN_BINDING")
        scope={"schema_version":"1.0","action":RESERVATION_ACTION,
            "policy":{"candidate_sha":args.candidate,"rollback_sha":manifest["rollback_sha"]},
            "release_id":args.release_id,"manifest_sha256":digest(manifest),
            "release_scope_sha256":manifest["scope_sha256"],"review_source_sha":review_sha,
            "source_files_sha256":source_hashes,"reservation_policy":policy,
            "retention_policy":retention,"installation_targets":[str(DESIRED),str(BINDING),str(record)],
            "plan":{"before_limit":original["max_stopped_rollback_containers"],
                    "after_limit":target["max_stopped_rollback_containers"],
                    "count":len(names),"required_slots":len(manifest["targets"]),
                    "inventory_sha256":inventory_digest(planner,names,rows),
                    "before_policy_sha256":digest(base),"after_policy_sha256":digest(after),
                    "before_binding_sha256":digest(binding_base),"after_binding_sha256":digest(binding_after)},
            "preserved":preserved,"queue_cutover":False,"provider_writes":False,
            "standing_authority":False,"container_image_volume_removal_allowed":False}
        return scope,base,after,raw,binding_base,binding_after,current_binding
    def exact_approval():
        private_directory(RESERVATION_LEDGER,n)
        private_directory(record.parent,n)
        private_directory(record,n)
        approval=json.loads(read(record/"approval.json",private=True))
        need(approval["scope_sha256"]==args.scope_sha==digest(approval["scope"])
             and approval["scope"]["action"]==RESERVATION_ACTION
             and approval["owner_oid"]==OWNER_OID
             and 0<=(now()-datetime.fromisoformat(approval["approved_at"])).total_seconds()<=28800,
             "RESERVATION_APPROVAL_SCOPE")
        before=read(record/"before-policy.json",private=True)
        need(digest(before)==approval["scope"]["plan"]["before_policy_sha256"],"RESERVATION_BEFORE_IMAGE")
        binding_before=read(record/"before-binding.json",private=True)
        need(digest(binding_before)==approval["scope"]["plan"]["before_binding_sha256"],"RESERVATION_BEFORE_BINDING")
        return approval["scope"],before,binding_before
    if args.resume:
        scope,before,binding_before=exact_approval()
    else:
        need(not os.path.lexists(record),"RESERVATION_ALREADY_ATTEMPTED")
        wait_fresh()
        with host.release_lock(manifest):
            current_source()
            scope,before,after,raw,binding_before,binding_after,current_binding=inspect()
        sha=digest(scope)
        if not args.apply:
            print(json.dumps({"status":"exact_rollback_capacity_reservation_preflight_passed",
                              "scope_sha256":sha,"scope":scope},sort_keys=True)); return
        need(args.scope_sha==sha,"EXACT_REVIEWED_RESERVATION_SCOPE")
        owner=n["owner"](scope)
        need(owner==OWNER_OID,"OWNER_IDENTITY")
        need(verify_source()==code,"APPROVED_SOURCE_CHANGED")
        wait_fresh()
        with host.release_lock(manifest):
            current_source()
            need(inspect()==(scope,before,after,raw,binding_before,binding_after,current_binding),"APPROVED_RESERVATION_CHANGED")
            private_directory(RESERVATION_LEDGER,n,create=True)
            private_directory(record.parent,n,create=True)
            private_directory(record,n,create=True)
            n["write"](record/"before-policy.json",before,0o400)
            n["write"](record/"before-binding.json",binding_before,0o400)
            immutable_record(n,record/"approval.json",{"scope":scope,"scope_sha256":sha,
                            "owner_oid":owner,"approved_at":now().isoformat()})
    need(verify_source()==code,"APPROVED_SOURCE_CHANGED")
    wait_fresh()
    with host.release_lock(manifest):
        current_source()
        need(not os.path.lexists(record/"result.json"),"RESERVATION_ALREADY_RESOLVED")
        approved,base,pin=exact_approval()
        need(approved==scope and base==before and pin==binding_before,"RESERVATION_DURABLE_APPROVAL")
        current,base,after,raw,pin,binding_after,current_binding=inspect(before,binding_before)
        need(current==scope and base==before and pin==binding_before,"RESERVATION_SCOPE_CHANGED")
        cleanup_policy(before,after)
        cleanup_binding(binding_before,binding_after)
        try:
            if raw==before: replace_policy(before,after)
            if current_binding==binding_before: replace_binding(binding_before,binding_after)
            need(p["read"](DESIRED,0,0o600)==after and p["read"](BINDING,0,0o600)==binding_after,
                 "RESERVATION_POLICY_READBACK")
            host_module.verify_installed_policy()
            # Use the existing effective native admission gate and actual
            # independent drift evaluator, not a manufactured PASS record.
            host.ensure_breaker_closed_and_workers_quiescent()
            guard=json.loads(p["command"](["/usr/bin/python3",
                "/opt/jason/current/tools/production_drift_guard.py","--config",str(DESIRED)]))
            need(guard.get("status")=="pass" and guard.get("problems")==[],"RESERVATION_DRIFT")
            need(inspect(before,binding_before)==(scope,before,after,after,binding_before,binding_after,binding_after),"RESERVATION_POSTFLIGHT_CHANGED")
        except BaseException:
            actual_binding=p["read"](BINDING,0,0o600)
            if actual_binding==binding_after: replace_binding(binding_after,binding_before)
            else: need(actual_binding==binding_before,"RESERVATION_ROLLBACK_FOREIGN_BINDING")
            actual=p["read"](DESIRED,0,0o600)
            if actual==after: replace_policy(after,before)
            else: need(actual==before,"RESERVATION_ROLLBACK_FOREIGN_POLICY")
            need(p["read"](DESIRED,0,0o600)==before and p["read"](BINDING,0,0o600)==binding_before,"RESERVATION_ROLLBACK_READBACK")
            host_module.verify_installed_policy()
            immutable_record(n,record/"result.json",{"status":"rollback_capacity_reservation_rolled_back",
                             "scope_sha256":args.scope_sha})
            raise
        result={"status":"rollback_capacity_reservation_verified","scope_sha256":args.scope_sha,
                "release_id":args.release_id,"before_limit":scope["plan"]["before_limit"],
                "capacity":scope["plan"]["after_limit"],"remaining":scope["plan"]["count"],
                "removed":0,"provider_writes":False,"production_release_approved":False}
        immutable_record(n,record/"result.json",result)
        print(json.dumps(result,sort_keys=True))


def capacity_report(planner,retention,reservation,desired,names,rows,targets,excluded, *, verified_points=None):
    assessment=planner["assess"](list(rows.values()),inventory=names,
        maximum=desired["max_stopped_rollback_containers"],free_slots=targets,
        now=now(),policy=retention,excluded_ids=excluded,
        **({"verified_points":verified_points} if retention["schema_version"]=="2.0" else {}))
    needed=assessment["required_retirements"]
    eligible=len(assessment["eligible_retirements"])
    report={"retained":len(names),"limit":desired["max_stopped_rollback_containers"],
        "available_slots":assessment["available_slots"],"release_slots_required":targets,
        "required_retirements":needed,"eligible_duplicate_retirements":eligible,
        "historical_equivalence_groups":assessment["historical_equivalence_groups"],
        "historical_candidates":assessment["historical_candidates"],
        "reservation_ceiling":reservation["maximum_stopped_rollback_containers"],
        "maximum_retirements_per_transaction":retention["maximum_retirements_per_approved_transaction"]}
    if retention["schema_version"]=="2.0":
        report["eligible_historical_retirements"]=report.pop("eligible_duplicate_retirements")
        report["verified_retained_per_service"]=assessment["verified_retained_per_service"]
        report["retention_mode"]=assessment["retention_mode"]
        if eligible and eligible>=needed:
            report["status"]="verified_cold_archival_review_required"
            return report
    if not needed: report["status"]="capacity_available"
    elif eligible>=needed:
        report["status"]=("duplicate_archival_available" if needed<=report["maximum_retirements_per_transaction"]
                          else "duplicate_archival_batches_required")
    else:
        try: proposed=planner["reserve_capacity"](desired,inventory_count=len(names),free_slots=targets,policy=reservation)
        except PermissionError: report["status"]="capacity_policy_review_required"
        else:
            report.update(status="reservation_review_required",proposed_limit=proposed["max_stopped_rollback_containers"])
    return report


def capacity_binding_image(raw, before_hash, after_hash):
    """Change only the exact dependent pin, never another installed hash."""
    policy=json.loads(raw)
    need(isinstance(policy,dict) and policy.get("schema_version")=="3.0"
         and policy.get("per_release_review_required") is True
         and isinstance(policy.get("file_sha256"),dict)
         and HEX.fullmatch(before_hash) and HEX.fullmatch(after_hash) and before_hash!=after_hash
         and policy["file_sha256"].get("desired_state")==before_hash
         and raw.count(before_hash.encode())==1,"BINDING_BEFORE_PIN")
    after=raw.replace(before_hash.encode(),after_hash.encode(),1)
    expected={**policy,"file_sha256":{**policy["file_sha256"],"desired_state":after_hash}}
    need(json.loads(after)==expected,"BINDING_ONLY_DESIRED_PIN")
    return after


def reservation_evidence(n,planner,record,manifest,review_sha,source,*,completed,scope_sha=None):
    """Trust only the native root-custodied, exact previously approved transaction."""
    for path in (RESERVATION_LEDGER,record.parent,record):private_directory(path,n)
    approval_raw=read(record/"approval.json",private=True); approval=json.loads(approval_raw)
    scope=approval["scope"]; plan=scope["plan"]
    need(approval["scope_sha256"]==digest(scope)
         and (scope_sha is None or approval["scope_sha256"]==scope_sha)
         and approval["owner_oid"]==OWNER_OID
         and 0<=(now()-datetime.fromisoformat(approval["approved_at"])).total_seconds()<=28800
         and scope["action"]==RESERVATION_ACTION and scope["policy"]["candidate_sha"]==source
         and scope["policy"]["rollback_sha"]==manifest["rollback_sha"]
         and scope["release_id"]==manifest["release_id"] and scope["manifest_sha256"]==digest(manifest)
         and scope["release_scope_sha256"]==manifest["scope_sha256"] and scope["review_source_sha"]==review_sha
         and all(scope[k] is False for k in ("queue_cutover","provider_writes","standing_authority","container_image_volume_removal_allowed")),
         "BINDING_RESERVATION_APPROVAL")
    before=read(record/"before-policy.json",private=True)
    need(digest(before)==plan["before_policy_sha256"]==scope["preserved"]["desired_policy_sha256"],"BINDING_RESERVATION_BEFORE")
    desired=json.loads(before)
    need(desired["max_stopped_rollback_containers"]==plan["before_limit"] and plan["required_slots"]==len(manifest["targets"]),"BINDING_RESERVATION_LIMIT")
    proposed=planner["reserve_capacity"](desired,inventory_count=plan["count"],free_slots=plan["required_slots"],policy=scope["reservation_policy"])
    after=(json.dumps(proposed,sort_keys=True,indent=2)+"\n").encode()
    need(digest(after)==plan["after_policy_sha256"] and proposed["max_stopped_rollback_containers"]==plan["after_limit"],"BINDING_RESERVATION_AFTER")
    if completed:
        # Legacy verified capacity receipts did not authorize modification of the
        # dependent controller pin. They cannot serve as binding-write authority.
        need(scope["installation_targets"]==[str(DESIRED),str(record)] and not os.path.lexists(record/"before-binding.json"),"BINDING_LEGACY_RESERVATION_REQUIRED")
        result_raw=read(record/"result.json",private=True); result=json.loads(result_raw)
        need(result=={"status":"rollback_capacity_reservation_verified","scope_sha256":approval["scope_sha256"],
              "release_id":manifest["release_id"],"before_limit":plan["before_limit"],"capacity":plan["after_limit"],
              "remaining":plan["count"],"removed":0,"provider_writes":False,"production_release_approved":False},"BINDING_RESERVATION_RESULT")
        return scope,before,after,{"approval_sha256":digest(approval_raw),"result_sha256":digest(result_raw)}
    need(not os.path.lexists(record/"result.json") and scope["installation_targets"]==[str(DESIRED),str(BINDING),str(record)],"RESERVATION_ALREADY_RESOLVED_OR_LEGACY")
    binding_before=read(record/"before-binding.json",private=True)
    binding_after=capacity_binding_image(binding_before,digest(before),digest(after))
    need(digest(binding_before)==plan["before_binding_sha256"] and digest(binding_after)==plan["after_binding_sha256"],"RESERVATION_APPROVED_BINDING_PAIR")
    return scope,before,after,binding_before,binding_after


def verify_binding_predecessor(h,pin,allowed_desired_hashes):
    # Maintenance-only inspection. The production release verifier itself is
    # unchanged. Never bless unrelated drift or grant a release while mismatched.
    policy=json.loads(pin)
    need(h.POLICY==BINDING and h.DESIRED==DESIRED and set(policy)==h.REUSABLE_POLICY_FIELDS
         and policy["schema_version"]=="3.0" and policy["allowed_targets"]==list(h.co.TARGET_ORDER)
         and policy["per_release_review_required"] is True and SHA.fullmatch(policy["source_sha"])
         and set(policy["file_sha256"])==set(h.FILES),"BINDING_INSTALLED_POLICY")
    need(policy["file_sha256"]["desired_state"] in allowed_desired_hashes,"BINDING_APPROVED_PIN")
    for key,path in h.FILES.items():
        actual=digest(h.trusted_bytes(path))
        need(actual in allowed_desired_hashes if key=="desired_state" else actual==policy["file_sha256"][key],"BINDING_UNRELATED_DRIFT:"+key)
    h.verify_effective_schedule()
    raw=h.trusted_bytes(h.MIGRATION)
    need(digest(raw)==policy["native_reader_migration_receipt_sha256"],"BINDING_READER_DRIFT")
    h.verify_reader_migration(json.loads(raw),policy)
    for unit in ("jason-scoped-backport-recovery.timer","jason-scoped-backport-requests.path"):
        for verb,value in (("is-enabled",b"enabled"),("is-active",b"active")):
            need(h.run("systemctl",verb,unit,timeout=12).stdout.strip()==value,"BINDING_TRIGGER_STATE")
    for path in (h.PRIVATE,h.PRIVATE/"offers",h.PRIVATE/"transactions",h.PRIVATE/"freeze-backups",h.ROOT_STATE/"consumed-owner-approvals"):
        h.trusted_directory(path); h.root_directory(path)
    h.trusted_directory(h.REPO); h.read_pinned_root_owner_public_key(h.TRUST_KEY)
    return policy


def verify_binding_live(args,n,p,planner,pending,h,manifest,scope,guard,*,recovery=False,repaired=False,reporter_pins=None):
    need(p["command"]([*p["USER"],"/usr/bin/git","ls-remote","https://github.com/al-teamaot-com/jason.git","refs/heads/main"]).decode().split()==[args.candidate,"refs/heads/main"],"BINDING_CURRENT_SOURCE")
    if recovery:
        verify_binding_fault(n,p,h,guard,scope["preserved"]["host_anchor"],repaired=repaired,reporter_pins=reporter_pins)
    else:
        need(guard.host_mutation_quiescent(),"BINDING_NATIVE_HEALTH")
    need(audit_accepted(),"BINDING_AUDIT_HEALTH")
    pending(SimpleNamespaceForPending(p))
    prior=completed_active_offer(h,manifest["release_id"]); preserved=scope["preserved"]
    need(prior==preserved.get("completed_active_offer"),"BINDING_PREDECESSOR_CHANGED")
    for path in (h.PRIVATE/"transactions").glob("release-*.json"):
        need(h.root_json(path).get("outcome") in h.RESOLVED,"BINDING_UNRESOLVED_RELEASE")
    h.require_normal_deployment_enabled(h.FREEZE.parent,manifest["release_policy_sha256"])
    readback=h.readback.verify_live()
    need(readback is not None and readback["host_revision"]==preserved["host_anchor"]
         and h.readback.inspect_components()==preserved["components"]
         and {name:h.peer_snapshot(h.required_container(name),name) for name in manifest["protected_services"]}==preserved["protected"]
         and {t["name"]:h.config_fingerprint(h.required_container(t["name"])) for t in manifest["targets"]}==preserved["target_configuration"],"BINDING_PROTECTED_COMPONENTS_CHANGED")
    need(digest(p["read"](n["HOLD"],1000,0o664))==preserved["hold_sha256"]
         and digest(p["read"](NORMAL/"deployment.json",0,0o644))==preserved["deployment_config_sha256"],"BINDING_HOLD_OR_FREEZE_CHANGED")
    desired=json.loads(p["read"](DESIRED,0,0o600)); names,rows=all_stopped(p["command"],desired["rollback_container_prefixes"])
    need(len(names)==scope["plan"]["count"] and inventory_digest(planner,names,rows)==scope["plan"]["inventory_sha256"],"BINDING_INVENTORY_CHANGED")
    reservation_space(scope["reservation_policy"],p["command"])


class SimpleNamespaceForPending:
    def __init__(self,p):self.p=p


def restore_interrupted_pair(args,n,p,code,planner,pending,verify_source,wait_fresh,h,manifest,profile,review_sha,replace_policy,cleanup_policy,replace_binding,cleanup_binding):
    """Recover an interrupted two-file reservation using only its original scope."""
    need(HEX.fullmatch(args.scope_sha or ""),"RESERVATION_RECOVERY_EXACT_SCOPE")
    record=RESERVATION_LEDGER/args.candidate/args.release_id
    scope,before,after,pin_before,pin_after=reservation_evidence(n,planner,record,manifest,review_sha,args.candidate,completed=False,scope_sha=args.scope_sha)
    need(verify_source()==code,"RESERVATION_RECOVERY_SOURCE")
    wait_fresh()
    guard=h.IndependentHostGuard()
    with guard.host_release_transaction():
        need(reservation_evidence(n,planner,record,manifest,review_sha,args.candidate,completed=False,scope_sha=args.scope_sha)==(scope,before,after,pin_before,pin_after),"RESERVATION_RECOVERY_SCOPE_CHANGED")
        raw=p["read"](DESIRED,0,0o600); pin=p["read"](BINDING,0,0o600)
        need(raw in (before,after) and pin in (pin_before,pin_after),"RESERVATION_RECOVERY_FOREIGN_PAIR")
        if (raw==before)==(pin==pin_before):return
        verify_binding_predecessor(h,pin,{digest(before),digest(after)})
        verify_binding_live(args,n,p,planner,pending,h,manifest,scope,guard)
        cleanup_policy(before,after);cleanup_binding(pin_before,pin_after)
        # Restore only the interrupted half to the exact approved rollback bytes.
        if raw==after:replace_policy(after,before)
        else:replace_binding(pin_after,pin_before)
        h.verify_installed_policy(profile)
        need(p["read"](DESIRED,0,0o600)==before and p["read"](BINDING,0,0o600)==pin_before,"RESERVATION_RECOVERY_READBACK")


def reconcile_binding(args,n,p,code,planner,pending,verify_source,wait_fresh,h,manifest,profile,review_sha,replace_binding,cleanup_binding,*,recover_native=None,reporter_pins=None):
    """Repair a completed legacy reservation under a separate exact Owner decision."""
    recovery=getattr(args,"recover_binding_fault",False)
    need(not recovery or (recover_native is not None and reporter_pins),"BINDING_RECOVERY_NATIVE_PORTS")
    def wait_health():
        if not recovery:wait_fresh()
    def check_live(old,guard,*,repaired=False,final=False):
        if recovery and not final:
            verify_binding_live(args,n,p,planner,pending,h,manifest,old,guard,recovery=True,repaired=repaired,reporter_pins=reporter_pins)
        else:verify_binding_live(args,n,p,planner,pending,h,manifest,old,guard)
    source=args.reservation_source
    need(isinstance(source,str) and SHA.fullmatch(source),"BINDING_RESERVATION_SOURCE")
    prior=RESERVATION_LEDGER/source/args.release_id
    record=BINDING_LEDGER/args.candidate/args.release_id
    def inspect(pin_before=None):
        old,before,after,evidence=reservation_evidence(n,planner,prior,manifest,review_sha,source,completed=True)
        need(p["read"](DESIRED,0,0o600)==after,"BINDING_LIVE_APPROVED_POLICY")
        pin=p["read"](BINDING,0,0o600); base=pin if pin_before is None else pin_before
        target=capacity_binding_image(base,digest(before),digest(after))
        need(pin in (base,target),"BINDING_FOREIGN_POLICY")
        verify_binding_predecessor(h,pin,{digest(before),digest(after)})
        scope={"schema_version":"1.0","action":BINDING_ACTION,
            "policy":{"candidate_sha":args.candidate,"rollback_sha":manifest["rollback_sha"]},
            "release_id":args.release_id,"reservation_source":source,"reservation_scope_sha256":digest(old),
            "reservation_evidence":evidence,"source_files_sha256":{k:digest(v) for k,v in code.items()},
            "installation_targets":[str(BINDING),str(record)],"before_binding_sha256":digest(base),
            "after_binding_sha256":digest(target),"desired_policy_sha256":digest(after),
            "approved_capacity":old["plan"]["after_limit"],"queue_cutover":False,"provider_writes":False,"standing_authority":False}
        if recovery:
            scope.update(recovery_fault="exact_stale_capacity_pin_failed_recovery_service",
                recovery_steps=[RECOVERY_UNIT,DRIFT_REPORTER_UNIT,"native_root_breaker_revalidation"],
                retain_verified_binding_if_native_revalidation_pending=True)
        return old,base,target,pin,scope
    def locked():return h.IndependentHostGuard()
    if args.resume:
        for path in (BINDING_LEDGER,record.parent,record):private_directory(path,n)
        a=json.loads(read(record/"approval.json",private=True)); base=read(record/"before-binding.json",private=True); scope=a["scope"]
        need(a["scope_sha256"]==args.scope_sha==digest(scope) and a["owner_oid"]==OWNER_OID and 0<=(now()-datetime.fromisoformat(a["approved_at"])).total_seconds()<=28800 and digest(base)==scope["before_binding_sha256"],"BINDING_RESUME_APPROVAL")
    else:
        need(not os.path.lexists(record),"BINDING_ALREADY_ATTEMPTED")
        wait_health();guard=locked()
        with guard.host_release_transaction():
            old,base,target,pin,scope=inspect()
            check_live(old,guard)
        sha=digest(scope)
        if not args.apply:
            print(json.dumps({"status":"exact_rollback_capacity_binding_preflight_passed","scope_sha256":sha,"scope":scope},sort_keys=True));return
        need(args.scope_sha==sha,"BINDING_EXACT_SCOPE")
        owner=n["owner"](scope);need(owner==OWNER_OID,"BINDING_OWNER_IDENTITY")
        need(verify_source()==code,"BINDING_SOURCE_CHANGED")
        wait_health();guard=locked()
        with guard.host_release_transaction():
            need(inspect()==(old,base,target,pin,scope),"BINDING_APPROVED_STATE_CHANGED")
            check_live(old,guard)
            for path in (BINDING_LEDGER,record.parent,record):private_directory(path,n,create=True)
            n["write"](record/"before-binding.json",base,0o400)
            immutable_record(n,record/"approval.json",{"scope":scope,"scope_sha256":sha,"owner_oid":owner,"approved_at":now().isoformat()})
    need(verify_source()==code,"BINDING_SOURCE_CHANGED")
    wait_health();guard=locked()
    with guard.host_release_transaction():
        need(not os.path.lexists(record/"result.json"),"BINDING_ALREADY_RESOLVED")
        old,base2,target,pin,current=inspect(base)
        need(base2==base and current==scope and digest(scope)==args.scope_sha,"BINDING_APPROVED_SCOPE_CHANGED")
        approval=json.loads(read(record/"approval.json",private=True));need(approval["scope"]==scope and approval["scope_sha256"]==args.scope_sha and approval["owner_oid"]==OWNER_OID and 0<=(now()-datetime.fromisoformat(approval["approved_at"])).total_seconds()<=28800 and read(record/"before-binding.json",private=True)==base,"BINDING_DURABLE_APPROVAL")
        check_live(old,guard,repaired=pin==target)
        cleanup_binding(base,target)
        try:
            if pin==base:replace_binding(base,target)
            h.verify_installed_policy(profile)
            need(inspect(base)==(old,base,target,target,scope),"BINDING_POSTFLIGHT_CHANGED")
            if recovery:
                check_live(old,guard,repaired=True)
                immutable_record(n,record/"binding-verified.json",{"scope_sha256":args.scope_sha,
                    "status":"exact_binding_verified_native_revalidation_pending","binding_sha256":digest(target)})
            else:
                verify_binding_drift_pass(p)
                check_live(old,guard)
        except BaseException:
            actual=p["read"](BINDING,0,0o600)
            if actual==target:replace_binding(target,base)
            else:need(actual==base,"BINDING_ROLLBACK_FOREIGN_POLICY")
            need(p["read"](BINDING,0,0o600)==base,"BINDING_ROLLBACK_READBACK")
            immutable_record(n,record/"result.json",{"status":"rollback_capacity_binding_rolled_back","scope_sha256":args.scope_sha})
            raise
        if not recovery:
            record_binding_success(n,record,scope,args)
            return
    # The failed unit and native root breaker transition take the same shared
    # locks themselves. Never hold those locks while asking them to run. The
    # installed pin is independently verified; the original open breaker is
    # left to its native revalidation, never edited or forcibly closed here.
    recover_native()
    wait_fresh()
    guard=locked()
    with guard.host_release_transaction():
        need(verify_source()==code and not os.path.lexists(record/"result.json"),"BINDING_FINAL_SOURCE_OR_RESULT")
        need(inspect(base)==(old,base,target,target,scope),"BINDING_FINAL_SCOPE_CHANGED")
        h.verify_installed_policy(profile)
        verify_binding_drift_pass(p)
        check_live(old,guard,final=True)
        record_binding_success(n,record,scope,args)


RECOVERY_UNIT="jason-scoped-backport-recovery.service"
DRIFT_REPORTER_UNIT="jason-production-drift-watchdog.service"
RECOVERY_FAULT={"kind":"failed_system_unit","state":"failed","unit":RECOVERY_UNIT}
REPORTER_FAULT={"kind":"failed_system_unit","state":"failed","unit":DRIFT_REPORTER_UNIT}
DRIFT_EVALUATOR=Path("/opt/jason/current/tools/production_drift_guard.py")


def verify_binding_drift_pass(p):
    report=json.loads(p["command"](["/usr/bin/python3",str(DRIFT_EVALUATOR),"--config",str(DESIRED)]))
    need(report.get("status")=="pass" and report.get("problems")==[],"BINDING_POSTFLIGHT_DRIFT")


def record_binding_success(n,record,scope,args):
    result={"status":"rollback_capacity_binding_verified","scope_sha256":args.scope_sha,"release_id":args.release_id,"capacity":scope["approved_capacity"],"removed":0,"production_release_approved":False,"provider_writes":False}
    if scope.get("recovery_fault"):result["native_breaker_revalidated"]=True
    immutable_record(n,record/"result.json",result);print(json.dumps(result,sort_keys=True))


def exact_binding_fault(control,recorded,evaluated,*,repaired,anchor):
    """Maintenance admission for this single known failed-unit fault only."""
    baseline=control["last_known_good"]["manifest"]; breaker=control["circuit_breaker"]
    need(baseline.get("complete") is True and all(baseline.get(k)==anchor for k in
         ("revision","host_revision","runtime_revision","mcp_revision")),"BINDING_RECOVERY_LKG")
    need(breaker.get("state")=="open" and breaker.get("source")=="production_drift_watchdog"
         and breaker.get("reason")=="continuous_production_drift_detected"
         and breaker.get("problem_count")==1 and breaker.get("problem_kinds")==["failed_system_unit"],"BINDING_RECOVERY_BREAKER")
    for report in (recorded,evaluated):
        stamp=datetime.fromisoformat(report["observed_at"])
        need(stamp.utcoffset() is not None and 0<=(now()-stamp).total_seconds()<=180,"BINDING_RECOVERY_STALE_DRIFT")
    recorded_fault=recorded.get("status")=="drift_detected" and recorded.get("problems")==[RECOVERY_FAULT]
    recorded_clean=recorded.get("status")=="pass" and recorded.get("problems")==[]
    need(recorded_fault or (repaired and recorded_clean),"BINDING_RECOVERY_RECORDED_DRIFT")
    problems=evaluated.get("problems"); expected=sorted([RECOVERY_FAULT,REPORTER_FAULT],key=lambda r:r["unit"])
    failed=evaluated.get("status")=="drift_detected" and problems in ([RECOVERY_FAULT],expected)
    recovering=repaired and ((evaluated.get("status")=="drift_detected" and problems==[REPORTER_FAULT]) or
                             (evaluated.get("status")=="pass" and problems==[]))
    need(failed or recovering,"BINDING_RECOVERY_UNRELATED_DRIFT")
    return problems


def unit_properties(p,unit,keys):
    raw=p["command"](["/usr/bin/systemctl","show",unit,*["-p"+k for k in keys]]).decode()
    values=dict(line.split("=",1) for line in raw.splitlines() if "=" in line)
    need(set(values)==set(keys),"BINDING_RECOVERY_UNIT_PROPERTIES")
    return values


def verify_binding_fault(n,p,h,guard,anchor,*,repaired,reporter_pins):
    need(guard._held and guard._source_sha()==anchor,"BINDING_RECOVERY_LOCK_OR_SOURCE")
    if repaired and guard.host_mutation_quiescent():return
    control=json.loads(p["read"](n["ROOT_CONTROL"],0,0o600));recorded=json.loads(p["read"](MANAGER/"production-drift.json",0,0o600))
    h.readback.verify_legacy_anchor(h.readback.verify_live(),control["last_known_good"]["manifest"])
    need(digest(p["read"](DRIFT_EVALUATOR,0))==p["PINNED"][str(DRIFT_EVALUATOR)],"BINDING_RECOVERY_DRIFT_EVALUATOR_PIN")
    probe=("import json,sys;from pathlib import Path;p=Path(sys.argv[1]);n={'__name__':'native_drift_preflight','__file__':str(p)};"
           "exec(compile(p.read_bytes(),str(p),'exec'),n);print(json.dumps(n['evaluate'](json.loads(Path(sys.argv[2]).read_text()))))")
    evaluated=json.loads(p["command"](["/usr/bin/python3","-I","-B","-c",probe,str(DRIFT_EVALUATOR),str(DESIRED)],75))
    problems=exact_binding_fault(control,recorded,evaluated,repaired=repaired,anchor=anchor)
    if RECOVERY_FAULT in problems:
        keys=("LoadState","ActiveState","MainPID","Result","InvocationID")
        unit=unit_properties(p,RECOVERY_UNIT,keys); invocation=unit.pop("InvocationID")
        need(unit=={"LoadState":"loaded","ActiveState":"failed","MainPID":"0","Result":"exit-code"} and re.fullmatch(r"[0-9a-f]{32}",invocation),"BINDING_RECOVERY_UNIT_STATE")
        log=p["command"](["/usr/bin/journalctl","--no-pager","--output=cat","_SYSTEMD_INVOCATION_ID="+invocation])
        need(b"ScopedBackportDenied: SCOPED_BACKPORT_COORDINATED_INSTALLED_SOURCE_DRIFT" in log,"BINDING_RECOVERY_CAUSE")
    if REPORTER_FAULT in problems:
        need(bool(reporter_pins) and all(digest(p["read"](Path(path),0))==pin for path,pin in reporter_pins.items()),"BINDING_RECOVERY_REPORTER_PIN")
        keys=("LoadState","ActiveState","MainPID","Result","ExecMainCode","ExecMainStatus")
        need(unit_properties(p,DRIFT_REPORTER_UNIT,keys)=={"LoadState":"loaded","ActiveState":"failed","MainPID":"0","Result":"exit-code","ExecMainCode":"1","ExecMainStatus":"2"},"BINDING_RECOVERY_REPORTER_STATE")
    need(not list((MANAGER/"protected-transitions/requests").glob("*.json")),"BINDING_RECOVERY_PENDING_TRANSITION")


# Isolated Owner-approved maintenance of historical rollback *containers*.
# The normal release-scoped retention selector and its installed policy remain
# unchanged. This maintenance path reuses the same Root archive/restore ports,
# immutable receipts, existing Entra Owner verifier and dual host locks.
MAINT_ACTION = "RETIRE-EXACT-OLDER-ROLLBACKS-KEEP-TWO"
MAINT_CONFIG = "config/operations/rollback-retention-maintenance-v1.json"
MAINT_LEDGER = Path("/var/lib/jason-owner-release/rollback-two-maintenance")
MAINT_ARCHIVE = ARCHIVE / "rollback-two-maintenance"
MAINT_NAME = re.compile(r"(jason-[a-z0-9][a-z0-9-]{0,62})-rollback-[A-Za-z0-9_.-]+\Z")


def maintenance_configuration(code, normal):
    policy = json.loads(code[MAINT_CONFIG])
    need(set(policy) == {
        "schema_version", "retain_newest_per_category", "exact_removals",
        "minimum_stopped_age_days", "maximum_archive_bytes_per_container",
        "archive_and_cold_restore_required", "exact_authenticated_owner_approval_required",
        "preserve_images_and_volumes", "original_container_id_recreation_supported"
    } and policy["schema_version"] == "1.0"
         and policy["retain_newest_per_category"] == 2
         and policy["exact_removals"] == 29
         and policy["minimum_stopped_age_days"] == 0
         and type(policy["maximum_archive_bytes_per_container"]) is int
         and 536870912 <= policy["maximum_archive_bytes_per_container"] <= 1073741824
         and policy["archive_and_cold_restore_required"] is True
         and policy["exact_authenticated_owner_approval_required"] is True
         and policy["preserve_images_and_volumes"] is True
         and policy["original_container_id_recreation_supported"] is False,
         "MAINTENANCE_EXACT_CONFIGURATION")
    need(normal["schema_version"] == "2.0"
         and normal["exact_authenticated_owner_approval_required"] is True
         and normal["archive_and_readback_before_removal_required"] is True
         and normal["cold_restore_required"] is True
         and normal["preserve_native_capacity_limit"] is True,
         "MAINTENANCE_INSTALLED_POLICY_SAFETY")
    return policy


def maintenance_inventory(command, planner, config):
    all_names = command([DOCKER, "ps", "-a", "--format", "{{.Names}}"]).decode().splitlines()
    need(len(all_names) == len(set(all_names))
         and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name) for name in all_names),
         "MAINTENANCE_DOCKER_INVENTORY")
    names = sorted(x for x in all_names if "-rollback" in x)
    need(names and all(MAINT_NAME.fullmatch(n) for n in names), "MAINTENANCE_ROLLBACK_NAME")
    rows = json.loads(command([DOCKER, "inspect", "--type", "container", "--size", *names]))
    need(sorted(r["Name"][1:] for r in rows) == names
         and len({r["Id"] for r in rows}) == len(names),
         "MAINTENANCE_EXACT_INVENTORY")
    grouped = {}
    by_name = {}
    for row in rows:
        name = row["Name"][1:]
        role = MAINT_NAME.fullmatch(name)[1]
        state = row["State"]
        need(HEX.fullmatch(row["Id"]) and row["Image"].startswith("sha256:")
             and HEX.fullmatch(row["Image"][7:])
             and state["Running"] is False and state["Status"] in ("exited", "created")
             and not row["HostConfig"]["AutoRemove"]
             and isinstance(row["Mounts"], list)
             and all(m["Type"] == "bind" for m in row["Mounts"])
             and type(row["SizeRootFs"]) is int and 0 < row["SizeRootFs"]
             and type(row["SizeRw"]) is int and row["SizeRw"] >= 0,
             "MAINTENANCE_CONTAINER_NOT_COLD")
        d = {"name": name, "role": role, "id": row["Id"], "image": row["Image"],
             "metadata_sha256": digest(planner["normalize_inspect"](row)),
             "created_at": row["Created"], "state": state["Status"],
             "rootfs_bytes": row["SizeRootFs"], "writable_bytes": row["SizeRw"]}
        by_name[name] = (d, row)
        grouped.setdefault(role, []).append(d)
    keep = []
    remove = []
    categories = {}
    for role, members in sorted(grouped.items()):
        members.sort(key=lambda d: (d["created_at"], d["id"]), reverse=True)
        retained = members[:config["retain_newest_per_category"]]
        targets = members[config["retain_newest_per_category"]:]
        need(all(d["state"] == "exited"
                 and d["rootfs_bytes"] < config["maximum_archive_bytes_per_container"]
                 and d["writable_bytes"] < config["maximum_archive_bytes_per_container"]
                 for d in targets), "MAINTENANCE_TARGET_NOT_ELIGIBLE")
        keep.extend(retained)
        remove.extend({"target": d, "retained_siblings": retained,
                       "cold_restore_required": True} for d in targets)
        categories[role] = {"before": len(members), "keep": len(retained),
                            "remove": len(targets)}
    need(len(remove) == config["exact_removals"]
         and len(keep) == len(names) - len(remove)
         and not {x["target"]["id"] for x in remove} & {x["id"] for x in keep},
         "MAINTENANCE_EXACT_TWO_PER_CATEGORY")
    remove.sort(key=lambda r: (r["target"]["created_at"], r["target"]["id"]))
    return {"before_names": names, "after_names": sorted(d["name"] for d in keep),
            "retirements": remove, "keepers": sorted(keep, key=lambda d: d["name"]),
            "categories": categories}, by_name


def maintenance_reference_fingerprints(retirements):
    targets = [r["target"] for r in retirements]
    fingerprints = {}
    for root in REFERENCE_ROOTS:
        if not root.exists():
            continue
        need(not root.is_symlink() and root.is_dir(), "MAINTENANCE_REFERENCE_ROOT")
        for directory, dirs, files in os.walk(root, followlinks=False):
            if Path(directory).is_relative_to(MAINT_LEDGER):
                dirs[:] = []
                continue
            dirs[:] = [n for n in dirs
                       if n not in ("source", "trusted", "native", "secrets", "keys", "__pycache__")]
            need(not any((Path(directory) / n).is_symlink() for n in dirs),
                 "MAINTENANCE_REFERENCE_SYMLINK")
            for name in files:
                if not name.endswith(".json") or any(
                    part in name.lower() for part in ("credential", "secret", "private-key", "token")
                ):
                    continue
                path = Path(directory) / name
                raw = read(path)
                if any(any(s.encode() in raw for s in (
                    d["name"], d["id"], d["id"][:12])) for d in targets):
                    fingerprints[str(path)] = digest(raw)
    return fingerprints


def maintenance_health(h, guard, command):
    need(guard.host_mutation_quiescent() and audit_accepted(),
         "MAINTENANCE_BREAKER_OR_AUDIT")
    h.verify_installed_policy()
    active = h.active_staged_offer()
    if active is not None:
        m = active["manifest"]
        journal = h.root_json(h.PRIVATE / "transactions" / (m["release_id"] + ".json"))
        need(journal.get("status") == "outcome_recorded"
             and journal.get("outcome") == "production_components_verified"
             and journal.get("manifest_sha256") == digest(m),
             "MAINTENANCE_ACTIVE_RELEASE_NOT_TERMINAL")
    for folder in (h.PRIVATE / "transactions", h.ROOT_STATE / "transactions"):
        for path in folder.glob("release-*.json"):
            prior = h.root_json(path)
            need(prior.get("outcome") in h.RESOLVED | {"production_pair_verified"},
                 "MAINTENANCE_UNRESOLVED_RELEASE")
    need(not any((Path("/var/lib/jason/authority/scoped-backport-release") / "requests").glob("*.json")),
         "MAINTENANCE_PENDING_REQUEST")
    actual = h.readback.inspect_components()
    need(bool(actual) and h.readback.verify_live() is not None,
         "MAINTENANCE_COMPONENT_READBACK")
    running = command([DOCKER, "ps", "--format", "{{.Names}}|{{.ID}}|{{.Image}}"]).decode().splitlines()
    return {"components": actual, "running": sorted(
        item for item in running if item.startswith(("jason-", "openbao|"))
    )}


def maintenance_verify_present(command, planner, plan, completed, source):
    names = command([DOCKER, "ps", "-a", "--format", "{{.Names}}"]).decode().splitlines()
    expected = set(plan["before_names"]) - set(completed)
    need(set(n for n in names if "-rollback" in n) == expected,
         "MAINTENANCE_INVENTORY_CHANGED")
    if not expected:
        return
    rows = json.loads(command([DOCKER, "inspect", "--type", "container", "--size", *sorted(expected)]))
    expected_d = {d["name"]: d for d in plan["keepers"]}
    expected_d.update({r["target"]["name"]: r["target"] for r in plan["retirements"]})
    need(len(rows) == len(expected)
         and all(r["Name"][1:] in expected
             and r["Id"] == expected_d[r["Name"][1:]]["id"]
             and r["Image"] == expected_d[r["Name"][1:]]["image"]
             and digest(planner["normalize_inspect"](r))
                 == expected_d[r["Name"][1:]]["metadata_sha256"]
             for r in rows), "MAINTENANCE_METADATA_CHANGED")


def run_independent_rollback_maintenance(args, n, p, code, planner):
    need(os.geteuid() == 0 and sys.flags.isolated == 1
         and SHA.fullmatch(args.candidate), "MAINTENANCE_ROOT_SOURCE")
    sys.path.insert(0, str(INSTALL))
    from tools import scoped_backport_coordinated_host as h
    from tools.pmv4_host_release_guard import IndependentHostGuard
    normal = planner["validate_policy"](json.loads(read(
        Path("/etc/jason-owner-release/rollback-retention-policy-v2.json"))))
    config = maintenance_configuration(code, normal)
    record = MAINT_LEDGER / args.candidate
    destination = MAINT_ARCHIVE / args.candidate
    source_hashes = {name: digest(raw) for name, raw in code.items()}
    def current_source():
        remote = p["command"]([*p["USER"], "/usr/bin/git", "ls-remote",
            "https://github.com/al-teamaot-com/jason.git", "refs/heads/main"]).decode().split()
        need(remote == [args.candidate, "refs/heads/main"],
             "MAINTENANCE_PROTECTED_MAIN_CHANGED")
    def build_scope():
        current_source()
        baseline = maintenance_health(h, guard, p["command"])
        plan, by_name = maintenance_inventory(p["command"], planner, config)
        ref = maintenance_reference_fingerprints(plan["retirements"])
        verified = verified_rollback_points(h, normal)
        need(isinstance(verified, dict), "MAINTENANCE_VERIFIED_READER")
        to_archive = {}
        for role, counts in plan["categories"].items():
            if not counts["remove"]:
                continue
            keep = [d for d in plan["keepers"] if d["role"] == role]
            if not all(d["id"] in verified for d in keep):
                to_archive.update({d["id"]: d for d in keep})
        scope = {
            "schema_version": "1.0", "action": MAINT_ACTION,
            "policy": {"candidate_sha": args.candidate,
                       "rollback_sha": baseline["components"].get("host_revision",
                            "d1b8c196dadd4b672ec8ba47075f27bb61c98d63")},
            "source_files_sha256": source_hashes,
            "maintenance_config": config,
            "normal_retention_policy_sha256": digest(normal),
            "plan": plan, "historical_reference_fingerprints": ref,
            "historical_reference_count": len(ref),
            "unverified_keeper_cold_archive_ids": sorted(to_archive),
            "baseline": baseline,
            "installation_targets": [str(record), str(destination)],
            "queue_cutover": False, "provider_writes": False,
            "production_deployment": False,
            "original_container_id_recreation_supported": False,
            "image_or_volume_removal_allowed": False,
            "archival_before_retirement": True,
        }
        return scope, by_name
    guard = IndependentHostGuard()
    if args.resume:
        private_directory(MAINT_LEDGER, n)
        private_directory(record, n)
        approval = json.loads(read(record / "approval.json", private=True))
        scope = approval["scope"]
        need(scope["action"] == MAINT_ACTION
             and scope["policy"]["candidate_sha"] == args.candidate
             and digest(scope) == approval["scope_sha256"] == args.scope_sha
             and approval["owner_oid"] == OWNER_OID
             and scope["source_files_sha256"] == source_hashes
             and scope["maintenance_config"] == config
             and 0 <= (now() - datetime.fromisoformat(approval["approved_at"])).total_seconds() <= 28800,
             "MAINTENANCE_RESUME_APPROVAL")
    else:
        need(not record.exists(), "MAINTENANCE_EXISTING_TRANSACTION")
        with guard.host_release_transaction():
            scope, _ = build_scope()
        sha = digest(scope)
        if not args.apply:
            print(json.dumps({"status": "exact_two_per_category_maintenance_preflight_passed",
                "scope_sha256": sha, "categories": scope["plan"]["categories"],
                "retirements": len(scope["plan"]["retirements"]),
                "historical_reference_count": scope["historical_reference_count"],
                "keeper_extra_cold_archives": len(scope["unverified_keeper_cold_archive_ids"]),
                "read_only": True, "owner_exact_approval_required": True},
                sort_keys=True))
            return
        need(args.scope_sha == sha, "MAINTENANCE_EXACT_SCOPE_REQUIRED")
        owner = n["owner"](scope)
        need(owner == OWNER_OID, "MAINTENANCE_OWNER_IDENTITY")
        with guard.host_release_transaction():
            again, _ = build_scope()
            need(again == scope, "MAINTENANCE_SCOPE_CHANGED_AFTER_APPROVAL")
            private_directory(MAINT_LEDGER, n, create=True)
            private_directory(record, n, create=True)
            immutable_record(n, record / "approval.json", {
                "scope": scope, "scope_sha256": sha,
                "owner_oid": owner, "approved_at": now().isoformat()
            })
    current_source()
    plan = scope["plan"]
    needed = len(plan["retirements"])
    complete = set()
    for retirement in plan["retirements"]:
        item = record / (retirement["target"]["id"] + ".json")
        if item.exists():
            entry = json.loads(read(item, private=True))
            need(entry.get("status") == "archived_and_retired"
                 and entry.get("scope_sha256") == args.scope_sha
                 and entry.get("retirement") == retirement,
                 "MAINTENANCE_PREVIOUS_RECEIPT_CHANGED")
            complete.add(retirement["target"]["name"])
    with guard.host_release_transaction():
        current_source()
        need(maintenance_health(h, guard, p["command"]) == scope["baseline"]
             and maintenance_reference_fingerprints(plan["retirements"])
                 == scope["historical_reference_fingerprints"],
             "MAINTENANCE_PROTECTED_REFERENCES_CHANGED")
        maintenance_verify_present(p["command"], planner, plan, complete, config)
        capacity_policy = {**normal,
            "maximum_archive_bytes_per_container": config["maximum_archive_bytes_per_container"]}
        archive_destination(n, needed + len(scope["unverified_keeper_cold_archive_ids"]),
                            config["maximum_archive_bytes_per_container"], capacity_policy)
        private_directory(MAINT_ARCHIVE, n, create=True)
        private_directory(destination, n, create=True)
        for keeper in plan["keepers"]:
            if keeper["id"] not in scope["unverified_keeper_cold_archive_ids"]:
                continue
            row = json.loads(p["command"]([DOCKER, "inspect", "--type", "container",
                                           "--size", keeper["id"]]))[0]
            retirement = {"target": keeper, "retained_siblings": [],
                          "cold_restore_required": True, "keeper_only": True}
            sub = destination / keeper["id"]
            archive_exact(n, planner, sub, args.scope_sha, retirement, row,
                          config["maximum_archive_bytes_per_container"])
            cold_restore_exact(n, p["command"], planner, sub, args.scope_sha, retirement,
                               config["maximum_archive_bytes_per_container"],
                               maximum_layers=normal.get("maximum_image_layers", 128))
        for retirement in plan["retirements"]:
            d = retirement["target"]
            sub = destination / d["id"]
            if d["name"] in complete:
                cold_restore_proof(n, planner, sub, args.scope_sha, retirement,
                                   config["maximum_archive_bytes_per_container"],
                                   maximum_layers=normal.get("maximum_image_layers", 128))
                continue
            row = json.loads(p["command"]([DOCKER, "inspect", "--type", "container",
                                           "--size", d["id"]]))[0]
            archive_exact(n, planner, sub, args.scope_sha, retirement, row,
                          config["maximum_archive_bytes_per_container"])
            cold_restore_exact(n, p["command"], planner, sub, args.scope_sha, retirement,
                               config["maximum_archive_bytes_per_container"],
                               maximum_layers=normal.get("maximum_image_layers", 128))
        # All targets and any otherwise unverified keepers are cold-restorable
        # before the first non-force removal. No image, volume or live-service
        # removal is part of this approval.
        for retirement in plan["retirements"]:
            d = retirement["target"]
            if d["name"] in complete:
                continue
            need(maintenance_health(h, guard, p["command"]) == scope["baseline"]
                 and maintenance_reference_fingerprints(plan["retirements"])
                    == scope["historical_reference_fingerprints"],
                 "MAINTENANCE_PRE_REMOVAL_GOVERNANCE")
            maintenance_verify_present(p["command"], planner, plan, complete, config)
            sub = destination / d["id"]
            proof = cold_restore_proof(n, planner, sub, args.scope_sha, retirement,
                         config["maximum_archive_bytes_per_container"],
                         maximum_layers=normal.get("maximum_image_layers", 128))
            approved = json.loads(read(record / "approval.json", private=True))
            need(approved["scope"] == scope
                 and approved["owner_oid"] == OWNER_OID
                 and approved["scope_sha256"] == args.scope_sha == digest(scope)
                 and 0 <= (now() - datetime.fromisoformat(
                     approved["approved_at"])).total_seconds() <= 28800,
                 "MAINTENANCE_EXACT_APPROVAL_EXPIRED_OR_CHANGED")
            p["command"]([DOCKER, "rm", d["id"]])
            remaining = p["command"]([DOCKER, "ps", "-a", "--format", "{{.Names}}"]).decode().splitlines()
            need(d["name"] not in remaining, "MAINTENANCE_RETIREMENT_NOT_VERIFIED")
            complete.add(d["name"])
            immutable_record(n, record / (d["id"] + ".json"), {
                "scope_sha256": args.scope_sha, "retirement": retirement,
                "archive_receipt_sha256": digest(proof), "status": "archived_and_retired"
            })
            print("MAINTENANCE_RETIRED=" + d["name"], flush=True)
        maintenance_verify_present(p["command"], planner, plan, complete, config)
        need(sorted(complete) == sorted(r["target"]["name"] for r in plan["retirements"])
             and maintenance_health(h, guard, p["command"]) == scope["baseline"],
             "MAINTENANCE_POSTFLIGHT")
        result = {
            "status": "two_per_category_retention_verified",
            "scope_sha256": args.scope_sha,
            "removed": needed, "remaining": len(plan["keepers"]),
            "categories": plan["categories"],
            "no_service_restart": True,
            "image_or_volume_removal": False,
            "historical_reference_records_preserved": scope["historical_reference_count"]
        }
        immutable_record(n, record / "result.json", result)
        print(json.dumps(result, sort_keys=True), flush=True)
