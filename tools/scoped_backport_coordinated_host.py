#!/usr/bin/env python3
"""Native host ports for the coordinated profile; source alone grants no authority.

The separately approved root installation must attest this module, its full
dependency closure, native helper, exact profile, source cache, shared control
readers and scheduled recovery. No operator-controlled checkout runs as root.
The original v1 request schema and authority remain unchanged.
"""
from __future__ import annotations

from contextlib import contextmanager
import ast
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import stat
import tempfile
import time
from typing import Mapping

from tools import scoped_backport_coordinated as co
from tools import scoped_backport_component_readback as readback
from implementation.kernel.signed_owner_release_v2 import (
    read_retired_release_policy, require_retired_release_mode,
    require_normal_deployment_enabled, read_normal_release_approval_channel,
    OWNER_PRINCIPAL,
)
from tools.pmv4_host_release_guard import IndependentHostGuard, HostGateDenied
from tools.scoped_backport_native_host import (
    NativeScopedBackportHost, ROOT_STATE, CONTROL, DRIFT, FREEZE,
    TRUST_KEY, APPROVAL, exact_file, root_directory, root_json,
    atomic_root_json, run, source, utcnow,
)
from tools.scoped_backport_release import canonical, digest, deny, require_sha, require_hash
from implementation.kernel.signed_owner_release import read_pinned_root_owner_public_key

INSTALL = Path("/usr/local/lib/jason/scoped-backport")
INSTALLED = INSTALL / "tools/scoped_backport_coordinated_host.py"
POLICY = Path("/etc/jason-owner-release/scoped-backport-coordinated-installed.json")
PRIVATE = ROOT_STATE / "coordinated"
TEAMS_OBJECTIVES = Path("/var/lib/jason-owner-release/objectives")
MANIFEST = PRIVATE / "manifest.json"
PROFILE = PRIVATE / "profile.json"
REPO = PRIVATE / "source.git"
NATIVE = INSTALL / "tools/coordinated_deploy_live_container.py"
DESIRED = Path("/etc/jason/release-readback-recovery/production-desired-state.json")
READBACK = readback.READBACK
CONTROL_HELPER = INSTALL / "tools/scoped_backport_component_readback.py"
HEALTH = {
    "jason-runtime": (8080, "python"),
    "jason-mcp-pilot": (8000, "python"),
    "jason-teams-gateway": (3979, "node"),
}
RESOLVED = {"production_components_verified", "rollback_verified", "failed_before_mutation"}
OWNER_UAT_SOURCE = "config/communications/owner-uat-coordinated-canary.json"
OWNER_UAT_COMPONENTS = ("jason-runtime", "jason-mcp-pilot")
OWNER_UAT_READBACK_DIRECTORY = "/etc/jason-owner-release/coordinated-readback"
OWNER_UAT_BIND = ("bind", OWNER_UAT_READBACK_DIRECTORY, OWNER_UAT_READBACK_DIRECTORY, False)
IT_GLUE_WRITE_SOURCE = "config/integrations/it-glue-governed-write-activation.json"
IT_GLUE_WRITE_HOST = Path("/run/jason-runtime-credentials/openbao/it-glue-write")
IT_GLUE_WRITE_DEST = "/run/jason-secrets/openbao/it-glue-write"
IT_GLUE_WRITE_PROFILES = frozenset({"governed-records-notes-v4", "governed-records-crud-v5"})
IT_GLUE_CRUD_COMPONENTS = ("jason-runtime", "jason-mcp-pilot")
IT_GLUE_CLAIMS_PATH = Path("/var/lib/jason/authority/itglue-create-claims.sqlite3")
IT_GLUE_WRITE_BINDS = tuple(("bind", str(IT_GLUE_WRITE_HOST / key),
                              IT_GLUE_WRITE_DEST + "/" + key, False)
                             for key in ("role_id", "secret_id"))


# Exact Phase 1 configuration activation. Never a generic environment or
# provider-grant port; the Root-owned live image remains read-only.
FINANCE_LORI_PROFILE = "aot-finance-lori-only-policy-v1"
FINANCE_LORI_SOURCE = "config/financial-document-discovery-v1.json"
FINANCE_LORI_MAILBOX = "lori@teamaot.com"
FINANCE_LORI_SUBJECT = "jason-financial-mail-intake"
FINANCE_LORI_CLIENT = "client-aot-internal"
FINANCE_LORI_TENANT = "f7054323-d52b-4863-8c2f-1898f0b6077c"
FINANCE_LORI_OBJECT = "9c1f68eb-97b3-4952-9d8b-839e1820c29e"
FINANCE_LORI_ENV_KEY = "JASON_FINANCIAL_DOCUMENT_DISCOVERY_POLICY_PATH"
FINANCE_LORI_IMAGE_PATH = "/app/config/financial-document-discovery-v1.json"
# Reuse the existing financial-statement maintenance audit state and tables,
# without introducing a second database, service, identity or scheduler.
FINANCE_AUDIT_DIR = "/var/lib/jason/financial-statements"
FINANCE_AUDIT_DB = FINANCE_AUDIT_DIR + "/maintenance.sqlite3"
FINANCE_AUDIT_ENV_KEY = "JASON_FINANCIAL_STATEMENT_STATE_DB"
FINANCE_AUDIT_BIND = ("bind", FINANCE_AUDIT_DIR, FINANCE_AUDIT_DIR, True)


# These exact paths are part of the independently reviewed installation.
# In particular, an installed host adapter without a native recovery dispatcher
# and migrated readers is NOT a production-eligible release path.
FILES = {
    "host": INSTALLED,
    "coordinator": INSTALL / "tools/scoped_backport_coordinated.py",
    "native_v1_host": INSTALL / "tools/scoped_backport_native_host.py",
    "native_v1_core": INSTALL / "tools/scoped_backport_release.py",
    "owner_proof": INSTALL / "implementation/kernel/signed_owner_release.py",
    "normal_owner_proof": INSTALL / "implementation/kernel/signed_owner_release_v2.py",
    "native_deploy": NATIVE,
    "native_projection": INSTALL / "tools/pmv4_mcp_projection.py",
    "readback": CONTROL_HELPER,
    "host_guard": INSTALL / "tools/pmv4_host_release_guard.py",
    "dispatch": INSTALL / "tools/scoped_backport_coordinated_root.py",
    "recovery_service": Path("/etc/systemd/system/jason-scoped-backport-recovery.service"),
    "recovery_timer": Path("/etc/systemd/system/jason-scoped-backport-recovery.timer"),
    "request_service": Path("/etc/systemd/system/jason-scoped-backport-requests.service"),
    "request_path": Path("/etc/systemd/system/jason-scoped-backport-requests.path"),
    "desired_state": DESIRED,
    "normal_request_dispatch": Path("/etc/systemd/system/jason-scoped-backport-requests.service.d/95-coordinated-normal-release.conf"),
    "normal_approval_watch": Path("/etc/systemd/system/jason-scoped-backport-requests.path.d/95-coordinated-normal-release.conf"),
    "normal_recovery_dispatch": Path("/etc/systemd/system/jason-scoped-backport-recovery.service.d/95-coordinated-normal-release.conf"),
}
RETENTION_REVIEW_FILES = {
    "retention_review_planner": INSTALL / "tools/rollback_retention_plan.py",
    "retention_review_native": INSTALL / "tools/rollback_retention_native.py",
    "retention_review_policy": Path("/etc/jason-owner-release/rollback-retention-policy-v2.json"),
}


RELEASE_LIFECYCLE_FILES = {
    "release_selection": INSTALL / "implementation/kernel/native_release_selection.py",
    "source_admission": INSTALL / "tools/manual_release_scope.py",
}


def installed_file_closure(policy):
    keys = set(policy["file_sha256"])
    if keys == set(FILES):
        return FILES
    if policy["schema_version"] == "3.0":
        for optional in (RETENTION_REVIEW_FILES, RELEASE_LIFECYCLE_FILES,
                         {**RETENTION_REVIEW_FILES, **RELEASE_LIFECYCLE_FILES}):
            if keys == set(FILES) | set(optional):
                return {**FILES, **optional}
    deny("COORDINATED_INSTALL_CLOSURE")


def retention_review_installed(policy):
    return set(RETENTION_REVIEW_FILES) <= set(installed_file_closure(policy))


POLICY_FIELDS = {
    "schema_version", "manifest_sha256", "profile_sha256", "source_sha",
    "file_sha256", "native_reader_migration_receipt_sha256",
}
MIGRATION = Path("/etc/jason-owner-release/coordinated-reader-migration.json")
MIGRATION_FIELDS = {
    "schema_version", "source_sha", "installed_readers", "native_readback_verified",
    "original_authority_preserved",
}
REUSABLE_POLICY_FIELDS = (POLICY_FIELDS - {"manifest_sha256", "profile_sha256"}) | {
    "allowed_targets", "per_release_review_required",
}
ACTIVE_OFFER_FIELDS = {"schema_version", "release_id", "offer_sha256"}
STAGED_OFFER_FIELDS = {"schema_version", "manifest", "profile", "review_source_sha", "eligibility"}
REQUIRED_READERS = {
    "pmv4_host_release_guard.py", "jason_self_heal_watchdog.py",
    "release_control_transition_worker.py",
}

MANAGER_ROOT = Path("/usr/local/lib/jason/pmv4-e-engineering-manager")
MANAGER_RECEIPT = Path("/etc/jason-owner-release/pmv4-e/engineering-manager-system-authorized.json")
MANAGER_RETIREMENT = MANAGER_RECEIPT.with_name("engineering-timer-retirement-accepted.json")
MANAGER_GUARD = MANAGER_ROOT / "manager_guard.py"
WATCHDOG_LIVE = Path("/home/al/.local/lib/jason/jason_self_heal_watchdog.py")
TRANSITION_SUCCESSOR = INSTALL / "tools/release_control_transition_worker.py"


def trusted_directory(path: Path) -> None:
    for p in (path, *path.parents):
        m = p.lstat()
        if p.is_symlink() or not stat.S_ISDIR(m.st_mode) or m.st_uid != 0 or m.st_mode & 0o022:
            deny("COORDINATED_DIRECTORY_CUSTODY")


def trusted_bytes(path: Path, *, max_size: int = 1_000_000) -> bytes:
    trusted_directory(path.parent)
    return exact_file(path, uid=0, max_size=max_size)


def verify_effective_schedule() -> None:
    """The existing units must execute the reviewed fixed successor, not
    merely have installed source files. Preserve the original v1 ExecStart.
    """
    entry = str(FILES["dispatch"])
    for unit, field, path, action, timeout_value in (
        ("jason-scoped-backport-requests.service", "normal_request_dispatch",
         "/usr/local/lib/jason/scoped-backport/tools/scoped_backport_native_root.py", "promote-approved", "1h"),
        ("jason-scoped-backport-recovery.service", "normal_recovery_dispatch",
         "/usr/local/lib/jason/scoped-backport/tools/scoped_backport_native_recovery.py", "recover-scheduled", "30min"),
    ):
        values = {}
        raw = run("systemctl", "show", unit, "-p", "DropInPaths", "-p", "ExecStart",
                  "-p", "ExecStartPost", "-p", "ReadWritePaths", "-p", "TimeoutStartUSec", timeout=12).stdout.decode()
        for line in raw.splitlines():
            if "=" in line:
                k,v=line.split("=",1); values[k]=v
        if (values.get("DropInPaths","").split() != [str(FILES[field])]
                or path not in values.get("ExecStart","")
                or f"/usr/bin/python3 -I -B {entry} {action}" not in values.get("ExecStartPost","")
                or values.get("TimeoutStartUSec") != timeout_value
                or str(READBACK.parent) not in values.get("ReadWritePaths","").split()
                or "/etc/jason-owner-release" in values.get("ReadWritePaths","").split()
                or "/etc/jason-owner-release/normal-release-policy" in values.get("ReadWritePaths","").split()):
            deny("COORDINATED_EFFECTIVE_SCHEDULE_DRIFT")
    raw=run("systemctl","show","jason-scoped-backport-requests.path",
            "-p","DropInPaths","-p","Paths",timeout=12).stdout.decode()
    # systemd 255 emits one Paths= property per path specification.
    # Retain every row; require precisely the reviewed PathChanged watches.
    values = {}
    paths = []
    for line in raw.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key == "Paths":
            paths.append(value)
        else:
            if key in values:
                deny("COORDINATED_EFFECTIVE_APPROVAL_WATCH_DRIFT")
            values[key] = value
    expected_paths = [
        "/var/lib/jason/authority/scoped-backport-release/requests (PathChanged)",
        "/var/lib/jason/authority/scoped-backport-release/owner-approvals (PathChanged)",
    ]
    if (values.get("DropInPaths","").split() != [str(FILES["normal_approval_watch"])]
            or sorted(paths) != sorted(expected_paths)):
        deny("COORDINATED_EFFECTIVE_APPROVAL_WATCH_DRIFT")
    trusted_directory(READBACK.parent)


def validate_staged_offer(value: Mapping) -> dict:
    if not isinstance(value, dict) or set(value) != STAGED_OFFER_FIELDS or value["schema_version"] != "3.0":
        deny("COORDINATED_STAGED_OFFER_SCHEMA")
    m = co.validate_manifest(value["manifest"])
    co.validate_profile(value["profile"], m)
    require_sha(value["review_source_sha"], "REVIEW_SOURCE")
    e = value["eligibility"]
    expected = {
        **({"standing_authority": True} if m["standing_authority"] is True else {}),
        "schema_version": "3.0", "release_id": m["release_id"],
        "candidate_sha": m["candidate_sha"], "rollback_sha": m["rollback_sha"],
        "manifest_sha256": digest(m), "scope_sha256": m["scope_sha256"],
        "release_policy_sha256": m.get("release_policy_sha256"),
        "status": "native_coordinated_eligible_not_approved",
        "production_mutations": False, "provider_writes": False, "owner_approval_recorded": False,
    }
    if (m["schema_version"] != "3.0" or not isinstance(e, dict)
            or set(e) != set(expected) | {"observed_at"}
            or any(e[k] != v for k,v in expected.items())
            or not isinstance(e["observed_at"], str)):
        deny("COORDINATED_STAGED_ELIGIBILITY_SCOPE")
    return dict(value)


def active_staged_offer() -> dict | None:
    pointer = PRIVATE / "active-offer.json"
    if not os.path.lexists(pointer):
        return None
    row = root_json(pointer)
    if (set(row) != ACTIVE_OFFER_FIELDS or row["schema_version"] != "3.0"
            or not isinstance(row["release_id"], str)
            or not re.fullmatch(r"release-[0-9a-f]{16}", row["release_id"])):
        deny("COORDINATED_ACTIVE_OFFER_POINTER")
    require_hash(row["offer_sha256"], "ACTIVE_OFFER")
    root_directory(PRIVATE / "offers")
    offer = validate_staged_offer(root_json(PRIVATE / "offers" / (row["release_id"] + ".json"),
                                            max_size=2_000_000))
    if digest(offer) != row["offer_sha256"] or offer["manifest"]["release_id"] != row["release_id"]:
        deny("COORDINATED_ACTIVE_OFFER_DRIFT")
    return offer


def effective_reader_command(unit: str, *, user: str, argv: list[str]) -> None:
    raw = run("systemctl", "show", unit, "-p", "User", "-p", "ExecStart",
              timeout=12).stdout.decode()
    rows = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
    # The effective command, not a similarly named installed file, is the
    # trusted reader. Reject extra commands and unexpected interpreters.
    commands = re.findall(r"argv\[\]=(.*?) ; ", rows.get("ExecStart", ""))
    if (rows.get("User") != user or len(commands) != 1
            or shlex.split(commands[0]) != argv):
        deny("COORDINATED_EFFECTIVE_READER_COMMAND_DRIFT")


def verified_manager_artifacts() -> dict:
    # Reuse the existing independently installed manager receipt and guard.
    # The active watchdog and development worker are UID1000 artifacts, not
    # root-owned files. The guard verifies their bytes against the immutable
    # root-owned copies and effective native unit topology.
    raw_receipt = trusted_bytes(MANAGER_RECEIPT)
    receipt = json.loads(raw_receipt)
    require_sha(receipt.get("candidate_sha"), "MANAGER_SOURCE")
    expected = receipt
    retired = False
    try:
        root_retirement = json.loads(trusted_bytes(MANAGER_RETIREMENT))
    except FileNotFoundError:
        root_retirement = None
    if root_retirement is not None:
        # A later *Root-published*, exact-Owner retirement scope must be
        # bound to the same immutable manager predecessor, never guessed from
        # an inactive timer, a developer checkout, or a CI-only policy file.
        if (not isinstance(root_retirement, dict)
                or root_retirement.get("action") !=
                    "RETIRE-EXACT-AUTONOMOUS-ENGINEERING-KEEP-WATCHDOG"
                or root_retirement.get("state") != "accepted"
                or root_retirement.get("predecessor_candidate_sha") != receipt["candidate_sha"]
                or root_retirement.get("predecessor_receipt_sha256") != sha256(raw_receipt).hexdigest()):
            deny("COORDINATED_MANAGER_RETIREMENT_PROOF_DENIED")
        expected = root_retirement
        retired = True
        refresh_path = MANAGER_RECEIPT.with_name(
            "release-manager-controller-successor-accepted.json")
        try:
            refresh = json.loads(trusted_bytes(refresh_path))
        except FileNotFoundError:
            refresh = None
        if refresh is not None:
            if (not isinstance(refresh,dict)
                    or refresh.get("schema_version")!="1.0"
                    or refresh.get("action")!=
                        "MAINTAIN-EXACT-RETIRED-PMV4-RELEASE-CONTROLLER"
                    or refresh.get("state")!="accepted"
                    or refresh.get("retirement_candidate_sha")!=root_retirement["candidate_sha"]
                    or refresh.get("retirement_receipt_sha256")!=
                        sha256(trusted_bytes(MANAGER_RETIREMENT)).hexdigest()
                    or refresh.get("previous_runner_sha256")!=
                        root_retirement["artifact_sha256"]["release_manager_host_runner.py"]
                    or refresh.get("rollback_authorized") is not True
                    or refresh.get("provider_writes") is not False
                    or refresh.get("production_authority") is not False):
                deny("COORDINATED_MANAGER_REFRESH_PROOF_DENIED")
            require_sha(refresh.get("candidate_sha"),"MANAGER_REFRESH_CANDIDATE")
            require_hash(refresh.get("guard_sha256"),"MANAGER_REFRESH_GUARD")
            require_hash(refresh.get("runner_sha256"),"MANAGER_REFRESH_RUNNER")
            # An independently authorized Root successor adds a new immutable
            # receipt. Never overwrite the original accepted retirement/refresh.
            advances = MANAGER_RECEIPT.with_name("release-manager-controller-advances")
            if os.path.lexists(advances):
                # Root-installed immutable 0444 controller receipts reside
                # under a Root:Root 0755 directory. The native installer
                # enforces that exact custody; do not apply the unrelated
                # private transaction directory default (0700) here.
                root_directory(advances, mode=0o755)
                entries = list(advances.iterdir())
                if len(entries) > 64:
                    deny("COORDINATED_MANAGER_ADVANCE_UNBOUNDED")
                previous = refresh
                previous_raw = trusted_bytes(refresh_path)
                if entries:
                    require_hash(previous.get("client_sha256"),
                                 "MANAGER_REFRESH_CLIENT")
                pending = {}
                for entry in entries:
                    if (entry.suffix != ".json"
                            or not re.fullmatch(r"[0-9a-f]{40}", entry.stem)):
                        deny("COORDINATED_MANAGER_ADVANCE_FOREIGN_FILE")
                    raw = trusted_bytes(entry)
                    row = json.loads(raw)
                    if (not isinstance(row,dict) or row.get("candidate_sha") != entry.stem
                            or entry.stem in pending):
                        deny("COORDINATED_MANAGER_ADVANCE_FILE_IDENTITY")
                    pending[entry.stem] = (row,raw)
                while pending:
                    children = [(name,row,raw) for name,(row,raw) in pending.items()
                                if row.get("predecessor_candidate_sha") == previous["candidate_sha"]]
                    if len(children) != 1:
                        deny("COORDINATED_MANAGER_ADVANCE_FORK_OR_GAP")
                    name,advance,raw=children[0]
                    fields = {"schema_version","action","state","candidate_sha",
                              "predecessor_candidate_sha","predecessor_receipt_sha256",
                              "retirement_candidate_sha","retirement_receipt_sha256",
                              "scope_sha256","approval_sha256","guard_sha256",
                              "runner_sha256","previous_runner_sha256",
                              "client_sha256","previous_client_sha256","owner_oid",
                              "accepted_at","rollback_authorized","provider_writes",
                              "production_authority"}
                    # Match the native manager guard's reviewed, signed
                    # pinned-controller-only receipt. Historical runner/client
                    # advances retain their unchanged exact schema. Never
                    # accept a no-op or a mixed/extended receipt.
                    controller_fields = {
                        "advance_kind", "previous_host_sha256", "host_sha256",
                        "previous_coordinator_sha256", "coordinator_sha256",
                    }
                    routing_changed = (
                        advance.get("runner_sha256") != advance.get("previous_runner_sha256")
                        or advance.get("client_sha256") != advance.get("previous_client_sha256")
                    )
                    controller_only = (
                        set(advance) == fields | controller_fields
                        and advance.get("advance_kind") == "pinned_controller_only"
                        and all(
                            isinstance(advance.get(k), str)
                            and re.fullmatch(r"[0-9a-f]{64}", advance[k])
                            for k in controller_fields - {"advance_kind"}
                        )
                        # The unchanged host must still be pinned to its
                        # exact signed before/after SHA256 in the receipt.
                        and advance["previous_coordinator_sha256"] != advance["coordinator_sha256"]
                    )
                    if ((set(advance) != fields if routing_changed else not controller_only)
                            or advance.get("schema_version") != "2.0"
                            or advance.get("action") !=
                                "MAINTAIN-EXACT-RETIRED-PMV4-RELEASE-CONTROLLER"
                            or advance.get("state") != "accepted"
                            or advance.get("candidate_sha") in
                                (previous["candidate_sha"],root_retirement["candidate_sha"])
                            or advance.get("predecessor_receipt_sha256") !=
                                sha256(previous_raw).hexdigest()
                            or advance.get("retirement_candidate_sha") !=
                                root_retirement["candidate_sha"]
                            or advance.get("retirement_receipt_sha256") !=
                                sha256(trusted_bytes(MANAGER_RETIREMENT)).hexdigest()
                            or advance.get("previous_runner_sha256") != previous["runner_sha256"]
                            or advance.get("previous_client_sha256") != previous["client_sha256"]
                            or advance.get("rollback_authorized") is not True
                            or advance.get("provider_writes") is not False
                            or advance.get("production_authority") is not False
                            or not isinstance(advance.get("owner_oid"),str)
                            or not re.fullmatch(r"[0-9a-f-]{36}",advance["owner_oid"])):
                        deny("COORDINATED_MANAGER_ADVANCE_NOT_EXACT")
                    for key in ("guard_sha256","runner_sha256","client_sha256",
                                "scope_sha256","approval_sha256"):
                        require_hash(advance.get(key),"COORDINATED_MANAGER_ADVANCE_"+key)
                    if not (routing_changed or controller_only):
                        deny("COORDINATED_MANAGER_ADVANCE_NOT_A_CHANGE")
                    try:
                        accepted = datetime.fromisoformat(advance["accepted_at"])
                        if accepted.tzinfo is None or accepted > datetime.now(timezone.utc):
                            deny("COORDINATED_MANAGER_ADVANCE_TIME")
                    except (KeyError, ValueError, TypeError) as exc:
                        deny("COORDINATED_MANAGER_ADVANCE_TIME")
                    previous,previous_raw=advance,raw
                    del pending[name]
                refresh=previous
            expected = {**root_retirement, "guard_sha256":refresh["guard_sha256"]}
        elif os.path.lexists(MANAGER_RECEIPT.with_name(
                "release-manager-controller-advances")):
            deny("COORDINATED_MANAGER_ADVANCE_WITHOUT_REFRESH")
    require_sha(expected.get("candidate_sha"), "MANAGER_SOURCE")
    require_hash(expected.get("guard_sha256"), "MANAGER_GUARD")
    if sha256(trusted_bytes(MANAGER_GUARD)).hexdigest() != expected["guard_sha256"]:
        deny("COORDINATED_MANAGER_GUARD_DRIFT")
    result = run("runuser", "-u", "al", "--", "/usr/bin/python3", "-I", "-B",
                 str(MANAGER_GUARD), "--status", timeout=130)
    status = json.loads(result.stdout)
    if (status.get("status") != "verified_system_manager"
            or status.get("candidate_sha") != expected["candidate_sha"]
            or status.get("operational_ready") is not True
            or status.get("production_authority") is not False
            or (status.get("engineering_retired") is True) != retired
            or (retired and status.get("system_timers") != ["jason-self-heal-watchdog.timer"])):
        deny("COORDINATED_MANAGER_READBACK_DENIED")
    artifacts = status.get("artifact_sources")
    if not isinstance(artifacts, dict):
        deny("COORDINATED_MANAGER_ARTIFACTS_MISSING")
    expected_root = MANAGER_ROOT / "releases" / expected["candidate_sha"] / "tools"
    checked = {}
    for name in ("jason_self_heal_watchdog.py", "owner_approved_development_worker.py"):
        row = artifacts.get(name)
        pin = (expected.get("artifact_sha256") or {}).get(name)
        path = expected_root / name
        if (not isinstance(row, dict) or row.get("source") != str(path)
                or row.get("sha256") != pin
                or sha256(trusted_bytes(path)).hexdigest() != pin):
            deny("COORDINATED_MANAGER_ARTIFACT_DRIFT")
        checked[name] = (path, pin)
    if retired:
        # Root status must bind the separate successor before this reader can
        # admit the coordinated release controller.
        if refresh is not None:
            if (status.get("controller_successor_sha")!=refresh["candidate_sha"]
                    or (status.get("artifact_sources") or {}).get(
                        "release_manager_host_runner.py",{}).get("sha256")!=
                        refresh["runner_sha256"]):
                deny("COORDINATED_MANAGER_REFRESH_READBACK_CHANGED")
        # The immutable native reader-migration receipt pins the original
        # watchdog's *path* as well as its bytes. A signed retirement does
        # not relocate that reader: preserve the accepted root-custodied
        # original and verify both original and successor images are equal.
        name = "jason_self_heal_watchdog.py"
        legacy = (MANAGER_ROOT / "releases" / receipt["candidate_sha"] /
                  "tools" / name)
        pinned = (receipt.get("artifact_sha256") or {}).get(name)
        if (pinned != checked[name][1]
                or sha256(trusted_bytes(legacy)).hexdigest() != pinned):
            deny("COORDINATED_IMMUTABLE_WATCHDOG_READER_CHANGED")
        checked[name] = (legacy, pinned)
    return checked


def verify_reader_migration(migration: Mapping, policy: Mapping) -> None:
    if (set(migration) != MIGRATION_FIELDS or migration["schema_version"] != "2.0"
            or migration["source_sha"] != policy["source_sha"]
            or migration["native_readback_verified"] is not True
            or migration["original_authority_preserved"] is not True
            or not isinstance(migration["installed_readers"], list)):
        deny("COORDINATED_READER_MIGRATION_UNVERIFIED")
    artifacts = verified_manager_artifacts()
    watchdog, watchdog_sha = artifacts["jason_self_heal_watchdog.py"]
    worker, _ = artifacts["owner_approved_development_worker.py"]
    # The existing development worker independently pins its effective root
    # guard. Verify the reviewed static assignments in its attested source.
    values = {}
    for node in ast.parse(trusted_bytes(worker)).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            key = node.targets[0].id
            if key == "NATIVE_HEALTH_GUARD":
                if (not isinstance(node.value, ast.Call) or not isinstance(node.value.func, ast.Name)
                        or node.value.func.id != "Path" or len(node.value.args) != 1
                        or node.value.keywords or key in values):
                    deny("COORDINATED_DEVELOPMENT_GUARD_BINDING")
                values[key] = ast.literal_eval(node.value.args[0])
            elif key == "NATIVE_HEALTH_GUARD_SHA256":
                if key in values:
                    deny("COORDINATED_DEVELOPMENT_GUARD_BINDING")
                values[key] = ast.literal_eval(node.value)
    guard = FILES["host_guard"]
    guard_sha = sha256(trusted_bytes(guard)).hexdigest()
    if (values.get("NATIVE_HEALTH_GUARD") != str(guard)
            or values.get("NATIVE_HEALTH_GUARD_SHA256") != guard_sha):
        deny("COORDINATED_DEVELOPMENT_GUARD_BINDING")
    expected = {
        str(guard): guard_sha,
        str(watchdog): watchdog_sha,
        str(TRANSITION_SUCCESSOR): sha256(trusted_bytes(TRANSITION_SUCCESSOR)).hexdigest(),
    }
    seen = {}
    for row in migration["installed_readers"]:
        if (not isinstance(row, dict) or set(row) != {"path", "sha256"}
                or row["path"] not in expected or row["path"] in seen
                or row["sha256"] != expected[row["path"]]):
            deny("COORDINATED_READER_INSTALLED_DRIFT")
        seen[row["path"]] = row["sha256"]
    if seen != expected:
        deny("COORDINATED_READER_MIGRATION_INCOMPLETE")
    effective_reader_command(
        "jason-self-heal-watchdog.service", user="al",
        argv=["/usr/bin/python3", "-B", str(WATCHDOG_LIVE), "--root",
              "/var/lib/jason/openclaw/self-heal", "--max-attempts", "2"],
    )
    for unit in ("jason-release-control-transition.service",
                 "jason-pmv4-component-transition.service"):
        effective_reader_command(
            unit, user="root",
            argv=["/usr/bin/python3", "-I", "-B", str(TRANSITION_SUCCESSOR)],
        )


def verify_installed_policy(profile: Mapping | None = None) -> dict:
    if os.geteuid() != 0 or Path(__file__).resolve(strict=True) != INSTALLED:
        deny("COORDINATED_IMMUTABLE_ROOT_INSTALL_REQUIRED")
    p = root_json(POLICY)
    if p.get("schema_version") == "2.0":
        if set(p) != POLICY_FIELDS or profile is None:
            deny("COORDINATED_ROOT_INSTALL_POLICY")
        require_hash(p["manifest_sha256"], "ROOT_MANIFEST")
        require_hash(p["profile_sha256"], "ROOT_PROFILE")
        if digest(profile) != p["profile_sha256"]:
            deny("COORDINATED_ROOT_PROFILE_DRIFT")
    elif p.get("schema_version") == "3.0":
        if (set(p) != REUSABLE_POLICY_FIELDS or p["allowed_targets"] != list(co.TARGET_ORDER)
                or p["per_release_review_required"] is not True):
            deny("COORDINATED_REUSABLE_INSTALL_POLICY")
        if profile is not None and (profile.get("schema_version") != "3.0"
                or not set(profile.get("allowed_targets", ())) <= set(p["allowed_targets"])):
            deny("COORDINATED_NORMAL_PROFILE_REQUIRED")
        root_directory(PRIVATE / "offers")
    else:
        deny("COORDINATED_ROOT_INSTALL_POLICY")
    require_sha(p["source_sha"], "ROOT_SOURCE")
    for name, path in installed_file_closure(p).items():
        if sha256(trusted_bytes(path)).hexdigest() != p["file_sha256"][name]:
            deny("COORDINATED_INSTALLED_SOURCE_DRIFT")
    verify_effective_schedule()
    raw = trusted_bytes(MIGRATION)
    if sha256(raw).hexdigest() != p["native_reader_migration_receipt_sha256"]:
        deny("COORDINATED_READER_MIGRATION_DRIFT")
    migration = json.loads(raw)
    verify_reader_migration(migration, p)
    for unit in ("jason-scoped-backport-recovery.timer", "jason-scoped-backport-requests.path"):
        for verb, value in (("is-enabled", b"enabled"), ("is-active", b"active")):
            if run("systemctl", verb, unit, timeout=12).stdout.strip() != value:
                deny("COORDINATED_SCHEDULED_RECOVERY_UNAVAILABLE")
    for path in (PRIVATE, PRIVATE / "transactions", PRIVATE / "freeze-backups",
                 ROOT_STATE / "consumed-owner-approvals"):
        trusted_directory(path)
        root_directory(path)
    trusted_directory(REPO)
    read_pinned_root_owner_public_key(TRUST_KEY)
    return p


def inspect_container(name: str) -> dict | None:
    # Only exact production targets, protected peers, or deterministic retained
    # original names are accepted. Never accept an arbitrary user-supplied name.
    if name not in co.TARGET_ORDER + co.ALWAYS_PROTECTED and not re.fullmatch(
        r"(?:jason-runtime|jason-mcp-pilot|jason-teams-gateway)-rollback-scoped-[a-f0-9]{12}", name
    ):
        deny("COORDINATED_UNKNOWN_CONTAINER")
    # Distinguish actual absence from Docker daemon/query failure.
    names = run("docker", "ps", "-a", "--format", "{{.Names}}", timeout=15).stdout.decode().splitlines()
    if name not in names:
        return None
    rows = json.loads(run("docker", "inspect", "--type", "container", name, timeout=15).stdout)
    if len(rows) != 1 or rows[0].get("Name") != "/" + name:
        deny("COORDINATED_CONTAINER_CARDINALITY")
    return rows[0]


def required_container(name: str) -> dict:
    item = inspect_container(name)
    if item is None:
        deny("COORDINATED_CONTAINER_MISSING")
    return item


# Exact bindings only. No caller-supplied paths, SES credentials or environment flags.
_AWS_ROLE = "/opt/jason/bootstrap/secrets/openbao/aws-read-only-approle"
_AWS_DEST = "/run/jason-secrets/openbao/aws-read-only"
_AWS_HELPER = "/usr/local/bin/aws_signing_helper"
AWS_INVOICE_MOUNTS = (
    ("bind", _AWS_HELPER, _AWS_HELPER, False),
    ("bind", "/etc/jason-owner-release/aws-read.json", "/etc/jason-aws-read.json", False),
    ("bind", _AWS_ROLE + "/role-id", _AWS_DEST + "/role_id", False),
    ("bind", _AWS_ROLE + "/secret-id", _AWS_DEST + "/secret_id", False),
)


def aws_invoice_bindings(m: Mapping, item: Mapping) -> tuple[tuple, ...]:
    co.validate_manifest(m)
    if (m["profile"] != co.AWS_INVOICE_PROFILE or item["Name"] != "/jason-runtime"
            or item["Config"]["User"] != "1000:1000" or not item["HostConfig"]["ReadonlyRootfs"]):
        deny("AWS_INVOICE_RUNTIME_ONLY")
    for row in item.get("Mounts") or []:
        dest = Path(row["Destination"])
        if any(dest == Path(d) or dest in Path(d).parents or Path(d) in dest.parents
               or row["Source"] == src for _, src, d, _ in AWS_INVOICE_MOUNTS):
            deny("AWS_INVOICE_BIND_CONFLICT")
    helper, config, role, secret = [Path(b[1]) for b in AWS_INVOICE_MOUNTS]
    for path in (config, helper, role, secret):
        trusted_directory(path.parent)
    if config.lstat().st_gid != 0 or helper.lstat().st_gid != 0:
        deny("AWS_INVOICE_FILE_GROUP")
    raw = exact_file(config, uid=0, mode=0o644, max_size=8192)
    if sha256(raw).hexdigest() != m["aws_admission_sha256"]:
        deny("AWS_INVOICE_ADMISSION_CHANGED")
    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            deny("AWS_INVOICE_DUPLICATE_FIELD")
        return dict(pairs)

    # The isolated Runtime preflight supplies the profile pin. Root never
    # imports candidate code or reads broker values to recompute it.
    try:
        doc = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        deny("AWS_INVOICE_ADMISSION_INVALID")
    if (not isinstance(doc, dict) or set(doc) != {
            "account_id", "role_arn", "profile_arn", "trust_anchor_arn", "session_name",
            "certificate_sha256", "helper_sha256", "client_id", "policy_id", "year", "month",
            "profile_sha256", "openbao_url"}
            or doc["profile_sha256"] != m["aws_profile_sha256"]):
        deny("AWS_INVOICE_PROFILE_MISMATCH")
    urls = [v.partition("=")[2].strip() for v in item["Config"]["Env"]
            if v.startswith("JASON_OPENBAO_URL=")]
    if (len(urls) > 1
            or doc.get("openbao_url") != (urls[0] if urls else "http://openbao:8200")):
        deny("AWS_INVOICE_BROKER_MISMATCH")
    if sha256(exact_file(helper, uid=0, mode=0o755, max_size=128*1024*1024)).hexdigest() != doc.get("helper_sha256"):
        deny("AWS_INVOICE_HELPER_CHANGED")
    for path in (role, secret):  # Metadata only. Never read broker values.
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_gid != 1000
                or stat.S_IMODE(info.st_mode) != 0o440 or info.st_nlink != 1
                or not 0 < info.st_size <= 8192):
            deny("AWS_INVOICE_BROKER_CUSTODY")
    return AWS_INVOICE_MOUNTS


def extra_mount_required(mounts: list[tuple], expected: tuple, *, error: str = "COORDINATED_OWNER_UAT_MOUNT_CONFLICT") -> bool:
    """Preserve a pre-existing exact read-only bind; deny any conflict or duplicate."""
    matches = [mount for mount in mounts if mount[2] == expected[2]]
    if not matches:
        return True
    if matches != [expected]:
        deny(error)
    return False


def config_fingerprint(item: Mapping, *, environment: Mapping | None = None,
                       extra_mount: tuple | None = None,
                       extra_mounts: tuple[tuple, ...] = (),
                       extra_mount_error: str = "COORDINATED_MAIL_READ_MOUNT_CONFLICT") -> str:
    """Compare configuration without writing environment secrets to receipts."""
    c, h = item["Config"], item["HostConfig"]
    values = {}
    for entry in c.get("Env") or []:
        key, sep, value = entry.partition("=")
        if not sep or key in values:
            deny("COORDINATED_ENVIRONMENT_AMBIGUOUS")
        values[key] = value
    values.pop("JASON_SOURCE_REVISION", None)
    values.update(environment or {})
    mounts = [(m["Type"], m["Source"], m["Destination"], m["RW"])
              for m in item.get("Mounts") or []]
    if extra_mount is not None and extra_mount_required(mounts, extra_mount):
        mounts.append(extra_mount)
    for binding in extra_mounts:
        if extra_mount_required(mounts, binding, error=extra_mount_error):
            mounts.append(binding)
    # Retain the prior security settings, identities, networks and all mounts.
    return digest({
        "environment": values,
        "config": {k:c.get(k) for k in ("User","WorkingDir","Entrypoint","Cmd","Healthcheck")},
        "host": {k:h.get(k) for k in ("ReadonlyRootfs","Privileged","CapDrop","CapAdd",
                   "SecurityOpt","Memory","NanoCpus","PidsLimit","NetworkMode","RestartPolicy",
                   "PortBindings","Devices","Tmpfs","PidMode","IpcMode")},
        "mounts": sorted(mounts),
        "networks": sorted(item.get("NetworkSettings", {}).get("Networks", {})),
    })


def check_reader_original_environment(item: Mapping) -> None:
    # Do not disclose any values: inspect only the exact local reader settings.
    values = {}
    for entry in item["Config"].get("Env") or []:
        key, sep, value = entry.partition("=")
        if not sep or key in values:
            deny("LOCAL_READER_ENVIRONMENT_AMBIGUOUS")
        values[key] = value
    expected = {
        co.READER_ENV_KEY: "false",
        "JASON_CONVERSATION_EXPERIENCE_ENABLED": "true",
        "JASON_HOSTED_SEMANTICS_ENABLED": "false",
        "JASON_HOSTED_CONVERSATION_ENABLED": "false",
        "JASON_OLLAMA_MODEL": "qwen3:1.7b",
    }
    if any(values.get(key) != value for key, value in expected.items()):
        deny("LOCAL_READER_ORIGINAL_ENVIRONMENT")
    if any(key in values for key in ("JASON_PERMISSIVE_DRMM_BASELINE_ENABLED",
                                     "JASON_INVESTIGATION_LOOP_ENABLED",
                                     "JASON_OPEN_WORLD_QUERY_ENABLED",
                                     "JASON_EXTENDED_OLLAMA_MODEL")):
        deny("LOCAL_READER_ALTERNATE_ROUTE")
    if values.get("JASON_OLLAMA_URL", "http://jason-ollama:11434") != "http://jason-ollama:11434":
        deny("LOCAL_READER_OLLAMA_ENDPOINT")


def owner_uat_environment(repo: Path, manifest: Mapping, *, now: datetime) -> dict[str, dict[str, str]]:
    """Admit only the source-pinned nonexecuting canary, never arbitrary env or mounts."""
    projections = manifest["projections"]
    opted_in = [p for p in projections.values() if OWNER_UAT_SOURCE in p["changed_files"]]
    if not opted_in:
        return {}
    targets = tuple(t["name"] for t in manifest["targets"])
    if (manifest["schema_version"] != "3.0" or targets != OWNER_UAT_COMPONENTS
            or len(opted_in) != len(projections)):
        deny("COORDINATED_OWNER_UAT_TARGET_SCOPE")
    blobs = [co._git(repo, "show", p["candidate_sha"] + ":" + OWNER_UAT_SOURCE) for p in opted_in]
    if not 0 < len(blobs[0]) <= 4096 or any(raw != blobs[0] for raw in blobs):
        deny("COORDINATED_OWNER_UAT_SOURCE_DIFFERS")
    try:
        campaign = json.loads(blobs[0])
        expires = datetime.fromisoformat(campaign["expires_at"])
        if (
            set(campaign) != {"schema_version", "purpose", "organization_id", "recipient",
                              "capability", "execution_permitted", "session_id", "expires_at"}
            or campaign["schema_version"] != "1.0"
            or campaign["purpose"] != "owner_teams_nonexecuting_uat"
            or campaign["organization_id"] != "aot"
            or campaign["recipient"] != OWNER_PRINCIPAL
            or campaign["capability"] != "interaction.owner.acceptance.record"
            or campaign["execution_permitted"] is not False
            or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_:-]{4,87}", campaign["session_id"])
            or expires.utcoffset() != timedelta(0) or not timedelta(0) < expires - now <= timedelta(hours=48)
        ):
            deny("COORDINATED_OWNER_UAT_CONFIGURATION")
    except (ValueError, TypeError, KeyError):
        deny("COORDINATED_OWNER_UAT_CONFIGURATION")
    return {
        name: {
            "JASON_OWNER_UAT_MODE": "nonexecuting_test_only",
            "JASON_OWNER_UAT_WORKER_ENABLED": "true" if name == "jason-runtime" else "false",
            "JASON_OWNER_UAT_SESSION_ID": campaign["session_id"],
            "JASON_OWNER_UAT_COORDINATED_RELEASE_ID": manifest["release_id"],
            "JASON_OWNER_UAT_COMPONENT": name,
            "JASON_OWNER_UAT_CAMPAIGN_EXPIRES_AT": expires.isoformat(),
        } for name in targets
    }



def it_glue_release_bindings(repo: Path, manifest: Mapping) -> tuple[dict, dict]:
    """Reuse the exact writer activation prepared in #2955, including its v4 scope.

    v5 is a distinct source-pinned selection, never an alias that widens v4.
    Existing source admission and the signed manifest bind the selected bytes.
    """
    projections = manifest["projections"]
    selected = [p for p in projections.values()
                if IT_GLUE_WRITE_SOURCE in p["changed_files"]]
    if not selected:
        return {}, {}
    if (manifest["schema_version"] != "3.0"
            or manifest["standing_authority"] is not False
            or manifest["provider_writes_allowed"] is not False):
        deny("COORDINATED_IT_GLUE_WRITER_RELEASE_SCOPE")
    if (manifest.get("profile") == co.MAIL_PROFILE
            or any(OWNER_UAT_SOURCE in p["changed_files"] for p in projections.values())):
        deny("COORDINATED_IT_GLUE_WRITER_OTHER_ACTIVATION")
    blobs = [co._git(repo, "show", p["candidate_sha"] + ":" + IT_GLUE_WRITE_SOURCE)
             for p in selected]
    raw = blobs[0]
    if not 0 < len(raw) <= 4096:
        deny("COORDINATED_IT_GLUE_WRITER_CONFIG_SIZE")
    if any(value != raw for value in blobs):
        deny("COORDINATED_IT_GLUE_WRITER_SOURCE_DIFFERS")

    def unique_pairs(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                deny("COORDINATED_IT_GLUE_WRITER_CONFIG_DUPLICATE_KEY")
            obj[key] = value
        return obj

    try:
        obj = json.loads(raw, object_pairs_hook=unique_pairs)
    except (ValueError, TypeError):
        deny("COORDINATED_IT_GLUE_WRITER_CONFIG_INVALID")
    if (type(obj) is not dict
            or set(obj) != {"schema_version", "provider", "profile", "enabled"}
            or obj.get("schema_version") != "1.0"
            or obj.get("provider") != "it_glue_write"
            or not isinstance(obj.get("profile"), str)
            or obj["profile"] not in IT_GLUE_WRITE_PROFILES
            or obj.get("enabled") is not True):
        deny("COORDINATED_IT_GLUE_WRITER_CONFIG_DENIED")
    # MCP builds its own runtime application. v5 requires the same reviewed
    # selector/profile/provider code in both existing processes; v4 preserves
    # its historical Runtime-only activation contract without broadening it.
    targets = (IT_GLUE_CRUD_COMPONENTS if obj["profile"] == "governed-records-crud-v5"
               else ("jason-runtime",))
    if (tuple(t["name"] for t in manifest["targets"]) != targets
            or len(projections) != len(targets) or len(selected) != len(targets)):
        deny("COORDINATED_IT_GLUE_WRITER_RELEASE_SCOPE")
    # No credential values enter arguments, environment variables or receipts.
    for _, host, _, _ in IT_GLUE_WRITE_BINDS:
        trusted_directory(Path(host).parent)
        info = Path(host).lstat()
        if (Path(host).is_symlink() or not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1 or info.st_uid not in (0, 1000)
                or info.st_mode & 0o077 or not 0 < info.st_size <= 8192):
            deny("COORDINATED_IT_GLUE_WRITER_CREDENTIAL_CUSTODY")
    return ({name: {"JASON_IT_GLUE_RECORDS_RW_PROFILE": obj["profile"]} for name in targets},
            {name: IT_GLUE_WRITE_BINDS for name in targets})


def require_shared_it_glue_claim_storage(containers: Mapping[str, Mapping]) -> None:
    """Resolve the existing RW authority bind; never add storage during release.

    Both workers must lock the same claim database and share its SQLite sidecar
    directory. A first activation may not have created the database yet.
    """
    backing = []
    for name in IT_GLUE_CRUD_COMPONENTS:
        covering = []
        for mount in containers[name].get("Mounts") or []:
            destination = Path(mount.get("Destination", ""))
            if not destination.is_absolute() or ".." in destination.parts:
                deny("COORDINATED_IT_GLUE_CLAIM_MOUNT_INVALID")
            if IT_GLUE_CLAIMS_PATH.is_relative_to(destination):
                covering.append((len(destination.parts), destination, mount))
        if not covering:
            deny("COORDINATED_IT_GLUE_CLAIM_MOUNT_MISSING")
        longest = max(row[0] for row in covering)
        matches = [row for row in covering if row[0] == longest]
        if len(matches) != 1:
            deny("COORDINATED_IT_GLUE_CLAIM_MOUNT_AMBIGUOUS")
        _, destination, mount = matches[0]
        origin = Path(mount.get("Source", ""))
        if (mount.get("Type") != "bind" or mount.get("RW") is not True
                or destination == IT_GLUE_CLAIMS_PATH
                or not origin.is_absolute() or ".." in origin.parts):
            deny("COORDINATED_IT_GLUE_CLAIM_MOUNT_INVALID")
        try:
            if not origin.is_dir():
                deny("COORDINATED_IT_GLUE_CLAIM_MOUNT_MISSING")
            mapped = origin / IT_GLUE_CLAIMS_PATH.relative_to(destination)
            parent = mapped.parent.resolve(strict=True)
            info = parent.stat()
            if not stat.S_ISDIR(info.st_mode):
                deny("COORDINATED_IT_GLUE_CLAIM_MOUNT_INVALID")
        except OSError:
            deny("COORDINATED_IT_GLUE_CLAIM_MOUNT_MISSING")
        backing.append((str(parent / mapped.name), info.st_dev, info.st_ino))
    if backing[0] != backing[1]:
        deny("COORDINATED_IT_GLUE_CLAIM_STORAGE_DIFFERS")


def finance_lori_policy_environment(repo: Path, manifest: Mapping) -> dict[str, dict[str, str]]:
    """Admit exactly the already reviewed *disabled to enabled* Lori policy.

    The candidate and protected-main policy blobs must be identical, and the
    only changed existing configuration field must be the enable bit.
    Legacy rollback bytes may also lack the exact inactive attachment block.
    All existing identity/tenant/ownership/mapping constraints remain immutable.
    The only additional mount is the existing dedicated financial-statement
    maintenance audit directory, writable by the Runtime's UID1000. The
    independently pinned native deploy helper verifies its prior 0600 SQLite
    state/schema before any release effect. No arbitrary paths or grants.
    """
    m = co.validate_manifest(manifest)
    if (m["schema_version"] != "3.0"
            or m["profile"] != FINANCE_LORI_PROFILE
            or m["standing_authority"] is not False
            or m["provider_writes_allowed"] is not False
            or [t["name"] for t in m["targets"]] != ["jason-runtime"]
            or len(m["projections"]) != 1):
        deny("FINANCE_LORI_POLICY_RELEASE_SCOPE")
    t = m["targets"][0]
    p = m["projections"][t["projection"]]
    if p["changed_files"] != [FINANCE_LORI_SOURCE]:
        deny("FINANCE_LORI_POLICY_CHANGED_PATHS")

    def exact_blob(revision: str) -> tuple[bytes, dict]:
        try:
            raw = co._git(repo, "show", revision + ":" + FINANCE_LORI_SOURCE)
            if not 0 < len(raw) <= 16384:
                raise ValueError("unbounded policy")
            def unique_pairs(pairs):
                values = {}
                for key, value in pairs:
                    if key in values:
                        raise ValueError("duplicate financial policy key")
                    values[key] = value
                return values
            result = json.loads(raw, object_pairs_hook=unique_pairs)
            if not isinstance(result, dict):
                raise ValueError("policy is not an object")
            return raw, result
        except (ValueError, TypeError, subprocess.CalledProcessError):
            deny("FINANCE_LORI_POLICY_SOURCE_NOT_PINNED")

    old_bytes, old = exact_blob(p["rollback_sha"])
    new_bytes, new = exact_blob(p["candidate_sha"])
    reviewed_bytes, reviewed = exact_blob(m["protected_main_sha"])
    # Exact serialized content, not merely equivalent parsed JSON: no
    # unrelated whitespace, duplicate-key, mapping or mailbox change.
    # Attachment identification has its own disabled flag. Check the one
    # enabled flag in reverse, independent of JSON key order. The parsed
    # object check below allows only the top-level change and the exact
    # legacy inactive-block compatibility case.
    attachments = old.get("attachment_identification", {})
    disabled_attachments = {"enabled": False, "mailboxes": [], "invoice_keywords": ["invoice"]}
    reversed_bytes = new_bytes.replace(b'"enabled": true', b'"enabled": false', 1)
    expected_new = dict(old, enabled=True)
    # Legacy rollback policy predates the disabled attachment feature. Admit
    # only its exact canonical inactive block, not a reserialization, a
    # changed existing setting, or any additional policy difference.
    if ("attachment_identification" not in old
            and new.get("attachment_identification") == disabled_attachments):
        block = (b'  "attachment_identification": {\n'
                 b'    "enabled": false,\n'
                 b'    "mailboxes": [],\n'
                 b'    "invoice_keywords": ["invoice"]\n'
                 b'  },\n')
        if reversed_bytes.count(block) != 1:
            deny("FINANCE_LORI_POLICY_BYTES_NOT_EXACT")
        reversed_bytes = reversed_bytes.replace(block, b"", 1)
        expected_new["attachment_identification"] = disabled_attachments
    if (not isinstance(attachments, dict)
            or ("attachment_identification" in old and attachments != disabled_attachments)
            or attachments.get("enabled", False) is not False
            or old_bytes.count(b'"enabled": false') != 1 + int(bool(attachments))
            or new_bytes.count(b'"enabled": true') != 1
            or old_bytes != reversed_bytes
            or reviewed_bytes != new_bytes):
        deny("FINANCE_LORI_POLICY_BYTES_NOT_EXACT")
    if (old.get("schema_version") != 1
            or old.get("enabled") is not False
            or old.get("approved_mailboxes") != [FINANCE_LORI_MAILBOX]
            or old.get("vendor_mappings") != []
            or old.get("account_mappings") != []
            or not isinstance(old.get("service_identity"), dict)
            or old["service_identity"].get("subject_id") != FINANCE_LORI_SUBJECT
            or old["service_identity"].get("mailbox") != FINANCE_LORI_MAILBOX
            or old["service_identity"].get("client_id") != FINANCE_LORI_CLIENT
            or old["service_identity"].get("microsoft_tenant_id") != FINANCE_LORI_TENANT
            or old["service_identity"].get("microsoft_object_id") != FINANCE_LORI_OBJECT
            or new != expected_new
            or reviewed != new):
        deny("FINANCE_LORI_POLICY_IDENTITY_OR_CONTENT_DRIFT")
    return {"jason-runtime": {
        FINANCE_LORI_ENV_KEY: FINANCE_LORI_IMAGE_PATH,
        FINANCE_AUDIT_ENV_KEY: FINANCE_AUDIT_DB,
    }}


def exact_original(item: Mapping, target: Mapping) -> bool:
    return (item.get("Id") == target["rollback_container_id"]
            and item.get("Image") == target["rollback_image"]
            and source(item) == target["rollback_revision"])


def assert_healthy(item: Mapping, name: str) -> None:
    state = item["State"]
    health = (state.get("Health") or {}).get("Status")
    if not state.get("Running") or state.get("Status") != "running" or health not in (None, "healthy"):
        deny("COORDINATED_TARGET_UNHEALTHY")
    if name in ("jason-runtime", "jason-pmv4-ticket-core") and health != "healthy":
        deny("COORDINATED_REQUIRED_HEALTH_MISSING")


def peer_snapshot(item: Mapping, name: str) -> dict:
    s, h = item["State"], item["HostConfig"]
    if name == co.SHADOW and not s["Running"]:
        labels = item["Config"].get("Labels") or {}
        mounts = item.get("Mounts") or []
        # Exact existing nonproduction OOM exception; a stopped real production
        # peer, or a different non-isolated shadow, is never waived.
        if (s.get("Status") != "exited" or s.get("OOMKilled") is not True
                or s.get("ExitCode") != 137 or s.get("Pid") != 0
                or item.get("RestartCount") != 0 or h.get("NetworkMode") != "none"
                or h.get("ReadonlyRootfs") is not True or h.get("Privileged") is not False
                or "ALL" not in (h.get("CapDrop") or []) or h.get("CapAdd")
                or "no-new-privileges:true" not in (h.get("SecurityOpt") or [])
                or h.get("PortBindings") or h.get("Devices")
                or h.get("Memory") != 4294967296 or h.get("NanoCpus") != 1000000000
                or h.get("PidsLimit") != 256
                or item.get("Image") != "sha256:679d3334efe7fbe32878b10fb06077912b57473bc3998316d26e9fd7a3d46bbd"
                or h.get("RestartPolicy", {}).get("Name") != "no"
                or len(mounts) != 1 or mounts[0].get("Type") != "volume"
                or mounts[0].get("Destination") != "/home/node/.openclaw"
                or labels.get("com.aot.jason.source_revision") != "75f2b4c0c48a15bd17d700b9f039fe56623e3f52"):
            deny("COORDINATED_SHADOW_NOT_EXACT_ISOLATED_OOM")
    else:
        assert_healthy(item, name)
    return {"id": item["Id"], "image": item["Image"], "started_at": s["StartedAt"],
            "running": s["Running"], "status": s["Status"], "oom": s.get("OOMKilled"),
            "configuration_sha256": config_fingerprint(item)}


def publish_readback(value: Mapping | None, previous: Mapping | None) -> None:
    # Compare-and-replace with a root-only writer under both release locks.
    trusted_directory(READBACK.parent)
    if readback.read() != previous:
        deny("COORDINATED_READBACK_CONCURRENT_CHANGE")
    if value is None:
        if previous is not None:
            READBACK.unlink()
    else:
        readback.validate(value)
        fd, temp = tempfile.mkstemp(prefix=".coordinated-readback-", dir=READBACK.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(canonical(value))
                f.flush()
                os.fsync(f.fileno())
            os.chmod(temp, 0o644)
            os.replace(temp, READBACK)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    fd = os.open(READBACK.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class CoordinatedHost(NativeScopedBackportHost):
    """Existing native transaction ports specialized by exact root profile."""

    def __init__(self):
        super().__init__(repo=REPO, root=PRIVATE)
        self.guard = None
        self.active_profile = None
        self.active_review_sha = None
        self._staging = False
        self.canary_environment: dict[str, dict[str, str]] = {}
        self.activation_mounts: dict[str, tuple[tuple, ...]] = {}
        self.candidate_configs: dict[str, str] = {}

    def enforce_installed_root_trust(self, profile: Mapping) -> None:
        self._staging = False
        self.policy = verify_installed_policy(profile)
        if self.policy["schema_version"] == "3.0":
            offer = active_staged_offer()
            if offer is None or offer["profile"] != dict(profile):
                deny("COORDINATED_ROOT_STAGED_OFFER_REQUIRED")
            m = co.validate_manifest(offer["manifest"])
            self.active_review_sha = offer["review_source_sha"]
        else:
            m = co.validate_manifest(root_json(MANIFEST))
            if digest(m) != self.policy["manifest_sha256"]:
                deny("COORDINATED_INSTALLED_MANIFEST_DRIFT")
            self.active_review_sha = self.policy["source_sha"]
        self.active_profile = co.validate_profile(profile, m)
        self.active_offer = m

    def bind_for_stage(self, manifest: Mapping, profile: Mapping, review_source_sha: str) -> None:
        # This is a read-only admission operation, not a promotion or a
        # production authority grant. All new scope bytes are independently
        # verified under the existing shared locks before eligibility exists.
        self.policy = verify_installed_policy(profile)
        if self.policy["schema_version"] != "3.0":
            deny("COORDINATED_REUSABLE_NATIVE_INSTALL_REQUIRED")
        m = co.validate_manifest(manifest)
        if m["schema_version"] != "3.0":
            deny("COORDINATED_NORMAL_PROFILE_REQUIRED")
        require_sha(review_source_sha, "REVIEW_SOURCE")
        self.active_offer = m
        self.active_profile = co.validate_profile(profile, m)
        self.active_review_sha = review_source_sha
        self._staging = True

    def _require_root_trust(self) -> None:
        if (self.policy is None or os.geteuid() != 0
                or Path(__file__).resolve(strict=True) != INSTALLED):
            deny("COORDINATED_IMMUTABLE_ROOT_INSTALL_REQUIRED")

    def _bound(self, manifest: Mapping) -> None:
        self._require_root_trust()
        if self.active_offer != dict(manifest):
            deny("COORDINATED_UNBOUND_MANIFEST")

    def _target(self, m: Mapping, t: Mapping) -> None:
        self._bound(m)
        if dict(t) not in m["targets"]:
            deny("COORDINATED_UNBOUND_TARGET")

    @contextmanager
    def release_lock(self, manifest: Mapping):
        self._bound(manifest)
        self.guard = IndependentHostGuard()
        try:
            with self.guard.host_release_transaction():
                yield
        finally:
            self.guard = None

    def _locked(self) -> None:
        self._require_root_trust()
        if self.guard is None or not self.guard._held:
            deny("COORDINATED_SHARED_LOCK_REQUIRED")

    def _require_current_staged_scope(self) -> None:
        if (self.policy or {}).get("schema_version") != "3.0" or self._staging:
            return
        row = active_staged_offer()
        if (row is None or row["manifest"] != self.active_offer
                or row["profile"] != self.active_profile
                or row["review_source_sha"] != self.active_review_sha):
            deny("COORDINATED_ACTIVE_OFFER_CHANGED_UNDER_LOCK")

    def _args(self, m: Mapping, t: Mapping) -> list[str]:
        self._target(m, t)
        name = t["name"]
        port, runtime = HEALTH[name]
        # Isolated Python deliberately excludes the script directory. Import
        # only the exact attested root package so the helper's sibling import
        # works without trusting PYTHONPATH or the caller's checkout.
        bootstrap = ("import runpy,sys;sys.path.insert(0,"
                     + repr(str(INSTALL)) + ");"
                     "runpy.run_module('tools.coordinated_deploy_live_container',run_name='__main__')")
        args = ["/usr/bin/python3", "-I", "-B", "-c", bootstrap, "--live", name,
                "--image", t["candidate_image"],
                "--rollback", self._rollback_name(name, m),
                "--source-revision", co.expected_target_revision(m, t),
                "--health-url", f"http://127.0.0.1:{port}/healthz", "--health-runtime", runtime]
        environment = self.canary_environment.get(name)
        if environment:
            for key, value in sorted(environment.items()):
                args.extend(("--set-env", key + "=" + value))
            if "JASON_OWNER_UAT_MODE" in environment:
                mounts = [(row["Type"], row["Source"], row["Destination"], row["RW"])
                          for row in required_container(name).get("Mounts", [])]
                if extra_mount_required(mounts, OWNER_UAT_BIND):
                    args.extend(("--add-readonly-bind", OWNER_UAT_READBACK_DIRECTORY + ":" + OWNER_UAT_READBACK_DIRECTORY))
        activation_mounts = getattr(self, "activation_mounts", {}).get(name, ())
        if m["profile"] == co.AWS_INVOICE_PROFILE:
            if activation_mounts != aws_invoice_bindings(m, required_container(name)):
                deny("AWS_INVOICE_BINDINGS_CHANGED")
        if activation_mounts:
            mounts = [(row["Type"], row["Source"], row["Destination"], row["RW"])
                      for row in required_container(name).get("Mounts", [])]
            for binding in activation_mounts:
                if extra_mount_required(mounts, binding, error="COORDINATED_IT_GLUE_WRITER_MOUNT_CONFLICT"):
                    args.extend(("--add-readonly-bind", binding[1] + ":" + binding[2]))
        if m["profile"] == FINANCE_LORI_PROFILE:
            # Fixed existing dedicated audit directory only. The helper checks
            # owner, mode, schema, identity and mount collision independently.
            args.append("--add-financial-audit-state-bind")
        if m["profile"] == co.MAIL_PROFILE:
            mounts = [(row["Type"], row["Source"], row["Destination"], row["RW"])
                      for row in required_container(name).get("Mounts", [])]
            for binding in co.mail_readonly_bindings(m):
                if extra_mount_required(mounts, binding, error="COORDINATED_MAIL_READ_MOUNT_CONFLICT"):
                    args.extend(("--add-readonly-bind", binding[1] + ":" + binding[2]))
        return args

    def _frozen(self, manifest: Mapping) -> dict:
        """Revalidate the exact current policy; never retire a marker here."""
        policy = read_retired_release_policy()
        if manifest["schema_version"] == "3.0":
            if policy is None or policy != manifest["release_policy_sha256"]:
                deny("COORDINATED_NORMAL_POLICY_DRIFT")
            require_retired_release_mode(FREEZE.parent, policy)
            return {"release_policy_sha256": policy}
        if policy is not None:
            deny("COORDINATED_LEGACY_SCOPE_AFTER_RETIREMENT")
        return super()._frozen(manifest)

    def freshly_validate_live_scope(self, manifest: Mapping) -> None:
        self._bound(manifest)
        self._locked()
        self._require_current_staged_scope()
        profile = self.active_profile
        if profile is None or self.active_review_sha is None:
            deny("COORDINATED_UNBOUND_REVIEW")
        if manifest["schema_version"] == "3.0":
            # A previous candidate's local cache must not make every later
            # protected-main merge require another privileged installation.
            trusted_directory(self.repo)
            origin = co._git(self.repo, "remote", "get-url", "origin").decode().strip()
            if origin != "https://github.com/al-teamaot-com/jason.git":
                deny("COORDINATED_ROOT_CACHE_ORIGIN")
            if co._git(self.repo, "rev-parse", "--is-bare-repository").strip() != b"true":
                deny("COORDINATED_ROOT_CACHE_NOT_BARE")
            refs = sorted({p["snapshot_ref"] for p in manifest["projections"].values()})
            if any(not re.fullmatch(r"refs/heads/prep/[a-z0-9-]{5,100}", ref) for ref in refs):
                deny("COORDINATED_ROOT_CACHE_REF")
            run("/usr/bin/git", "-C", str(self.repo), "-c", "core.hooksPath=/dev/null",
                "-c", "protocol.file.allow=never", "fetch", "--no-tags",
                "--no-recurse-submodules", "origin",
                "+refs/heads/main:refs/remotes/origin/main",
                *["+"+ref+":"+ref for ref in refs], timeout=180)
        co.source_admission(self.repo, manifest, profile)
        # The root-pinned installation SHA and exact private manifest digest
        # must also have protected-main review, not just the feature projection.
        head = co._git(self.repo, "ls-remote", "origin", "refs/heads/main").decode().split()[0]
        if not co._ancestor(self.repo, self.policy["source_sha"], head):
            deny("COORDINATED_INSTALL_SOURCE_NOT_PROTECTED_MAIN")
        if (not co._ancestor(self.repo, self.active_review_sha, head)
                or not co._ancestor(self.repo, manifest["protected_main_sha"], self.active_review_sha)):
            deny("COORDINATED_SCOPE_REVIEW_NOT_PROTECTED_MAIN")
        review = json.loads(co._git(self.repo, "show", self.active_review_sha +
                                   ":config/coordinated-scoped-release-review.json"))
        if (review.get("manifest_sha256") != digest(manifest)
                or review.get("scope_sha256") != manifest["scope_sha256"]
                or review.get("profile") != manifest["profile"]
                or review.get("candidate_sha") != manifest["candidate_sha"]
                or review.get("schema_version") != manifest["schema_version"]
                or review.get("production_authority") is not False):
            deny("COORDINATED_PRIVATE_MANIFEST_NOT_REVIEWED")
        self.freeze_before = self._frozen(manifest)
        if manifest["schema_version"] == "3.0":
            require_normal_deployment_enabled(FREEZE.parent, manifest["release_policy_sha256"])
        self.previous_readback = readback.verify_live()
        self.original_components = readback.inspect_components()
        self.original_configs = {}
        self.candidate_configs = {}
        # Source-bound standing OBSERVE activation changes only one reviewed
        # environment variable in the exact Runtime/MCP pair. The existing
        # owner UAT path remains separate and may not add an unapproved mount.
        if manifest["profile"] == co.MAIL_PROFILE:
            self.canary_environment = co.source_environment(manifest, profile=profile)
            for binding in co.mail_readonly_bindings(manifest):
                path = Path(binding[1])
                info = path.lstat()
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                        or info.st_gid != 1000 or stat.S_IMODE(info.st_mode) != 0o640
                        or info.st_nlink != 1 or not 0 < info.st_size <= 8192):
                    deny("MAIL_READ_OPENBAO_CREDENTIAL_CUSTODY")
        elif manifest["profile"] == co.READER_PROFILE:
            self.canary_environment = co.reader_environment(manifest)
        elif manifest["profile"] == FINANCE_LORI_PROFILE:
            self.canary_environment = finance_lori_policy_environment(self.repo, manifest)
        elif manifest["standing_authority"] is True:
            self.canary_environment = co.source_environment(manifest)
        else:
            self.canary_environment = owner_uat_environment(self.repo, manifest, now=datetime.now(timezone.utc))
            if self.canary_environment:
                trusted_directory(Path(OWNER_UAT_READBACK_DIRECTORY))
        writer_env, self.activation_mounts = it_glue_release_bindings(self.repo, manifest)
        if manifest["profile"] == co.AWS_INVOICE_PROFILE:
            if writer_env or self.canary_environment or self.activation_mounts:
                deny("AWS_INVOICE_OTHER_ACTIVATION")
            self.activation_mounts = {
                "jason-runtime": aws_invoice_bindings(manifest, required_container("jason-runtime"))}
        if writer_env:
            if self.canary_environment:
                deny("COORDINATED_IT_GLUE_WRITER_OTHER_ACTIVATION")
            self.canary_environment = writer_env
            if any(env.get("JASON_IT_GLUE_RECORDS_RW_PROFILE") == "governed-records-crud-v5"
                   for env in writer_env.values()):
                require_shared_it_glue_claim_storage({
                    name: required_container(name) for name in IT_GLUE_CRUD_COMPONENTS})
        for t in manifest["targets"]:
            name = t["name"]
            item = required_container(name)
            if not exact_original(item, t) or inspect_container(self._rollback_name(name, manifest)) is not None:
                deny("COORDINATED_ORIGINAL_IDENTITY_OR_RETAINED_NAME")
            assert_healthy(item, name)
            if manifest["profile"] == co.READER_PROFILE:
                check_reader_original_environment(item)
            self.original_configs[name] = config_fingerprint(item)
            environment = self.canary_environment.get(name)
            self.candidate_configs[name] = config_fingerprint(
                item, environment=environment,
                extra_mount=(FINANCE_AUDIT_BIND if manifest["profile"] == FINANCE_LORI_PROFILE
                             else OWNER_UAT_BIND if environment and "JASON_OWNER_UAT_MODE" in environment
                             else None),
                extra_mounts=(co.mail_readonly_bindings(manifest)
                              if manifest["profile"] == co.MAIL_PROFILE
                              else self.activation_mounts.get(name, ())),
                extra_mount_error=("COORDINATED_IT_GLUE_WRITER_MOUNT_CONFLICT"
                                   if self.activation_mounts.get(name)
                                   else "COORDINATED_MAIL_READ_MOUNT_CONFLICT"))
            for key, rev in (("candidate_image", co.expected_target_revision(manifest, t)),
                             ("rollback_image", t["rollback_revision"])):
                image = json.loads(run("docker", "image", "inspect", t[key], timeout=15).stdout)
                if (len(image) != 1 or image[0]["Id"] != t[key]
                        or image[0]["Config"]["Labels"].get("org.opencontainers.image.revision") != rev):
                    deny("COORDINATED_IMAGE_SOURCE_DRIFT")
            probe = run(*self._args(manifest, t), "--preflight", timeout=90, allow_failure=True)
            if probe.returncode or b"PREFLIGHT=PASS" not in probe.stdout:
                deny("COORDINATED_NATIVE_PREFLIGHT_FAILED")

    def ensure_breaker_closed_and_workers_quiescent(self) -> None:
        self._locked()
        m = self.active_offer
        ctl, drift = root_json(CONTROL), root_json(DRIFT)
        baseline = (ctl.get("last_known_good") or {}).get("manifest") or {}
        if (ctl.get("circuit_breaker", {}).get("state") != "closed"
                or drift.get("status") != "pass" or drift.get("problems")
                or baseline.get("complete") is not True
                or baseline.get("host_revision") != readback.HOST_CURRENT.resolve(strict=True).name
                or not self.guard.host_mutation_quiescent()):
            deny("COORDINATED_PROTECTED_CONTROL")
        if self.previous_readback is not None:
            readback.verify_legacy_anchor(self.previous_readback, baseline)
        elif any(self.original_components[n]["revision"] != baseline.get("revision")
                 or self.original_components[n]["image_id"] != baseline.get(key)
                 for n, key in (("jason-runtime","runtime_image_id"),
                                ("jason-mcp-pilot","mcp_image_id"))):
            deny("COORDINATED_UNATTESTED_BASELINE")
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(drift["observed_at"].replace("Z", "+00:00"))).total_seconds()
        if not 0 <= age <= 180:
            deny("COORDINATED_DRIFT_STALE")
        desired = json.loads(trusted_bytes(DESIRED))
        prefixes = desired["rollback_container_prefixes"]
        maximum = desired["max_stopped_rollback_containers"]
        names = run("docker", "ps", "-a", "--filter", "status=exited", "--format", "{{.Names}}",
                    timeout=15).stdout.decode().splitlines()
        # Capacity is not increased, and unrelated retained originals are never deleted.
        if (not isinstance(maximum, int)
                or any(not self._rollback_name(t["name"], m).startswith(tuple(prefixes)) for t in m["targets"])
                or sum(n.startswith(tuple(prefixes)) for n in names) + len(m["targets"]) > maximum):
            deny("COORDINATED_ROLLBACK_CAPACITY")
        self.snapshot_protected()
        self.host_anchor = baseline["host_revision"]

    def deny_unresolved_attempt(self, manifest: Mapping) -> None:
        self._bound(manifest)
        for path in (ROOT_STATE / "transactions").glob("release-*.json"):
            if root_json(path).get("outcome") not in {
                "production_pair_verified", "rollback_verified", "failed_before_mutation"
            }:
                deny("COORDINATED_LEGACY_UNRESOLVED_ATTEMPT")
        for path in self.root.joinpath("transactions").glob("release-*.json"):
            if path == self._journal_path(manifest) or root_json(path).get("outcome") not in RESOLVED:
                deny("COORDINATED_PRIOR_ATTEMPT")
        self.require_previous_teams_readback(manifest)

    def require_previous_teams_readback(self, manifest):
        # A new offer cannot replace the only live profile before the prior
        # Root worker has independently retained its verified completion.
        if not self._staging:
            return
        self._locked()
        prior = active_staged_offer()
        if prior is None or prior["manifest"]["release_id"] == manifest["release_id"]:
            return
        previous = prior["manifest"]
        path = self._journal_path(previous)
        if not os.path.lexists(path):
            return
        j = root_json(path)
        if (j.get("authority_kind") != "verified_original_teams_plan"
                or j.get("outcome") != "production_components_verified"):
            return
        ref = j.get("teams_claim")
        if (not isinstance(ref,dict) or ref.get("approval_id") != j.get("approval_id")
                or not isinstance(ref.get("approval_id"),str)
                or not re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}",ref["approval_id"])):
            deny("COORDINATED_PRIOR_TEAMS_CLAIM")
        directory = TEAMS_OBJECTIVES / ref["approval_id"]
        trusted_directory(directory)
        root_directory(directory)
        co.retained_teams_claim(ref, read_record=lambda name:root_json(directory/name,max_size=196608),
            capability=co.TEAMS_RELEASE_CAPABILITY,arguments=co.teams_release_arguments(previous))
        outcome = directory / ("outcome-" + str(ref["step_index"]) + ".json")
        if not os.path.lexists(outcome):
            deny("COORDINATED_PRIOR_TEAMS_READBACK_PENDING")
        row=root_json(outcome,max_size=196608)
        if (row.get("status")!="verified" or any(row.get(k)!=ref[k] for k in
                ("approval_id","plan_fingerprint","step_index","claim_id"))
                or row.get("candidate_sha")!=previous["candidate_sha"]
                or row.get("scope_sha256")!=previous["scope_sha256"]
                or row.get("manifest_sha256")!=digest(previous)):
            deny("COORDINATED_PRIOR_TEAMS_READBACK_CHANGED")

    def consumed_approvals(self) -> frozenset[str]:
        folder = ROOT_STATE / "consumed-owner-approvals"
        root_directory(folder)
        ids = []
        for file in folder.iterdir():
            if file.suffix != ".json" or not APPROVAL.fullmatch(file.stem):
                deny("COORDINATED_CONSUMPTION_LEDGER")
            root_json(file, max_size=4096)
            ids.append(file.stem)
        return frozenset(ids)

    def consume_owner_proof(self, approval_id: str) -> None:
        self._locked()
        if not APPROVAL.fullmatch(approval_id) or approval_id in self.consumed_approvals():
            deny("COORDINATED_OWNER_APPROVAL_REPLAY")
        atomic_root_json(ROOT_STATE / "consumed-owner-approvals" / (approval_id + ".json"), {
            "schema_version":"2.0", "approval_id":approval_id,
            "release_id":self.active_offer["release_id"], "consumed_at":utcnow(), "one_use":True,
        })
        self._journal_update(self.active_offer, "one_use_owner_proof_consumed")

    def verify_teams_claim(self, manifest: Mapping, reference: Mapping) -> dict:
        self._bound(manifest)
        self._locked()
        aid = reference.get("approval_id")
        if type(aid) is not str or not re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}", aid):
            deny("COORDINATED_TEAMS_REFERENCE")
        directory = TEAMS_OBJECTIVES / aid
        trusted_directory(directory)
        root_directory(TEAMS_OBJECTIVES)
        root_directory(directory)
        index = reference.get("step_index")
        if type(index) is not int or not 0 <= index < 12:
            deny("COORDINATED_TEAMS_REFERENCE")
        original = root_json(directory / ("claim-" + str(index) + ".json"), max_size=196608)
        version, arguments = co.teams_claim_contract(manifest, original)
        return co.retained_teams_claim(reference,
            read_record=lambda name: root_json(directory / name, max_size=196608),
            capability=co.TEAMS_RELEASE_CAPABILITY, arguments=arguments, version=version)

    def consume_teams_claim(self, manifest: Mapping, reference: Mapping) -> None:
        self._bound(manifest)
        self._locked()
        journal = self._journal(manifest)
        if (journal.get("authority_kind") != "verified_original_teams_plan"
                or journal.get("teams_claim") != reference
                or journal.get("teams_claim_consumed") is not False
                or journal.get("approval_id") != reference.get("approval_id")):
            deny("COORDINATED_TEAMS_CONSUMPTION")
        self.verify_teams_claim(manifest, reference)
        # The Root claim is already one-use; this native transaction receipt
        # binds its consumption to this exact release, not another ledger.
        self._journal_update(manifest, "one_use_teams_claim_consumed",
                             teams_claim_consumed=True)

    def authorization_consumed(self, manifest: Mapping, journal: Mapping) -> bool:
        self._bound(manifest)
        self._locked()
        if journal.get("authority_kind") == "verified_original_teams_plan":
            if (journal.get("teams_claim_consumed") is not True
                    or not isinstance(journal.get("teams_claim"), dict)
                    or journal["teams_claim"].get("approval_id") != journal.get("approval_id")):
                return False
            self.verify_teams_claim(manifest, journal["teams_claim"])
            return True
        if "authority_kind" in journal or "teams_claim" in journal:
            deny("COORDINATED_UNKNOWN_NATIVE_AUTHORITY")
        return journal["approval_id"] in self.consumed_approvals()

    def snapshot_protected(self) -> dict:
        self._require_root_trust()
        return {name: peer_snapshot(required_container(name), name)
                for name in self.active_offer["protected_services"]}

    def record_intent(self, manifest: Mapping, decision: Mapping, protected: Mapping) -> None:
        self._bound(manifest)
        self._locked()
        # The existing Root-custodied deployment setting gates *all* normal
        # promotion entries. The original Teams-plan verifier and current
        # signed reauthorization run under the same native transaction lock.
        if (manifest["schema_version"] == "3.0"
                and read_normal_release_approval_channel() == "signed_teams_owner_only"
                and decision.get("authority_kind") != "verified_original_teams_plan"):
            deny("COORDINATED_TEAMS_ONLY_PRODUCTION_RELEASE_REQUIRED")
        authority = {}
        if decision.get("authority_kind") == "verified_original_teams_plan":
            reference = self.verify_teams_claim(manifest, decision["teams_claim"])
            if decision["approval_id"] != reference["approval_id"]:
                deny("COORDINATED_TEAMS_INTENT_REFERENCE")
            authority = {"authority_kind": "verified_original_teams_plan",
                         "teams_claim": reference, "teams_claim_consumed": False}
        elif "authority_kind" in decision or "teams_claim" in decision:
            deny("COORDINATED_UNKNOWN_NATIVE_AUTHORITY")
        atomic_root_json(self._journal_path(manifest), {
            **authority, "schema_version":"2.0", "manifest_sha256":digest(manifest),
            "release_id":manifest["release_id"], "scope_sha256":manifest["scope_sha256"],
            "approval_id":decision["approval_id"], "protected_before":protected,
            "original_configs":self.original_configs, "original_components":self.original_components,
            "candidate_configs":self.candidate_configs,
            "previous_readback":self.previous_readback, "host_anchor":self.host_anchor,
            "mutation_attempted":False, "status":"intent_durable_no_mutation", "created_at":utcnow(),
        })

    @contextmanager
    def frozen_transaction(self, manifest: Mapping, decision: Mapping):
        self._bound(manifest)
        self._locked()
        journal = self._journal(manifest)
        if (journal["approval_id"] != decision["approval_id"]
                or not self.authorization_consumed(manifest, journal)
                or self._frozen(manifest) != self.freeze_before):
            deny("COORDINATED_FROZEN_TRANSACTION_NOT_AUTHORIZED")
        if manifest["schema_version"] == "3.0":
            require_normal_deployment_enabled(FREEZE.parent, manifest["release_policy_sha256"])
        # A scoped signed exception uses the exact native helper under both
        # shared locks. The global freeze file stays active throughout; there
        # is no window in which legacy or another release becomes authorized.
        self._journal_update(manifest, "exact_signed_normal_policy_scope" if manifest["schema_version"] == "3.0"
                             else "exact_signed_scope_under_active_freeze")
        try:
            yield
        finally:
            self._frozen(manifest)
            self._journal_update(manifest, "normal_policy_preserved_pending_verify" if manifest["schema_version"] == "3.0"
                                 else "freeze_preserved_pending_verify")

    def promote_exact_target(self, m: Mapping, t: Mapping) -> None:
        self._target(m, t)
        self._locked()
        self._frozen(m)
        if m["schema_version"] == "3.0":
            require_normal_deployment_enabled(FREEZE.parent, m["release_policy_sha256"])
        journal = self._journal(m)
        if (not self.authorization_consumed(m, journal)
                or not exact_original(required_container(t["name"]), t)
                or config_fingerprint(required_container(t["name"])) != journal["original_configs"][t["name"]]):
            deny("COORDINATED_PREMUTATION_BASELINE_CHANGED")
        self._journal_update(m, "mutating_" + t["name"].replace("-", "_"), mutation_attempted=True)
        result = run(*self._args(m, t), timeout=480, allow_failure=True)
        if result.returncode or b"DEPLOYMENT=PASS" not in result.stdout:
            deny("COORDINATED_NATIVE_REPLACEMENT_FAILED")
        item = required_container(t["name"])
        retained = required_container(self._rollback_name(t["name"], m))
        if not exact_original(retained, t):
            deny("COORDINATED_RETAINED_ORIGINAL_DRIFT")
        if item["Image"] != t["candidate_image"] or source(item) != co.expected_target_revision(m, t):
            deny("COORDINATED_REPLACEMENT_IDENTITY_NOT_EXACT")
        ids = dict(self._journal(m).get("candidate_ids", {}))
        ids[t["name"]] = item["Id"]
        self._journal_update(m, "candidate_identity_durable", candidate_ids=ids)
        self._wait_candidate_ready(m, t, item)
        self._journal_update(m, "component_replacement_verified")

    def _verify_candidate_identity(self, m: Mapping, t: Mapping, item: Mapping) -> None:
        name = t["name"]
        journal = self._journal(m)
        if (item["Id"] != journal["candidate_ids"].get(name)
                or item["Image"] != t["candidate_image"]
                or source(item) != co.expected_target_revision(m, t)
                or config_fingerprint(item) != journal.get("candidate_configs", journal["original_configs"])[name]):
            deny("COORDINATED_CANDIDATE_OR_CONFIGURATION_DRIFT")

    def _wait_candidate_ready(self, m: Mapping, t: Mapping, item: Mapping) -> None:
        # The deploy helper has passed the HTTP health probe. Docker's own
        # health check runs on a separate schedule and can still be starting.
        started_at = item["State"]["StartedAt"]
        deadline = time.monotonic() + 60
        while True:
            self._verify_candidate_identity(m, t, item)
            state = item["State"]
            if state["StartedAt"] != started_at:
                deny("COORDINATED_CANDIDATE_RESTARTED_DURING_READINESS")
            health = (state.get("Health") or {}).get("Status")
            if not (state["Running"] and state["Status"] == "running" and health == "starting"):
                assert_healthy(item, t["name"])
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                deny("COORDINATED_CANDIDATE_READINESS_TIMEOUT")
            time.sleep(min(2, remaining))
            item = required_container(t["name"])

    def _verify_candidate(self, m: Mapping, t: Mapping, item: Mapping) -> None:
        self._verify_candidate_identity(m, t, item)
        assert_healthy(item, t["name"])

    def verify_candidate_targets(self, m: Mapping) -> None:
        for t in m["targets"]:
            self._verify_candidate(m, t, required_container(t["name"]))

    def publish_component_readback(self, m: Mapping, decision: Mapping) -> None:
        self._bound(m)
        self._locked()
        self.verify_candidate_targets(m)
        journal = self._journal(m)
        value = readback.validate({
            "schema_version":m["schema_version"], "status":"verified_component_release",
            "host_revision":journal["host_anchor"], "release_id":m["release_id"],
            "manifest_sha256":digest(m), "scope_sha256":m["scope_sha256"],
            **co.binding(m), "components":readback.inspect_components(),
        })
        # Record proposed readback durably BEFORE publication; recovery can
        # restore the exact prior state if interrupted during publication.
        self._journal_update(m, "component_readback_prepared", proposed_readback=value)

    def verify_component_readback(self, m: Mapping, *, frozen: bool) -> None:
        self._bound(m)
        self._locked()
        self._frozen(m)
        journal = self._journal(m)
        value = journal["proposed_readback"]
        readback.verify(value, readback.inspect_components(),
                        host_revision=readback.HOST_CURRENT.resolve(strict=True).name,
                        **co.binding(m))
        if frozen:
            publish_readback(value, journal["previous_readback"])
            if readback.verify_live() != value:
                deny("COORDINATED_PUBLISHED_READBACK_DRIFT")
            # Exercise the installed readback path, not a hypothetical source-only reader.
            result = run("runuser", "-u", "al", "--", "/usr/bin/python3", "-I", "-B",
                         str(CONTROL_HELPER), "--capture-native-health", timeout=90)
            actual = json.loads(result.stdout)
            baseline = root_json(CONTROL)["last_known_good"]["manifest"]
            readback.verify_host_fingerprint(baseline, actual, value)

    def restore_exact_target(self, m: Mapping, t: Mapping) -> None:
        self._target(m, t)
        self._locked()
        name = t["name"]
        retained_name = self._rollback_name(name, m)
        current, retained = inspect_container(name), inspect_container(retained_name)
        if current is not None and exact_original(current, t):
            if retained is not None:
                deny("COORDINATED_AMBIGUOUS_ORIGINAL")
            if not current["State"]["Running"]:
                run("docker", "start", name, timeout=90)
            return
        if retained is None or not exact_original(retained, t):
            deny("COORDINATED_ROLLBACK_ORIGINAL_NOT_EXACT")
        if current is not None:
            if (current["Image"] != t["candidate_image"]
                    or source(current) != co.expected_target_revision(m, t)):
                deny("COORDINATED_FOREIGN_CONTAINER_NO_ROLLBACK_MUTATION")
            journal = self._journal(m)
            expected_id = journal.get("candidate_ids", {}).get(name)
            if expected_id is not None:
                if current["Id"] != expected_id:
                    deny("COORDINATED_REPLACEMENT_ID_DRIFT")
            elif config_fingerprint(current) != journal.get("candidate_configs", journal["original_configs"])[name]:
                deny("COORDINATED_INTERRUPTED_CANDIDATE_UNVERIFIED")
            run("docker", "rm", "-f", name, timeout=90)
        run("docker", "rename", retained_name, name, timeout=30)
        run("docker", "start", name, timeout=90)

    def verify_rollback(self, m: Mapping) -> None:
        self._bound(m)
        journal = self._journal(m)
        for t in m["targets"]:
            item = required_container(t["name"])
            if not exact_original(item, t) or config_fingerprint(item) != journal["original_configs"][t["name"]]:
                deny("COORDINATED_ROLLBACK_IDENTITY_DRIFT")
            # Same health endpoint/runtime as native deploy, bounded.
            port, runtime = HEALTH[t["name"]]
            if runtime == "python":
                code = "import urllib.request; assert urllib.request.urlopen('http://127.0.0.1:%d/healthz',timeout=3).status==200" % port
                probe = ["python", "-c", code]
            else:
                code = "fetch('http://127.0.0.1:%d/healthz',{signal:AbortSignal.timeout(3000)}).then(r=>{if(r.status!==200)process.exit(1)}).catch(()=>process.exit(1))" % port
                probe = ["node", "-e", code]
            for _ in range(30):
                if run("docker", "exec", t["name"], *probe, timeout=8, allow_failure=True).returncode == 0:
                    try:
                        assert_healthy(required_container(t["name"]), t["name"])
                        break
                    except PermissionError:
                        pass
                time.sleep(2)
            else:
                deny("COORDINATED_ROLLBACK_HEALTH_UNVERIFIED")

    def clear_component_readback(self, m: Mapping) -> None:
        journal = self._journal(m)
        actual = readback.read()
        previous = journal["previous_readback"]
        if actual == previous:
            return
        if actual != journal.get("proposed_readback"):
            deny("COORDINATED_FOREIGN_READBACK_NO_ROLLBACK_MUTATION")
        publish_readback(previous, actual)

    def verify_freeze_restored(self, manifest: Mapping) -> None:
        self._bound(manifest)
        self._frozen(manifest)
        self._journal_update(manifest, "normal_policy_preserved_verified" if manifest["schema_version"] == "3.0"
                             else "freeze_preserved_verified")

    def record_outcome(self, m: Mapping, outcome: str, error: str = "") -> None:
        self._bound(m)
        self._locked()
        if outcome not in RESOLVED | {"rollback_unverified","recovery_required"}:
            deny("COORDINATED_UNKNOWN_OUTCOME")
        self._journal_update(m, "outcome_recorded", outcome=outcome, failure_class=error[:120])

    def _active_recovery_contention(self, manifest: Mapping, journal: Mapping) -> bool:
        """Recognize a bounded in-flight native transaction, never authority.

        Called only after failure to acquire the independently validated host
        lease. Exact root-custodied intent, known progress, and a live bounded
        native worker distinguish scheduling contention from a failed recovery.
        The native worker's existing verified one-hour start timeout bounds
        this deferral; an abandoned, failed, or stale journal is not success.
        """
        phases = {
            "intent_durable_no_mutation", "one_use_owner_proof_consumed",
            "one_use_teams_claim_consumed", "exact_signed_normal_policy_scope",
            "exact_signed_scope_under_active_freeze", "candidate_identity_durable",
            "component_replacement_verified", "component_readback_prepared",
            "normal_policy_preserved_pending_verify", "freeze_preserved_pending_verify",
            "normal_policy_preserved_verified", "freeze_preserved_verified",
            *("mutating_" + t["name"].replace("-", "_") for t in manifest["targets"]),
        }
        approval = journal.get("approval_id")
        if (journal.get("schema_version") != "2.0" or "outcome" in journal
                or journal.get("status") not in phases
                or type(journal.get("mutation_attempted")) is not bool
                or not isinstance(approval, str)):
            return False
        if journal.get("authority_kind") == "verified_original_teams_plan":
            claim = journal.get("teams_claim")
            if (not re.fullmatch(r"planapproval-(?:objective-)?[0-9a-f]{32}", approval)
                    or not isinstance(claim, dict) or claim.get("approval_id") != approval
                    or type(journal.get("teams_claim_consumed")) is not bool):
                return False
        elif ("authority_kind" in journal or "teams_claim" in journal
              or not APPROVAL.fullmatch(approval)):
            return False
        try:
            created = datetime.fromisoformat(journal["created_at"].replace("Z", "+00:00"))
            updated = datetime.fromisoformat(journal.get("updated_at", journal["created_at"]).replace("Z", "+00:00"))
            now = datetime.now(timezone.utc)
            if not now - timedelta(hours=1) <= created <= updated <= now:
                return False
        except (AttributeError, KeyError, TypeError, ValueError):
            return False
        for unit in ("jason-scoped-backport-requests.service",
                     "jason-owner-objective-executor.service"):
            raw = run("systemctl", "show", unit, "-p", "ActiveState",
                      "-p", "SubState", "-p", "TimeoutStartUSec",
                      timeout=12).stdout.decode()
            values = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
            if (values.get("ActiveState") == "activating"
                    and values.get("SubState") in ("start", "start-post")
                    and values.get("TimeoutStartUSec") == "1h"):
                return True
        return False

    def recover(self, m: Mapping) -> dict:
        """Crash recovery only; never promotes or closes a breaker."""
        self._bound(m)
        entered = False
        try:
            with self.release_lock(m):
                entered = True
                self._require_current_staged_scope()
                journal = self._journal(m)
                if journal["manifest_sha256"] != digest(m) or journal["scope_sha256"] != m["scope_sha256"]:
                    deny("COORDINATED_RECOVERY_SCOPE")
                if journal.get("outcome") in RESOLVED:
                    return {"status":"resolved_prior_attempt_no_action"}
                self.open_breaker("SCOPED_BACKPORT_COORDINATED_INTERRUPTED_TRANSACTION")
                if journal.get("mutation_attempted"):
                    if not self.authorization_consumed(m, journal):
                        deny("COORDINATED_RECOVERY_NO_CONSUMED_PROOF")
                    for t in reversed(m["targets"]):
                        self.restore_exact_target(m,t)
                    self.verify_rollback(m)
                    self.clear_component_readback(m)
                self.verify_protected_unchanged(journal["protected_before"])
                self.verify_freeze_restored(m)
                self.record_outcome(m,"rollback_verified" if journal.get("mutation_attempted") else "failed_before_mutation")
                return {"status":"interrupted_rollback_verified_breaker_open"}
        except HostGateDenied as exc:
            # Defer only actual acquisition contention with exact trusted
            # terminal evidence or a bounded live native transaction. Never
            # suppress a failure inside recovery, foreign/stale evidence,
            # unresolved terminal failure, or an untrusted lock. No effect
            # or success receipt occurs; retry under the same existing timer.
            if entered or str(exc) != "PMV4_HOST_TRANSACTION_BUSY":
                raise
            journal = root_json(self._journal_path(m))
            if (journal.get("release_id") != m["release_id"]
                    or journal.get("manifest_sha256") != digest(m)
                    or journal.get("scope_sha256") != m["scope_sha256"]):
                raise
            terminal = (journal.get("status") == "outcome_recorded"
                        and journal.get("outcome") in RESOLVED)
            if not terminal and not self._active_recovery_contention(m, journal):
                raise
            return {"status": "coordinated_recovery_deferred_host_transaction_busy",
                    "release_id": m["release_id"], "mutation_attempted": False,
                    "recovery_verified": False, "retry": "next_scheduled_run"}
