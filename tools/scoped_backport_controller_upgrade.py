"""Build exact maintenance for the installed coordinated controller and its fixed dependencies.

The production caller must supply the existing trusted release transaction,
protected-main inputs, and independently verified one-use Owner approval.
There is no CLI or production entry point in this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from typing import Callable

from tools.scoped_backport_coordinated_host import INSTALLED, NATIVE, POLICY, REUSABLE_POLICY_FIELDS
from tools.scoped_backport_release import deny, digest, require_sha

ACTION = "upgrade_coordinated_controller_only"
HELPER_ACTION = "upgrade_coordinated_deploy_helper_only"
DEPENDENCY_CLOSURE = "coordinated-controller-dependency-closure-v1"
# This is an executable maintenance boundary, not a release-selected path list.
# Dependencies precede consumers; installed pin policy is always published last.
DEPENDENCY_SOURCES = {
    "release_selection": "implementation/kernel/native_release_selection.py",
    "source_admission": "tools/manual_release_scope.py",
}
CLOSURE_SOURCES = {
    **DEPENDENCY_SOURCES,
    "coordinator": "tools/scoped_backport_coordinated.py",
    "host": "tools/scoped_backport_coordinated_host.py",
}
NATIVE_ROOT = INSTALLED.parents[1]


@dataclass(frozen=True)
class RootFile:
    path: Path
    mode: int
    before: bytes | None
    after: bytes


@dataclass(frozen=True)
class Upgrade:
    candidate_sha: str
    rollback_sha: str
    files: tuple[RootFile, ...]
    closure_schema: str | None = None

    def scope(self) -> dict:
        return {
            "action": HELPER_ACTION if self.files[0].path == NATIVE else ACTION,
            **({"closure_schema": self.closure_schema} if self.closure_schema is not None else {}),
            "candidate_sha": self.candidate_sha,
            "rollback_sha": self.rollback_sha,
            "files": [
                {
                    "path": str(file.path), "mode": format(file.mode, "04o"),
                    "before_sha256": sha256(file.before).hexdigest() if file.before is not None else None,
                    "after_sha256": sha256(file.after).hexdigest(),
                }
                for file in self.files
            ],
        }

    @property
    def scope_sha256(self) -> str:
        return digest(self.scope())


def plan_upgrade(
    candidate_sha: str,
    rollback_sha: str,
    installed_controller: bytes,
    rollback_controller: bytes,
    candidate_controller: bytes,
    installed_policy: bytes,
    *, helper: bool = False,
) -> Upgrade:
    """Bind the replacement and exact rollback bytes without repinning readers."""
    require_sha(candidate_sha, "CONTROLLER_UPGRADE_CANDIDATE")
    require_sha(rollback_sha, "CONTROLLER_UPGRADE_ROLLBACK")
    if candidate_sha == rollback_sha or installed_controller != rollback_controller:
        deny("CONTROLLER_UPGRADE_ROLLBACK_MISMATCH")
    policy = json.loads(installed_policy)
    if (not isinstance(policy, dict) or set(policy) != REUSABLE_POLICY_FIELDS
            or policy["schema_version"] != "3.0"
            or policy["per_release_review_required"] is not True
            or not isinstance(policy["file_sha256"], dict)):
        deny("CONTROLLER_UPGRADE_POLICY_INVALID")

    key, path = ("native_deploy", NATIVE) if helper else ("host", INSTALLED)
    before_pin = sha256(installed_controller).hexdigest()
    after_pin = sha256(candidate_controller).hexdigest()
    if (policy["file_sha256"].get(key) != before_pin
            or installed_policy.count(before_pin.encode()) != 1
            or before_pin == after_pin):
        deny("CONTROLLER_UPGRADE_HOST_PIN_MISMATCH")
    proposed = installed_policy.replace(before_pin.encode(), after_pin.encode(), 1)
    expected = dict(policy, file_sha256={**policy["file_sha256"], key: after_pin})
    if json.loads(proposed) != expected:
        deny("CONTROLLER_UPGRADE_POLICY_DELTA")
    return Upgrade(candidate_sha, rollback_sha, (
        RootFile(path, 0o444, installed_controller, candidate_controller),
        RootFile(POLICY, 0o600, installed_policy, proposed),
    ))


def plan_dependency_upgrade(candidate_sha: str, rollback_sha: str,
                            installed: dict[str, bytes | None],
                            rollback: dict[str, bytes], candidate: dict[str, bytes],
                            installed_policy: bytes) -> Upgrade:
    """Maintain only this fixed reviewed native dependency closure.

    Existing files must match the named rollback source. New helper files have
    explicit absent before-images; rollback removes only their exact new bytes.
    Other installed readers, policy settings and source provenance are retained.
    """
    require_sha(candidate_sha, "CONTROLLER_UPGRADE_CANDIDATE")
    require_sha(rollback_sha, "CONTROLLER_UPGRADE_ROLLBACK")
    if (candidate_sha == rollback_sha or set(installed) != set(CLOSURE_SOURCES)
            or set(candidate) != set(CLOSURE_SOURCES)
            or set(rollback) != {key for key, raw in installed.items() if raw is not None}):
        deny("CONTROLLER_UPGRADE_FIXED_CLOSURE")
    policy = json.loads(installed_policy)
    if (not isinstance(policy, dict) or set(policy) != REUSABLE_POLICY_FIELDS
            or policy["schema_version"] != "3.0"
            or policy["per_release_review_required"] is not True
            or not isinstance(policy["file_sha256"], dict)):
        deny("CONTROLLER_UPGRADE_POLICY_INVALID")
    pins = dict(policy["file_sha256"])
    files = []
    for key, source in CLOSURE_SOURCES.items():
        before, after = installed[key], candidate[key]
        if not isinstance(after, bytes) or not 0 < len(after) <= 1_000_000:
            deny("CONTROLLER_UPGRADE_SOURCE_BYTES")
        if before is None:
            if key not in DEPENDENCY_SOURCES or key in pins:
                deny("CONTROLLER_UPGRADE_ABSENT_DEPENDENCY")
        elif (not isinstance(before, bytes) or rollback[key] != before
              or pins.get(key) != sha256(before).hexdigest()):
            deny("CONTROLLER_UPGRADE_ROLLBACK_MISMATCH")
        pins[key] = sha256(after).hexdigest()
        files.append(RootFile(NATIVE_ROOT / source, 0o444, before, after))
    if all(file.before == file.after for file in files):
        deny("CONTROLLER_UPGRADE_NO_CHANGE")
    proposed = (json.dumps(dict(policy, file_sha256=pins), sort_keys=True, indent=2) + "\n").encode()
    files.append(RootFile(POLICY, 0o600, installed_policy, proposed))
    return Upgrade(candidate_sha, rollback_sha, tuple(files), DEPENDENCY_CLOSURE)


def apply_under_held_transaction(
    upgrade: Upgrade,
    *,
    revalidate: Callable[[], Upgrade],
    consume_and_record_rollback: Callable[[Upgrade], None],
    replace: Callable[[Path, bytes | None, bytes, int], None],
    restore: Callable[[list[tuple[Path, bytes | None, bytes, int]]], None],
    verify: Callable[[Upgrade, bool], None],
) -> None:
    """Use the host's one-use claim and durable rollback before the first write.

    The caller owns the shared transaction lock, listener quiescence, protected
    source/CI checks and verification of the exact signed Owner decision.
    """
    if revalidate() != upgrade:
        deny("CONTROLLER_UPGRADE_SCOPE_CHANGED")
    consume_and_record_rollback(upgrade)

    attempted = []
    try:
        for file in upgrade.files:
            if file.before == file.after:
                continue
            change = (file.path, file.before, file.after, file.mode)
            attempted.append(change)
            replace(*change)
        verify(upgrade, False)
    except BaseException:
        restore(attempted)
        verify(upgrade, True)
        raise
