"""Read the root-authorized manager routing without issuing authority."""
from __future__ import annotations
import json
from pathlib import Path
import re
import stat
import subprocess

RECEIPT = Path("/etc/jason-owner-release/pmv4-e/engineering-manager-system-authorized.json")
GUARD = Path("/usr/local/lib/jason/pmv4-e-engineering-manager/manager_guard.py")
SYSTEM_TIMERS = ["jason-pmv4-engineering.timer", "jason-self-heal-watchdog.timer"]
WATCHDOG_TIMERS = ["jason-self-heal-watchdog.timer"]
ARTIFACTS = {"release_manager_host_runner.py", "jason_self_heal_watchdog.py",
             "pmv4_e_engineering_manager_client.py",
             "owner_approved_development_worker.py", "dependency_conflict_service.py",
             "development-concurrency-scopes.json", "isolated_service_common.py"}


def read_routing():
    try:
        RECEIPT.lstat()
    except FileNotFoundError:
        # Presence of a staged native successor is never interpreted as a
        # legacy acceptance. Old code is retained until the bounded cutover.
        if GUARD.exists() or GUARD.is_symlink():
            raise PermissionError("ENGINEERING_MANAGER_SUCCESSOR_RECEIPT_MISSING")
        return None
    m = GUARD.lstat()
    d = GUARD.parent.lstat()
    if not (GUARD.resolve() == GUARD and stat.S_ISREG(m.st_mode) and m.st_uid == m.st_gid == 0
            and m.st_nlink == 1 and stat.S_IMODE(m.st_mode) == 0o444
            and stat.S_ISDIR(d.st_mode) and d.st_uid == d.st_gid == 0 and not d.st_mode & 0o022):
        raise PermissionError("ENGINEERING_MANAGER_SUCCESSOR_GUARD_UNTRUSTED")
    p = subprocess.run(["/usr/bin/python3", "-I", "-B", str(GUARD), "--status"],
                       capture_output=True, text=True, timeout=100, check=False)
    if p.returncode or len(p.stdout) > 20000:
        raise PermissionError("ENGINEERING_MANAGER_SUCCESSOR_GUARD_DENIED")
    j = json.loads(p.stdout)
    if not (isinstance(j, dict) and j.get("status") == "verified_system_manager"
            and ((j.get("system_timers") == SYSTEM_TIMERS
                  and j.get("engineering_retired") is not True)
                 or (j.get("system_timers") == WATCHDOG_TIMERS
                     and j.get("engineering_retired") is True))
            and j.get("production_authority") is False
            and all(isinstance(j.get(k), str) and re.fullmatch("[0-9a-f]{40}", j[k])
                    for k in ("candidate_sha", "rollback_sha"))
            and set(j.get("artifact_sources", {})) == ARTIFACTS):
        raise PermissionError("ENGINEERING_MANAGER_SUCCESSOR_PROOF_INVALID")
    root = GUARD.parent / "releases" / j["candidate_sha"] / "tools"
    successor = j.get("controller_successor_sha")
    # The installed Root guard independently validates every chained
    # successor. A requested unbounded/ambiguous chain cannot route code.
    advances = j.get("controller_advance_count", 0)
    if (type(advances) is not int or not 0 <= advances <= 64
            or (advances and successor is None)):
        raise PermissionError("ENGINEERING_MANAGER_UNTRUSTED_CONTROLLER_LINEAGE")
    refreshed = {"release_manager_host_runner.py", "pmv4_e_engineering_manager_client.py"}
    if successor is not None:
        if (j.get("engineering_retired") is not True
                or not isinstance(successor,str)
                or re.fullmatch("[0-9a-f]{40}",successor) is None
                or successor == j["candidate_sha"]):
            raise PermissionError("ENGINEERING_MANAGER_UNTRUSTED_REFRESH_SOURCE")
        newer = GUARD.parent / "releases" / successor / "tools"
    for name, row in j["artifact_sources"].items():
        pinned = newer / name if successor is not None and name in refreshed else root / name
        if not (isinstance(row, dict) and row.get("source") == str(pinned)
                and isinstance(row.get("sha256"), str) and re.fullmatch("[0-9a-f]{64}", row["sha256"])):
            raise PermissionError("ENGINEERING_MANAGER_ARTIFACT_PROOF_INVALID")
    return j
