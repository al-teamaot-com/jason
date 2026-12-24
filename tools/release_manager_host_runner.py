#!/usr/bin/env python3
"""Host-side Jason Release Manager.

Build once, validate the exact image in an isolated pre-production container,
then promote the same image to production through the canonical production
deployment script. Release records are durable and evidence-gated.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import pwd
import secrets
import sqlite3
import os
import stat
import re
import shutil
import subprocess
import tempfile
import sys
import time
import urllib.request
from contextlib import contextmanager, closing
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Mapping
from uuid import UUID, uuid4

import release_manager_gate as gate
sys.path.insert(0, str(Path(__file__).resolve().parent))
import production_read_canary_gate as owner_read_canary
import worker_execution_enrollment as worker_enrollment
import openclaw_workboard_release_surface as workboard_surface

DEFAULT_REPO = Path("/home/al/.local/lib/jason/engineering-worker-source")
DEFAULT_STATE = Path("/var/lib/jason/openclaw/release-manager")
CCC_MATERIAL_REVIEW = Path("/var/lib/jason/ccc/material-review.json")
MOBILE_APPROVAL_POLICY = Path("/var/lib/jason/authority/mobile-release-approval-policy.json")
SOURCE_MOBILE_APPROVAL_POLICY = Path("config/mobile-release-approval-policy.json")
SOURCE_OPEN_BREAKER_RECOVERY_POLICY = Path("config/open-breaker-recovery-policy.json")
SOURCE_PRODUCTION_FREEZE_EXCEPTION = Path("config/production-deployment-freeze-exception.json")
PRODUCTION_FREEZE_MARKER = "production-deployment-freeze"
PRODUCTION_FREEZE_BACKUP = "production-deployment-freeze.pmv3-one-release-backup"
SHA = re.compile(r"^[0-9a-f]{40}$")
MUTATION_ENV_OVERRIDES = {
    "JASON_AUTOTASK_MUTATION_ENABLED": "false",
    "JASON_AUTOTASK_TICKET_UPDATE_MCP_PROFILE": "",
    "JASON_AUTOTASK_TICKET_CREATE_MCP_PROFILE": "",
    "JASON_AUTOTASK_INTERNAL_NOTE_MCP_PROFILE": "",
    "JASON_AOT_STAFF_INTERNAL_NOTE_PROFILE": "",
    "JASON_AOT_ADMIN_APPROVER_PROFILE": "",
    "JASON_AUTOTASK_CLIENT_NOTIFICATION_PROFILE": "",
    "JASON_AUTOTASK_PROCUREMENT_MCP_PROFILE": "",
    "JASON_DATTO_COMPONENT_EXECUTION_MCP_PROFILE": "",
    "JASON_DATTO_COMPONENT_EXECUTION_AUTONOMY_ENABLED": "false",
    "JASON_DATTO_LINUX_SHELL_WORKER_DEVICE_UID": "",
    "JASON_AUTONOMY_WORKER_ENABLED": "false",
    "JASON_AUTONOMY_SHADOW_ENABLED": "false",
    # Review maintenance is a separate child process; leaving it enabled
    # races isolated SQLite startup and can perform preprod background work.
    "JASON_PLAYBOOK_AUTONOMY_REVIEW_ENABLED": "false",
    "JASON_SUPPORT_REPAIR_AUTONOMY_ENABLED": "false",
    "JASON_UNIVERSAL_APPROVAL_MODE": "off",
    "JASON_UNIVERSAL_APPROVAL_WORKER_ENABLED": "false",
    # A test-only Teams card must never be issued from isolated preproduction.
    "JASON_OWNER_UAT_MODE": "off",
    "JASON_OWNER_UAT_WORKER_ENABLED": "false",
    "JASON_OWNER_UAT_SESSION_ID": "",
    # Isolated preproduction must not issue real owner Teams cards or read
    # live mobile release approvals even when production mode is enabled.
    "JASON_RELEASE_MOBILE_APPROVAL_MODE": "off",
    "JASON_RELEASE_MOBILE_APPROVAL_WORKER_ENABLED": "false",
}

CONTROLLER_SOURCE = Path(__file__).resolve()
CONTROL_STATE_SCHEMA_VERSION = "1.0"
USER_CONTROL_TIMERS = (
    "jason-release-manager.timer",
    "jason-self-heal-watchdog.timer",
)
SYSTEM_CONTROL_TIMERS = (
    "jason-delegation-maintenance.timer",
    "jason-openclaw-authority-health.timer",
    "jason-openclaw-authority-full-integrity.timer",
    "jason-production-drift-watchdog.timer",
)


class ReleaseManagerError(RuntimeError):
    pass


NATIVE_NORMAL_OWNER_PROOF = Path("/usr/local/lib/jason/owner_signed_release_v2.py")
NATIVE_NORMAL_OWNER_PROOF_SHA256 = "0836b50929540f335caff1871c0471f0e3afb6ceadf577e9e75149607dbaede8"


def _load_native_normal_owner_proof():
    """The installed controller must not resolve a production verifier from
    an operator checkout, an ambient PYTHONPATH, or a writable module cache.
    """
    from types import ModuleType
    path = NATIVE_NORMAL_OWNER_PROOF
    for parent in path.parents:
        info = parent.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
                or info.st_mode & 0o022):
            raise ReleaseManagerError("native normal Owner proof directory custody invalid")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
                or info.st_gid != 0 or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) not in (0o444, 0o644)
                or not 0 < info.st_size <= 1000000):
            raise ReleaseManagerError("native normal Owner proof file custody invalid")
        raw = os.read(fd, 1000001)
        if (len(raw) != info.st_size
                or hashlib.sha256(raw).hexdigest() != NATIVE_NORMAL_OWNER_PROOF_SHA256):
            raise ReleaseManagerError("native normal Owner proof source digest changed")
    finally:
        os.close(fd)
    module = ModuleType("jason_verified_native_owner_release_v2")
    module.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), module.__dict__)
    return module


def _normal_owner_proof(state_root: Path):
    if state_root.resolve() == DEFAULT_STATE.resolve() or CONTROLLER_SOURCE == Path(
            "/home/al/.local/lib/jason/release_manager_host_runner.py"):
        return _load_native_normal_owner_proof()
    # Nonproduction source fixtures use the reviewed source module. The
    # production state and installed manager never take this branch.
    root = Path(__file__).resolve().parents[1] / "implementation"
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from kernel import signed_owner_release_v2
    return signed_owner_release_v2


class ReleaseManagerBusy(ReleaseManagerError):
    pass


class CCCCheckerUpgradeRequired(ReleaseManagerError):
    """A valid pre-mutation CCC report requires a separately authorized upgrade.

    This is a scheduled-release deferral, never permission to advance without
    current checker certification. Explicit/manual promote still raises.
    """


class CCCMaterialReviewRequired(ReleaseManagerError):
    """Exact-revision owner material review has not yet been recorded.

    Only the scheduled timer may defer cleanly. Direct promotion fails closed,
    and the CCC report remains NOT_PROVEN until a separately recorded review.
    """


def acquire_production_transaction_lock(
    repo: Path,
    state_root: Path,
    record: dict[str, Any],
):
    policy = gate.load_json(repo / "config" / "release-manager-policy.json")
    schedule = policy.get("schedule") if isinstance(policy, dict) else {}
    schedule = schedule if isinstance(schedule, dict) else {}
    serialized = bool(schedule.get("serialized_promotion", False))
    maximum = int(schedule.get("max_concurrent_releases", 1) or 1)
    if not serialized or maximum != 1:
        raise ReleaseManagerError(
            "production transaction lock requires serialized_promotion=true and "
            "max_concurrent_releases=1"
        )

    state_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = state_root / "production-transaction.lock"
    handle = path.open("a+", encoding="utf-8")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        handle.seek(0)
        owner = handle.read().strip()[:500]
        handle.close()
        detail = f"; active transaction: {owner}" if owner else ""
        raise ReleaseManagerBusy(
            "another production release transaction is already active" + detail
        ) from exc

    metadata = {
        "release_id": str(record.get("release_id") or ""),
        "candidate_sha": str(
            (record.get("release_candidate") or {}).get("candidate_sha") or ""
        ),
        "pid": os.getpid(),
        "acquired_at": now(),
    }
    handle.seek(0)
    handle.truncate()
    handle.write(json.dumps(metadata, sort_keys=True) + "\n")
    handle.flush()
    os.fsync(handle.fileno())
    return handle


def release_production_transaction_lock(handle) -> None:
    try:
        handle.seek(0)
        handle.truncate()
        handle.flush()
        os.fsync(handle.fileno())
    finally:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()


QUICKBOOKS_READ_PROFILES = frozenset({
    "quickbooks-sandbox-read-v1",
    "quickbooks-production-read-v1",
})


def declared_quickbooks_read_profile(candidate_worktree: Path) -> str | None:
    """Bind profile selection to the reviewed, immutable release source."""
    path = candidate_worktree / "config" / "quickbooks-read-profile.json"
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(payload, dict)
            or set(payload) != {"schema_version", "read_profile"}
            or payload.get("schema_version") != "1.0"
            or payload.get("read_profile") not in QUICKBOOKS_READ_PROFILES):
        raise ReleaseManagerError("candidate QuickBooks read profile declaration invalid")
    return str(payload["read_profile"])


AUTOTASK_PROVIDER_READ_PROFILES = frozenset({
    "itglue-autotask-entra-procurement-billing-reconciliation-catalog-v10",
    "itglue-autotask-entra-comprehensive-entity-read-catalog-v11",
    "itglue-autotask-entra-dynamic-schema-read-catalog-v13",
})


def declared_autotask_read_profiles(candidate_worktree: Path) -> tuple[str, str] | None:
    """Bind BOTH new source profile and rollback baseline to immutable Git."""
    path = candidate_worktree / "config" / "autotask-entity-read-profile.json"
    if path.is_symlink():
        raise ReleaseManagerError("Autotask profile declaration cannot be a symlink")
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReleaseManagerError("Autotask read profile declaration unreadable") from exc
    if (not isinstance(payload, dict)
            or set(payload) != {"schema_version", "read_profile", "rollback_read_profile"}
            or payload.get("schema_version") != "1.0"
            or payload.get("read_profile") not in AUTOTASK_PROVIDER_READ_PROFILES
            or payload.get("rollback_read_profile") not in AUTOTASK_PROVIDER_READ_PROFILES):
        raise ReleaseManagerError("candidate Autotask read profile declaration invalid")
    return str(payload["read_profile"]), str(payload["rollback_read_profile"])


def declared_aot_staff_note_profile(candidate_worktree: Path) -> str:
    """Source-pin human note authority and its default-off rollback behavior."""
    path = candidate_worktree / "config" / "aot-staff-internal-note-profile.json"
    if path.is_symlink():
        raise ReleaseManagerError("staff-note activation declaration cannot be symlinked")
    if not path.exists():
        # Historical rollbacks have no declared staff-note authority.
        return ""
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ReleaseManagerError("staff-note activation declaration unreadable") from error
    if (not isinstance(obj, dict)
            or set(obj) != {"schema_version", "profile"}
            or obj.get("schema_version") != "1.0"
            or obj.get("profile") not in {"off", "internal-note-v1"}):
        raise ReleaseManagerError("staff-note activation declaration invalid")
    return "" if obj["profile"] == "off" else "internal-note-v1"


def declared_autotask_read_profile(candidate_worktree: Path) -> str | None:
    pair = declared_autotask_read_profiles(candidate_worktree)
    return pair[0] if pair is not None else None



def live_autotask_read_profile() -> str:
    """Prove both live services have the same supported activation profile."""
    profiles = set()
    for name in ("jason-runtime", "jason-mcp-pilot"):
        env = json.loads(output([
            "docker", "inspect", name, "--format", "{{json .Config.Env}}",
        ]))
        if not isinstance(env, list):
            raise ReleaseManagerError("live Autotask profile environment unavailable")
        matching = [
            item.split("=", 1)[1] for item in env
            if isinstance(item, str)
            and item.startswith("JASON_PROVIDER_READ_ACTIVATION_PROFILE=")
        ]
        if len(matching) != 1 or matching[0] not in AUTOTASK_PROVIDER_READ_PROFILES:
            raise ReleaseManagerError("live Autotask read activation profile missing or invalid")
        profiles.add(matching[0])
    if len(profiles) != 1:
        raise ReleaseManagerError("live Runtime/MCP Autotask read profiles disagree")
    return profiles.pop()


def live_quickbooks_read_profile() -> str:
    """Require matching, supported read profiles from live Runtime and MCP."""
    profiles = set()
    for name in ("jason-runtime", "jason-mcp-pilot"):
        env = json.loads(output([
            "docker", "inspect", name, "--format", "{{json .Config.Env}}",
        ]))
        if not isinstance(env, list):
            raise ReleaseManagerError("live QuickBooks profile environment unavailable")
        matches = [
            item.split("=", 1)[1]
            for item in env
            if isinstance(item, str)
            and item.startswith("JASON_QUICKBOOKS_READ_PROFILE=")
        ]
        if len(matches) != 1 or matches[0] not in QUICKBOOKS_READ_PROFILES:
            raise ReleaseManagerError("live QuickBooks read profile missing or invalid")
        profiles.add(matches[0])
    if len(profiles) != 1:
        raise ReleaseManagerError("live Runtime and MCP QuickBooks profiles disagree")
    return profiles.pop()


def autotask_rollback_environment(
    env: dict[str, str], *, prior_autotask_profile: str
) -> dict[str, str]:
    """Use the exact immutable candidate's reviewed rollback profile.

    The v11 candidate script rejects a v10 *candidate activation* override,
    even during rollback. Its rollback-current image selects v10 internally,
    and this function supplies only an independently verified expectation.
    """
    if prior_autotask_profile not in AUTOTASK_PROVIDER_READ_PROFILES:
        raise ReleaseManagerError("rollback Autotask profile is unsupported")
    result = env.copy()
    result.pop("JASON_PROVIDER_READ_ACTIVATION_PROFILE", None)
    result["JASON_PROVIDER_READ_ROLLBACK_PROFILE"] = prior_autotask_profile
    return result


def quickbooks_rollback_environment(
    env: dict[str, str], *, rollback_sha: str, prior_profile: str
) -> dict[str, str]:
    """Restore the old profile alongside the old images on rollback."""
    if prior_profile not in QUICKBOOKS_READ_PROFILES:
        raise ReleaseManagerError("rollback QuickBooks read profile is not supported")
    result = env.copy()
    result["JASON_RUNTIME_PRODUCTION_IMAGE"] = "jason-runtime:rollback-current"
    result["JASON_MCP_PRODUCTION_IMAGE"] = "jason-mcp:rollback-current"
    result["JASON_SOURCE_REVISION_OVERRIDE"] = rollback_sha
    result["JASON_QUICKBOOKS_READ_PROFILE"] = prior_profile
    return result


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def release_description(repo: Path, candidate_sha: str) -> str:
    try:
        value = run(["git", "show", "-s", "--format=%s", candidate_sha], cwd=repo)
    except Exception:
        value = "Jason production build " + candidate_sha[:12]
    value = " ".join(str(value or "").split()).strip()
    return (value or ("Jason production build " + candidate_sha[:12]))[:300]


def declared_one_transaction_freeze_exception(
    repo: Path, candidate_sha: str, *, expected_rollback_sha: str | None = None,
) -> dict[str, Any] | None:
    """Read the exact-candidate freeze exception declaration from Git.

    The declaration is incident-specific and short-lived. It does not itself
    grant authority; a signed Teams exact-release approval remains mandatory.
    """
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    try:
        raw = subprocess.check_output(
            ["git", "-C", str(repo), "show",
             candidate_sha + ":" + str(SOURCE_PRODUCTION_FREEZE_EXCEPTION)],
            stderr=subprocess.DEVNULL, timeout=15,
        )
    except subprocess.CalledProcessError:
        return None
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ReleaseManagerError("production freeze exception source is unavailable") from exc
    if len(raw) > 8192:
        raise ReleaseManagerError("production freeze exception declaration is too large")
    try:
        doc = json.loads(raw)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise ReleaseManagerError("production freeze exception declaration is invalid JSON") from exc
    required = {
        "schema_version", "status", "purpose", "required_recovery_profile_id",
        "rollback_sha", "expires_at", "standing_authority",
        "restore_freeze_after_transaction",
    }
    allowed_authority = {
        "signed_teams_release_approval_required",
        "authenticated_owner_release_required",
    }
    if (not isinstance(doc, dict)
            or len(set(doc) & allowed_authority) != 1
            or set(doc) != required | (set(doc) & allowed_authority)):
        raise ReleaseManagerError("production freeze exception declaration shape is invalid")
    purpose = str(doc.get("purpose") or "")
    profile = str(doc.get("required_recovery_profile_id") or "")
    rollback = exact_sha(str(doc.get("rollback_sha") or ""), "freeze exception rollback_sha")
    if (doc.get("schema_version") != "1.0" or doc.get("status") != "requested"
            or not purpose.startswith("ONE-TIME PRODUCTION FREEZE EXCEPTION")
            or not 80 <= len(purpose) <= 500
            or profile != "provider_identity_and_authority_recovery"
            or doc.get("standing_authority") is not False
            or doc.get("restore_freeze_after_transaction") is not True
            or (doc.get("signed_teams_release_approval_required") is not True
                and doc.get("authenticated_owner_release_required") is not True)):
        raise ReleaseManagerError("production freeze exception declaration exceeds reviewed authority")
    if expected_rollback_sha is not None and rollback != exact_sha(
        expected_rollback_sha, "expected rollback SHA"
    ):
        raise ReleaseManagerError("production freeze exception rollback does not match release")
    try:
        expires = datetime.fromisoformat(str(doc.get("expires_at") or "").replace("Z", "+00:00"))
    except (ValueError, TypeError) as exc:
        raise ReleaseManagerError("production freeze exception expiry is invalid") from exc
    now_dt = datetime.now(timezone.utc)
    if (expires.tzinfo is None or expires <= now_dt
            or (expires - now_dt).total_seconds() > 24 * 60 * 60):
        raise ReleaseManagerError("production freeze exception is expired or unreasonably long")
    result = dict(doc)
    result["rollback_sha"] = rollback
    result["declaration_sha256"] = "sha256:" + hashlib.sha256(raw).hexdigest()
    return result


def one_transaction_freeze_exception_context(
    repo: Path, state_root: Path, record: Mapping[str, Any],
    recovery_context: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Prove this exact signed Teams release may temporarily lift the freeze."""
    if str(record.get("state") or "") != "production_eligible":
        return None
    candidate = exact_sha(str((record.get("release_candidate") or {}).get("candidate_sha") or ""),
                          "candidate_sha")
    rollback = exact_sha(str(record.get("rollback_sha") or ""), "rollback_sha")
    try:
        declared = declared_one_transaction_freeze_exception(
            repo, candidate, expected_rollback_sha=rollback,
        )
    except ReleaseManagerError:
        return None
    if declared is None:
        return None
    recorded = record.get("one_transaction_freeze_exception")
    if not isinstance(recorded, Mapping) or dict(recorded) != declared:
        return None
    manifest = record.get("release_manifest") or {}
    if (not isinstance(manifest, Mapping)
            or manifest.get("one_transaction_freeze_exception") != declared):
        return None
    if recovery_context.get("profile_id") != declared["required_recovery_profile_id"]:
        return None
    if recovery_context.get("candidate_sha") != candidate or recovery_context.get("rollback_sha") != rollback:
        return None
    review = record.get("manual_scope_review") or {}
    if (not isinstance(review, Mapping) or review.get("candidate_sha") != candidate
            or review.get("baseline_sha") != rollback
            or not re.fullmatch(r"[0-9a-f]{64}", str(review.get("scope_sha256") or ""))):
        return None
    owner = record.get("owner_approval") or {}
    source = str(owner.get("source") or "")
    signed_source = (
        re.fullmatch(r"authenticated_mobile_teams_owner:relapproval-[0-9a-f]{32}", source)
        is not None and declared.get("signed_teams_release_approval_required") is True
    )
    mcp_source = (
        re.fullmatch(r"authenticated_signed_mcp_owner:owner-mcp-[0-9a-f]{32}", source)
        is not None and declared.get("authenticated_owner_release_required") is True
        and signed_mcp_owner_one_transaction_freeze_context(state_root, record)
        is not None
    )
    if (owner.get("approved") is not True or owner.get("candidate_sha") != candidate
            or not (signed_source or mcp_source)):
        return None
    return {
        "schema_version": "1.0",
        "release_id": str(record.get("release_id") or ""),
        "candidate_sha": candidate,
        "rollback_sha": rollback,
        "scope_sha256": str(review["scope_sha256"]),
        "recovery_profile_id": str(recovery_context["profile_id"]),
        "declaration_sha256": str(declared["declaration_sha256"]),
        "expires_at": str(declared["expires_at"]),
        "owner_approval_source": source,
        "standing_authority": False,
        "restore_freeze_after_transaction": True,
    }


def one_transaction_release_id_matches_candidate(release_id: str, candidate_sha: str) -> bool:
    """Accept normal and governed retry IDs, never arbitrary release names."""
    if not SHA.fullmatch(candidate_sha):
        return False
    return re.fullmatch(
        re.escape(record_id(candidate_sha)) + r"(?:-retry-[1-9][0-9]{0,2})?",
        str(release_id or ""),
    ) is not None


def current_initial_freeze_binding(
    state_root: Path, record: Mapping[str, Any],
) -> dict[str, str]:
    """Read current bounded normal-release freeze intent; NO approval or mutation.

    The signed card is reconstructed against this exact scope/freeze fingerprint
    by the independent owner-evidence consumer. An expired or changed freeze
    fails closed rather than authorizing an unrelated release.
    """
    marker = _freeze_marker_snapshot(state_root)
    try:
        policy = json.loads(marker["raw"].decode("utf-8"))
    except (ValueError, UnicodeDecodeError, TypeError) as exc:
        raise ReleaseManagerError("frozen-release marker is not valid JSON") from exc
    if (not isinstance(policy, dict) or policy.get("status") != "active"
            or policy.get("scope") != "manual-and-automatic-production-promotions"
            or "exact-SHA owner unfreeze decision" not in str(
                policy.get("remove_only_after") or "")):
        raise ReleaseManagerError("frozen-release marker policy is not eligible")
    candidate = exact_sha(str(
        (record.get("release_candidate") or {}).get("candidate_sha") or ""
    ), "candidate_sha")
    rollback = exact_sha(str(record.get("rollback_sha") or ""), "rollback_sha")
    scope = (record.get("manual_scope_review") or {}).get("scope_sha256")
    release_id = str(record.get("release_id") or "")
    if (record.get("state") != "production_eligible"
            or not one_transaction_release_id_matches_candidate(release_id, candidate)
            or not isinstance(scope, str)
            or re.fullmatch(r"[0-9a-f]{64}", scope) is None):
        raise ReleaseManagerError("frozen-release exact scope not reviewed")
    manifest = record.get("release_manifest")
    if not isinstance(manifest, Mapping):
        raise ReleaseManagerError("frozen-release manifest missing")
    manifest_hash = hashlib.sha256(json.dumps(
        manifest, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    if (manifest.get("candidate_sha") != candidate
            or manifest.get("rollback_sha") != rollback):
        raise ReleaseManagerError("frozen-release manifest identity changed")
    return {
        "schema_version": "1.0",
        "release_id": release_id, "candidate_sha": candidate,
        "rollback_sha": rollback, "manifest_sha256": manifest_hash,
        "scope_sha256": scope, "freeze_sha256": marker["sha256"],
    }


def _freeze_marker_snapshot(state_root: Path) -> dict[str, Any]:
    marker = state_root / PRODUCTION_FREEZE_MARKER
    info = marker.lstat()
    if (not stat.S_ISREG(info.st_mode) or marker.is_symlink()
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid() or info.st_gid != os.getegid()
            or not 1 <= info.st_size <= 4096):
        raise ReleaseManagerError("production deployment freeze marker metadata is unsafe")
    raw = marker.read_bytes()
    return {
        "raw": raw,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "mode": stat.S_IMODE(info.st_mode),
        "uid": info.st_uid,
        "gid": info.st_gid,
    }


def _freeze_receipt_path(
    state_root: Path, release_id: str, *, replacement_approval_id: str | None = None,
) -> Path:
    suffix = ""
    if replacement_approval_id is not None:
        if re.fullmatch(r"relapproval-[0-9a-f]{32}", replacement_approval_id) is None:
            raise ReleaseManagerError("replacement transaction approval identity invalid")
        suffix = "--" + replacement_approval_id
    return state_root / "owner-unfreeze-receipts" / (release_id + suffix + ".json")


def restore_stranded_one_transaction_freeze_under_lock(state_root: Path) -> None:
    """Restore or close a freeze left by a crashed one-release transaction."""
    marker = state_root / PRODUCTION_FREEZE_MARKER
    receipts = state_root / "owner-unfreeze-receipts"
    if not receipts.is_dir():
        return
    active: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(receipts.glob("release-*.json"), key=lambda item: item.stat().st_mtime, reverse=True)[:50]:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            continue
        if (doc.get("schema_version") == "2.0"
                and doc.get("authorization") in {
                    "signed_teams_one_transaction_unfreeze",
                    "explicit_owner_one_transaction_unfreeze",
                    "signed_teams_replacement_unfreeze",
                    "signed_teams_initial_unfreeze",
                    "signed_teams_initial_unfreeze_renewal",
                    "authenticated_signed_mcp_owner_one_transaction_unfreeze",
                }
                and doc.get("freeze_restored") is False
                and doc.get("status") in {"authorized_pending", "unfrozen_active"}):
            active.append((path, doc))
    if not active:
        return
    if _normal_owner_proof(state_root).read_retired_release_policy() is not None:
        # A historical receipt must never recreate a retired global hold.
        # Preserve its evidence and deny the inconsistent transaction.
        raise ReleaseManagerError("retired policy conflicts with unfinished legacy freeze transaction")
    if len(active) != 1:
        raise ReleaseManagerError("multiple unfinished production freeze exceptions require human review")
    receipt_path, receipt = active[0]
    backup = state_root / PRODUCTION_FREEZE_BACKUP
    info = backup.lstat()
    raw = backup.read_bytes()
    if (not stat.S_ISREG(info.st_mode) or backup.is_symlink()
            or stat.S_IMODE(info.st_mode) != int(receipt.get("freeze_mode_before") or 0)
            or info.st_uid != int(receipt.get("freeze_uid_before") or -1)
            or info.st_gid != int(receipt.get("freeze_gid_before") or -1)
            or hashlib.sha256(raw).hexdigest() != receipt.get("freeze_sha256_before")):
        raise ReleaseManagerError("production freeze crash-recovery backup does not match receipt")
    if marker.exists() or marker.is_symlink():
        restored = _freeze_marker_snapshot(state_root)
        if restored["sha256"] != receipt["freeze_sha256_before"]:
            raise ReleaseManagerError("active freeze exception receipt conflicts with restored marker")
    else:
        _atomic_private_bytes(marker, raw)
        os.chmod(marker, int(receipt["freeze_mode_before"]))
        restored = _freeze_marker_snapshot(state_root)
        if restored["sha256"] != receipt["freeze_sha256_before"]:
            raise ReleaseManagerError("production freeze crash recovery verification failed")
    receipt["freeze_restored"] = True
    receipt["freeze_sha256_after"] = restored["sha256"]
    receipt["status"] = "stranded_transaction_restored"
    receipt["completed_at"] = now()
    atomic_json(receipt_path, receipt)
    if receipt.get("authorization") in {
        "signed_teams_replacement_unfreeze", "signed_teams_initial_unfreeze",
    }:
        is_initial = receipt.get("authorization") == "signed_teams_initial_unfreeze"
        approval_id = str(receipt.get("approval_id") or "")
        if re.fullmatch(r"relapproval-[0-9a-f]{32}", approval_id) is None:
            raise ReleaseManagerError("replacement crash recovery approval identity invalid")
        source_path = (
            state_root / "owner-signed-unfreeze-receipts" / (
                str(receipt["release_id"]) + ".json")
            if is_initial else
            state_root / "owner-replacement-unfreeze-receipts" / (
                str(receipt["release_id"]) + "--" + approval_id + ".json")
        )
        raw_source = source_path.read_bytes()
        if ("sha256:" + hashlib.sha256(raw_source).hexdigest()
                != receipt.get("explicit_unfreeze_receipt_sha256")):
            raise ReleaseManagerError("replacement crash recovery source receipt changed")
        source = json.loads(raw_source)
        if source.get("status") != "authorized_pending":
            raise ReleaseManagerError("replacement crash recovery receipt already consumed")
        source["status"] = "consumed"
        source["completed_at"] = now()
        source["freeze_restored"] = True
        source["freeze_sha256_after"] = restored["sha256"]
        atomic_json(source_path, source)
    raise ReleaseManagerError(
        "restored production freeze left open by an interrupted one-release transaction; retry promotion"
    )


def begin_one_transaction_freeze_exception(
    state_root: Path, context: Mapping[str, Any],
) -> dict[str, Any]:
    snapshot = _freeze_marker_snapshot(state_root)
    is_replacement = context.get("authorization") == "signed_teams_replacement_unfreeze"
    is_initial = context.get("authorization") == "signed_teams_initial_unfreeze"
    is_initial_renewal = context.get("authorization") == "signed_teams_initial_unfreeze_renewal"
    is_mcp = context.get("authorization") == "authenticated_signed_mcp_owner_one_transaction_unfreeze"
    if (context.get("authorization") == "explicit_owner_one_transaction_unfreeze"
            or is_replacement or is_initial or is_initial_renewal or is_mcp):
        # Revalidate the precise preauthorized receipt while the native
        # production transaction lock is held; do not permit a changed source
        # or freeze marker between context construction and marker removal.
        if is_mcp:
            proof = state_root / "owner-approval-requests-processed" / (
                str(context["release_id"]) + ".json"
            )
        elif is_replacement:
            replacement_id = str(context.get("replacement_approval_id") or "")
            if re.fullmatch(r"relapproval-[0-9a-f]{32}", replacement_id) is None:
                raise ReleaseManagerError("replacement approval identity invalid")
            proof = state_root / "owner-replacement-unfreeze-receipts" / (
                str(context["release_id"]) + "--" + replacement_id + ".json")
        elif is_initial:
            proof = state_root / "owner-signed-unfreeze-receipts" / (
                str(context["release_id"]) + ".json")
        elif is_initial_renewal:
            renewal_id = str(context.get("renewal_approval_id") or "")
            if re.fullmatch(r"relapproval-[0-9a-f]{32}", renewal_id) is None:
                raise ReleaseManagerError("signed initial renewal approval identity invalid")
            proof = state_root / "owner-signed-initial-unfreeze-renewals" / (
                str(context["release_id"]) + "--" + renewal_id + ".json")
        else:
            proof = state_root / "owner-explicit-unfreeze-receipts" / (
                str(context["release_id"]) + ".json")
        info = proof.lstat()
        raw = proof.read_bytes()
        if (proof.is_symlink() or not stat.S_ISREG(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.geteuid() or info.st_gid != os.getegid()
                or len(raw) > 8192
                or "sha256:" + hashlib.sha256(raw).hexdigest()
                    != context.get("explicit_unfreeze_receipt_sha256")):
            raise ReleaseManagerError("explicit Owner unfreeze receipt changed before transaction")
        source = json.loads(raw)
        if is_mcp:
            latest_record = load_record(state_root, str(context["release_id"]))
            fresh = signed_mcp_owner_one_transaction_freeze_context(
                state_root, latest_record,
            )
            if (fresh is None or fresh != dict(context)
                    or source.get("source") != "authenticated_jason_mcp_owner:"
                       + str(context.get("authenticated_owner_approval_id"))
                    or source.get("signed_owner_proof", {}).get("payload", {})
                       .get("freeze_sha256") != snapshot["sha256"]):
                raise ReleaseManagerError("signed MCP Owner unfreeze changed before transaction")
        elif (source.get("status") != "authorized_pending"
                or source.get("freeze_sha256_before") != snapshot["sha256"]
                or source.get("candidate_sha") != context.get("candidate_sha")
                or source.get("rollback_sha") != context.get("rollback_sha")
                or source.get("scope_sha256") != context.get("scope_sha256")):
            raise ReleaseManagerError("explicit Owner unfreeze authorization mismatch")
        if is_replacement or is_initial or is_initial_renewal:
            try:
                expires = datetime.fromisoformat(str(source.get("expires_at")))
            except (ValueError, TypeError) as exc:
                raise ReleaseManagerError("replacement approval has no valid expiry") from exc
            expected_id = (
                replacement_id if is_replacement else
                renewal_id if is_initial_renewal else
                str(context["owner_approval_source"]).split(":", 1)[-1]
            )
            expected_kind = ("signed_teams_replacement_unfreeze" if is_replacement
                             else "signed_teams_initial_unfreeze_renewal"
                             if is_initial_renewal else "signed_teams_initial_unfreeze")
            if (source.get("authorization") != expected_kind
                    or source.get("approval_id") != expected_id
                    or expires.tzinfo is None
                    or datetime.now(timezone.utc) >= expires):
                raise ReleaseManagerError("replacement signed Owner decision invalid or expired")
    marker = state_root / PRODUCTION_FREEZE_MARKER
    backup = state_root / PRODUCTION_FREEZE_BACKUP
    if backup.exists() or backup.is_symlink():
        info = backup.lstat()
        raw = backup.read_bytes()
        if (not stat.S_ISREG(info.st_mode) or backup.is_symlink()
                or stat.S_IMODE(info.st_mode) != snapshot["mode"]
                or info.st_uid != snapshot["uid"] or info.st_gid != snapshot["gid"]
                or raw != snapshot["raw"]):
            raise ReleaseManagerError("production freeze backup differs from active marker")
    else:
        _atomic_private_bytes(backup, snapshot["raw"])
        os.chmod(backup, snapshot["mode"])
    receipt_path = _freeze_receipt_path(
        state_root, str(context["release_id"]),
        replacement_approval_id=(str(context["replacement_approval_id"])
                                 if is_replacement else
                                 str(context["renewal_approval_id"])
                                 if is_initial_renewal else None),
    )
    if receipt_path.exists() or receipt_path.is_symlink():
        raise ReleaseManagerError("one-release freeze exception receipt already exists")
    approval_id = (str(context["replacement_approval_id"]) if is_replacement else
                   str(context["renewal_approval_id"]) if is_initial_renewal else
                   str(context["owner_approval_source"]).split(":", 1)[-1])
    authorization = str(context.get("authorization") or "signed_teams_one_transaction_unfreeze")
    if authorization not in {"signed_teams_one_transaction_unfreeze",
                             "explicit_owner_one_transaction_unfreeze",
                             "signed_teams_replacement_unfreeze",
                             "signed_teams_initial_unfreeze",
                             "signed_teams_initial_unfreeze_renewal",
                             "authenticated_signed_mcp_owner_one_transaction_unfreeze"}:
        raise ReleaseManagerError("unsupported one-transaction freeze authorization")
    receipt = {
        "schema_version": "2.0",
        "authorization": authorization,
        **({"explicit_unfreeze_receipt_sha256": context["explicit_unfreeze_receipt_sha256"]}
           if authorization in {"explicit_owner_one_transaction_unfreeze",
                                "signed_teams_replacement_unfreeze",
                                "signed_teams_initial_unfreeze",
                                "signed_teams_initial_unfreeze_renewal",
                                "authenticated_signed_mcp_owner_one_transaction_unfreeze"} else {}),
        "approval_id": approval_id,
        "release_id": str(context["release_id"]),
        "candidate_sha": str(context["candidate_sha"]),
        "rollback_sha": str(context["rollback_sha"]),
        "scope_sha256": str(context["scope_sha256"]),
        "recovery_profile_id": str(context["recovery_profile_id"]),
        "declaration_sha256": str(context["declaration_sha256"]),
        "standing_authority": False,
        "additional_provider_or_endpoint_authority": False,
        "freeze_sha256_before": snapshot["sha256"],
        "freeze_mode_before": snapshot["mode"],
        "freeze_uid_before": snapshot["uid"],
        "freeze_gid_before": snapshot["gid"],
        "freeze_restored": False,
        "status": "authorized_pending",
        "authorized_at": now(),
    }
    atomic_json(receipt_path, receipt)
    marker.unlink()
    try:
        receipt["status"] = "unfrozen_active"
        receipt["unfrozen_at"] = now()
        atomic_json(receipt_path, receipt)
    except BaseException:
        _atomic_private_bytes(marker, snapshot["raw"])
        os.chmod(marker, snapshot["mode"])
        receipt["freeze_restored"] = True
        receipt["status"] = "begin_failed_freeze_restored"
        receipt["completed_at"] = now()
        atomic_json(receipt_path, receipt)
        raise
    return {"receipt_path": receipt_path, "receipt": receipt, "raw": snapshot["raw"]}



def begin_postacceptance_rollback_freeze_exception(
    state_root: Path,
    receipt_path: Path,
) -> dict[str, Any]:
    """Open one exact rollback transaction using an already-bound rollback receipt."""
    snapshot = _freeze_marker_snapshot(state_root)
    backup = state_root / PRODUCTION_FREEZE_BACKUP
    if not backup.is_file() or backup.is_symlink():
        raise ReleaseManagerError("post-acceptance rollback requires the original freeze backup")
    backup_info = backup.lstat()
    backup_raw = backup.read_bytes()
    if (
        not stat.S_ISREG(backup_info.st_mode)
        or stat.S_IMODE(backup_info.st_mode) != snapshot["mode"]
        or backup_info.st_uid != snapshot["uid"]
        or backup_info.st_gid != snapshot["gid"]
        or backup_raw != snapshot["raw"]
    ):
        raise ReleaseManagerError("post-acceptance rollback freeze backup differs from active marker")
    if not receipt_path.is_file() or receipt_path.is_symlink():
        raise ReleaseManagerError("post-acceptance rollback authorization receipt is unavailable")
    info = receipt_path.lstat()
    raw = receipt_path.read_bytes()
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_uid != os.geteuid()
        or info.st_gid != os.getegid()
        or len(raw) > 8192
    ):
        raise ReleaseManagerError("post-acceptance rollback receipt metadata is unsafe")
    receipt = json.loads(raw)
    if (
        receipt.get("schema_version") != "1.0"
        or receipt.get("authorization")
            != "explicit_exact_sha_owner_postacceptance_rollback"
        or receipt.get("status") != "authorized_pending"
        or receipt.get("standing_authority") is not False
        or receipt.get("freeze_sha256_before") != snapshot["sha256"]
    ):
        raise ReleaseManagerError("post-acceptance rollback authorization changed before transaction")
    receipt.update({
        "freeze_mode_before": snapshot["mode"],
        "freeze_uid_before": snapshot["uid"],
        "freeze_gid_before": snapshot["gid"],
        "freeze_restored": False,
        "status": "unfrozen_active",
        "unfrozen_at": now(),
    })
    atomic_json(receipt_path, receipt)
    marker = state_root / PRODUCTION_FREEZE_MARKER
    marker.unlink()
    return {"receipt_path": receipt_path, "receipt": receipt, "raw": snapshot["raw"]}


def restored_failed_freeze_receipt_allows_reissue(
    state_root: Path, record: Mapping[str, Any], candidate_sha: str,
) -> bool:
    """Recognize a prior failed one-release transaction after record reconstruction.

    This grants no production authority. It only permits creation of a fresh
    retry release identity, which must independently pass preproduction, scope
    review, signed Teams approval, CCC, deployment and rollback gates.
    """
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    release_id = record_id(candidate_sha)
    receipt_path = _freeze_receipt_path(state_root, release_id)
    try:
        info = receipt_path.lstat()
        raw = receipt_path.read_bytes()
        doc = json.loads(raw)
        marker = _freeze_marker_snapshot(state_root)
    except (OSError, ValueError, TypeError, json.JSONDecodeError, ReleaseManagerError):
        return False
    if (receipt_path.is_symlink()
            or not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != state_root.stat().st_uid
            or info.st_gid != state_root.stat().st_gid
            or info.st_size > 8192
            or not isinstance(doc, Mapping)):
        return False
    scope = record.get("manual_scope_review") or {}
    declaration = record.get("one_transaction_freeze_exception") or {}
    release_state_after = str(doc.get("release_state_after") or "")
    pre_mutation_recovered = False
    if (
        release_state_after == "production_eligible"
        and record.get("state") == "production_eligible"
        and (record.get("owner_approval") or {}).get("approved") is True
        and (record.get("owner_approval") or {}).get("candidate_sha") == candidate_sha
        and not record.get("production")
        and not record.get("failure")
    ):
        try:
            runtime = live_runtime_unchecked_health()
            mcp = live_mcp()
            host_revision = Path("/opt/jason/current").resolve().name.casefold()
            alignment = (record.get("precreate_open_breaker_recovery") or {}).get("alignment") or {}
            rollback = exact_sha(str(record.get("rollback_sha") or ""), "rollback_sha")
            pre_mutation_recovered = bool(
                runtime["revision"] == rollback
                and mcp["revision"] == rollback
                and host_revision == rollback
                and runtime["image_id"] == alignment.get("runtime_image_id")
                and mcp["image_id"] == alignment.get("mcp_image_id")
            )
        except (OSError, ValueError, TypeError, KeyError, ReleaseManagerError):
            pre_mutation_recovered = False
    return bool(
        doc.get("schema_version") == "2.0"
        and doc.get("authorization") == "signed_teams_one_transaction_unfreeze"
        and doc.get("release_id") == release_id
        and doc.get("candidate_sha") == candidate_sha
        and doc.get("rollback_sha") == record.get("rollback_sha")
        and doc.get("scope_sha256") == scope.get("scope_sha256")
        and doc.get("declaration_sha256") == declaration.get("declaration_sha256")
        and doc.get("freeze_restored") is True
        and doc.get("status") == "deployment_returned"
        and (
            release_state_after in {"failed", "rolled_back"}
            or pre_mutation_recovered
        )
        and doc.get("standing_authority") is False
        and doc.get("additional_provider_or_endpoint_authority") is False
        and doc.get("freeze_sha256_before") == doc.get("freeze_sha256_after")
        and doc.get("freeze_sha256_after") == marker.get("sha256")
    )


def restore_one_transaction_freeze_exception(
    state_root: Path, opened: Mapping[str, Any], *, release_state: str,
) -> None:
    marker = state_root / PRODUCTION_FREEZE_MARKER
    receipt_path = Path(opened["receipt_path"])
    receipt = dict(opened["receipt"])
    raw = bytes(opened["raw"])
    if marker.exists() or marker.is_symlink():
        raise ReleaseManagerError("production freeze marker unexpectedly reappeared during transaction")
    _atomic_private_bytes(marker, raw)
    os.chmod(marker, int(receipt["freeze_mode_before"]))
    restored = _freeze_marker_snapshot(state_root)
    if restored["sha256"] != receipt["freeze_sha256_before"]:
        raise ReleaseManagerError("production freeze restoration verification failed")
    receipt["freeze_restored"] = True
    receipt["freeze_sha256_after"] = restored["sha256"]
    receipt["release_state_after"] = str(release_state or "unknown")
    receipt["status"] = "deployment_returned"
    receipt["completed_at"] = now()
    atomic_json(receipt_path, receipt)
    if receipt.get("authorization") == "authenticated_signed_mcp_owner_one_transaction_unfreeze":
        # Signed request evidence is immutable, unlike the legacy local
        # unfreeze receipt: do not relabel or rewrite its signature envelope.
        signed_path = state_root / "owner-approval-requests-processed" / (
            str(receipt["release_id"]) + ".json"
        )
        signed_raw = signed_path.read_bytes()
        if ("sha256:" + hashlib.sha256(signed_raw).hexdigest()
                != receipt.get("explicit_unfreeze_receipt_sha256")):
            raise ReleaseManagerError("authenticated MCP Owner proof changed after freeze restore")
    if receipt.get("authorization") in {
        "explicit_owner_one_transaction_unfreeze", "signed_teams_replacement_unfreeze",
        "signed_teams_initial_unfreeze",
        "signed_teams_initial_unfreeze_renewal",
    }:
        if receipt.get("authorization") == "signed_teams_replacement_unfreeze":
            source_receipt = state_root / "owner-replacement-unfreeze-receipts" / (
                str(receipt["release_id"]) + "--" + str(receipt["approval_id"]) + ".json")
        elif receipt.get("authorization") == "signed_teams_initial_unfreeze":
            source_receipt = state_root / "owner-signed-unfreeze-receipts" / (
                str(receipt["release_id"]) + ".json")
        elif receipt.get("authorization") == "signed_teams_initial_unfreeze_renewal":
            source_receipt = state_root / "owner-signed-initial-unfreeze-renewals" / (
                str(receipt["release_id"]) + "--" + str(receipt["approval_id"]) + ".json")
        else:
            source_receipt = state_root / "owner-explicit-unfreeze-receipts" / (
                str(receipt["release_id"]) + ".json")
        raw_source = source_receipt.read_bytes()
        if ("sha256:" + hashlib.sha256(raw_source).hexdigest()
                != receipt.get("explicit_unfreeze_receipt_sha256")):
            raise ReleaseManagerError("explicit Owner unfreeze receipt drift after freeze restoration")
        original = json.loads(raw_source)
        if original.get("status") != "authorized_pending":
            raise ReleaseManagerError("explicit Owner unfreeze receipt was already consumed")
        original["status"] = "consumed"
        original["completed_at"] = now()
        original["freeze_restored"] = True
        original["freeze_sha256_after"] = restored["sha256"]
        atomic_json(source_receipt, original)


def write_owner_notification_event(
    state_root: Path,
    record: dict[str, Any],
    event_type: str,
    *,
    owner_action: str = "",
    result_status: str = "",
    result_summary: str = "",
    completion_percent: int | None = None,
    rollback_verified: bool | None = None,
) -> None:
    allowed = {
        "production_queue_entered",
        "production_owner_action_required",
        "production_queue_completed",
        "production_push_started",
        "production_push_result",
    }
    if event_type not in allowed:
        raise ReleaseManagerError("unsupported owner notification event")
    release_id = str(record.get("release_id") or "").strip()
    candidate = record.get("release_candidate") or {}
    candidate_sha = str(candidate.get("candidate_sha") or record.get("development", {}).get("source_sha") or "").strip()
    if not release_id or len(candidate_sha) != 40:
        return
    root = state_root / "owner-notification-events"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root / f"{release_id}-{event_type}.json"
    if path.exists():
        return
    payload = {
        "schema_version": "1.0",
        "event_type": event_type,
        "release_id": release_id,
        "candidate_sha": candidate_sha,
        "description": str(record.get("description") or "")[:300],
        "change_class": str(record.get("change_class") or ""),
        "owner_action": str(owner_action or "")[:400],
        "result_status": str(result_status or "")[:80],
        "result_summary": str(result_summary or "")[:500],
        "completion_percent": completion_percent,
        "rollback_verified": rollback_verified,
        "created_at": now(),
    }
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")
    temp.chmod(0o600)
    temp.replace(path)


def production_window_open(at: datetime | None = None) -> bool:
    """Return whether unattended production promotion is currently permitted.

    The owner-approved production window is continuous 24x7. This function
    remains as the scheduler gate so future policy changes stay centralized.
    """
    observed = at or datetime.now(timezone.utc)
    if observed.tzinfo is None:
        raise ValueError("production window evaluation requires timezone-aware time")
    return True


def run(args: list[str], *, cwd: Path | None = None,
        env: dict[str, str] | None = None, timeout: int | None = None) -> str:
    completed = subprocess.run(
        args,
        cwd=cwd,
        env=env,
        timeout=timeout,
        check=True,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    return completed.stdout.strip()


def output(args: list[str], *, cwd: Path | None = None) -> str:
    return subprocess.check_output(args, cwd=cwd, text=True).strip()


def exact_sha(value: str, field: str) -> str:
    value = str(value or "").strip().casefold()
    if not SHA.fullmatch(value):
        raise ReleaseManagerError(f"{field} must be an exact 40-character git SHA")
    return value


def atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(temp, 0o600)
    os.replace(temp, path)


def record_id(candidate_sha: str) -> str:
    return "release-" + candidate_sha[:16]


def record_path(state_root: Path, release_id: str) -> Path:
    return state_root / "records" / f"{release_id}.json"


def load_record(state_root: Path, release_id: str) -> dict[str, Any]:
    path = record_path(state_root, release_id)
    if not path.exists():
        raise ReleaseManagerError(f"release record not found: {release_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def save_record(state_root: Path, record: dict[str, Any]) -> None:
    record["updated_at"] = now()
    atomic_json(record_path(state_root, str(record["release_id"])), record)


def file_digest(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _validated_mobile_release_policy(path: Path, *, source_v2_required: bool = False) -> dict[str, Any]:
    """Validate the exact owner release policy without granting authority."""
    p = Path(path)
    try:
        info = p.lstat()
    except OSError as exc:
        raise ReleaseManagerError("mobile release approval policy is unavailable") from exc
    if p.is_symlink() or not stat.S_ISREG(info.st_mode):
        raise ReleaseManagerError("mobile release approval policy must be a regular non-symlink file")
    if p == MOBILE_APPROVAL_POLICY and (stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid not in {0, os.geteuid()}):
        raise ReleaseManagerError("live mobile release approval policy ownership or mode is unsafe")
    raw = p.read_bytes()
    if len(raw) > 8192:
        raise ReleaseManagerError("mobile release approval policy is too large")
    try:
        doc = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ReleaseManagerError("mobile release approval policy JSON is invalid") from exc
    shared = {"schema_version", "organization_id", "policy_mode", "owner_identity_ids",
              "allowed_risk_profiles", "ttl_seconds", "capability"}
    version = doc.get("schema_version") if isinstance(doc, dict) else None
    if version == "1.0":
        expected = shared
        mode = "owner_only_pilot"
    elif version in {"2.0", "3.0", "3.1"}:
        expected = shared | {"high_impact_review"}
        mode = "owner_reviewed"
    elif version == "3.2":
        expected = shared | {"high_impact_review", "teams_owner_binding"}
        mode = "owner_reviewed"
    elif version in {"4.0", "4.1"}:
        expected = shared | {
            "high_impact_review", "admin_approver_binding",
            "regular_requester_binding",
        }
        mode = "admin_approver_separated"
    else:
        raise ReleaseManagerError("mobile release approval policy version is unsupported")
    if source_v2_required and version not in {"2.0", "3.0", "3.1", "3.2", "4.0", "4.1"}:
        raise ReleaseManagerError("candidate source must declare an owner-reviewed release policy")
    risks = doc.get("allowed_risk_profiles")
    ttl = doc.get("ttl_seconds")
    if (set(doc) != expected or doc.get("organization_id") != "aot"
            or doc.get("policy_mode") != mode
            or doc.get("owner_identity_ids") != ["person-al"]
            or doc.get("capability") != "release.production.approve"
            or not isinstance(risks, list) or len(risks) != len(set(risks))
            or type(ttl) is not int):
        raise ReleaseManagerError("mobile release approval policy identity or schema is invalid")
    if version == "1.0":
        if set(risks) != {"normal"} or not 300 <= ttl <= 1800:
            raise ReleaseManagerError("V1 release approval policy must remain normal-risk only")
    else:
        exact_risks = (
            {"normal", "production_control_core"} if version in {"2.0", "3.1", "3.2", "4.0", "4.1"}
            else {"normal", "production_control_core", "production_repair"}
        )
        if (set(risks) != exact_risks
                or not 300 <= ttl <= 900
                or doc.get("high_impact_review") != {
                    "owner_exact_sha_required": True,
                    **({"authenticated_entra_owner_decision_required": True}
                       if version == "3.1" else
                       {"authenticated_entra_owner_decision_required": True,
                        "signed_teams_owner_allowed": True} if version == "3.2"
                       else {"signed_teams_identity_required": True}),
                    **({"independent_native_release_health_required": True}
                       if version in {"3.1", "3.2"}
                       else {"independent_ccc_required": True}),
                    "protected_release_gates_unchanged": True,
                }):
            raise ReleaseManagerError("reviewed high-impact release policy is invalid")
    if version in {"3.2", "4.0", "4.1"}:
        def exact_enrolled_user(field):
            role = doc.get(field)
            if not isinstance(role, dict) or set(role) != {
                "microsoft_tenant_id", "microsoft_object_id"
            }:
                raise ReleaseManagerError("versioned administrative role binding invalid")
            values = (role["microsoft_tenant_id"], role["microsoft_object_id"])
            if not all(
                isinstance(value, str)
                and re.fullmatch(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}", value)
                and str(UUID(value)) == value
                for value in values
            ):
                raise ReleaseManagerError("versioned administrative role identity invalid")
            return values
        if version == "3.2":
            exact_enrolled_user("teams_owner_binding")
        else:
            admin = exact_enrolled_user("admin_approver_binding")
            regular = exact_enrolled_user("regular_requester_binding")
            if admin[0] != regular[0] or admin[1] == regular[1]:
                raise ReleaseManagerError("administrative approver cannot be normal requester")
    return {
        "schema_version": version, "mode": mode, "risks": sorted(risks),
        "ttl_seconds": ttl, "raw": raw,
        "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
    }


def declared_mobile_release_approval_policy(candidate_tree: Path) -> dict[str, Any]:
    return _validated_mobile_release_policy(
        Path(candidate_tree) / SOURCE_MOBILE_APPROVAL_POLICY, source_v2_required=True
    )


def _atomic_private_bytes(path: Path, raw: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=".release-approval-policy-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass


def stage_mobile_release_approval_policy(
    candidate_tree: Path, state_root: Path, record: dict[str, Any]
) -> dict[str, Any]:
    """Atomically stage exact source policy with a durable rollback copy."""
    candidate = declared_mobile_release_approval_policy(candidate_tree)
    prior = _validated_mobile_release_policy(MOBILE_APPROVAL_POLICY)
    transition_root = Path(state_root) / "mobile-release-policy-transitions"
    transition_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    backup = transition_root / (str(record["release_id"]) + ".prior-policy.json")
    if backup.exists():
        existing = _validated_mobile_release_policy(backup)
        if prior["digest"] not in {existing["digest"], candidate["digest"]}:
            raise ReleaseManagerError("existing release approval policy backup conflicts with live baseline")
        baseline = existing
    else:
        fd = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(prior["raw"])
            handle.flush()
            os.fsync(handle.fileno())
        baseline = prior
    record["mobile_release_policy_transition"] = {
        "schema_version": "1.0", "status": "prepared",
        "prior_digest": baseline["digest"], "prior_mode": baseline["mode"],
        "prior_schema_version": baseline["schema_version"],
        "candidate_digest": candidate["digest"], "candidate_mode": candidate["mode"],
        "candidate_schema_version": candidate["schema_version"],
        "backup_path": str(backup), "prepared_at": now(),
    }
    if prior["digest"] == candidate["digest"]:
        record["mobile_release_policy_transition"]["status"] = "staged_recovered"
        record["mobile_release_policy_transition"]["staged_at"] = now()
        save_record(state_root, record)
        return dict(record["mobile_release_policy_transition"])
    save_record(state_root, record)
    try:
        _atomic_private_bytes(MOBILE_APPROVAL_POLICY, candidate["raw"])
        applied = _validated_mobile_release_policy(MOBILE_APPROVAL_POLICY)
        if applied["digest"] != candidate["digest"] or applied["mode"] != candidate["mode"]:
            raise ReleaseManagerError("staged release approval policy does not match exact source")
    except Exception:
        _atomic_private_bytes(MOBILE_APPROVAL_POLICY, prior["raw"])
        record["mobile_release_policy_transition"]["status"] = "stage_failed_restored"
        save_record(state_root, record)
        raise
    record["mobile_release_policy_transition"]["status"] = "staged"
    record["mobile_release_policy_transition"]["staged_at"] = now()
    save_record(state_root, record)
    return dict(record["mobile_release_policy_transition"])


def restore_mobile_release_approval_policy(
    state_root: Path, record: dict[str, Any]
) -> dict[str, Any]:
    transition = record.get("mobile_release_policy_transition")
    if not isinstance(transition, dict):
        return {"status": "not_staged"}
    expected = Path(state_root) / "mobile-release-policy-transitions" / (
        str(record["release_id"]) + ".prior-policy.json"
    )
    if transition.get("backup_path") != str(expected) or not expected.is_file() or expected.is_symlink():
        raise ReleaseManagerError("release approval policy rollback backup is unavailable")
    prior = _validated_mobile_release_policy(expected)
    if prior["digest"] != transition.get("prior_digest") or prior["mode"] != transition.get("prior_mode"):
        raise ReleaseManagerError("release approval policy rollback backup identity changed")
    _atomic_private_bytes(MOBILE_APPROVAL_POLICY, prior["raw"])
    restored = _validated_mobile_release_policy(MOBILE_APPROVAL_POLICY)
    if restored["digest"] != prior["digest"] or restored["mode"] != prior["mode"]:
        raise ReleaseManagerError("release approval policy rollback verification failed")
    transition["status"] = "restored"
    transition["restored_at"] = now()
    save_record(state_root, record)
    return {"status": "restored", "digest": restored["digest"], "mode": restored["mode"]}


def verify_live_mobile_release_approval_activation(
    candidate_tree: Path, runtime: dict[str, Any]
) -> dict[str, Any]:
    declared = declared_mobile_release_approval_policy(candidate_tree)
    live_policy = _validated_mobile_release_policy(MOBILE_APPROVAL_POLICY)
    live_mode = live_release_mobile_approval_mode(runtime)
    if live_policy["digest"] != declared["digest"]:
        raise ReleaseManagerError("live release approval policy differs from exact candidate")
    if live_mode != declared["mode"]:
        raise ReleaseManagerError("live release approval runtime mode differs from exact candidate")
    return {
        "policy_digest": live_policy["digest"],
        "policy_schema_version": live_policy["schema_version"],
        "runtime_mode": live_mode,
        "allowed_risk_profiles": live_policy["risks"],
        "verified_at": now(),
    }


def control_state_path(state_root: Path) -> Path:
    return state_root / "production-control-state.json"


def _read_protected_snapshot(state_root: Path, filename: str) -> dict[str, Any]:
    """Read a fresh root-published snapshot; never trust stale breaker state."""
    snapshot = state_root / "protected-readback" / filename
    if not snapshot.is_file():
        raise ReleaseManagerError("protected release-state snapshot unavailable: " + filename)
    metadata = snapshot.stat()
    if time.time() - metadata.st_mtime > 90 or metadata.st_mtime > time.time() + 10:
        raise ReleaseManagerError("protected release-state snapshot stale: " + filename)
    payload = json.loads(snapshot.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema_version") != CONTROL_STATE_SCHEMA_VERSION:
        raise ReleaseManagerError("invalid protected release-state snapshot: " + filename)
    return payload


def load_control_state(state_root: Path) -> dict[str, Any]:
    path = control_state_path(state_root)
    if not path.exists():
        return {
            "schema_version": CONTROL_STATE_SCHEMA_VERSION,
            "circuit_breaker": {"state": "closed", "updated_at": now()},
            "last_known_good": None,
        }
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except PermissionError:
        payload = _read_protected_snapshot(state_root, "production-control-state.json")
    if str(payload.get("schema_version") or "") != CONTROL_STATE_SCHEMA_VERSION:
        raise ReleaseManagerError("production control-state schema is unsupported")
    return payload


def save_control_state(state_root: Path, payload: dict[str, Any]) -> None:
    path = control_state_path(state_root)
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
            raise ReleaseManagerError("protected production control state requires governed root write; refusing operator-owned replacement")
    payload["schema_version"] = CONTROL_STATE_SCHEMA_VERSION
    payload["updated_at"] = now()
    atomic_json(path, payload)


def unit_active(unit: str, *, user: bool) -> bool:
    args = ["systemctl"]
    env = None
    if user:
        args.append("--user")
        env = user_systemd_env()
    args.extend(["is-active", unit])
    completed = subprocess.run(
        args,
        env=env,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    return completed.returncode == 0 and completed.stdout.strip() == "active"


# PMv4 Stage E replacement admission is a read-only, root-trusted contract.
# A missing cutover marker retains the current PMv3 behavior. Once any
# marker exists, invalid proof must DENY rather than reinstall PMv3.
PMV4_E_ACCEPTED_MARKER = Path(
    "/etc/jason-owner-release/pmv4-e/replacement-retirement-accepted.json"
)
PMV4_E_UNIT_GUARD = Path(
    "/usr/local/lib/jason/pmv4-e-bootstrap/native/tools/pmv4_e_unit_admission.py"
)
PMV4_E_USER_TIMERS = (
    "jason-pmv4-release-approval.timer",
    "jason-pmv4-component-release.timer",
    "jason-self-heal-watchdog.timer",
)
PMV4_E_ROOT_TRIGGERS = (
    "jason-pmv4-component-transition.timer",
    "jason-pmv4-component-readback.timer",
    "jason-pmv4-component-reconcile.path",
)
PMV4_E_RETIRED_USER = (
    "jason-release-manager.timer",
    "jason-release-approval-only.timer",
    "jason-support-repair-worker.timer",
)
PMV4_E_RETIRED_ROOT = (
    "jason-release-control-transition.timer",
    "jason-release-control-readback.timer",
    "jason-release-host-reconcile.path",
)


def pmv4_e_scheduling_mode() -> str:
    try:
        PMV4_E_ACCEPTED_MARKER.lstat()
    except FileNotFoundError:
        return "legacy"
    except OSError as exc:
        raise ReleaseManagerError("PMv4 E acceptance marker unreadable") from exc
    # Only an independently installed root-owned entrypoint may attest.
    try:
        trusted = PMV4_E_UNIT_GUARD.lstat()
    except OSError as exc:
        raise ReleaseManagerError("PMv4 E root unit guard missing") from exc
    if (not PMV4_E_UNIT_GUARD.is_file()
            or PMV4_E_UNIT_GUARD.is_symlink()
            or trusted.st_uid != 0 or trusted.st_gid != 0
            or trusted.st_mode & 0o022):
        raise ReleaseManagerError("PMv4 E root unit guard untrusted")
    checked = subprocess.run(
        ["/usr/bin/python3", "-I", "-B", str(PMV4_E_UNIT_GUARD),
         "--mode", "component-release"],
        env=user_systemd_env(), text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if checked.returncode != 0:
        raise ReleaseManagerError("PMv4 E root accepted scheduling proof denied")
    try:
        proof = json.loads(checked.stdout)
    except (TypeError, ValueError) as exc:
        raise ReleaseManagerError("PMv4 E unit guard returned invalid proof") from exc
    if (not isinstance(proof, dict)
            or proof.get("status") != "accepted_for_one_configured_service"
            or proof.get("role") != "component-release"
            or proof.get("unit") != "jason-pmv4-component-release.timer"
            or proof.get("owner_authority_issued") is not False
            or proof.get("production_changes_performed") is not False):
        raise ReleaseManagerError("PMv4 E unit guard proof mismatch")
    return "replacement"


def accepted_engineering_manager_routing():
    receipt = Path("/etc/jason-owner-release/pmv4-e/engineering-manager-system-authorized.json")
    guard = Path("/usr/local/lib/jason/pmv4-e-engineering-manager/manager_guard.py")
    if not os.path.lexists(receipt) and not os.path.lexists(guard):
        return None
    try:
        import pmv4_e_engineering_manager_client as client
        result = client.read_routing()
        if result is None:
            raise PermissionError("successor receipt missing")
        return result
    except (ImportError, OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
        raise ReleaseManagerError("PMv4 engineering manager successor admission denied") from exc


def scheduled_control_alignment() -> dict[str, str]:
    mode = pmv4_e_scheduling_mode()
    user_required = (PMV4_E_USER_TIMERS if mode == "replacement"
                     else USER_CONTROL_TIMERS)
    system_required = (SYSTEM_CONTROL_TIMERS + PMV4_E_ROOT_TRIGGERS
                       if mode == "replacement" else SYSTEM_CONTROL_TIMERS)
    routing = accepted_engineering_manager_routing() if mode == "replacement" else None
    if routing is not None:
        moved = set(routing["system_timers"]) - {"jason-pmv4-engineering.timer"}
        if not moved.issubset(user_required):
            raise ReleaseManagerError("PMv4 successor scope differs from original schedule")
        user_required = tuple(n for n in user_required if n not in moved)
        system_required = tuple(system_required) + tuple(n for n in routing["system_timers"] if n in moved)
        for unit in routing["system_timers"]:
            if unit_active(unit, user=True):
                raise ReleaseManagerError(f"retired user control still active: {unit}")
    states: dict[str, str] = {}
    for unit in user_required:
        active = unit_active(unit, user=True)
        states[unit] = "active" if active else "inactive"
        if not active:
            raise ReleaseManagerError(f"required user control timer is not active: {unit}")
    for unit in system_required:
        active = unit_active(unit, user=False)
        states[unit] = "active" if active else "inactive"
        if not active:
            raise ReleaseManagerError(f"required system control timer is not active: {unit}")
    if mode == "replacement":
        # Both old and new triggers active would duplicate engineering claims.
        for unit in PMV4_E_RETIRED_USER:
            if unit_active(unit, user=True):
                raise ReleaseManagerError(f"retired user control still active: {unit}")
            states[unit] = "inactive"
        for unit in PMV4_E_RETIRED_ROOT:
            if unit_active(unit, user=False):
                raise ReleaseManagerError(f"retired root control still active: {unit}")
            states[unit] = "inactive"
    return states


# Only the preinstalled canonical recovery utility may produce the backup
# marker that permits the exact reviewed controller-copy transitional state.
# The root-owned host source and original last-known-good stay unchanged.
CONTROLLER_RECOVERY_MANAGED_REPO = Path("/home/al/.local/lib/jason/engineering-worker-source")
CONTROLLER_RECOVERY_OWNER_REVIEW = Path("/var/lib/jason/ccc/material-review.json")


def _controller_recovery_old_source_verified(source: Path) -> bool:
    return (
        source.is_file() and not source.is_symlink()
        and source.stat().st_uid == 0
    )


def _operator_recovery_identity(repo: Path, installed: Path, old_source: Path) -> dict[str, Any]:
    """Attest the one-time operator recovery copy against protected source.

    This is NOT a general alternate production controller. Only a copied
    canonical controller at the exact reviewed main revision, with the exact
    old immutable runner and installer-created backup, is accepted.
    """
    if not _controller_recovery_old_source_verified(old_source):
        raise ReleaseManagerError("controller recovery old source is not root immutable")
    old_digest = file_digest(old_source)
    backup = installed.with_name(
        installed.name + ".recovery-backup-" + old_digest[len("sha256:"):][:16]
    )
    if (not backup.is_file() or backup.is_symlink()
            or backup.stat().st_uid != os.geteuid()
            or backup.stat().st_mode & 0o077
            or file_digest(backup) != old_digest):
        raise ReleaseManagerError("canonical controller recovery backup missing or altered")

    managed = CONTROLLER_RECOVERY_MANAGED_REPO
    try:
        sha = subprocess.check_output(
            ["git", "-C", str(managed), "rev-parse", "refs/remotes/origin/main"],
            stderr=subprocess.DEVNULL, timeout=12, text=True,
        ).strip()
        repo_sha = subprocess.check_output(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL, timeout=12, text=True,
        ).strip()
        expected = subprocess.check_output(
            ["git", "-C", str(managed), "show",
             f"{sha}:tools/release_manager_host_runner.py"],
            stderr=subprocess.DEVNULL, timeout=12,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ReleaseManagerError("controller recovery reviewed source unavailable") from exc
    if not SHA.fullmatch(sha) or repo_sha != sha:
        raise ReleaseManagerError("controller recovery exact main revision is not aligned")
    reviewed_digest = "sha256:" + hashlib.sha256(expected).hexdigest()
    candidate = repo / "tools" / "release_manager_host_runner.py"
    if (not candidate.is_file() or file_digest(candidate) != reviewed_digest
            or not installed.is_file() or installed.is_symlink()
            or installed.stat().st_uid != os.geteuid()
            or file_digest(installed) != reviewed_digest):
        raise ReleaseManagerError("controller recovery installed candidate differs from reviewed main")

    try:
        review = json.loads(CONTROLLER_RECOVERY_OWNER_REVIEW.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ReleaseManagerError("controller recovery exact owner review missing") from exc
    if (review.get("schema_version") != "1.0"
            or review.get("status") != "approved"
            or review.get("source_revision") != sha
            or review.get("recorded_by") != "person-al"):
        raise ReleaseManagerError("controller recovery exact owner review does not match source")
    return {
        "controller_recovery_mode": "canonical_owner_recovery",
        "controller_recovery_revision": sha,
        "controller_recovery_old_source": str(old_source),
        "controller_recovery_backup": str(backup),
        "controller_recovery_digest": reviewed_digest,
    }


def controller_identity(repo: Path) -> dict[str, Any]:
    policy_path = repo / "config" / "release-manager-policy.json"
    candidate_path = repo / "tools" / "release_manager_host_runner.py"
    if not policy_path.is_file():
        raise ReleaseManagerError("release-manager policy is missing")
    if not candidate_path.is_file():
        raise ReleaseManagerError("immutable candidate Production Manager source is missing")

    installed = Path.home() / ".local" / "lib" / "jason" / "release_manager_host_runner.py"
    immutable = CONTROLLER_SOURCE
    # The systemd user timer executes a COPIED installed runner, not an
    # immutable /opt/jason/releases/<SHA>/tools path. A legitimate governed
    # install replaces that copied file while the old Python process is
    # running. Anchor N to its immutable release-manager-source BEFORE
    # mutation so the scheduled path can safely stage N+1 without losing N.
    if CONTROLLER_SOURCE == installed:
        source_link = installed.parent / "release-manager-source"
        if not source_link.is_symlink():
            raise ReleaseManagerError("active Release Manager immutable source link missing")
        immutable = source_link.resolve() / "tools" / "release_manager_host_runner.py"
        if not immutable.is_file():
            raise ReleaseManagerError("active Release Manager immutable source missing")
        if file_digest(immutable) != file_digest(installed):
            routing = accepted_engineering_manager_routing()
            if routing is not None:
                approved = routing["artifact_sources"]["release_manager_host_runner.py"]
                successor = Path(approved["source"])
                if (immutable.parent.parent.name != routing["rollback_sha"]
                        or file_digest(installed) != "sha256:" + approved["sha256"]
                        or file_digest(successor) != file_digest(installed)
                        or successor.parents[1].name != routing.get(
                            "controller_successor_sha", routing["candidate_sha"])):
                    raise ReleaseManagerError("PMv4 successor controller identity mismatch")
                immutable = successor
            else:
                recovery = _operator_recovery_identity(repo, installed, immutable)
                return {
                    "executing_controller_path": str(CONTROLLER_SOURCE),
                    "executing_controller_immutable_path": str(installed),
                    "executing_controller_revision": recovery["controller_recovery_revision"],
                    "executing_controller_digest": recovery["controller_recovery_digest"],
                    "candidate_controller_digest": file_digest(candidate_path),
                    "policy_digest": file_digest(policy_path),
                    "captured_at": now(),
                    **recovery,
                }

    source_revision = immutable.parents[1].name.casefold()
    return {
        "executing_controller_path": str(CONTROLLER_SOURCE),
        "executing_controller_immutable_path": str(immutable),
        "executing_controller_revision": source_revision if SHA.fullmatch(source_revision) else "unknown",
        "executing_controller_digest": file_digest(immutable),
        "candidate_controller_digest": file_digest(candidate_path),
        "policy_digest": file_digest(policy_path),
        "captured_at": now(),
    }


def verify_controller_identity(
    pin: dict[str, Any], repo: Path, *, installed_candidate: bool = False,
    installed_runner: Path | None = None,
) -> dict[str, Any]:
    """Keep executing N immutable while verifying separately installed N+1.

    The active production transaction retains its flock and N's loaded code.
    The scheduled user service can replace the installed *copy* of the runner,
    but it must not alter the original immutable N source or policy.
    """
    if installed_candidate and pin.get("controller_recovery_mode") == "canonical_owner_recovery":
        # The root host reconciler may legitimately switch the source link to
        # new N+1. Verify the ORIGINAL recovery backup and root-owned N source
        # against the exact reviewed main Git object, independent of the link.
        recovered = _operator_recovery_identity(
            repo, CONTROLLER_SOURCE,
            Path(str(pin["controller_recovery_old_source"])),
        )
        if recovered != {key: pin.get(key) for key in recovered}:
            raise ReleaseManagerError("controller recovery provenance changed during promotion")
        candidate = repo / "tools" / "release_manager_host_runner.py"
        policy = repo / "config" / "release-manager-policy.json"
        current = {
            "executing_controller_path": str(CONTROLLER_SOURCE),
            "executing_controller_immutable_path": str(CONTROLLER_SOURCE),
            "executing_controller_revision": recovered["controller_recovery_revision"],
            "executing_controller_digest": recovered["controller_recovery_digest"],
            "candidate_controller_digest": file_digest(candidate),
            "policy_digest": file_digest(policy),
            "controller_recovery_mode": "canonical_owner_recovery",
        }
    elif installed_candidate:
        # Re-read immutable N from the pre-mutation pin, never infer the old
        # executing version from the installed file or retargeted source link.
        # Both are legitimately updated to N+1 by the guarded installer.
        immutable = Path(str(pin.get("executing_controller_immutable_path") or ""))
        policy = repo / "config" / "release-manager-policy.json"
        candidate = repo / "tools" / "release_manager_host_runner.py"
        if not immutable.is_file() or not policy.is_file() or not candidate.is_file():
            raise ReleaseManagerError("pinned controller, release policy or candidate missing")
        current = {
            "executing_controller_path": str(CONTROLLER_SOURCE),
            "executing_controller_immutable_path": str(immutable),
            "executing_controller_revision": (
                immutable.parents[1].name.casefold()
                if SHA.fullmatch(immutable.parents[1].name.casefold()) else "unknown"
            ),
            "executing_controller_digest": file_digest(immutable),
            "candidate_controller_digest": file_digest(candidate),
            "policy_digest": file_digest(policy),
        }
    else:
        current = controller_identity(repo)
    for field in (
        "executing_controller_path",
        "executing_controller_immutable_path",
        "executing_controller_revision",
        "executing_controller_digest",
        "candidate_controller_digest",
        "policy_digest",
    ):
        if current.get(field) != pin.get(field):
            raise ReleaseManagerError(f"active Production Manager controller changed mid-transaction: {field}")
    if installed_candidate:
        expected = pin["candidate_controller_digest"]
        installed_path = installed_runner or (
            Path.home() / ".local" / "lib" / "jason" / "release_manager_host_runner.py"
        )
        if not installed_path.is_file() or file_digest(installed_path) != expected:
            raise ReleaseManagerError("installed Production Manager controller differs from candidate source")
        # Installer separately verifies source-link revision and immutable host
        # copy. No subprocess is run under candidate semantics in the active
        # transaction. Only future lock-acquiring invocations use N+1.
        current["installed_controller_path"] = str(installed_path)
        current["installed_controller_digest"] = expected
        current["controller_handoff"] = "staged_for_next_transaction"
    return current


def classify_change_risk(change_class: str, files: list[str]) -> str:
    paths = [str(value) for value in files]
    if any(
        path.startswith("tools/release_manager")
        or path in {
            "config/release-manager-policy.json",
            "tools/manual_release_scope.py",
            "config/production-desired-state.json",
            "config/openclaw-workboard-activation.json",
            "tools/openclaw_workboard_release_scope.py",
            "tools/openclaw_workboard_release_surface.py",
            "config/mobile-release-approval-policy.json",
            "config/open-breaker-recovery-policy.json",
            "config/production-deployment-freeze-exception.json",
            "tools/install_release_host_reconciler.py",
            "tools/install_release_control_transition.py",
            "tools/protected_root_policy_migration.py",
        }
        or path in {".dockerignore", "infrastructure/jason-runtime/Dockerfile"}
        or path in {
            "tools/reconcile_production_host_services.sh",
            "tools/reconcile_managed_unit_delta.py",
            "tools/release_exporter_port_guard.py",
            "tools/release_mobile_approval_consumer.py",
            "tools/pmv3_integration_queue.py",
            "implementation/runtime_service/src/jason_runtime/mobile_release_approval.py",
            "implementation/runtime_service/src/jason_runtime/universal_teams_approval.py",
            "implementation/runtime_service/src/jason_runtime/playbook_autonomy_review.py",
            "implementation/connectors/microsoft_graph/teams_approval_channel.py",
        }
        or "release-host-reconcile" in path
        for path in paths
    ):
        return "production_control_core"
    if any(path.startswith("config/schemas/") or path.endswith(".schema.json") for path in paths):
        return "schema_or_contract"
    if change_class in {"support", "release_blocker", "production_incident"}:
        return "production_repair"
    return "normal"


def capture_production_manifest(expected_sha: str) -> dict[str, Any]:
    expected_sha = exact_sha(expected_sha, "expected_sha")
    alignment = live_production_alignment(expected_sha)
    runtime = live_runtime()
    mcp = live_mcp()
    manager_source = Path.home() / ".local" / "lib" / "jason" / "release-manager-source"
    manager_revision = "unknown"
    if manager_source.exists():
        manager_revision = manager_source.resolve().name.casefold()
    if manager_revision != expected_sha:
        raise ReleaseManagerError("Release Manager source revision is not aligned with production")
    timers = scheduled_control_alignment()
    return {
        "schema_version": "1.0",
        "revision": expected_sha,
        "runtime_revision": alignment["runtime_revision"],
        "runtime_image_id": runtime["image_id"],
        "mcp_revision": alignment["mcp_revision"],
        "mcp_image_id": mcp["image_id"],
        "host_revision": alignment["host_revision"],
        "host_release": alignment["host_release"],
        "release_manager_source_revision": manager_revision,
        "scheduled_control_units": timers,
        "desired_state_policy_digest": file_digest(
            Path("/opt/jason/current/config/production-desired-state.json")
        ) if Path("/opt/jason/current/config/production-desired-state.json").is_file() else None,
        "mobile_release_approval_policy_digest": file_digest(MOBILE_APPROVAL_POLICY)
        if MOBILE_APPROVAL_POLICY.is_file() else None,
        "mobile_release_approval_mode": live_release_mobile_approval_mode(runtime),
        "drift_evidence_path": "/var/lib/jason/openclaw/release-manager/production-drift.json",
        "complete": True,
        "observed_at": now(),
    }


def request_root_control_transition(state_root: Path, *, action: str, revision: str, release_id: str = "", reason: str = "") -> None:
    """Request a finite root-governed intent rather than write protected JSON."""
    if action not in {"open", "revalidate", "set_last_known_good"}:
        raise ReleaseManagerError("unsupported root-controlled release transition")
    revision = exact_sha(revision, "transition revision")
    request_id = uuid4().hex
    request_root = state_root / "protected-transitions"
    request_file = request_root / "requests" / (request_id + ".json")
    result_file = request_root / "results" / (request_id + ".json")
    if not request_file.parent.is_dir() or not result_file.parent.is_dir():
        raise ReleaseManagerError("governed root release transition worker not installed")
    atomic_json(request_file, {"request_id": request_id, "action": action, "revision": revision,
                               "release_id": release_id, "reason": reason[:300]})
    try:
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if result_file.is_file():
                data = json.loads(result_file.read_text(encoding="utf-8"))
                if data.get("request_id") != request_id or data.get("success") is not True:
                    raise ReleaseManagerError("governed root release transition rejected: " + str(data.get("detail") or "invalid response")[:350])
                if data.get("revision") != revision or data.get("action") != action:
                    raise ReleaseManagerError("governed root transition response identity mismatch")
                if control_state_path(state_root).stat().st_uid != 0:
                    raise ReleaseManagerError("governed root transition lost protected file ownership")
                return
            time.sleep(0.25)
        raise ReleaseManagerError("governed root transition result timed out")
    finally:
        result_file.unlink(missing_ok=True)


def set_last_known_good(
    state_root: Path,
    manifest: dict[str, Any],
    *,
    release_id: str,
) -> None:
    if control_state_path(state_root).exists() and control_state_path(state_root).stat().st_uid == 0 and os.geteuid() != 0:
        request_root_control_transition(state_root, action="set_last_known_good", revision=exact_sha(str(manifest.get("revision") or ""), "manifest revision"), release_id=release_id)
        return
    state = load_control_state(state_root)
    state["last_known_good"] = {
        "release_id": release_id,
        "manifest": manifest,
        "recorded_at": now(),
    }
    state["circuit_breaker"] = {
        "state": "closed",
        "reason": "production_verified",
        "updated_at": now(),
    }
    save_control_state(state_root, state)


def open_circuit_breaker(
    state_root: Path,
    record: dict[str, Any],
    *,
    reason: str,
    rollback_verified: bool,
) -> None:
    if control_state_path(state_root).exists() and control_state_path(state_root).stat().st_uid == 0 and os.geteuid() != 0:
        revision = exact_sha(str((record.get("release_candidate") or {}).get("candidate_sha") or ""), "candidate revision")
        request_root_control_transition(state_root, action="open", revision=revision, reason=reason)
        return
    state = load_control_state(state_root)
    state["circuit_breaker"] = {
        "state": "open",
        "reason": reason[:700],
        "release_id": str(record.get("release_id") or ""),
        "candidate_sha": str((record.get("release_candidate") or {}).get("candidate_sha") or ""),
        "rollback_verified": bool(rollback_verified),
        "opened_at": now(),
        "updated_at": now(),
    }
    save_control_state(state_root, state)


COORDINATED_READBACK = Path("/etc/jason-owner-release/coordinated-readback/component.json")
COORDINATED_DRAFT_READBACK = Path("/etc/jason-owner-release/coordinated-component-readback.json")
COORDINATED_HEALTH_READER = Path("/usr/local/lib/jason/scoped-backport/tools/scoped_backport_component_readback.py")


def _trusted_coordinated_health_reader() -> Path:
    helper = COORDINATED_HEALTH_READER
    for path in (helper, *helper.parents):
        meta = path.lstat()
        expected = stat.S_ISREG(meta.st_mode) if path == helper else stat.S_ISDIR(meta.st_mode)
        if (not expected or meta.st_uid != 0 or meta.st_mode & 0o022
                or path.is_symlink() or (path == helper and meta.st_nlink != 1)):
            raise ReleaseManagerError("coordinated read-only health helper is untrusted")
    return helper


def _coordinated_breaker_manifest(state_root: Path, baseline: Mapping[str, Any]) -> dict[str, Any] | None:
    """Read-only component-aware preflight for breaker recovery alone.

    Legacy release admission continues to require common revisions. The
    installed root-owned component reader independently checks current
    component images and their original host anchor. The caller still needs
    the ordinary bounded recovery permit and the native root transition;
    this observation is neither an approval nor a breaker closure.
    """
    if state_root.resolve() != DEFAULT_STATE.resolve():
        return None
    if os.path.lexists(COORDINATED_DRAFT_READBACK):
        raise ReleaseManagerError("unsupported coordinated readback path")
    if not os.path.lexists(COORDINATED_READBACK):
        return None
    revision = exact_sha(str(baseline.get("revision") or ""), "last_known_good")
    if (os.geteuid() != 1000 or baseline.get("complete") is not True
            or any(baseline.get(key) != revision for key in
                   ("host_revision", "runtime_revision", "mcp_revision"))):
        raise ReleaseManagerError("coordinated revalidation requires the existing legacy host anchor and observer")
    helper = _trusted_coordinated_health_reader()
    result = subprocess.run(
        ["/usr/bin/python3", "-I", "-B", str(helper), "--capture-native-health"],
        capture_output=True, text=True, timeout=90, check=False,
    )
    if result.returncode != 0 or not 0 < len(result.stdout) <= 65536:
        raise ReleaseManagerError("coordinated read-only health was not verified")
    observed = json.loads(result.stdout)
    fields = ("revision", "host_revision", "host_release", "release_manager_source_revision",
              "desired_state_policy_digest", "mobile_release_approval_policy_digest",
              "mobile_release_approval_mode")
    if (not isinstance(observed, dict) or observed.get("schema_version") != "1.0"
            or observed.get("complete") is not True
            or not re.fullmatch(r"[0-9a-f]{64}", str(observed.get("coordinated_readback_sha256") or ""))
            or any(baseline.get(key) is None or observed.get(key) != baseline[key]
                   for key in fields)):
        raise ReleaseManagerError("coordinated read-only health does not match the protected host fingerprint")
    prior_units = baseline.get("scheduled_control_units")
    live_units = observed.get("scheduled_control_units")
    if prior_units != live_units:
        # The accepted Root-owned engineering retirement removes exactly one
        # historical user timer. Never waive any other unit or host drift.
        retired_timer = "jason-pmv4-engineering.timer"
        expected = dict(prior_units) if isinstance(prior_units, dict) else {}
        if (not isinstance(prior_units, dict) or not isinstance(live_units, dict)
                or expected.pop(retired_timer, None) != "active"
                or live_units != expected):
            raise ReleaseManagerError("coordinated scheduled control units differ from protected host")
        routing = accepted_engineering_manager_routing()
        if (not isinstance(routing, dict)
                or routing.get("status") != "verified_system_manager"
                or routing.get("engineering_retired") is not True
                or routing.get("operational_ready") is not True):
            raise ReleaseManagerError("accepted Root engineering retirement proof unavailable")
    elif prior_units is None:
        raise ReleaseManagerError("coordinated scheduled control units missing from protected host")
    return observed


def revalidate_circuit_breaker(state_root: Path) -> dict[str, Any]:
    state = load_control_state(state_root)
    breaker = dict(state.get("circuit_breaker") or {})
    if breaker.get("state") != "open":
        return state
    lkg = dict(state.get("last_known_good") or {})
    manifest = dict(lkg.get("manifest") or {})
    revision = str(manifest.get("revision") or "")
    if not SHA.fullmatch(revision):
        raise ReleaseManagerError("production circuit breaker is open and no valid last-known-good manifest exists")
    try:
        coordinated = _coordinated_breaker_manifest(state_root, manifest)
        verified = coordinated if coordinated is not None else capture_production_manifest(revision)
        if coordinated is not None:
            # Coordinated mode can never fall through to a local state write.
            path = control_state_path(state_root)
            info = path.lstat()
            if (path.is_symlink() or not stat.S_ISREG(info.st_mode)
                    or info.st_uid != 0 or info.st_nlink != 1
                    or stat.S_IMODE(info.st_mode) != 0o600 or os.geteuid() != 1000):
                raise ReleaseManagerError("coordinated breaker requires protected root transition")
    except Exception as exc:
        raise ReleaseManagerError(
            "production circuit breaker is open; authoritative health revalidation failed: " + str(exc)
        ) from exc
    if control_state_path(state_root).exists() and control_state_path(state_root).stat().st_uid == 0 and os.geteuid() != 0:
        request_root_control_transition(state_root, action="revalidate", revision=revision)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            snapshot = _read_protected_snapshot(state_root, "production-control-state.json")
            breaker = snapshot.get("circuit_breaker") or {}
            if breaker.get("state") == "closed" and breaker.get("revalidated_revision") == revision:
                return snapshot
            time.sleep(0.5)
        raise ReleaseManagerError("root-governed breaker transition succeeded but readback did not converge")
    if coordinated is not None:
        raise ReleaseManagerError("coordinated breaker root transition unavailable")
    state["circuit_breaker"] = {
        "state": "closed",
        "reason": "authoritative_health_revalidated",
        "revalidated_revision": revision,
        "revalidated_at": now(),
        "updated_at": now(),
    }
    state["last_revalidation"] = verified
    save_control_state(state_root, state)
    return state


def recover_missing_last_known_good(state_root: Path, revision: str, *, owner_approved: bool) -> dict[str, Any]:
    """Recover a lost baseline only when the live production and watchdog agree."""
    if not owner_approved:
        raise ReleaseManagerError("explicit owner approval required for baseline recovery")
    revision = exact_sha(revision, "revision")
    state = load_control_state(state_root)
    if (state.get("circuit_breaker") or {}).get("state") != "open":
        raise ReleaseManagerError("baseline recovery requires an open circuit breaker")
    if state.get("last_known_good"):
        raise ReleaseManagerError("baseline already exists; use normal revalidation")
    release_id = record_id(revision)
    record = load_record(state_root, release_id)
    production = record.get("production") or {}
    if record.get("state") != "closed" or not production.get("verified_at") or production.get("live_sha") != revision:
        raise ReleaseManagerError("no closed production-verified release record matches the baseline")
    # No state mutation before independent current desired-state and manifest checks.
    drift = production_drift_evidence(state_root)
    observed = str(drift.get("observed_at") or "")
    try:
        observation = datetime.fromisoformat(observed.replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - observation).total_seconds()
    except (ValueError, TypeError):
        raise ReleaseManagerError("drift evidence timestamp missing or invalid")
    if observation.tzinfo is None or age < -30 or age > 300:
        raise ReleaseManagerError("drift evidence is not fresh")
    verified = capture_production_manifest(revision)
    if not verified.get("complete") or verified.get("revision") != revision:
        raise ReleaseManagerError("live production manifest is not independently verified")
    state["last_known_good"] = {"release_id": release_id, "manifest": verified, "recorded_at": now(), "recovered": True}
    state["circuit_breaker"] = {"state": "closed", "reason": "owner_approved_baseline_recovery_verified", "revalidated_revision": revision, "updated_at": now()}
    state["last_revalidation"] = verified
    save_control_state(state_root, state)
    return {"release_id": release_id, "revision": revision, "recovered": True, "verified_at": verified["observed_at"]}


def production_drift_evidence(state_root: Path) -> dict[str, Any]:
    path = state_root / "production-drift.json"
    if not path.is_file():
        raise ReleaseManagerError("production drift evidence is missing")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except PermissionError:
        payload = _read_protected_snapshot(state_root, "production-drift.json")
    if str(payload.get("schema_version") or "") != "1.0":
        raise ReleaseManagerError("production drift evidence schema is invalid")
    if str(payload.get("status") or "") != "pass":
        problems = list(payload.get("problems") or [])
        raise ReleaseManagerError(
            f"production desired-state drift remains: {len(problems)} problem(s)"
        )
    return payload


def run_functional_smoke_tests(candidate_sha: str) -> dict[str, Any]:
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    alignment = live_production_alignment(candidate_sha)
    # Runtime 8080 is container-internal by design; the host does not publish
    # the port. Exercise the exact live container rather than host loopback.
    health_check = (
        "import urllib.request; "
        "response=urllib.request.urlopen('http://127.0.0.1:8080/healthz',timeout=5); "
        "assert response.status == 200; print(response.status)"
    )
    status = int(output(["docker", "exec", "jason-runtime", "python", "-c", health_check]).strip())
    if status != 200:
        raise ReleaseManagerError(f"production runtime functional smoke returned HTTP {status}")
    if live_mcp()["revision"] != candidate_sha:
        raise ReleaseManagerError("production MCP functional smoke revision mismatch")
    return {
        "passed": True,
        "runtime_healthz_http_status": status,
        "runtime_mcp_host_alignment": True,
        "runtime_revision": alignment["runtime_revision"],
        "mcp_revision": alignment["mcp_revision"],
        "host_revision": alignment["host_revision"],
        "verified_at": now(),
    }


def live_runtime_unchecked_health() -> dict[str, Any]:
    raw = json.loads(output(["docker", "inspect", "jason-runtime"]))[0]
    labels = raw.get("Config", {}).get("Labels") or {}
    revision = str(labels.get("com.teamaot.jason.source_revision") or "").casefold()
    if not SHA.fullmatch(revision):
        raise ReleaseManagerError("live jason-runtime source revision is not an exact SHA")
    if str(raw.get("State", {}).get("Status") or "") != "running":
        raise ReleaseManagerError("live jason-runtime is not running")
    return {
        "revision": revision,
        "image_id": str(raw["Image"]),
        "inspect": raw,
    }


def _runtime_health_body() -> tuple[int, dict[str, Any]]:
    code = (
        "import http.client,json;"
        "c=http.client.HTTPConnection('127.0.0.1',8080,timeout=5);"
        "c.request('GET','/healthz');r=c.getresponse();"
        "b=r.read().decode();"
        "print(json.dumps({'http_status':r.status,'body':json.loads(b)}))"
    )
    raw = json.loads(output(["docker", "exec", "jason-runtime", "python3", "-c", code]))
    status = raw.get("http_status")
    body = raw.get("body")
    if type(status) is not int or not isinstance(body, dict):
        raise ReleaseManagerError("runtime health evidence is malformed")
    return status, body


def _verify_recovery_runtime_health(runtime: dict[str, Any], profile: Mapping[str, Any]) -> str:
    contract = profile.get("runtime_health")
    if not isinstance(contract, Mapping):
        raise ReleaseManagerError("recovery runtime health contract is missing")
    mode = str(contract.get("mode") or "")
    if mode == "healthy":
        live_runtime()
        return mode
    docker_health = str(((runtime.get("inspect") or {}).get("State", {}).get("Health") or {}).get("Status") or "")
    if mode == "healthy_or_ticket_worker_provider_auth_degraded" and docker_health == "healthy":
        live_runtime()
        return "healthy"
    if mode not in {
        "ticket_worker_provider_auth_degraded",
        "healthy_or_ticket_worker_provider_auth_degraded",
    }:
        raise ReleaseManagerError("unsupported recovery runtime health mode")
    if docker_health != str(contract.get("docker_health") or ""):
        raise ReleaseManagerError("recovery runtime Docker health differs from reviewed profile")
    http_status, body = _runtime_health_body()
    worker = body.get("ticket_worker")
    if (http_status != int(contract.get("http_status") or 0)
            or set(body) != {"authority", "component", "status", "ticket_worker"}
            or body.get("authority") != "central-orchestrator"
            or body.get("component") != "jason-runtime"
            or body.get("status") != contract.get("component_status")
            or not isinstance(worker, dict)
            or set(worker) != {"last_restart_reason", "status", "ticket_worker"}
            or worker.get("status") != contract.get("ticket_worker_status")
            or worker.get("ticket_worker") != contract.get("ticket_worker")
            or worker.get("last_restart_reason") != contract.get("last_restart_reason")):
        raise ReleaseManagerError("runtime degradation is outside reviewed provider-identity recovery profile")
    return (
        "ticket_worker_provider_auth_degraded"
        if mode == "healthy_or_ticket_worker_provider_auth_degraded"
        else mode
    )


def recovery_live_production_alignment(
    expected_sha: str, lkg: Mapping[str, Any], profile: Mapping[str, Any]
) -> dict[str, Any]:
    expected_sha = exact_sha(expected_sha, "recovery baseline SHA")
    runtime = live_runtime_unchecked_health()
    mcp = live_mcp()
    current_release = Path("/opt/jason/current").resolve()
    host_revision = current_release.name.casefold()
    if not SHA.fullmatch(host_revision):
        raise ReleaseManagerError("/opt/jason/current does not resolve to an exact SHA release")
    if (runtime["revision"] != expected_sha or mcp["revision"] != expected_sha
            or host_revision != expected_sha):
        raise ReleaseManagerError("recovery production baseline revisions are not aligned")
    if (str(lkg.get("runtime_image_id") or "") != runtime["image_id"]
            or str(lkg.get("mcp_image_id") or "") != mcp["image_id"]):
        raise ReleaseManagerError("recovery production images differ from immutable LKG")
    mode = _verify_recovery_runtime_health(runtime, profile)
    return {
        "runtime_revision": runtime["revision"],
        "runtime_image_id": runtime["image_id"],
        "runtime_health_mode": mode,
        "mcp_revision": mcp["revision"],
        "mcp_image_id": mcp["image_id"],
        "host_revision": host_revision,
        "host_release": str(current_release),
    }


def precreate_open_breaker_recovery_alignment(
    repo: Path,
    state_root: Path,
    *,
    candidate_sha: str,
    rollback_sha: str,
    change_class: str,
    risk_profile: str,
    files: list[str],
) -> dict[str, Any] | None:
    """Prove a degraded LKG may be used only to CREATE its exact repair candidate.

    Candidate creation is non-mutating, but historically required a healthy live
    runtime. A provider-auth incident can make the ticket worker unhealthy before
    the immutable repair candidate exists. This seam accepts only an already
    source-reviewed open-breaker profile whose complete drift set, file bound,
    protected LKG and exact runtime degradation all match. It grants no Owner
    approval and cannot enter production; normal preproduction, scope review,
    signed Teams approval and in-transaction recovery revalidation remain required.
    """
    if change_class != "release_blocker" or risk_profile != "production_control_core":
        return None
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    rollback_sha = exact_sha(rollback_sha, "rollback_sha")
    try:
        control = _read_protected_snapshot(state_root, "production-control-state.json")
        drift = _read_protected_snapshot(state_root, "production-drift.json")
    except (OSError, ValueError, TypeError, ReleaseManagerError):
        return None
    breaker = control.get("circuit_breaker") or {}
    if (not isinstance(breaker, Mapping)
            or breaker.get("state") != "open"
            or breaker.get("source") != "production_drift_watchdog"
            or breaker.get("reason") != "continuous_production_drift_detected"
            or drift.get("schema_version") != "1.0"
            or drift.get("status") != "drift_detected"):
        return None
    try:
        observed = datetime.fromisoformat(
            str(drift.get("observed_at") or "").replace("Z", "+00:00")
        )
        age = (datetime.now(timezone.utc) - observed).total_seconds()
    except (ValueError, TypeError):
        return None
    if observed.tzinfo is None or not -10 <= age <= 180:
        return None
    lkg = (control.get("last_known_good") or {}).get("manifest") or {}
    if (not isinstance(lkg, Mapping) or lkg.get("complete") is not True
            or lkg.get("revision") != rollback_sha):
        return None
    try:
        policy = _open_breaker_recovery_policy(repo, candidate_sha)
        actual = _drift_problem_identities(drift)
    except ReleaseManagerError:
        return None
    changed = set(str(value) for value in files)
    matches: list[dict[str, Any]] = []
    for profile in policy["profiles"]:
        expected = tuple(sorted(
            (str(problem["kind"]), str(problem["unit"]))
            for problem in profile["drift_problems"]
        ))
        required_files = set(str(value) for value in profile["required_changed_files"])
        if (actual
                and set(actual).issubset(set(expected))
                and required_files.issubset(changed)
                and len(changed) <= int(profile["max_changed_files"])):
            matches.append(profile)
    if len(matches) != 1:
        return None
    profile = matches[0]
    try:
        alignment = recovery_live_production_alignment(rollback_sha, lkg, profile)
    except ReleaseManagerError:
        return None
    return {
        "schema_version": "1.0",
        "profile_id": str(profile["id"]),
        "candidate_sha": candidate_sha,
        "rollback_sha": rollback_sha,
        "drift_observed_at": str(drift["observed_at"]),
        "runtime_health_mode": alignment["runtime_health_mode"],
        "changed_file_count": len(changed),
        "policy_sha256": "sha256:" + hashlib.sha256(
            json.dumps(policy, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
        "alignment": alignment,
        "owner_approval_granted": False,
        "production_authority_granted": False,
    }


def prepare_open_breaker_recovery_alignment(
    repo: Path,
    state_root: Path,
    *,
    candidate_sha: str,
    change_class: str,
) -> dict[str, Any] | None:
    """Prove a fresh recovery candidate may be prepared while drift keeps the breaker open.

    This grants no production authority and does not mutate breaker state. It only
    lets release preparation reach create_record(), which independently repeats
    the exact-candidate recovery checks before building/preproduction.
    """
    if change_class != "release_blocker":
        return None
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    try:
        control = _read_protected_snapshot(state_root, "production-control-state.json")
    except (OSError, ValueError, TypeError, ReleaseManagerError):
        return None
    breaker = control.get("circuit_breaker") or {}
    lkg = (control.get("last_known_good") or {}).get("manifest") or {}
    if (
        not isinstance(breaker, Mapping)
        or breaker.get("state") != "open"
        or breaker.get("source") != "production_drift_watchdog"
        or breaker.get("reason") != "continuous_production_drift_detected"
        or not isinstance(lkg, Mapping)
        or lkg.get("complete") is not True
    ):
        return None
    try:
        rollback_sha = exact_sha(str(lkg.get("revision") or ""), "rollback_sha")
        files = changed_files(repo, rollback_sha, candidate_sha)
        risk_profile = classify_change_risk(change_class, files)
        freeze_exception = declared_one_transaction_freeze_exception(
            repo, candidate_sha, expected_rollback_sha=rollback_sha,
        )
    except (OSError, ValueError, TypeError, ReleaseManagerError):
        return None
    if freeze_exception is None or risk_profile != "production_control_core":
        return None
    return precreate_open_breaker_recovery_alignment(
        repo,
        state_root,
        candidate_sha=candidate_sha,
        rollback_sha=rollback_sha,
        change_class=change_class,
        risk_profile=risk_profile,
        files=files,
    )


def live_runtime() -> dict[str, Any]:
    raw = json.loads(output(["docker", "inspect", "jason-runtime"]))[0]
    labels = raw.get("Config", {}).get("Labels") or {}
    revision = str(labels.get("com.teamaot.jason.source_revision") or "").casefold()
    if not SHA.fullmatch(revision):
        raise ReleaseManagerError("live jason-runtime source revision is not an exact SHA")
    health = str((raw.get("State", {}).get("Health") or {}).get("Status") or "")
    if health != "healthy":
        raise ReleaseManagerError(f"live jason-runtime is not healthy: {health or 'unknown'}")
    return {
        "revision": revision,
        "image_id": str(raw["Image"]),
        "inspect": raw,
    }


def live_mcp() -> dict[str, Any]:
    raw = json.loads(output(["docker", "inspect", "jason-mcp-pilot"]))[0]
    labels = raw.get("Config", {}).get("Labels") or {}
    revision = str(
        labels.get("com.teamaot.jason.source_revision") or ""
    ).casefold()
    if not SHA.fullmatch(revision):
        raise ReleaseManagerError(
            "live jason-mcp-pilot source revision is not an exact SHA"
        )
    if str(raw.get("State", {}).get("Status") or "") != "running":
        raise ReleaseManagerError("live jason-mcp-pilot is not running")
    return {
        "revision": revision,
        "image_id": str(raw["Image"]),
        "inspect": raw,
    }


def live_production_alignment(candidate_sha: str) -> dict[str, Any]:
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    runtime = live_runtime()
    mcp = live_mcp()
    mcp_revision = str(mcp["revision"])

    current_release = Path("/opt/jason/current").resolve()
    host_revision = current_release.name.casefold()
    if not SHA.fullmatch(host_revision):
        raise ReleaseManagerError("/opt/jason/current does not resolve to an exact SHA release")

    observed = {
        "runtime_revision": runtime["revision"],
        "mcp_revision": mcp_revision,
        "host_revision": host_revision,
        "host_release": str(current_release),
    }
    mismatches = [
        f"{name}={value}"
        for name, value in (
            ("runtime", observed["runtime_revision"]),
            ("mcp", observed["mcp_revision"]),
            ("host", observed["host_revision"]),
        )
        if value != candidate_sha
    ]
    if mismatches:
        raise ReleaseManagerError(
            "production alignment mismatch for candidate "
            + candidate_sha
            + ": "
            + ", ".join(mismatches)
        )
    return observed


def wait_live_runtime_for_recovery(
    candidate_sha: str, recovery_context: Mapping[str, Any],
    attempts: int = 30, interval_seconds: int = 2,
) -> dict[str, Any]:
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    profile_id = str(recovery_context.get("profile_id") or "")
    for _ in range(attempts):
        raw = live_runtime_unchecked_health()
        if raw["revision"] != candidate_sha:
            time.sleep(interval_seconds)
            continue
        health = str(((raw.get("inspect") or {}).get("State", {}).get("Health") or {}).get("Status") or "")
        if health == "healthy":
            return live_runtime()
        if profile_id == "provider_identity_and_authority_recovery" and health == "unhealthy":
            _verify_recovery_runtime_health(
                raw, {"runtime_health": dict(recovery_context.get("runtime_health") or {})}
            )
            return raw
        time.sleep(interval_seconds)
    raise ReleaseManagerError("candidate runtime did not reach reviewed healthy/recovery state")


def wait_live_runtime(attempts: int = 30, interval_seconds: int = 2) -> dict[str, Any]:
    last_health = "unknown"
    for _ in range(attempts):
        raw = json.loads(output(["docker", "inspect", "jason-runtime"]))[0]
        health = str((raw.get("State", {}).get("Health") or {}).get("Status") or "")
        last_health = health or "unknown"
        if health == "healthy":
            return live_runtime()
        if health == "unhealthy":
            break
        time.sleep(interval_seconds)
    raise ReleaseManagerError(
        f"live jason-runtime did not become healthy: {last_health}"
    )


def verify_candidate_on_main(repo: Path, candidate_sha: str) -> None:
    run(["git", "fetch", "--no-tags", "origin", "main"], cwd=repo)
    run(["git", "cat-file", "-e", f"{candidate_sha}^{{commit}}"], cwd=repo)
    completed = subprocess.run(
        ["git", "merge-base", "--is-ancestor", candidate_sha, "origin/main"],
        cwd=repo,
        check=False,
    )
    if completed.returncode != 0:
        raise ReleaseManagerError("candidate SHA is not reachable from protected main")


def changed_files(repo: Path, rollback_sha: str, candidate_sha: str) -> list[str]:
    text = output(
        ["git", "diff", "--name-only", f"{rollback_sha}..{candidate_sha}"],
        cwd=repo,
    )
    return sorted(line.strip() for line in text.splitlines() if line.strip())


def required_checks(repo: Path) -> list[str]:
    config = json.loads(
        (repo / "config" / "development-release-coordinator.json").read_text(
            encoding="utf-8"
        )
    )
    return list(config.get("required_checks") or [])


def github_checks(candidate_sha: str, required: list[str]) -> dict[str, Any]:
    latest: dict[str, dict[str, Any]] = {}
    # GitHub returns only 30 check runs by default. Busy merge SHAs can exceed
    # that easily (reruns/classifiers included), so required protected checks
    # may otherwise be falsely reported as missing. Traverse a bounded set of
    # 100-item pages and retain the newest run for each check name.
    for page in range(1, 11):
        url = (
            "https://api.github.com/repos/al-teamaot-com/jason/commits/"
            + candidate_sha
            + f"/check-runs?per_page=100&page={page}"
        )
        # Use the host's authenticated, read-only GitHub CLI rather than
        # anonymous REST requests, which are constrained by shared IP rate limits.
        endpoint = url.removeprefix("https://api.github.com/")
        payload = json.loads(output([
            "gh", "api", "-H", "Accept: application/vnd.github+json",
            "-H", "X-GitHub-Api-Version: 2022-11-28", endpoint,
        ]))
        items = payload.get("check_runs") or []
        for item in items:
            name = str(item.get("name") or "")
            if name and (name not in latest or int(item.get("id", 0)) > int(latest[name].get("id", 0))):
                latest[name] = item
        if len(items) < 100:
            break
    else:
        raise ReleaseManagerError("GitHub check-run pagination exceeded bounded limit")
    failures = []
    for name in required:
        item = latest.get(name)
        if item is None:
            failures.append(name + ":missing")
        elif item.get("status") != "completed":
            failures.append(name + ":pending")
        elif item.get("conclusion") != "success":
            failures.append(name + ":" + str(item.get("conclusion")))
    return {
        "passed": not failures,
        "required": required,
        "failures": failures,
    }


def image_id(image: str) -> str:
    return output(["docker", "image", "inspect", image, "--format", "{{.Id}}"])


def worktree(repo: Path, state_root: Path, candidate_sha: str) -> Path:
    """Create a fresh, exact-SHA release worktree without deleting old ones.

    A previous deployment attempt may leave Git worktree registration behind.
    Reusing the same SHA-named path can then produce git exit 128 even when
    its directory was removed. Never blindly rmtree an existing checkout:
    every attempt receives a fresh, scoped worktree identity and Git owns
    its cleanup through remove_worktree().
    """
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    root = state_root / "worktrees"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root.is_symlink() or not root.is_dir():
        raise ReleaseManagerError("release worktree root is not a real directory")
    path = root / f"{candidate_sha}-{uuid4().hex[:12]}"
    if path.exists() or path.is_symlink():
        raise ReleaseManagerError("release worktree attempt path already exists")
    try:
        run(["git", "worktree", "add", "--detach", str(path), candidate_sha], cwd=repo)
    except subprocess.CalledProcessError as exc:
        detail = (str(exc.stdout or "")[-600:]).strip()
        raise ReleaseManagerError(
            "immutable release worktree materialization failed before production mutation: "
            + (detail or f"git exit {exc.returncode}")
        ) from exc
    return path


def remove_worktree(repo: Path, path: Path) -> None:
    subprocess.run(
        ["git", "worktree", "remove", "--force", str(path)],
        cwd=repo,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


def build_candidate(repo: Path, state_root: Path, candidate_sha: str) -> tuple[str, str]:
    path = worktree(repo, state_root, candidate_sha)
    # A concurrent retry must not retag an immutable recorded image.
    tag = f"jason-runtime:release-{candidate_sha[:12]}-{secrets.token_hex(6)}"
    try:
        run(
            [
                "docker", "build",
                "--label", f"org.opencontainers.image.revision={candidate_sha}",
                "--label", f"com.teamaot.jason.source_revision={candidate_sha}",
                "-t", tag,
                "-f", str(path / "infrastructure" / "jason-runtime" / "Dockerfile"),
                str(path),
            ]
        )
        # A Docker build can succeed even when a restrictive Git release
        # worktree leaves Python sources root-only in the resulting image.
        # Test the exact built artifact as the production UID/GID before a
        # preproduction state copy. No network, state mounts, secrets, or
        # provider connectors are available to this import-only smoke.
        run([
            "timeout", "--signal=TERM", "--kill-after=5s", "45s",
            "docker", "run", "--rm", "--pull", "never",
            "--network", "none", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--pids-limit", "64", "--memory", "256m",
            "--user", "1000:1000", "--entrypoint", "python", tag,
            "-c", "from usage_ledger.ledger import SQLiteUsageLedger; import jason_runtime.main",
        ])
        return tag, image_id(tag)
    finally:
        remove_worktree(repo, path)


COORDINATED_COMPONENT_READBACK = Path(
    "/etc/jason-owner-release/coordinated-readback/component.json"
)
COORDINATED_HOST_CURRENT = Path("/opt/jason/current")


def _root_custodied_component_readback() -> dict[str, Any] | None:
    """Existing Root-authored, public *readback*, never an approval credential."""
    path = COORDINATED_COMPONENT_READBACK
    if not path.exists() and not path.is_symlink():
        return None
    for p in (path, *path.parents):
        info = p.lstat()
        if (info.st_uid != 0 or info.st_gid != 0 or
                stat.S_IMODE(info.st_mode) & 0o022 or
                (not stat.S_ISREG(info.st_mode) if p == path
                 else not stat.S_ISDIR(info.st_mode))):
            raise ReleaseManagerError("coordinated MCP Root readback custody mismatch")
    if path.stat().st_size > 16_384:
        raise ReleaseManagerError("coordinated MCP Root readback exceeds bounded size")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ReleaseManagerError("coordinated MCP Root readback is invalid") from exc
    return value


def _verified_scoped_mcp_base(
    state_root: Path, control: Mapping[str, Any],
) -> tuple[str, str] | None:
    """Reuse independent component release authority; never infer one common SHA.

    This is a preproduction *image-tag* operation only. Root's separately
    installed release controller still owns admission, Owner approval, live
    container promotion, verification, and rollback.
    """
    if Path(state_root) != DEFAULT_STATE:
        return None
    receipt = _root_custodied_component_readback()
    if receipt is None:
        return None
    expected = {
        "schema_version", "status", "host_revision", "release_id",
        "scope_sha256", "manifest_sha256", "release_policy_sha256",
        "components",
    }
    if not isinstance(receipt, dict) or set(receipt) != expected:
        raise ReleaseManagerError("coordinated MCP Root readback schema drift")
    if (receipt["schema_version"] != "3.0"
            or receipt["status"] != "verified_component_release"
            or not re.fullmatch(r"release-[0-9a-f]{16}", str(receipt["release_id"]))):
        raise ReleaseManagerError("coordinated MCP Root release not accepted")
    for name in ("scope_sha256", "manifest_sha256", "release_policy_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", str(receipt[name])):
            raise ReleaseManagerError("coordinated MCP signed digest malformed")
    anchor = str(receipt["host_revision"])
    last_good = ((control.get("last_known_good") or {}).get("manifest") or {})
    breaker = control.get("circuit_breaker") or {}
    if (not SHA.fullmatch(anchor)
            or COORDINATED_HOST_CURRENT.resolve(strict=True).name != anchor
            or last_good.get("revision") != anchor
            or last_good.get("complete") is not True
            or last_good.get("mobile_release_approval_mode") != "owner_reviewed"
            or breaker.get("state") != "closed"
            or breaker.get("revalidated_revision") != anchor):
        raise ReleaseManagerError(
            "coordinated MCP base denied by Root breaker or host anchor"
        )
    components = receipt["components"]
    required = ("jason-runtime", "jason-mcp-pilot", "jason-teams-gateway")
    if not isinstance(components, dict) or set(components) != set(required):
        raise ReleaseManagerError("coordinated MCP component scope drift")
    for name in required:
        accepted = components[name]
        if not isinstance(accepted, dict) or set(accepted) != {
            "container_id", "image_id", "revision",
        }:
            raise ReleaseManagerError("coordinated MCP component record malformed")
        if (not SHA.fullmatch(str(accepted["revision"]))
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(accepted["image_id"]))
                or not re.fullmatch(r"[0-9a-f]{64}", str(accepted["container_id"]))):
            raise ReleaseManagerError("coordinated MCP component identity malformed")
        row = json.loads(output(["docker", "inspect", "--type", "container", name]))
        if len(row) != 1:
            raise ReleaseManagerError("coordinated MCP live component unavailable")
        live = row[0]
        labels = (live.get("Config") or {}).get("Labels") or {}
        health = ((live.get("State") or {}).get("Health") or {}).get("Status")
        if (live.get("Id") != accepted["container_id"]
                or live.get("Image") != accepted["image_id"]
                or live.get("Name") != "/" + name
                or (live.get("State") or {}).get("Running") is not True
                or health not in (None, "healthy")
                or labels.get("org.opencontainers.image.revision") != accepted["revision"]
                or labels.get("com.teamaot.jason.source_revision") != accepted["revision"]):
            raise ReleaseManagerError("coordinated MCP signed component differs from live")
        if image_id(accepted["image_id"]) != accepted["image_id"]:
            raise ReleaseManagerError("coordinated MCP pinned image missing")
    mcp = components["jason-mcp-pilot"]
    digest = mcp["image_id"]
    tag = f"jason-mcp:attested-component-{mcp['revision'][:12]}-{digest[7:19]}"
    try:
        existing = image_id(tag)
    except subprocess.CalledProcessError:
        existing = ""
    if existing and existing != digest:
        raise ReleaseManagerError("coordinated MCP builder base tag was substituted")
    if not existing:
        run(["docker", "tag", digest, tag])
    if image_id(tag) != digest:
        raise ReleaseManagerError("coordinated MCP builder base tag readback mismatch")
    return tag, digest


def verified_mcp_preproduction_base(state_root: Path) -> tuple[str, str]:
    """Prefer pinned historical base; otherwise use root-attested current LKG.

    The historical generic image was lost during incident cleanup. Retagging
    any random or mutable 'rollback-current' image as that historical base
    would counterfeit the production artifact digest. Instead, a first-cutover
    build may *explicitly* use a different, immutable root-attested LKG image,
    recorded as the distinct MCP base digest in its new release manifest.
    The fallback cannot be used until the independent root breaker is closed.
    """
    canonical = "jason-mcp:generic-governed-8f1e864947a2"
    canonical_expected = "sha256:d709ca54b66d41e22bd1f67782cd5f6d681c4337bffb359b632523762a27788a"
    try:
        canonical_observed = image_id(canonical)
    except subprocess.CalledProcessError:
        canonical_observed = ""
    if canonical_observed:
        if canonical_observed != canonical_expected:
            raise ReleaseManagerError("historical MCP base tag differs from pinned immutable digest")
        return canonical, canonical_observed
    known_sha = "c43e88e072c0b35c5b342d5e712fe34565b3e0cd"
    known_image = "sha256:013c3f6dc5ef566978960f026b475264c0e358fe3c8e86564986b017bcc3449d"
    known_runtime = "sha256:66606ecec03a094ac9de2dc794a6c063698f2e6e6d088e890fabbb479e0b18d7"
    control = _read_protected_snapshot(state_root, "production-control-state.json")
    breaker = control.get("circuit_breaker") or {}
    root_lkg = ((control.get("last_known_good") or {}).get("manifest") or {})
    if (breaker.get("state") != "closed"
            or root_lkg.get("complete") is not True):
        raise ReleaseManagerError("missing MCP builder base and no root-attested V2 recovery base")
    coordinated = _verified_scoped_mcp_base(state_root, control)
    if coordinated is not None:
        return coordinated

    # Normal releases after the Teams-free cutover no longer have V2 as the
    # production LKG. Take the *exact digest* and source revision from root's
    # independently validated, closed-breaker production manifest; never a
    # mutable Docker 'production' tag or an arbitrary image offered by a user.
    if root_lkg.get("revision") != known_sha:
        revision = str(root_lkg.get("revision") or "")
        mcp_digest = str(root_lkg.get("mcp_image_id") or "")
        runtime_digest = str(root_lkg.get("runtime_image_id") or "")
        if (not re.fullmatch(r"[0-9a-f]{40}", revision)
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", mcp_digest)
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", runtime_digest)
                or breaker.get("revalidated_revision") != revision
                or root_lkg.get("mobile_release_approval_mode") != "owner_reviewed"):
            raise ReleaseManagerError(
                "missing MCP builder base and no root-attested current production base"
            )
        alignment = live_production_alignment(revision)
        mcp = live_mcp()
        runtime = live_runtime()
        if (alignment["mcp_revision"] != revision
                or alignment["runtime_revision"] != revision
                or mcp["image_id"] != mcp_digest
                or runtime["image_id"] != runtime_digest
                or image_id(mcp_digest) != mcp_digest
                or image_id(runtime_digest) != runtime_digest):
            raise ReleaseManagerError(
                "root-attested current MCP base differs from live production"
            )
        exact_tag = f"jason-mcp:attested-lkg-{revision[:12]}-{mcp_digest[7:19]}"
        try:
            tagged = image_id(exact_tag)
        except subprocess.CalledProcessError:
            tagged = ""
        if tagged and tagged != mcp_digest:
            raise ReleaseManagerError("immutable current MCP base tag was replaced")
        if not tagged:
            # Adds one non-production label only. Does not stop services,
            # retag the running image or write to root's protected LKG.
            run(["docker", "tag", mcp_digest, exact_tag])
        if image_id(exact_tag) != mcp_digest:
            raise ReleaseManagerError("current MCP base image tag readback mismatch")
        return exact_tag, mcp_digest

    if (root_lkg.get("mcp_image_id") != known_image
            or root_lkg.get("runtime_image_id") != known_runtime):
        raise ReleaseManagerError("missing MCP builder base and no root-attested V2 recovery base")
    alignment = live_production_alignment(known_sha)
    live = live_mcp()
    current_runtime = live_runtime()
    if (alignment["mcp_revision"] != known_sha
            or live["image_id"] != known_image
            or current_runtime["image_id"] != known_runtime
            or image_id(known_image) != known_image):
        raise ReleaseManagerError("root-attested recovery base differs from live immutable V2 MCP")
    recovery = "jason-mcp:attested-v2-c43e88e072c0-013c3f6dc5ef"
    try:
        existing = image_id(recovery)
    except subprocess.CalledProcessError:
        existing = ""
    if existing and existing != known_image:
        raise ReleaseManagerError("immutable MCP recovery base tag was replaced")
    if not existing:
        # Non-production Docker tag only, no container or provider mutation.
        run(["docker", "tag", known_image, recovery])
    if image_id(recovery) != known_image:
        raise ReleaseManagerError("MCP recovery base tag readback mismatch")
    return recovery, known_image


def build_mcp_candidate(
    repo: Path,
    state_root: Path,
    candidate_sha: str,
) -> tuple[str, str, str]:
    # The existing release path can opt into the same isolated artifact
    # handoff. When not configured, preserve its historical behavior.
    isolated = os.environ.get("JASON_MCP_BUILDER_DOCKER_HOST", "")
    if isolated:
        ready = prepare_isolated_mcp_artifact(repo, state_root, candidate_sha, isolated)
        return (ready["candidate_image_tag"], ready["candidate_image_digest"],
                ready["base_image_digest"])
    path = worktree(repo, state_root, candidate_sha)
    # Match runtime build isolation so MCP retries cannot retag accepted evidence.
    tag = f"jason-mcp:release-{candidate_sha[:12]}-{secrets.token_hex(6)}"
    try:
        # The default historical base is immutable; an incident-specific
        # attested V2 fallback carries its *real* distinct image ID in manifest.
        base, base_id = verified_mcp_preproduction_base(state_root)
        run(
            [
                "docker", "build",
                "--pull=false",
                "--build-arg", f"BASE_IMAGE={base}",
                "--label", f"org.opencontainers.image.revision={candidate_sha}",
                "--label", f"com.teamaot.jason.source_revision={candidate_sha}",
                "-t", tag,
                "-f", str(path / "infrastructure" / "jason-mcp" / "Dockerfile"),
                str(path),
            ]
        )
        return tag, image_id(tag), base_id
    finally:
        remove_worktree(repo, path)


# This optional, explicitly selected artifact preparation runs only on the
# already connected rootless builder. It never grants Root stage or Owner
# promotion authority, and leaves the normal production runner unchanged.
PRODUCTION_DOCKER_HOST = "unix:///var/run/docker.sock"


def _checked_isolated_mcp_builder(host: str) -> str:
    if os.geteuid() == 0 or not host.startswith("unix:///"):
        raise ReleaseManagerError("MCP isolated builder requires an unprivileged local socket")
    path = Path(host[len("unix://"):])
    parent = Path(f"/run/user/{os.getuid()}")
    if path.parent != parent or path.is_symlink() or not path.name:
        raise ReleaseManagerError("MCP builder socket must reside directly in the user runtime")
    try:
        info = path.lstat()
        directory = parent.lstat()
    except OSError as exc:
        raise ReleaseManagerError("MCP isolated builder socket is unavailable") from exc
    if (not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid()
            or not stat.S_ISDIR(directory.st_mode)
            or directory.st_uid != os.getuid() or directory.st_mode & 0o077):
        raise ReleaseManagerError("MCP isolated builder socket custody invalid")
    try:
        daemon = json.loads(run(
            ["docker", "--host", host, "info", "--format", "{{json .}}"],
            timeout=30,
        ))
    except (ValueError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ReleaseManagerError("MCP isolated builder daemon attestation failed") from exc
    root = daemon.get("DockerRootDir")
    if (not isinstance(root, str) or not Path(root).is_absolute()
            or not Path(root).resolve().is_relative_to(Path.home().resolve())
            or "name=rootless" not in daemon.get("SecurityOptions", [])):
        raise ReleaseManagerError("MCP isolated builder is not a verified rootless daemon")
    return host


def _docker_image_digest(host: str, image: str) -> str:
    return run([
        "docker", "--host", host, "image", "inspect", image,
        "--format", "{{.Id}}",
    ], timeout=45)


def _transfer_verified_mcp_image(
    source_host: str, target_host: str, image: str, digest: str,
) -> None:
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ReleaseManagerError("MCP transfer requires exact image digest")
    if _docker_image_digest(source_host, image) != digest:
        raise ReleaseManagerError("MCP transfer source image identity mismatch")
    try:
        observed = _docker_image_digest(target_host, image)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        observed = ""
    if observed and observed != digest:
        raise ReleaseManagerError("MCP destination tag was already occupied")
    if not observed:
        # Stream directly, without temporary image files or shell pipelines.
        # Source uses only docker save; destination only docker load.
        with tempfile.TemporaryFile() as errors:
            producer = subprocess.Popen(
                ["docker", "--host", source_host, "image", "save", image],
                stdout=subprocess.PIPE, stderr=errors,
            )
            try:
                consumer = subprocess.Popen(
                    ["docker", "--host", target_host, "image", "load"],
                    stdin=producer.stdout, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                )
                assert producer.stdout is not None
                producer.stdout.close()
                try:
                    consumer.communicate(timeout=1200)
                    producer.wait(timeout=60)
                except subprocess.TimeoutExpired as exc:
                    consumer.kill()
                    producer.kill()
                    consumer.communicate()
                    producer.wait()
                    raise ReleaseManagerError("MCP image transfer timed out") from exc
                if consumer.returncode or producer.returncode:
                    raise ReleaseManagerError("MCP image transfer was not successful")
            except BaseException:
                if producer.poll() is None:
                    producer.kill()
                    producer.wait()
                raise
    if _docker_image_digest(target_host, image) != digest:
        raise ReleaseManagerError("MCP transferred image digest does not match")


def prepare_isolated_mcp_artifact(
    repo: Path, state_root: Path, candidate_sha: str, builder_host: str,
) -> dict[str, Any]:
    """Prepare an exact MCP image; Root review, stage and Teams approval stay separate."""
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    host = _checked_isolated_mcp_builder(builder_host)
    # The existing Root-attested MCP baseline must be read from the accepted
    # production daemon, never from an ambient DOCKER_HOST or a mutable tag.
    if os.environ.get("DOCKER_HOST", PRODUCTION_DOCKER_HOST) != PRODUCTION_DOCKER_HOST:
        raise ReleaseManagerError("ambient Docker daemon cannot select the MCP baseline")
    path = worktree(repo, state_root, candidate_sha)
    tag = f"jason-mcp:release-{candidate_sha[:12]}-{secrets.token_hex(6)}"
    try:
        base, base_digest = verified_mcp_preproduction_base(state_root)
        _transfer_verified_mcp_image(PRODUCTION_DOCKER_HOST, host, base, base_digest)
        try:
            _docker_image_digest(host, tag)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            pass
        else:
            raise ReleaseManagerError("MCP isolated candidate tag already exists")
        run([
            "docker", "--host", host, "build", "--pull=false",
            "--network", "host", "--build-arg", f"BASE_IMAGE={base}",
            "--label", f"org.opencontainers.image.revision={candidate_sha}",
            "--label", f"com.teamaot.jason.source_revision={candidate_sha}",
            "-t", tag, "-f",
            str(path / "infrastructure" / "jason-mcp" / "Dockerfile"),
            str(path),
        ], timeout=1800)
        digest = _docker_image_digest(host, tag)
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ReleaseManagerError("MCP isolated image digest invalid")
        run([
            "docker", "--host", host, "run", "--rm", "--pull", "never",
            "--network", "none", "--read-only", "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges", "--pids-limit", "64",
            "--user", "1000:1000", "--entrypoint", "python", tag, "-B",
            "-c", "import jason_mcp.server, jason_mcp.release_approval_request",
        ], timeout=90)
        labels = json.loads(run([
            "docker", "--host", host, "image", "inspect", tag,
            "--format", "{{json .Config.Labels}}",
        ], timeout=45))
        if any(labels.get(field) != candidate_sha for field in (
            "org.opencontainers.image.revision",
            "com.teamaot.jason.source_revision",
        )):
            raise ReleaseManagerError("MCP isolated source labels mismatch")
        _transfer_verified_mcp_image(host, PRODUCTION_DOCKER_HOST, tag, digest)
        return {
            "status": "isolated_mcp_artifact_staged_not_release_eligible",
            "candidate_sha": candidate_sha,
            "base_image_digest": base_digest,
            "candidate_image_digest": digest,
            "candidate_image_tag": tag,
            "root_stage_required": True,
            "signed_teams_approval_required": True,
            "production_container_modified": False,
        }
    finally:
        remove_worktree(repo, path)



# A reviewed release intent is a private, immutable input to the *existing*
# rootless image builder and Root coordinated stage. It grants no production
# authority: only the separate signed Teams Root objective can promote.
COORDINATED_OFFER_DIRECTORY = Path(
    "/var/lib/jason/authority/scoped-backport-release/offers"
)


def _coordinated_digest(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(json.dumps(
        dict(payload), sort_keys=True, separators=(",", ":"),
        allow_nan=False, ensure_ascii=False,
    ).encode("utf-8")).hexdigest()


def _review_mcp_offer_source(
    repo: Path, manifest: dict[str, Any], profile: dict[str, Any],
) -> dict[str, Any]:
    """Use the already installed, Root-pinned coordinated source verifier."""
    code = (
        "import json,sys;from pathlib import Path;"
        "sys.path.insert(0,'/usr/local/lib/jason/scoped-backport');"
        "from tools.scoped_backport_coordinated import source_admission;"
        "d=json.load(sys.stdin);"
        "print(json.dumps(source_admission(Path(sys.argv[1]),"
        "d['manifest'],d['profile']),sort_keys=True))"
    )
    result = subprocess.run(
        ["/usr/bin/python3", "-I", "-B", "-c", code, str(repo)],
        input=json.dumps({"manifest": manifest, "profile": profile}),
        text=True, capture_output=True, timeout=120, check=False,
    )
    if result.returncode:
        raise ReleaseManagerError(
            "reviewed MCP offer failed installed coordinated source admission"
        )
    try:
        admission = json.loads(result.stdout)
    except (ValueError, TypeError) as exc:
        raise ReleaseManagerError("native MCP source readback invalid") from exc
    if (admission.get("status") != "coordinated_source_admitted_not_production_eligible"
            or admission.get("scope_sha256") != manifest["scope_sha256"]
            or admission.get("manifest_sha256") != _coordinated_digest(manifest)):
        raise ReleaseManagerError("reviewed MCP source evidence was not exact")
    return admission


def _hydrated_mcp_offer(
    template: Mapping[str, Any], profile: Mapping[str, Any], image: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fill only the digest fields that cannot exist before an image build."""
    if (not re.fullmatch(r"sha256:[0-9a-f]{64}", image)
            or not isinstance(template, Mapping)
            or not isinstance(profile, Mapping)):
        raise ReleaseManagerError("reviewed MCP image/template invalid")
    m = json.loads(json.dumps(template))
    p = json.loads(json.dumps(profile))
    targets = m.get("targets")
    if (set(m) != {
            "candidate_sha", "profile", "projections", "protected_main_sha",
            "protected_services", "provider_writes_allowed", "release_id",
            "release_policy_sha256", "repository", "reviewed_feature_sha",
            "rollback_sha", "schema_version", "scope_sha256",
            "standing_authority", "targets",
        } or m.get("schema_version") != "3.0"
            or m.get("provider_writes_allowed") is not False
            or m.get("standing_authority") is not False
            or not isinstance(targets, list) or len(targets) != 1
            or targets[0].get("name") != "jason-mcp-pilot"
            or not (m["scope_sha256"] is None
                    and targets[0].get("candidate_image") is None)
            or set(p) != {
                "allowed_targets", "manifest_sha256", "preserve_release_policy",
                "profile", "root_signed_approval_required", "schema_version",
            } or p.get("manifest_sha256") is not None
            or p.get("allowed_targets") != ["jason-mcp-pilot"]
            or p.get("preserve_release_policy") is not True
            or p.get("root_signed_approval_required") is not True
            or p.get("schema_version") != "3.0"
            or p.get("profile") != m.get("profile")):
        raise ReleaseManagerError("MCP-only reviewed intent scope invalid")
    targets[0]["candidate_image"] = image
    m["scope_sha256"] = _coordinated_digest({
        k: v for k, v in m.items() if k != "scope_sha256"
    })
    p["manifest_sha256"] = _coordinated_digest(m)
    return m, p


def _private_mcp_offer(path: Path, *, expected_fields: set[str]) -> dict[str, Any]:
    base = COORDINATED_OFFER_DIRECTORY
    try:
        b, f = base.lstat(), path.lstat()
    except OSError as exc:
        raise ReleaseManagerError("MCP reviewed intent/offer absent") from exc
    if (base.is_symlink() or path.is_symlink()
            or not stat.S_ISDIR(b.st_mode) or not stat.S_ISREG(f.st_mode)
            or b.st_uid != os.getuid() or f.st_uid != os.getuid()
            or stat.S_IMODE(b.st_mode) != 0o700
            or stat.S_IMODE(f.st_mode) != 0o600
            or f.st_size > 65536):
        raise ReleaseManagerError("MCP reviewed offer custody invalid")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or set(value) != expected_fields:
        raise ReleaseManagerError("MCP reviewed offer schema invalid")
    return value


def _publish_exact_mcp_offer(path: Path, payload: dict[str, Any]) -> None:
    base = COORDINATED_OFFER_DIRECTORY
    b = base.lstat()
    if (base.is_symlink() or not stat.S_ISDIR(b.st_mode)
            or b.st_uid != os.getuid() or stat.S_IMODE(b.st_mode) != 0o700):
        raise ReleaseManagerError("MCP reviewed offer directory custody invalid")
    raw = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode()
    if len(raw) > 65536:
        raise ReleaseManagerError("MCP reviewed offer exceeds size limit")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        dir_fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _coordinated_current_mcp() -> dict[str, str]:
    # Explicit production read-only host selection; the ambient Docker
    # context on Jason can point to an unavailable rootless socket.
    items = json.loads(run([
        "docker", "--host", PRODUCTION_DOCKER_HOST,
        "inspect", "jason-mcp-pilot",
    ], timeout=45))
    if not isinstance(items, list) or len(items) != 1:
        raise ReleaseManagerError("native MCP live baseline missing")
    value = items[0]
    labels = (value.get("Config") or {}).get("Labels") or {}
    revision = labels.get("com.teamaot.jason.source_revision")
    if (not re.fullmatch(r"[0-9a-f]{40}", str(revision))
            or value.get("State", {}).get("Status") != "running"
            or not re.fullmatch(r"[0-9a-f]{64}", str(value.get("Id") or ""))
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(value.get("Image") or ""))):
        raise ReleaseManagerError("native MCP live identity invalid")
    return {"revision": revision, "image_id": value["Image"],
            "container_id": value["Id"]}


def stage_reviewed_mcp_intent(
    repo: Path, state_root: Path, release_id: str, builder_host: str,
) -> dict[str, Any]:
    """One prepared review -> existing builder -> Root stage -> original Teams issuer."""
    if (os.geteuid() == 0 or not re.fullmatch(r"release-[0-9a-f]{16}", release_id)):
        raise ReleaseManagerError("exact unprivileged MCP release ID required")
    intent = _private_mcp_offer(
        COORDINATED_OFFER_DIRECTORY / (release_id + ".intent.json"),
        expected_fields={"schema_version", "manifest", "profile", "review_source_sha", "builder_host"},
    )
    if (intent["schema_version"] != "1.0"
            or not re.fullmatch(r"[0-9a-f]{40}", str(intent["review_source_sha"]))
            or not isinstance(intent["builder_host"], str)
            or not intent["builder_host"].startswith("unix:///")
            or (builder_host and builder_host != intent["builder_host"])
            or not isinstance(intent["manifest"], dict)
            or not isinstance(intent["profile"], dict)):
        raise ReleaseManagerError("MCP reviewed source intent malformed")
    builder_host = intent["builder_host"]
    template = intent["manifest"]
    if template.get("release_id") != release_id:
        raise ReleaseManagerError("MCP reviewed source identity changed")
    # Source checks are completed BEFORE any image export, build or cache change.
    placeholder = "sha256:" + "0" * 64
    projected, review_profile = _hydrated_mcp_offer(
        template, intent["profile"], placeholder,
    )
    _review_mcp_offer_source(repo, projected, review_profile)
    target = template["targets"][0]
    live = _coordinated_current_mcp()
    if (live["revision"] != target["rollback_revision"]
            or live["image_id"] != target["rollback_image"]
            or live["container_id"] != target["rollback_container_id"]):
        raise ReleaseManagerError("MCP source intent rollback baseline is stale")
    offer_path = COORDINATED_OFFER_DIRECTORY / (release_id + ".json")
    if offer_path.exists() or offer_path.is_symlink():
        offer = _private_mcp_offer(
            offer_path,
            expected_fields={"schema_version", "manifest", "profile", "review_source_sha"},
        )
        manifest = offer["manifest"]
        profile = offer["profile"]
        if (offer["schema_version"] != "3.0"
                or offer["review_source_sha"] != intent["review_source_sha"]
                or {k: v for k, v in manifest.items() if k not in ("targets", "scope_sha256")}
                   != {k: v for k, v in projected.items() if k not in ("targets", "scope_sha256")}
                or len(manifest.get("targets", [])) != 1
                or {k: v for k, v in manifest["targets"][0].items() if k != "candidate_image"}
                   != {k: v for k, v in projected["targets"][0].items() if k != "candidate_image"}):
            raise ReleaseManagerError("historical MCP offer conflicts with exact source intent")
        digest = manifest["targets"][0]["candidate_image"]
        m, p = _hydrated_mcp_offer(template, intent["profile"], digest)
        if manifest != m or profile != p:
            raise ReleaseManagerError("historical MCP offer immutable digest mismatch")
        _review_mcp_offer_source(repo, m, p)
    else:
        host = _checked_isolated_mcp_builder(builder_host)
        candidate = prepare_isolated_mcp_artifact(
            repo, state_root, template["candidate_sha"], host,
        )
        digest = candidate["candidate_image_digest"]
        m, p = _hydrated_mcp_offer(template, intent["profile"], digest)
        _review_mcp_offer_source(repo, m, p)
        _publish_exact_mcp_offer(offer_path, {
            "schema_version": "3.0", "manifest": m, "profile": p,
            "review_source_sha": intent["review_source_sha"],
        })
    # Only the already-installed Root handler decides eligibility.
    native = json.loads(run([
        "/usr/bin/sudo", "-n", "-u", "jason-admin", "/usr/bin/sudo",
        "-n", "/usr/bin/python3", "-I", "-B",
        "/usr/local/lib/jason/scoped-backport/tools/scoped_backport_coordinated_root.py",
        "stage", "--release-id", release_id,
    ], timeout=300))
    if (native.get("status") != "native_coordinated_eligible_not_approved"
            or native.get("scope_sha256") != m["scope_sha256"]
            or native.get("candidate_sha") != m["candidate_sha"]
            or native.get("owner_approval_recorded") is not False):
        raise ReleaseManagerError("Root did not stage exact MCP source intent")
    # This original issuer enforces Root's private offer, identity, signed
    # approval policy, exact plan, owner channel and one-use proof.
    rid = hashlib.sha256(("mcp-reviewed-intent:" + m["scope_sha256"]).encode()).hexdigest()[:32]
    issued = json.loads(run([
        "docker", "--host", PRODUCTION_DOCKER_HOST,
        "exec", "jason-runtime", "python", "-B", "-m",
        "jason_runtime.native_objective_issuance",
        "--component", "coordinated-release",
        "--scope-sha256", m["scope_sha256"],
        "--request-id", rid,
    ], timeout=150))
    if (issued.get("approval_id") != "planapproval-objective-" + rid
            or issued.get("status") not in ("awaiting_approval", "completed")
            or issued.get("delivered") is not True):
        raise ReleaseManagerError("original signed Teams issuer did not confirm MCP card")
    return {
        "status": "root_staged_waiting_for_original_signed_teams",
        "release_id": release_id, "candidate_sha": m["candidate_sha"],
        "candidate_image_digest": digest,
        "scope_sha256": m["scope_sha256"],
        "approval_id": issued["approval_id"],
        "production_container_modified": False,
        "provider_writes": False,
        "host_image_cache_staged": True,
        "owner_approval_recorded": False,
    }



def user_systemd_env() -> dict[str, str]:
    env = os.environ.copy()
    uid = os.getuid()
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{uid}")
    env.setdefault(
        "DBUS_SESSION_BUS_ADDRESS",
        f"unix:path=/run/user/{uid}/bus",
    )
    return env


def require_host_reconciler_ready(state_root: Path) -> None:
    root = state_root / "host-reconcile"
    requests = root / "requests"
    results = root / "results"
    if not requests.is_dir() or not results.is_dir():
        raise ReleaseManagerError(
            "root host reconciliation spool is not installed"
        )
    if not os.access(requests, os.W_OK) or not os.access(results, os.R_OK):
        raise ReleaseManagerError(
            "root host reconciliation spool permissions are unavailable"
        )
    replacement = pmv4_e_scheduling_mode()=="replacement"
    worker = (Path("/usr/local/lib/jason/pmv4-e-bootstrap/native/tools/release_host_reconcile_worker.py")
              if replacement else
              Path("/usr/local/lib/jason/release_host_reconcile_worker.py"))
    if not worker.is_file():
        raise ReleaseManagerError("root host reconciliation worker is not installed")
    meta = worker.stat()
    if meta.st_uid != 0 or (meta.st_mode & 0o022):
        raise ReleaseManagerError(
            "root host reconciliation worker ownership/mode is unsafe"
        )
    completed = subprocess.run(
        ["systemctl", "is-active", "jason-pmv4-component-reconcile.path"
         if replacement else "jason-release-host-reconcile.path"],
        env=user_systemd_env(),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if completed.returncode != 0 or completed.stdout.strip() != "active":
        raise ReleaseManagerError(
            "root host reconciliation path unit is not active"
        )



def ensure_managed_host_source_revision(
    source_revision: str,
    *,
    managed_repo: Path = Path("/home/al/.local/lib/jason/engineering-source-repo"),
) -> None:
    """Make the unprivileged Git mirror ready before the root reconcile request.

    Root host reconciliation is deliberately offline. The managed mirror may
    lag protected main even though this release has been built and approved.
    Read first so LKG rollback never depends on network; fetch only when the
    exact source commit and its origin/main ancestry are absent.
    """
    revision = exact_sha(source_revision, "source_revision")
    if managed_repo.is_symlink() or not managed_repo.is_dir():
        raise ReleaseManagerError("managed root host source repository is unavailable")
    prefix = ["git", "-c", f"safe.directory={managed_repo}", "-C", str(managed_repo)]

    def local_ready() -> bool:
        for argv in (
            ["cat-file", "-e", f"{revision}^{{commit}}"],
            ["merge-base", "--is-ancestor", revision, "origin/main"],
        ):
            try:
                check = subprocess.run(
                    prefix + argv, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, check=False, timeout=20,
                )
            except (OSError, subprocess.TimeoutExpired):
                return False
            if check.returncode != 0:
                return False
        return True

    if local_ready():
        return
    try:
        remote = subprocess.run(
            prefix + ["remote", "get-url", "origin"],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            check=False, timeout=15,
        )
        if (remote.returncode != 0 or
                remote.stdout.strip() != "https://github.com/al-teamaot-com/jason.git"):
            raise ReleaseManagerError("managed host source remote is not authoritative")
        refreshed = subprocess.run(
            prefix + ["fetch", "--no-tags", "origin",
                      "refs/heads/main:refs/remotes/origin/main"],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            check=False, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ReleaseManagerError("managed host source mirror refresh unavailable") from exc
    if refreshed.returncode != 0 or not local_ready():
        raise ReleaseManagerError(
            "managed host source mirror lacks the exact candidate after refresh"
        )



def request_host_reconcile(
    state_root: Path,
    source_revision: str,
    *,
    timeout_seconds: float = 4440.0,
) -> dict[str, Any]:
    # A recovery host reconcile may include one bounded 60-minute full SQLite
    # integrity/restore proof plus ordinary service/exporter reconciliation.
    # Keep an absolute finite deadline above the root worker budget but below
    # an unbounded wait; never count a late result as an accepted release.
    source_revision = exact_sha(source_revision, "source_revision")
    require_host_reconciler_ready(state_root)
    # Never enqueue a root request until its immutable source is available.
    ensure_managed_host_source_revision(source_revision)
    request_id = "release-" + source_revision[:12] + "-" + uuid4().hex[:12]
    root = state_root / "host-reconcile"
    request_path = root / "requests" / f"{request_id}.json"
    result_path = root / "results" / f"{request_id}.json"
    atomic_json(
        request_path,
        {
            "request_id": request_id,
            "source_revision": source_revision,
            "requested_at": now(),
            "requested_by": "jason-release-manager",
        },
    )

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if result_path.exists():
            result = json.loads(result_path.read_text(encoding="utf-8"))
            if str(result.get("request_id") or "") != request_id:
                raise ReleaseManagerError(
                    "host reconciliation result request id mismatch"
                )
            if str(result.get("source_revision") or "").casefold() != source_revision:
                raise ReleaseManagerError(
                    "host reconciliation result revision mismatch"
                )
            if result.get("success") is not True:
                raise ReleaseManagerError(
                    "host reconciliation failed: "
                    + str(result.get("detail") or "unknown failure")[:600]
                )
            return result
        time.sleep(0.25)
    raise ReleaseManagerError("host reconciliation result timed out")




def verify_candidate_host_reconciliation_contract(
    deploy_worktree: Path, candidate_sha: str
) -> dict[str, bool]:
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    script = deploy_worktree / "tools" / "reconcile_production_host_services.sh"
    if not script.is_file():
        raise ReleaseManagerError("candidate host reconciliation script is missing")
    text = script.read_text(encoding="utf-8")
    developer_checkout = "/home/al/projects" + "/jason"
    if developer_checkout in text:
        raise ReleaseManagerError(
            "candidate host reconciliation script depends on developer checkout"
        )
    required = (
        'REPO_ROOT="/home/al/.local/lib/jason/engineering-source-repo"',
        'DOCUMENTATION_SOURCE_REPO="/home/al/.local/lib/jason/documentation-source-repo"',
        'DEVELOPER_CHECKOUT_DEPENDENCY=ABSENT',
        'HOST_RECONCILIATION_SCRIPT_SOURCE_REVISION=',
    )
    missing = [item for item in required if item not in text]
    if missing:
        raise ReleaseManagerError(
            "candidate host reconciliation contract is incomplete: " + ",".join(missing)
        )
    return {
        "candidate_script_verified": True,
        "managed_engineering_source_verified": True,
        "managed_documentation_source_verified": True,
        "developer_checkout_absent": True,
    }


def verify_host_reconciliation_evidence(
    host_result: dict[str, Any], candidate_sha: str
) -> dict[str, bool]:
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    detail = str(host_result.get("detail") or "")
    required = (
        f"HOST_RECONCILIATION_SCRIPT_SOURCE_REVISION={candidate_sha}",
        "MANAGED_ENGINEERING_SOURCE=PASS",
        "MANAGED_DOCUMENTATION_SOURCE=PASS",
        "DEVELOPER_CHECKOUT_DEPENDENCY=ABSENT",
        "JASON_HOST_SERVICE_RECONCILIATION=PASS",
        "JASON_PRODUCTION_DRIFT_GUARD=PASS",
        "JASON_ROLLBACK_CONTAINER_RETENTION=PASS",
    )
    missing = [item for item in required if item not in detail]
    if missing:
        raise ReleaseManagerError(
            "host reconciliation evidence is incomplete: " + ",".join(missing)
        )
    return {
        "candidate_script_verified": True,
        "managed_engineering_source_verified": True,
        "managed_documentation_source_verified": True,
        "developer_checkout_absent": True,
    }


def install_release_manager_from_current(expected_sha: str) -> dict[str, Any]:
    expected_sha = exact_sha(expected_sha, "expected_sha")
    current = Path("/opt/jason/current").resolve()
    if current.name.casefold() != expected_sha:
        raise ReleaseManagerError(
            "immutable host release is not aligned before Release Manager install"
        )
    if pmv4_e_scheduling_mode() == "replacement":
        # After accepted retirement, never invoke an installer that can
        # re-enable jason-release-manager.timer. The exact root transaction
        # must already have staged an immutable replacement controller.
        source_link = Path.home() / ".local" / "lib" / "jason" / "release-manager-source"
        installed_runner = Path.home() / ".local" / "lib" / "jason" / "release_manager_host_runner.py"
        marker=json.loads(PMV4_E_ACCEPTED_MARKER.read_bytes())
        control_sha=exact_sha(str(marker.get("source_sha") or ""), "PMv4 E source SHA")
        if marker.get("source_rollback_sha") != expected_sha:
            raise ReleaseManagerError("PMv4 E source rollback does not match production")
        expected_runner = Path("/usr/local/lib/jason/pmv4-e-bootstrap/releases") / control_sha / "tools/release_manager_host_runner.py"
        if (source_link.resolve().name.casefold() != expected_sha
                or not installed_runner.is_file() or not expected_runner.is_file()
                or hashlib.sha256(installed_runner.read_bytes()).digest()
                   != hashlib.sha256(expected_runner.read_bytes()).digest()):
            raise ReleaseManagerError(
                "PMv4 E immutable release controller not aligned; no legacy installer fallback"
            )
        scheduled_control_alignment()
        return {
            "source_revision": expected_sha,
            "timer_active": True,
            "source_link": str(source_link.resolve()),
            "pmv4_replacement_verified": True,
            "legacy_installer_invoked": False,
        }
    installer = current / "tools" / "install_release_manager.py"
    if not installer.is_file():
        raise ReleaseManagerError(
            "immutable Release Manager installer is missing"
        )
    output_text = run(
        ["/usr/bin/python3", str(installer), "--activate"],
        cwd=current,
        env=user_systemd_env(),
    )
    if "JASON_RELEASE_MANAGER_INSTALL=PASS" not in output_text:
        raise ReleaseManagerError("Release Manager installer did not report PASS")

    source_link = Path.home() / ".local" / "lib" / "jason" / "release-manager-source"
    if source_link.resolve().name.casefold() != expected_sha:
        raise ReleaseManagerError(
            "Release Manager source link is not bound to the immutable host release"
        )
    installed_runner = Path.home() / ".local" / "lib" / "jason" / "release_manager_host_runner.py"
    expected_runner = current / "tools" / "release_manager_host_runner.py"
    if hashlib.sha256(installed_runner.read_bytes()).digest() != hashlib.sha256(
        expected_runner.read_bytes()
    ).digest():
        raise ReleaseManagerError("installed Release Manager runner differs from host release")

    # Workboard companions are mandatory for source revisions that import them.
    # Historical known-good revisions predate this optional surface. Their
    # rollback installer/runner must remain restorable without new files.
    if b"import openclaw_workboard_release_surface as workboard_surface" in expected_runner.read_bytes():
        for companion in ("openclaw_workboard_release_scope.py",
                          "openclaw_workboard_release_surface.py"):
            expected = current / "tools" / companion
            installed = Path.home() / ".local" / "lib" / "jason" / companion
            if (not expected.is_file() or not installed.is_file()
                    or hashlib.sha256(expected.read_bytes()).digest() !=
                       hashlib.sha256(installed.read_bytes()).digest()):
                raise ReleaseManagerError("installed Workboard release companion differs from host release")

    timer = subprocess.run(
        ["systemctl", "--user", "is-active", "jason-release-manager.timer"],
        env=user_systemd_env(),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    if timer.returncode != 0 or timer.stdout.strip() != "active":
        raise ReleaseManagerError("Release Manager timer is not active after install")
    return {
        "source_revision": expected_sha,
        "timer_active": True,
        "source_link": str(source_link.resolve()),
    }


_PREPROD_OPENCLAW_EXCLUDED = frozenset({
    "orchestration-events.sqlite3",
    "orchestration-events.sqlite3-wal",
    "orchestration-events.sqlite3-shm",
})


def _preprod_sqlite_sidecar(name: str) -> bool:
    """Sidecars are transient; a consistent SQLite backup includes committed WAL."""
    return any(
        name.endswith(".sqlite3" + suffix)
        and len(name) > len(".sqlite3" + suffix)
        for suffix in ("-wal", "-shm", "-journal")
    )


def verified_live_openclaw_bind() -> Path:
    """Resolve only the real runtime's exact bind, never a developer checkout."""
    try:
        containers = json.loads(output(["docker", "inspect", "jason-runtime"]))
        mounts = containers[0]["Mounts"] if len(containers) == 1 else []
        matches = [mount for mount in mounts
                   if mount.get("Type") == "bind"
                   and mount.get("Destination") == "/var/lib/jason/openclaw"
                   and mount.get("RW") is True]
        if len(matches) != 1:
            raise ReleaseManagerError("live OpenClaw bind identity is ambiguous")
        path = Path(matches[0]["Source"])
        if not path.is_absolute() or path.is_symlink() or not path.is_dir():
            raise ReleaseManagerError("live OpenClaw bind is unsafe")
        return path
    except (IndexError, TypeError, KeyError, ValueError, OSError) as exc:
        raise ReleaseManagerError("live OpenClaw bind cannot be verified") from exc


_CONFINED_READONLY_SQLITE_SNAPSHOT = r"""
import os, re, shutil, sqlite3, sys, time
from pathlib import Path
from contextlib import closing
name = sys.argv[1]
if not re.fullmatch(r'[A-Za-z0-9_.-]+\.sqlite3', name) or name.startswith('.'):
    raise SystemExit('INVALID_DATABASE_NAME')
source = Path('/live') / name
target = Path('/snapshot') / name
with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=4.0)) as live:
    live.execute('PRAGMA query_only=ON')
    estimate = int(live.execute('PRAGMA page_count').fetchone()[0]) * int(live.execute('PRAGMA page_size').fetchone()[0])
    if estimate > 4 * 1024**3 or shutil.disk_usage('/snapshot').free < estimate + 3 * 1024**3:
        raise SystemExit('BOUNDED_DISK_CAPACITY_EXCEEDED')
    started = time.monotonic()
    def progress(status, remaining, total):
        if time.monotonic() - started > 120:
            raise SystemExit('BOUNDED_SNAPSHOT_TIME_EXCEEDED')
    with closing(sqlite3.connect(target, timeout=4.0)) as clone:
        live.backup(clone, pages=128, progress=progress, sleep=0.1)
        mode = clone.execute('PRAGMA journal_mode=DELETE').fetchone()
        if mode is None or mode[0].lower() != 'delete':
            raise SystemExit('NON_SELF_CONTAINED_SNAPSHOT')
os.chmod(target, 0o600)
print('CONFINED_SQLITE_SNAPSHOT_OK')
"""


def confined_readonly_preprod_sqlite_backup(source: Path, target: Path) -> None:
    """Snapshot a privileged-only live DB in a *separate* restricted helper.

    No root access to the production container, no host sudo, no live writes:
    read-only verified live bind; isolated writable staging; network disabled.
    CAP_DAC_READ_SEARCH is solely for the existing root-owned files under the
    0700 bind directory. The helper has no general write privileges.
    """
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+\.sqlite3", source.name)
            or source.name.startswith('.') or source.is_symlink()
            or not source.is_file() or target.exists() or target.is_symlink()):
        raise ReleaseManagerError("restricted SQLite source or target is unsafe")
    bind = verified_live_openclaw_bind()
    if source.parent.resolve() != bind.resolve():
        raise ReleaseManagerError("restricted SQLite source is not the live runtime bind")
    if source.stat().st_size > _PREPROD_CLONE_MAX_BYTES:
        raise ReleaseManagerError("restricted SQLite source exceeds snapshot capacity")
    if shutil.disk_usage(target.parent).free < (
            source.stat().st_size + _PREPROD_DISK_RESERVE_BYTES):
        raise ReleaseManagerError("restricted SQLite snapshot lacks isolated disk headroom")
    if target.parent.is_symlink() or target.parent.stat().st_mode & 0o077:
        raise ReleaseManagerError("restricted SQLite snapshot parent is not private")
    stage = Path(tempfile.mkdtemp(prefix=".jason-sqlite-snapshot-", dir=target.parent))
    # The parent is private (0700). A short-lived writable inner directory
    # lets the cap-dropped UID 0 helper write without CAP_DAC_OVERRIDE.
    stage.chmod(0o777)
    helper_name = "jason-preprod-sqlite-" + uuid4().hex[:16]
    created = False
    try:
        create = [
            "docker", "create", "--name", helper_name,
            "--network", "none", "--read-only",
            "--security-opt", "no-new-privileges",
            "--cap-drop", "ALL", "--cap-add", "DAC_READ_SEARCH",
            "--pids-limit", "32", "--memory", "256m",
            "--user", "0:0",
            "--mount", f"type=bind,source={bind},target=/live,readonly",
            "--mount", f"type=bind,source={stage},target=/snapshot",
            "--entrypoint", "python3", "jason-runtime:production",
            "-c", _CONFINED_READONLY_SQLITE_SNAPSHOT, source.name,
        ]
        subprocess.run(create, check=True, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, timeout=30)
        created = True
        completed = subprocess.run(
            ["docker", "start", "-a", helper_name], check=True,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=150,
        )
        if completed.stdout.strip() != b"CONFINED_SQLITE_SNAPSHOT_OK":
            raise ReleaseManagerError("confined SQLite helper did not attest success")
        subprocess.run(
            ["docker", "cp", f"{helper_name}:/snapshot/{source.name}", str(target)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
        )
        if (target.is_symlink() or not target.is_file()
                or target.stat().st_uid != os.getuid()
                or stat.S_IMODE(target.stat().st_mode) != 0o600):
            raise ReleaseManagerError("confined SQLite snapshot ownership or mode invalid")
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as clone:
            result = clone.execute("PRAGMA quick_check(1)").fetchone()
            mode = clone.execute("PRAGMA journal_mode").fetchone()
            if result != ("ok",) or mode is None or mode[0].lower() != "delete":
                raise ReleaseManagerError("confined SQLite snapshot integrity failed")
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError,
            ReleaseManagerError) as exc:
        target.unlink(missing_ok=True)
        if isinstance(exc, ReleaseManagerError):
            raise
        raise ReleaseManagerError("confined readonly SQLite backup failed") from exc
    finally:
        if created:
            try:
                subprocess.run(
                    ["docker", "rm", "-f", helper_name], check=True,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise ReleaseManagerError("confined SQLite helper cleanup failed") from exc
        shutil.rmtree(stage)


def transactional_preprod_sqlite_backup(source: Path, target: Path) -> None:
    """Read committed data, including WAL, into a private consistent snapshot.

    Never copy raw journal/WAL files out from under SQLite writers. Use the
    SQLite online backup API against the proven live bind, with a readonly
    connection and a separate isolated target. No live process is restarted.
    """
    if (source.suffix != ".sqlite3" or source.is_symlink()
            or not source.is_file() or target.exists() or target.is_symlink()):
        raise ReleaseManagerError("live SQLite source or isolated target is unsafe")
    if not os.access(source, os.R_OK):
        confined_readonly_preprod_sqlite_backup(source, target)
        return
    try:
        uri = source.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=4.0)) as live:
            live.execute("PRAGMA query_only=ON")
            pages = int(live.execute("PRAGMA page_count").fetchone()[0])
            page_size = int(live.execute("PRAGMA page_size").fetchone()[0])
            estimate = pages * page_size
            if (estimate > _PREPROD_CLONE_MAX_BYTES
                    or shutil.disk_usage(target.parent).free <
                    estimate + _PREPROD_DISK_RESERVE_BYTES):
                raise ReleaseManagerError("SQLite snapshot exceeds bounded isolated capacity")
            started = time.monotonic()
            def bounded_progress(status: int, remaining: int, total: int) -> None:
                if time.monotonic() - started > 120:
                    raise ReleaseManagerError("SQLite snapshot exceeded bounded time")
            with closing(sqlite3.connect(str(target), timeout=4.0)) as clone:
                live.backup(clone, pages=128, progress=bounded_progress, sleep=0.1)
                # An online backup of a WAL-mode source inherits the WAL-mode
                # header. Convert ONLY this isolated target to a self-contained
                # DELETE journal database, never touch the live source.
                mode = clone.execute("PRAGMA journal_mode=DELETE").fetchone()
                if mode is None or mode[0].lower() != "delete":
                    raise ReleaseManagerError("isolated SQLite snapshot is not self-contained")
        target.chmod(0o600)
    except (sqlite3.Error, OSError, ValueError, ReleaseManagerError) as exc:
        target.unlink(missing_ok=True)
        if isinstance(exc, ReleaseManagerError):
            raise
        raise ReleaseManagerError("transactional preprod SQLite snapshot failed") from exc


_PREPROD_CLONE_MAX_BYTES = 4 * 1024**3
_PREPROD_DISK_RESERVE_BYTES = 3 * 1024**3
# These are recursively nested *snapshots/build trees*, not operational
# release/approval state. Re-cloning them multiplies prior preprod snapshots
# and can exceed the bounded isolation disk budget even on a healthy host.
_PREPROD_RELEASE_SCRATCH_EXCLUDED = frozenset({"preprod", "worktrees"})
_PREPROD_REQUIRED_RELEASE_RECORDS = frozenset({
    "records", "protected-readback", "production-control-state.json",
})


def bounded_preprod_openclaw_entries(raw: str) -> list[str]:
    """Exclude only the large append-only event journal, not authority data."""
    entries = raw.splitlines()
    if not entries or len(entries) > 256:
        raise ReleaseManagerError("invalid preproduction OpenClaw state listing")
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in {".", ".."}
           for name in entries) or len(set(entries)) != len(entries):
        raise ReleaseManagerError("unsafe preproduction OpenClaw state name")
    return [
        name for name in entries
        if name not in _PREPROD_OPENCLAW_EXCLUDED
        and not _preprod_sqlite_sidecar(name)
    ]


def bounded_preprod_release_manager_entries(raw: str) -> list[str]:
    """Copy operational release evidence but not stale isolated/build caches."""
    # Reuse the exact same bounded container-name and traversal validation as
    # the OpenClaw top level. Missing protected evidence fails closed.
    names = bounded_preprod_openclaw_entries(raw)
    if not _PREPROD_REQUIRED_RELEASE_RECORDS.issubset(names):
        raise ReleaseManagerError("preproduction release-manager critical state missing")
    return [name for name in names
            if name not in _PREPROD_RELEASE_SCRATCH_EXCLUDED]


def copy_state_from_live_container(
    container_path: str,
    destination: Path,
) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    if container_path == "/var/lib/jason/openclaw":
        # Non-SQLite state copies from the live container; selected SQLite
        # databases use the readonly online backup API against the verified
        # live container bind, never a mutable developer checkout. A whole-tree
        # docker cp would also multiply years of append-only event history.
        free_at_start = shutil.disk_usage(destination).free
        if free_at_start < _PREPROD_CLONE_MAX_BYTES + _PREPROD_DISK_RESERVE_BYTES:
            raise ReleaseManagerError("insufficient disk headroom for isolated preproduction state")
        names = bounded_preprod_openclaw_entries(run([
            "docker", "exec", "jason-runtime", "python", "-c",
            "import os; print('\\n'.join(sorted(os.listdir('/var/lib/jason/openclaw'))))",
        ]))
        def verify_disk_budget() -> None:
            free_now = shutil.disk_usage(destination).free
            if (free_now < _PREPROD_DISK_RESERVE_BYTES
                    or free_at_start - free_now > _PREPROD_CLONE_MAX_BYTES):
                raise ReleaseManagerError("isolated preproduction state exceeded bounded disk capacity")

        def guarded_copy(source: str, target: Path) -> None:
            run(["docker", "cp", f"jason-runtime:{source}", str(target)])
            verify_disk_budget()

        live_sqlite_bind: Path | None = None

        for name in names:
            if name == "release-manager":
                # Do not recursively copy previous preprod snapshots and
                # Git worktree caches nested inside the release-manager
                # operational directory. Preserve every other bounded entry,
                # including release records, approvals and protected readback.
                nested = bounded_preprod_release_manager_entries(run([
                    "docker", "exec", "jason-runtime", "python", "-c",
                    "import os; print('\\n'.join(sorted(os.listdir('/var/lib/jason/openclaw/release-manager'))))",
                ]))
                target = destination / name
                target.mkdir(mode=0o700)
                for child in nested:
                    guarded_copy(container_path + "/" + name + "/" + child,
                                 target / child)
            elif name.endswith(".sqlite3"):
                # Verify the bind at first use, and refuse any ambiguous bind.
                # The backup API includes committed WAL without racing a
                # disappearing -wal, -shm or -journal sidecar.
                if live_sqlite_bind is None:
                    live_sqlite_bind = verified_live_openclaw_bind()
                transactional_preprod_sqlite_backup(
                    live_sqlite_bind / name, destination / name,
                )
                verify_disk_budget()
            else:
                guarded_copy(container_path + "/" + name, destination / name)
        if (destination / "release-manager").is_dir() and any(
            (destination / "release-manager" / name).exists()
            for name in _PREPROD_RELEASE_SCRATCH_EXCLUDED
        ):
            raise ReleaseManagerError("preproduction release cache isolation failed")
        if any((destination / name).exists() for name in _PREPROD_OPENCLAW_EXCLUDED):
            raise ReleaseManagerError("excluded production event journal was copied")
        if any(_preprod_sqlite_sidecar(name) for name in os.listdir(destination)):
            raise ReleaseManagerError("isolated preproduction SQLite sidecar was copied")
        # Runtime startup initializes a fresh isolated orchestration journal.
        return
    run(
        [
            "docker",
            "cp",
            f"jason-runtime:{container_path}/.",
            str(destination),
        ]
    )


def preprod_scratch_path(state_root: Path, release_id: str) -> Path:
    return state_root.parent.parent / "release-manager-preprod" / release_id


def _preprod_cleanup_on_failure(function):
    """Remove only canonical scratch and preprod container on partial failure."""
    def guarded(*, state_root: Path, release_id: str, candidate_sha: str, **kwargs):
        try:
            return function(state_root=state_root, release_id=release_id,
                            candidate_sha=candidate_sha, **kwargs)
        except BaseException:
            if (re.fullmatch(r"release-[0-9a-f]{16}(?:-retry-[1-9][0-9]{0,2})?", release_id)
                    and SHA.fullmatch(candidate_sha)):
                scratch = preprod_scratch_path(state_root, release_id)
                expected = state_root.parent.parent / "release-manager-preprod"
                if scratch.parent.resolve() == expected.resolve() and not scratch.is_symlink():
                    shutil.rmtree(scratch, ignore_errors=True)
                subprocess.run(["docker", "rm", "-f",
                                "jason-runtime-preprod-" + candidate_sha[:12]],
                               check=False, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            raise
    return guarded


@_preprod_cleanup_on_failure
def create_preprod_container(
    *,
    live: dict[str, Any],
    candidate_image: str,
    candidate_sha: str,
    state_root: Path,
    release_id: str,
) -> tuple[str, Path]:
    src = live["inspect"]
    name = "jason-runtime-preprod-" + candidate_sha[:12]
    subprocess.run(["docker", "rm", "-f", name], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    # Pre-production clones must live outside the live OpenClaw state tree.
    # Production state_root is /var/lib/jason/openclaw/release-manager; placing
    # scratch below state_root recursively copies the destination back into
    # itself when cloning /var/lib/jason/openclaw.
    scratch = preprod_scratch_path(state_root, release_id)
    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True, mode=0o700)

    mount_sources: dict[str, str] = {}
    for mount in src.get("Mounts") or []:
        destination = str(mount.get("Destination") or "")
        source = str(mount.get("Source") or "")
        if destination in {"/var/lib/jason/authority", "/var/lib/jason/openclaw"}:
            clone = scratch / destination.rsplit("/", 1)[-1]
            source_path = Path(source).resolve()
            clone_path = clone.resolve()
            if clone_path == source_path or source_path in clone_path.parents:
                raise ReleaseManagerError(
                    f"pre-production clone destination is nested under live state source: {destination}"
                )
            try:
                copy_state_from_live_container(destination, clone)
            except BaseException:
                # A failed state clone must never leave its temporary bytes on disk.
                shutil.rmtree(scratch, ignore_errors=True)
                raise
            mount_sources[destination] = str(clone)

    config = src["Config"]
    host = src["HostConfig"]
    env_map: dict[str, str] = {}
    for item in config.get("Env") or []:
        if "=" in item:
            key, value = item.split("=", 1)
            env_map[key] = value
    env_map["JASON_SOURCE_REVISION"] = candidate_sha
    env_map.update(MUTATION_ENV_OVERRIDES)

    args = ["docker", "create", "--name", name, "--restart", "no"]
    if config.get("User"):
        args += ["--user", config["User"]]
    if config.get("WorkingDir"):
        args += ["--workdir", config["WorkingDir"]]
    if host.get("ReadonlyRootfs"):
        args += ["--read-only"]
    for capability in host.get("CapDrop") or []:
        args += ["--cap-drop", capability]
    for option in host.get("SecurityOpt") or []:
        args += ["--security-opt", option]
    for destination, options in (host.get("Tmpfs") or {}).items():
        args += ["--tmpfs", f"{destination}:{options}"]
    for key, value in sorted(env_map.items()):
        args += ["--env", f"{key}={value}"]

    skipped_nested: set[str] = set()
    for mount in src.get("Mounts") or []:
        mtype = str(mount.get("Type") or "")
        source = str(mount.get("Source") or "")
        destination = str(mount.get("Destination") or "")
        writable = bool(mount.get("RW", False))
        if destination.startswith("/var/lib/jason/openclaw/"):
            skipped_nested.add(destination)
            continue
        if destination in mount_sources:
            source = mount_sources[destination]
            mtype = "bind"
            writable = True
        spec = f"type={mtype},src={source},dst={destination}"
        if not writable:
            spec += ",readonly"
        args += ["--mount", spec]

    primary_network = str(host.get("NetworkMode") or "")
    if primary_network and primary_network not in {"default", "bridge"}:
        args += ["--network", primary_network]

    labels = dict(config.get("Labels") or {})
    labels["org.opencontainers.image.revision"] = candidate_sha
    labels["com.teamaot.jason.source_revision"] = candidate_sha
    labels["com.teamaot.jason.deployment-purpose"] = "preproduction"
    for key, value in sorted(labels.items()):
        args += ["--label", f"{key}={value}"]

    health = config.get("Healthcheck") or {}
    test = health.get("Test") or []
    if test:
        if test[0] == "CMD-SHELL":
            args += ["--health-cmd", test[1]]
        elif test[0] == "CMD":
            args += ["--health-cmd", " ".join(test[1:])]
    args.append(candidate_image)

    run(args, env=os.environ.copy())
    secondary = [
        network
        for network in sorted((src.get("NetworkSettings", {}).get("Networks") or {}))
        if network != primary_network
    ]
    for network in secondary:
        run(["docker", "network", "connect", network, name])
    return name, scratch


def preprod_failure_state(name: str) -> str:
    """Return narrowly bounded diagnostic fields, never container logs/env.

    A rejected isolated health check currently deletes the test container;
    preserve only its state/exit information for a safe actionable error.
    """
    try:
        result = subprocess.run(
            ["docker", "inspect", "--format", "{{json .State}}", name],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, timeout=5, check=False,
        )
        if result.returncode != 0:
            return "container_state=unavailable"
        record = json.loads(result.stdout)
        if not isinstance(record, dict):
            return "container_state=unavailable"
        status = str(record.get("Status") or "unknown")
        exit_code = record.get("ExitCode")
        oom_killed = record.get("OOMKilled")
        health = (record.get("Health") or {}).get("Status")
        if status not in {"created", "running", "restarting", "exited", "dead", "paused"}:
            status = "unknown"
        if type(exit_code) is not int:
            exit_code = "unknown"
        if type(oom_killed) is not bool:
            oom_killed = "unknown"
        if health not in {None, "starting", "healthy", "unhealthy"}:
            health = "unknown"
        return (
            f"container_state={status} exit_code={exit_code} "
            f"oom_killed={oom_killed} health={health or 'none'}"
        )
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        return "container_state=unavailable"


def wait_health(name: str, attempts: int = 30) -> None:
    script = (
        "import urllib.request; "
        "r=urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3); "
        "assert r.status == 200"
    )
    for _ in range(attempts):
        result = subprocess.run(
            ["docker", "exec", name, "python", "-c", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode == 0:
            return
        time.sleep(2)
    raise ReleaseManagerError(
        "pre-production candidate failed health acceptance: "
        + preprod_failure_state(name)
    )


def verify_preprod_env(name: str, candidate_sha: str) -> None:
    raw = json.loads(output(["docker", "inspect", name]))[0]
    labels = raw.get("Config", {}).get("Labels") or {}
    if labels.get("com.teamaot.jason.source_revision") != candidate_sha:
        raise ReleaseManagerError("pre-production source revision mismatch")
    env = dict(
        item.split("=", 1)
        for item in raw.get("Config", {}).get("Env") or []
        if "=" in item
    )
    for key, expected in MUTATION_ENV_OVERRIDES.items():
        if env.get(key, "") != expected:
            raise ReleaseManagerError(f"pre-production mutation guard mismatch: {key}")


def native_deploy_environment(
    candidate_tree: Path,
    runtime_image: str,
    mcp_image: str,
    candidate_sha: str,
    *,
    worker_uid: str | None = None,
) -> dict[str, str]:
    """Build the SAME exact source-bound environment in preprod and promotion.

    The runtime and MCP scripts compare the rollback-profile environment to
    the immutable source declaration. Validate this against the REAL live LKG
    before advertising readiness, never after a live deployment starts.
    """
    env = os.environ.copy()
    env["JASON_RUNTIME_PRODUCTION_IMAGE"] = runtime_image
    env["JASON_MCP_PRODUCTION_IMAGE"] = mcp_image
    env["JASON_SOURCE_REVISION_OVERRIDE"] = exact_sha(candidate_sha, "candidate_sha")
    if worker_uid is not None:
        env[worker_enrollment.ENV_NAME] = worker_uid
    declared = declared_autotask_read_profiles(candidate_tree)
    if declared is not None:
        source_profile, declared_rollback = declared
        actual_live = live_autotask_read_profile()
        if actual_live != declared_rollback:
            raise ReleaseManagerError(
                "source-declared Autotask rollback profile disagrees with verified live LKG"
            )
        if os.environ.get("JASON_PROVIDER_READ_ACTIVATION_PROFILE") not in (None, source_profile):
            raise ReleaseManagerError("invoking Autotask profile override conflicts with immutable candidate")
        if os.environ.get("JASON_PROVIDER_READ_ROLLBACK_PROFILE") not in (None, declared_rollback):
            raise ReleaseManagerError("invoking Autotask rollback override conflicts with immutable candidate")
        env["JASON_PROVIDER_READ_ACTIVATION_PROFILE"] = source_profile
        env["JASON_PROVIDER_READ_ROLLBACK_PROFILE"] = declared_rollback
    quickbooks = declared_quickbooks_read_profile(candidate_tree)
    if quickbooks is not None:
        if os.environ.get("JASON_QUICKBOOKS_READ_PROFILE") not in (None, quickbooks):
            raise ReleaseManagerError("invoking QuickBooks profile override conflicts with immutable candidate")
        env["JASON_QUICKBOOKS_READ_PROFILE"] = quickbooks
    staff_note_profile = declared_aot_staff_note_profile(candidate_tree)
    if os.environ.get("JASON_AOT_STAFF_INTERNAL_NOTE_PROFILE") not in (
        None, staff_note_profile,
    ):
        raise ReleaseManagerError("host staff-note override differs from immutable source")
    env["JASON_AOT_STAFF_INTERNAL_NOTE_PROFILE"] = staff_note_profile
    mobile_policy = declared_mobile_release_approval_policy(candidate_tree)
    if os.environ.get("JASON_RELEASE_MOBILE_APPROVAL_MODE") not in (None, mobile_policy["mode"]):
        raise ReleaseManagerError("invoking release approval mode conflicts with immutable candidate")
    env["JASON_RELEASE_MOBILE_APPROVAL_MODE"] = str(mobile_policy["mode"])
    from jason_owner_auth_profile import declared_jason_owner_profile
    historical_admin = (
        "admin-separated-v1"
        if mobile_policy["mode"] == "admin_approver_separated" else ""
    )
    licensed_owner = declared_jason_owner_profile(candidate_tree)
    if historical_admin and licensed_owner:
        raise ReleaseManagerError("Jason Owner source policy conflicts with legacy admin profile")
    expected_admin = licensed_owner or historical_admin
    if os.environ.get("JASON_AOT_ADMIN_APPROVER_PROFILE") not in (None, expected_admin):
        raise ReleaseManagerError(
            "admin approver profile cannot override exact source policy"
        )
    env["JASON_AOT_ADMIN_APPROVER_PROFILE"] = expected_admin
    return env


_NATIVE_DEPLOY_CONTRACT_KEYS = (
    "JASON_RUNTIME_PRODUCTION_IMAGE",
    "JASON_MCP_PRODUCTION_IMAGE",
    "JASON_SOURCE_REVISION_OVERRIDE",
    "JASON_PROVIDER_READ_ACTIVATION_PROFILE",
    "JASON_PROVIDER_READ_ROLLBACK_PROFILE",
    "JASON_QUICKBOOKS_READ_PROFILE",
    "JASON_RELEASE_MOBILE_APPROVAL_MODE",
    "JASON_AOT_ADMIN_APPROVER_PROFILE",
    "JASON_AOT_STAFF_INTERNAL_NOTE_PROFILE",
)


def native_deploy_contract_digest(env: Mapping[str, str]) -> str:
    """Attest only non-secret, source-bound values shared by both scripts."""
    scope = {key: str(env.get(key, "")) for key in _NATIVE_DEPLOY_CONTRACT_KEYS}
    raw = json.dumps(scope, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def production_preflight(
    repo: Path,
    state_root: Path,
    image: str,
    mcp_image: str,
    candidate_sha: str,
) -> str:
    require_host_reconciler_ready(state_root)
    candidate_tree = worktree(repo, state_root, candidate_sha)
    try:
        declaration = workboard_surface.source_declaration(candidate_tree)
        if declaration["profile"] != "off":
            # Preproduction is read-only against the exact live gateway config.
            # It cannot issue approvals, enable the plugin, or restart services.
            workboard_surface.plan(candidate_tree)
            if workboard_surface.GatewayOps().image_id() != declaration["image_id"]:
                raise ReleaseManagerError("preproduction Workboard gateway image differs from reviewed source")
        env = native_deploy_environment(candidate_tree, image, mcp_image, candidate_sha)
        run(
            [
                str(
                    candidate_tree
                    / "infrastructure"
                    / "jason-runtime"
                    / "production-deploy.sh"
                ),
                "--preflight",
            ],
            cwd=candidate_tree,
            env=env,
        )
        run(
            [
                str(
                    candidate_tree
                    / "infrastructure"
                    / "jason-mcp"
                    / "production-deploy.sh"
                ),
                "--preflight",
            ],
            cwd=candidate_tree,
            env=env,
        )
        return native_deploy_contract_digest(env)
    finally:
        remove_worktree(repo, candidate_tree)


SUPPORT_ACTIVE_PHASES = frozenset(
    {
        "diagnosing",
        "implementing",
        "ci_repair_needed",
        "ci_repairing",
        "pr_validating",
        "merged_waiting_deployment",
        "production_verifying",
        "closure_validating",
        "closure_merging",
    }
)
SUPPORT_ID_IN_TITLE = re.compile(r"\b(SUPPORT-[A-Z]+-[A-Z0-9]+)\b")


def open_support_issue_ids(repo: Path) -> set[str]:
    raw = run(
        [
            "gh",
            "issue",
            "list",
            "--state",
            "open",
            "--search",
            "SUPPORT- in:title",
            "--limit",
            "100",
            "--json",
            "title",
        ],
        cwd=repo,
    )
    values = json.loads(raw) if raw else []
    result: set[str] = set()
    for issue in values if isinstance(values, list) else []:
        title = str(issue.get("title") or "") if isinstance(issue, dict) else ""
        match = SUPPORT_ID_IN_TITLE.search(title)
        if match:
            result.add(match.group(1).upper())
    return result


def verify_support_release_binding(
    repo: Path, candidate_sha: str, support_item: str | None,
    support_pr_number: int | None,
) -> dict[str, Any]:
    """Validate exact, open Support item and reviewed merged PR provenance."""
    candidate_sha = exact_sha(candidate_sha, 'candidate_sha')
    if (not isinstance(support_item, str)
            or SUPPORT_ID_IN_TITLE.fullmatch(support_item) is None
            or type(support_pr_number) is not int or support_pr_number < 1):
        raise ReleaseManagerError('support release requires exact Support and PR identities')
    listed = gate.parse_support((repo / 'SUPPORT.md').read_text(encoding='utf-8'))
    if support_item not in {item['id'] for item in listed}:
        raise ReleaseManagerError('support item is absent from current Support List')
    raw = run([
        'gh', 'pr', 'view', str(support_pr_number),
        '--json', 'number,state,mergedAt,mergeCommit,body',
    ], cwd=repo)
    try:
        pr = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ReleaseManagerError('support PR evidence malformed') from exc
    if not isinstance(pr, dict):
        raise ReleaseManagerError('support PR evidence not an object')
    commit = pr.get('mergeCommit') or {}
    if (not isinstance(commit, dict) or type(pr.get('number')) is not int
            or pr['number'] != support_pr_number
            or pr.get('state') != 'MERGED'
            or not pr.get('mergedAt')
            or commit.get('oid') != candidate_sha):
        raise ReleaseManagerError('support PR is not the exact merged release SHA')
    body = str(pr.get('body') or '')
    heading = re.findall(
        rf'(?m)^## +{re.escape(support_item)} +/ +#([1-9][0-9]*) *$',
        body,
    )
    labelled = re.findall(
        rf'(?im)^- *Support item: *{re.escape(support_item)} *$',
        body,
    )
    reference = re.findall(
        r'(?im)^- *Support issue: *#([1-9][0-9]*) *$',
        body,
    )
    matches = heading if heading else (reference if labelled else [])
    if len(matches) != 1:
        raise ReleaseManagerError('support PR lacks a unique canonical Support issue')
    issue_number = int(matches[0])
    raw = run([
        'gh', 'issue', 'view', str(issue_number),
        '--json', 'number,state,title',
    ], cwd=repo)
    try:
        issue = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ReleaseManagerError('support issue evidence malformed') from exc
    if not isinstance(issue, dict):
        raise ReleaseManagerError('support issue evidence not an object')
    marker = SUPPORT_ID_IN_TITLE.search(str(issue.get('title') or ''))
    if (type(issue.get('number')) is not int
            or issue['number'] != issue_number
            or issue.get('state') != 'OPEN'
            or marker is None or marker.group(1) != support_item):
        raise ReleaseManagerError('support issue is not open and bound to the Support ID')
    return {
        'support_item': support_item,
        'support_pr_number': support_pr_number,
        'support_issue_number': issue_number,
        'support_merge_sha': candidate_sha,
    }


def support_repair_state_context(state_root: Path) -> tuple[list[str], list[str]]:
    path = state_root.parent / "support-repair" / "state.json"
    if not path.exists():
        return [], []
    value = json.loads(path.read_text(encoding="utf-8"))
    items = value.get("items") if isinstance(value, dict) else {}
    if not isinstance(items, dict):
        return [], []
    active = sorted(
        str(item_id)
        for item_id, record in items.items()
        if isinstance(record, dict)
        and str(record.get("phase") or "") in SUPPORT_ACTIVE_PHASES
    )
    blocked = sorted(
        str(item_id)
        for item_id, record in items.items()
        if isinstance(record, dict)
        and str(record.get("phase") or "") == "blocked"
    )
    return active, blocked


def gate_transition(
    repo: Path,
    state_root: Path,
    record: dict[str, Any],
    target: str,
) -> None:
    policy = gate.load_json(repo / "config" / "release-manager-policy.json")
    support = gate.parse_support(
        (repo / "SUPPORT.md").read_text(encoding="utf-8")
    )
    if (
        target == "development"
        and str(record.get("change_class") or "")
        in {"todo", "feature", "enhancement"}
    ):
        eligible_support = open_support_issue_ids(repo)
        support = [
            item for item in support
            if item["id"] in eligible_support
        ]
        active_support, blocked_support = support_repair_state_context(state_root)
        record["active_support_repairs"] = active_support
        record["blocked_support_repairs"] = blocked_support
        record["eligible_support_items"] = sorted(eligible_support)
    todos = gate.parse_todos(
        (repo / "docs" / "roadmaps" / "Project-Jason-TODO-and-Future-Ideas.md").read_text(
            encoding="utf-8"
        )
    )
    result = gate.evaluate_transition(
        record,
        target,
        policy,
        support_items=support,
        todos=todos,
    )
    if not result["allowed"]:
        raise ReleaseManagerError(
            f"release transition {record.get('state')} -> {target} rejected: "
            + "; ".join(result["reasons"])
        )
    record["state"] = target
    record.setdefault("history", []).append(
        {"at": now(), "state": target, "gate": "pass"}
    )


def create_record(
    *,
    repo: Path,
    state_root: Path,
    candidate_sha: str,
    rollback_sha: str,
    change_class: str,
    owner_approved: bool,
    support_item: str | None = None,
    support_pr_number: int | None = None,
    release_id_override: str | None = None,
) -> dict[str, Any]:
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    rollback_sha = exact_sha(rollback_sha, "rollback_sha")
    ordinary_alignment_error: ReleaseManagerError | None = None
    try:
        alignment = live_production_alignment(rollback_sha)
    except ReleaseManagerError as exc:
        ordinary_alignment_error = exc
        alignment = None
    if alignment is not None and alignment["runtime_revision"] != rollback_sha:
        raise ReleaseManagerError(
            "rollback SHA must equal the exact aligned production revision"
        )
    if ordinary_alignment_error is not None:
        if change_class != "release_blocker":
            raise ordinary_alignment_error
        try:
            preview_control = _read_protected_snapshot(
                state_root, "production-control-state.json"
            )
            preview_drift = _read_protected_snapshot(
                state_root, "production-drift.json"
            )
        except (OSError, ValueError, TypeError, ReleaseManagerError):
            raise ordinary_alignment_error
        preview_breaker = preview_control.get("circuit_breaker") or {}
        if (not isinstance(preview_breaker, Mapping)
                or preview_breaker.get("state") != "open"
                or preview_breaker.get("source") != "production_drift_watchdog"
                or preview_breaker.get("reason") != "continuous_production_drift_detected"
                or preview_drift.get("status") != "drift_detected"):
            raise ordinary_alignment_error
    verify_candidate_on_main(repo, candidate_sha)
    if change_class == 'support':
        binding = verify_support_release_binding(
            repo, candidate_sha, support_item, support_pr_number,
        )
    else:
        if support_item is not None or support_pr_number is not None:
            raise ReleaseManagerError('non-Support releases cannot claim Support identity')
        binding = {}
    files = changed_files(repo, rollback_sha, candidate_sha)
    checks = github_checks(candidate_sha, required_checks(repo))
    if not checks["passed"]:
        raise ReleaseManagerError(
            "required protected checks are not green: " + ", ".join(checks["failures"])
        )
    risk_profile = classify_change_risk(change_class, files)
    freeze_exception = declared_one_transaction_freeze_exception(
        repo, candidate_sha, expected_rollback_sha=rollback_sha,
    )
    if freeze_exception is not None and (
        change_class != "release_blocker" or risk_profile != "production_control_core"
    ):
        raise ReleaseManagerError(
            "production freeze exception is limited to reviewed production-control recovery"
        )
    precreate_recovery = None
    if freeze_exception is not None:
        precreate_recovery = precreate_open_breaker_recovery_alignment(
            repo, state_root,
            candidate_sha=candidate_sha, rollback_sha=rollback_sha,
            change_class=change_class, risk_profile=risk_profile, files=files,
        )
    if precreate_recovery is not None:
        alignment = dict(precreate_recovery["alignment"])
    elif alignment is None:
        assert ordinary_alignment_error is not None
        raise ordinary_alignment_error
    if alignment["runtime_revision"] != rollback_sha:
        raise ReleaseManagerError(
            "rollback SHA must equal the exact aligned production revision"
        )

    release_id = release_id_override or record_id(candidate_sha)
    if release_id_override and not re.fullmatch(re.escape(record_id(candidate_sha)) + r"-retry-[1-9][0-9]{0,2}", release_id_override):
        raise ReleaseManagerError("invalid recovery attempt identity")
    record = {
        "schema_version": "2.0",
        "release_id": release_id,
        "state": "requested",
        "change_class": change_class,
        **binding,
        "description": (
            str(freeze_exception["purpose"]) if freeze_exception is not None
            else release_description(repo, candidate_sha)
        ),
        "risk_profile": risk_profile,
        "created_at": now(),
        "updated_at": now(),
        "rollback_sha": rollback_sha,
        "changed_files": files,
        "precreate_open_breaker_recovery": precreate_recovery,
        "one_transaction_freeze_exception": freeze_exception,
        "active_support_repairs": [],
        "support_impact": {"checked": True, "blocking_items": []},
        "development": {
            "source_sha": candidate_sha,
            "tests_passed": True,
            "required_checks_passed": True,
            "check_summary": checks,
        },
        "owner_approval": {
            "approved": bool(owner_approved),
            "candidate_sha": candidate_sha if owner_approved else None,
            "source": "explicit_owner_instruction" if owner_approved else None,
            "recorded_at": now() if owner_approved else None,
        },
        "history": [{"at": now(), "state": "requested", "gate": "created"}],
    }
    gate_transition(repo, state_root, record, "development")
    gate_transition(repo, state_root, record, "dev_verified")

    image, digest = build_candidate(repo, state_root, candidate_sha)
    mcp_image, mcp_digest, mcp_base_digest = build_mcp_candidate(
        repo,
        state_root,
        candidate_sha,
    )
    record["release_candidate"] = {
        "candidate_sha": candidate_sha,
        "artifact_digest": digest,
        "image": image,
        "mcp_artifact_digest": mcp_digest,
        "mcp_image": mcp_image,
        "mcp_base_artifact_digest": mcp_base_digest,
        "immutable": True,
        "built_at": now(),
        "provenance": {
            "source_sha": candidate_sha,
            "builder_host": os.uname().nodename,
            "builder_process": "release_manager_host_runner",
            "runtime_artifact_digest": digest,
            "mcp_artifact_digest": mcp_digest,
            "policy_digest": file_digest(repo / "config" / "release-manager-policy.json"),
            "desired_state_policy_digest": file_digest(
                repo / "config" / "production-desired-state.json"
            ),
            "mobile_release_approval_policy_digest": file_digest(
                repo / SOURCE_MOBILE_APPROVAL_POLICY
            ),
        },
    }
    record["release_manifest"] = {
        "schema_version": "1.0",
        "candidate_sha": candidate_sha,
        "rollback_sha": rollback_sha,
        "change_class": change_class,
        "risk_profile": risk_profile,
        **binding,
        "changed_files": files,
        "surfaces": [
            "runtime",
            "mcp",
            "immutable_host",
            "scheduled_control_units",
            "release_manager",
            "configuration",
        ],
        "runtime_artifact_digest": digest,
        "mcp_artifact_digest": mcp_digest,
        "policy_digest": file_digest(repo / "config" / "release-manager-policy.json"),
        "desired_state_policy_digest": file_digest(
            repo / "config" / "production-desired-state.json"
        ),
        "mobile_release_approval_policy_digest": file_digest(
            repo / SOURCE_MOBILE_APPROVAL_POLICY
        ),
        "mobile_release_approval_mode": declared_mobile_release_approval_policy(repo)["mode"],
        **({"one_transaction_freeze_exception": freeze_exception}
           if freeze_exception is not None else {}),
    }
    gate_transition(repo, state_root, record, "release_candidate")
    save_record(state_root, record)
    return record



def _record_exact_owner_ccc_material_review(
    repo: Path,
    state_root: Path,
    record: dict[str, Any],
    *,
    release_id: str,
    candidate_sha: str,
    source: str,
) -> bool:
    """Materialize one Owner approval into canonical CCC review evidence.

    The Owner approval and CCC human material review are the same human
    decision when they are bound to the same exact SHA and the same current
    reviewed release scope. This helper creates only human-review evidence.
    It does not certify CCC, waive technical checks, alter rollback/drift
    controls, or authorize a different SHA.
    """
    scope = record.get("manual_scope_review")
    if not isinstance(scope, dict):
        if str(record.get("risk_profile") or "") == "production_control_core":
            raise ReleaseManagerError(
                "protected-core owner approval requires exact recorded scope review"
            )
        return False
    if (scope.get("schema_version") != "1.0"
            or scope.get("candidate_sha") != candidate_sha
            or not re.fullmatch(r"[0-9a-f]{64}", str(scope.get("scope_sha256") or ""))):
        raise ReleaseManagerError(
            "owner approval scope review does not match exact candidate"
        )
    require_current_manual_scope_review(repo, state_root, record)

    # Isolated/preproduction/test state roots must never create or replace the
    # live human-authorization artifact. They still exercise the scope gate.
    if state_root.resolve() != DEFAULT_STATE.resolve():
        return False

    manifest = record.get("release_manifest") or {}
    manifest_sha256 = hashlib.sha256(json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    payload = {
        "schema_version": "1.0",
        "status": "approved",
        "source_revision": candidate_sha,
        "recorded_by": "person-al",
        "recorded_at": now(),
        "reason": "Exact-SHA Owner production approval; CCC human review unified",
        "release_id": release_id,
        "scope_sha256": str(scope["scope_sha256"]),
        "release_manifest_sha256": manifest_sha256,
        "approval_source": str(source or "explicit_owner_instruction"),
    }

    root = CCC_MATERIAL_REVIEW.parent
    named = root / ("material-review-" + candidate_sha[:16] + ".json")
    for path in (named, CCC_MATERIAL_REVIEW):
        if not path.exists():
            continue
        prior = json.loads(path.read_text(encoding="utf-8"))
        prior_sha = str(prior.get("source_revision") or "")
        if path == named and prior_sha != candidate_sha:
            raise ReleaseManagerError(
                "named CCC material review conflicts with exact candidate"
            )
        if prior_sha == candidate_sha:
            if (prior.get("status") != "approved"
                    or prior.get("recorded_by") != "person-al"):
                raise ReleaseManagerError(
                    "existing CCC material review conflicts with exact Owner approval"
                )
            # Preserve richer authenticated Teams provenance while adding the
            # exact reviewed-scope binding required by the unified approval.
            payload = {**prior, **payload}

    atomic_json(named, payload)
    if CCC_MATERIAL_REVIEW.exists():
        prior = json.loads(CCC_MATERIAL_REVIEW.read_text(encoding="utf-8"))
        prior_sha = str(prior.get("source_revision") or "")
        if prior_sha and prior_sha != candidate_sha and SHA.fullmatch(prior_sha):
            archived = root / ("material-review-" + prior_sha[:16] + ".json")
            if not archived.exists():
                atomic_json(archived, prior)
    atomic_json(CCC_MATERIAL_REVIEW, payload)

    evidence = {
        "source_revision": candidate_sha,
        "scope_sha256": str(scope["scope_sha256"]),
        "release_manifest_sha256": manifest_sha256,
        "approval_source": str(source or "explicit_owner_instruction"),
        "canonical_path": str(CCC_MATERIAL_REVIEW),
    }
    if record.get("owner_material_review") != evidence:
        record["owner_material_review"] = evidence
        record.setdefault("history", []).append({
            "at": now(),
            "state": "production_eligible",
            "gate": "owner_approval_materialized_as_ccc_review",
            "scope_sha256": str(scope["scope_sha256"]),
        })
        return True
    return False


def approve_release(
    repo: Path,
    state_root: Path,
    *,
    release_id: str,
    candidate_sha: str,
    source: str = "explicit_owner_instruction",
    waive_ccc_material_review: bool = False,
    waiver_reason: str = "",
) -> dict[str, Any]:
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    record = load_record(state_root, release_id)
    if str(record.get("state") or "") != "production_eligible":
        raise ReleaseManagerError(
            "owner approval may only be recorded for a production_eligible release"
        )
    candidate = record.get("release_candidate")
    if not isinstance(candidate, dict):
        raise ReleaseManagerError("release candidate metadata is missing")
    recorded_sha = exact_sha(str(candidate.get("candidate_sha") or ""), "candidate_sha")
    if recorded_sha != candidate_sha:
        raise ReleaseManagerError("owner approval candidate SHA does not match release record")
    verify_candidate_on_main(repo, candidate_sha)
    if image_id(str(candidate.get("image") or "")) != str(candidate.get("artifact_digest") or ""):
        raise ReleaseManagerError("candidate runtime artifact changed before owner approval")
    if image_id(str(candidate.get("mcp_image") or "")) != str(candidate.get("mcp_artifact_digest") or ""):
        raise ReleaseManagerError("candidate MCP artifact changed before owner approval")
    approval = record.get("owner_approval")
    approval_changed = False
    if isinstance(approval, dict) and approval.get("approved") is True:
        if str(approval.get("candidate_sha") or "") != candidate_sha:
            raise ReleaseManagerError("existing owner approval is bound to a different SHA")
        approval_source = str(approval.get("source") or source or "explicit_owner_instruction")
    else:
        approval_source = str(source or "explicit_owner_instruction")
        scope_review = record.get("manual_scope_review") or {}
        release_manifest = record.get("release_manifest") or {}
        transaction_binding = None
        if (scope_review.get("candidate_sha") == candidate_sha
                and scope_review.get("baseline_sha") == record.get("rollback_sha")
                and re.fullmatch(r"[0-9a-f]{64}", str(scope_review.get("scope_sha256") or ""))
                and isinstance(release_manifest, dict)
                and release_manifest.get("candidate_sha") == candidate_sha
                and release_manifest.get("rollback_sha") == record.get("rollback_sha")):
            transaction_binding = {
                "candidate_sha": candidate_sha,
                "rollback_sha": str(record["rollback_sha"]),
                "scope_sha256": str(scope_review["scope_sha256"]),
                "manifest_sha256": hashlib.sha256(json.dumps(
                    release_manifest, sort_keys=True, separators=(",", ":"),
                    ensure_ascii=False,
                ).encode("utf-8")).hexdigest(),
            }
        record["owner_approval"] = {
            "approved": True,
            "candidate_sha": candidate_sha,
            "source": approval_source,
            "recorded_at": now(),
            **({"transaction_binding": transaction_binding}
               if transaction_binding is not None else {}),
        }
        record.setdefault("history", []).append(
            {"at": now(), "state": "production_eligible", "gate": "owner_approval_recorded"}
        )
        approval_changed = True

    # The authenticated exact-SHA approval and native scope review are the
    # only human approvals. Do not create a second CCC material-review receipt.
    if str(record.get("risk_profile") or "") == "production_control_core":
        require_current_manual_scope_review(repo, state_root, record)
    material_review_changed = False

    if waive_ccc_material_review:
        # This is a one-release Owner constitutional exception to the separate
        # human material-review artifact ONLY. It never waives CCC technical
        # checks, scope review, rollback, freeze, drift or post-deploy evidence.
        if str(record.get("risk_profile") or "") != "production_control_core":
            raise ReleaseManagerError(
                "owner CCC material-review waiver is limited to production_control_core"
            )
        if str(source or "") != "explicit_owner_instruction":
            raise ReleaseManagerError(
                "owner CCC material-review waiver requires explicit owner instruction"
            )
        if not str(waiver_reason or "").strip():
            raise ReleaseManagerError("owner CCC material-review waiver requires a reason")
        scope = record.get("manual_scope_review")
        if (not isinstance(scope, dict) or scope.get("schema_version") != "1.0"
                or scope.get("candidate_sha") != candidate_sha
                or not re.fullmatch(r"[0-9a-f]{64}", str(scope.get("scope_sha256") or ""))):
            raise ReleaseManagerError(
                "owner CCC material-review waiver requires exact recorded scope review"
            )
        # Re-evaluate the recorded scope against current protected source and
        # parallel work before minting the waiver. A stale scope cannot inherit it.
        require_current_manual_scope_review(repo, state_root, record)
        expected = {
            "schema_version": "1.0",
            "status": "waived_by_owner",
            "one_time": True,
            "candidate_sha": candidate_sha,
            "scope_sha256": str(scope["scope_sha256"]),
            "recorded_by": "person-al",
            "source": "explicit_owner_instruction",
        }
        existing = record.get("owner_material_review_waiver")
        if existing is not None:
            if (not isinstance(existing, dict)
                    or any(existing.get(k) != v for k, v in expected.items())):
                raise ReleaseManagerError(
                    "existing owner CCC material-review waiver conflicts with exact release"
                )
        else:
            record["owner_material_review_waiver"] = {
                **expected,
                "reason": str(waiver_reason).strip()[:500],
                "recorded_at": now(),
            }
            record.setdefault("history", []).append({
                "at": now(), "state": "production_eligible",
                "gate": "owner_ccc_material_review_waiver_recorded",
                "scope_sha256": str(scope["scope_sha256"]),
            })
    if approval_changed or material_review_changed or waive_ccc_material_review:
        save_record(state_root, record)
    return record

def verify_signed_mcp_owner_request(
    state_root: Path, record: Mapping[str, Any],
    request: Mapping[str, Any], *,
    public_key: Any,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Independently validate MCP Owner OAuth signature and exact release.

    Returns only a validated proof. All callers must separately verify GitHub
    protected main, current release eligibility, immutable artifacts and
    active global/root production controls. The verifier never fabricates
    authority, deploys, changes freeze or accepts an unsigned request.
    """
    proof_module = _normal_owner_proof(state_root)
    EXACT_OWNER_OAUTH_SUBJECTS = proof_module.EXACT_OWNER_OAUTH_SUBJECTS
    OwnerReleaseProofDenied = proof_module.OwnerReleaseProofDenied
    verify_exact_owner_release = proof_module.verify_exact_owner_release
    read_retired_release_policy = proof_module.read_retired_release_policy
    require_retired_release_mode = proof_module.require_retired_release_mode
    candidate = str((record.get("release_candidate") or {}).get("candidate_sha") or "")
    rollback = str(record.get("rollback_sha") or "")
    review = record.get("manual_scope_review") or {}
    manifest = record.get("release_manifest") or {}
    signed = request.get("signed_owner_proof")
    src = str(request.get("source") or "")
    if (record.get("state") != "production_eligible"
            or not SHA.fullmatch(candidate) or not SHA.fullmatch(rollback)
            or not isinstance(review, Mapping) or not isinstance(manifest, Mapping)
            or review.get("candidate_sha") != candidate
            or review.get("baseline_sha") != rollback
            or manifest.get("candidate_sha") != candidate
            or manifest.get("rollback_sha") != rollback
            or request.get("release_id") != record_id(candidate)
            or request.get("candidate_sha") != candidate
            or request.get("approved_by") not in
                frozenset(EXACT_OWNER_OAUTH_SUBJECTS.values())
            or request.get("organization_id") != "aot"
            or not src.startswith("authenticated_jason_mcp_owner:owner-mcp-")
            or not isinstance(signed, Mapping)):
        raise ReleaseManagerError("signed MCP Owner request binding incomplete")
    try:
        retired_policy = read_retired_release_policy()
        if retired_policy is not None:
            require_retired_release_mode(state_root, retired_policy)
            proof_binding = {"expected_release_policy_sha256": retired_policy}
        else:
            snapshot = _freeze_marker_snapshot(state_root)
            proof_binding = {"expected_freeze_sha256": snapshot["sha256"]}
    except (OSError, ReleaseManagerError, OwnerReleaseProofDenied) as exc:
        raise ReleaseManagerError("signed MCP Owner decision requires verified release policy") from exc
    manifest_sha = hashlib.sha256(json.dumps(
        manifest, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    try:
        proof = verify_exact_owner_release(
            signed, public_key=public_key,
            expected_candidate_sha=candidate,
            expected_rollback_sha=rollback,
            expected_release_id=str(request["release_id"]),
            expected_scope_sha256=str(review.get("scope_sha256") or ""),
            expected_manifest_sha256=manifest_sha,
            **proof_binding,
            at=at or datetime.now(timezone.utc),
        )
    except OwnerReleaseProofDenied as exc:
        raise ReleaseManagerError(
            "signed MCP Owner approval rejected: " + str(exc)
        ) from exc
    if (src != "authenticated_jason_mcp_owner:" + proof["approval_id"]
            or request.get("approved_by") != proof["owner_principal"]):
        raise ReleaseManagerError("signed MCP Owner request identity/ID mismatched")
    return proof


def consume_owner_approval_requests(repo: Path, state_root: Path) -> int:
    request_root = state_root / "owner-approval-requests"
    if not request_root.exists():
        return 0
    processed_root = state_root / "owner-approval-requests-processed"
    count = 0
    for path in sorted(request_root.glob("*.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        if str(payload.get("schema_version") or "") != "1.0":
            raise ReleaseManagerError("owner approval request schema is invalid")
        release_id = str(payload.get("release_id") or "").strip().casefold()
        candidate_sha = exact_sha(str(payload.get("candidate_sha") or ""), "candidate_sha")
        approved_by = str(payload.get("approved_by") or "").strip()
        organization_id = str(payload.get("organization_id") or "").strip()
        if release_id != record_id(candidate_sha):
            raise ReleaseManagerError("owner approval request release ID does not match candidate SHA")
        if not approved_by or not organization_id:
            raise ReleaseManagerError("owner approval request identity metadata is incomplete")
        # A mutable request with an approved_by text field is not identity
        # evidence. Fail closed unless the live MCP issuer signed the entire
        # exact-action decision using a separately root-pinned public key.
        module_root = Path(__file__).resolve().parents[1] / "implementation"
        if str(module_root) not in sys.path:
            sys.path.insert(0, str(module_root))
        from kernel.signed_owner_release import read_pinned_root_owner_public_key
        key = read_pinned_root_owner_public_key(
            Path("/etc/jason-owner-release/verified-owner-public-key.json")
        )
        record = load_record(state_root, release_id)
        proof = verify_signed_mcp_owner_request(
            state_root, record, payload, public_key=key,
        )
        approve_release(
            repo,
            state_root,
            release_id=release_id,
            candidate_sha=candidate_sha,
            source="authenticated_signed_mcp_owner:" + proof["approval_id"],
        )
        processed_root.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination = processed_root / path.name
        if destination.exists():
            existing = json.loads(destination.read_text(encoding="utf-8"))
            if existing != payload:
                raise ReleaseManagerError("processed owner approval request conflicts with pending request")
            path.unlink()
        else:
            os.replace(path, destination)
        count += 1
    return count


def require_candidate_controller_for_preproduction(repo: Path, candidate_sha: str) -> None:
    """Refuse to certify a release using a superseded Production Manager.

    For a controller-changing release, the installed N controller cannot
    attest to the native preflight semantics of N+1. An operator must use the
    immutable reviewed candidate runner. No existing release record is changed
    by this guard and it never starts a production mutation.
    """
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    try:
        reviewed_bytes = subprocess.check_output(
            ["git", "-C", str(repo), "show",
             candidate_sha + ":tools/release_manager_host_runner.py"],
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ReleaseManagerError("candidate Production Manager source cannot be verified") from exc
    reviewed_digest = "sha256:" + hashlib.sha256(reviewed_bytes).hexdigest()
    if file_digest(CONTROLLER_SOURCE) != reviewed_digest:
        raise ReleaseManagerError(
            "preproduction requires the exact candidate Production Manager controller"
        )


def run_preproduction(repo: Path, state_root: Path, record: dict[str, Any]) -> dict[str, Any]:
    require_candidate_controller_for_preproduction(
        repo, str((record.get("release_candidate") or {}).get("candidate_sha") or ""),
    )
    gate_transition(repo, state_root, record, "preproduction")
    candidate = record["release_candidate"]
    image = str(candidate["image"])
    digest = str(candidate["artifact_digest"])
    mcp_image = str(candidate["mcp_image"])
    mcp_digest = str(candidate["mcp_artifact_digest"])
    if image_id(image) != digest:
        raise ReleaseManagerError("candidate image changed before pre-production")
    if image_id(mcp_image) != mcp_digest:
        raise ReleaseManagerError("candidate MCP image changed before pre-production")

    # Hold the existing serialized release lock only during the temporary
    # preproduction container lifecycle. The independent production watchdog
    # already defers while this lock is held; no container allowlist or drift
    # policy is weakened. This also prevents a concurrent production promotion
    # from starting while preproduction has a live ephemeral container.
    preprod_lock = acquire_production_transaction_lock(repo, state_root, record)
    name = ""
    scratch: Path | None = None
    try:
        recovery_context = None
        if isinstance(record.get("precreate_open_breaker_recovery"), Mapping):
            control = _read_protected_snapshot(state_root, "production-control-state.json")
            drift = _read_protected_snapshot(state_root, "production-drift.json")
            recovery_context = governed_open_breaker_recovery_context(
                repo, state_root, record, require_owner_approval=False,
                control=control, drift=drift,
                allowed_record_states=frozenset({"release_candidate", "preproduction"}),
                require_preproduction_evidence=False,
                require_manual_scope_review=False,
            )
            if recovery_context is None:
                raise ReleaseManagerError(
                    "preproduction recovery context no longer matches live degraded baseline"
                )
        live = live_runtime_unchecked_health() if recovery_context is not None else live_runtime()
        name, scratch = create_preprod_container(
            live=live,
            candidate_image=image,
            candidate_sha=str(candidate["candidate_sha"]),
            state_root=state_root,
            release_id=str(record["release_id"]),
        )
        run(["docker", "start", name])
        wait_health(name)
        verify_preprod_env(name, str(candidate["candidate_sha"]))
        preflight_contract_digest = production_preflight(
            repo,
            state_root,
            image,
            mcp_image,
            str(candidate["candidate_sha"]),
        )
        if (not isinstance(preflight_contract_digest, str)
                or not re.fullmatch(r"sha256:[0-9a-f]{64}", preflight_contract_digest)):
            raise ReleaseManagerError("preproduction native deployment contract not proven")
        rollback_image = image_id("jason-runtime:rollback-current")
        if not rollback_image:
            raise ReleaseManagerError("runtime rollback-current image alias is unavailable")
        mcp_rollback_image = image_id("jason-mcp:rollback-current")
        if not mcp_rollback_image:
            raise ReleaseManagerError("MCP rollback-current image alias is unavailable")
        record["preproduction"] = {
            "deployed_sha": candidate["candidate_sha"],
            "artifact_digest": digest,
            "mcp_artifact_digest": mcp_digest,
            "acceptance_passed": True,
            "native_deploy_contract_digest": preflight_contract_digest,
            "sqlite_snapshot_consistency_checked": True,
            "failure_path_tests_passed": True,
            "rollback_readiness_passed": True,
            "writable_state_isolated": True,
            "provider_mutations_disabled": True,
            "verified_at": now(),
        }
        gate_transition(repo, state_root, record, "preprod_verified")
        gate_transition(repo, state_root, record, "production_eligible")
        write_owner_notification_event(
            state_root, record, "production_queue_entered"
        )
        save_record(state_root, record)
        return record
    finally:
        try:
            if name:
                subprocess.run(["docker", "rm", "-f", name], check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if scratch and scratch.exists():
                shutil.rmtree(scratch, ignore_errors=True)
        finally:
            # No stale lock if preproduction fails in health, CCC preflight,
            # rollback verification, or even the cleanup subprocess.
            release_production_transaction_lock(preprod_lock)


def publish_production_closeout(repo: Path, candidate_sha: str) -> dict[str, str]:
    script = repo / "tools" / "publish_documentation_reconciliation.sh"
    if not script.is_file():
        raise ReleaseManagerError("production evidence publisher is missing")
    env = os.environ.copy()
    env["JASON_DOCUMENTATION_REPO_ROOT"] = str(repo)
    publication = run(
        [str(script), "production", candidate_sha],
        cwd=repo,
        env=env,
        timeout=120,
    )
    if "DOCUMENTATION_SUCCESS_RECONCILIATION=PASS mode=production" not in publication:
        raise ReleaseManagerError("production documentation reconciliation did not pass")
    if "CONTROL_BOARD_PUBLICATION=PASS" not in publication:
        raise ReleaseManagerError("production control-board publication did not pass")
    return {
        "documentation": "pass",
        "control_board": "pass",
    }


def pending_administrative_closeout(record: dict[str, Any]) -> None:
    """Persist noncritical work before closing an otherwise verified release."""
    record["administrative_closeout"] = {
        "schema_version": "1.0",
        "documentation_control_board": {"status": "pending", "attempts": 0},
        "owner_notification": {"status": "pending", "attempts": 0},
        "needs_retry": True,
    }
    production = record.get("production") or {}
    production["documentation_reconciliation"] = "pending"
    production["control_board_publication"] = "pending"
    production["owner_notification"] = "pending"
    record["production"] = production


def run_administrative_closeout(
    repo: Path, state_root: Path, record: dict[str, Any],
) -> dict[str, Any]:
    """Retry post-verification publications without changing production state.

    This function must be called AFTER the release has closed and committed its
    last-known-good manifest, never from inside the rollback transaction's
    exception handler. Errors stay in release evidence for later retry.
    """
    candidate = exact_sha(
        str((record.get("release_candidate") or {}).get("candidate_sha") or ""),
        "candidate_sha",
    )
    if (record.get("state") != "closed"
            or (record.get("production") or {}).get("live_sha") != candidate
            or not (record.get("production") or {}).get("verified_at")):
        raise ReleaseManagerError("secondary closeout requires a fully verified closed release")
    work = record.get("administrative_closeout")
    if not isinstance(work, dict) or work.get("schema_version") != "1.0":
        raise ReleaseManagerError("secondary closeout has no recorded post-verification queue")
    for key in ("documentation_control_board", "owner_notification"):
        if not isinstance(work.get(key), dict):
            raise ReleaseManagerError("secondary closeout queue is malformed")

    doc = work["documentation_control_board"]
    if doc.get("status") != "pass":
        doc["attempts"] = int(doc.get("attempts") or 0) + 1
        doc["last_attempt_at"] = now()
        try:
            result = publish_production_closeout(repo, candidate)
            if result != {"documentation": "pass", "control_board": "pass"}:
                raise ReleaseManagerError("secondary publisher did not prove both outputs")
        except Exception as exc:
            doc["status"] = "pending"
            doc["last_error_type"] = type(exc).__name__[:100]
            # Avoid propagating output containing provider URLs/tokens or
            # arbitrary exception strings into owner notification payloads.
            doc["reason"] = "documentation_or_control_board_publication_failed"
            record["production"]["documentation_reconciliation"] = "pending"
            record["production"]["control_board_publication"] = "pending"
        else:
            doc["status"] = "pass"
            doc.pop("last_error_type", None)
            doc.pop("reason", None)
            doc["completed_at"] = now()
            record["production"]["documentation_reconciliation"] = "pass"
            record["production"]["control_board_publication"] = "pass"

    notification = work["owner_notification"]
    if notification.get("status") != "pass":
        notification["attempts"] = int(notification.get("attempts") or 0) + 1
        notification["last_attempt_at"] = now()
        try:
            write_owner_notification_event(
                state_root, record, "production_queue_completed",
                owner_action=(
                    "Production verified; documentation/control-board closeout is "
                    "pending retry."
                    if doc["status"] != "pass" else ""
                ),
            )
        except Exception as exc:
            notification["status"] = "pending"
            notification["last_error_type"] = type(exc).__name__[:100]
            notification["reason"] = "owner_notification_publication_failed"
            record["production"]["owner_notification"] = "pending"
        else:
            notification["status"] = "pass"
            notification.pop("last_error_type", None)
            notification.pop("reason", None)
            notification["completed_at"] = now()
            record["production"]["owner_notification"] = "pass"

    work["needs_retry"] = any(work[key]["status"] != "pass" for key in (
        "documentation_control_board", "owner_notification",
    ))
    work["last_attempt_at"] = now()
    record["administrative_closeout"] = work
    save_record(state_root, record)
    return record


def retry_administrative_closeout(
    repo: Path, state_root: Path, release_id: str,
) -> dict[str, Any]:
    """Explicit bounded retry: no deploy, approval, CCC or LKG write."""
    record = load_record(state_root, release_id)
    lock = acquire_production_transaction_lock(repo, state_root, record)
    try:
        record = load_record(state_root, release_id)
        sha = exact_sha(
            str((record.get("release_candidate") or {}).get("candidate_sha") or ""),
            "candidate_sha",
        )
        if output(["git", "-C", str(repo), "rev-parse", "HEAD"]).strip() != sha:
            raise ReleaseManagerError("secondary retry requires exact historical source checkout")
        if output(["git", "-C", str(repo), "status", "--porcelain"]).strip():
            raise ReleaseManagerError("secondary retry cannot use dirty release checkout")
        # Never publish a stale production status or stale owner completion
        # notification after newer releases have replaced this candidate.
        live_production_alignment(sha)
        return run_administrative_closeout(repo, state_root, record)
    finally:
        release_production_transaction_lock(lock)


def retry_due_administrative_closeouts(
    repo: Path, state_root: Path, *, retry_interval_minutes: int = 15,
) -> int:
    """Bounded post-verify retry on the existing five-minute manager cadence.

    Never treats a stale closed release as current, never invokes promotion,
    and never retries a secondary task inside a rollback-critical transaction.
    Errors are journaled; evidence remains pending for the next scheduled tick.
    """
    root = state_root / "records"
    if not root.is_dir():
        return 0
    candidates: list[tuple[str, str]] = []
    moment = datetime.now(timezone.utc)
    for path in sorted(root.glob("release-*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("state") != "closed":
                continue
            pending = record.get("administrative_closeout")
            if not isinstance(pending, dict) or pending.get("needs_retry") is not True:
                continue
            sha = exact_sha(str((record.get("release_candidate") or {}).get("candidate_sha") or ""), "candidate_sha")
            if ((record.get("production") or {}).get("live_sha") != sha
                    or record.get("release_id") != record_id(sha)):
                continue
            attempted = pending.get("last_attempt_at")
            if attempted:
                age = (moment - datetime.fromisoformat(str(attempted))).total_seconds()
                if age < retry_interval_minutes * 60:
                    continue
            candidates.append((sha, str(record["release_id"])))
        except (OSError, json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
            print("RELEASE_CLOSEOUT_RETRY=INVALID_QUEUE_EVIDENCE type=" + type(exc).__name__, flush=True)
    if not candidates:
        return 0
    # At most one retry per scheduler tick. A release still serving production
    # must be fully aligned; stale closed releases never publish success.
    sha, release_id = candidates[-1]
    work: Path | None = None
    try:
        record = load_record(state_root, release_id)
        lock = acquire_production_transaction_lock(repo, state_root, record)
    except ReleaseManagerBusy:
        print("RELEASE_CLOSEOUT_RETRY=DEFERRED_ACTIVE_TRANSACTION", flush=True)
        return 0
    except (OSError, ReleaseManagerError) as exc:
        print("RELEASE_CLOSEOUT_RETRY=GATE_UNAVAILABLE type=" + type(exc).__name__, flush=True)
        return 0
    try:
        record = load_record(state_root, release_id)
        if record.get("state") != "closed" or (
                record.get("administrative_closeout") or {}).get("needs_retry") is not True:
            return 0
        live_production_alignment(sha)
        work = worktree(repo, state_root, sha)
        record = run_administrative_closeout(work, state_root, record)
        print("RELEASE_CLOSEOUT_RETRY=" + (
            "PENDING" if record["administrative_closeout"]["needs_retry"] else "COMPLETE"
        ) + " release=" + release_id, flush=True)
        return 1
    except (OSError, ReleaseManagerError, subprocess.SubprocessError) as exc:
        print("RELEASE_CLOSEOUT_RETRY=DEFERRED type=" + type(exc).__name__ + " release=" + release_id, flush=True)
        return 0
    finally:
        if work is not None:
            remove_worktree(repo, work)
        release_production_transaction_lock(lock)


def validate_release_record_contract(record: dict[str, Any]) -> None:
    """Reject legacy/incomplete release evidence before production mutation.

    A historical record produced by an older controller may have passed CI
    and preproduction without ever constructing final closeout fields.
    """
    candidate = record.get('release_candidate') or {}
    manifest = record.get('release_manifest')
    risk = record.get('risk_profile')
    sha = str(candidate.get('candidate_sha') or '')
    rollback = str(record.get('rollback_sha') or '')
    # create_record/classify_change_risk emits the canonical enum string.
    # Earlier test records may carry a structured risk object; preserve that
    # compatible form, while rejecting absent, empty or unknown classifications.
    allowed_risks = {'normal', 'production_repair', 'production_control_core', 'schema_or_contract'}
    risk_valid = (
        isinstance(risk, str) and risk in allowed_risks
        or isinstance(risk, dict) and bool(risk)
    )
    if not isinstance(manifest, dict) or not risk_valid:
        raise ReleaseManagerError('release record lacks valid release_manifest or risk_profile; reprepare through current controller')
    if not SHA.fullmatch(sha) or not SHA.fullmatch(rollback):
        raise ReleaseManagerError('release record has invalid exact revision identities')
    if manifest.get('candidate_sha') != sha or manifest.get('rollback_sha') != rollback:
        raise ReleaseManagerError('release manifest identities do not match candidate and rollback baseline')
    if manifest.get('risk_profile') != risk:
        raise ReleaseManagerError('release manifest risk classification differs from release record')


def verified_owner_material_review_waiver(
    record: Mapping[str, Any], candidate_sha: str,
) -> dict[str, Any] | None:
    """Return one exact Owner waiver or fail closed on malformed evidence.

    The waiver is release-scoped governance evidence, never a CCC PASS.
    """
    waiver = record.get("owner_material_review_waiver")
    if waiver is None:
        return None
    if not isinstance(waiver, Mapping):
        raise ReleaseManagerError("owner CCC material-review waiver is malformed")
    sha = exact_sha(candidate_sha, "candidate_sha")
    owner = record.get("owner_approval")
    scope = record.get("manual_scope_review")
    required = {
        "schema_version": "1.0",
        "status": "waived_by_owner",
        "one_time": True,
        "candidate_sha": sha,
        "recorded_by": "person-al",
        "source": "explicit_owner_instruction",
    }
    if any(waiver.get(k) != v for k, v in required.items()):
        raise ReleaseManagerError("owner CCC material-review waiver identity is invalid")
    if str(record.get("risk_profile") or "") != "production_control_core":
        raise ReleaseManagerError("owner CCC material-review waiver risk class is invalid")
    if (not isinstance(owner, Mapping) or owner.get("approved") is not True
            or owner.get("candidate_sha") != sha):
        raise ReleaseManagerError("owner CCC material-review waiver lacks exact owner approval")
    if (not isinstance(scope, Mapping) or scope.get("schema_version") != "1.0"
            or scope.get("candidate_sha") != sha
            or waiver.get("scope_sha256") != scope.get("scope_sha256")
            or not re.fullmatch(r"[0-9a-f]{64}", str(scope.get("scope_sha256") or ""))):
        raise ReleaseManagerError("owner CCC material-review waiver scope binding is invalid")
    if not str(waiver.get("reason") or "").strip() or not str(waiver.get("recorded_at") or "").strip():
        raise ReleaseManagerError("owner CCC material-review waiver rationale is incomplete")
    return {
        "schema_version": "1.0",
        "status": "waived_by_owner",
        "one_time": True,
        "candidate_sha": sha,
        "scope_sha256": str(scope["scope_sha256"]),
        "recorded_by": "person-al",
        "source": "explicit_owner_instruction",
        "reason": str(waiver["reason"]),
        "recorded_at": str(waiver["recorded_at"]),
    }


CCC_REQUIRED_CHECKS = frozenset({
    "checker-currentness", "runtime-source-alignment", "j002-article-matrix",
    "system-registry", "j900-release-validation",
    "mcp-constitutional-production-equivalent", "systemd-failed-units",
    "prometheus-targets", "openclaw-authority-health", "immutable-runtime-release",
    "mcp-governance-boundary", "governed-provider-boundary-canaries",
})


def verify_release_ccc_report(
    report: dict[str, Any], *, candidate_sha: str, runtime_sha: str,
    before_mutation: bool, owner_material_review_waiver: Mapping[str, Any] | None = None,
    recovery_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Fail closed on any CCC exception other than expected predeploy alignment.

    A runtime-changing candidate cannot align with LIVE runtime before deployment.
    This grants no CCC PASS: it only admits a scoped transition supported by
    immutable preprod artifacts and a mandatory post-deploy PASS/rollback.
    """
    if report.get("schema_version") != "1.0":
        raise ReleaseManagerError("CCC evidence schema is not recognized")
    if report.get("source_revision") != exact_sha(candidate_sha, "candidate_sha"):
        raise ReleaseManagerError("CCC evidence source is not the exact release candidate")
    if report.get("runtime_revision") != exact_sha(runtime_sha, "runtime_sha"):
        raise ReleaseManagerError("CCC evidence runtime revision does not match expected live revision")
    if str(report.get("trigger") or "") not in {"material_change", "cadence"}:
        raise ReleaseManagerError("CCC evidence must be a forced material/cadence review")
    if not str(report.get("run_id") or "").strip():
        raise ReleaseManagerError("CCC evidence run identifier is missing")
    checks = report.get("checks")
    if not isinstance(checks, list):
        raise ReleaseManagerError("CCC evidence checks are missing")
    indexed: dict[str, str] = {}
    for entry in checks:
        if not isinstance(entry, dict):
            raise ReleaseManagerError("CCC evidence includes malformed check")
        key = str(entry.get("check_id") or "")
        if not key or key in indexed:
            raise ReleaseManagerError("CCC evidence has an empty or duplicate check")
        indexed[key] = str(entry.get("status") or "")
    required = CCC_REQUIRED_CHECKS | (
        {"material-change-owner-review"} if report.get("material_changes") else set()
    )
    missing = required - set(indexed)
    if missing:
        raise ReleaseManagerError("CCC mandatory checks are missing: " + ", ".join(sorted(missing)))
    exceptional = {key: status for key, status in indexed.items() if status != "PASS"}
    review_entry = next((
        entry for entry in checks
        if entry.get("check_id") == "material-change-owner-review"
    ), {})
    material_paths = report.get("material_changes")
    review_evidence = review_entry.get("evidence")
    review_pending = (
        isinstance(material_paths, list) and bool(material_paths)
        and all(isinstance(path, str) and path for path in material_paths)
        and review_entry.get("status") == "NOT_PROVEN"
        and review_entry.get("detail")
            == "Material change requires an exact owner review record for this source revision."
        and isinstance(review_evidence, dict)
        and review_evidence.get("paths") == material_paths
    )
    waiver = dict(owner_material_review_waiver) if owner_material_review_waiver else None
    if waiver is not None and waiver.get("candidate_sha") != candidate_sha:
        raise ReleaseManagerError("owner CCC material-review waiver does not match CCC candidate")
    if before_mutation:
        expected = {"runtime-source-alignment": "NOT_PROVEN"}
        if not (report.get("status") == "PASS" and not exceptional or
                report.get("status") == "NOT_PROVEN" and exceptional == expected):
            # Report schema, exact source/runtime identities and all required
            # checks were validated above. A *sole* known checker-currentness
            # gap is an operational upgrade prerequisite, not a failed
            # deployment. No production state has been mutated at this gate.
            upgrade_only = (
                report.get("status") == "NOT_PROVEN"
                and exceptional in (
                    {"checker-currentness": "NOT_PROVEN"},
                    {
                        "checker-currentness": "NOT_PROVEN",
                        "runtime-source-alignment": "NOT_PROVEN",
                    },
                )
            )
            if upgrade_only:
                raise CCCCheckerUpgradeRequired(
                    "pre-mutation CCC requires independently certified checker upgrade"
                )
            # A report from the current trusted checker can independently
            # attest the absence of the *separate* human material review.
            # Only the canonical missing-review detail and exact path evidence
            # constitute a deferrable human dependency. Neither the owner
            # release approval nor an arbitrary NOT_PROVEN check is sufficient.
            expected_review_status = {
                "material-change-owner-review": "NOT_PROVEN",
            }
            expected_review_and_alignment = {
                **expected_review_status,
                "runtime-source-alignment": "NOT_PROVEN",
            }
            review_exception = (
                report.get("status") == "NOT_PROVEN"
                and review_pending
                and exceptional in (expected_review_status, expected_review_and_alignment)
            )
            if review_exception and waiver is not None:
                mode = (
                    "candidate_transition_owner_material_review_waiver"
                    if "runtime-source-alignment" in exceptional
                    else "owner_material_review_waiver"
                )
            elif review_exception:
                raise CCCMaterialReviewRequired(
                    "pre-mutation CCC requires independently recorded exact-owner material review"
                )
            elif _recovery_preflight_ccc_exception(
                report, exceptional, recovery_context
            ):
                mode = "approved_provider_identity_recovery_preflight"
            else:
                raise ReleaseManagerError("pre-mutation CCC denied: " + str(exceptional)[:300])
        else:
            mode = "candidate_transition" if exceptional else "aligned"
    else:
        waiver_only = (
            waiver is not None
            and report.get("status") == "NOT_PROVEN"
            and review_pending
            and exceptional == {"material-change-owner-review": "NOT_PROVEN"}
        )
        if report.get("status") == "PASS" and not exceptional:
            mode = "live_certified"
        elif waiver_only:
            mode = "live_certified_owner_material_review_waiver"
        else:
            raise ReleaseManagerError("post-mutation CCC did not certify exact live candidate")
    return {
        "status": report["status"], "mode": mode,
        "owner_material_review_waiver": waiver,
        "technical_checks_passed": all(
            status == "PASS" for key, status in indexed.items()
            if key != "material-change-owner-review"
            and not (before_mutation and key == "runtime-source-alignment")
        ),
        "recovery_preflight_exception": (
            mode == "approved_provider_identity_recovery_preflight"
        ),
        "source_revision": candidate_sha, "runtime_revision": runtime_sha,
        "run_id": str(report.get("run_id") or ""),
        "finished_at": str(report.get("finished_at") or ""),
        "checks": indexed,
    }


# Keep the CCC itself authoritative. The only permitted bounded retry is an
# independently refreshed post-deployment checker report whose sole failing
# check is an approved bounded transient monitoring failure or an exact,
# read-only provider exception. Neither failing report is accepted as PASS.
# Every report remains subject to exact SHA, required checks and freshness.
CCC_POSTFLIGHT_MONITORING_RETRY_DELAYS = (15, 20, 25)
# A live, governed provider read may briefly raise at provider initialization
# or transport level. These are never PASS. Two fresh *full* CCC reruns are
# allowed only for the specific reviewed read canaries, with unchanged exact
# source/runtime identity, all other gates passing, and new report identifiers.
CCC_POSTFLIGHT_PROVIDER_EXCEPTION_RETRY_DELAYS = (10, 15)
CCC_RETRYABLE_READ_CANARIES = {
    # Both Datto checks are read-only. If provider initialization or transient
    # SQLite contention raises during a live read, the independent checker may
    # run a bounded, FRESH full CCC report. A failed report never counts as PASS.
    # Incident 2026-10-22: two Datto-only exceptions did not qualify because
    # this mapping omitted endpoint.device.read, stranding an approved release.
    "datto_rmm": "endpoint.device.read",
    "datto_edr": "endpoint.security.status.read",
    "dnsfilter": "dns.protection.organization.read",
}


def retryable_ccc_provider_exceptions(report: Mapping[str, Any]) -> bool:
    """Classify only named exception records, never auth/denial/data failures."""
    if report.get("status") != "FAIL":
        return False
    checks = report.get("checks")
    if not isinstance(checks, list):
        return False
    failed = [check for check in checks
              if isinstance(check, Mapping) and check.get("status") != "PASS"]
    if (len(failed) != 1
            or failed[0].get("check_id") != "governed-provider-boundary-canaries"
            or failed[0].get("status") != "FAIL"):
        return False
    evidence = failed[0].get("evidence")
    if not isinstance(evidence, Mapping):
        return False
    failures = evidence.get("failures")
    results = evidence.get("results")
    expected_count = evidence.get("expected_canary_count")
    if (not isinstance(failures, list) or not 1 <= len(failures) <= 2
            or not isinstance(results, list)
            or type(expected_count) is not int or not 4 <= expected_count <= 25
            or len(results) != expected_count):
        return False
    names = [row.get("name") for row in results if isinstance(row, Mapping)]
    if len(names) != len(results) or len(set(names)) != len(names):
        return False
    seen: set[str] = set()
    for entry in failures:
        if not isinstance(entry, Mapping):
            return False
        name = entry.get("name")
        expected = entry.get("expected")
        if (not isinstance(name, str) or name not in CCC_RETRYABLE_READ_CANARIES
                or name in seen
                or entry.get("status") != "exception"
                or entry.get("expected_status") != "succeeded"
                or not isinstance(expected, Mapping)
                or expected.get("expected_status") != "succeeded"
                or expected.get("name") != name
                or expected.get("capability") != CCC_RETRYABLE_READ_CANARIES[name]
                or expected.get("expected_provider") != name):
            return False
        seen.add(name)
    indexed = [entry for entry in results if isinstance(entry, Mapping)
               and entry.get("name") in seen]
    return (len(indexed) == len(seen)
            and all(entry.get("status") == "exception" for entry in indexed))


def _recovery_preflight_ccc_exception(
    report: Mapping[str, Any],
    exceptional: Mapping[str, str],
    recovery_context: Mapping[str, Any] | None,
) -> bool:
    """Allow only the exact pre-existing provider/authority recovery signature.

    This is intentionally narrower than the open-breaker profile itself. It is
    valid only before mutation, only for the reviewed provider identity recovery
    profile, and only when CCC evidence proves the known Autotask AppRole auth
    failure plus the bounded authority/watchdog failed-unit set. It never turns
    a failed CCC report into PASS; the caller records a distinct recovery mode.
    Post-mutation CCC does not call this helper and must fully certify production.
    """
    if not isinstance(recovery_context, Mapping):
        return False
    required_base_exceptional = {
        "runtime-source-alignment": "NOT_PROVEN",
    }
    allowed_exceptional = {
        **required_base_exceptional,
        "governed-provider-boundary-canaries": "FAIL",
        "systemd-failed-units": "FAIL",
        "openclaw-authority-health": "FAIL",
    }
    if (
        recovery_context.get("schema_version") != "1.0"
        or recovery_context.get("profile_id") != "provider_identity_and_authority_recovery"
        or recovery_context.get("owner_approval_required") is not True
        or report.get("status") != "FAIL"
        or any(exceptional.get(key) != value for key, value in required_base_exceptional.items())
        or any(allowed_exceptional.get(key) != value for key, value in exceptional.items())
    ):
        return False
    checks = report.get("checks")
    if not isinstance(checks, list):
        return False
    indexed = {
        str(row.get("check_id") or ""): row
        for row in checks if isinstance(row, Mapping)
    }
    if exceptional.get("systemd-failed-units") == "FAIL":
        failed_units = (
            (indexed.get("systemd-failed-units") or {}).get("evidence") or {}
        ).get("failed_units")
        if not isinstance(failed_units, list) or not failed_units:
            return False
        observed_units: set[str] = set()
        for value in failed_units:
            if not isinstance(value, str):
                return False
            match = re.search(r"(jason-[a-z0-9_.@-]+\.service)", value)
            if match is None:
                return False
            observed_units.add(match.group(1))
        allowed_units = {
            "jason-openclaw-authority-full-integrity.service",
            "jason-openclaw-authority-health.service",
            "jason-production-drift-watchdog.service",
        }
        if not observed_units.issubset(allowed_units):
            return False
    if exceptional.get("openclaw-authority-health") == "FAIL":
        auth_health = indexed.get("openclaw-authority-health") or {}
        if auth_health.get("status") != "FAIL":
            return False
    canary = indexed.get("governed-provider-boundary-canaries") or {}
    # The provider fault that originally selected this recovery profile may heal
    # before the authority-integrity services can be repaired. A fresh CCC PASS
    # for all governed provider canaries narrows the pre-mutation exception; it
    # must not make the recovery impossible. Admit only when at least one of the
    # already-reviewed authority-health failures remains and no provider canary
    # is exceptional. Post-mutation CCC never calls this recovery exception.
    if canary.get("status") == "PASS":
        return (
            "governed-provider-boundary-canaries" not in exceptional
            and (
                exceptional.get("systemd-failed-units") == "FAIL"
                or exceptional.get("openclaw-authority-health") == "FAIL"
            )
        )
    if exceptional.get("governed-provider-boundary-canaries") != "FAIL":
        return False
    evidence = canary.get("evidence")
    if not isinstance(evidence, Mapping):
        return False
    failures = evidence.get("failures")
    results = evidence.get("results")
    if (
        not isinstance(failures, list) or len(failures) != 1
        or not isinstance(results, list)
    ):
        return False
    failure = failures[0]
    if not isinstance(failure, Mapping):
        return False
    if (
        failure.get("name") != "autotask"
        or failure.get("provider") != "autotask"
        or failure.get("status") != "failed"
        or failure.get("error_code") != "OPENBAO_AUTH_FAILED"
        or failure.get("expected_status") != "denied"
    ):
        return False
    matching = [
        row for row in results
        if isinstance(row, Mapping) and row.get("name") == "autotask"
    ]
    if len(matching) != 1:
        return False
    observed = matching[0]
    return (
        observed.get("provider") == "autotask"
        and observed.get("status") == "failed"
        and observed.get("error_code") == "OPENBAO_AUTH_FAILED"
    )


def run_release_ccc_gate(
    candidate_sha: str, runtime_sha: str, *, before_mutation: bool,
    owner_material_review_waiver: Mapping[str, Any] | None = None,
    recovery_context: Mapping[str, Any] | None = None,
    ccc_runner: Path = Path("/opt/jason/ccc-current/tools/run_ccc.py"),
    ccc_config: Path = Path("/var/lib/jason/ccc/ccc.json"),
    latest: Path = Path("/var/lib/jason/ccc/latest.json"),
) -> dict[str, Any]:
    """Demand a fresh independent CCC PASS; boundedly recheck scrape races.

    Never reinterpret FAIL as PASS. For a single transient monitoring FAIL,
    request a completely new checker run while keeping the production
    transaction lock held. All non-monitoring failures fail immediately.
    """
    if not ccc_runner.is_file() or not ccc_config.is_file():
        raise ReleaseManagerError("independent CCC checker/config unavailable")
    failed_monitoring_runs: list[str] = []
    failed_provider_runs: list[str] = []
    max_runs = (1 + len(CCC_POSTFLIGHT_MONITORING_RETRY_DELAYS)
                + len(CCC_POSTFLIGHT_PROVIDER_EXCEPTION_RETRY_DELAYS))
    for _ in range(max_runs):
        started = datetime.now(timezone.utc)
        try:
            completed = subprocess.run(
                ["python3", str(ccc_runner), "--config", str(ccc_config),
                 "--force", "--trigger", "material_change",
                 "--candidate-sha", candidate_sha],
                text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                check=False, timeout=300,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ReleaseManagerError("independent CCC execution did not complete") from exc
        if not latest.is_file():
            raise ReleaseManagerError("independent CCC did not persist a report")
        report = json.loads(latest.read_text(encoding="utf-8"))
        if not isinstance(report, dict):
            raise ReleaseManagerError("CCC report is not a JSON object")
        try:
            finished = datetime.fromisoformat(str(report.get("finished_at") or ""))
        except (ValueError, TypeError) as exc:
            raise ReleaseManagerError("CCC completion timestamp missing") from exc
        if (finished.tzinfo is None or
                finished < started - timedelta(seconds=2) or
                finished > datetime.now(timezone.utc) + timedelta(seconds=15)):
            raise ReleaseManagerError(
                "CCC report is stale, future-dated or not independently refreshed"
            )
        try:
            evidence = verify_release_ccc_report(
                report, candidate_sha=candidate_sha, runtime_sha=runtime_sha,
                before_mutation=before_mutation,
                owner_material_review_waiver=owner_material_review_waiver,
                recovery_context=recovery_context,
            )
        except ReleaseManagerError as exc:
            # verify_release_ccc_report checked exact candidate and runtime SHA,
            # required check set, unique IDs, and report schema BEFORE raising
            # this specific failure. A missing/unverified check can never retry.
            nonpassing = [
                (x["check_id"], x["status"]) for x in report["checks"]
                if x["status"] != "PASS"
            ] if isinstance(report.get("checks"), list) else []
            transient = (
                not before_mutation
                and str(exc) == "post-mutation CCC did not certify exact live candidate"
                and report.get("status") == "FAIL"
                and nonpassing == [("prometheus-targets", "FAIL")]
                and completed.returncode != 0
            )
            provider_exception = (
                not before_mutation
                and str(exc) == "post-mutation CCC did not certify exact live candidate"
                and completed.returncode != 0
                and retryable_ccc_provider_exceptions(report)
            )
            if transient and len(failed_monitoring_runs) < len(CCC_POSTFLIGHT_MONITORING_RETRY_DELAYS):
                run_id = str(report["run_id"])
                if run_id in failed_monitoring_runs or run_id in failed_provider_runs:
                    raise ReleaseManagerError("CCC repeated a prior monitoring report")
                retry_index = len(failed_monitoring_runs)
                failed_monitoring_runs.append(run_id)
                print(
                    f"CCC_MONITORING_TRANSIENT=RECHECK run_id={run_id} "
                    f"attempt={retry_index + 1}",
                    flush=True,
                )
                time.sleep(CCC_POSTFLIGHT_MONITORING_RETRY_DELAYS[retry_index])
                continue
            if provider_exception and len(failed_provider_runs) < len(CCC_POSTFLIGHT_PROVIDER_EXCEPTION_RETRY_DELAYS):
                run_id = str(report["run_id"])
                if run_id in failed_monitoring_runs or run_id in failed_provider_runs:
                    raise ReleaseManagerError("CCC repeated a prior provider canary report")
                retry_index = len(failed_provider_runs)
                failed_provider_runs.append(run_id)
                print(
                    f"CCC_PROVIDER_CANARY_EXCEPTION=RECHECK run_id={run_id} "
                    f"attempt={retry_index + 1}",
                    flush=True,
                )
                time.sleep(CCC_POSTFLIGHT_PROVIDER_EXCEPTION_RETRY_DELAYS[retry_index])
                continue
            raise
        if completed.returncode != 0:
            accepted_waiver_report = (
                evidence.get("status") == "NOT_PROVEN"
                and evidence.get("owner_material_review_waiver") is not None
                and evidence.get("technical_checks_passed") is True
                and evidence.get("mode") in {
                    "owner_material_review_waiver",
                    "candidate_transition_owner_material_review_waiver",
                    "live_certified_owner_material_review_waiver",
                }
            )
            accepted_candidate_transition = (
                before_mutation
                and evidence.get("status") == "NOT_PROVEN"
                and evidence.get("mode") == "candidate_transition"
                and evidence.get("technical_checks_passed") is True
                and [
                    (x.get("check_id"), x.get("status"))
                    for x in report.get("checks", [])
                    if isinstance(x, Mapping) and x.get("status") != "PASS"
                ] == [("runtime-source-alignment", "NOT_PROVEN")]
            )
            accepted_recovery_preflight = (
                before_mutation
                and evidence.get("status") == "FAIL"
                and evidence.get("mode")
                    == "approved_provider_identity_recovery_preflight"
                and evidence.get("recovery_preflight_exception") is True
            )
            if (not accepted_waiver_report and not accepted_candidate_transition
                    and not accepted_recovery_preflight and evidence["status"] == "PASS"):
                raise ReleaseManagerError("independent CCC process failed despite PASS report")
            if (not accepted_waiver_report and not accepted_candidate_transition
                    and not accepted_recovery_preflight and evidence["status"] != "PASS"):
                raise ReleaseManagerError("independent CCC process failed without accepted exception")
        if failed_monitoring_runs or failed_provider_runs:
            if str(evidence["run_id"]) in (*failed_monitoring_runs, *failed_provider_runs):
                raise ReleaseManagerError("CCC reused an earlier failed report identifier")
        if failed_monitoring_runs:
            evidence["transient_monitoring_retries"] = len(failed_monitoring_runs)
            evidence["failed_monitoring_run_ids"] = failed_monitoring_runs
        if failed_provider_runs:
            evidence["transient_provider_exception_retries"] = len(failed_provider_runs)
            evidence["failed_provider_exception_run_ids"] = failed_provider_runs
        return evidence
    raise ReleaseManagerError("independent CCC postflight checks never certified")



# Recovery of a script that started but returned nonzero must not assume the
# subordinate deploy_live_container.py successfully restored everything. Its
# best-effort Docker rename/start and tag restoration intentionally use
# check=False; a preflight error, however, may leave the baseline untouched.
# Pin only these two known image surfaces and verified LKG image IDs.
_ROLLBACK_SURFACE_TAGS = {
    "runtime": ("jason-runtime:rollback-current", "jason-runtime:production"),
    "mcp": ("jason-mcp:rollback-current", "jason-mcp:production"),
}


def rollback_surface_is_verified(
    surface: str, rollback_sha: str, baseline_manifest: dict[str, Any],
) -> bool:
    if surface not in _ROLLBACK_SURFACE_TAGS:
        raise ReleaseManagerError("unsupported rollback surface")
    expected_id = str(baseline_manifest[f"{surface}_image_id"])
    try:
        current = live_runtime() if surface == "runtime" else live_mcp()
        production_tag = _ROLLBACK_SURFACE_TAGS[surface][1]
        return (
            current["revision"] == rollback_sha
            and current["image_id"] == expected_id
            and image_id(production_tag) == expected_id
        )
    except (KeyError, ValueError, ReleaseManagerError, subprocess.CalledProcessError, OSError):
        # Unreadable state is not a proof of successful rollback.
        return False


def pin_exact_rollback_image(
    surface: str, baseline_manifest: dict[str, Any],
) -> None:
    """Repair only a stale rollback-current tag from immutable LKG evidence.

    A failed forward deploy may occur before the helper retags rollback-current,
    leaving the *previous-previous* image. Never use that stale alias to
    restore a release with a different exact rollback SHA.
    """
    if surface not in _ROLLBACK_SURFACE_TAGS:
        raise ReleaseManagerError("unsupported rollback surface")
    expected_id = str(baseline_manifest[f"{surface}_image_id"])
    if re.fullmatch(r"sha256:[a-f0-9]{64}", expected_id) is None:
        raise ReleaseManagerError("verified immutable rollback image ID is invalid")
    rollback_tag = _ROLLBACK_SURFACE_TAGS[surface][0]
    try:
        existing = image_id(rollback_tag)
    except (ReleaseManagerError, subprocess.CalledProcessError, OSError):
        existing = None
    if existing != expected_id:
        # This controlled Docker tag operation is within the already
        # owner-authorized, exclusive Production Manager rollback transaction.
        run(["docker", "tag", expected_id, rollback_tag])
        if image_id(rollback_tag) != expected_id:
            raise ReleaseManagerError("pinned rollback image tag readback mismatch")


def _deploy_production_locked(
    repo: Path, state_root: Path, record: dict[str, Any], *,
    recovery_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if record.get("state") != "production_eligible":
        raise ReleaseManagerError("release is not Production Eligible")
    validate_release_record_contract(record)
    candidate = record["release_candidate"]
    candidate_sha = str(candidate["candidate_sha"])
    image = str(candidate["image"])
    digest = str(candidate["artifact_digest"])
    mcp_image = str(candidate["mcp_image"])
    mcp_digest = str(candidate["mcp_artifact_digest"])
    if image_id(image) != digest:
        raise ReleaseManagerError("candidate image changed after pre-production")
    if image_id(mcp_image) != mcp_digest:
        raise ReleaseManagerError("candidate MCP image changed after pre-production")

    # Do not begin a disruptive production transaction unless the privileged
    # host boundary is already installed and the exact candidate is present in
    # the root-managed source mirror. This can fetch once while still fully
    # frozen, BEFORE runtime/MCP or other live production modifications.
    require_host_reconciler_ready(state_root)
    ensure_managed_host_source_revision(candidate_sha)
    rollback_sha = str(record["rollback_sha"])
    if recovery_context is None:
        live_production_alignment(rollback_sha)
    else:
        protected_baseline = load_control_state(state_root)
        lkg_baseline = dict((protected_baseline.get("last_known_good") or {}).get("manifest") or {})
        policy = _open_breaker_recovery_policy(repo, candidate_sha)
        matching = [item for item in policy["profiles"] if item.get("id") == recovery_context.get("profile_id")]
        if len(matching) != 1:
            raise ReleaseManagerError("open-breaker recovery profile disappeared before production")
        recovery_live_production_alignment(rollback_sha, lkg_baseline, matching[0])

    # Prove the exact candidate source is materializable before recording that
    # production deployment has begun. A repository/source failure must leave
    # the durable release in production_eligible rather than stranding a false
    # production state with no provider/runtime mutation performed.
    deploy_worktree = worktree(repo, state_root, candidate_sha)
    runtime_script = (
        deploy_worktree / "infrastructure" / "jason-runtime" / "production-deploy.sh"
    )
    mcp_script = (
        deploy_worktree / "infrastructure" / "jason-mcp" / "production-deploy.sh"
    )
    if not runtime_script.is_file() or not mcp_script.is_file():
        remove_worktree(repo, deploy_worktree)
        raise ReleaseManagerError(
            "exact candidate worktree is missing a required production deploy script"
        )
    workboard_source_profile = workboard_surface.source_declaration(deploy_worktree)
    if workboard_source_profile["profile"] != "off":
        # Strictly read-only exact baseline/candidate/image preflight.
        workboard_surface.plan(deploy_worktree)
    candidate_quickbooks_profile = declared_quickbooks_read_profile(deploy_worktree)
    candidate_worker_uid = worker_enrollment.approved_diagnostic_uid(deploy_worktree)
    try:
        previous_worker_uid = worker_enrollment.live_diagnostic_uid(output)
    except worker_enrollment.WorkerEnrollmentError as exc:
        if str(exc) != "MCP/runtime worker enrollment differs":
            raise
        rollback_policy_worktree = worktree(repo, state_root, rollback_sha)
        try:
            rollback_worker_uid = worker_enrollment.approved_diagnostic_uid(
                rollback_policy_worktree
            )
        finally:
            remove_worktree(repo, rollback_policy_worktree)
        previous_worker_uid = worker_enrollment.release_baseline_uid(
            output,
            candidate_uid=candidate_worker_uid,
            rollback_uid=rollback_worker_uid,
        )
    prior_quickbooks_profile = live_quickbooks_read_profile()
    prior_release_approval_mode = live_release_mobile_approval_mode(
        live_runtime() if recovery_context is None else live_runtime_unchecked_health()
    )
    if prior_release_approval_mode not in {"off", "owner_only_pilot", "owner_reviewed", "admin_approver_separated"}:
        raise ReleaseManagerError("live release approval mode is not a supported rollback baseline")
    candidate_autotask_profile = declared_autotask_read_profile(deploy_worktree)
    prior_autotask_profile = (
        live_autotask_read_profile() if candidate_autotask_profile is not None else None
    )
    # Run the identical deployment-input validator used by preproduction.
    # This must happen before CCC and any production state transition.
    deployment_env = native_deploy_environment(
        deploy_worktree, image, mcp_image, candidate_sha,
        worker_uid=candidate_worker_uid,
    )
    verified_contract = (record.get("preproduction") or {}).get(
        "native_deploy_contract_digest"
    )
    if (not isinstance(verified_contract, str)
            or verified_contract != native_deploy_contract_digest(deployment_env)):
        raise ReleaseManagerError(
            "native deployment arguments differ from preproduction-verified contract"
        )
    host_contract = verify_candidate_host_reconciliation_contract(
        deploy_worktree, candidate_sha
    )

    # Keep one release gate: exact approved source, verified artifact and
    # rollback, native preproduction, baseline health and transaction lock.
    # Do not run a separate CCC certification/approval pipeline.
    verify_candidate_on_main(repo, candidate_sha)
    native_preflight = {
        "status": "pass",
        "mode": "native_release_checks",
        "candidate_sha": candidate_sha,
        "rollback_sha": rollback_sha,
        "artifact_and_preproduction_contract_verified": True,
        "verified_at": now(),
    }
    record["native_pre_mutation_gate"] = native_preflight

    controller_pin = controller_identity(deploy_worktree)
    if recovery_context is None:
        baseline_manifest = capture_production_manifest(rollback_sha)
    else:
        protected = load_control_state(state_root)
        baseline_manifest = dict(
            (protected.get("last_known_good") or {}).get("manifest") or {}
        )
        if (baseline_manifest.get("complete") is not True
                or baseline_manifest.get("revision") != rollback_sha):
            raise ReleaseManagerError(
                "open-breaker recovery rollback manifest differs from protected LKG"
            )
        record["open_breaker_recovery"] = dict(recovery_context)
        record["open_breaker_recovery"]["admitted_at"] = now()
    owner_read_canary_session = None
    if (candidate_autotask_profile is not None
            and candidate_autotask_profile != prior_autotask_profile):
        # Start the post-deploy *real connected owner* acceptance witness before
        # any production mutation. Empty/stale/synthetic evidence cannot pass.
        owner_read_canary_session = owner_read_canary.begin_authenticated_read_canary(
            state_root, candidate_sha=candidate_sha,
            profile=candidate_autotask_profile,
        )
    record["controller_pin"] = controller_pin
    record["last_known_good_manifest"] = baseline_manifest
    record["pre_mutation_health"] = {
        "passed": True,
        "observed_at": (
            now() if recovery_context is not None
            else baseline_manifest["observed_at"]
        ),
        "revision": rollback_sha,
        "manifest_complete": bool(baseline_manifest.get("complete")),
        **({"open_breaker_recovery_profile": recovery_context["profile_id"]}
           if recovery_context is not None else {}),
    }
    # Protected baseline is already a root-owned, verified last-known-good.
    # The root transition worker only accepts approved candidate release IDs,
    # not synthetic baseline IDs. Preserve the existing root baseline when it
    # matches the independently verified current production revision.
    protected_path = control_state_path(state_root)
    if protected_path.exists() and protected_path.stat().st_uid == 0 and os.geteuid() != 0:
        protected_state = load_control_state(state_root)
        existing_manifest = dict((protected_state.get("last_known_good") or {}).get("manifest") or {})
        if existing_manifest.get("revision") != rollback_sha or existing_manifest.get("complete") is not True:
            raise ReleaseManagerError("root protected rollback baseline differs from verified production")
        protected_breaker = dict(protected_state.get("circuit_breaker") or {})
        if protected_breaker.get("state") != "closed":
            if recovery_context is None:
                raise ReleaseManagerError("root protected circuit breaker is not closed")
            refreshed_recovery = governed_open_breaker_recovery_context(
                repo, state_root, record, require_owner_approval=True,
            )
            comparable = ("profile_id", "candidate_sha", "rollback_sha",
                          "drift_problems", "policy_sha256")
            if (refreshed_recovery is None
                    or any(refreshed_recovery.get(key) != recovery_context.get(key)
                           for key in comparable)):
                raise ReleaseManagerError(
                    "open-breaker recovery context changed before production mutation"
                )
            recovery_context = refreshed_recovery
            record["open_breaker_recovery"] = dict(recovery_context)
            record["open_breaker_recovery"]["revalidated_at"] = now()
    else:
        set_last_known_good(
            state_root,
            baseline_manifest,
            release_id="baseline-" + rollback_sha[:16],
        )
    save_record(state_root, record)

    # Recheck after CCC/manifest work, immediately before the first production
    # transition. A GitHub merge during long preflight must not make a
    # formerly-current candidate silently supersede newer protected work.
    require_current_protected_release_source(repo, record)
    require_current_manual_scope_review(repo, state_root, record)
    require_owner_production_deployment_unfrozen(state_root)
    gate_transition(repo, state_root, record, "production")
    save_record(state_root, record)
    # The production push START notification is a durable lifecycle event, not
    # approval authority. Persist it before the first deployment helper runs so
    # Teams delivery can retry independently without repeating deployment.
    write_owner_notification_event(
        state_root, record, "production_push_started",
        completion_percent=0,
    )

    env = deployment_env

    runtime_attempted = False
    mcp_attempted = False
    host_attempted = False
    release_manager_installed = False
    approval_policy_staged = False
    approval_policy_activation: dict[str, Any] | None = None
    workboard_attempted = False
    workboard_activation: dict[str, Any] | None = None

    try:
        # Policy staging is the first production mutation. It is source-bound,
        # backed up durably, and cannot authorize high-impact releases while the
        # running runtime still advertises the V1 owner_only_pilot mode.
        stage_mobile_release_approval_policy(deploy_worktree, state_root, record)
        approval_policy_staged = True
        if workboard_source_profile["profile"] != "off":
            # Existing native signed Teams grant + freeze exception, not another
            # OpenClaw approval pipeline. Failed activation restores its own bytes.
            workboard_attempted = True
            workboard_activation = workboard_surface.activate(
                deploy_worktree, state_root, record,
            )
            record["openclaw_workboard_activation"] = workboard_activation
            save_record(state_root, record)
        # Mark *attempt* BEFORE executing the helper. A failed helper may have
        # already stopped/renamed/replaced live state before returning nonzero.
        runtime_attempted = True
        runtime_output = run(
            [str(runtime_script)],
            cwd=deploy_worktree,
            env=env,
        )
        live_after_runtime = (
            wait_live_runtime()
            if recovery_context is None
            else wait_live_runtime_for_recovery(candidate_sha, recovery_context)
        )
        approval_policy_activation = verify_live_mobile_release_approval_activation(
            deploy_worktree, live_after_runtime
        )

        mcp_attempted = True
        mcp_output = run(
            [str(mcp_script)],
            cwd=deploy_worktree,
            env=env,
        )
        if worker_enrollment.live_diagnostic_uid(output) != candidate_worker_uid:
            raise ReleaseManagerError("diagnostic worker enrollment failed dual-plane readback")
        if live_mcp()["revision"] != candidate_sha:
            raise ReleaseManagerError(
                "MCP did not report the exact candidate revision after deployment"
            )
        if (candidate_autotask_profile is not None
                and live_autotask_read_profile() != candidate_autotask_profile):
            raise ReleaseManagerError("post-deploy Autotask read activation profile mismatch")

        host_attempted = True
        host_result = request_host_reconcile(state_root, candidate_sha)
        host_evidence = verify_host_reconciliation_evidence(
            host_result, candidate_sha
        )

        manager_result = install_release_manager_from_current(candidate_sha)
        release_manager_installed = True

        alignment = live_production_alignment(candidate_sha)
        live = wait_live_runtime()
        live_digest = image_id("jason-runtime:production")
        live_mcp_digest = image_id("jason-mcp:production")
        if live_digest != digest:
            raise ReleaseManagerError(
                "production runtime image differs from pre-production artifact"
            )
        if live_mcp_digest != mcp_digest:
            raise ReleaseManagerError(
                "production MCP image differs from pre-production artifact"
            )

        controller_verified = verify_controller_identity(controller_pin, deploy_worktree, installed_candidate=True)
        smoke = run_functional_smoke_tests(candidate_sha)
        verified_owner_read_canary = None
        if owner_read_canary_session is not None:
            # This waits for genuine OAuth-bound, governed MCP tool reads:
            # ticket count, exact pagination, exact ticket read and the newly
            # added generic Projects query. No synthetic provider-health
            # canary, status endpoint or fixture may satisfy this gate.
            verified_owner_read_canary = owner_read_canary.require_authenticated_read_canary(
                state_root, owner_read_canary_session,
            )
        if workboard_attempted:
            workboard_surface.verify_active(deploy_worktree)
        # One native postflight: exact image/source alignment, functional smoke,
        # protected drift and complete production manifest. Every failure
        # still raises inside the same automatic rollback transaction.
        drift_evidence = production_drift_evidence(state_root)
        production_manifest = capture_production_manifest(candidate_sha)
        native_postflight = {
            "status": "pass",
            "mode": "native_release_checks",
            "candidate_sha": candidate_sha,
            "runtime_and_mcp_image_digests_verified": True,
            "functional_smoke_passed": smoke.get("passed") is True,
            "drift_passed": drift_evidence.get("status") == "pass",
            "production_manifest_complete": production_manifest.get("complete") is True,
            "verified_at": now(),
        }
        if not all((
            native_postflight["functional_smoke_passed"],
            native_postflight["drift_passed"],
            native_postflight["production_manifest_complete"],
        )):
            raise ReleaseManagerError("native release postflight is incomplete")
        record["native_post_mutation_gate"] = native_postflight

        if isinstance(record.get("mobile_release_policy_transition"), dict):
            record["mobile_release_policy_transition"]["status"] = "verified_active"
            record["mobile_release_policy_transition"]["verified_at"] = now()

        record["production"] = {
            "live_sha": live["revision"],
            "artifact_digest": live_digest,
            "mcp_artifact_digest": live_mcp_digest,
            "health_passed": True,
            "mobile_release_approval": approval_policy_activation,
            "native_pre_mutation": native_preflight,
            "native_post_mutation": native_postflight,
            "functional_smoke_tests_passed": bool(smoke.get("passed")),
            "functional_smoke_tests": smoke,
            "authenticated_owner_read_canary": verified_owner_read_canary,
            "controller_identity_verified": True,
            "controller_handoff": controller_verified["controller_handoff"],
            "executing_controller_revision": controller_verified["executing_controller_revision"],
            "executing_controller_digest": controller_verified["executing_controller_digest"],
            "installed_controller_digest": controller_verified["installed_controller_digest"],
            "last_known_good_manifest_captured": bool(baseline_manifest.get("complete")),
            "pre_mutation_health_passed": bool(record["pre_mutation_health"].get("passed")),
            "production_manifest_complete": bool(production_manifest.get("complete")),
            "production_manifest": production_manifest,
            "desired_state_converged": True,
            "desired_state_drift_problem_count": len(drift_evidence.get("problems") or []),
            "desired_state_drift_observed_at": drift_evidence.get("observed_at"),
            "deployment_script_passed": "DEPLOYMENT=PASS" in runtime_output,
            "mcp_deployment_script_passed": "DEPLOYMENT=PASS" in mcp_output,
            "host_reconciliation_passed": bool(host_result.get("success")),
            "host_reconciliation_candidate_script_verified": host_evidence["candidate_script_verified"],
            "managed_engineering_source_verified": host_evidence["managed_engineering_source_verified"],
            "managed_documentation_source_verified": host_evidence["managed_documentation_source_verified"],
            "developer_checkout_dependency_absent": host_evidence["developer_checkout_absent"],
            "host_reconciliation_preflight_passed": all(host_contract.values()),
            "release_manager_install_passed": True,
            "release_manager_source_revision": manager_result["source_revision"],
            "release_manager_timer_active": manager_result["timer_active"],
            "alignment_verified": True,
            "runtime_revision": alignment["runtime_revision"],
            "mcp_revision": alignment["mcp_revision"],
            "host_revision": alignment["host_revision"],
            "host_release": alignment["host_release"],
            "verified_at": now(),
        }
        record["evidence_bundle"] = {
            "release_id": record["release_id"],
            "open_breaker_recovery": record.get("open_breaker_recovery"),
            "candidate_sha": candidate_sha,
            "release_manifest": record["release_manifest"],
            "risk_profile": record["risk_profile"],
            "owner_approval": record.get("owner_approval"),
            "native_pre_mutation": native_preflight,
            "native_post_mutation": native_postflight,
            "preproduction": record.get("preproduction"),
            "pre_mutation_health": record.get("pre_mutation_health"),
            "functional_smoke_tests": smoke,
            "authenticated_owner_read_canary": verified_owner_read_canary,
            "mobile_release_approval": approval_policy_activation,
            "production_manifest": production_manifest,
            "desired_state_drift_evidence": drift_evidence,
            "rollback_target": baseline_manifest,
            "final_state": "closed",
            "closed_at": now(),
        }
        # Secondary jobs are durably queued BEFORE the critical release closes.
        # Publication/notification errors never undo a healthy verified release.
        pending_administrative_closeout(record)
        # The final root-governed last-known-good commit is part of production
        # acceptance. No verified/closed state or success notification may be
        # emitted until that protected transition independently succeeds.
        set_last_known_good(
            state_root,
            production_manifest,
            release_id=str(record["release_id"]),
        )
        gate_transition(repo, state_root, record, "production_verified")
        gate_transition(repo, state_root, record, "closed")
        save_record(state_root, record)
        if workboard_attempted:
            # Best-effort administrative journal closeout; a failure cannot
            # reverse a completely healthy, already-closed native transaction.
            # Native recovery will reverify/commit the journal on its next run.
            try:
                workboard_surface.recover_interrupted(state_root)
            except Exception:
                record.setdefault("administrative_closeout", {})[
                    "workboard_journal_closeout_pending"
                ] = True
                save_record(state_root, record)
        # Production verification is now complete. Notification publication is
        # administrative work and must never roll back a healthy release.
        try:
            write_owner_notification_event(
                state_root,
                record,
                "production_push_result",
                result_status="verified_success",
                result_summary=(
                    "Production push completed and operational verification passed."
                ),
                completion_percent=100,
                rollback_verified=False,
            )
        except Exception:
            record.setdefault("administrative_closeout", {}).setdefault(
                "owner_notification", {}
            )["pm_v2_result_event_pending"] = True
            save_record(state_root, record)
    except Exception as error:
        rollback_env = quickbooks_rollback_environment(
            os.environ, rollback_sha=rollback_sha, prior_profile=prior_quickbooks_profile
        )
        if prior_autotask_profile is not None:
            # The immutable candidate script is the sole authority for choosing
            # its declared rollback profile. Supplying the old profile as the
            # *candidate activation* override makes both native rollback
            # scripts reject the transition before touching their containers.
            # Preserve the exact audited rollback SHA and verify the expected
            # profile separately without overriding the source profile.
            rollback_env = autotask_rollback_environment(
                rollback_env, prior_autotask_profile=prior_autotask_profile
            )
        rollback_env[worker_enrollment.ENV_NAME] = previous_worker_uid
        rollback_env["JASON_RELEASE_MOBILE_APPROVAL_ROLLBACK_MODE"] = prior_release_approval_mode

        rollback_errors: list[str] = []
        recovery_steps = {"mcp": "not_attempted", "host": "not_attempted",
                          "manager": "not_attempted", "runtime": "not_attempted",
                          "approval_policy": "not_attempted",
                          "openclaw_workboard": "not_attempted"}

        # Reverse the forward transaction in dependency order. A script can
        # return nonzero AFTER mutating production; do not trust its exit code
        # or its best-effort internal rollback as proof. A healthy, exact-LKG
        # surface need not be restarted merely because preflight failed.
        if mcp_attempted:
            try:
                if rollback_surface_is_verified("mcp", rollback_sha, baseline_manifest):
                    recovery_steps["mcp"] = "already_verified_at_baseline"
                else:
                    recovery_steps["mcp"] = "restoration_attempted"
                    pin_exact_rollback_image("mcp", baseline_manifest)
                    run([str(mcp_script)], cwd=deploy_worktree, env=rollback_env)
                    if not rollback_surface_is_verified("mcp", rollback_sha, baseline_manifest):
                        raise ReleaseManagerError("MCP rollback image/alias/live revision is not verified")
                    recovery_steps["mcp"] = "restored_and_verified"
            except Exception as exc:
                recovery_steps["mcp"] = "unverified"
                rollback_errors.append("mcp=" + type(exc).__name__ + ":" + str(exc)[:200])

        if host_attempted:
            try:
                recovery_steps["host"] = "restoration_attempted"
                request_host_reconcile(state_root, rollback_sha)
                recovery_steps["host"] = "reconciled_baseline"
            except Exception as exc:
                recovery_steps["host"] = "unverified"
                rollback_errors.append("host=" + type(exc).__name__ + ":" + str(exc)[:200])

        if release_manager_installed or host_attempted:
            try:
                recovery_steps["manager"] = "restoration_attempted"
                install_release_manager_from_current(rollback_sha)
                recovery_steps["manager"] = "reconciled_baseline"
            except Exception as exc:
                recovery_steps["manager"] = "unverified"
                rollback_errors.append(
                    "release_manager=" + type(exc).__name__ + ":" + str(exc)[:200]
                )

        # Restore authority policy BEFORE starting the baseline runtime. The
        # baseline runtime advertises owner_only_pilot and must never be asked to
        # boot against the candidate owner_reviewed policy; that mismatch causes
        # a restart loop and delays rollback health recovery.
        restored_policy: dict[str, Any] | None = None
        if approval_policy_staged:
            try:
                recovery_steps["approval_policy"] = "restoration_attempted"
                restored_policy = restore_mobile_release_approval_policy(state_root, record)
                if restored_policy.get("mode") != prior_release_approval_mode:
                    raise ReleaseManagerError("rollback release approval policy mode differs from baseline")
                recovery_steps["approval_policy"] = "policy_restored_before_runtime"
            except Exception as exc:
                recovery_steps["approval_policy"] = "unverified"
                rollback_errors.append(
                    "approval_policy=" + type(exc).__name__ + ":" + str(exc)[:200]
                )

        if runtime_attempted:
            try:
                if rollback_surface_is_verified("runtime", rollback_sha, baseline_manifest):
                    recovery_steps["runtime"] = "already_verified_at_baseline"
                else:
                    recovery_steps["runtime"] = "restoration_attempted"
                    pin_exact_rollback_image("runtime", baseline_manifest)
                    run([str(runtime_script)], cwd=deploy_worktree, env=rollback_env)
                    # Docker may have started the correct immutable LKG image
                    # while its health probe still reports "starting". The
                    # promotion closeout also waits; rollback must too.
                    wait_live_runtime()
                    if not rollback_surface_is_verified("runtime", rollback_sha, baseline_manifest):
                        raise ReleaseManagerError("runtime rollback image/alias/health is not verified")
                    recovery_steps["runtime"] = "restored_and_verified"
            except Exception as exc:
                recovery_steps["runtime"] = "unverified"
                rollback_errors.append(
                    "runtime=" + type(exc).__name__ + ":" + str(exc)[:200]
                )

        if approval_policy_staged and restored_policy is not None:
            try:
                # Baseline runtime health has now been verified. Confirm its
                # advertised mode agrees with the already-restored policy.
                current_mode = live_release_mobile_approval_mode(live_runtime())
                if current_mode != prior_release_approval_mode:
                    raise ReleaseManagerError("rollback release approval runtime mode differs from baseline")
                recovery_steps["approval_policy"] = "restored_and_verified"
            except Exception as exc:
                recovery_steps["approval_policy"] = "unverified"
                rollback_errors.append(
                    "approval_policy=" + type(exc).__name__ + ":" + str(exc)[:200]
                )

        if workboard_attempted:
            try:
                recovery_steps["openclaw_workboard"] = "restoration_attempted"
                restored_workboard = workboard_surface.rollback_if_prepared(
                    deploy_worktree, state_root, record,
                )
                recovery_steps["openclaw_workboard"] = restored_workboard["status"]
            except Exception as exc:
                recovery_steps["openclaw_workboard"] = "unverified"
                rollback_errors.append(
                    "openclaw_workboard=" + type(exc).__name__ + ":" + str(exc)[:200]
                )

        rollback_ok = False
        if not rollback_errors:
            try:
                # Read-only, full-manifest verification includes runtime health,
                # exact immutable image IDs, MCP, host, controller and timers.
                # Do not reinstall/restart an unchanged controller a second
                # time just to verify it.
                live_production_alignment(rollback_sha)
                verified_manifest = capture_production_manifest(rollback_sha)
                if verified_manifest.get("complete") is not True:
                    raise ReleaseManagerError("rollback baseline manifest is incomplete")
                for surface in ("runtime", "mcp"):
                    if (verified_manifest[f"{surface}_image_id"]
                            != baseline_manifest[f"{surface}_image_id"]):
                        raise ReleaseManagerError("rollback image ID differs from pinned LKG")
                rollback_ok = True
            except Exception as exc:
                rollback_errors.append(
                    "verification=" + type(exc).__name__ + ":" + str(exc)[:200]
                )

        record["failure"] = {
            "at": now(),
            "error": type(error).__name__,
            "message": str(error)[:700],
            "rollback_verified": rollback_ok,
            "rollback_errors": rollback_errors,
            "rollback_actions": recovery_steps,
        }
        record["state"] = "rolled_back" if rollback_ok else "failed"
        record.setdefault("history", []).append(
            {"at": now(), "state": record["state"], "gate": "deployment_failure"}
        )
        open_circuit_breaker(
            state_root,
            record,
            reason=type(error).__name__ + ": " + str(error),
            rollback_verified=rollback_ok,
        )
        if not rollback_ok:
            write_owner_notification_event(
                state_root,
                record,
                "production_owner_action_required",
                owner_action=(
                    "Production recovery could not be fully verified. Review the "
                    "release failure and rollback evidence before further promotion."
                ),
            )
        # Failure/result notification is status only. It carries no approval
        # authority and cannot alter rollback or release state.
        try:
            write_owner_notification_event(
                state_root,
                record,
                "production_push_result",
                result_status=("rolled_back" if rollback_ok else "failed"),
                result_summary=(
                    "Production push failed; rollback was verified."
                    if rollback_ok else
                    "Production push failed and recovery could not be fully verified."
                ),
                completion_percent=100 if rollback_ok else 0,
                rollback_verified=rollback_ok,
            )
        except Exception:
            record.setdefault("failure", {})["owner_result_notification_event_pending"] = True
        save_record(state_root, record)
        raise
    else:
        # Release fully verified, LKG committed, and administrative work durably
        # queued. Never call GitHub or the notification system while holding
        # the production transaction/freeze exception. The existing five-minute
        # timer performs these tasks after deployment, with bounded retries.
        # Advisory observation only; a review failure cannot reverse a
        # separately verified production release.
        try:
            reconcile_stopped_rollback_retention()
        except Exception as exc:
            print("ROLLBACK_RETENTION_NATIVE_REVIEW_FAILED="+type(exc).__name__,flush=True)
        return record
    finally:
        remove_worktree(repo, deploy_worktree)




def attest_consumed_pre_mutation_unfreeze_for_replacement(
    state_root: Path, record: Mapping[str, Any],
) -> dict[str, str]:
    """Attest a consumed old attempt WITHOUT granting replacement authority.

    This may be used only by a separate signed, exact-bound Owner decision
    consumer. It never creates or edits receipts, releases, or freeze markers.
    A post-mutation failure/rollback needs a fresh release instead.
    """
    release_id = str(record.get("release_id") or "")
    candidate = exact_sha(
        str((record.get("release_candidate") or {}).get("candidate_sha") or ""),
        "candidate_sha",
    )
    if release_id != record_id(candidate):
        raise ReleaseManagerError("replacement candidate/release identity mismatch")
    rollback = exact_sha(str(record.get("rollback_sha") or ""), "rollback_sha")
    scope = str((record.get("manual_scope_review") or {}).get("scope_sha256") or "")
    if not re.fullmatch(r"[0-9a-f]{64}", scope):
        raise ReleaseManagerError("replacement scope review missing")
    if (record.get("state") != "production_eligible"
            or record.get("production") is not None
            or record.get("native_pre_mutation_gate") is not None
            or record.get("failure") is not None):
        raise ReleaseManagerError("replacement requires proved pre-mutation failure")
    marker = _freeze_marker_snapshot(state_root)
    source_path = (state_root / "owner-explicit-unfreeze-receipts"
                   / (release_id + ".json"))
    transaction_path = _freeze_receipt_path(state_root, release_id)

    def immutable_receipt(path: Path) -> tuple[dict[str, Any], str]:
        try:
            info = path.lstat()
            if (path.is_symlink() or not stat.S_ISREG(info.st_mode)
                    or stat.S_IMODE(info.st_mode) != 0o600
                    or info.st_uid != os.geteuid()
                    or info.st_gid != os.getegid()
                    or not 1 <= info.st_size <= 8192):
                raise ReleaseManagerError("replacement predecessor receipt is unsafe")
            raw = path.read_bytes()
            if len(raw) != info.st_size:
                raise ReleaseManagerError("replacement predecessor receipt changed")
            doc = json.loads(raw)
            if not isinstance(doc, dict):
                raise ReleaseManagerError("replacement predecessor receipt invalid")
            return doc, "sha256:" + hashlib.sha256(raw).hexdigest()
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            raise ReleaseManagerError("replacement predecessor receipt inaccessible") from exc

    source, source_digest = immutable_receipt(source_path)
    transaction, transaction_digest = immutable_receipt(transaction_path)
    owner = record.get("owner_approval") or {}
    expected = {
        "release_id": release_id,
        "candidate_sha": candidate,
        "rollback_sha": rollback,
        "scope_sha256": scope,
    }
    if (source.get("schema_version") != "1.0"
            or source.get("authorization") != "explicit_exact_sha_owner_unfreeze"
            or source.get("status") != "consumed"
            or source.get("freeze_restored") is not True
            or source.get("standing_authority") is not False
            or source.get("automatic_publish_authority") is not False
            or source.get("prior_release_approval_source") != owner.get("source")
            or transaction.get("schema_version") != "2.0"
            or transaction.get("authorization") != "explicit_owner_one_transaction_unfreeze"
            or transaction.get("status") != "deployment_returned"
            or transaction.get("freeze_restored") is not True
            or transaction.get("release_state_after") != "production_eligible"
            or transaction.get("explicit_unfreeze_receipt_sha256") is None
            or any(source.get(key) != value or transaction.get(key) != value
                   for key, value in expected.items())):
        raise ReleaseManagerError("replacement predecessor is not a verified pre-mutation attempt")
    if (source.get("freeze_sha256_before") != marker["sha256"]
            or source.get("freeze_sha256_after") != marker["sha256"]
            or transaction.get("freeze_sha256_before") != marker["sha256"]
            or transaction.get("freeze_sha256_after") != marker["sha256"]):
        raise ReleaseManagerError("replacement predecessor freeze was not exactly restored")
    # Independent provider/runtime/host alignment; never infer no mutation from
    # a receipt alone. A failed alignment check is a hard stop.
    live_production_alignment(rollback)
    return {
        "candidate_sha": candidate,
        "scope_sha256": scope,
        "rollback_sha": rollback,
        "predecessor_source_receipt_sha256": source_digest,
        "predecessor_transaction_receipt_sha256": transaction_digest,
        "freeze_sha256": marker["sha256"],
    }



def record_signed_replacement_unfreeze(
    repo: Path, state_root: Path, *, release_id: str,
    candidate_sha: str, approval_id: str, signed_evidence_sha256: str,
    request_metadata: Mapping[str, Any], decided_at: datetime,
    expires_at: datetime,
) -> dict[str, Any]:
    """Persist a once-only replacement grant ONLY after signed Teams validation.

    Caller: the independent signed Teams evidence consumer under the native
    release lock. No release, provider action or freeze mutation occurs here.
    """
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    if (release_id != record_id(candidate_sha)
            or re.fullmatch(r"relapproval-[0-9a-f]{32}", approval_id) is None
            or re.fullmatch(r"[0-9a-f]{64}", signed_evidence_sha256) is None
            or decided_at.tzinfo is None or expires_at.tzinfo is None
            or not decided_at < expires_at
            or not 0 < (expires_at - decided_at).total_seconds() <= 900
            or datetime.now(timezone.utc) >= expires_at):
        raise ReleaseManagerError("replacement signed approval identity or TTL invalid")
    record = load_record(state_root, release_id)
    proof = attest_consumed_pre_mutation_unfreeze_for_replacement(state_root, record)
    lineage = {
        key: value.removeprefix("sha256:") if key.endswith("_receipt_sha256") else value
        for key, value in proof.items()
    }
    if (request_metadata.get("replacement_unfreeze_only") is not True
            or request_metadata.get("review_only") is True
            or request_metadata.get("replacement_lineage") != lineage
            or request_metadata.get("candidate_sha") != candidate_sha
            or request_metadata.get("rollback_sha") != record["rollback_sha"]
            or request_metadata.get("release_id") != release_id
            or request_metadata.get("manifest_sha256") != hashlib.sha256(json.dumps(
                record.get("release_manifest") or {}, sort_keys=True, separators=(",", ":"),
                ensure_ascii=False).encode("utf-8")).hexdigest()):
        raise ReleaseManagerError("replacement signed decision differs from exact release")
    verify_candidate_on_main(repo, candidate_sha)
    require_current_manual_scope_review(repo, state_root, record)
    if record.get("replacement_unfreeze_authorization") is not None:
        prior = record["replacement_unfreeze_authorization"]
        if prior.get("approval_id") != approval_id:
            raise ReleaseManagerError("replacement already authorized by another approval")
    target = state_root / "owner-replacement-unfreeze-receipts" / (
        release_id + "--" + approval_id + ".json")
    doc = {
        "schema_version": "1.0",
        "authorization": "signed_teams_replacement_unfreeze",
        "release_id": release_id,
        "candidate_sha": candidate_sha,
        "rollback_sha": record["rollback_sha"],
        "scope_sha256": proof["scope_sha256"],
        "freeze_sha256_before": proof["freeze_sha256"],
        "predecessor_source_receipt_sha256": proof["predecessor_source_receipt_sha256"],
        "predecessor_transaction_receipt_sha256": proof["predecessor_transaction_receipt_sha256"],
        "approval_id": approval_id,
        "signed_evidence_sha256": signed_evidence_sha256,
        "prior_release_approval_source": (record.get("owner_approval") or {}).get("source"),
        "decided_at": decided_at.isoformat(),
        "expires_at": expires_at.isoformat(),
        "standing_authority": False,
        "automatic_publish_authority": False,
        "status": "authorized_pending",
    }
    if target.exists() or target.is_symlink():
        if target.is_symlink() or json.loads(target.read_text(encoding="utf-8")) != doc:
            raise ReleaseManagerError("replacement grant already exists with different evidence")
    else:
        atomic_json(target, doc)
    record["replacement_unfreeze_authorization"] = {
        "approval_id": approval_id,
        "signed_evidence_sha256": signed_evidence_sha256,
        "receipt_sha256": "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest(),
    }
    record.setdefault("history", []).append({
        "at": now(), "state": "production_eligible",
        "gate": "signed_teams_replacement_unfreeze_pending_transaction",
        "approval_id": approval_id,
    })
    save_record(state_root, record)
    return doc


def record_signed_initial_unfreeze(
    repo: Path, state_root: Path, *, release_id: str,
    candidate_sha: str, approval_id: str, signed_evidence_sha256: str,
    request_metadata: Mapping[str, Any], decided_at: datetime,
    expires_at: datetime,
) -> dict[str, Any]:
    """Materialize a SECOND, separately bounded permission from ONE signed click.

    Called only after independent Teams signature/owner verification and the
    normal exact-SHA release grant. Never removes the freeze or deploys code.
    """
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    if (not one_transaction_release_id_matches_candidate(release_id, candidate_sha)
            or re.fullmatch(r"relapproval-[0-9a-f]{32}", approval_id) is None
            or re.fullmatch(r"[0-9a-f]{64}", signed_evidence_sha256) is None
            or decided_at.tzinfo is None or expires_at.tzinfo is None
            or not decided_at < expires_at
            or not 0 < (expires_at - decided_at).total_seconds() <= 900
            or datetime.now(timezone.utc) >= expires_at
            or request_metadata.get("review_only") is True
            or request_metadata.get("replacement_unfreeze_only") is True):
        raise ReleaseManagerError("single-click signed freeze decision invalid or expired")
    record = load_record(state_root, release_id)
    owner = record.get("owner_approval") or {}
    if (record.get("state") != "production_eligible"
            or owner.get("approved") is not True
            or owner.get("candidate_sha") != candidate_sha
            or owner.get("source") != "authenticated_mobile_teams_owner:" + approval_id
            or request_metadata.get("candidate_sha") != candidate_sha
            or request_metadata.get("release_id") != release_id
            or request_metadata.get("rollback_sha") != record.get("rollback_sha")):
        raise ReleaseManagerError("single-click freeze has no exact matching signed release grant")
    verify_candidate_on_main(repo, candidate_sha)
    require_current_manual_scope_review(repo, state_root, record)
    revalidate_circuit_breaker(state_root)
    live_production_alignment(str(record["rollback_sha"]))
    binding = current_initial_freeze_binding(state_root, record)
    if request_metadata.get("initial_freeze_binding") != binding:
        raise ReleaseManagerError("signed freeze consent differs from active exact release/freeze")
    # The issuer's nonexecuting offer is independently checked; a stale or
    # fabricated SQLite request cannot introduce the frozen transaction.
    offer_path = state_root / "mobile-release-offers" / (release_id + ".json")
    info = offer_path.lstat()
    if (offer_path.is_symlink() or not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o022 or info.st_size > 8192):
        raise ReleaseManagerError("single-click freeze offer is not trusted")
    offer = json.loads(offer_path.read_text(encoding="utf-8"))
    if (not isinstance(offer, dict) or offer.get("initial_freeze_binding") != binding
            or offer.get("candidate_sha") != candidate_sha
            or offer.get("manifest_sha256") != binding["manifest_sha256"]
            or request_metadata.get("manifest_sha256") != binding["manifest_sha256"]):
        raise ReleaseManagerError("single-click host offer no longer matches signed card")
    doc = {
        "schema_version": "1.0",
        "authorization": "signed_teams_initial_unfreeze",
        "release_id": release_id, "candidate_sha": candidate_sha,
        "rollback_sha": binding["rollback_sha"],
        "scope_sha256": binding["scope_sha256"],
        "freeze_sha256_before": binding["freeze_sha256"],
        "manifest_sha256": binding["manifest_sha256"],
        "approval_id": approval_id,
        "signed_evidence_sha256": signed_evidence_sha256,
        "prior_release_approval_source": owner["source"],
        "recorded_at": decided_at.astimezone(timezone.utc).isoformat(),
        "expires_at": expires_at.astimezone(timezone.utc).isoformat(),
        "status": "authorized_pending", "freeze_remains_active": True,
        "restore_freeze_after_transaction": True, "standing_authority": False,
        "automatic_publish_authority": False,
    }
    directory = state_root / "owner-signed-unfreeze-receipts"
    if directory.is_symlink():
        raise ReleaseManagerError("signed frozen release receipt directory is a link")
    target = directory / (release_id + ".json")
    if target.exists() or target.is_symlink():
        if (target.is_symlink() or json.loads(target.read_text(encoding="utf-8")) != doc):
            raise ReleaseManagerError("signed frozen release receipt conflicts with owner decision")
    else:
        atomic_json(target, doc)
    receipt_sha = "sha256:" + hashlib.sha256(target.read_bytes()).hexdigest()
    pointer = {"approval_id": approval_id,
               "signed_evidence_sha256": signed_evidence_sha256,
               "receipt_sha256": receipt_sha}
    if record.get("signed_initial_unfreeze_authorization") is not None:
        if record["signed_initial_unfreeze_authorization"] != pointer:
            raise ReleaseManagerError("single-click freeze authorization already belongs to another decision")
        return doc  # crash-safe same signed decision; do not append duplicate history
    record["signed_initial_unfreeze_authorization"] = pointer
    record.setdefault("history", []).append({
        "at": now(), "state": "production_eligible",
        "gate": "single_signed_teams_approval_two_bound_receipts",
        "approval_id": approval_id,
    })
    save_record(state_root, record)
    return doc


def record_signed_initial_unfreeze_renewal(
    repo: Path, state_root: Path, *, release_id: str, candidate_sha: str,
    approval_id: str, signed_evidence_sha256: str,
    request_metadata: Mapping[str, Any], decided_at: datetime,
    expires_at: datetime,
) -> dict[str, Any]:
    """Record a NEW signed frozen transaction, never a second release grant.

    The old expired signed receipt and original exact Owner approval remain
    untouched. An independent Teams challenge, identity and signature must
    be verified by release_mobile_approval_consumer before calling here.
    """
    from jason_runtime.mobile_release_approval import (
        read_expired_initial_unfreeze_predecessor,
    )
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    if (not one_transaction_release_id_matches_candidate(release_id, candidate_sha)
            or re.fullmatch(r"relapproval-[0-9a-f]{32}", approval_id) is None
            or re.fullmatch(r"[0-9a-f]{64}", signed_evidence_sha256) is None
            or decided_at.tzinfo is None or expires_at.tzinfo is None
            or not decided_at < expires_at
            or not 0 < (expires_at - decided_at).total_seconds() <= 900
            or datetime.now(timezone.utc) >= expires_at
            or request_metadata.get("initial_unfreeze_renewal_only") is not True
            or request_metadata.get("review_only") is True
            or request_metadata.get("replacement_unfreeze_only") is True):
        raise ReleaseManagerError("signed initial unfreeze renewal missing fresh exact owner decision")
    record = load_record(state_root, release_id)
    owner = record.get("owner_approval") or {}
    if (record.get("state") != "production_eligible"
            or owner.get("approved") is not True
            or owner.get("candidate_sha") != candidate_sha
            or not str(owner.get("source") or "").startswith(
                "authenticated_mobile_teams_owner:relapproval-"
            ) or (record.get("release_candidate") or {}).get("candidate_sha") != candidate_sha
            or request_metadata.get("candidate_sha") != candidate_sha
            or request_metadata.get("release_id") != release_id
            or request_metadata.get("rollback_sha") != record.get("rollback_sha")):
        raise ReleaseManagerError("signed renewal does not match approved exact release")
    existing = record.get("renewed_initial_unfreeze_authorization")
    if existing is not None:
        if (not isinstance(existing, Mapping)
                or existing.get("approval_id") != approval_id
                or existing.get("signed_evidence_sha256") != signed_evidence_sha256):
            raise ReleaseManagerError("another initial unfreeze renewal already exists")
    verify_candidate_on_main(repo, candidate_sha)
    require_current_manual_scope_review(repo, state_root, record)
    revalidate_circuit_breaker(state_root)
    live_production_alignment(str(record["rollback_sha"]))
    baseline = dict(record)
    baseline["renewed_initial_unfreeze_authorization"] = None
    try:
        lineage = read_expired_initial_unfreeze_predecessor(
            state_root, release_id, baseline,
        )
    except PermissionError as exc:
        raise ReleaseManagerError("prior signed initial unfreeze not safely expired") from exc
    binding = current_initial_freeze_binding(state_root, record)
    if (request_metadata.get("initial_unfreeze_renewal_lineage") != lineage
            or request_metadata.get("initial_freeze_binding") != binding
            or request_metadata.get("manifest_sha256") != binding["manifest_sha256"]):
        raise ReleaseManagerError("signed initial renewal changed predecessor or freeze scope")
    offer_path = state_root / "mobile-release-offers" / (release_id + ".json")
    info = offer_path.lstat()
    offer = json.loads(offer_path.read_text(encoding="utf-8"))
    if (offer_path.is_symlink() or not stat.S_ISREG(info.st_mode)
            or info.st_mode & 0o022 or info.st_size > 8192
            or offer.get("initial_unfreeze_renewal_only") is not True
            or offer.get("initial_unfreeze_renewal_lineage") != lineage
            or offer.get("initial_freeze_binding") != binding
            or offer.get("candidate_sha") != candidate_sha
            or offer.get("manifest_sha256") != binding["manifest_sha256"]):
        raise ReleaseManagerError("signed initial renewal lacks original host offer")
    doc = {
        "schema_version": "1.0",
        "authorization": "signed_teams_initial_unfreeze_renewal",
        "release_id": release_id, "candidate_sha": candidate_sha,
        "rollback_sha": binding["rollback_sha"],
        "scope_sha256": binding["scope_sha256"],
        "freeze_sha256_before": binding["freeze_sha256"],
        "manifest_sha256": binding["manifest_sha256"],
        "approval_id": approval_id,
        "signed_evidence_sha256": signed_evidence_sha256,
        "prior_release_approval_source": owner["source"],
        "original_initial_unfreeze_lineage": lineage,
        "recorded_at": decided_at.astimezone(timezone.utc).isoformat(),
        "expires_at": expires_at.astimezone(timezone.utc).isoformat(),
        "status": "authorized_pending",
        "freeze_remains_active": True,
        "restore_freeze_after_transaction": True,
        "standing_authority": False,
        "automatic_publish_authority": False,
        "additional_provider_or_endpoint_authority": False,
    }
    directory = state_root / "owner-signed-initial-unfreeze-renewals"
    if directory.is_symlink():
        raise ReleaseManagerError("signed renewal receipt directory is a symlink")
    path = directory / (release_id + "--" + approval_id + ".json")
    if path.exists() or path.is_symlink():
        if path.is_symlink() or json.loads(path.read_text(encoding="utf-8")) != doc:
            raise ReleaseManagerError("signed renewal receipt conflicts with prior decision")
    else:
        atomic_json(path, doc)
    receipt_digest = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    pointer = {
        "approval_id": approval_id,
        "signed_evidence_sha256": signed_evidence_sha256,
        "receipt_sha256": receipt_digest,
    }
    if existing is not None:
        if existing != pointer:
            raise ReleaseManagerError("signed renewal pointer differs from existing decision")
        return doc
    record["renewed_initial_unfreeze_authorization"] = pointer
    record.setdefault("history", []).append({
        "at": now(), "state": "production_eligible",
        "gate": "separate_signed_initial_unfreeze_renewal_pending_transaction",
        "approval_id": approval_id,
    })
    save_record(state_root, record)
    return doc


def signed_renewed_initial_one_transaction_freeze_context(
    state_root: Path, record: Mapping[str, Any], *,
    max_age_seconds: int = 900,
) -> dict[str, Any] | None:
    """Accept only a fresh NEW signed receipt bound to the expired predecessor."""
    from jason_runtime.mobile_release_approval import (
        read_expired_initial_unfreeze_predecessor,
    )
    pointer = record.get("renewed_initial_unfreeze_authorization")
    owner = record.get("owner_approval") or {}
    candidate = str((record.get("release_candidate") or {}).get("candidate_sha") or "")
    rollback = str(record.get("rollback_sha") or "")
    release_id = str(record.get("release_id") or "")
    if (not isinstance(pointer, Mapping)
            or not re.fullmatch(r"relapproval-[0-9a-f]{32}", str(pointer.get("approval_id") or ""))
            or not SHA.fullmatch(candidate) or not SHA.fullmatch(rollback)
            or not one_transaction_release_id_matches_candidate(release_id, candidate)
            or record.get("state") != "production_eligible"
            or record.get("production") is not None or record.get("failure") is not None
            or owner.get("approved") is not True or owner.get("candidate_sha") != candidate):
        return None
    approval_id = str(pointer["approval_id"])
    path = state_root / "owner-signed-initial-unfreeze-renewals" / (
        release_id + "--" + approval_id + ".json"
    )
    try:
        info = path.lstat()
        raw = path.read_bytes()
        doc = json.loads(raw)
        issued = datetime.fromisoformat(str(doc["recorded_at"]))
        expiry = datetime.fromisoformat(str(doc["expires_at"]))
        at = datetime.now(timezone.utc)
        marker = _freeze_marker_snapshot(state_root)
        original = dict(record)
        original["renewed_initial_unfreeze_authorization"] = None
        predecessor = read_expired_initial_unfreeze_predecessor(
            state_root, release_id, original,
        )
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError,
            PermissionError, ReleaseManagerError):
        return None
    manifest_digest = hashlib.sha256(json.dumps(
        record.get("release_manifest") or {}, sort_keys=True,
        separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")).hexdigest()
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    if (path.is_symlink() or not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid() or info.st_gid != os.getegid()
            or len(raw) != info.st_size or not 1 <= len(raw) <= 8192
            or digest != pointer.get("receipt_sha256")
            or issued.tzinfo is None or expiry.tzinfo is None
            or not issued <= at < expiry
            or not 0 < (expiry - issued).total_seconds() <= max_age_seconds
            or doc.get("schema_version") != "1.0"
            or doc.get("authorization") != "signed_teams_initial_unfreeze_renewal"
            or doc.get("approval_id") != approval_id
            or doc.get("signed_evidence_sha256") != pointer.get("signed_evidence_sha256")
            or doc.get("prior_release_approval_source") != owner.get("source")
            or doc.get("release_id") != release_id
            or doc.get("candidate_sha") != candidate
            or doc.get("rollback_sha") != rollback
            or doc.get("scope_sha256") != (
                (record.get("manual_scope_review") or {}).get("scope_sha256"))
            or doc.get("manifest_sha256") != manifest_digest
            or doc.get("freeze_sha256_before") != marker["sha256"]
            or doc.get("original_initial_unfreeze_lineage") != predecessor
            or doc.get("status") != "authorized_pending"
            or doc.get("freeze_remains_active") is not True
            or doc.get("restore_freeze_after_transaction") is not True
            or doc.get("standing_authority") is not False
            or doc.get("automatic_publish_authority") is not False
            or doc.get("additional_provider_or_endpoint_authority") is not False):
        return None
    return {
        "authorization": "signed_teams_initial_unfreeze_renewal",
        "renewal_approval_id": approval_id,
        "release_id": release_id, "candidate_sha": candidate,
        "rollback_sha": rollback,
        "scope_sha256": doc["scope_sha256"],
        "recovery_profile_id": "one_new_signed_teams_initial_freeze_renewal",
        "declaration_sha256": digest,
        "explicit_unfreeze_receipt_sha256": digest,
        "owner_approval_source": owner["source"],
        "restore_freeze_after_transaction": True,
        "standing_authority": False,
    }


def signed_initial_one_transaction_freeze_context(
    state_root: Path, record: Mapping[str, Any], *, max_age_seconds: int = 900,
) -> dict[str, Any] | None:
    """Admit only a fresh, hash-pinned SECOND receipt from the same Teams click."""
    pointer = record.get("signed_initial_unfreeze_authorization")
    if not isinstance(pointer, Mapping) or record.get("state") != "production_eligible":
        return None
    release_id = str(record.get("release_id") or "")
    approval_id = str(pointer.get("approval_id") or "")
    owner = record.get("owner_approval") or {}
    candidate = str((record.get("release_candidate") or {}).get("candidate_sha") or "")
    rollback = str(record.get("rollback_sha") or "")
    if (re.fullmatch(r"relapproval-[0-9a-f]{32}", approval_id) is None
            or not SHA.fullmatch(candidate) or not SHA.fullmatch(rollback)
            or not one_transaction_release_id_matches_candidate(release_id, candidate)
            or owner.get("approved") is not True
            or owner.get("candidate_sha") != candidate
            or owner.get("source") != "authenticated_mobile_teams_owner:" + approval_id):
        return None
    path = state_root / "owner-signed-unfreeze-receipts" / (release_id + ".json")
    try:
        info = path.lstat()
        raw = path.read_bytes()
        receipt = json.loads(raw)
        marker = _freeze_marker_snapshot(state_root)
        at = datetime.now(timezone.utc)
        issued = datetime.fromisoformat(str(receipt["recorded_at"]))
        expires = datetime.fromisoformat(str(receipt["expires_at"]))
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError,
            ReleaseManagerError):
        return None
    if (path.is_symlink() or not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid() or info.st_gid != os.getegid()
            or len(raw) != info.st_size or not 1 <= len(raw) <= 8192
            or issued.tzinfo is None or expires.tzinfo is None
            or not issued <= at < expires
            or (expires - issued).total_seconds() > max_age_seconds
            or "sha256:" + hashlib.sha256(raw).hexdigest() != pointer.get("receipt_sha256")
            or receipt.get("schema_version") != "1.0"
            or receipt.get("authorization") != "signed_teams_initial_unfreeze"
            or receipt.get("approval_id") != approval_id
            or receipt.get("signed_evidence_sha256") != pointer.get("signed_evidence_sha256")
            or receipt.get("prior_release_approval_source") != owner.get("source")
            or receipt.get("release_id") != release_id
            or receipt.get("candidate_sha") != candidate
            or receipt.get("rollback_sha") != rollback
            or receipt.get("scope_sha256") != (
                (record.get("manual_scope_review") or {}).get("scope_sha256"))
            or receipt.get("freeze_sha256_before") != marker["sha256"]
            or receipt.get("manifest_sha256") != hashlib.sha256(json.dumps(
                record.get("release_manifest") or {}, sort_keys=True,
                separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
            or receipt.get("status") != "authorized_pending"
            or receipt.get("freeze_remains_active") is not True
            or receipt.get("restore_freeze_after_transaction") is not True
            or receipt.get("standing_authority") is not False
            or receipt.get("automatic_publish_authority") is not False):
        return None
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    return {
        "authorization": "signed_teams_initial_unfreeze",
        "release_id": release_id, "candidate_sha": candidate,
        "rollback_sha": rollback,
        "scope_sha256": receipt["scope_sha256"],
        "recovery_profile_id": "one_signed_teams_ordinary_release",
        "declaration_sha256": digest,
        "explicit_unfreeze_receipt_sha256": digest,
        "owner_approval_source": owner["source"],
        "restore_freeze_after_transaction": True,
        "standing_authority": False,
    }


def signed_replacement_unfreeze_context(
    state_root: Path, record: Mapping[str, Any], *, max_age_seconds: int = 900,
) -> dict[str, Any] | None:
    pointer = record.get("replacement_unfreeze_authorization")
    if not isinstance(pointer, Mapping):
        return None
    approval_id = str(pointer.get("approval_id") or "")
    release_id = str(record.get("release_id") or "")
    if (re.fullmatch(r"relapproval-[0-9a-f]{32}", approval_id) is None
            or not release_id.startswith("release-")):
        return None
    path = state_root / "owner-replacement-unfreeze-receipts" / (
        release_id + "--" + approval_id + ".json")
    try:
        info = path.lstat()
        raw = path.read_bytes()
        doc = json.loads(raw)
        if (path.is_symlink() or not stat.S_ISREG(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.geteuid() or info.st_gid != os.getegid()
                or len(raw) != info.st_size or not 1 <= len(raw) <= 8192
                or not isinstance(doc, dict)
                or "sha256:" + hashlib.sha256(raw).hexdigest() != pointer.get("receipt_sha256")
                or doc.get("signed_evidence_sha256") != pointer.get("signed_evidence_sha256")):
            return None
        expiry = datetime.fromisoformat(str(doc.get("expires_at")))
        decision = datetime.fromisoformat(str(doc.get("decided_at")))
        if (expiry.tzinfo is None or decision.tzinfo is None
                or not decision <= datetime.now(timezone.utc) < expiry
                or (expiry - decision).total_seconds() > max_age_seconds):
            return None
        proof = attest_consumed_pre_mutation_unfreeze_for_replacement(state_root, record)
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError, ReleaseManagerError):
        return None
    if (doc.get("authorization") != "signed_teams_replacement_unfreeze"
            or doc.get("schema_version") != "1.0"
            or doc.get("status") != "authorized_pending"
            or doc.get("approval_id") != approval_id
            or doc.get("release_id") != release_id
            or doc.get("candidate_sha") != proof["candidate_sha"]
            or doc.get("rollback_sha") != proof["rollback_sha"]
            or doc.get("scope_sha256") != proof["scope_sha256"]
            or doc.get("freeze_sha256_before") != proof["freeze_sha256"]
            or doc.get("predecessor_source_receipt_sha256") != proof["predecessor_source_receipt_sha256"]
            or doc.get("predecessor_transaction_receipt_sha256") != proof["predecessor_transaction_receipt_sha256"]
            or doc.get("prior_release_approval_source") != (record.get("owner_approval") or {}).get("source")
            or doc.get("standing_authority") is not False
            or doc.get("automatic_publish_authority") is not False):
        return None
    return {
        "authorization": "signed_teams_replacement_unfreeze",
        "release_id": release_id,
        "candidate_sha": proof["candidate_sha"],
        "rollback_sha": proof["rollback_sha"],
        "scope_sha256": proof["scope_sha256"],
        "owner_approval_source": (record.get("owner_approval") or {}).get("source"),
        "recovery_profile_id": "explicit_exact_sha_owner_unfreeze_replacement",
        "declaration_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "explicit_unfreeze_receipt_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "replacement_approval_id": approval_id,
        "restore_freeze_after_transaction": True,
        "standing_authority": False,
    }


def owner_unfreeze_release(
    repo: Path,
    state_root: Path,
    *,
    release_id: str,
    candidate_sha: str,
    explicit_unfreeze_scope_sha256: str | None = None,
    explicit_unfreeze_rollback_sha: str | None = None,
) -> dict[str, Any]:
    """Lift the blanket production freeze for one exact reviewed Owner-approved release."""
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    if release_id != record_id(candidate_sha):
        raise ReleaseManagerError("unfreeze release ID and exact SHA do not match")
    record = load_record(state_root, release_id)
    if str(record.get("state") or "") != "production_eligible":
        raise ReleaseManagerError("unfreeze requires a production_eligible release")
    candidate = record.get("release_candidate") or {}
    if exact_sha(str(candidate.get("candidate_sha") or ""), "candidate_sha") != candidate_sha:
        raise ReleaseManagerError("unfreeze candidate SHA does not match release record")
    verify_candidate_on_main(repo, candidate_sha)
    owner = record.get("owner_approval") or {}
    owner_source = str(owner.get("source") or "")
    if (owner.get("approved") is not True
            or owner.get("candidate_sha") != candidate_sha):
        raise ReleaseManagerError("exact-SHA explicit Owner approval is required to unfreeze")
    # An existing signed Teams *deployment* approval remains immutable. A
    # later exact-release *unfreeze* is a separate Owner decision, never a
    # reason to relabel that signed approval as an explicit shell instruction.
    explicit_source = owner_source == "explicit_owner_instruction"
    signed_source = re.fullmatch(
        r"authenticated_mobile_teams_owner:relapproval-[0-9a-f]{32}", owner_source,
    ) is not None
    if not explicit_source and not signed_source:
        raise ReleaseManagerError("owner approval source is not trusted for exact unfreeze")
    require_current_manual_scope_review(repo, state_root, record)
    rollback_sha = exact_sha(str(record.get("rollback_sha") or ""), "rollback_sha")
    scope = record["manual_scope_review"]
    if not explicit_source:
        # The native CLI must be called only after a new explicit Owner
        # instruction naming these *current* identities. A signed Teams card
        # cannot double as the distinct global-unfreeze authorization.
        if (explicit_unfreeze_scope_sha256 != scope.get("scope_sha256")
                or explicit_unfreeze_rollback_sha != rollback_sha):
            raise ReleaseManagerError(
                "distinct exact-SHA Owner unfreeze instruction must bind current scope and rollback"
            )
    live_production_alignment(rollback_sha)
    marker = state_root / PRODUCTION_FREEZE_MARKER
    if not marker.exists() or marker.is_symlink():
        raise ReleaseManagerError("production deployment freeze marker is not safely active")
    snapshot = _freeze_marker_snapshot(state_root)
    try:
        marker_doc = json.loads(snapshot["raw"].decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError, json.JSONDecodeError) as exc:
        raise ReleaseManagerError("production deployment freeze marker is invalid") from exc
    if (marker_doc.get("status") != "active"
            or marker_doc.get("scope") != "manual-and-automatic-production-promotions"
            or "exact-SHA owner unfreeze decision" not in str(marker_doc.get("remove_only_after") or "")):
        raise ReleaseManagerError("production deployment freeze marker policy does not permit exact-release unfreeze")
    receipts = state_root / "owner-explicit-unfreeze-receipts"
    receipts.mkdir(mode=0o700, parents=True, exist_ok=True)
    if receipts.is_symlink() or stat.S_IMODE(receipts.stat().st_mode) != 0o700:
        raise ReleaseManagerError("owner unfreeze receipt directory is unsafe")
    receipt_path = receipts / (release_id + ".json")
    expected = {
        "schema_version": "1.0",
        "authorization": "explicit_exact_sha_owner_unfreeze",
        "release_id": release_id,
        "candidate_sha": candidate_sha,
        "rollback_sha": rollback_sha,
        "scope_sha256": str(scope["scope_sha256"]),
        "owner_approval_source": "explicit_owner_instruction",
        "prior_release_approval_source": owner_source,
        "separate_exact_owner_unfreeze": not explicit_source,
        "freeze_sha256_before": snapshot["sha256"],
        "standing_authority": False,
        "automatic_publish_authority": False,
    }
    if receipt_path.exists() or receipt_path.is_symlink():
        existing = json.loads(receipt_path.read_text(encoding="utf-8"))
        if any(existing.get(k) != v for k, v in expected.items()):
            raise ReleaseManagerError("existing owner unfreeze receipt conflicts with exact release")
        if (marker.exists() and existing.get("status") == "authorized_pending"
                and existing.get("freeze_remains_active") is True
                and existing.get("restore_freeze_after_transaction") is True):
            return existing
        raise ReleaseManagerError("owner unfreeze receipt is not a safely pending exact release")
    # Recording the separate Owner decision does NOT unfreeze production.
    # The release transaction will validate and consume this exact receipt,
    # unfreeze under the production lock, and restore the original freeze in
    # its finally block (or the existing stranded-transaction recovery path).
    receipt = {**expected, "recorded_at": now(), "status": "authorized_pending",
               "freeze_remains_active": True, "restore_freeze_after_transaction": True}
    atomic_json(receipt_path, receipt)
    record.setdefault("history", []).append(
        {"at": now(), "state": "production_eligible", "gate": "owner_exact_sha_unfreeze_pending_transaction"}
    )
    save_record(state_root, record)
    return receipt


def owner_release_transaction_context(
    state_root: Path, record: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Use the exact Owner release decision as the one production transaction authority.

    This deliberately removes the former second human unfreeze decision. The
    legacy freeze marker remains a compatibility/safety mechanism during the
    transition, but the serialized Production Manager transaction may open it
    only when the same exact candidate, rollback, reviewed scope and signed
    Owner release approval still match. No standing authority is created.
    """
    if str(record.get("state") or "") != "production_eligible":
        return None
    owner_source = str((record.get("owner_approval") or {}).get("source") or "")
    if owner_source.startswith("authenticated_signed_mcp_owner:"):
        # All release and freeze scope is independently re-verified from the
        # signed OAuth Owner proof. Never reclassify it as a Teams decision.
        return signed_mcp_owner_one_transaction_freeze_context(
            state_root, record,
        )
    candidate = str((record.get("release_candidate") or {}).get("candidate_sha") or "")
    rollback = str(record.get("rollback_sha") or "")
    release_id = str(record.get("release_id") or "")
    scope = (record.get("manual_scope_review") or {}).get("scope_sha256")
    owner = record.get("owner_approval") or {}
    source = str(owner.get("source") or "")
    manifest = record.get("release_manifest") or {}
    manifest_sha256 = hashlib.sha256(json.dumps(
        manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")).hexdigest() if isinstance(manifest, dict) else ""
    transaction_binding = owner.get("transaction_binding") or {}
    if (not SHA.fullmatch(candidate) or not SHA.fullmatch(rollback)
            or not one_transaction_release_id_matches_candidate(release_id, candidate)
            or not isinstance(scope, str) or re.fullmatch(r"[0-9a-f]{64}", scope) is None
            or owner.get("approved") is not True
            or owner.get("candidate_sha") != candidate
            or transaction_binding.get("candidate_sha") != candidate
            or transaction_binding.get("rollback_sha") != rollback
            or transaction_binding.get("scope_sha256") != scope
            or transaction_binding.get("manifest_sha256") != manifest_sha256
            or not (source == "explicit_owner_instruction" or re.fullmatch(r"authenticated_mobile_teams_owner:relapproval-[0-9a-f]{32}", source))):
        return None
    try:
        binding = current_initial_freeze_binding(state_root, record)
    except (OSError, ValueError, TypeError, ReleaseManagerError):
        return None
    if (binding.get("candidate_sha") != candidate
            or binding.get("rollback_sha") != rollback
            or binding.get("scope_sha256") != scope):
        return None
    subject = {
        "schema_version": "1.0",
        "authorization": "owner_exact_release_transaction",
        "release_id": release_id,
        "candidate_sha": candidate,
        "rollback_sha": rollback,
        "scope_sha256": scope,
        "freeze_sha256": binding["freeze_sha256"],
        "manifest_sha256": binding["manifest_sha256"],
        "owner_approval_source": source,
    }
    digest = "sha256:" + hashlib.sha256(json.dumps(
        subject, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")).hexdigest()
    return {
        "authorization": "signed_teams_one_transaction_unfreeze",
        "release_id": release_id,
        "candidate_sha": candidate,
        "rollback_sha": rollback,
        "scope_sha256": scope,
        "recovery_profile_id": "owner_exact_release_transaction",
        "declaration_sha256": digest,
        "owner_approval_source": source,
        "restore_freeze_after_transaction": True,
        "standing_authority": False,
    }


def signed_mcp_owner_one_transaction_freeze_context(
    state_root: Path, record: Mapping[str, Any],
) -> dict[str, Any] | None:
    """One governed OAuth Owner decision permits one bounded native unfreeze.

    No second approval card, SSH instruction, global unfreeze or inherited
    standing release permission. The independent Ed25519 proof is rechecked
    against the *current* production freeze and the exact source, manifest,
    scope and rollback. The protected root consumer will verify it again.
    """
    owner = record.get("owner_approval") or {}
    source = str(owner.get("source") or "")
    if not re.fullmatch(
        r"authenticated_signed_mcp_owner:owner-mcp-[0-9a-f]{32}", source,
    ):
        return None
    if record.get("state") != "production_eligible":
        return None
    candidate = str((record.get("release_candidate") or {}).get("candidate_sha") or "")
    release_id = str(record.get("release_id") or "")
    if (not SHA.fullmatch(candidate)
            or release_id != record_id(candidate)
            or owner.get("approved") is not True
            or owner.get("candidate_sha") != candidate):
        return None
    proof_path = state_root / "owner-approval-requests-processed" / (release_id + ".json")
    try:
        meta = proof_path.lstat()
        raw = proof_path.read_bytes()
        if (proof_path.is_symlink() or not stat.S_ISREG(meta.st_mode)
                or stat.S_IMODE(meta.st_mode) != 0o600
                or meta.st_uid != os.geteuid() or len(raw) > 16384):
            return None
        request = json.loads(raw)
        module_root = Path(__file__).resolve().parents[1] / "implementation"
        if str(module_root) not in sys.path:
            sys.path.insert(0, str(module_root))
        from kernel.signed_owner_release import read_pinned_root_owner_public_key
        key = read_pinned_root_owner_public_key(
            Path("/etc/jason-owner-release/verified-owner-public-key.json")
        )
        proof = verify_signed_mcp_owner_request(
            state_root, record, request, public_key=key,
        )
        if source != "authenticated_signed_mcp_owner:" + proof["approval_id"]:
            return None
        scope = (record.get("manual_scope_review") or {}).get("scope_sha256")
        rollback = str(record.get("rollback_sha") or "")
        if scope != proof["scope_sha256"] or rollback != proof["rollback_sha"]:
            return None
        return {
            "authorization": "authenticated_signed_mcp_owner_one_transaction_unfreeze",
            "release_id": release_id,
            "candidate_sha": candidate,
            "rollback_sha": rollback,
            "scope_sha256": scope,
            "recovery_profile_id": "authenticated_owner_exact_sha_unfreeze",
            "declaration_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
            "explicit_unfreeze_receipt_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
            "owner_approval_source": source,
            "standing_authority": False,
            "restore_freeze_after_transaction": True,
            "authenticated_owner_approval_id": proof["approval_id"],
        }
    except (OSError, ValueError, TypeError, KeyError, ReleaseManagerError,
            PermissionError, json.JSONDecodeError):
        return None


def explicit_owner_one_transaction_freeze_context(
    state_root: Path, record: Mapping[str, Any], *, max_age_seconds: int = 900,
) -> dict[str, Any] | None:
    """Admit a recently recorded distinct Owner decision, never a standing waiver.

    Called inside the native production transaction lock after source/health
    checks. A pending authorization cannot remove the freeze on its own.
    """
    if str(record.get("state") or "") != "production_eligible":
        return None
    # Prefer one independent, signed Entra Owner transaction proof to the
    # legacy Teams/unfreeze paths when that exact evidence is present.
    signed_mcp = signed_mcp_owner_one_transaction_freeze_context(
        state_root, record,
    )
    if signed_mcp is not None:
        return signed_mcp
    if record.get("replacement_unfreeze_authorization") is not None:
        return signed_replacement_unfreeze_context(state_root, record)
    if record.get("renewed_initial_unfreeze_authorization") is not None:
        return signed_renewed_initial_one_transaction_freeze_context(state_root, record)
    if record.get("signed_initial_unfreeze_authorization") is not None:
        return signed_initial_one_transaction_freeze_context(state_root, record)
    candidate = str((record.get("release_candidate") or {}).get("candidate_sha") or "")
    rollback = str(record.get("rollback_sha") or "")
    scope = (record.get("manual_scope_review") or {}).get("scope_sha256")
    release_id = str(record.get("release_id") or "")
    owner = record.get("owner_approval") or {}
    source = str(owner.get("source") or "")
    if (not SHA.fullmatch(candidate) or not SHA.fullmatch(rollback)
            or not isinstance(scope, str) or not re.fullmatch(r"[0-9a-f]{64}", scope)
            or release_id != record_id(candidate)
            or owner.get("approved") is not True or owner.get("candidate_sha") != candidate
            or not (source == "explicit_owner_instruction" or re.fullmatch(
                r"authenticated_mobile_teams_owner:relapproval-[0-9a-f]{32}", source))):
        return None
    path = state_root / "owner-explicit-unfreeze-receipts" / (release_id + ".json")
    try:
        info = path.lstat()
        if (path.is_symlink() or not stat.S_ISREG(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.geteuid() or info.st_gid != os.getegid()
                or not 1 <= info.st_size <= 8192):
            return None
        raw = path.read_bytes()
        receipt = json.loads(raw)
        marker = _freeze_marker_snapshot(state_root)
        recorded_at = datetime.fromisoformat(str(receipt.get("recorded_at") or "").replace("Z", "+00:00"))
        at = datetime.now(timezone.utc)
        if recorded_at.tzinfo is None:
            return None
        age = (at - recorded_at.astimezone(timezone.utc)).total_seconds()
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError, ReleaseManagerError):
        return None
    if (not 0 <= age <= max_age_seconds
            or receipt.get("schema_version") != "1.0"
            or receipt.get("authorization") != "explicit_exact_sha_owner_unfreeze"
            or receipt.get("release_id") != release_id
            or receipt.get("candidate_sha") != candidate
            or receipt.get("rollback_sha") != rollback
            or receipt.get("scope_sha256") != scope
            or receipt.get("prior_release_approval_source") != source
            or receipt.get("owner_approval_source") != "explicit_owner_instruction"
            or receipt.get("status") != "authorized_pending"
            or receipt.get("freeze_remains_active") is not True
            or receipt.get("restore_freeze_after_transaction") is not True
            or receipt.get("standing_authority") is not False
            or receipt.get("automatic_publish_authority") is not False
            or receipt.get("freeze_sha256_before") != marker["sha256"]):
        return None
    return {
        "authorization": "explicit_owner_one_transaction_unfreeze",
        "release_id": release_id,
        "candidate_sha": candidate, "rollback_sha": rollback,
        "scope_sha256": scope,
        "recovery_profile_id": "explicit_exact_sha_owner_unfreeze",
        "declaration_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "explicit_unfreeze_receipt_sha256": "sha256:" + hashlib.sha256(raw).hexdigest(),
        "owner_approval_source": source,
        "restore_freeze_after_transaction": True,
        "standing_authority": False,
    }



def manual_release_scope_review(
    repo: Path, state_root: Path, record: dict[str, Any], *,
    include_prs: tuple[int, ...] = (),
    include_commits: tuple[str, ...] = (),
    acknowledged_prs: tuple[int, ...] = (),
    acknowledged_worktrees: tuple[str, ...] = (),
    record_review: bool = False,
) -> dict[str, Any]:
    """Review an exact protected-history release; no deployment or checkout edits.

    A scope acknowledgement is technical change-integration evidence, NOT
    owner deployment authorization. It is bound to the candidate and baseline
    and must be recomputed under the production lock before any mutation.
    """
    import importlib.util
    source = repo / "tools/manual_release_scope.py"
    if source.is_symlink() or not source.is_file():
        raise ReleaseManagerError("canonical manual scope reviewer is unavailable")
    spec = importlib.util.spec_from_file_location("jason_manual_release_scope", source)
    if spec is None or spec.loader is None:
        raise ReleaseManagerError("canonical manual scope reviewer cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    candidate = exact_sha(str(
        (record.get("release_candidate") or {}).get("candidate_sha") or ""
    ), "candidate_sha")
    baseline = exact_sha(str(record.get("rollback_sha") or ""), "rollback_sha")
    try:
        result = module.review(
            repo, module.repository_from_origin(repo), baseline, candidate,
            allowed_prs=include_prs,
            allowed_commits=include_commits,
            acknowledged_prs=acknowledged_prs,
            acknowledged_worktrees=acknowledged_worktrees,
        )
    except module.ScopeBlocked as exc:
        raise ReleaseManagerError("manual scope review failed closed: " + str(exc)) from exc
    if record_review:
        if record.get("state") != "production_eligible":
            raise ReleaseManagerError("scope review requires production_eligible release")
        if result.get("status") != "SCOPE_REVIEWED_NOT_DEPLOYMENT_APPROVED":
            raise ReleaseManagerError(
                "scope review blocked unacknowledged merged changes or parallel work"
            )
        record["manual_scope_review"] = {
            "schema_version": "1.0",
            "candidate_sha": candidate,
            "baseline_sha": baseline,
            "scope_sha256": result["scope_sha256"],
            "included_prs": sorted(set(include_prs)),
            "included_commits": sorted(set(include_commits)),
            "acknowledged_prs": sorted(set(acknowledged_prs)),
            "acknowledged_worktrees": sorted(set(acknowledged_worktrees)),
            "recorded_at": now(),
        }
        save_record(state_root, record)
    return result


def require_current_manual_scope_review(
    repo: Path, state_root: Path, record: dict[str, Any]
) -> None:
    """Reject promotions without a fresh complete review of *all* merged work."""
    receipt = record.get("manual_scope_review")
    if not isinstance(receipt, dict) or receipt.get("schema_version") != "1.0":
        raise ReleaseManagerError(
            "manual release blocked: full change/parallel-work review is missing"
        )
    candidate = exact_sha(str(
        (record.get("release_candidate") or {}).get("candidate_sha") or ""
    ), "candidate_sha")
    baseline = exact_sha(str(record.get("rollback_sha") or ""), "rollback_sha")
    if receipt.get("candidate_sha") != candidate or receipt.get("baseline_sha") != baseline:
        raise ReleaseManagerError("manual scope review is for a different release")
    result = manual_release_scope_review(
        repo, state_root, record,
        include_prs=tuple(receipt.get("included_prs") or ()),
        include_commits=tuple(receipt.get("included_commits") or ()),
        acknowledged_prs=tuple(receipt.get("acknowledged_prs") or ()),
        acknowledged_worktrees=tuple(receipt.get("acknowledged_worktrees") or ()),
    )
    if (result.get("status") != "SCOPE_REVIEWED_NOT_DEPLOYMENT_APPROVED"
            or receipt.get("scope_sha256") != result.get("scope_sha256")):
        raise ReleaseManagerError(
            "manual release scope changed: repeat review of merged and unfinished work"
        )


def require_owner_production_deployment_unfrozen(state_root: Path) -> None:
    """Refuse any production promotion while an exact owner freeze is recorded.

    The existing auto-promotion incident hold controls unattended scheduling
    and intentional manual mode. This separate marker freezes BOTH entry
    points without preventing read-only diagnostics, isolated preproduction,
    or emergency rollback to the independently verified baseline.

    A symlink, directory, or unreadable marker fails closed; no caller can
    bypass this check by passing an absent/unreadable marker value.
    """
    marker = state_root / "production-deployment-freeze"
    try:
        marker.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        raise ReleaseManagerError(
            "owner production deployment freeze status cannot be verified"
        ) from exc
    raise ReleaseManagerError(
        "owner production deployment freeze is active: "
        "manual and automatic promotions are prohibited"
    )


@contextmanager
def temporary_worker_admission_gate():
    """Block ALL timer/watchdog worker starts throughout native promotion.

    The source-verified release controller owns the exclusive production mutex.
    Before the old host has been reconciled, its installed watchdog does not
    yet know about that mutex. A runtime-only systemd ExecCondition in front
    of the OLD worker closes that bootstrap race. The normal unit, timer, and
    owner freeze are never edited. This drop-in is removed on all exits.
    """
    uid = os.getuid()
    env = user_systemd_env()
    runtime = Path(env['XDG_RUNTIME_DIR'])
    if (runtime.is_symlink() or not runtime.is_dir()
            or runtime.stat().st_uid != uid):
        raise ReleaseManagerError('trusted user systemd runtime is unavailable')
    unit_root = runtime / 'systemd' / 'user'
    if (unit_root.is_symlink() or not unit_root.is_dir()
            or unit_root.stat().st_uid != uid):
        raise ReleaseManagerError('trusted user systemd unit runtime is unavailable')
    gate = CONTROLLER_SOURCE.parent / 'pmv3_worker_release_gate.py'
    if (not gate.is_file() or gate.is_symlink()
            or ' ' in str(gate) or '\n' in str(gate)):
        raise ReleaseManagerError('exact-source worker admission gate is missing')
    dropin = unit_root / 'jason-support-repair-worker.service.d'
    created_dir = False
    if dropin.exists():
        if (dropin.is_symlink() or not dropin.is_dir()
                or dropin.stat().st_uid != uid):
            raise ReleaseManagerError('existing worker drop-in path is not trusted')
    else:
        dropin.mkdir(mode=0o700)
        created_dir = True
    guard_file = dropin / '90-pmv3-locked-transaction-admission.conf'
    if guard_file.exists() or guard_file.is_symlink():
        raise ReleaseManagerError('PMV3 worker admission guard already exists')
    configured = False

    def reload_systemd():
        cmd = subprocess.run(
            ['systemctl', '--user', 'daemon-reload'],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, check=False, timeout=30,
        )
        if cmd.returncode:
            raise ReleaseManagerError(
                'user systemd worker admission reload failed: '
                + cmd.stderr[:180]
            )

    try:
        fd = os.open(
            guard_file,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL
            | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0),
            0o600,
        )
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write('[Service]\nExecCondition=/usr/bin/python3 '
                         + str(gate) + '\n')
            handle.flush()
            os.fsync(handle.fileno())
        configured = True
        reload_systemd()
        yield
    finally:
        if configured:
            guard_file.unlink()
        if created_dir and dropin.is_dir() and not list(dropin.iterdir()):
            dropin.rmdir()
        if configured:
            reload_systemd()


def require_pmv3_engineering_quiescent() -> None:
    """Fail before production mutation while the long-running PMV3 worker is active."""
    completed = subprocess.run(
        [
            "systemctl", "--user", "show", "jason-support-repair-worker.service",
            "-p", "ActiveState", "--value",
        ],
        env=user_systemd_env(),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        timeout=15,
    )
    if completed.returncode != 0:
        raise ReleaseManagerError(
            "PMV3 engineering worker state cannot be verified before production mutation"
        )
    state = completed.stdout.strip()
    if state in {"active", "activating", "reloading", "deactivating"}:
        raise ReleaseManagerBusy(
            "PMV3 engineering worker is active; production promotion deferred before mutation"
        )
    if state not in {"inactive", "failed"}:
        raise ReleaseManagerError(
            "PMV3 engineering worker returned unsupported ActiveState: " + state[:80]
        )



def require_retired_mode_approval(state_root: Path, record: Mapping[str, Any]) -> None:
    """Require a fresh, independently signed exact normal-mode decision.

    No historic approval boolean or legacy freeze proof can be reused.
    The native root acceptance path must independently verify the same mode.
    """
    proof_module = _normal_owner_proof(state_root)
    read_retired_release_policy = proof_module.read_retired_release_policy
    require_normal_deployment_enabled = proof_module.require_normal_deployment_enabled
    read_pinned_root_owner_public_key = proof_module.read_pinned_root_owner_public_key
    OwnerReleaseProofDenied = proof_module.OwnerReleaseProofDenied
    policy = read_retired_release_policy()
    if policy is None:
        raise ReleaseManagerError("unfrozen production requires root-attested retirement policy")
    try:
        require_normal_deployment_enabled(state_root, policy)
        # Both native and historical Release Managers consume the same
        # Root-custodied setting. A Teams-only rollout must not leave the
        # old MCP OAuth release path as a fallback. Signed Teams authority is
        # independently verified by the existing Root-native objective.
        if proof_module.read_normal_release_approval_channel() == "signed_teams_owner_only":
            raise ReleaseManagerError(
                "production release requires original Root-verified signed Teams Owner plan")
        release_id = str(record.get("release_id") or "")
        candidate = str((record.get("release_candidate") or {}).get("candidate_sha") or "")
        if not SHA.fullmatch(candidate) or release_id != record_id(candidate):
            raise ReleaseManagerError("retired-mode exact release identity missing")
        p = state_root / "owner-approval-requests-processed" / (release_id + ".json")
        meta = p.lstat()
        if (p.is_symlink() or not stat.S_ISREG(meta.st_mode)
                or meta.st_uid != os.geteuid() or stat.S_IMODE(meta.st_mode) != 0o600
                or meta.st_nlink != 1 or not 0 < meta.st_size <= 16384):
            raise ReleaseManagerError("retired-mode signed decision custody invalid")
        request = json.loads(p.read_bytes())
        key = read_pinned_root_owner_public_key(
            Path("/etc/jason-owner-release/verified-owner-public-key.json"))
        proof = verify_signed_mcp_owner_request(state_root, record, request, public_key=key)
        owner = record.get("owner_approval") or {}
        if (proof["schema_version"] != "2.0"
                or proof["release_policy_sha256"] != policy
                or owner.get("approved") is not True
                or owner.get("candidate_sha") != candidate
                or owner.get("source") != "authenticated_signed_mcp_owner:" + proof["approval_id"]):
            raise ReleaseManagerError("retired-mode fresh exact Owner decision required")
    except (OSError, ValueError, TypeError, KeyError, OwnerReleaseProofDenied) as exc:
        raise ReleaseManagerError("retired-mode Owner authorization denied") from exc



def deploy_production(repo: Path, state_root: Path, record: dict[str, Any]) -> dict[str, Any]:
    # Freeze evaluation is serialized under the same production transaction
    # lock. This permits one exact signed recovery exception without creating a
    # race where another promoter observes the marker temporarily absent.
    lock = acquire_production_transaction_lock(repo, state_root, record)
    opened_freeze: dict[str, Any] | None = None
    try:
        with temporary_worker_admission_gate():
            try:
                # The PMV3 worker can legitimately run for hours. Never enter the
                # production mutation path and later wait only 180 seconds for it.
                # Holding the production lock first prevents a new PMV3 pass from
                # starting; the active-state check handles work that began earlier.
                require_pmv3_engineering_quiescent()
                restore_stranded_one_transaction_freeze_under_lock(state_root)
                # Native transaction lock already held: resolve only a previously
                # signed, interrupted gateway activation back to its exact LKG.
                # This can NEVER authorize or initiate a new activation.
                workboard_surface.recover_interrupted(state_root)
                require_current_manual_scope_review(repo, state_root, record)
                require_current_protected_release_source(repo, record)
                require_host_reconciler_ready(state_root)

                recovery_context = None
                marker = state_root / PRODUCTION_FREEZE_MARKER
                freeze_active = marker.exists() or marker.is_symlink()
                if freeze_active:
                    # A retired policy must never coexist with an active
                    # marker or permit fallback to a legacy exception.
                    if _normal_owner_proof(state_root).read_retired_release_policy() is not None:
                        raise ReleaseManagerError("retired release policy conflicts with active freeze")
                    # A frozen recovery is admitted only when the complete fresh drift
                    # set matches the reviewed recovery profile AND the already signed
                    # Teams release card bound the source-declared one-transaction
                    # freeze purpose, manifest and scope.
                    try:
                        control = _read_protected_snapshot(
                            state_root, "production-control-state.json"
                        )
                        drift = _read_protected_snapshot(
                            state_root, "production-drift.json"
                        )
                        recovery_context = governed_open_breaker_recovery_context(
                            repo, state_root, record, require_owner_approval=True,
                            control=control, drift=drift,
                        )
                    except ReleaseManagerError:
                        recovery_context = None
                    exception_context = (
                        one_transaction_freeze_exception_context(
                            repo, state_root, record, recovery_context,
                        ) if recovery_context is not None else None
                    )
                    if exception_context is None and recovery_context is None:
                        # A separate direct Owner decision can admit only a
                        # breaker-CLOSED normal deployment, not an open-breaker
                        # recovery exception or an indefinite global unfreeze.
                        revalidate_circuit_breaker(state_root)
                        exception_context = owner_release_transaction_context(
                            state_root, record,
                        )
                        if exception_context is None:
                            # Compatibility only for approvals recorded before
                            # transaction_binding existed. No new workflow
                            # should mint a separate unfreeze receipt.
                            exception_context = explicit_owner_one_transaction_freeze_context(
                                state_root, record,
                            )
                    if exception_context is None:
                        require_owner_production_deployment_unfrozen(state_root)
                        raise ReleaseManagerError("production freeze exception evidence is incomplete")
                    opened_freeze = begin_one_transaction_freeze_exception(
                        state_root, exception_context,
                    )
                    # The global freeze was validly lifted for this one transaction;
                    # bounded stopped-container retention may now run.
                    reconcile_stopped_rollback_retention()
                else:
                    require_retired_mode_approval(state_root, record)
                    # Ordinary unfrozen promotion preserves the historical ordering:
                    # retention first, then breaker revalidation.
                    reconcile_stopped_rollback_retention()
                    try:
                        revalidate_circuit_breaker(state_root)
                    except ReleaseManagerError as ordinary_breaker_error:
                        try:
                            control = _read_protected_snapshot(
                                state_root, "production-control-state.json"
                            )
                            drift = _read_protected_snapshot(
                                state_root, "production-drift.json"
                            )
                            recovery_context = governed_open_breaker_recovery_context(
                                repo, state_root, record, require_owner_approval=True,
                                control=control, drift=drift,
                            )
                        except ReleaseManagerError:
                            recovery_context = None
                        if recovery_context is None:
                            raise ordinary_breaker_error

                if recovery_context is None:
                    return _deploy_production_locked(repo, state_root, record)
                return _deploy_production_locked(
                    repo, state_root, record, recovery_context=recovery_context
                )
            finally:
                if opened_freeze is not None:
                    try:
                        latest = load_record(state_root, str(record.get("release_id") or ""))
                        release_state = str(latest.get("state") or "unknown")
                    except Exception:
                        release_state = str(record.get("state") or "unknown")
                    restore_one_transaction_freeze_exception(
                        state_root, opened_freeze, release_state=release_state,
                    )
    finally:
        release_production_transaction_lock(lock)



def rollback_closed_release(
    repo: Path,
    state_root: Path,
    *,
    release_id: str,
    candidate_sha: str,
    scope_sha256: str,
    rollback_sha: str,
    reason: str,
) -> dict[str, Any]:
    """Rollback one closed release to its exact recorded pre-release LKG.

    This is a bounded post-acceptance recovery path. It requires the original
    exact-SHA Owner approval/unfreeze receipt, the same reviewed scope digest,
    the exact recorded rollback SHA, an active production freeze, and a
    complete prior LKG manifest. It grants no standing rollback authority.
    """
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    rollback_sha = exact_sha(rollback_sha, "rollback_sha")
    if re.fullmatch(r"[0-9a-f]{64}", scope_sha256 or "") is None:
        raise ReleaseManagerError("exact reviewed scope SHA-256 is required")
    if not reason.strip():
        raise ReleaseManagerError("post-acceptance rollback reason is required")

    record = load_record(state_root, release_id)
    candidate = str((record.get("release_candidate") or {}).get("candidate_sha") or "")
    scope = record.get("manual_scope_review") or {}
    owner = record.get("owner_approval") or {}
    production = record.get("production") or {}
    baseline = dict(record.get("last_known_good_manifest") or {})
    if record.get("state") != "closed":
        raise ReleaseManagerError("post-acceptance rollback requires a closed release")
    if candidate != candidate_sha or record.get("rollback_sha") != rollback_sha:
        raise ReleaseManagerError("rollback arguments differ from the closed release")
    if scope.get("candidate_sha") != candidate_sha or scope.get("baseline_sha") != rollback_sha or scope.get("scope_sha256") != scope_sha256:
        raise ReleaseManagerError("rollback scope differs from the reviewed release scope")
    if owner.get("approved") is not True or owner.get("candidate_sha") != candidate_sha:
        raise ReleaseManagerError("exact candidate Owner approval is missing")
    if production.get("live_sha") != candidate_sha or not production.get("verified_at"):
        raise ReleaseManagerError("closed release lacks verified production evidence")
    if baseline.get("complete") is not True or baseline.get("revision") != rollback_sha:
        raise ReleaseManagerError("recorded pre-release LKG is incomplete or mismatched")

    explicit_path = state_root / "owner-explicit-unfreeze-receipts" / (release_id + ".json")
    explicit = json.loads(explicit_path.read_text(encoding="utf-8")) if explicit_path.is_file() else {}
    if (
        explicit.get("authorization") != "explicit_exact_sha_owner_unfreeze"
        or explicit.get("status") != "consumed"
        or explicit.get("candidate_sha") != candidate_sha
        or explicit.get("rollback_sha") != rollback_sha
        or explicit.get("scope_sha256") != scope_sha256
        or explicit.get("freeze_restored") is not True
        or explicit.get("standing_authority") is not False
    ):
        raise ReleaseManagerError("consumed exact Owner unfreeze receipt does not authorize this rollback")
    try:
        freeze = _freeze_marker_snapshot(state_root)
    except (OSError, ReleaseManagerError) as exc:
        raise ReleaseManagerError(
            "production freeze is not restored to the authorized bytes"
        ) from exc
    if freeze.get("sha256") != explicit.get("freeze_sha256_after"):
        raise ReleaseManagerError("production freeze is not restored to the authorized bytes")

    receipt_path = state_root / "owner-postacceptance-rollback-receipts" / (release_id + ".json")
    receipt_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    receipt = {
        "schema_version": "1.0",
        "authorization": "explicit_exact_sha_owner_postacceptance_rollback",
        "release_id": release_id,
        "candidate_sha": candidate_sha,
        "rollback_sha": rollback_sha,
        "scope_sha256": scope_sha256,
        "reason": reason.strip()[:700],
        "source_unfreeze_receipt_sha256": (
            "sha256:" + hashlib.sha256(explicit_path.read_bytes()).hexdigest()
        ),
        "freeze_sha256_before": freeze["sha256"],
        "restore_freeze_after_transaction": True,
        "standing_authority": False,
        "authorized_at": now(),
        "status": "authorized_pending",
    }
    atomic_json(receipt_path, receipt)

    lock = acquire_production_transaction_lock(repo, state_root, record)
    candidate_tree = None
    rollback_tree = None
    opened_freeze: dict[str, Any] | None = None
    recovery_steps: dict[str, Any] = {}
    result: dict[str, Any] | None = None
    rollback_error: Exception | None = None
    try:
        with temporary_worker_admission_gate():
            require_pmv3_engineering_quiescent()
            live_production_alignment(candidate_sha)
            opened_freeze = begin_postacceptance_rollback_freeze_exception(
                state_root, receipt_path
            )
            require_owner_production_deployment_unfrozen(state_root)
            candidate_tree = worktree(repo, state_root, candidate_sha)
            rollback_tree = worktree(repo, state_root, rollback_sha)
            runtime_script = candidate_tree / "infrastructure" / "jason-runtime" / "production-deploy.sh"
            mcp_script = candidate_tree / "infrastructure" / "jason-mcp" / "production-deploy.sh"
            if not runtime_script.is_file() or not mcp_script.is_file():
                raise ReleaseManagerError("candidate rollback scripts are unavailable")

            prior_qbo = declared_quickbooks_read_profile(rollback_tree)
            prior_at = declared_autotask_read_profile(rollback_tree)
            if prior_qbo is None:
                raise ReleaseManagerError("rollback QuickBooks profile is unavailable")
            previous_uid = worker_enrollment.approved_diagnostic_uid(rollback_tree)
            prior_release_mode = str(baseline.get("mobile_release_approval_mode") or "")
            if prior_release_mode not in {"off", "owner_only_pilot", "owner_reviewed", "admin_approver_separated"}:
                raise ReleaseManagerError("rollback release approval mode is invalid")

            rollback_env = quickbooks_rollback_environment(
                os.environ, rollback_sha=rollback_sha, prior_profile=prior_qbo
            )
            if prior_at is not None:
                rollback_env = autotask_rollback_environment(
                    rollback_env, prior_autotask_profile=prior_at
                )
            rollback_env[worker_enrollment.ENV_NAME] = previous_uid
            rollback_env["JASON_RELEASE_MOBILE_APPROVAL_ROLLBACK_MODE"] = prior_release_mode

            # Open the breaker before host rollback. The root reconciler already
            # recognizes only the exact previous_last_known_good while open.
            open_circuit_breaker(
                state_root, record,
                reason="post_acceptance_rollback: " + reason.strip()[:600],
                rollback_verified=False,
            )

            pin_exact_rollback_image("mcp", baseline)
            run([str(mcp_script)], cwd=candidate_tree, env=rollback_env)
            if not rollback_surface_is_verified("mcp", rollback_sha, baseline):
                raise ReleaseManagerError("MCP post-acceptance rollback is not verified")
            recovery_steps["mcp"] = "restored_and_verified"

            host_result = request_host_reconcile(state_root, rollback_sha)
            verify_host_reconciliation_evidence(host_result, rollback_sha)
            recovery_steps["host"] = "restored_and_verified"

            manager = install_release_manager_from_current(rollback_sha)
            recovery_steps["release_manager"] = manager

            restored_policy = restore_mobile_release_approval_policy(state_root, record)
            recovery_steps["approval_policy"] = restored_policy

            pin_exact_rollback_image("runtime", baseline)
            run([str(runtime_script)], cwd=candidate_tree, env=rollback_env)
            wait_live_runtime()
            if not rollback_surface_is_verified("runtime", rollback_sha, baseline):
                raise ReleaseManagerError("runtime post-acceptance rollback is not verified")
            recovery_steps["runtime"] = "restored_and_verified"

            if workboard_surface.source_declaration(candidate_tree)["profile"] != "off":
                workboard_restored = workboard_surface.rollback(
                    candidate_tree, state_root, record,
                )
                recovery_steps["openclaw_workboard"] = workboard_restored["status"]

            alignment = live_production_alignment(rollback_sha)
            verified = capture_production_manifest(rollback_sha)
            if verified.get("complete") is not True:
                raise ReleaseManagerError("post-acceptance rollback manifest is incomplete")
            for surface in ("runtime", "mcp"):
                if verified.get(surface + "_image_id") != baseline.get(surface + "_image_id"):
                    raise ReleaseManagerError("post-acceptance rollback image differs from recorded LKG")

            set_last_known_good(
                state_root, verified, release_id="release-" + rollback_sha[:16]
            )
            record["failure"] = {
                "at": now(),
                "error": "PostDeploymentAcceptanceFailure",
                "message": reason.strip()[:700],
                "rollback_verified": True,
                "rollback_errors": [],
                "rollback_actions": recovery_steps,
            }
            record["state"] = "rolled_back"
            record.setdefault("history", []).append({
                "at": now(), "state": "rolled_back",
                "gate": "post_deployment_acceptance_failure",
            })
            save_record(state_root, record)
            open_circuit_breaker(
                state_root, record,
                reason="post_acceptance_failure_rolled_back: " + reason.strip()[:560],
                rollback_verified=True,
            )
            result = {
                "status": "rolled_back",
                "release_id": release_id,
                "candidate_sha": candidate_sha,
                "rollback_sha": rollback_sha,
                "rollback_verified": True,
                "alignment": alignment,
                "manifest": verified,
                "recovery_steps": recovery_steps,
            }
    except Exception as exc:
        rollback_error = exc
    finally:
        release_state = "rolled_back" if result is not None else "rollback_failed"
        if opened_freeze is not None:
            restore_one_transaction_freeze_exception(
                state_root, opened_freeze, release_state=release_state
            )
        if candidate_tree is not None:
            remove_worktree(repo, candidate_tree)
        if rollback_tree is not None:
            remove_worktree(repo, rollback_tree)
        release_production_transaction_lock(lock)

    current_receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    if rollback_error is not None:
        current_receipt.update({
            "status": "failed",
            "failed_at": now(),
            "error": type(rollback_error).__name__,
            "message": str(rollback_error)[:700],
        })
        atomic_json(receipt_path, current_receipt)
        raise rollback_error
    if result is None:
        raise ReleaseManagerError("post-acceptance rollback returned without a verified result")
    current_receipt.update({
        "status": "consumed",
        "completed_at": now(),
        "rollback_verified": True,
    })
    atomic_json(receipt_path, current_receipt)
    return result

def prepare_release(
    repo: Path,
    state_root: Path,
    candidate_sha: str,
    change_class: str,
    *,
    owner_approved: bool = False,
    reissue_rolled_back: bool = False,
    support_item: str | None = None,
    support_pr_number: int | None = None,
) -> dict[str, Any]:
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    if change_class == 'support':
        verify_support_release_binding(
            repo, candidate_sha, support_item, support_pr_number,
        )
    elif support_item is not None or support_pr_number is not None:
        raise ReleaseManagerError('non-Support release cannot claim Support identity')
    # Routine promotion and explicit owner-authorized preparation must share the
    # same bounded, stopped-container-only retention hygiene. It must run
    # before breaker revalidation (which checks drift including retention).
    # Any Docker failure fails closed rather than masking real drift.
    reconcile_stopped_rollback_retention()
    release_id = record_id(candidate_sha)
    original = None
    recovery_reissue_context = None
    if reissue_rolled_back:
        original = load_record(state_root, release_id)
        verified_rollback = (
            original.get("state") == "rolled_back"
            and (original.get("failure") or {}).get("rollback_verified") is True
        )
        reconstructed_failed_attempt = restored_failed_freeze_receipt_allows_reissue(
            state_root, original, candidate_sha
        )
        if not (verified_rollback or reconstructed_failed_attempt):
            raise ReleaseManagerError(
                "reissue requires a verified rolled-back release or exact restored failed freeze receipt"
            )
        recovery_profile = str(
            ((original.get("precreate_open_breaker_recovery") or {}).get("profile_id"))
            or ((original.get("one_transaction_freeze_exception") or {}).get(
                "required_recovery_profile_id"
            ))
            or ""
        )
        if (
            reconstructed_failed_attempt
            or recovery_profile == "provider_identity_and_authority_recovery"
        ):
            recovery_reissue_context = governed_open_breaker_recovery_context(
                repo, state_root, original, require_owner_approval=False,
                allowed_record_states=frozenset({
                    "failed", "rolled_back", "production_eligible",
                }),
            )
    fresh_recovery_context = None
    if not reissue_rolled_back:
        fresh_recovery_context = prepare_open_breaker_recovery_alignment(
            repo,
            state_root,
            candidate_sha=candidate_sha,
            change_class=change_class,
        )
    if recovery_reissue_context is None and fresh_recovery_context is None:
        revalidate_circuit_breaker(state_root)
    if reissue_rolled_back:
        assert original is not None
        if (original.get("release_candidate") or {}).get("candidate_sha") != candidate_sha:
            raise ReleaseManagerError("reissue source does not match historical attempt")
        for attempt in range(1, 1000):
            next_id = f"{release_id}-retry-{attempt}"
            if record_path(state_root, next_id).exists():
                existing = load_record(state_root, next_id)
                if (existing.get("release_candidate") or {}).get("candidate_sha") != candidate_sha:
                    raise ReleaseManagerError("existing retry attempt has mismatched source")
                if existing.get("state") not in {"rolled_back", "failed"}:
                    raise ReleaseManagerError("an existing retry attempt must be completed or explicitly resolved before reissue")
                continue
            if not record_path(state_root, next_id).exists():
                release_id = next_id
                break
        else:
            raise ReleaseManagerError("reissue attempt limit exceeded")
    path = record_path(state_root, release_id)

    if path.exists():
        record = load_record(state_root, release_id)
        if record.get('change_class') != change_class:
            raise ReleaseManagerError('existing release changed its reviewed change class')
        if change_class == 'support' and (
            record.get('support_item') != support_item
            or record.get('support_pr_number') != support_pr_number
        ):
            raise ReleaseManagerError('existing release Support identity does not match')
        state = str(record.get("state") or "")
        if state in {
            "production_eligible",
            "production",
            "production_verified",
            "closed",
        }:
            return record
        if state == "release_candidate":
            return run_preproduction(repo, state_root, record)
        if state == "development" and record.get("revalidation_required"):
            previous = {
                "rollback_sha": record.get("rollback_sha"),
                "revalidation_required": record.get("revalidation_required"),
                "history": list(record.get("history") or []),
            }
            live = live_runtime()
            rollback_sha = exact_sha(str(live["revision"]), "rollback_sha")
            rebuilt = create_record(
                repo=repo,
                state_root=state_root,
                candidate_sha=candidate_sha,
                rollback_sha=rollback_sha,
                change_class=str(record.get("change_class") or change_class),
                owner_approved=bool((record.get("owner_approval") or {}).get("approved")),
                support_item=support_item,
                support_pr_number=support_pr_number,
            )
            rebuilt["prior_revalidation"] = previous
            save_record(state_root, rebuilt)
            return run_preproduction(repo, state_root, rebuilt)
        raise ReleaseManagerError(
            f"existing release {release_id} is not safely resumable from state {state}"
        )

    if recovery_reissue_context is not None:
        rollback_sha = exact_sha(
            str(recovery_reissue_context["rollback_sha"]), "rollback_sha"
        )
    elif fresh_recovery_context is not None:
        rollback_sha = exact_sha(
            str(fresh_recovery_context["rollback_sha"]), "rollback_sha"
        )
    else:
        live = live_runtime()
        rollback_sha = exact_sha(str(live["revision"]), "rollback_sha")
    record = create_record(
        repo=repo,
        state_root=state_root,
        candidate_sha=candidate_sha,
        rollback_sha=rollback_sha,
        change_class=change_class,
        owner_approved=owner_approved,
        support_item=support_item,
        support_pr_number=support_pr_number,
        release_id_override=release_id if reissue_rolled_back else None,
    )
    if reissue_rolled_back:
        record["reissued_from"] = record_id(candidate_sha)
        save_record(state_root, record)
    return run_preproduction(repo, state_root, record)


def production_gate_result(repo: Path, record: dict[str, Any]) -> dict[str, Any]:
    policy = gate.load_json(repo / "config" / "release-manager-policy.json")
    support = gate.parse_support((repo / "SUPPORT.md").read_text(encoding="utf-8"))
    todos = gate.parse_todos(
        (repo / "docs" / "roadmaps" / "Project-Jason-TODO-and-Future-Ideas.md").read_text(
            encoding="utf-8"
        )
    )
    return gate.evaluate_transition(
        record,
        "production",
        policy,
        support_items=support,
        todos=todos,
    )


def reconcile_stopped_rollback_retention(*, keep: int = 16) -> int:
    """Observe rollback inventory; the native archive/approval gate owns removal.

    Retain the compatibility argument for existing callers. An aggregate age
    cutoff is not a verified per-service floor or authority to delete.
    """
    output = run(['docker', 'ps', '-a', '--filter', 'status=exited',
                  '--format', '{{.CreatedAt}}|{{.Names}}'])
    names = []
    for line in output.splitlines():
        created, sep, name = line.partition('|')
        if not sep or not created or not name:
            raise ReleaseManagerError('rollback inventory malformed')
        if re.fullmatch(r'jason-[a-z0-9][a-z0-9-]{0,63}-rollback-[A-Za-z0-9][A-Za-z0-9_.-]{0,127}',name):
            names.append(name)
    if len(names) != len(set(names)):
        raise ReleaseManagerError('rollback inventory duplicate')
    print("ROLLBACK_RETENTION_NATIVE_REVIEW="+json.dumps({
        "stopped_rollback_containers":len(names),
        "archive_and_exact_approval_required":True,
        "production_containers_removed":0,
    },sort_keys=True),flush=True)
    return len(names)


def authoritative_auto_promotion_head(repo: Path) -> str:
    """Read the exact protected remote-main tip, never a stale local checkout."""
    try:
        result = subprocess.run(
            ["git", "ls-remote", "--exit-code", "origin", "refs/heads/main"],
            cwd=repo, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, check=False, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ReleaseManagerError("protected main cannot be verified for automatic promotion") from exc
    if result.returncode != 0:
        raise ReleaseManagerError("protected main cannot be verified for automatic promotion")
    lines = [line.split() for line in result.stdout.splitlines() if line.strip()]
    if (len(lines) != 1 or len(lines[0]) != 2
            or lines[0][1] != "refs/heads/main"
            or not SHA.fullmatch(lines[0][0])):
        raise ReleaseManagerError("protected main returned an invalid exact revision")
    return lines[0][0]


def require_current_protected_release_source(repo: Path, record: dict[str, Any]) -> None:
    """Reject a superseded/manual candidate before a production transaction.

    Automatic selection remains latest-main. JES-005 permits an exact reviewed
    protected ancestor only after independent lineage and newer-path checks.
    This source proof grants no approval, freeze exception or mutation authority.
    """
    candidate = str((record.get("release_candidate") or {}).get("candidate_sha") or "")
    baseline = str(record.get("rollback_sha") or "")
    if not SHA.fullmatch(candidate) or not SHA.fullmatch(baseline):
        raise ReleaseManagerError("production candidate or baseline SHA is invalid")
    current_main = authoritative_auto_promotion_head(repo)
    if candidate != current_main:
        # The same exact-candidate verifier is used by scope review and both
        # under-lock promotion checks. Automatic selection remains latest-main.
        import importlib.util
        source = repo / "tools/manual_release_scope.py"
        if source.is_symlink() or not source.is_file():
            raise ReleaseManagerError("canonical pinned release verifier unavailable")
        spec = importlib.util.spec_from_file_location("jason_pinned_release_scope", source)
        if spec is None or spec.loader is None:
            raise ReleaseManagerError("canonical pinned release verifier unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        try:
            module.verify_pinned_candidate_against_main(
                repo, baseline, candidate, current_main=current_main)
        except (module.ScopeBlocked, OSError, ValueError, AttributeError) as exc:
            raise ReleaseManagerError("pinned release lineage or newer changes unverified: "
                                      + str(exc)) from exc
        return
    # A valid candidate on main must also include the installed production
    # history; otherwise promoting it would drop production changes.
    ancestry = subprocess.run(
        ["git", "merge-base", "--is-ancestor", baseline, candidate],
        cwd=repo,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if ancestry.returncode != 0:
        raise ReleaseManagerError(
            "production release candidate does not descend from the active baseline"
        )


def live_release_mobile_approval_mode(runtime: dict[str, Any]) -> str:
    """Read only the trusted *running* container's release-approval mode.

    A policy file upgraded on disk cannot activate new risk classes while
    production is still running the older owner-only pilot. No other
    env variables or secrets are included in output.
    """
    config = (runtime.get("inspect") or {}).get("Config") or {}
    values = config.get("Env")
    if not isinstance(values, list):
        return "off"
    selected = [str(value).split("=", 1)[1] for value in values
                if isinstance(value, str)
                and value.startswith("JASON_RELEASE_MOBILE_APPROVAL_MODE=")]
    if len(selected) != 1:
        return "off"
    return selected[0] if selected[0] in {"owner_only_pilot", "owner_reviewed", "admin_approver_separated"} else "off"


def _open_breaker_recovery_policy(repo: Path, candidate_sha: str) -> dict[str, Any]:
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    try:
        raw = subprocess.check_output(
            ["git", "-C", str(repo), "show",
             candidate_sha + ":" + str(SOURCE_OPEN_BREAKER_RECOVERY_POLICY)],
            stderr=subprocess.DEVNULL, timeout=15,
        )
        policy = json.loads(raw)
    except (OSError, ValueError, TypeError, subprocess.CalledProcessError,
            subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        raise ReleaseManagerError("open-breaker recovery policy is unavailable") from exc
    if len(raw) > 32768 or not isinstance(policy, dict):
        raise ReleaseManagerError("open-breaker recovery policy is invalid")
    if (set(policy) != {"schema_version", "enabled", "profiles"}
            or policy.get("schema_version") != "1.0"
            or policy.get("enabled") is not True
            or not isinstance(policy.get("profiles"), list)
            or not 1 <= len(policy["profiles"]) <= 16):
        raise ReleaseManagerError("open-breaker recovery policy contract is invalid")
    seen: set[str] = set()
    for profile in policy["profiles"]:
        required = {"id", "change_class", "risk_profile", "max_changed_files",
                    "drift_problems", "required_changed_files", "runtime_health"}
        if not isinstance(profile, dict) or set(profile) != required:
            raise ReleaseManagerError("open-breaker recovery profile shape is invalid")
        identity = profile.get("id")
        if (not isinstance(identity, str)
                or re.fullmatch(r"[a-z][a-z0-9_]{2,63}", identity) is None
                or identity in seen):
            raise ReleaseManagerError("open-breaker recovery profile identity is invalid")
        seen.add(identity)
        if (profile.get("change_class") != "release_blocker"
                or profile.get("risk_profile") != "production_control_core"
                or type(profile.get("max_changed_files")) is not int
                or not 1 <= profile["max_changed_files"] <= 74):
            raise ReleaseManagerError("open-breaker recovery profile authority is invalid")
        problems = profile.get("drift_problems")
        files = profile.get("required_changed_files")
        if (not isinstance(problems, list) or not 1 <= len(problems) <= 8
                or not isinstance(files, list) or not 1 <= len(files) <= 16
                or len(set(files)) != len(files)):
            raise ReleaseManagerError("open-breaker recovery profile bounds are invalid")
        problem_ids: set[tuple[str, str]] = set()
        for problem in problems:
            if (not isinstance(problem, dict) or set(problem) != {"kind", "unit"}
                    or re.fullmatch(r"failed_(?:system|user)_unit", str(problem.get("kind") or "")) is None
                    or re.fullmatch(r"jason-[a-z0-9_.@-]{1,120}", str(problem.get("unit") or "")) is None):
                raise ReleaseManagerError("open-breaker recovery drift identity is invalid")
            problem_ids.add((problem["kind"], problem["unit"]))
        if len(problem_ids) != len(problems):
            raise ReleaseManagerError("open-breaker recovery drift identities must be unique")
        if any(not isinstance(value, str) or not value or value.startswith("/") or ".." in value
               for value in files):
            raise ReleaseManagerError("open-breaker recovery required file is invalid")
        runtime_health = profile.get("runtime_health")
        if not isinstance(runtime_health, dict):
            raise ReleaseManagerError("open-breaker recovery runtime health contract is invalid")
        mode = runtime_health.get("mode")
        if mode == "healthy":
            if set(runtime_health) != {"mode"}:
                raise ReleaseManagerError("healthy recovery runtime contract is invalid")
        elif mode in {
            "ticket_worker_provider_auth_degraded",
            "healthy_or_ticket_worker_provider_auth_degraded",
        }:
            expected_runtime = {
                "mode", "docker_health", "http_status", "component_status",
                "ticket_worker_status", "ticket_worker", "last_restart_reason",
            }
            if (set(runtime_health) != expected_runtime
                    or runtime_health.get("docker_health") != "unhealthy"
                    or runtime_health.get("http_status") != 503
                    or runtime_health.get("component_status") != "degraded"
                    or runtime_health.get("ticket_worker_status") != "degraded"
                    or runtime_health.get("ticket_worker") != "process_not_alive"
                    or runtime_health.get("last_restart_reason") != "restart_budget_exhausted:missing_process"):
                raise ReleaseManagerError("provider-identity recovery runtime contract is invalid")
        else:
            raise ReleaseManagerError("unsupported open-breaker recovery runtime health mode")
    return policy


def _drift_problem_identities(drift: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    problems = drift.get("problems")
    if not isinstance(problems, list) or not problems or len(problems) > 16:
        raise ReleaseManagerError("open-breaker recovery requires bounded nonempty drift")
    result: list[tuple[str, str]] = []
    for problem in problems:
        if not isinstance(problem, Mapping):
            raise ReleaseManagerError("open-breaker recovery drift entry is invalid")
        kind = str(problem.get("kind") or "")
        unit = str(problem.get("unit") or "")
        if (re.fullmatch(r"failed_(?:system|user)_unit", kind) is None
                or re.fullmatch(r"jason-[a-z0-9_.@-]{1,120}", unit) is None
                or str(problem.get("state") or "") != "failed"):
            raise ReleaseManagerError("open-breaker recovery drift is outside reviewed unit-failure scope")
        result.append((kind, unit))
    if len(set(result)) != len(result):
        raise ReleaseManagerError("open-breaker recovery drift contains duplicate identity")
    return tuple(sorted(result))


INSTALLED_ROOT_HOST_RECONCILER = Path("/usr/local/lib/jason/release_host_reconcile_worker.py")


def installed_root_reconciler_supports_open_breaker_forward_recovery() -> bool:
    """Fail closed unless the live root worker can authorize an exact forward recovery.

    This is only a pre-mutation compatibility check. It grants no authority; the
    root worker still independently verifies exact release/Owner/root-policy
    evidence. A closed breaker does not need this special forward path.
    """
    try:
        info = INSTALLED_ROOT_HOST_RECONCILER.lstat()
        if (INSTALLED_ROOT_HOST_RECONCILER.is_symlink()
                or not stat.S_ISREG(info.st_mode)
                or info.st_uid != 0
                or info.st_mode & 0o022
                or info.st_size > 1048576):
            return False
        text = INSTALLED_ROOT_HOST_RECONCILER.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    required = (
        "def _forward_recovery_release_authorized(",
        "PREVIOUS_MIGRATION_FORWARD_DESCENDANT_VERIFIED",
        "authenticated_mobile_teams_owner:relapproval-",
        "provider_identity_and_authority_recovery",
    )
    return all(marker in text for marker in required)


def legacy_root_reconciler_stage_a_candidate(repo: Path, record: Mapping[str, Any]) -> bool:
    """Permit legacy-root bootstrap only when candidate desired state equals LKG exactly.

    This does not grant release authority. It only recognizes the documented Stage A
    sequencing case where the old installed root worker has no desired-state change
    to interpret before it can install the reviewed successor. Every other recovery
    gate, exact-main binding, Owner approval, CCC, preproduction and closeout check
    remains mandatory.
    """
    try:
        candidate = exact_sha(
            str((record.get("release_candidate") or {}).get("candidate_sha") or ""),
            "candidate_sha",
        )
        rollback = exact_sha(str(record.get("rollback_sha") or ""), "rollback_sha")
        if candidate == rollback:
            return False
        blobs = []
        for revision in (candidate, rollback):
            blob = subprocess.check_output(
                [
                    "git", "-C", str(repo), "show",
                    revision + ":config/production-desired-state.json",
                ],
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
            if not blob or len(blob) > 131072:
                return False
            blobs.append(blob)
        return blobs[0] == blobs[1]
    except (
        OSError,
        ValueError,
        TypeError,
        ReleaseManagerError,
        subprocess.CalledProcessError,
        subprocess.TimeoutExpired,
    ):
        return False


def governed_open_breaker_recovery_context(
    repo: Path, state_root: Path, record: dict[str, Any], *,
    require_owner_approval: bool,
    control: Mapping[str, Any] | None = None,
    drift: Mapping[str, Any] | None = None,
    allowed_record_states: frozenset[str] = frozenset({"production_eligible"}),
    require_preproduction_evidence: bool = True,
    require_manual_scope_review: bool = True,
) -> dict[str, Any] | None:
    """Prove one source-reviewed recovery release may cross an already-open breaker.

    This is not a generic breaker bypass. The fresh root drift set must be a
    non-empty subset of one reviewed profile, with no unexpected failures; live
    production and immutable LKG must still equal
    the recorded rollback SHA; exact-main, preproduction, scope review and signed
    Teams owner authority remain mandatory. Closeout still requires clean drift.
    """
    control_doc = dict(control or _read_protected_snapshot(
        state_root, "production-control-state.json"))
    drift_doc = dict(drift or _read_protected_snapshot(
        state_root, "production-drift.json"))
    breaker = control_doc.get("circuit_breaker") or {}
    recorded_exception = record.get("one_transaction_freeze_exception") or {}
    clean_provider_probe = (
        drift_doc.get("schema_version") == "1.0"
        and drift_doc.get("status") == "pass"
        and drift_doc.get("problems") == []
        and isinstance(recorded_exception, Mapping)
        and recorded_exception.get("required_recovery_profile_id")
            == "provider_identity_and_authority_recovery"
    )
    ordinary_open_breaker = (
        isinstance(breaker, Mapping)
        and breaker.get("state") == "open"
        and breaker.get("source") == "production_drift_watchdog"
        and breaker.get("reason") == "continuous_production_drift_detected"
        and drift_doc.get("schema_version") == "1.0"
        and drift_doc.get("status") == "drift_detected"
    )
    clean_provider_breaker = (
        clean_provider_probe
        and isinstance(breaker, Mapping)
        and breaker.get("state") in {"open", "closed"}
        and (
            breaker.get("state") == "closed"
            or (
                breaker.get("source") == "production_drift_watchdog"
                and breaker.get("reason") == "continuous_production_drift_detected"
            )
        )
    )
    if not (ordinary_open_breaker or clean_provider_breaker):
        return None
    # An open-breaker forward release reaches the root host reconciler before
    # candidate host source can install a newer root worker. Refuse the release
    # before runtime/MCP mutation if the installed root boundary cannot verify
    # that exact forward-recovery contract. Once the breaker is independently
    # closed, the ordinary descendant path remains unchanged.
    if (breaker.get("state") == "open"
            and not installed_root_reconciler_supports_open_breaker_forward_recovery()
            and not legacy_root_reconciler_stage_a_candidate(repo, record)):
        return None
    try:
        observed = datetime.fromisoformat(str(drift_doc.get("observed_at") or "").replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - observed).total_seconds()
    except (ValueError, TypeError):
        return None
    if observed.tzinfo is None or not -10 <= age <= 180:
        return None
    if (record.get("state") not in allowed_record_states
            or record.get("change_class") != "release_blocker"
            or record.get("risk_profile") != "production_control_core"
            or not (record.get("development") or {}).get("required_checks_passed")):
        return None
    if require_preproduction_evidence and (
        not (record.get("preproduction") or {}).get("acceptance_passed")
        or not (record.get("preproduction") or {}).get("rollback_readiness_passed")
        or (record.get("preproduction") or {}).get("provider_mutations_disabled") is not True
    ):
        return None
    candidate = exact_sha(str((record.get("release_candidate") or {}).get("candidate_sha") or ""),
                          "candidate_sha")
    rollback = exact_sha(str(record.get("rollback_sha") or ""), "rollback_sha")
    if authoritative_auto_promotion_head(repo) != candidate:
        return None
    lkg = (control_doc.get("last_known_good") or {}).get("manifest") or {}
    if (not isinstance(lkg, Mapping) or lkg.get("complete") is not True
            or lkg.get("revision") != rollback):
        return None
    if require_manual_scope_review:
        require_current_manual_scope_review(repo, state_root, record)
    policy = _open_breaker_recovery_policy(repo, candidate)
    actual = () if clean_provider_probe else _drift_problem_identities(drift_doc)
    changed = set(str(value) for value in (record.get("changed_files") or []))
    matches: list[dict[str, Any]] = []
    for profile in policy["profiles"]:
        expected = tuple(sorted(
            (str(problem["kind"]), str(problem["unit"]))
            for problem in profile["drift_problems"]
        ))
        required_files = set(str(value) for value in profile["required_changed_files"])
        drift_matches = (
            profile.get("id") == "provider_identity_and_authority_recovery"
            if clean_provider_probe
            else bool(actual) and set(actual).issubset(set(expected))
        )
        if (drift_matches
                and required_files.issubset(changed)
                and len(changed) <= int(profile["max_changed_files"])):
            matches.append(profile)
    if len(matches) != 1:
        return None
    profile = matches[0]
    try:
        baseline = recovery_live_production_alignment(rollback, lkg, profile)
    except ReleaseManagerError:
        return None
    owner = record.get("owner_approval") or {}
    signed_source = str(owner.get("source") or "")
    verified_owner = (
        signed_source.startswith("authenticated_mobile_teams_owner:relapproval-")
        or (signed_source.startswith("authenticated_signed_mcp_owner:owner-mcp-")
            and signed_mcp_owner_one_transaction_freeze_context(state_root, record)
            is not None)
    )
    if require_owner_approval and (
        owner.get("approved") is not True
        or owner.get("candidate_sha") != candidate
        or not verified_owner
    ):
        return None
    return {
        "schema_version": "1.0",
        "profile_id": profile["id"],
        "candidate_sha": candidate,
        "rollback_sha": rollback,
        "drift_observed_at": drift_doc["observed_at"],
        "drift_problems": [
            {"kind": kind, "unit": unit} for kind, unit in actual
        ],
        "policy_sha256": "sha256:" + hashlib.sha256(
            json.dumps(policy, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
        "runtime_health_mode": baseline["runtime_health_mode"],
        "runtime_health": dict(profile["runtime_health"]),
        "provider_auth_probe_required": bool(clean_provider_probe),
        "owner_approval_required": bool(require_owner_approval),
    }


def _reviewed_mobile_release_mode(policy: Any) -> str:
    if policy.schema_version == "1.0":
        return "owner_only_pilot"
    if policy.schema_version in {"4.0", "4.1"}:
        return "admin_approver_separated"
    if policy.schema_version in {"2.0", "3.0", "3.1", "3.2"}:
        return "owner_reviewed"
    raise ReleaseManagerError("unreviewed Teams Owner release policy mode")


def signed_owner_offer_purpose(
    record: dict[str, Any], candidate_sha: str, reviewed_policy: Any,
    live_mode: str, *, ccc_root: Path,
    state_root: Path | None = None,
) -> str | None:
    """Return the single actionable Owner release purpose, or None.

    The exact Owner release decision is the only human release authorization.
    CCC remains technical evidence only and the legacy production-freeze marker
    is handled internally by the serialized transaction. No CCC-only, initial
    unfreeze-renewal, or replacement-unfreeze card is generated.
    """
    expected_mode = _reviewed_mobile_release_mode(reviewed_policy)
    if live_mode != expected_mode:
        return None
    if str(record.get("risk_profile") or "unknown") not in reviewed_policy.allowed_risk_profiles:
        return None
    owner = record.get("owner_approval") or {}
    if owner.get("approved") is not True:
        return "release_and_ccc"
    if owner.get("candidate_sha") != candidate_sha:
        return None
    return None


@contextmanager
def approval_only_production_transaction_gate(state_root: Path):
    """Serialize nonexecuting approval processing with the REAL release mutex.

    An in-flight release may temporarily have a new runtime/MCP but the old
    protected LKG. This is not evidence of a permanently inconsistent baseline.
    Deferring the entire approval-only cycle while that exclusive transaction
    lock is held avoids a spurious failed user unit and downstream root drift.

    Use the same inode as native promotion, never its written metadata or a
    timestamp as evidence of activity. All other lock errors fail closed.
    """
    path = state_root / "production-transaction.lock"
    flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(path, flags, 0o660)
    except OSError as exc:
        raise ReleaseManagerError(
            "approval-only release transaction lock cannot be opened safely"
        ) from exc
    try:
        metadata = os.fstat(fd)
        if (not stat.S_ISREG(metadata.st_mode)
                or metadata.st_uid != os.getuid()
                or metadata.st_mode & 0o002):
            raise ReleaseManagerError(
                "approval-only release transaction lock ownership or mode is unsafe"
            )
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # Still no approval, no Teams card and no production state read.
            yield False
            return
        except OSError as exc:
            raise ReleaseManagerError(
                "approval-only release transaction lock state is unavailable"
            ) from exc
        try:
            yield True
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def approval_only_while_promotion_held(repo: Path, state_root: Path) -> bool:
    """Issue nonexecuting owner Teams offers, NEVER during a release transaction.

    The same exclusive lock governs the *whole* approved-only read and any
    signed decision, so a simultaneous production promotion cannot begin after
    we first check the version but before issuing or consuming a Teams offer.
    A collision is a benign IDLE deferral, never permission to bypass drift.
    """
    if Path(state_root).resolve() != DEFAULT_STATE.resolve():
        raise ReleaseManagerError("approval-only worker requires canonical live state")
    # After retirement, the installed scoped root dispatcher consumes exact
    # reviewed component offers. Keep the required legacy timer healthy but
    # do not issue misleading whole-host approvals for mixed component SHAs.
    if _normal_owner_proof(state_root).read_retired_release_policy() is not None:
        print("RELEASE_APPROVAL_ONLY=COORDINATED_NORMAL_ROUTE", flush=True)
        return False
    if not (state_root / "auto-promotion-incident-hold").is_file():
        print("RELEASE_APPROVAL_ONLY=HOLD_NOT_ACTIVE", flush=True)
        return False
    with approval_only_production_transaction_gate(state_root) as stable:
        if not stable:
            print("RELEASE_APPROVAL_ONLY=PRODUCTION_TRANSITION_IN_PROGRESS", flush=True)
            return False
        return _approval_only_on_stable_production(repo, state_root)




def _eligible_release_record_for_sha(state_root: Path, candidate_sha: str) -> tuple[str, dict[str, Any]] | None:
    base = record_id(candidate_sha)
    candidates: list[tuple[int, str]] = [(0, base)]
    records_dir = state_root / "records"
    if records_dir.is_dir():
        prefix = base + "-retry-"
        for path in records_dir.glob(prefix + "*.json"):
            suffix = path.stem[len(prefix):]
            if suffix.isdigit() and 1 <= int(suffix) <= 999:
                candidates.append((int(suffix), path.stem))
    for _, release_id in sorted(candidates, reverse=True):
        path = record_path(state_root, release_id)
        if not path.is_file():
            continue
        record = load_record(state_root, release_id)
        if (record.get("state") == "production_eligible"
                and (record.get("release_candidate") or {}).get("candidate_sha") == candidate_sha
                and (record.get("release_manifest") or {}).get("candidate_sha") == candidate_sha):
            return release_id, record
    return None

def _approval_only_on_stable_production(repo: Path, state_root: Path) -> bool:
    """Private locked implementation; never call outside the serialized gate.

    Clean production follows the ordinary owner-review path. An open breaker may
    issue/consume a Teams card only for an exact source-reviewed recovery profile.
    This worker remains nonexecuting in both cases.
    """
    control = _read_protected_snapshot(state_root, "production-control-state.json")
    drift = _read_protected_snapshot(state_root, "production-drift.json")
    ordinary_safe = (
        (control.get("circuit_breaker") or {}).get("state") == "closed"
        and drift.get("status") == "pass"
        and drift.get("problems") == []
    )
    main_sha: str | None = None
    record: dict[str, Any] | None = None
    if ordinary_safe:
        live = live_runtime()
        live_sha = exact_sha(live["revision"], "live_production_sha")
        live_production_alignment(live_sha)
    else:
        # Do not weaken ordinary health checks. Only inspect an unhealthy runtime
        # after proving there is an exact current release that could qualify for
        # a source-reviewed recovery profile.
        main_sha = authoritative_auto_promotion_head(repo)
        selected = _eligible_release_record_for_sha(state_root, main_sha)
        if selected is None:
            print("RELEASE_APPROVAL_ONLY=SAFETY_GATE_BLOCKED", flush=True)
            return False
        release_id, record = selected
        live = live_runtime_unchecked_health()
        live_sha = exact_sha(live["revision"], "live_production_sha")
    lkg_manifest = ((control.get("last_known_good") or {}).get("manifest") or {})
    lkg = lkg_manifest.get("revision")
    if lkg != live_sha:
        raise ReleaseManagerError("approval-only production baseline does not match LKG")

    policy_path = MOBILE_APPROVAL_POLICY
    if not policy_path.is_file():
        print("RELEASE_APPROVAL_ONLY=OWNER_POLICY_UNAVAILABLE", flush=True)
        return False
    tools_root = str(repo / "tools")
    if tools_root not in sys.path:
        sys.path.insert(0, tools_root)
    from release_mobile_approval_consumer import (
        MobileReleaseEvidenceBusy, _install_repo_modules, consume_mobile_release_decisions,
    )
    _install_repo_modules(Path(repo))
    from jason_runtime.mobile_release_approval import read_mobile_release_policy
    from jason_runtime.owner_release_approval_containment import read_release_approval_containment
    containment = read_release_approval_containment(state_root)
    if containment.active:
        print("RELEASE_APPROVAL_ONLY=OWNER_APPROVAL_CONTAINMENT", flush=True)
        return False
    reviewed_policy = read_mobile_release_policy(policy_path)
    mode = live_release_mobile_approval_mode(live)
    expected_mode = _reviewed_mobile_release_mode(reviewed_policy)
    if mode != expected_mode:
        print("RELEASE_APPROVAL_ONLY=REVIEWED_MODE_NOT_ACTIVE", flush=True)
        return False

    if main_sha is None:
        main_sha = authoritative_auto_promotion_head(repo)
    if record is None:
        selected = _eligible_release_record_for_sha(state_root, main_sha)
        if selected is None:
            print("RELEASE_APPROVAL_ONLY=NO_CURRENT_ELIGIBLE_RELEASE", flush=True)
            return False
        release_id, record = selected
    if (record.get("state") != "production_eligible"
            or (record.get("release_candidate") or {}).get("candidate_sha") != main_sha
            or (record.get("release_manifest") or {}).get("candidate_sha") != main_sha
            or record.get("rollback_sha") != live_sha
            or not (record.get("preproduction") or {}).get("acceptance_passed")
            or not (record.get("preproduction") or {}).get("rollback_readiness_passed")
            or not (record.get("development") or {}).get("required_checks_passed")):
        print("RELEASE_APPROVAL_ONLY=NO_CURRENT_ELIGIBLE_RELEASE", flush=True)
        return False

    recovery_context = None
    if not ordinary_safe:
        recovery_context = governed_open_breaker_recovery_context(
            repo, state_root, record, require_owner_approval=False,
            control=control, drift=drift,
        )
        if recovery_context is None:
            print("RELEASE_APPROVAL_ONLY=SAFETY_GATE_BLOCKED", flush=True)
            return False
        if str(record.get("risk_profile") or "") not in reviewed_policy.allowed_risk_profiles:
            print("RELEASE_APPROVAL_ONLY=RECOVERY_RISK_NOT_AUTHORIZED", flush=True)
            return False

    # This consumer independently verifies original signed owner evidence,
    # release record, role/binding, policy, replay and CCC material review. It
    # records only the existing exact-SHA owner/CCC authorization; it does not
    # call deploy_production or change the incident hold/breaker.
    try:
        consume_mobile_release_decisions(
            repo=repo, state_root=state_root, approve_release=approve_release,
            record_replacement_unfreeze=record_signed_replacement_unfreeze,
            record_initial_unfreeze=record_signed_initial_unfreeze,
            record_initial_unfreeze_renewal=record_signed_initial_unfreeze_renewal,
        )
    except MobileReleaseEvidenceBusy:
        print("RELEASE_APPROVAL_ONLY=SIGNED_OWNER_EVIDENCE_BUSY", flush=True)
        return False

    # The signed decision may have updated owner/CCC evidence. Re-read the same
    # exact record under the release mutex before deciding whether another card
    # is still required.
    record = load_record(state_root, release_id)
    if recovery_context is not None:
        refreshed = governed_open_breaker_recovery_context(
            repo, state_root, record, require_owner_approval=False,
            control=control, drift=drift,
        )
        if refreshed is None or refreshed["profile_id"] != recovery_context["profile_id"]:
            print("RELEASE_APPROVAL_ONLY=RECOVERY_CONTEXT_CHANGED", flush=True)
            return False
        recovery_context = refreshed

    purpose = signed_owner_offer_purpose(
        record, main_sha, reviewed_policy, mode,
        ccc_root=Path("/var/lib/jason/ccc"), state_root=state_root,
    )
    if purpose is None:
        print("RELEASE_APPROVAL_ONLY=NO_OWNER_ACTION_REQUIRED", flush=True)
        return False

    # Recheck hold and protected source before durable offer publication.
    recheck_live = (
        live_runtime() if ordinary_safe else live_runtime_unchecked_health()
    )
    if (not (state_root / "auto-promotion-incident-hold").is_file()
            or authoritative_auto_promotion_head(repo) != main_sha
            or exact_sha(recheck_live["revision"], "live_production_sha") != live_sha):
        raise ReleaseManagerError("approval-only offer source, hold or baseline changed")
    offer_root = state_root / "mobile-release-offers"
    offer = offer_root / (release_id + ".json")
    manifest_digest = hashlib.sha256(json.dumps(
        record["release_manifest"], sort_keys=True, separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    review_only_offer = purpose == "ccc_material_review_only"
    replacement_offer = purpose == "replacement_unfreeze_only"
    renewal_offer = purpose == "initial_unfreeze_renewal_only"
    initial_freeze_binding = None
    if (ordinary_safe and not review_only_offer and not replacement_offer
            and (state_root / PRODUCTION_FREEZE_MARKER).exists()):
        if reviewed_policy.schema_version not in {"2.0", "3.0", "3.2", "4.0", "4.1"}:
            print("RELEASE_APPROVAL_ONLY=FROZEN_RELEASE_REQUIRES_REVIEWED_OWNER_MODE", flush=True)
            return False
        try:
            # The callback and host consumer reverify both independently.
            require_current_manual_scope_review(repo, state_root, record)
            initial_freeze_binding = current_initial_freeze_binding(state_root, record)
        except ReleaseManagerError:
            print("RELEASE_APPROVAL_ONLY=FROZEN_SCOPE_NOT_READY", flush=True)
            return False
    renewal_lineage = None
    if renewal_offer:
        from jason_runtime.mobile_release_approval import (
            read_expired_initial_unfreeze_predecessor,
        )
        renewal_lineage = read_expired_initial_unfreeze_predecessor(
            state_root, release_id, record,
        )
    replacement_lineage = (
        {k: v.removeprefix("sha256:") if k.endswith("_receipt_sha256") else v
         for k, v in attest_consumed_pre_mutation_unfreeze_for_replacement(
             state_root, record).items()}
        if replacement_offer else None
    )
    replacing_stale_offer = False
    if offer.exists():
        existing = json.loads(offer.read_text(encoding="utf-8"))
        if (existing.get("candidate_sha") != main_sha
                or existing.get("live_rollback_sha") != live_sha
                or existing.get("release_id") != release_id):
            raise ReleaseManagerError("existing Teams owner offer conflicts with exact release")
        if recovery_context is not None and existing.get("recovery_profile_id") != recovery_context["profile_id"]:
            raise ReleaseManagerError("existing Teams owner offer conflicts with recovery profile")
        exact_subject = (
            existing.get("manifest_sha256") == manifest_digest
            and (existing.get("review_only") is True) == review_only_offer
            and (existing.get("replacement_unfreeze_only") is True) == replacement_offer
            and (existing.get("initial_unfreeze_renewal_only") is True) == renewal_offer
            and existing.get("initial_unfreeze_renewal_lineage") == renewal_lineage
            and existing.get("replacement_lineage") == replacement_lineage
            and existing.get("initial_freeze_binding") == initial_freeze_binding
        )
        if exact_subject:
            print("RELEASE_APPROVAL_ONLY=EXISTING_OFFER_PRESERVED", flush=True)
            return False
        # The offer file is dispatch intent, not the approval ledger. A prior
        # card/decision remains durable in the approval database. Replacing this
        # non-authoritative offer is allowed only for the same exact release
        # identity/rollback/profile when its immutable manifest or review mode
        # changed. The runtime will mint a NEW approval_id for the new subject.
        replacing_stale_offer = True
    atomic_json(offer, {
        "schema_version": "1.0",
        "release_id": release_id,
        "candidate_sha": main_sha,
        "manifest_sha256": manifest_digest,
        "protected_main_sha": main_sha,
        "live_rollback_sha": live_sha,
        **({"review_only": True} if review_only_offer else {}),
        **({"replacement_unfreeze_only": True,
            "replacement_lineage": replacement_lineage} if replacement_offer else {}),
        **({"initial_unfreeze_renewal_only": True,
            "initial_unfreeze_renewal_lineage": renewal_lineage} if renewal_offer else {}),
        **({"initial_freeze_binding": initial_freeze_binding}
           if initial_freeze_binding is not None else {}),
        **({
            "recovery_profile_id": recovery_context["profile_id"],
            "recovery_policy_sha256": recovery_context["policy_sha256"],
            "recovery_drift_observed_at": recovery_context["drift_observed_at"],
        } if recovery_context is not None else {}),
        "published_at": now(),
    })
    print("RELEASE_APPROVAL_ONLY=" + (
        "STALE_OFFER_REPUBLISHED_NONEXECUTING" if replacing_stale_offer
        else ("RECOVERY_OFFER_PUBLISHED_NONEXECUTING"
              if recovery_context is not None
              else "OFFER_PUBLISHED_NONEXECUTING")
    ), flush=True)
    return True


def request_expired_owner_card_renewal(
    repo: Path, state_root: Path, *, release_id: str, candidate_sha: str,
    mobile_db: Path = Path("/var/lib/jason/openclaw/mobile-release-approvals.sqlite3"),
) -> dict[str, str]:
    """Interactive OS-owner request for a *new Teams card*, never approval.

    Requires owner account at an actual terminal. Revalidates protected main,
    root safety, live rollback baseline, risk/policy and every previous terminal
    card. Writes one new immutable private intent; no database expiry resets.
    """
    if (state_root.resolve() != DEFAULT_STATE.resolve()
            or pwd.getpwuid(os.getuid()).pw_name != "al"
            or not sys.stdin.isatty() or os.getuid() != state_root.stat().st_uid):
        raise ReleaseManagerError("a local interactive authenticated al owner session is required")
    candidate_sha = exact_sha(candidate_sha, "candidate_sha")
    if release_id != record_id(candidate_sha):
        raise ReleaseManagerError("renewal release ID and exact SHA do not match")
    if not (state_root / "auto-promotion-incident-hold").is_file():
        raise ReleaseManagerError("manual-promotion incident hold is not active")
    control = _read_protected_snapshot(state_root, "production-control-state.json")
    drift = _read_protected_snapshot(state_root, "production-drift.json")
    if ((control.get("circuit_breaker") or {}).get("state") != "closed"
            or drift.get("status") != "pass" or drift.get("problems")):
        raise ReleaseManagerError("host baseline or release breaker is not safe")
    live = live_runtime()
    live_sha = exact_sha(live["revision"], "live_sha")
    live_production_alignment(live_sha)
    if (control.get("last_known_good") or {}).get("manifest", {}).get("revision") != live_sha:
        raise ReleaseManagerError("live production is not the last-known-good revision")
    if authoritative_auto_promotion_head(repo) != candidate_sha:
        raise ReleaseManagerError("source is not the current protected main SHA")
    policy_path = MOBILE_APPROVAL_POLICY
    if not policy_path.is_file():
        raise ReleaseManagerError("the approved owner Teams policy is unavailable")
    from release_mobile_approval_consumer import _install_repo_modules
    _install_repo_modules(repo)
    from jason_runtime.mobile_release_approval import (
        CAPABILITY, RENEWAL_LIMIT, read_eligible_release, read_mobile_release_policy,
    )
    from jason_runtime.owner_release_approval_containment import read_release_approval_containment
    containment = read_release_approval_containment(state_root)
    if containment.active:
        raise ReleaseManagerError("owner Teams release approval is contained")
    policy = read_mobile_release_policy(policy_path)
    expected_mode = _reviewed_mobile_release_mode(policy)
    if live_release_mobile_approval_mode(live) != expected_mode:
        raise ReleaseManagerError("reviewed Teams approval mode does not match live runtime")
    candidate = read_eligible_release(state_root, release_id, policy)
    if candidate.candidate_sha != candidate_sha or candidate.rollback_sha != live_sha:
        raise ReleaseManagerError("release rollback or signed source has changed")
    db = Path(mobile_db)
    con = sqlite3.connect("file:" + str(db.absolute()) + "?mode=ro", uri=True, timeout=2)
    try:
        related = []
        for raw, in con.execute("SELECT payload FROM approval_requests"):
            doc = json.loads(raw)
            if (doc.get("capability") == CAPABILITY
                    and (doc.get("metadata") or {}).get("release_id") == release_id):
                related.append(doc)
        if not related or len(related) > RENEWAL_LIMIT:
            raise ReleaseManagerError("no expired request or owner renewal limit reached")
        if any(doc.get("status") != "expired" for doc in related):
            raise ReleaseManagerError("existing owner Teams request is not an expired undecided card")
        prior = max(related, key=lambda doc: doc["requested_at"])
        if (any((doc.get("metadata") or {}).get(k) != expected
                for k, expected in (
                    ("candidate_sha", candidate_sha),
                    ("rollback_sha", live_sha),
                    ("manifest_sha256", candidate.manifest_sha256),
                    ("owner_policy_sha256", policy.policy_sha256),
                ) for doc in related)):
            raise ReleaseManagerError("previous Teams request does not match exact current release")
        for doc in related:
            if con.execute("SELECT 1 FROM approval_decision_receipts WHERE approval_id=?",
                           (doc["approval_id"],)).fetchone():
                raise ReleaseManagerError("a previous signed Teams decision already exists")
    finally:
        con.close()
    instant = datetime.now(timezone.utc)
    if datetime.fromisoformat(prior["expires_at"]) >= instant:
        raise ReleaseManagerError("previous owner request is not past its expiration")
    folder = state_root / "mobile-release-renewals"
    folder.mkdir(mode=0o700, parents=False, exist_ok=True)
    if (folder.is_symlink() or stat.S_IMODE(folder.stat().st_mode) != 0o700
            or folder.stat().st_uid != os.getuid()):
        raise ReleaseManagerError("renewal intent directory is not private")
    lock_path = folder / "owner-renewal.lock"
    lockfd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lockfd, "r+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        existing = list(folder.glob(release_id + "-renew-*.json"))
        if len(existing) >= RENEWAL_LIMIT:
            raise ReleaseManagerError("maximum explicit owner renewals reached")
        for file in existing:
            data = json.loads(file.read_text(encoding="utf-8"))
            if data.get("previous_approval_id") == prior["approval_id"]:
                raise ReleaseManagerError("an owner renewal already exists for the latest expired card")
        nonce = secrets.token_hex(16)
        marker = folder / (release_id + "-renew-" + nonce + ".json")
        record = {
            "schema_version": "1.0", "release_id": release_id,
            "candidate_sha": candidate_sha, "rollback_sha": live_sha,
            "manifest_sha256": candidate.manifest_sha256,
            "owner_policy_sha256": policy.policy_sha256, "renewal_nonce": nonce,
            "previous_approval_id": prior["approval_id"],
            "requested_at": instant.isoformat(),
            "requester_identity": "person-al", "requester_os_account": "al",
        }
        # Exclusive creation: no timestamp bump, overwrite or second owner request.
        fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        dirfd = os.open(folder, os.O_DIRECTORY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
    return {
        "release_id": release_id, "candidate_sha": candidate_sha,
        "previous_approval_id": prior["approval_id"],
        "status": "fresh_card_requested_not_authorized",
        "requested_at": record["requested_at"],
    }


def promote_eligible(repo: Path, state_root: Path) -> bool:
    # Administrative retry is independent of whether unattended production
    # promotions are enabled. It uses the existing five-minute timer but never
    # mutates production, approves any release or reopens the freeze.
    retry_due_administrative_closeouts(repo, state_root)
    # Keep the required five-minute timer active, but do not allow it to
    # execute a production promotion while Owner has selected manual mode.
    # The normal explicit approve + promote path remains governed and usable.
    policy = gate.load_json(repo / "config" / "release-manager-policy.json")
    if (policy.get("schedule") or {}).get("automatic_promotion_enabled") is not True:
        return False
    # Mobile Teams owner decisions are checked independently against the
    # registered gateway signature, active Entra/Jason owner binding, exact
    # release manifest, 0600 versioned policy and durable single-use receipt.
    # Disabled by default: no policy/ledger => no mobile authorization.
    tools_root = str(repo / "tools")
    if tools_root not in sys.path:
        sys.path.insert(0, tools_root)
    from release_mobile_approval_consumer import (
        MobileReleaseEvidenceBusy, _install_repo_modules,
        consume_mobile_release_decisions,
    )
    # The host runner also operates from a lightweight systemd/unittest
    # environment without PYTHONPATH. Install ONLY modules from the pinned
    # release source before importing the shared runtime safety policy.
    _install_repo_modules(Path(repo))
    from jason_runtime.owner_release_approval_containment import read_release_approval_containment
    from jason_runtime.mobile_release_approval import read_mobile_release_policy
    release_teams_containment = read_release_approval_containment(state_root)
    # SECURITY: the default mobile approval database contains LIVE signed owner
    # decisions. Isolated/preproduction release-manager state roots MUST never
    # consume them into a different release/CCC state or test fixture.
    # Existing explicit test invocation of the consumer uses injected test DBs.
    if Path(state_root).resolve() == DEFAULT_STATE.resolve():
        try:
            consume_mobile_release_decisions(
                repo=repo, state_root=state_root, approve_release=approve_release,
            record_replacement_unfreeze=record_signed_replacement_unfreeze,
            record_initial_unfreeze=record_signed_initial_unfreeze,
            record_initial_unfreeze_renewal=record_signed_initial_unfreeze_renewal,
            )
        except MobileReleaseEvidenceBusy:
            # Only an independently typed SQLITE_BUSY/LOCKED condition permits
            # this bounded scheduled-cycle deferral. NEVER approve/deploy while
            # signed owner evidence cannot be read. Other identity, trust,
            # policy, schema and receipt failures remain hard denials.
            print("RELEASE_MANAGER_AUTO_DEFERRED=signed_owner_evidence_busy",
                  flush=True)
            return False
    consume_owner_approval_requests(repo, state_root)
    if not production_window_open():
        return False
    records = state_root / "records"
    if not records.exists():
        return False
    try:
        main_sha = authoritative_auto_promotion_head(repo)
    except ReleaseManagerError:
        # Network failure is an explicit *deferral*, not a production-service
        # outage. No approval or queued release state is changed.
        print("RELEASE_MANAGER_AUTO_DEFERRED=authoritative_main_unavailable", flush=True)
        return False
    # Cards are issued only for the exact release independently found at
    # protected GitHub main and the still-matching live rollback baseline.
    # A 5-minute signed-review offer eliminates stale historical approval spam.
    offer_root = state_root / "mobile-release-offers"
    if (Path("/var/lib/jason/authority/mobile-release-approval-policy.json").is_file()
            and offer_root.is_dir()):
        for old in offer_root.glob("release-*.json"):
            if old.stem != record_id(main_sha):
                old.unlink()
    superseded = 0
    for path in sorted(records.glob("*.json"), key=lambda item: item.stat().st_mtime):
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("state") != "production_eligible":
            continue
        candidate_sha = str((record.get("release_candidate") or {}).get("candidate_sha") or "")
        if not SHA.fullmatch(candidate_sha):
            print("RELEASE_MANAGER_AUTO_DEFERRED=invalid_candidate_identity", flush=True)
            continue
        # A prior explicit Owner approval remains valid for its exact SHA,
        # but must never be selected unattended after a newer protected
        # source becomes authoritative. Preserve its record as evidence.
        if candidate_sha != main_sha:
            superseded += 1
            continue

        # A queued release is tied to the production baseline against which it
        # passed pre-production. If production has advanced, do not repeatedly
        # attempt promotion with an obsolete rollback target. Demote it to a
        # clean revalidation state and let the normal preparation path rebuild
        # evidence against the current production baseline.
        current_sha = exact_sha(str(live_runtime()["revision"]), "current_production_sha")
        live_production_alignment(current_sha)
        recorded_rollback = exact_sha(str(record.get("rollback_sha") or ""), "rollback_sha")
        if recorded_rollback != current_sha:
            record["state"] = "development"
            record["revalidation_required"] = {
                "reason": "production_baseline_advanced",
                "previous_rollback_sha": recorded_rollback,
                "current_production_sha": current_sha,
                "detected_at": now(),
            }
            record.setdefault("history", []).append(
                {
                    "at": now(),
                    "state": "development",
                    "gate": "queued_release_baseline_stale",
                }
            )
            save_record(state_root, record)
            continue

        reviewed_policy_path = Path("/var/lib/jason/authority/mobile-release-approval-policy.json")
        owner_teams_eligible = False
        if (not release_teams_containment.active
                and reviewed_policy_path.is_file()):
            reviewed_policy = read_mobile_release_policy(reviewed_policy_path)
            live_mode = live_release_mobile_approval_mode(live_runtime())
            expected_mode = _reviewed_mobile_release_mode(reviewed_policy)
            requested_risk = str(record.get("risk_profile") or "unknown")
            purpose = signed_owner_offer_purpose(
                record, candidate_sha, reviewed_policy, live_mode,
                ccc_root=Path("/var/lib/jason/ccc"), state_root=state_root,
            )
            owner_teams_eligible = purpose is not None
            review_only = purpose == "ccc_material_review_only"
            replacement_only = purpose == "replacement_unfreeze_only"
            replacement_lineage = (
                {k: v.removeprefix("sha256:") if k.endswith("_receipt_sha256") else v
                 for k, v in attest_consumed_pre_mutation_unfreeze_for_replacement(
                     state_root, record).items()}
                if replacement_only else None
            )
            if live_mode != expected_mode:
                print("RELEASE_TEAMS_APPROVAL_UNAVAILABLE=runtime_mode_mismatch"
                      + f" expected={expected_mode} active={live_mode}", flush=True)
            elif requested_risk not in reviewed_policy.allowed_risk_profiles:
                print("RELEASE_TEAMS_APPROVAL_UNAVAILABLE=reviewed_policy_excludes_risk"
                      + f" risk={requested_risk}", flush=True)
        if owner_teams_eligible:
            offer_root.mkdir(parents=True, exist_ok=True, mode=0o700)
            offer = offer_root / (record_id(candidate_sha) + ".json")
            atomic_json(offer, {
                "schema_version": "1.0", "release_id": record_id(candidate_sha),
                "candidate_sha": candidate_sha,
                "manifest_sha256": hashlib.sha256(json.dumps(
                    record["release_manifest"], sort_keys=True, separators=(",", ":"),
                    ensure_ascii=False,
                ).encode("utf-8")).hexdigest(),
                "protected_main_sha": main_sha, "live_rollback_sha": current_sha,
                **({"review_only": True} if review_only else {}),
                **({"replacement_unfreeze_only": True,
                    "replacement_lineage": replacement_lineage}
                   if replacement_only else {}),
                "published_at": now(),
            })
        result = production_gate_result(repo, record)
        if result.get("allowed") is True:
            # Close the TOCTOU gap between scanning the queue and opening the
            # production transaction. A newer protected merge defers the
            # unattended release without redefining Owner authorization.
            try:
                if authoritative_auto_promotion_head(repo) != candidate_sha:
                    print("RELEASE_MANAGER_AUTO_DEFERRED=protected_main_advanced", flush=True)
                    return False
            except ReleaseManagerError:
                print("RELEASE_MANAGER_AUTO_DEFERRED=authoritative_main_unavailable", flush=True)
                return False
            # No rollback retention mutation until exact-source Owner and
            # production gates are verified for the current protected HEAD.
            reconcile_stopped_rollback_retention()
            try:
                deploy_production(repo, state_root, record)
            except ReleaseManagerBusy:
                return False
            except (CCCCheckerUpgradeRequired, CCCMaterialReviewRequired) as prerequisite:
                # An exact attested preflight prerequisite is a scheduled
                # WAIT, never deployment permission. ALL other CCC denials
                # remain hard failures; explicit 'promote' still raises.
                reason = (
                    "ccc_checker_upgrade_required"
                    if isinstance(prerequisite, CCCCheckerUpgradeRequired)
                    else "ccc_exact_material_owner_review_required"
                )
                print(
                    "RELEASE_MANAGER_AUTO_DEFERRED=" + reason
                    + f" candidate={candidate_sha} release_id={record['release_id']}",
                    flush=True,
                )
                return False
            return True
        reasons = [str(value) for value in result.get("reasons") or []]
        # Missing owner approval is a normal waiting state for every release
        # class, not a production health failure. Other denials still fail closed.
        owner_only_reasons = {
            'production release requires explicit owner approval',
            'protected-core release requires explicit owner approval',
            'owner approval is not bound to the exact candidate sha',
        }
        owner_only = bool(reasons) and all(
            reason.strip().casefold() in owner_only_reasons for reason in reasons
        )
        if owner_only:
            # An informational Teams message is NOT an approval card. Publish
            # the actual lane/blocker rather than implying that a protected
            # release can be approved through an ineligible channel.
            if owner_teams_eligible:
                owner_instruction = (
                    "STATUS ONLY - NOT AN APPROVAL CARD. A signed Teams approval "
                    "offer was published for the exact release. Only a separate "
                    "authenticated owner Approve click can authorize it; "
                    "delivery and a click must each be verified."
                )
            else:
                owner_instruction = (
                    "BLOCKED: no actionable Teams approval is enabled for "
                    "this exact release risk under the running mode and "
                    "reviewed policy. This notice is NOT an approval card. "
                    "Existing exact-SHA owner authorization remains required."
                )
            write_owner_notification_event(
                state_root,
                record,
                "production_owner_action_required",
                owner_action=owner_instruction,
            )
            continue
        raise ReleaseManagerError(
            "Production Eligible release failed production gate: "
            + "; ".join(reasons)
        )
    if superseded:
        print(f"RELEASE_MANAGER_AUTO_DEFERRED=superseded_candidate_count:{superseded}", flush=True)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, default=DEFAULT_REPO)
    parser.add_argument("--state-root", type=Path, default=DEFAULT_STATE)
    sub = parser.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create")
    create.add_argument("--candidate-sha", required=True)
    create.add_argument("--rollback-sha", required=True)
    create.add_argument("--change-class", default="feature")
    create.add_argument("--support-item")
    create.add_argument("--support-pr-number", type=int)
    create.add_argument("--owner-approved", action="store_true")

    prepare = sub.add_parser("prepare")
    prepare.add_argument("--candidate-sha", required=True)
    prepare.add_argument("--change-class", default="feature")
    prepare.add_argument("--support-item")
    prepare.add_argument("--support-pr-number", type=int)
    prepare.add_argument("--owner-approved", action="store_true")
    prepare.add_argument("--reissue-rolled-back", action="store_true")

    isolated = sub.add_parser("isolated-mcp-artifact")
    isolated.add_argument("--candidate-sha", required=True)
    isolated.add_argument("--builder-host", default=None,
                          help="Rootless unix socket (or configure JASON_MCP_BUILDER_DOCKER_HOST)")
    reviewed = sub.add_parser("mcp-reviewed-stage")
    reviewed.add_argument("--release-id", required=True)
    reviewed.add_argument("--builder-host",
                          help="Existing rootless Docker socket, or JASON_MCP_BUILDER_DOCKER_HOST")
    preprod = sub.add_parser("preprod")
    preprod.add_argument("--release-id", required=True)

    impact = sub.add_parser("review-impact")
    impact.add_argument("--release-id", required=True)
    impact.add_argument("--include-pr", type=int, action="append", default=[])
    impact.add_argument("--include-commit", action="append", default=[])
    impact.add_argument("--acknowledge-overlapping-pr", type=int, action="append", default=[])
    impact.add_argument("--acknowledge-dirty-worktree", action="append", default=[])
    impact.add_argument("--record", action="store_true")

    unfreeze = sub.add_parser("unfreeze-release")
    unfreeze.add_argument("--release-id", required=True)
    unfreeze.add_argument("--candidate-sha", required=True)
    unfreeze.add_argument("--explicit-unfreeze-scope-sha256")
    unfreeze.add_argument("--explicit-unfreeze-rollback-sha")

    approve = sub.add_parser("approve")
    approve.add_argument("--release-id", required=True)
    approve.add_argument("--candidate-sha", required=True)
    approve.add_argument("--source", default="explicit_owner_instruction")
    approve.add_argument("--waive-ccc-material-review", action="store_true")
    approve.add_argument("--waiver-reason", default="")

    promote = sub.add_parser("promote")
    promote.add_argument("--release-id", required=True)
    rollback_release = sub.add_parser("rollback-release")
    rollback_release.add_argument("--release-id", required=True)
    rollback_release.add_argument("--candidate-sha", required=True)
    rollback_release.add_argument("--scope-sha256", required=True)
    rollback_release.add_argument("--rollback-sha", required=True)
    rollback_release.add_argument("--reason", required=True)
    closeout_retry = sub.add_parser("retry-closeout")
    closeout_retry.add_argument("--release-id", required=True)

    recovery = sub.add_parser("recover-baseline")
    recovery.add_argument("--revision", required=True)
    recovery.add_argument("--owner-approved", action="store_true")

    # Generic exact-source backport admission; does NOT bypass main-only
    # native production create/prepare/approve/promote or create a release.
    backport = sub.add_parser("scoped-backport-admit")
    backport.add_argument("--trusted-main-sha", required=True)

    for name in ("scoped-backport-stage", "scoped-backport-promote",
                 "scoped-backport-recover"):
        typed = sub.add_parser(name)
        typed.add_argument("--trusted-main-sha", required=True)
        typed.add_argument("--release-id", required=True)
        if name != "scoped-backport-stage":
            typed.add_argument("--offer-sha256", required=True)

    # Source-only scoped catalog admission. This subcommand is read-only:
    # no release record, Owner decision, mutable state root or promotion.
    sub.add_parser("catalog-scope-admit")
    for name in ("catalog-scope-stage", "catalog-scope-promote", "catalog-scope-recover"):
        scoped = sub.add_parser(name)
        scoped.add_argument("--release-id", required=True)
        scoped.add_argument("--protected-main-sha", required=True)
        if name != "catalog-scope-stage":
            scoped.add_argument("--offer-sha256", required=True)

    sub.add_parser("promote-eligible")
    sub.add_parser("approval-only-held")
    renew = sub.add_parser("renew-expired-owner-card")
    renew.add_argument("--release-id", required=True)
    renew.add_argument("--candidate-sha", required=True)
    status = sub.add_parser("status")
    status.add_argument("--release-id")

    args = parser.parse_args()
    repo = args.repo.expanduser().resolve()
    state_root = args.state_root.expanduser().resolve()
    if args.command == "scoped-backport-admit":
        from tools.scoped_backport_release import (
            source_admission, make_offer, validate_manifest, RELEASE_MANIFEST,
            _git,
        )
        # This accepts ONLY protected-main manifest bytes and independently
        # verifies an immutable LKG-descendant backport. No state-root write.
        source = source_admission(repo, trusted_main_sha=args.trusted_main_sha)
        pinned = validate_manifest(json.loads(
            _git(repo, "show", args.trusted_main_sha + ":" + RELEASE_MANIFEST)))
        offer = make_offer(pinned, main_sha=args.trusted_main_sha)
        print(json.dumps({
            "status": "source_admitted_not_production_eligible",
            "source": source,
            "offer": offer,
            "native_release_record_created": False,
            "owner_approval_recorded": False,
            "production_mutations": False,
            "provider_writes": False,
            "root_installer_and_rollback_admission_required": True,
        }, sort_keys=True, indent=2))
        return 0
    if args.command in {
        "scoped-backport-stage", "scoped-backport-promote",
        "scoped-backport-recover",
    }:
        from tools.scoped_backport_release import (
            source_admission, make_offer, validate_manifest,
            RELEASE_MANIFEST, _git,
        )
        from tools.scoped_backport_release_request import request, submit
        source_admission(repo, trusted_main_sha=args.trusted_main_sha)
        pinned = validate_manifest(json.loads(
            _git(repo, "show", args.trusted_main_sha + ":" + RELEASE_MANIFEST)))
        offer = make_offer(pinned, main_sha=args.trusted_main_sha)
        if args.release_id != offer["release_id"]:
            raise ReleaseManagerError("scoped backport release id is not exact")
        action = "scoped_backport_" + args.command.rsplit("-", 1)[-1]
        req = request(action, offer,
                      offer_sha256=getattr(args, "offer_sha256", None))
        # This is *not* native production approval. An independently
        # installed, root-attested handler must validate each request.
        # Currently absent: fail closed instead of creating an approval.
        print(json.dumps(submit(req), sort_keys=True, indent=2))
        return 0
    if args.command == "catalog-scope-admit":
        from catalog_scoped_release_admission import attest_source_scope
        # All inputs come from immutable protected source, the published
        # isolated snapshot, native CI and live Docker readbacks. Do not
        # initialize state_root, use root authority or persist a release.
        result = attest_source_scope(
            repo, native_ci_checks=lambda sha: github_checks(
                sha, list(dict.fromkeys(required_checks(repo) +
                    ["governed-security-regressions"]))),
        )
        print(json.dumps(result, indent=2))
        return 0
    if args.command in {
        "catalog-scope-stage", "catalog-scope-promote", "catalog-scope-recover",
    }:
        from catalog_scoped_promotion_request import (
            exact_request, precheck_scoped_offer, root_worker_installed,
            submit_to_native_worker,
        )
        action = "catalog_scope_" + args.command.rsplit("-", 1)[-1]
        source_sha = exact_sha(args.protected_main_sha, "protected_main_sha")
        if args.command == "catalog-scope-stage":
            from catalog_scoped_release_admission import attest_source_scope
            evidence = attest_source_scope(
                repo, native_ci_checks=lambda sha: github_checks(
                    sha, list(dict.fromkeys(required_checks(repo) +
                        ["governed-security-regressions"]))),
            )
            if (evidence.get("protected_source", {}).get("verified_main_sha") != source_sha
                    or "release-" + evidence["protected_source"]["snapshot_source_sha"][:16]
                    != args.release_id):
                raise ReleaseManagerError("catalog stage source identity changed")
            offer_hash = None
        else:
            checked = precheck_scoped_offer(
                Path('/var/lib/jason/authority/catalog-scoped-release'),
                args.release_id, source_sha,
                for_promotion=args.command == "catalog-scope-promote",
            )
            if checked["manifest_sha256"] != args.offer_sha256:
                raise ReleaseManagerError("catalog exact offer changed")
            offer_hash = args.offer_sha256
        # Never create a production state root, alter the global freeze, or
        # grant permissions from a CLI argument. Root worker and root-pinned
        # exact one-use Owner evidence independently decide all mutations.
        root_worker_installed()
        request = exact_request(action,
            release_id=args.release_id,source_revision=source_sha,
            offer_sha256=offer_hash,
        )
        print(json.dumps(submit_to_native_worker(state_root, request), indent=2))
        return 0
    state_root.mkdir(parents=True, exist_ok=True, mode=0o700)

    if args.command == "isolated-mcp-artifact":
        host = args.builder_host or os.environ.get("JASON_MCP_BUILDER_DOCKER_HOST", "")
        print(json.dumps(prepare_isolated_mcp_artifact(
            repo, state_root, args.candidate_sha, host,
        ), sort_keys=True))
        return 0
    if args.command == "mcp-reviewed-stage":
        host = args.builder_host or os.environ.get("JASON_MCP_BUILDER_DOCKER_HOST", "")
        print(json.dumps(stage_reviewed_mcp_intent(
            repo, state_root, args.release_id, host,
        ), sort_keys=True))
        return 0
    if args.command == "create":
        record = create_record(
            repo=repo,
            state_root=state_root,
            candidate_sha=args.candidate_sha,
            rollback_sha=args.rollback_sha,
            change_class=args.change_class,
            owner_approved=args.owner_approved,
            support_item=args.support_item,
            support_pr_number=args.support_pr_number,
        )
        print(json.dumps(record, indent=2))
        return 0
    if args.command == "recover-baseline":
        print(json.dumps(recover_missing_last_known_good(state_root, args.revision, owner_approved=args.owner_approved), indent=2))
        return 0
    if args.command == "prepare":
        record = prepare_release(
            repo=repo,
            state_root=state_root,
            candidate_sha=args.candidate_sha,
            change_class=args.change_class,
            owner_approved=args.owner_approved,
            reissue_rolled_back=args.reissue_rolled_back,
            support_item=args.support_item,
            support_pr_number=args.support_pr_number,
        )
        print(json.dumps(record, indent=2))
        return 0
    if args.command == "preprod":
        record = run_preproduction(repo, state_root, load_record(state_root, args.release_id))
        print(json.dumps(record, indent=2))
        return 0
    if args.command == "review-impact":
        record = load_record(state_root, args.release_id)
        # A durable acknowledgment updates a production-eligible record.
        # Serialize it with promotion, then re-read under the same exclusive
        # transaction lock; a stale record must never overwrite a newer state.
        lock = acquire_production_transaction_lock(repo, state_root, record) if args.record else None
        try:
            if args.record:
                record = load_record(state_root, args.release_id)
            result = manual_release_scope_review(
                repo, state_root, record,
                include_prs=tuple(args.include_pr),
                include_commits=tuple(args.include_commit),
                acknowledged_prs=tuple(args.acknowledge_overlapping_pr),
                acknowledged_worktrees=tuple(args.acknowledge_dirty_worktree),
                record_review=args.record,
            )
        finally:
            if lock is not None:
                release_production_transaction_lock(lock)
        print(json.dumps(result, indent=2))
        return 0 if result["status"] == "SCOPE_REVIEWED_NOT_DEPLOYMENT_APPROVED" else 2
    if args.command == "unfreeze-release":
        receipt = owner_unfreeze_release(
            repo=repo, state_root=state_root, release_id=args.release_id,
            candidate_sha=args.candidate_sha,
            explicit_unfreeze_scope_sha256=args.explicit_unfreeze_scope_sha256,
            explicit_unfreeze_rollback_sha=args.explicit_unfreeze_rollback_sha,
        )
        print(json.dumps(receipt, indent=2))
        return 0
    if args.command == "approve":
        record = approve_release(
            repo,
            state_root,
            release_id=args.release_id,
            candidate_sha=args.candidate_sha,
            source=args.source,
            waive_ccc_material_review=args.waive_ccc_material_review,
            waiver_reason=args.waiver_reason,
        )
        print(json.dumps(record, indent=2))
        return 0
    if args.command == "promote":
        record = deploy_production(repo, state_root, load_record(state_root, args.release_id))
        print(json.dumps(record, indent=2))
        return 0
    if args.command == "rollback-release":
        result = rollback_closed_release(
            repo, state_root, release_id=args.release_id,
            candidate_sha=args.candidate_sha, scope_sha256=args.scope_sha256,
            rollback_sha=args.rollback_sha, reason=args.reason,
        )
        print(json.dumps(result, indent=2))
        return 0
    if args.command == "retry-closeout":
        record = retry_administrative_closeout(repo, state_root, args.release_id)
        print(json.dumps(record, indent=2))
        return 0 if not record["administrative_closeout"]["needs_retry"] else 2
    if args.command == "approval-only-held":
        print("RELEASE_APPROVAL_ONLY=" + (
            "PUBLISHED" if approval_only_while_promotion_held(repo, state_root)
            else "IDLE"))
        return 0
    if args.command == "renew-expired-owner-card":
        print(json.dumps(request_expired_owner_card_renewal(
            repo, state_root, release_id=args.release_id,
            candidate_sha=args.candidate_sha,
        ), indent=2))
        return 0
    if args.command == "promote-eligible":
        if not production_window_open():
            print("RELEASE_MANAGER=WINDOW_CLOSED")
            return 0
        print("RELEASE_MANAGER=" + ("PROMOTED" if promote_eligible(repo, state_root) else "IDLE"))
        return 0
    if args.command == "status":
        if args.release_id:
            print(json.dumps(load_record(state_root, args.release_id), indent=2))
        else:
            records = state_root / "records"
            payload = []
            if records.exists():
                for path in sorted(records.glob("*.json")):
                    payload.append(json.loads(path.read_text(encoding="utf-8")))
            print(json.dumps(payload, indent=2))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
