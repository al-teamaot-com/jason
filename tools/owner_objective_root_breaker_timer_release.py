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
    # The existing protected_root_policy_migration._overlay_policy writer
    # persists sorted, indented JSON with one trailing newline. The signed
    # after-image MUST be exactly those bytes, not merely equivalent JSON.
    # Do not introduce a second Root policy writer or reinterpret an approved
    # digest after the Owner's one-use Teams decision.
    result = (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode("utf-8")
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


# Root inspection is strictly a candidate review, never authority to change
# any Root-owned state or issue a Teams approval.
PEERS = ("jason-runtime", "jason-mcp-pilot", "jason-teams-gateway",
         "jason-pmv4-ticket-core")


def reviewed_source_files(candidate: str) -> dict[str, bytes]:
    need(isinstance(candidate, str) and re.fullmatch(r"[0-9a-f]{40}", candidate),
         "CANDIDATE_SHA")
    names = (INSTALLER, MANAGER, *(UNITS_ROOT + name for name in UNITS))
    material = {}
    for name in names:
        raw = install.git("show", candidate + ":" + name)
        need(0 < len(raw) <= 300_000, "SOURCE_FILE_BOUND")
        material[name] = raw
    return material


def validate_reviewed_plan(plan: RecoveryTimerPlan) -> RecoveryTimerPlan:
    need(type(plan) is RecoveryTimerPlan and
         all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value)
             for value in (plan.source_sha, plan.reviewed_sha, plan.rollback_sha)) and
         plan.source_sha == plan.reviewed_sha and
         plan.source_sha != plan.rollback_sha, "EXACT_PROTECTED_SOURCE")
    need(optional_recovery_delta(plan.desired_before, plan.desired_after) and
         plan.desired_after == exact_policy_after(plan.desired_before),
         "REVIEWED_DESIRED_EXACT_BYTES")
    names = {INSTALLER, MANAGER, *(UNITS_ROOT + unit for unit in UNITS)}
    need(set(plan.source_sha256) == names and
         all(re.fullmatch(r"[a-f0-9]{64}", value or "") is not None
             for value in plan.source_sha256.values()), "EXACT_REVIEWED_FOUR_FILES")
    need(isinstance(plan.root_snapshot, dict) and
         plan.root_snapshot.get("state") == "open" and
         re.fullmatch(r"[a-f0-9]{64}", plan.root_snapshot.get("breaker_id", "")) and
         type(plan.root_snapshot.get("attempts")) is int and
         0 <= plan.root_snapshot["attempts"] <= 2,
         "CURRENT_OPEN_BREAKER")
    need(isinstance(plan.peer_snapshot, dict) and
         set(plan.peer_snapshot) == set(PEERS) and all(
             isinstance(row, dict) and
             re.fullmatch(r"[a-f0-9]{64}", row.get("id", "")) and
             re.fullmatch(r"sha256:[a-f0-9]{64}", row.get("image", ""))
             for row in plan.peer_snapshot.values()),
         "EXACT_PROTECTED_PEERS")
    from tools.owner_objective_authority_enrollment import owner_from
    policy = owner_from(plan.owner_policy)
    cfg = json.loads(plan.native_config)
    need(cfg.get("owner_oid") == policy.owner_oid and
         cfg.get("owner_identity_id") == policy.owner_principal and
         cfg.get("tenant_id") == policy.tenant and
         cfg.get("production_release_contract_version") == "2.0.0" and
         COMPONENT in cfg.get("operations", []),
         "EXACT_OWNER_NATIVE_REGISTRATION")
    return plan


class RootRecoveryTimerHost(release.TicketCoreReleaseHost):
    """Read-only Root review under the existing protected-native anchor."""

    def boundary_pins(self, *, execution=False):
        from tools import owner_objective_maintenance_anchor as anchor
        pins, _ = anchor.verify_anchor()
        admission(pins)
        need(not anchor.RECOVERY_ONLY, "NATIVE_GENERATION_REQUIRED")
        if execution:
            need(anchor.state_is_own_executor(p), "FIXED_ROOT_EXECUTOR_REQUIRED")
        return pins

    def _protected(self):
        ctl = json.loads(install.read(CONTROL, 0, 0o600, fixed_read=True))
        drift = json.loads(install.read(DRIFT, 0, 0o600, fixed_read=True))
        need(isinstance(ctl, dict) and isinstance(drift, dict) and
             drift.get("status") == "pass" and drift.get("problems") == [],
             "EXACT_HEALTHY_DRIFT")
        observed = datetime.fromisoformat(
            str(drift.get("observed_at", "")).replace("Z", "+00:00"))
        age = (datetime.now(timezone.utc) - observed).total_seconds()
        need(0 <= age <= 180, "FRESH_ROOT_DRIFT")
        breaker = ctl.get("circuit_breaker") or {}
        lkg = (ctl.get("last_known_good") or {}).get("manifest") or {}
        need(breaker.get("state") == "open" and
             breaker.get("source") == "production_drift_watchdog" and
             breaker.get("reason") == "continuous_production_drift_detected" and
             lkg.get("complete") is True and
             re.fullmatch(r"[0-9a-f]{40}", lkg.get("revision", "")),
             "EXACT_RECOVERABLE_BREAKER")
        policy = json.loads(install.git(
            "show", lkg["revision"] + ":config/release-breaker-self-recovery-policy.json"))
        need(policy.get("enabled") is True and
             policy.get("minimum_distinct_clean_observations") == 3 and
             policy.get("maximum_authorized_attempts_per_breaker") == 2 and
             policy.get("minimum_seconds_between_attempts") >= 300,
             "EXISTING_RECOVERY_POLICY_ONLY")
        from tools import release_breaker_recovery_manager as recovery
        identity = digest((lkg["revision"] + "|" + str(breaker.get("opened_at", "")) +
                           "|" + breaker["reason"] + "|" + breaker["source"]).encode())
        tracker_path = Path("/var/lib/jason/openclaw/support-repair/release-breaker-recovery-state.json")
        tracker = json.loads(install.read(tracker_path, USER_UID, 0o600, fixed_read=True))
        attempts = (tracker.get("attempts", [])
                    if tracker.get("breaker_id") == identity else [])
        need(isinstance(attempts, list) and len(attempts) <= 2 and
             all(isinstance(item, dict) for item in attempts),
             "RECOVERY_ATTEMPT_HISTORY")
        need(not recovery.transaction_busy(
            Path("/var/lib/jason/openclaw/release-manager/production-transaction.lock")),
            "RECOVERY_TRANSACTION_BUSY")
        return {
            "breaker_id": identity,
            "state": "open",
            "attempts": len(attempts),
            "lkg_revision": lkg["revision"],
            "drift_status": "pass",
            "drift_problem_count": 0,
            "recovery_policy_sha256": digest(canonical(policy)),
            "opened_at": breaker["opened_at"],
        }

    def _protected_peers(self):
        result = {}
        for name in PEERS:
            obj = self._container(name)
            state = obj["State"]
            need(state.get("Running") is True and
                 (state.get("Health") or {}).get("Status")
                    in (None, "healthy"), "PROTECTED_PEER_UNHEALTHY")
            result[name] = {"id": obj["Id"], "image": obj["Image"],
                            "started_at": state["StartedAt"]}
        return result

    def inspect(self, *, rollback_sha):
        self.boundary_pins()
        need(os.geteuid() == 0, "ROOT_READ_ONLY_REVIEW_REQUIRED")
        channel = json.loads(_root_owned_plain(ROOT_CHANNEL, expected_mode=0o644))
        need(channel.get("release_approval_channel") == "signed_teams_owner_only" and
             channel.get("production_freeze") is False, "SIGNED_TEAMS_RELEASE_CHANNEL")
        source = reviewed_source_files(self.candidate)
        need(source[INSTALLER].find(b"--recovery-units-only") >= 0,
             "NARROW_EXISTING_INSTALLER_REQUIRED")
        _user_manager(source[MANAGER])
        for name in UNITS:
            target = USER_UNITS / name
            need(not os.path.lexists(target), "OPTIONAL_RECOVERY_UNIT_PRESENT")
        before = install.read(DESIRED_STATE, 0, 0o600, fixed_read=True)
        after = exact_policy_after(before)
        candidate_desired = json.loads(install.git(
            "show", self.candidate + ":config/production-desired-state.json"))
        need(candidate_desired == json.loads(after), "CANDIDATE_DESIRED_POLICY_DIFFERS")
        scope = self._protected()
        # A separate exact Root unit change must be enrolled first. Do not
        # issue an Owner card for an installation the current sandbox denies.
        scope["root_executor_unit_sha256"] = executor_install_surface()
        need(rollback_sha == scope["lkg_revision"], "EXACT_LKG_ROLLBACK")
        plan = RecoveryTimerPlan(
            self.candidate, self.reviewed, rollback_sha,
            install.read(p.OWNER_POLICY, 0, 0o444, fixed_read=True),
            install.read(p.CONFIG, 0, 0o600, fixed_read=True),
            before, after,
            {name: digest(raw) for name, raw in source.items()},
            scope, self._protected_peers())
        self.plan = validate_reviewed_plan(plan)
        return self.plan


def review_activation(candidate: str, reviewed: str, rollback: str):
    host = RootRecoveryTimerHost(candidate, reviewed)
    plan = host.inspect(rollback_sha=rollback)
    identity = profile(plan)
    return {"scope": plan.scope(), "profile": identity.material(),
            "profile_sha256": identity.sha256}


def exact_before_scope(scope, *, handoff_absent=True):
    need(type(scope) is dict and
         scope.get("action") == ACTION and
         scope.get("scope_schema_id") == SCHEMA, "EXACT_REVIEWED_SCOPE")
    if os.path.lexists(p.LEDGER / (digest(canonical(scope)) + ".intent.json")):
        return False
    if handoff_absent and os.path.lexists(p.ANCHOR_HANDOFF):
        return False
    host = RootRecoveryTimerHost(scope["source_sha"], scope["reviewed_sha"])
    try:
        return host.inspect(rollback_sha=scope["rollback_sha"]).scope() == scope
    except (OSError, ValueError, TypeError, KeyError, PermissionError, subprocess.SubprocessError):
        return False


def dispatch_activation_handoff(pins, body):
    """Execution is disabled until the sandbox+user-systemd path is fully reviewed.

    No signed Teams receipt may be claimed or consumed using this incomplete
    source-only implementation. Root must reject even an otherwise valid-looking
    handoff; there is no fallback sudo, arbitrary command or direct Root edit.
    """
    raise PermissionError("ROOT_BREAKER_TIMER_SIGNED_NATIVE_EXECUTOR_NOT_ADMITTED")


EXECUTOR = "jason-owner-objective-executor.service"
EXECUTOR_UNIT = Path("/etc/systemd/system") / EXECUTOR
ROOT_BUNDLES = Path("/etc/jason-owner-release/recovery-timer-bundles")


def reviewed_executor_user_unit_write_scope(readback: str) -> bool:
    """Read-only expected systemd properties, not a grant or a policy writer.

    Root's current unit intentionally lacks this access. The signed transaction
    MUST reject before claiming a Teams decision until a separately governed
    exact unit-file change provides the narrow user-unit directory exception.
    Never switch to a privileged interactive shell or an external transient
    service in order to escape the existing systemd mount namespace.
    """
    if not isinstance(readback, str) or len(readback) > 6000:
        return False
    data = {}
    for line in readback.splitlines():
        if "=" not in line:
            return False
        key, value = line.split("=", 1)
        if key in data or key not in ("ReadWritePaths", "ProtectHome", "ProtectSystem",
                                      "NoNewPrivileges", "User"):
            return False
        data[key] = value
    need_keys = ("ReadWritePaths", "ProtectHome", "ProtectSystem",
                 "NoNewPrivileges", "User")
    if set(data) != set(need_keys):
        return False
    path = str(USER_UNITS)
    values = data["ReadWritePaths"].split()
    return (path in values and values.count(path) == 1
            and not any(value in ("/home", "/home/al", "/") for value in values)
            and data["ProtectHome"] in ("read-only", "yes")
            and data["ProtectSystem"] == "strict"
            and data["NoNewPrivileges"] == "yes"
            and data["User"] == "root")


def executor_install_surface():
    """Actual installed service unit properties, never caller-supplied flags."""
    raw = install.run(
        "/usr/bin/systemctl", "show", EXECUTOR,
        "-p", "ReadWritePaths", "-p", "ProtectHome",
        "-p", "ProtectSystem", "-p", "NoNewPrivileges",
        "-p", "User", timeout=15).decode()
    need(reviewed_executor_user_unit_write_scope(raw),
         "OWNER_ROOT_SANDBOX_USER_UNIT_WRITE_NOT_APPROVED")
    return digest(_root_owned_plain(EXECUTOR_UNIT, expected_mode=0o644, maximum=16384))
