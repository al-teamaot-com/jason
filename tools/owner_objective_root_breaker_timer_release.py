"""One exact, signed native Root release for the existing breaker recovery timer pair.

No new approval transport, independent executor, or generic privileged command.
Source support is dormant unless a separately pinned Root generation explicitly
admits this action and the canonical RootObjectiveStore consumes an original,
authenticated, one-use signed Teams Owner decision.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

from tools import owner_objective_current_install_plan as p
from tools import owner_objective_current_install as install
from tools import owner_objective_authority_enrollment as owner
from tools import owner_objective_ticket_core_release as release

ACTION = "RESTORE-EXACT-ROOT-BREAKER-RECOVERY-TIMER"
SCHEMA = "root-breaker-recovery-timer-release-v1"
COMPONENT = "coordinated-release"
CONTRACT = ("release.production.native.promote", "2.0.0")
IMPLEMENTATION = "tools/owner_objective_root_breaker_timer_release.py"
INSTALLER = "tools/install_support_repair_host_worker.py"
MANAGER = "tools/release_breaker_recovery_manager.py"
UNITS_ROOT = "infrastructure/openclaw-operations/systemd/user/"
UNITS = (
    "jason-release-breaker-recovery.service",
    "jason-release-breaker-recovery.timer",
)
USER_HOME = Path("/home/al")
USER_UID = USER_GID = 1000
USER_UNITS = USER_HOME / ".config/systemd/user"
USER_MANAGER = USER_HOME / ".local/lib/jason/release_breaker_recovery_manager.py"
DESIRED_STATE = p.HOST_POLICY
CONTROL = Path("/var/lib/jason/openclaw/release-manager/production-control-state.json")
DRIFT = Path("/var/lib/jason/openclaw/release-manager/production-drift.json")
ROOT_CHANNEL = Path("/etc/jason-owner-release/normal-release-policy/deployment.json")
PAIR = frozenset(UNITS)


def need(value, code):
    if not value:
        raise PermissionError("ROOT_BREAKER_TIMER_" + code)


def digest(raw):
    return sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def optional_recovery_delta(before: bytes, after: bytes) -> bool:
    """One exact declarative allowance; no wildcard or unrelated policy changes."""
    if not 0 < len(before) < 131072 or not 0 < len(after) < 131072:
        return False
    try:
        prior, updated = json.loads(before), json.loads(after)
    except (TypeError, ValueError):
        return False
    if not isinstance(prior, dict) or not isinstance(updated, dict):
        return False
    names = prior.get("allowed_user_units")
    new_names = updated.get("allowed_user_units")
    if (not isinstance(names, list) or not isinstance(new_names, list)
            or not all(isinstance(n, str) for n in names + new_names)
            or len(set(names)) != len(names)
            or len(set(new_names)) != len(new_names)
            or PAIR & set(names)
            or set(new_names) != set(names) | PAIR):
        return False
    unchanged = set(prior) == set(updated) and all(
        prior[key] == updated[key] for key in prior if key != "allowed_user_units"
    )
    return unchanged


def exact_policy_after(before: bytes) -> bytes:
    need(len(before) <= 131072, "DESIRED_POLICY_SIZE")
    doc = json.loads(before)
    need(isinstance(doc, dict) and isinstance(doc.get("allowed_user_units"), list)
         and not PAIR & set(doc["allowed_user_units"])
         and len(doc["allowed_user_units"]) == len(set(doc["allowed_user_units"])),
         "DESIRED_PAIR_ALREADY_PRESENT_OR_INVALID")
    doc["allowed_user_units"] = sorted([*doc["allowed_user_units"], *UNITS])
    result = canonical(doc)
    need(optional_recovery_delta(before, result), "UNEXPECTED_POLICY_DELTA")
    return result


def _root_owned_plain(path: Path, *, expected_mode: int, maximum: int = 131072) -> bytes:
    meta = path.lstat()
    need(stat.S_ISREG(meta.st_mode) and not path.is_symlink()
         and meta.st_uid == 0 and meta.st_gid == 0 and meta.st_nlink == 1
         and stat.S_IMODE(meta.st_mode) == expected_mode and 0 < meta.st_size <= maximum,
         "ROOT_SOURCE_FILE_IDENTITY")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        need(os.fstat(fd).st_ino == meta.st_ino
             and os.fstat(fd).st_dev == meta.st_dev, "ROOT_SOURCE_RACE")
        return os.read(fd, maximum + 1)
    finally:
        os.close(fd)


def _user_manager(reviewed_bytes: bytes):
    meta = USER_MANAGER.lstat()
    need(not USER_MANAGER.is_symlink() and stat.S_ISREG(meta.st_mode)
         and meta.st_uid == USER_UID and meta.st_gid == USER_GID
         and stat.S_IMODE(meta.st_mode) == 0o700
         and meta.st_nlink == 1 and USER_MANAGER.read_bytes() == reviewed_bytes,
         "EXISTING_PRIVATE_MANAGER_CHANGED")


def registered_release_admission(pins):
    from tools.owner_objective_anchor_successor import admitted_action
    need({IMPLEMENTATION, INSTALLER, MANAGER,
          "tools/pmv4_host_release_guard.py"}.issubset(pins.get("files_sha256", {})),
         "EXACT_PINNED_SOURCE_CLOSURE")
    return admitted_action(pins, ACTION, SCHEMA, contract=CONTRACT,
                           component_id=COMPONENT)


def admission(pins):
    return registered_release_admission(pins)


@dataclass(frozen=True)
class RecoveryTimerPlan:
    source_sha: str
    reviewed_sha: str
    rollback_sha: str
    owner_policy: bytes
    native_config: bytes
    desired_before: bytes
    desired_after: bytes
    source_sha256: dict
    root_snapshot: dict
    peer_snapshot: dict

    def scope(self):
        return {
            "action": ACTION, "scope_schema_id": SCHEMA,
            "component_id": COMPONENT, "capability_name": CONTRACT[0],
            "capability_version": CONTRACT[1],
            "source_sha": self.source_sha, "reviewed_sha": self.reviewed_sha,
            "rollback_sha": self.rollback_sha,
            "owner_policy_sha256": digest(self.owner_policy),
            "native_config_sha256": digest(self.native_config),
            "recovery_unit_targets": [str(USER_UNITS / unit) for unit in UNITS],
            "source_sha256": self.source_sha256,
            "desired_state_path": str(DESIRED_STATE),
            "desired_state_before_sha256": digest(self.desired_before),
            "desired_state_after_sha256": digest(self.desired_after),
            "root_snapshot": self.root_snapshot,
            "protected_peer_snapshot": self.peer_snapshot,
            "permitted_effects": [
                "add-exact-two-optional-user-units-to-desired-state",
                "install-only-exact-existing-recovery-timer-pair",
                "enable-only-existing-recovery-timer",
            ],
            "recovery_policy": "existing-lkg-three-fresh-observations-two-attempts-min-300s",
            "breakers_directly_mutated": False,
            "automatic_attempt_counters_reset": False,
            "provider_mutations_allowed": False,
            "standing_root_authority": False,
            "application_component_replacement": False,
            "rollback": "disable-only-timer-restore-two-absent-unit-paths-and-original-root-desired-policy",
        }

    @property
    def digest(self):
        return digest(canonical(self.scope()))


def profile(plan):
    from tools.pmv4_teams_objective_admission import ReviewedNativeProfile
    cfg = json.loads(plan.native_config)
    args = {
        "component_id": COMPONENT, "candidate_sha": plan.source_sha,
        "rollback_sha": plan.rollback_sha, "scope_sha256": plan.digest,
        "manifest_sha256": plan.digest, "action_id": ACTION,
        "scope_schema_id": SCHEMA,
    }
    return ReviewedNativeProfile(
        COMPONENT, cfg["policy_digest"],
        "Restore exact existing Root breaker recovery timer",
        "Allow only the two exact optional user units in the protected desired-state "
        "policy; run the existing two-unit-only installer and enable only its timer. "
        "Source=" + plan.source_sha + ", scope=" + plan.digest + ". "
        "The existing recovery manager enforces three distinct fresh clean observations, "
        "at most two automatic attempts per breaker and at least 300 seconds between attempts.",
        "No direct breaker close, retry reset, worker overwrite, service restart, "
        "container replacement, new permission, unrelated systemd unit, or provider mutation. "
        "On failure disable only the new timer and restore exactly the prior desired policy.",
        ({"capability_name": CONTRACT[0], "capability_version": CONTRACT[1],
          "arguments": args},), maximum_lifetime_seconds=900,
    )


class SignedRecoveryTimerDecision(owner.SignedAuthorityEnrollmentDecision):
    _profile = staticmethod(profile)
    _contract = CONTRACT
    _admission = staticmethod(admission)
