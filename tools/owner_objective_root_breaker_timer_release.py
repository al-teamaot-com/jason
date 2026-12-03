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


def exact_native_desired_pin_after(native_before: bytes,
                                   desired_before: bytes,
                                   desired_after: bytes) -> bytes:
    """Rebind exactly one pre-existing trusted desired-state SHA pin.

    Uses the established capacity_binding_image byte-substitution contract.
    No new Root policy writer or caller-provided hash/target is accepted.
    """
    need(isinstance(native_before, bytes) and 0 < len(native_before) <= 131072,
         "NATIVE_BINDING_SOURCE")
    before_hash, after_hash = digest(desired_before), digest(desired_after)
    need(before_hash != after_hash, "NATIVE_NO_UNCHANGED_POLICY")
    try:
        binding = json.loads(native_before)
        need(isinstance(binding, dict)
             and binding.get("schema_version") == "3.0"
             and binding.get("per_release_review_required") is True
             and isinstance(binding.get("file_sha256"), dict)
             and binding["file_sha256"].get("desired_state") == before_hash
             and native_before.count(before_hash.encode()) == 1,
             "NATIVE_DEPENDENT_PIN_BEFORE")
        result = native_before.replace(before_hash.encode(),
                                       after_hash.encode(), 1)
        expected = dict(binding, file_sha256=dict(
            binding["file_sha256"], desired_state=after_hash))
        need(json.loads(result) == expected,
             "NATIVE_EXACT_ONE_DESIRED_PIN_ONLY")
    except (UnicodeError, ValueError, TypeError, KeyError) as exc:
        raise PermissionError("ROOT_BREAKER_TIMER_NATIVE_BINDING_INVALID") from exc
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
    native_binding_before: bytes
    native_binding_after: bytes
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
            "native_binding_path": str(p.NATIVE_POLICY),
            "native_binding_before_sha256": digest(self.native_binding_before),
            "native_binding_after_sha256": digest(self.native_binding_after),
            "root_snapshot": self.root_snapshot,
            "protected_peer_snapshot": self.peer_snapshot,
            "permitted_effects": [
                "add-exact-two-optional-user-units-to-desired-state",
                "rebind-only-existing-native-desired-state-hash-pin",
                "install-only-exact-existing-recovery-timer-pair",
                "enable-only-existing-recovery-timer",
            ],
            "recovery_policy": "existing-lkg-three-fresh-observations-two-attempts-min-300s",
            "breakers_directly_mutated": False,
            "automatic_attempt_counters_reset": False,
            "provider_mutations_allowed": False,
            "standing_root_authority": False,
            "application_component_replacement": False,
            "rollback": "disable-only-timer-restore-two-absent-unit-paths-and-both-exact-original-root-policy-images",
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
        "One exact Root-signed release adds only two optional recovery units to the "
        "protected desired-state policy and rebinds only its existing SHA-256 pin "
        "in the separate coordinated native policy; each is byte-pinned before "
        "and after. Install only the two reviewed user unit files, then enable "
        "only the recovery timer. Source=" + plan.source_sha + ", scope=" + plan.digest + ". "
        "The existing recovery manager enforces three distinct fresh clean observations, "
        "at most two automatic attempts per breaker and at least 300 seconds between attempts.",
        "No direct breaker close, retry reset, worker overwrite, service restart, "
        "container replacement, new permission, unrelated systemd unit, or provider mutation. "
        "On failure disable only the new timer, remove only the exact original "
        "two unit files, and restore BOTH original protected policy byte-images.",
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
    need(plan.native_binding_after == exact_native_desired_pin_after(
        plan.native_binding_before, plan.desired_before, plan.desired_after),
        "REVIEWED_NATIVE_PIN_EXACT_BYTES")
    names = {INSTALLER, MANAGER, *(UNITS_ROOT + unit for unit in UNITS)}
    need(set(plan.source_sha256) == names and
         all(re.fullmatch(r"[a-f0-9]{64}", value or "") is not None
             for value in plan.source_sha256.values()), "EXACT_REVIEWED_FOUR_FILES")
    root = plan.root_snapshot
    need(isinstance(root, dict) and
         root.get("state") in ("open", "closed") and
         re.fullmatch(r"[a-f0-9]{64}", root.get("breaker_id", "")) and
         type(root.get("attempts")) is int and
         0 <= root["attempts"] <= 2 and
         (root["state"] == "open" or (
             1 <= root["attempts"] <= 2 and
             root.get("closure_reason") == "root_verified_revalidate" and
             root.get("revalidated_revision") == plan.rollback_sha)),
         "EXACT_CURRENT_ROOT_BREAKER_OR_VERIFIED_CLOSEOUT")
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
        need(lkg.get("complete") is True and
             re.fullmatch(r"[0-9a-f]{40}", lkg.get("revision", "")) and
             breaker.get("state") in ("open", "closed"),
             "EXACT_LKG_AND_ROOT_STATE")
        policy = json.loads(install.git(
            "show", lkg["revision"] + ":config/release-breaker-self-recovery-policy.json"))
        need(policy.get("enabled") is True and
             policy.get("minimum_distinct_clean_observations") == 3 and
             policy.get("maximum_authorized_attempts_per_breaker") == 2 and
             policy.get("minimum_seconds_between_attempts") >= 300,
             "EXISTING_RECOVERY_POLICY_ONLY")
        from tools import release_breaker_recovery_manager as recovery
        tracker_path = Path("/var/lib/jason/openclaw/support-repair/release-breaker-recovery-state.json")
        tracker = json.loads(install.read(tracker_path, USER_UID, 0o600, fixed_read=True))
        if breaker["state"] == "open":
            need(breaker.get("source") == "production_drift_watchdog" and
                 breaker.get("reason") == "continuous_production_drift_detected" and
                 isinstance(breaker.get("opened_at"), str),
                 "EXACT_RECOVERABLE_OPEN_BREAKER")
            identity = digest((lkg["revision"] + "|" + breaker["opened_at"] +
                               "|" + breaker["reason"] + "|" + breaker["source"]).encode())
            attempts = (tracker.get("attempts", [])
                        if tracker.get("breaker_id") == identity else [])
            closure = {"closure_reason": None, "revalidated_revision": None}
        else:
            # Installing a preventive timer after an independently verified
            # recovery is valid; it must not reopen the breaker or reset the
            # original successful attempt. The durable tracker identifies the
            # same prior breaker even though the CLOSED control omits opened_at.
            need(breaker.get("reason") == "root_verified_revalidate" and
                 breaker.get("revalidated_revision") == lkg["revision"] and
                 tracker.get("status") == "root_verified_closed" and
                 tracker.get("lkg_revision") == lkg["revision"] and
                 re.fullmatch(r"[a-f0-9]{64}", tracker.get("breaker_id", "")),
                 "INDEPENDENT_CURRENT_CLOSED_BREAKER_AND_TRACKER")
            identity = tracker["breaker_id"]
            attempts = tracker.get("attempts", [])
            need(isinstance(attempts, list) and 1 <= len(attempts) <= 2 and
                 isinstance(attempts[-1], dict) and
                 attempts[-1].get("result") == "root_verified_closed" and
                 tracker.get("last_revalidation_attempt") == attempts[-1],
                 "EXACT_SUCCESSFUL_RECOVERY_ATTEMPT_PRESERVED")
            closure = {"closure_reason": "root_verified_revalidate",
                       "revalidated_revision": lkg["revision"]}
        need(isinstance(attempts, list) and len(attempts) <= 2 and
             all(isinstance(item, dict) and
                 item.get("revision") == lkg["revision"] and
                 isinstance(item.get("requested_at"), str)
                 for item in attempts),
             "RECOVERY_ATTEMPT_HISTORY")
        if self._held:
            need(self.guard._held is True, "ROOT_NATIVE_OWN_LOCK_REQUIRED")
        else:
            need(not recovery.transaction_busy(
                Path("/var/lib/jason/openclaw/release-manager/production-transaction.lock")),
                "RECOVERY_TRANSACTION_BUSY")
        return {
            "breaker_id": identity,
            "state": breaker["state"],
            "attempts": len(attempts),
            **closure,
            "lkg_revision": lkg["revision"],
            "drift_status": "pass",
            "drift_problem_count": 0,
            "recovery_policy_sha256": digest(canonical(policy)),
            "opened_at": breaker.get("opened_at"),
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
        # The original independent Source/CI verifier binds this operation to
        # reviewed protected main history; a Git object alone is not authority.
        from tools import owner_objective_maintenance_anchor as anchor
        anchor.verify_review_source(p, self.candidate, self.reviewed)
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
        binding_before = install.read(p.NATIVE_POLICY, 0, 0o600,
                                      fixed_read=True)
        binding_after = exact_native_desired_pin_after(
            binding_before, before, after)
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
            before, after, binding_before, binding_after,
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
    """Only installed, source-pinned Root generation + original Teams claim.

    Current production has not admitted this action and deliberately lacks the
    narrow filesystem write exceptions. Both independent gates reject before
    the first write; source review or a forged handoff does not authorize one.
    """
    return dispatch_native_handoff(pins, body)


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
    required = (str(USER_UNITS), str(DESIRED_STATE.parent))
    values = data["ReadWritePaths"].split()
    return (all(values.count(path) == 1 for path in required)
            and not any(value in ("/home", "/home/al", "/", "/etc", "/etc/jason")
                        for value in values)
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


def _user_systemd(action: str, *unit_names: str) -> bytes:
    """Existing manager bus only; never a transient unit or general shell."""
    need(action in {"daemon-reload", "enable", "disable", "show"}
         and ((action == "daemon-reload" and not unit_names)
              or (action != "daemon-reload" and unit_names == (UNITS[1],))),
         "EXACT_USER_SYSTEMD_OPERATION")
    params = (("-p", "LoadState", "-p", "ActiveState", "-p", "UnitFileState",
               "-p", "FragmentPath") if action == "show"
              else ("--now",) if action in {"enable", "disable"} else ())
    return install.run(
        *install.AL, "/usr/bin/env", "-i",
        "HOME=/home/al", "PATH=/usr/bin:/bin",
        "XDG_RUNTIME_DIR=/run/user/1000",
        "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus",
        "/usr/bin/systemctl", "--user", action, *params, *unit_names, timeout=35,
    )


def _timer_status() -> dict:
    raw = _user_systemd("show", UNITS[1]).decode()
    result = {}
    for line in raw.splitlines():
        key, sep, value = line.partition("=")
        need(sep and key not in result and key in
             {"LoadState", "ActiveState", "UnitFileState", "FragmentPath"},
             "USER_TIMER_INVALID_STATE")
        result[key] = value
    need(set(result) == {"LoadState", "ActiveState", "UnitFileState", "FragmentPath"},
         "USER_TIMER_INCOMPLETE_READBACK")
    return result


def _unit_bytes(candidate: str) -> dict[str, bytes]:
    source = reviewed_source_files(candidate)
    return {unit: source[UNITS_ROOT + unit] for unit in UNITS}


def _user_units_parent():
    meta = USER_UNITS.lstat()
    need(not USER_UNITS.is_symlink() and stat.S_ISDIR(meta.st_mode) and
         meta.st_uid == USER_UID and meta.st_gid == USER_GID and
         stat.S_IMODE(meta.st_mode) == 0o700,
         "EXACT_USER_UNIT_DIRECTORY")


def _unit_read(name: str, expected: bytes) -> bool:
    need(name in UNITS, "UNREGISTERED_UNIT")
    path = USER_UNITS / name
    if not os.path.lexists(path):
        return False
    meta = path.lstat()
    need(not path.is_symlink() and stat.S_ISREG(meta.st_mode) and
         meta.st_uid == USER_UID and meta.st_gid == USER_GID and
         stat.S_IMODE(meta.st_mode) == 0o600 and meta.st_nlink == 1 and
         meta.st_size == len(expected), "EXACT_UNIT_METADATA_CHANGED")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        current = os.fstat(fd)
        need((current.st_dev, current.st_ino) == (meta.st_dev, meta.st_ino)
             and os.read(fd, len(expected) + 1) == expected, "EXACT_UNIT_BYTES_CHANGED")
    finally:
        os.close(fd)
    return True


def _create_unit(name: str, expected: bytes):
    need(name in UNITS and 0 < len(expected) <= 16384, "REVIEWED_UNIT_CONTENT")
    _user_units_parent()
    path = USER_UNITS / name
    need(not os.path.lexists(path), "REVIEWED_USER_TARGET_ALREADY_PRESENT")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        os.fchown(fd, USER_UID, USER_GID)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb", closefd=False) as dest:
            dest.write(expected)
            dest.flush()
        os.fsync(fd)
    finally:
        os.close(fd)
    install.sync(USER_UNITS)
    need(_unit_read(name, expected), "USER_UNIT_WRITE_READBACK")


def _remove_unit_if_original(name: str, expected: bytes):
    _user_units_parent()
    if _unit_read(name, expected):
        (USER_UNITS / name).unlink()
        install.sync(USER_UNITS)


def _verified_active_timer():
    row = _timer_status()
    need(row == {"LoadState": "loaded", "ActiveState": "active",
                 "UnitFileState": "enabled",
                 "FragmentPath": str(USER_UNITS / UNITS[1])},
         "TIMER_NOT_ACTIVE_AND_EXACTLY_LOADED")
    return row


def _verified_absent_timer():
    row = _timer_status()
    need(row["ActiveState"] != "active" and
         row["UnitFileState"] in ("", "not-found", "disabled") and
         row["FragmentPath"] in ("", "n/a"),
         "TIMER_REMAINS_INSTALLED_OR_ACTIVE")
    return row


class RootRecoveryTimerNativeHost(RootRecoveryTimerHost):
    """Existing Root-controlled signed transaction, never a second launcher."""

    def _source_verified(self, plan):
        raw = reviewed_source_files(plan.source_sha)
        need({name: digest(value) for name, value in raw.items()} ==
             plan.source_sha256, "SIGNED_SOURCE_FILE_HASHES_CHANGED")
        _user_manager(raw[MANAGER])
        return {name: raw[UNITS_ROOT + name] for name in UNITS}

    def exact_held_before(self, plan):
        need(self._held and self.plan == plan, "ORIGINAL_HOST_LOCK_AND_PLAN_REQUIRED")
        validate_reviewed_plan(plan)
        from tools import owner_objective_maintenance_anchor as anchor
        anchor.verify_review_source(p, self.candidate, self.reviewed)
        current = install.read(DESIRED_STATE, 0, 0o600, fixed_read=True)
        current_native = install.read(p.NATIVE_POLICY, 0, 0o600,
                                      fixed_read=True)
        need(current == plan.desired_before and
             exact_policy_after(current) == plan.desired_after and
             current_native == plan.native_binding_before and
             exact_native_desired_pin_after(current_native, current,
                                             plan.desired_after)
             == plan.native_binding_after,
             "ROOT_DESIRED_STATE_NATIVE_PIN_BEFORE_CHANGED")
        current_root = self._protected()
        current_root["root_executor_unit_sha256"] = executor_install_surface()
        need(current_root == plan.root_snapshot, "SIGNED_ROOT_BREAKER_BEFORE_CHANGED")
        need(self._protected_peers() == plan.peer_snapshot,
             "PROTECTED_CONSUMER_IDENTITY_CHANGED")
        _user_units_parent()
        source = self._source_verified(plan)
        need(all(not os.path.lexists(USER_UNITS / name) for name in UNITS),
             "EXACT_NEW_TIMER_FILES_REQUIRED")
        need(_timer_status()["ActiveState"] != "active",
             "UNREVIEWED_TIMER_ACTIVITY")
        return source

    def _immutable_intent(self, plan, reference):
        owner.reference_fields(reference)
        return {
            "schema_version": "1.0",
            "action": ACTION,
            "scope_sha256": plan.digest,
            "scope": plan.scope(),
            "original_signed_teams_claim": reference,
            "desired_before_b64": __import__("base64").b64encode(plan.desired_before).decode(),
            "desired_after_b64": __import__("base64").b64encode(plan.desired_after).decode(),
            "native_binding_before_b64":
                __import__("base64").b64encode(plan.native_binding_before).decode(),
            "native_binding_after_sha256": digest(plan.native_binding_after),
            "source_hashes": plan.source_sha256,
            "reviewed_user_unit_targets": [str(USER_UNITS / name) for name in UNITS],
        }

    def _original_intent(self, plan, reference):
        path = self._path(plan, "intent")
        actual = owner.document(install.read(path, 0, 0o400, maximum=262144))
        need(actual == self._immutable_intent(plan, reference),
             "IMMUTABLE_ORIGINAL_SIGNED_TIMER_INTENT_CHANGED")
        return actual

    def _protected_after(self, plan):
        need(self._protected_peers() == plan.peer_snapshot,
             "POST_ACTIVATION_PEER_CHANGED")
        ctl = json.loads(install.read(CONTROL, 0, 0o600, fixed_read=True))
        root = ctl.get("circuit_breaker") or {}
        last = (ctl.get("last_known_good") or {}).get("manifest") or {}
        need(last.get("revision") == plan.root_snapshot["lkg_revision"] and
             last.get("complete") is True and
             root.get("state") == plan.root_snapshot["state"],
             "ROOT_LKG_OR_SIGNED_BREAKER_STATE_CHANGED")
        drift = json.loads(install.read(DRIFT, 0, 0o600, fixed_read=True))
        need(drift.get("status") == "pass" and drift.get("problems") == [],
             "POST_TIMER_PROTECTED_DRIFT_NOT_PASS")
        if root["state"] == "closed":
            need(root.get("reason") == "root_verified_revalidate" and
                 root.get("revalidated_revision") ==
                    plan.root_snapshot["lkg_revision"],
                 "ROOT_CLOSED_WITHOUT_NATIVE_PROOF")
        return {"lkg_revision": last["revision"], "breaker_state": root["state"]}

    def _rollback_exact(self, plan, reference, source):
        """Only exact files named by the already retained signed intent."""
        need(self._held and self.plan == plan and
             self._own_reference == reference, "SIGNED_ROLLBACK_LOCK")
        self._original_intent(plan, reference)
        timer = _timer_status()
        if timer["UnitFileState"] == "enabled" or timer["ActiveState"] == "active":
            _user_systemd("disable", UNITS[1])
        for name in reversed(UNITS):
            _remove_unit_if_original(name, source[name])
        _user_systemd("daemon-reload")
        _verified_absent_timer()
        current_native = install.read(p.NATIVE_POLICY, 0, 0o600,
                                      fixed_read=True)
        if current_native == plan.native_binding_after:
            install.write_root(p.NATIVE_POLICY, plan.native_binding_after,
                               plan.native_binding_before, 0o600)
        else:
            need(current_native == plan.native_binding_before,
                 "ROOT_NATIVE_PIN_FOREIGN_EDIT_DURING_ROLLBACK")
        current = install.read(DESIRED_STATE, 0, 0o600, fixed_read=True)
        if current == plan.desired_after:
            install.write_root(DESIRED_STATE, plan.desired_after,
                               plan.desired_before, 0o600)
        else:
            need(current == plan.desired_before,
                 "ROOT_DESIRED_POLICY_FOREIGN_EDIT_DURING_ROLLBACK")
        need(install.read(DESIRED_STATE, 0, 0o600, fixed_read=True) ==
             plan.desired_before and
             install.read(p.NATIVE_POLICY, 0, 0o600, fixed_read=True) ==
             plan.native_binding_before, "RESTORED_ROOT_TWO_POLICY_IMAGES")
        self._protected_after(plan)
        self._record(plan, "rollback", {
            "status": "recovery_timer_exact_rollback_verified",
            "scope_sha256": plan.digest,
            "original_signed_teams_claim": reference,
            "restored_root_desired_sha256": digest(plan.desired_before),
            "restored_native_pin_sha256": digest(plan.native_binding_before),
            "timer_installed": False,
        })
        return "recovery_timer_exact_rollback_verified"

    def activate_signed(self, plan, reference):
        need(self._held and self.plan == plan and
             self._own_reference == reference, "SIGNED_ORIGINAL_HOST_TRANSACTION")
        source = self.exact_held_before(plan)
        self._record(plan, "intent", self._immutable_intent(plan, reference))
        try:
            # The signed intent is durable *before* either user or Root write.
            install.write_root(DESIRED_STATE, plan.desired_before,
                               plan.desired_after, 0o600)
            install.write_root(p.NATIVE_POLICY, plan.native_binding_before,
                               plan.native_binding_after, 0o600)
            for name in UNITS:
                _create_unit(name, source[name])
            _user_systemd("daemon-reload")
            _user_systemd("enable", UNITS[1])
            status = _verified_active_timer()
            need(all(_unit_read(name, source[name]) for name in UNITS),
                 "SOURCE_UNIT_BYTES_NOT_READ_BACK")
            need(install.read(DESIRED_STATE, 0, 0o600, fixed_read=True) ==
                 plan.desired_after and
                 install.read(p.NATIVE_POLICY, 0, 0o600, fixed_read=True) ==
                 plan.native_binding_after, "POST_ACTIVATION_ROOT_POLICY_PIN_CHANGED")
            after = self._protected_after(plan)
            self._record(plan, "result", {
                "status": "recovery_timer_activation_verified",
                "scope_sha256": plan.digest,
                "original_signed_teams_claim": reference,
                "timer": status,
                "root": after,
                "native_pin_sha256": digest(plan.native_binding_after),
            })
            return "recovery_timer_activation_verified"
        except BaseException:
            # A durable verified result is a commit boundary. If its
            # publication succeeded before an exception, never undo an
            # independently committed timer action or replay its claim.
            if os.path.lexists(self._path(plan, "result")):
                self.native_readback(plan, reference)
                return "recovery_timer_activation_verified"
            # Any undecidable partial effect remains in immutable intent and
            # fails closed. Never remove an unknown user unit or foreign edit.
            self._rollback_exact(plan, reference, source)
            raise

    def recover_signed(self, plan, reference):
        """Only original retained claim; never retry new effects."""
        need(self._held and self.plan == plan and
             self._own_reference == reference, "RETAINED_SIGNED_ORIGINAL_LOCK")
        self._original_intent(plan, reference)
        result_path = self._path(plan, "result")
        if os.path.lexists(result_path):
            receipt = owner.document(install.read(result_path, 0, 0o400))
            need(receipt.get("status") == "recovery_timer_activation_verified" and
                 receipt.get("scope_sha256") == plan.digest and
                 receipt.get("original_signed_teams_claim") == reference,
                 "RETAINED_RESULT_CONFLICT")
            self.native_readback(plan, reference)
            return "recovery_timer_activation_verified"
        source = self._source_verified(plan)
        return self._rollback_exact(plan, reference, source)

    def native_readback(self, plan, reference):
        need(self._held and self.plan == plan and
             self._own_reference == reference, "SIGNED_RELEASE_READBACK_LOCK")
        self._original_intent(plan, reference)
        receipt = owner.document(install.read(self._path(plan, "result"), 0, 0o400))
        need(receipt.get("status") == "recovery_timer_activation_verified" and
             receipt.get("scope_sha256") == plan.digest and
             receipt.get("original_signed_teams_claim") == reference,
             "ORIGINAL_VERIFIED_RESULT_REQUIRED")
        source = self._source_verified(plan)
        need(all(_unit_read(name, source[name]) for name in UNITS) and
             _verified_active_timer() == receipt["timer"] and
             install.read(DESIRED_STATE, 0, 0o600, fixed_read=True) ==
                plan.desired_after and
             install.read(p.NATIVE_POLICY, 0, 0o600, fixed_read=True) ==
                plan.native_binding_after and
             receipt.get("native_pin_sha256") ==
                digest(plan.native_binding_after),
             "INDEPENDENT_TIMER_AND_BOTH_POLICY_READBACK")
        self._protected_after(plan)
        return owner.native_receipt(plan, reference)


def retained_original_plan(scope):
    """Restore only original, durable before-images; no fresh source selection."""
    import base64
    need(type(scope) is dict and scope.get("action") == ACTION and
         scope.get("scope_schema_id") == SCHEMA, "RETAINED_SCOPE_ACTION")
    file = p.LEDGER / (digest(canonical(scope)) + ".intent.json")
    row = owner.document(install.read(file, 0, 0o400, maximum=262144))
    need(row.get("action") == ACTION and row.get("scope") == scope and
         row.get("scope_sha256") == digest(canonical(scope)),
         "RETAINED_SIGNED_TIMER_SCOPE")
    before = base64.b64decode(row["desired_before_b64"], validate=True)
    after = base64.b64decode(row["desired_after_b64"], validate=True)
    binding_before = base64.b64decode(
        row["native_binding_before_b64"], validate=True)
    binding_after = exact_native_desired_pin_after(
        binding_before, before, after)
    need(digest(binding_before) == scope["native_binding_before_sha256"]
         and digest(binding_after) == scope["native_binding_after_sha256"]
         == row["native_binding_after_sha256"],
         "RETAINED_NATIVE_DESIRED_PIN_BYTES")
    plan = RecoveryTimerPlan(
        scope["source_sha"], scope["reviewed_sha"], scope["rollback_sha"],
        install.read(p.OWNER_POLICY, 0, 0o444, fixed_read=True),
        install.read(p.CONFIG, 0, 0o600, fixed_read=True),
        before, after, binding_before, binding_after, scope["source_sha256"],
        scope["root_snapshot"], scope["protected_peer_snapshot"])
    validate_reviewed_plan(plan)
    need(plan.scope() == scope and row.get("source_hashes") == plan.source_sha256
         and row.get("desired_before_b64") ==
            base64.b64encode(plan.desired_before).decode()
         and row.get("desired_after_b64") ==
            base64.b64encode(plan.desired_after).decode()
         and row.get("native_binding_before_b64") ==
            base64.b64encode(plan.native_binding_before).decode()
         and row.get("native_binding_after_sha256") ==
            digest(plan.native_binding_after),
         "RETAINED_SIGNED_TIMER_IMAGES_CHANGED")
    return plan


def dispatch_native_handoff(pins, body):
    """Root-owned, exactly registered, original Teams claim is sole writer key."""
    admission(pins)
    need(type(body) is dict and
         set(body) == {"scope_sha256", "reference"} and
         re.fullmatch(r"[a-f0-9]{64}", body.get("scope_sha256", "")),
         "ORIGINAL_SIGNED_HANDOFF_REQUIRED")
    reference = owner.reference_fields(body["reference"])
    from tools import owner_objective_maintenance_anchor as anchor
    from tools import owner_objective_root_worker as worker
    from tools.pmv4_teams_objective_store import RootObjectiveStore
    from tools.scoped_backport_coordinated_host import verify_installed_policy
    cfg, store, _ = anchor.context(p, pins)
    offer = store.reviewed_offer(COMPONENT)
    need(cfg.get("production_release_contract_version") == "2.0.0" and
         offer is not None and
         offer["scope"].get("action") == ACTION and
         offer["scope"].get("scope_schema_id") == SCHEMA and
         digest(canonical(offer["scope"])) == body["scope_sha256"],
         "REGISTERED_SIGNED_TIMER_PROFILE_REQUIRED")
    scope = offer["scope"]
    host = RootRecoveryTimerNativeHost(scope["source_sha"], scope["reviewed_sha"])
    retained = os.path.lexists(p.LEDGER / (body["scope_sha256"] + ".intent.json"))
    plan = retained_original_plan(scope) if retained else host.inspect(
        rollback_sha=scope["rollback_sha"])
    host.plan = plan
    reviewed = profile(plan)
    need(plan.scope() == scope and
         reviewed.material() == offer["profile"] and
         reviewed.sha256 == offer["profile_sha256"],
         "REVIEWED_TEAMS_SCOPE_CHANGED")
    worker.TRUSTED = Path(__file__).parents[1]
    authenticator, machines = worker.gateway_verifier(cfg, pins["files_sha256"])
    verify_installed_policy()
    ports = {
        "authenticator": authenticator,
        "allowed_machine_identities": machines,
        "policy_digest": cfg["policy_digest"],
        "registered_profiles": (reviewed,),
        "allowed_components": frozenset({COMPONENT}),
        "current_owner_identity": lambda tenant, oid: worker.active_owner(
            cfg, tenant, oid, capabilities=tuple(
                p.CAPABILITIES[op] for op in cfg["operations"])),
    }
    envelope = store._read(store._plan(reference["approval_id"]) /
                           "verified-decision.json")["signed_envelope"]
    decision = SignedRecoveryTimerDecision(
        store=RootObjectiveStore(), approval_id=reference["approval_id"],
        signed_envelope=envelope, verify_ports=ports,
        clock=lambda: datetime.now(timezone.utc))
    with host.lock():
        if retained:
            original, prior = decision.retained(plan)
            need(original == reference and
                 (prior is None or prior.get("status") in
                  ("verified", "verified_rolled_back")),
                 "RETAINED_TEAM_CLAIM_CHANGED")
            host._own_reference = original
            state = host.recover_signed(plan, original)
        else:
            authorized = decision.authorize(
                plan, boundary_pins=host.boundary_pins(),
                native_preflight=lambda ref: (
                    ref == reference and bool(host.exact_held_before(plan))))
            need(authorized == reference, "ORIGINAL_OWNER_CLAIM_CHANGED")
            host._own_reference = authorized
            try:
                state = host.activate_signed(plan, authorized)
            except BaseException:
                rollback_path = host._path(plan, "rollback")
                if not os.path.lexists(rollback_path):
                    raise
                state = host.recover_signed(plan, authorized)
        if state == "recovery_timer_activation_verified":
            decision.complete(plan, native_readback=lambda ref:
                              host.native_readback(plan, ref))
            outcome = "verified"
        else:
            need(state == "recovery_timer_exact_rollback_verified",
                 "NON_TERMINAL_NATIVE_RECOVERY")
            rollback_bytes = install.read(host._path(plan, "rollback"), 0, 0o400)
            proof = digest(rollback_bytes)
            store.complete_verified_rollback(
                approval_id=reference["approval_id"], step_index=0,
                at=datetime.now(timezone.utc),
                native_proof=lambda claim: proof
                    if claim.get("claim_id") == reference["claim_id"] else None)
            outcome = "verified_rolled_back"
    need(owner.document(install.read(p.ANCHOR_HANDOFF, 0, 0o400)) == body,
         "RETAINED_ORIGINAL_ROOT_HANDOFF_CHANGED")
    p.ANCHOR_HANDOFF.unlink()
    install.sync(p.ANCHOR_HANDOFF.parent)
    return {"status": outcome, "scope_sha256": plan.digest}
