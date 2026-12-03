#!/usr/bin/env python3
"""Optional read-only post-retirement systemd admission; no issuer or installer.

This separate Root-custodied reader delegates the ENTIRE historical manager
lineage check to the ORIGINAL immutable manager_guard.py. The separately
accepted retirement receipt is not changed merely to add a bounded mode.
"""
from __future__ import annotations
import argparse
from datetime import datetime,timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import stat
import subprocess
import sys

ROOT = Path("/usr/local/lib/jason/pmv4-e-engineering-manager")
ENTRY = ROOT/"bounded_review_guard.py"
BASE_ENTRY = ROOT/"manager_guard.py"
# Source-only tests resolve the matching old manager source, but the live
# service exclusively invokes the installed Root-owned exact target.
base_source=(BASE_ENTRY if Path(__file__).resolve()==ENTRY
             else Path(__file__).with_name("pmv4_e_engineering_manager_guard.py"))
base=runpy.run_path(str(base_source))
for name in ("status","need","digest","exact","Denied","read","properties",
             "root_directory","RECEIPT","RETIREMENT","RETIREMENT_ACTION"):
    globals()[name]=base[name]

# A distinct Root-issued bounded review is an OPTIONAL successor to accepted
# retirement, not a reinterpretation of the old engineering manager receipt.
BOUNDED_REVIEW_RECEIPT = RECEIPT.with_name(
    "bounded-engineering-activation-accepted.json"
)
BOUNDED_REVIEW_ROOT = Path("/etc/jason-owner-release/engineering-resume")
BOUNDED_REVIEW_POLICY = BOUNDED_REVIEW_ROOT / "bounded-admission.json"
BOUNDED_REVIEW_OWNER_PROOF = RECEIPT.with_name(
    "bounded-engineering-original-teams-plan.json"
)
BOUNDED_REVIEW_SERVICE = "jason-bounded-engineering-review.service"
BOUNDED_REVIEW_TIMER = "jason-bounded-engineering-review.timer"
BOUNDED_REVIEW_UNITS = (BOUNDED_REVIEW_SERVICE, BOUNDED_REVIEW_TIMER)
BOUNDED_REVIEW_ACTION = (
    "ACTIVATE-EXACT-BOUNDED-POSTRETIREMENT-ENGINEERING-REVIEW"
)
BOUNDED_REVIEW_ARCHIVED_PAUSE = Path(
    "/var/lib/jason/openclaw/support-repair/owner-pause-retired/"
    "0a83093af1ee1bd428f1294eeaa7f8e542a891b5bae86c479bdf5be7207f177c.json"
)
BOUNDED_REVIEW_PAUSE_RECORD = BOUNDED_REVIEW_ARCHIVED_PAUSE.with_suffix(
    ".retirement-receipt.json"
)
BOUNDED_REVIEW_ACTIVE_PAUSE = Path(
    "/var/lib/jason/openclaw/support-repair/pmv3-engineering-owner-pause.json"
)

def verify_bounded_receipt_profile(row, *, retirement_raw, pause_raw,
                                   retirement_event_raw, teams_proof_raw,
                                   policy_raw, installed_worker_raw,
                                   unit_file_raw, bounded_guard_raw):
    """Pure guard-only check of a future, Root-approved bounded review.

    The independent native installer MUST validate the ORIGINAL cryptographic
    Teams claim under its protected transaction before creating the Root proof.
    This reader never issues authority or approves the release itself.
    """
    required = {
        "schema_version", "action", "state", "source_sha", "scope_sha256",
        "retirement_sha256", "historical_pause_sha256",
        "pause_retirement_record_sha256", "teams_plan_proof_sha256",
        "root_policy_sha256", "worker_sha256", "unit_sha256",
        "bounded_guard_sha256",
        "allowed_support_ids", "required_scheduled_cycles",
        "teams_claim_consumed", "authorization_kind",
        "rollback_sha256", "accepted_at", "provider_writes",
        "source_merge_allowed", "production_release_allowed",
        "legacy_timer_restoration",
    }
    need(isinstance(row, dict) and set(row) == required
         and row.get("schema_version") == "1.0"
         and row.get("action") == BOUNDED_REVIEW_ACTION
         and row.get("state") == "accepted"
         and exact(row.get("source_sha"), 40)
         and all(exact(row.get(key), 64) for key in (
             "scope_sha256", "retirement_sha256",
             "historical_pause_sha256", "pause_retirement_record_sha256",
             "teams_plan_proof_sha256", "root_policy_sha256",
             "worker_sha256", "rollback_sha256", "bounded_guard_sha256",
         ))
         and isinstance(row.get("unit_sha256"), dict)
         and set(row["unit_sha256"]) == set(BOUNDED_REVIEW_UNITS)
         and all(exact(value, 64) for value in row["unit_sha256"].values())
         and row.get("teams_claim_consumed") is True
         and row.get("authorization_kind") == "verified_original_teams_plan"
         and type(row.get("required_scheduled_cycles")) is int
         and row["required_scheduled_cycles"] == 2
         and type(row.get("allowed_support_ids")) is list
         and len(row["allowed_support_ids"]) == 1
         and isinstance(row["allowed_support_ids"][0], str)
         and re.fullmatch(r"SUPPORT-(?:[A-Z]+-[0-9]+|AUTO-[A-F0-9]{12})",
                          row["allowed_support_ids"][0]) is not None
         and all(row.get(flag) is False for flag in (
             "provider_writes", "source_merge_allowed",
             "production_release_allowed", "legacy_timer_restoration"
         )), "BOUNDED_GUARD_EXACT_RECEIPT")
    try:
        when = datetime.fromisoformat(row["accepted_at"])
    except (TypeError, ValueError, KeyError) as exc:
        raise Denied("ENGINEERING_MANAGER_BOUNDED_RECEIPT_TIME") from exc
    need(when.tzinfo is not None and when <= datetime.now(timezone.utc),
         "BOUNDED_RECEIPT_TIME")
    need(all(isinstance(raw, bytes) and raw and len(raw) < 2000000
             for raw in (
                 retirement_raw, pause_raw, retirement_event_raw,
                 teams_proof_raw, policy_raw, installed_worker_raw,
                 bounded_guard_raw,
             )) and isinstance(unit_file_raw, dict)
         and set(unit_file_raw) == set(BOUNDED_REVIEW_UNITS)
         and all(isinstance(raw, bytes) and raw and len(raw) < 16000
                 for raw in unit_file_raw.values()),
         "BOUNDED_GUARD_SOURCE_IMAGES")
    need(row["retirement_sha256"] == digest(retirement_raw)
         and row["historical_pause_sha256"] == digest(pause_raw)
         and row["pause_retirement_record_sha256"] == digest(retirement_event_raw)
         and row["teams_plan_proof_sha256"] == digest(teams_proof_raw)
         and row["root_policy_sha256"] == digest(policy_raw)
         and row["worker_sha256"] == digest(installed_worker_raw)
         and row["bounded_guard_sha256"] == digest(bounded_guard_raw)
         and all(digest(raw) == row["unit_sha256"][unit]
                 for unit, raw in unit_file_raw.items()),
         "BOUNDED_GUARD_SOURCE_HASH_MISMATCH")
    retirement = json.loads(retirement_raw)
    pause = json.loads(pause_raw)
    event = json.loads(retirement_event_raw)
    teams_proof = json.loads(teams_proof_raw)
    policy = json.loads(policy_raw)
    need(retirement.get("state") == "accepted"
         and retirement.get("action") == RETIREMENT_ACTION
         and pause.get("status") == "paused_by_owner"
         and pause.get("scope", {}).get("action")
             == "TEMPORARY_OWNER_ENGINEERING_PAUSE_FOR_TEAMS_RELEASE"
         and event.get("action")
             == "RETIRE_EXACT_OWNER_ENGINEERING_PAUSE_AFTER_VERIFIED_TEAMS_COMPLETION"
         and event.get("original_sha256") == digest(pause_raw)
         and event.get("accepted_root_engineering_retirement_sha256")
             == digest(retirement_raw)
         and event.get("engineering_services_activated") is False
         and event.get("root_retirement_altered") is False
         and event.get("production_release_performed") is False,
         "BOUNDED_GUARD_PREDECESSOR_INVALID")
    need(isinstance(teams_proof, dict)
         and set(teams_proof) == {
             "schema_version", "authorization_kind", "claim_consumed",
             "source_sha", "scope_sha256", "teams_claim_sha256",
             "issuer_verifier_sha256", "issued_at",
         }
         and teams_proof.get("schema_version") == "1.0"
         and teams_proof["authorization_kind"] == "verified_original_teams_plan"
         and teams_proof["claim_consumed"] is True
         and teams_proof["source_sha"] == row["source_sha"]
         and teams_proof["scope_sha256"] == row["scope_sha256"]
         and all(exact(teams_proof.get(k), 64) for k in (
             "teams_claim_sha256", "issuer_verifier_sha256"
         )), "BOUNDED_GUARD_TEAMS_PROOF_NOT_EXACT")
    need(isinstance(policy, dict)
         and set(policy) == {
             "schema_version", "mode", "allowed_support_items",
             "max_active", "allowed_phases", "max_scheduled_cycles",
             "source_publication_allowed", "source_merge_allowed",
             "production_release_allowed", "provider_writes_allowed",
         }
         and policy.get("schema_version") == "1.0"
         and policy.get("mode") == "diagnosis_only"
         and policy.get("allowed_support_items") == row["allowed_support_ids"]
         and type(policy.get("max_active")) is int
         and policy["max_active"] == 1
         and policy.get("allowed_phases")
             == ["identified", "diagnosing", "bounded_readmission_waiting"]
         and type(policy.get("max_scheduled_cycles")) is int
         and policy["max_scheduled_cycles"] == row["required_scheduled_cycles"]
         and all(policy.get(k) is False for k in (
             "source_publication_allowed", "source_merge_allowed",
             "production_release_allowed", "provider_writes_allowed"
         )), "BOUNDED_GUARD_POLICY_EXPANDED")
    return {
        "status": "accepted_for_exact_bounded_review",
        "role": "bounded_engineering_review",
        "unit": BOUNDED_REVIEW_SERVICE,
        "source_sha": row["source_sha"],
        "scope_sha256": row["scope_sha256"],
        "allowed_support_items": row["allowed_support_ids"],
        "cycle_limit": row["required_scheduled_cycles"],
        "production_authority": False,
        "provider_writes": False,
        "owner_authority_issued": False,
    }


def require_no_production_docker_socket():
    """Check actual service namespace permissions, never connect to Docker."""
    for socket in ("/run/docker.sock", "/var/run/docker.sock"):
        need(not os.access(socket, os.R_OK)
             and not os.access(socket, os.W_OK),
             "BOUNDED_PRODUCTION_DOCKER_SOCKET_ACCESS")


def require_bounded_review():
    """Read an installed Root receipt in the exact system service context.

    No installed receipt means denial. Source JSON or a local shell process
    cannot create a Root-approved unit admission.
    """
    need(Path(__file__).resolve() == ENTRY,
         "BOUNDED_GUARD_EXACT_ROOT_ENTRY_REQUIRED")
    # An immutable Root original manager must prove its own historic signed
    # receipt and ongoing runtime health before this optional service may run.
    existing = status()
    need(existing.get("status") == "verified_system_manager"
         and existing.get("engineering_retired") is True
         and existing.get("operational_ready") is True,
         "BOUNDED_PREDECESSOR_NOT_OPERATIONAL")
    need(os.geteuid() == os.getegid() == 1000,
         "BOUNDED_SERVICE_IDENTITY")
    cgroup = Path("/proc/self/cgroup").read_text()
    name = "/" + BOUNDED_REVIEW_SERVICE
    paths = [line.split(":", 2)[-1] for line in cgroup.splitlines()
             if ":" in line]
    need(any(path.endswith(name) and path.startswith("/system.slice/")
             for path in paths), "BOUNDED_GUARD_WRONG_SERVICE_CONTEXT")
    require_no_production_docker_socket()
    for directory in (
        BOUNDED_REVIEW_RECEIPT.parent, BOUNDED_REVIEW_ROOT,
        Path("/etc/systemd/system"),
    ):
        root_directory(directory)
    need(not os.path.lexists(BOUNDED_REVIEW_ACTIVE_PAUSE),
         "BOUNDED_ORIGINAL_PAUSE_RECREATED")
    receipt = json.loads(read(BOUNDED_REVIEW_RECEIPT, 0, 0o444))
    unit_files = {
        unit: read(Path("/etc/systemd/system") / unit, 0, 0o644)
        for unit in BOUNDED_REVIEW_UNITS
    }
    result = verify_bounded_receipt_profile(
        receipt, retirement_raw=read(RETIREMENT, 0, 0o444),
        pause_raw=read(BOUNDED_REVIEW_ARCHIVED_PAUSE, 1000, 0o600),
        retirement_event_raw=read(BOUNDED_REVIEW_PAUSE_RECORD, 1000, 0o600),
        teams_proof_raw=read(BOUNDED_REVIEW_OWNER_PROOF, 0, 0o444),
        policy_raw=read(BOUNDED_REVIEW_POLICY, 0, 0o444),
        installed_worker_raw=read(
            Path("/home/al/.local/lib/jason/support_repair_host_worker.py"),
            1000, 0o700),
        unit_file_raw=unit_files,
        bounded_guard_raw=read(ENTRY, 0, 0o444),
    )
    service = properties(BOUNDED_REVIEW_SERVICE, user=False)
    timer = properties(BOUNDED_REVIEW_TIMER, user=False)
    need(service.get("LoadState") == "loaded"
         and service.get("FragmentPath")
             == "/etc/systemd/system/" + BOUNDED_REVIEW_SERVICE
         and service.get("ActiveState") == "activating"
         and service.get("User") == "al"
         and service.get("Group") == "al"
         and service.get("NoNewPrivileges") == "yes"
         and service.get("ProtectSystem") == "strict"
         and service.get("ProtectHome") == "read-only"
         and service.get("PrivateTmp") == "yes"
         and not service.get("DropInPaths"),
         "BOUNDED_GUARD_SERVICE_CONTEXT_DRIFT")
    need(timer.get("LoadState") == "loaded"
         and timer.get("FragmentPath")
             == "/etc/systemd/system/" + BOUNDED_REVIEW_TIMER
         and timer.get("ActiveState") == "active"
         and timer.get("UnitFileState") == "static"
         and not timer.get("DropInPaths"),
         "BOUNDED_GUARD_TIMER_CONTEXT_DRIFT")
    return result


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--require-bounded-review",action="store_true",required=True)
    parser.parse_args()
    try:
        print(json.dumps(require_bounded_review(),sort_keys=True))
        return 0
    except (PermissionError,OSError,ValueError,TypeError,KeyError,
            subprocess.SubprocessError) as exc:
        print("DENIED:"+type(exc).__name__+":"+str(exc)[:180])
        return 255

if __name__=="__main__":
    raise SystemExit(main())
