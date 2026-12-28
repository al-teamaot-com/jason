"""Fixed, metadata-only contract for a DNSFilter runtime remount.

No I/O, privileged command, authority, or executable entrypoint. The independently
admitted Root recovery handler owns the real observations and signed transaction.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

RUNTIME = "jason-runtime"
PEERS = ("jason-mcp-pilot", "jason-teams-gateway", "jason-pmv4-ticket-core")
SOURCE = "/var/lib/jason/runtime-secrets/openbao/dnsfilter-read-approle/secret-id"
DEST = "/run/jason-secrets/openbao/dnsfilter/secret_id"
PROBLEM = {"kind": "failed_user_unit", "state": "failed",
           "unit": "jason-dnsfilter-boundary-reconcile.service"}
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")


def need(ok, code):
    if not ok:
        raise PermissionError("RUNTIME_REMOUNT_" + code)


def _hex(value):
    return type(value) is str and HEX64.fullmatch(value) is not None


def protected_state(control, drift, *, rollback_sha, manifest_sha256, now):
    """Permit only the observed drift-only incident, not a failed release."""
    lkg = (control.get("last_known_good") or {}).get("manifest") or {}
    breaker = control.get("circuit_breaker") or {}
    need(type(rollback_sha) is str and SHA.fullmatch(rollback_sha)
         and lkg.get("revision") == rollback_sha
         and lkg.get("runtime_revision") == rollback_sha
         and lkg.get("mcp_revision") == rollback_sha
         and lkg.get("complete") is True and _hex(manifest_sha256),
         "EXACT_LKG_REQUIRED")
    need(breaker.get("state") == "open"
         and breaker.get("source") == "production_drift_watchdog"
         and breaker.get("reason") == "continuous_production_drift_detected"
         and type(breaker.get("opened_at")) is str
         and bool(breaker["opened_at"])
         and breaker.get("problem_count") == 1
         and breaker.get("problem_kinds") == ["failed_user_unit"],
         "EXACT_DRIFT_BREAKER_REQUIRED")
    need(drift.get("status") == "drift_detected"
         and drift.get("problems") == [PROBLEM], "EXACT_SINGLE_DRIFT_REQUIRED")
    observed = datetime.fromisoformat(drift["observed_at"].replace("Z", "+00:00"))
    need(observed.tzinfo is not None and now.tzinfo is not None
         and 0 <= (now - observed).total_seconds() <= 120, "FRESH_DRIFT_REQUIRED")
    # Watchdog refresh timestamps change on every sample. The immutable LKG,
    # cause, exact problem and containers/mount observations bind the incident.
    return {"revision": rollback_sha, "lkg_manifest_sha256": manifest_sha256,
            "state": "open", "source": breaker["source"],
            "reason": breaker["reason"], "opened_at": breaker["opened_at"],
            "problem": dict(PROBLEM)}


def verify_before(before):
    need(type(before) is dict and set(before) == {
        "protected", "runtime", "peers", "host_inode", "mounted_inode"
    }, "EXACT_OBSERVATION")
    runtime = before["runtime"]
    need(type(runtime) is dict and set(runtime) == {
        "id", "image", "config_sha256", "started_at"
    } and _hex(runtime["id"]) and isinstance(runtime["image"], str)
        and runtime["image"].startswith("sha256:") and _hex(runtime["image"][7:])
        and _hex(runtime["config_sha256"]) and isinstance(runtime["started_at"], str)
        and bool(runtime["started_at"]), "EXACT_RUNTIME")
    need(type(before["peers"]) is dict and set(before["peers"]) == set(PEERS),
         "EXACT_PEERS")
    for peer in before["peers"].values():
        need(type(peer) is dict and set(peer) == set(runtime)
             and _hex(peer["id"]) and isinstance(peer["image"], str)
             and peer["image"].startswith("sha256:") and _hex(peer["image"][7:])
             and _hex(peer["config_sha256"]) and bool(peer["started_at"]),
             "PEER_IDENTITY")
    for key in ("host_inode", "mounted_inode"):
        value = before[key]
        need(type(value) is list and len(value) == 5 and
             all(type(v) is int and v >= 0 for v in value)
             and value[1] > 0 and value[4] > 0, "INODE_METADATA")
    need(before["host_inode"][:2] != before["mounted_inode"][:2], "STALE_MOUNT_REQUIRED")
    return before


def verify_after(before, after):
    """One restart may change Runtime start time and its live inode only."""
    verify_before(before)
    need(set(after) == set(before), "EXACT_AFTER")
    need(after["protected"] == before["protected"], "PROTECTED_STATE_CHANGED")
    need(after["peers"] == before["peers"], "PEER_CHANGED")
    need(after["host_inode"] == before["host_inode"]
         and after["mounted_inode"] == before["host_inode"], "MOUNT_NOT_RESTORED")
    old, new = before["runtime"], after["runtime"]
    need(type(new) is dict and set(new) == set(old)
         and all(new[k] == old[k] for k in ("id", "image", "config_sha256"))
         and isinstance(new["started_at"], str) and new["started_at"]
         and new["started_at"] != old["started_at"], "SAME_CONTAINER_RESTART_REQUIRED")
    return True
