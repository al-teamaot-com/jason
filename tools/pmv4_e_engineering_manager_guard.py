"""Root-published successor receipt reader; strictly read-only.

This program never grants authority or starts units. A separately approved
native transaction publishes the exact receipt only after retiring the old
user triggers. The current Stage E acceptance is independently preserved.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess

ROOT = Path("/usr/local/lib/jason/pmv4-e-engineering-manager")
ENTRY = ROOT / "manager_guard.py"
RECEIPT = Path("/etc/jason-owner-release/pmv4-e/engineering-manager-system-authorized.json")
STAGE_E = RECEIPT.with_name("replacement-retirement-accepted.json")
STAGE_E_SHA256 = "a74d159851ca82cd1d94e996ee9469cc7ad923046d36f642c341a8a90fd20141"
LKG = "d1b8c196dadd4b672ec8ba47075f27bb61c98d63"
PARALLEL_RESULT = "e0fab889ba182db3092cfe55296dce66d27264834cfcaf1dd638f2b9d85f16be"
TIMERS = ("jason-pmv4-engineering.timer", "jason-self-heal-watchdog.timer")
SERVICES = tuple(x.replace(".timer", ".service") for x in TIMERS)
UNITS = TIMERS + SERVICES
RETIREMENT = RECEIPT.with_name("engineering-timer-retirement-accepted.json")
RETIREMENT_ACTION = "RETIRE-EXACT-AUTONOMOUS-ENGINEERING-KEEP-WATCHDOG"
MANAGER_REFRESH = RECEIPT.with_name("release-manager-controller-successor-accepted.json")
MANAGER_REFRESH_ACTION = "MAINTAIN-EXACT-RETIRED-PMV4-RELEASE-CONTROLLER"
MANAGER_ADVANCES = RECEIPT.with_name("release-manager-controller-advances")
RETAINED = (TIMERS[1], SERVICES[1])
RETIRED = (TIMERS[0], SERVICES[0])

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
ARTIFACTS = {
    "release_manager_host_runner.py": None,
    "pmv4_e_engineering_manager_client.py": None,
    "jason_self_heal_watchdog.py": None,
    "owner_approved_development_worker.py": "856eee72496931ca58d24997ba5c2ff172c81b74186b277b24efe238a414de27",
    "dependency_conflict_service.py": "517c6fd03033b13c1bfc2b3c261257fd9f5dcc3a281b1095872e7a19c920a8fa",
    "development-concurrency-scopes.json": "5d01893673c054b0f1636fffef8ad58c684e9352ef4b9136dcc2f33476e32423",
    "isolated_service_common.py": "b13b333e8463b2e32011872f4c82f0698ae7db001aaee8b28c089cd4dd110992",
}
ACTION = "RELOCATE-EXACT-PMV4-ENGINEERING-AND-WATCHDOG-MANAGERS"
PIPELINE_ACTION = "REPAIR-EXACT-PMV4-ENGINEERING-PIPELINE-CONTRACT"
PIPELINE_ARTIFACTS = frozenset({
    "pmv3_engineering_controller.py", "engineering_pipeline.py",
    "support_repair_host_worker.py", "todo_engineering_intake.py",
    "todo_release_bridge.py", "engineering_supervisor.py",
    "release_breaker_recovery_manager.py", "pmv3_integration_queue.py",
    "engineering_evidence_tools.py", "operational_acceptance_reader.py",
    "release_manager_gate.py", "pmv3_worker_release_gate.py",
    "change_integration_gate.py", "documentation_impact_gate.py",
})
CLOSED_LOOP_PREDECESSOR = "9b69aa8e2cdc7c9a037d044a5ac9d00cfcc2870f"
BREAKER_CUSTODY_PREDECESSOR = "1c028724328e0a758a59f7a58478e242317b84b1"
WATCHDOG_RECOVERY_PREDECESSOR = "c4e78d700b7ac347e9dee50c750d5de99780e2a2"
NORMAL_MANAGER_PREDECESSOR = "81ad19542cc8a720debb09d2ea7c511db6b9fc20"
NORMAL_MANAGER_OWNER_WORKER_SHA256 = "4a279d521a55e1ae1fe66f13b7dfd106fbda697c053ba42b2308cc19f1fc019e"
POST_RETIREMENT_MANAGER_PREDECESSOR = "db14810b945a39546ef27d48dbe439b5e0ec4e80"
POST_RETIREMENT_OWNER_WORKER_SHA256 = "cd09716a3941a941e7d19d5fda2aa4d9ce714933a8d6c3869356260ffe908f76"
LOCAL_REASONING_OWNER_WORKER_SHA256 = "4d72d2db1ac01a37f20e6624cb11bd632eaf4d63acf61e2612bb549b7e415029"
CLOSED_LOOP_PIPELINE_ARTIFACTS = PIPELINE_ARTIFACTS | {"issue_resolution_engine.py"}
PIPELINE_SOURCE = Path("/home/al/.local/lib/jason/engineering-worker-source")
PIPELINE_SOURCE_SHA = "1a7e7c1b03fce7dffa3ac6aab26480d614327e69"
PIPELINE_WRITES = (
    str(PIPELINE_SOURCE / ".git"),
    "/var/lib/jason/openclaw/autonomous-repair/lifecycle-events",
    "/home/al/jason-worktrees/support-repair-closure",
    "/home/al/jason-worktrees/support-repair",
    "/home/al/jason-worktrees/owner-approved-development",
    "/home/al/jason-worktrees/todo-closure",
    "/var/lib/jason/openclaw/support-repair",
    "/var/lib/jason/openclaw/release-manager",
)



class Denied(PermissionError):
    pass


def need(ok, why):
    if not ok:
        raise Denied("ENGINEERING_MANAGER_" + why)


def digest(raw):
    return sha256(raw).hexdigest()


def exact(value, size):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{" + str(size) + "}", value) is not None


def root_directory(path):
    meta = path.lstat()
    need(path.resolve() == path and stat.S_ISDIR(meta.st_mode) and meta.st_uid == meta.st_gid == 0
         and not meta.st_mode & 0o022, "DIRECTORY_CUSTODY")


def read(path, uid, mode=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        m = os.fstat(f.fileno())
        need(stat.S_ISREG(m.st_mode) and m.st_uid == m.st_gid == uid
             and m.st_nlink == 1 and not m.st_mode & 0o022
             and (mode is None or stat.S_IMODE(m.st_mode) == mode)
             and 0 < m.st_size <= 2000000, "FILE_CUSTODY")
        raw = f.read(2000001)
    need(len(raw) == m.st_size, "FILE_CHANGED")
    return raw


def validate_receipt(row):
    fields = {"schema_version", "action", "status", "candidate_sha", "rollback_sha",
              "scope_sha256", "approval_sha256", "stage_e_sha256", "parallel_result_sha256",
              "effective_policy_sha256", "guard_sha256", "unit_sha256", "artifact_sha256", "accepted_at"}
    need(isinstance(row, dict), "RECEIPT_TYPE")
    successor = row.get("schema_version") == "1.1"
    if successor:
        fields |= {"predecessor_candidate_sha", "predecessor_receipt_sha256",
                   "pipeline_artifact_sha256", "engineering_source_sha"}
        need(row.get("action") == PIPELINE_ACTION
             and exact(row.get("predecessor_candidate_sha"), 40)
             and row.get("predecessor_candidate_sha") != row.get("candidate_sha")
             and exact(row.get("predecessor_receipt_sha256"), 64)
             and row.get("engineering_source_sha") == PIPELINE_SOURCE_SHA
             and isinstance(row.get("pipeline_artifact_sha256"), dict)
             and set(row["pipeline_artifact_sha256"]) == (
                 CLOSED_LOOP_PIPELINE_ARTIFACTS
                 if row.get("predecessor_candidate_sha") in (
                     CLOSED_LOOP_PREDECESSOR, BREAKER_CUSTODY_PREDECESSOR, WATCHDOG_RECOVERY_PREDECESSOR,
                     NORMAL_MANAGER_PREDECESSOR, POST_RETIREMENT_MANAGER_PREDECESSOR)
                 else PIPELINE_ARTIFACTS)
             and all(exact(x, 64) for x in row["pipeline_artifact_sha256"].values()),
             "PIPELINE_SUCCESSOR_RECEIPT_INVALID")
    need(set(row) == fields and row["schema_version"] in ("1.0", "1.1")
         and row["action"] == (PIPELINE_ACTION if successor else ACTION) and row["status"] == "accepted"
         and exact(row["candidate_sha"], 40) and row["rollback_sha"] == LKG
         and row["candidate_sha"] != LKG and row["stage_e_sha256"] == STAGE_E_SHA256
         and row["parallel_result_sha256"] == PARALLEL_RESULT
         and all(exact(row[k], 64) for k in ("scope_sha256", "approval_sha256",
                                            "effective_policy_sha256", "guard_sha256")),
         "RECEIPT_IDENTITY")
    for field, keys in (("unit_sha256", UNITS), ("artifact_sha256", ARTIFACTS)):
        need(isinstance(row[field], dict) and set(row[field]) == set(keys)
             and all(exact(x, 64) for x in row[field].values()), "EXACT_HASH_SET")
    pins = dict(ARTIFACTS)
    # This one reviewed successor installs the already merged local
    # reasoning owner worker. All historical receipts retain their old pin.
    if successor and row["predecessor_candidate_sha"] == WATCHDOG_RECOVERY_PREDECESSOR:
        pins["owner_approved_development_worker.py"] = LOCAL_REASONING_OWNER_WORKER_SHA256
    if successor and row["predecessor_candidate_sha"] == NORMAL_MANAGER_PREDECESSOR:
        pins["owner_approved_development_worker.py"] = NORMAL_MANAGER_OWNER_WORKER_SHA256
    if successor and row["predecessor_candidate_sha"] == POST_RETIREMENT_MANAGER_PREDECESSOR:
        pins["owner_approved_development_worker.py"] = POST_RETIREMENT_OWNER_WORKER_SHA256
    need(all(row["artifact_sha256"][name] == pin for name, pin in pins.items() if pin),
         "PARALLEL_APPROVED_ARTIFACT_CHANGED")
    when = datetime.fromisoformat(row["accepted_at"])
    need(when.tzinfo is not None and when <= datetime.now(timezone.utc), "RECEIPT_TIME")
    return row


def validate_retirement_receipt(retired, predecessor, predecessor_bytes):
    """Accept only a separately published Root-owned exact Owner retirement.

    This is a *reader*. It never mints an approval, alters an existing
    immutable predecessor, or accepts a source-tree retirement declaration.
    The native Owner-approved transaction must issue the root receipt.
    """
    fields = {"schema_version", "action", "state", "candidate_sha",
              "predecessor_candidate_sha", "predecessor_receipt_sha256",
              "scope_sha256", "approval_sha256", "effective_policy_sha256",
              "guard_sha256", "unit_sha256", "artifact_sha256", "accepted_at"}
    need(isinstance(retired, dict) and set(retired) == fields
         and retired.get("schema_version") == "1.0"
         and retired.get("action") == RETIREMENT_ACTION
         and retired.get("state") == "accepted"
         and exact(retired.get("candidate_sha"), 40)
         and retired["candidate_sha"] not in (predecessor["candidate_sha"], LKG)
         and retired.get("predecessor_candidate_sha") == predecessor["candidate_sha"]
         and retired.get("predecessor_receipt_sha256") == digest(predecessor_bytes)
         and all(exact(retired.get(k), 64) for k in
                 ("scope_sha256", "approval_sha256", "effective_policy_sha256", "guard_sha256"))
         and isinstance(retired.get("unit_sha256"), dict)
         and set(retired["unit_sha256"]) == set(RETAINED)
         and all(exact(v, 64) for v in retired["unit_sha256"].values())
         and isinstance(retired.get("artifact_sha256"), dict)
         and set(retired["artifact_sha256"]) == set(ARTIFACTS)
         and all(exact(v, 64) for v in retired["artifact_sha256"].values()),
         "RETIREMENT_OWNER_SCOPE_AND_HISTORY")
    # The unrelated pinned worker/security inventory is unchanged. Only the
    # existing release, watchdog and manager-client readers may be replaced.
    for name in set(ARTIFACTS) - {
            "release_manager_host_runner.py", "jason_self_heal_watchdog.py",
            "pmv4_e_engineering_manager_client.py"}:
        need(retired["artifact_sha256"][name] == predecessor["artifact_sha256"][name],
             "RETIREMENT_UNRELATED_ARTIFACT_CHANGED")
    try:
        when = datetime.fromisoformat(retired["accepted_at"])
    except (ValueError, TypeError, AttributeError) as exc:
        raise Denied("ENGINEERING_MANAGER_RETIREMENT_TIME") from exc
    need(when.tzinfo is not None and when <= datetime.now(timezone.utc),
         "RETIREMENT_TIME")
    return retired


def accepted_retirement(predecessor, predecessor_bytes):
    try:
        RETIREMENT.lstat()
    except FileNotFoundError:
        return None
    # A present but untrusted record is a hard denial; never fall back to the
    # legacy two-timer topology if retirement was attempted but corrupted.
    row = json.loads(read(RETIREMENT, 0, 0o444))
    return validate_retirement_receipt(row, predecessor, predecessor_bytes)


def validate_manager_refresh(row, retirement, retirement_raw):
    """Accept only a Root-owned successor to the *immutable* retired manager.

    No Owner approval is created by this reader. The separate native installer
    must independently authenticate the Owner, bind its exact source/CI, seal
    the before-image and publish this receipt under the release transaction.
    """
    fields = {
        "schema_version", "action", "state", "candidate_sha",
        "retirement_candidate_sha", "retirement_receipt_sha256",
        "scope_sha256", "approval_sha256", "guard_sha256",
        "runner_sha256", "previous_runner_sha256",
        "client_sha256", "previous_client_sha256", "owner_oid",
        "accepted_at", "rollback_authorized", "provider_writes",
        "production_authority",
    }
    need(isinstance(row,dict) and set(row)==fields
         and row.get("schema_version")=="1.0"
         and row.get("action")==MANAGER_REFRESH_ACTION
         and row.get("state")=="accepted"
         and exact(row.get("candidate_sha"),40)
         and row["candidate_sha"] not in (retirement["candidate_sha"],LKG)
         and row.get("retirement_candidate_sha")==retirement["candidate_sha"]
         and row.get("retirement_receipt_sha256")==digest(retirement_raw)
         and row.get("previous_runner_sha256")
             ==retirement["artifact_sha256"]["release_manager_host_runner.py"]
         and row.get("previous_client_sha256")
             ==retirement["artifact_sha256"]["pmv4_e_engineering_manager_client.py"]
         and all(exact(row.get(k),64) for k in
                 ("scope_sha256","approval_sha256","guard_sha256",
                  "runner_sha256","client_sha256"))
         and row["runner_sha256"]!=row["previous_runner_sha256"]
         and row["client_sha256"]!=row["previous_client_sha256"]
         and isinstance(row.get("owner_oid"),str)
         and re.fullmatch(r"[0-9a-f-]{36}",row["owner_oid"]) is not None
         and row.get("rollback_authorized") is True
         and row.get("provider_writes") is False
         and row.get("production_authority") is False,
         "RETIRED_MANAGER_REFRESH_OWNER_SCOPE")
    try:
        when=datetime.fromisoformat(row["accepted_at"])
    except (ValueError,TypeError,KeyError) as exc:
        raise Denied("ENGINEERING_MANAGER_REFRESH_TIME") from exc
    need(when.tzinfo is not None and when<=datetime.now(timezone.utc),
         "RETIRED_MANAGER_REFRESH_ACCEPTED_TIME")
    return row


def validate_manager_advance(row, previous, previous_raw, retirement, retirement_raw):
    """Fail closed on an immutable, exact, separately Owner-authorized successor.

    A successor is only a replacement of the already signed controller;
    it cannot change the retired engineering topology or grant production.
    """
    fields = {
        "schema_version", "action", "state", "candidate_sha",
        "predecessor_candidate_sha", "predecessor_receipt_sha256",
        "retirement_candidate_sha", "retirement_receipt_sha256",
        "scope_sha256", "approval_sha256", "guard_sha256",
        "runner_sha256", "previous_runner_sha256",
        "client_sha256", "previous_client_sha256", "owner_oid",
        "accepted_at", "rollback_authorized", "provider_writes",
        "production_authority",
    }
    need(isinstance(row, dict) and set(row) == fields
         and row.get("schema_version") == "2.0"
         and row.get("action") == MANAGER_REFRESH_ACTION
         and row.get("state") == "accepted"
         and exact(row.get("candidate_sha"), 40)
         and row["candidate_sha"] not in
             (previous["candidate_sha"], retirement["candidate_sha"], LKG)
         and row.get("predecessor_candidate_sha") == previous["candidate_sha"]
         and row.get("predecessor_receipt_sha256") == digest(previous_raw)
         and row.get("retirement_candidate_sha") == retirement["candidate_sha"]
         and row.get("retirement_receipt_sha256") == digest(retirement_raw)
         and row.get("previous_runner_sha256") == previous["runner_sha256"]
         and row.get("previous_client_sha256") == previous["client_sha256"]
         and all(exact(row.get(k), 64) for k in
                 ("scope_sha256", "approval_sha256", "guard_sha256",
                  "runner_sha256", "client_sha256"))
         and (row["runner_sha256"] != row["previous_runner_sha256"]
              or row["client_sha256"] != row["previous_client_sha256"])
         and isinstance(row.get("owner_oid"), str)
         and re.fullmatch(r"[0-9a-f-]{36}", row["owner_oid"]) is not None
         and row.get("rollback_authorized") is True
         and row.get("provider_writes") is False
         and row.get("production_authority") is False,
         "RETIRED_MANAGER_ADVANCE_SCOPE")
    try:
        when = datetime.fromisoformat(row["accepted_at"])
    except (ValueError, TypeError, KeyError) as exc:
        raise Denied("ENGINEERING_MANAGER_ADVANCE_TIME") from exc
    need(when.tzinfo is not None and when <= datetime.now(timezone.utc),
         "RETIRED_MANAGER_ADVANCE_ACCEPTED_TIME")
    return row


def accepted_manager_refresh(retirement, retirement_raw):
    """Read the immutable initial receipt and a linear series of exact advances.

    The approved predecessor is never replaced. A fork, gap, unknown file,
    duplicate or untrusted directory blocks *all* manager routing.
    """
    try:
        MANAGER_REFRESH.lstat()
    except FileNotFoundError:
        need(not MANAGER_ADVANCES.exists() and not MANAGER_ADVANCES.is_symlink(),
             "RETIRED_MANAGER_ADVANCE_WITHOUT_PREDECESSOR")
        return None
    previous_raw = read(MANAGER_REFRESH, 0, 0o444)
    previous = validate_manager_refresh(
        json.loads(previous_raw), retirement, retirement_raw)
    try:
        MANAGER_ADVANCES.lstat()
    except FileNotFoundError:
        return previous
    root_directory(MANAGER_ADVANCES)
    entries = list(MANAGER_ADVANCES.iterdir())
    need(len(entries) <= 64, "RETIRED_MANAGER_ADVANCE_CHAIN_BOUNDED")
    pending = {}
    for path in entries:
        need(path.suffix == ".json" and exact(path.stem, 40),
             "RETIRED_MANAGER_ADVANCE_FOREIGN_FILE")
        raw = read(path, 0, 0o444)
        row = json.loads(raw)
        need(isinstance(row, dict) and row.get("candidate_sha") == path.stem
             and path.stem not in pending,
             "RETIRED_MANAGER_ADVANCE_FILE_IDENTITY")
        pending[path.stem] = (row, raw)
    seen = {previous["candidate_sha"]}
    while pending:
        children = [(sha, row, raw) for sha, (row, raw) in pending.items()
                    if row.get("predecessor_candidate_sha") == previous["candidate_sha"]]
        need(len(children) == 1, "RETIRED_MANAGER_ADVANCE_FORK_OR_GAP")
        sha, row, raw = children[0]
        need(sha not in seen, "RETIRED_MANAGER_ADVANCE_REPLAY")
        previous = validate_manager_advance(
            row, previous, previous_raw, retirement, retirement_raw)
        previous_raw = raw
        seen.add(sha)
        del pending[sha]
    return previous


# A source-only plan may select existing non-privileged support workers.
# This does not extend validate_receipt(), native installation or any grant.
RESUME_WORKER_ROOT = Path("/home/al/.local/lib/jason")

WORKER_REPLACEMENT_ARTIFACTS = frozenset({
    "support_repair_host_worker.py", "engineering_supervisor.py",
})


def validate_worker_replacement_profile(profile, receipt_raw):
    """Bind a planning record to the exact existing receipt; grant no authority."""
    need(isinstance(receipt_raw, bytes) and 0 < len(receipt_raw) <= 2_000_000,
         "WORKER_PLAN_RECEIPT")
    try:
        receipt = validate_receipt(json.loads(receipt_raw))
    except (ValueError, TypeError, KeyError) as exc:
        raise Denied("ENGINEERING_MANAGER_WORKER_PLAN_RECEIPT") from exc
    fields = {"schema_version", "mode", "source_sha", "predecessor_candidate_sha",
              "predecessor_receipt_sha256", "required_scheduled_cycles", "workers"}
    need(isinstance(profile, dict) and set(profile) == fields
         and profile["schema_version"] == "1.0" and profile["mode"] == "plan_only"
         and exact(profile["source_sha"], 40)
         and profile["source_sha"] != receipt["candidate_sha"]
         and profile["predecessor_candidate_sha"] == receipt["candidate_sha"]
         and profile["predecessor_receipt_sha256"] == digest(receipt_raw)
         and type(profile["required_scheduled_cycles"]) is int
         and 2 <= profile["required_scheduled_cycles"] <= 5,
         "WORKER_PLAN_PROFILE")
    workers = profile["workers"]
    installed = receipt.get("pipeline_artifact_sha256", {})
    need(isinstance(workers, dict) and workers
         and set(workers) <= WORKER_REPLACEMENT_ARTIFACTS & set(installed),
         "WORKER_PLAN_TARGETS")
    for name, row in workers.items():
        need(isinstance(row, dict) and set(row) == {"before_sha256", "after_sha256"}
             and exact(row["before_sha256"], 64) and exact(row["after_sha256"], 64)
             and row["before_sha256"] == installed[name]
             and row["before_sha256"] != row["after_sha256"],
             "WORKER_PLAN_ARTIFACT")
    return receipt


def review_retired_worker_resume_evidence(
    profile, *, predecessor_bytes, retirement_bytes, owner_pause_bytes, worker_plan
):
    """Validate exact historical scope for a future Root-governed recovery.

    This is a pure read-only review. It is NOT approval, unit admission, a
    successor receipt, or an alternative native installation mechanism.
    The accepted watchdog-only retirement remains effective.
    """
    required = {
        "schema_version", "mode", "source_sha", "retirement_candidate_sha",
        "retirement_receipt_sha256", "owner_pause_sha256",
        "worker_plan_scope_sha256", "selected_workers",
        "required_scheduled_cycles", "restore_retired_units",
        "activate_workers", "production_authority", "provider_writes",
        "requires_exact_signed_owner_release",
    }
    need(isinstance(profile, dict) and set(profile) == required
         and profile.get("schema_version") == "1.0"
         and profile.get("mode") == "review_only"
         and exact(profile.get("source_sha"), 40)
         and exact(profile.get("retirement_candidate_sha"), 40)
         and exact(profile.get("retirement_receipt_sha256"), 64)
         and exact(profile.get("owner_pause_sha256"), 64)
         and exact(profile.get("worker_plan_scope_sha256"), 64)
         and profile.get("restore_retired_units") is False
         and profile.get("activate_workers") is False
         and profile.get("production_authority") is False
         and profile.get("provider_writes") is False
         and profile.get("requires_exact_signed_owner_release") is True,
         "RESUME_REVIEW_POLICY")
    need(isinstance(predecessor_bytes, bytes)
         and 0 < len(predecessor_bytes) <= 2000000
         and isinstance(retirement_bytes, bytes)
         and 0 < len(retirement_bytes) <= 2000000
         and isinstance(owner_pause_bytes, bytes)
         and 0 < len(owner_pause_bytes) <= 16000,
         "RESUME_REVIEW_EVIDENCE_BYTES")
    predecessor = validate_receipt(json.loads(predecessor_bytes))
    retired = validate_retirement_receipt(
        json.loads(retirement_bytes), predecessor, predecessor_bytes
    )
    need(retired["candidate_sha"] == profile["retirement_candidate_sha"]
         and digest(retirement_bytes) == profile["retirement_receipt_sha256"],
         "RESUME_REVIEW_RETIREMENT_DRIFT")
    pause = json.loads(owner_pause_bytes)
    need(digest(owner_pause_bytes) == profile["owner_pause_sha256"]
         and isinstance(pause, dict)
         and pause.get("schema_version") == "1.0"
         and pause.get("status") == "paused_by_owner"
         and exact(pause.get("scope_sha256"), 64)
         and isinstance(pause.get("scope"), dict)
         and pause["scope"].get("action")
             == "TEMPORARY_OWNER_ENGINEERING_PAUSE_FOR_TEAMS_RELEASE"
         and isinstance(pause["scope"].get("preserves_timer"), str)
         and pause["scope"].get("preserves_timer")
             == "jason-pmv4-engineering.timer",
         "RESUME_REVIEW_OWNER_PAUSE_DRIFT")
    selected = profile["selected_workers"]
    names = sorted(WORKER_REPLACEMENT_ARTIFACTS)
    need(isinstance(selected, list) and selected == names
         and type(profile["required_scheduled_cycles"]) is int
         and 2 <= profile["required_scheduled_cycles"] <= 5,
         "RESUME_REVIEW_SELECTED_WORKERS")
    need(isinstance(worker_plan, dict)
         and worker_plan.get("status") == "source_only_not_production_eligible"
         and worker_plan.get("native_admission_required") is True
         and worker_plan.get("manager_receipt_update_required") is True
         and worker_plan.get("production_authority") is False
         and worker_plan.get("provider_writes") is False
         and worker_plan.get("runtime_or_mcp_restart_allowed") is False
         and worker_plan.get("queue_cutover") is False
         and worker_plan.get("source_sha") == profile["source_sha"]
         and worker_plan.get("scope_sha256") == profile["worker_plan_scope_sha256"]
         and worker_plan.get("required_scheduled_cycles")
             == profile["required_scheduled_cycles"]
         and set(worker_plan.get("changes", {}))
             == {str(RESUME_WORKER_ROOT / name) for name in selected},
         "RESUME_REVIEW_WORKER_SCOPE")
    contents = {k: v for k, v in worker_plan.items() if k != "scope_sha256"}
    need(digest(json.dumps(
             contents, sort_keys=True, separators=(",", ":"), allow_nan=False
         ).encode()) == worker_plan["scope_sha256"],
         "RESUME_REVIEW_PLAN_DIGEST")
    return {
        "retirement_sha256": digest(retirement_bytes),
        "pause_sha256": digest(owner_pause_bytes),
        "worker_plan_sha256": worker_plan["scope_sha256"],
        "selected_workers": selected,
        "required_scheduled_cycles": profile["required_scheduled_cycles"],
        "installed_retirement_preserved": True,
        "owner_pause_preserved": True,
        "production_authority": False,
        "provider_writes": False,
    }


def review_retired_owner_pause_escrow(
    profile, *, original_pause_bytes, retirement_record_bytes,
    accepted_retirement_bytes, verified_release_bytes,
    active_pause_observed,
):
    """Pure source review of the exact conditional Owner pause retirement.

    No live Root custody or Owner authority is established here. The installed
    Root successor must independently read and attest the original objects.
    """
    required = {
        "schema_version", "mode", "original_pause_sha256",
        "pause_retirement_record_sha256", "accepted_retirement_sha256",
        "verified_release_readback_sha256", "verified_release_id",
        "active_pause_path", "escrow_original_path", "escrow_record_path",
        "require_active_pause_absent", "production_authority", "provider_writes",
    }
    need(isinstance(profile, dict) and set(profile) == required
         and profile.get("schema_version") == "1.0"
         and profile.get("mode") == "retired_owner_pause_review_only"
         and all(exact(profile.get(key), 64) for key in (
             "original_pause_sha256", "pause_retirement_record_sha256",
             "accepted_retirement_sha256", "verified_release_readback_sha256"))
         and isinstance(profile.get("verified_release_id"), str)
         and profile["verified_release_id"].startswith("release-")
         and 16 <= len(profile["verified_release_id"][8:]) <= 40
         and all(ch in "0123456789abcdef"
                 for ch in profile["verified_release_id"][8:])
         and profile.get("require_active_pause_absent") is True
         and profile.get("production_authority") is False
         and profile.get("provider_writes") is False
         and active_pause_observed is None,
         "POSTPAUSE_REVIEW_POLICY_OR_LIVE_PAUSE")
    paths = (
        "active_pause_path", "escrow_original_path", "escrow_record_path"
    )
    need(all(isinstance(profile.get(k), str)
             and profile[k].startswith("/var/lib/jason/openclaw/support-repair/")
             and ".." not in profile[k].split("/")
             for k in paths)
         and profile["active_pause_path"] != profile["escrow_original_path"]
         and profile["escrow_record_path"]
             == profile["escrow_original_path"][:-5] + ".retirement-receipt.json",
         "POSTPAUSE_REVIEW_PATHS")
    for k, raw in (
        ("original_pause_sha256", original_pause_bytes),
        ("pause_retirement_record_sha256", retirement_record_bytes),
        ("accepted_retirement_sha256", accepted_retirement_bytes),
        ("verified_release_readback_sha256", verified_release_bytes),
    ):
        need(isinstance(raw, bytes) and 0 < len(raw) < 2000000
             and digest(raw) == profile[k], "POSTPAUSE_REVIEW_IMAGE:" + k)
    pause = json.loads(original_pause_bytes)
    receipt = json.loads(retirement_record_bytes)
    retirement = json.loads(accepted_retirement_bytes)
    release = json.loads(verified_release_bytes)
    need(pause.get("schema_version") == "1.0"
         and pause.get("status") == "paused_by_owner"
         and pause.get("scope", {}).get("action")
             == "TEMPORARY_OWNER_ENGINEERING_PAUSE_FOR_TEAMS_RELEASE"
         and pause.get("scope", {}).get("owner_identity")
             == "verified_licensed_jason_owner"
         and pause.get("recovery", "").startswith(
             "Only the exact matching Owner pause receipt may be removed after coordinated Teams completion"),
         "POSTPAUSE_REVIEW_ORIGINAL_PAUSE_INVALID")
    need(retirement.get("state") == "accepted"
         and receipt.get("action")
             == "RETIRE_EXACT_OWNER_ENGINEERING_PAUSE_AFTER_VERIFIED_TEAMS_COMPLETION"
         and receipt.get("original_sha256") == profile["original_pause_sha256"]
         and receipt.get("pause_scope_sha256") == pause["scope_sha256"]
         and receipt.get("original_pause_path") == profile["active_pause_path"]
         and receipt.get("preserved_original_path") == profile["escrow_original_path"]
         and receipt.get("completion_release_id") == profile["verified_release_id"]
         and receipt.get("accepted_root_engineering_retirement_sha256")
             == profile["accepted_retirement_sha256"]
         and receipt.get("root_release_status") == "verified_component_release"
         and receipt.get("root_retirement_altered") is False
         and receipt.get("engineering_services_activated") is False
         and receipt.get("production_release_performed") is False
         and release.get("status") == "verified_component_release"
         and release.get("release_id") == profile["verified_release_id"],
         "POSTPAUSE_REVIEW_RETIREMENT_OR_RELEASE_INVALID")
    return {
        "status": "source_only_retired_pause_evidence_reviewed",
        "active_pause_observed": False,
        "historical_pause_sha256": digest(original_pause_bytes),
        "retirement_record_sha256": digest(retirement_record_bytes),
        "accepted_root_retirement_sha256": digest(accepted_retirement_bytes),
        "completed_release_readback_sha256": digest(verified_release_bytes),
        "requires_live_root_and_owner_admission": True,
        "production_authority": False,
        "provider_writes": False,
    }


def properties(name, *, user):
    need(name in UNITS, "UNKNOWN_UNIT")
    cmd = ["/usr/bin/systemctl"]
    env = {"PATH": "/usr/bin:/bin", "HOME": "/home/al", "LANG": "C.UTF-8"}
    if user:
        cmd.append("--user")
        env.update(XDG_RUNTIME_DIR="/run/user/1000",
                   DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/1000/bus")
    args = ["LoadState", "ActiveState", "UnitFileState", "FragmentPath", "DropInPaths",
            "User", "Group", "NoNewPrivileges", "PrivateTmp", "ProtectSystem", "ProtectHome", "MainPID"]
    p = subprocess.run(cmd + ["show", name] + ["-p" + x for x in args],
                       capture_output=True, text=True, timeout=12, check=False, env=env)
    need(p.returncode in (0, 4), "SYSTEMD_READBACK_FAILED")
    values = dict(x.split("=", 1) for x in p.stdout.splitlines() if "=" in x)
    need("LoadState" in values and "ActiveState" in values, "SYSTEMD_READBACK_MISSING")
    return values


def verify_topology(query, *, diagnostic_watchdog=False, attest_failed_pair=False, retired=False):
    """Validate immutable unit topology independently from operational faults.

    Only the actual scheduled watchdog may be admitted when its exact peer
    oneshot is failed and quiescent. Ordinary status and engineering
    admission still deny. The watchdog must obtain strict routing before
    any existing recovery action; the native drift/breaker gates are unchanged.
    """
    need(not (diagnostic_watchdog and attest_failed_pair), "RECOVERY_ATTESTATION_MODE")
    failed_peer = None
    failed_pair = []
    for name in UNITS:
        old = query(name, user=True)
        need(old.get("LoadState") == "not-found" and old.get("ActiveState") == "inactive"
             and not old.get("FragmentPath") and not old.get("DropInPaths")
             and old.get("MainPID", "0") in ("", "0"), "OLD_USER_UNIT_NOT_RETIRED")
        new = query(name, user=False)
        if retired and name in RETIRED:
            need(new.get("LoadState") == "not-found" and new.get("ActiveState") == "inactive"
                 and not new.get("FragmentPath") and not new.get("DropInPaths")
                 and new.get("MainPID", "0") in ("", "0"),
                 "RETIRED_ENGINEERING_UNIT_REINSTALLED")
            continue
        need(new.get("LoadState") == "loaded" and new.get("FragmentPath") == "/etc/systemd/system/" + name
             and not new.get("DropInPaths"), "SYSTEM_UNIT_NOT_EXACT")
        if name in TIMERS:
            need(new.get("ActiveState") == "active" and new.get("UnitFileState") == "enabled",
                 "SYSTEM_TIMER_INACTIVE")
        else:
            need(all(new.get(k) == v for k, v in {
                     "User": "al", "Group": "al", "NoNewPrivileges": "yes",
                     "PrivateTmp": "yes", "ProtectSystem": "strict", "ProtectHome": "read-only",
                 }.items()), "SYSTEM_SERVICE_SANDBOX_CHANGED")
            active = new.get("ActiveState")
            if attest_failed_pair and active == "failed" and new.get("MainPID") == "0":
                failed_pair.append(name)
            elif (diagnostic_watchdog and name == SERVICES[0] and active == "failed"
                    and new.get("MainPID") == "0"):
                failed_peer = name
            else:
                need(active in ("inactive", "activating", "active"),
                     "SYSTEM_SERVICE_NOT_OPERATIONAL:" + name)
    if retired:
        need(not attest_failed_pair and failed_peer is None,
             "RETIRED_ENGINEERING_RECOVERY_NOT_ADMITTED")
    if attest_failed_pair:
        need(set(failed_pair) == set(SERVICES), "RECOVERY_FAILED_PAIR_NOT_EXACT")
        return tuple(sorted(failed_pair))
    return failed_peer


def verify_service_context(raw):
    # A UID check alone is insufficient; require the actual system-manager unit.
    paths = [line.split(":", 2)[-1] for line in raw.splitlines() if ":" in line]
    matches = [service for service in SERVICES if "/system.slice/" + service in paths]
    need(len(matches) == 1, "NOT_IN_REVIEWED_SYSTEM_SERVICE")
    return matches[0]


def verify_pipeline_sandbox():
    """Read-only checks in the actual system-manager mount namespace."""
    for path in map(Path, PIPELINE_WRITES):
        need(path.is_dir() and os.access(path, os.W_OK | os.X_OK)
             and not os.statvfs(path).f_flag & os.ST_RDONLY,
             "PIPELINE_REQUIRED_WRITE_PATH_UNAVAILABLE:" + str(path))
    for path in (PIPELINE_SOURCE, Path("/opt/jason/current"), RECEIPT.parent):
        need(bool(os.statvfs(path).f_flag & os.ST_RDONLY),
             "PIPELINE_PROTECTED_PATH_NOT_READONLY:" + str(path))
    need("NoNewPrivs:\t1" in Path("/proc/self/status").read_text(),
         "PIPELINE_PRIVILEGE_BOUNDARY_CHANGED")



def status(*, require_system=False, attest_failed_predecessor=False):
    need(os.geteuid() == os.getegid() == 1000, "UNEXPECTED_SERVICE_ACCOUNT")
    for path in (ROOT, RECEIPT.parent, RECEIPT.parent.parent, Path("/etc/systemd/system")):
        root_directory(path)
    original_receipt = read(RECEIPT, 0, 0o444)
    row = validate_receipt(json.loads(original_receipt))
    retirement = accepted_retirement(row, original_receipt)
    if retirement is not None:
        need(not attest_failed_predecessor, "RETIREMENT_FAILED_PREDECESSOR_NOT_SUPPORTED")
        refresh = accepted_manager_refresh(retirement,read(RETIREMENT,0,0o444))
        active_guard = (refresh or retirement)["guard_sha256"]
        need(Path(__file__).resolve() == ENTRY
             and digest(read(ENTRY, 0, 0o444)) == active_guard,
             "RETIREMENT_GUARD_CHANGED")
        need(digest(read(STAGE_E, 0, 0o444)) == row["stage_e_sha256"],
             "RETIREMENT_PREDECESSOR_STAGE_E_CHANGED")
        need(Path("/opt/jason/current").resolve(strict=True).name == row["rollback_sha"],
             "RETIREMENT_RUNTIME_CHANGED")
        release = ROOT / "releases" / retirement["candidate_sha"]
        for folder in (ROOT / "releases", release, release / "tools"):
            root_directory(folder)
        for unit, expected in retirement["unit_sha256"].items():
            need(digest(read(Path("/etc/systemd/system") / unit, 0, 0o644)) == expected,
                 "RETIREMENT_WATCHDOG_UNIT_BYTES_CHANGED")
        artifacts = {}
        for name, expected in retirement["artifact_sha256"].items():
            saved = release / "tools" / name
            live = Path("/home/al/.local/lib/jason") / name
            # Historical Root images are immutable, including the old runner.
            need(digest(read(saved,0,0o444))==expected,
                 "RETIREMENT_HISTORICAL_ARTIFACT_CHANGED:"+name)
            if refresh is not None and name in {
                    "release_manager_host_runner.py",
                    "pmv4_e_engineering_manager_client.py"}:
                saved = ROOT / "releases" / refresh["candidate_sha"] / "tools" / name
                expected = (refresh["runner_sha256"]
                            if name == "release_manager_host_runner.py"
                            else refresh["client_sha256"])
                for folder in (saved.parent.parent,saved.parent):
                    root_directory(folder)
            need(digest(read(saved, 0, 0o444)) == expected
                 and digest(read(live, 1000)) == expected,
                 "RETIREMENT_ARTIFACT_CHANGED:" + name)
            artifacts[name] = {"source": str(saved), "sha256": expected}
        service = (verify_service_context(Path("/proc/self/cgroup").read_text())
                   if require_system else None)
        need(not require_system or service == SERVICES[1],
             "RETIREMENT_ONLY_WATCHDOG_SERVICE_AUTHORIZED")
        verify_topology(properties, retired=True)
        return {"status": "verified_system_manager", "engineering_retired": True,
                "operational_ready": True,
                "candidate_sha": retirement["candidate_sha"],
                "rollback_sha": row["rollback_sha"],
                "scope_sha256": retirement["scope_sha256"],
                "system_timers": [TIMERS[1]],
                "artifact_sources": artifacts,
                "pipeline_artifact_sources": {}, "production_authority": False,
                **({"controller_successor_sha":refresh["candidate_sha"],
                    "controller_advance_count": (
                        len(list(MANAGER_ADVANCES.iterdir()))
                        if MANAGER_ADVANCES.is_dir() else 0)}
                   if refresh is not None else {})}
    need(digest(read(STAGE_E, 0, 0o444)) == row["stage_e_sha256"], "ORIGINAL_STAGE_E_CHANGED")
    # The native signed installer may use the reviewed successor source
    # strictly as a read-only preflight of the failed predecessor. This is
    # never a successful live routing/status proof and is not a CLI mode.
    need(not attest_failed_predecessor or (
        not require_system and row["candidate_sha"] == WATCHDOG_RECOVERY_PREDECESSOR),
        "RECOVERY_PREDECESSOR_NOT_EXACT")
    need((attest_failed_predecessor or Path(__file__).resolve() == ENTRY)
         and digest(read(ENTRY, 0, 0o444)) == row["guard_sha256"], "GUARD_CHANGED")
    need(Path("/opt/jason/current").resolve(strict=True).name == row["rollback_sha"], "RUNTIME_CHANGED")
    release = ROOT / "releases" / row["candidate_sha"]
    for path in (ROOT / "releases", release, release / "tools"):
        root_directory(path)
    artifacts = {}
    for name, expected in row["artifact_sha256"].items():
        saved = release / "tools" / name
        live = Path("/home/al/.local/lib/jason") / name
        need(digest(read(saved, 0, 0o444)) == expected
             and digest(read(live, 1000)) == expected, "ARTIFACT_CHANGED:" + name)
        artifacts[name] = {"source": str(saved), "sha256": expected}
    pipeline_sources = {}
    if row["schema_version"] == "1.1":
        prior = read(release / "predecessor.json", 0, 0o444)
        predecessor = validate_receipt(json.loads(prior))
        need(digest(prior) == row["predecessor_receipt_sha256"]
             and predecessor["candidate_sha"] == row["predecessor_candidate_sha"]
             and predecessor["rollback_sha"] == row["rollback_sha"],
             "PIPELINE_PREDECESSOR_CHANGED")
        for name, expected in row["pipeline_artifact_sha256"].items():
            need(digest(read(release / "tools" / name, 0, 0o444)) == expected
                 and digest(read(Path("/home/al/.local/lib/jason") / name, 1000)) == expected,
                 "PIPELINE_ARTIFACT_CHANGED:" + name)
            pipeline_sources[name] = {"source": str(release / "tools" / name), "sha256": expected}
        source_head = subprocess.run(
            ["/usr/bin/git", "-C", str(PIPELINE_SOURCE), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10, check=False,
            env={"PATH": "/usr/bin:/bin", "HOME": "/home/al", "GIT_OPTIONAL_LOCKS": "0"},
        )
        need(source_head.returncode == 0 and source_head.stdout.strip() == row["engineering_source_sha"],
             "PIPELINE_SOURCE_REVISION_CHANGED")
    for name, expected in row["unit_sha256"].items():
        need(digest(read(Path("/etc/systemd/system") / name, 0, 0o644)) == expected,
             "UNIT_BYTES_CHANGED")
    service = (verify_service_context(Path("/proc/self/cgroup").read_text())
               if require_system else None)
    failed_peer = verify_topology(properties, diagnostic_watchdog=service == SERVICES[1],
                                  attest_failed_pair=attest_failed_predecessor)
    if require_system and row["schema_version"] == "1.1" and service == SERVICES[0]:
        verify_pipeline_sandbox()
    return {"status": ("verified_failed_manager_integrity" if attest_failed_predecessor
                       else "verified_system_manager" if failed_peer is None
                       else "watchdog_diagnostics_only"),
            "operational_ready": failed_peer is None,
            "failed_peer": failed_peer, "candidate_sha": row["candidate_sha"],
            "rollback_sha": row["rollback_sha"], "scope_sha256": row["scope_sha256"],
            "system_timers": list(TIMERS), "artifact_sources": artifacts,
            "pipeline_artifact_sources": pipeline_sources,
            "production_authority": False}


def verify_bounded_receipt_profile(row, *, retirement_raw, pause_raw,
                                   retirement_event_raw, teams_proof_raw,
                                   policy_raw, installed_worker_raw,
                                   unit_file_raw):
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
             "worker_sha256", "rollback_sha256",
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


def require_bounded_review():
    """Read an installed Root receipt in the exact system service context.

    No installed receipt means denial. Source JSON or a local shell process
    cannot create a Root-approved unit admission.
    """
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
    p = argparse.ArgumentParser()
    choice = p.add_mutually_exclusive_group(required=True)
    choice.add_argument("--status", action="store_true")
    choice.add_argument("--require-system", action="store_true")
    choice.add_argument("--require-bounded-review", action="store_true")
    a = p.parse_args()
    try:
        row = (require_bounded_review() if a.require_bounded_review
               else status(require_system=a.require_system))
        print(json.dumps(row, sort_keys=True))
        return 0
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        print("DENIED:" + type(exc).__name__ + ":" + str(exc)[:180])
        return 255


if __name__ == "__main__":
    raise SystemExit(main())
