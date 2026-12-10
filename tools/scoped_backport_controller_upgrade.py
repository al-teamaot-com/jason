"""Build and rehearse a two-file upgrade for the installed coordinated controller.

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

from tools.scoped_backport_coordinated_host import INSTALLED, POLICY, REUSABLE_POLICY_FIELDS
from tools.scoped_backport_release import deny, digest, require_hash, require_sha

ACTION = "upgrade_coordinated_controller_only"

# Exact reviewed code artifacts, not provider/account/business settings. This
# finite extension cannot authorize a different controller by editing a source
# declaration. A later controller delta requires its own reviewed trust pins.
IT_GLUE_ACTIVATION_CASE = "it-glue-governed-write-v5"
IT_GLUE_ACTIVATION_SOURCE = "config/integrations/it-glue-governed-write-activation.json"
IT_GLUE_ACTIVATION_SHA256 = "bfff2da612a49ed3de7782a2d86811161d0337aeb5b9a7f41e31b3895a382736"
IT_GLUE_CONTROLLER_BEFORE_SHA256 = "923ac4e69685c3778a6b2e12a89b600eaa5b7e83bdf67afefe407672ac9f0517"
IT_GLUE_CONTROLLER_AFTER_SHA256 = "d1da4d60eb3451c9581865155c3b8517da83f99802611f84ccfe4ffe3e0f630b"
IT_GLUE_CONTROLLER_FINANCE_BEFORE_SHA256 = "b9e0fe1eab444c3daf4b08661f62b595b9b534d127150c353743ccde8f79b5a1"
IT_GLUE_CONTROLLER_FINANCE_AFTER_SHA256 = "99e051e304a254e57ed12590963d1b276514facf4dc9d489a38a54055f0ef5da"
# Each pair adds exactly the same IT Glue behavior. The second preserves an
# already separately admitted finance controller; this scope cannot install
# that finance change or remove it. Never admit the cross-product of the pins.
IT_GLUE_CONTROLLER_TRANSITIONS = frozenset({
    (IT_GLUE_CONTROLLER_BEFORE_SHA256, IT_GLUE_CONTROLLER_AFTER_SHA256),
    (IT_GLUE_CONTROLLER_FINANCE_BEFORE_SHA256, IT_GLUE_CONTROLLER_FINANCE_AFTER_SHA256),
})


def activation_extension(scope: dict) -> bool:
    """Validate the finite, explicitly disclosed extension; retain old scopes.

    The native adapter derives this case from immutable Git evidence. Its exact
    case and descriptor hash enter the signed scope, so an existing repair
    decision cannot be reinterpreted as an activation-policy decision.
    """
    files = scope.get("files")
    has_case = "maintenance_case" in scope or "activation_descriptor_sha256" in scope
    known_after = (isinstance(files, list) and any(isinstance(row, dict)
        and row.get("path") == str(INSTALLED)
        and any(row.get("after_sha256") == after for _, after in IT_GLUE_CONTROLLER_TRANSITIONS)
        for row in files))
    if not has_case:
        if known_after:
            deny("CONTROLLER_ACTIVATION_DISCLOSURE_REQUIRED")
        return False
    if (set(scope) != {"action", "candidate_sha", "rollback_sha", "files", "installer_sha",
            "reviewed_sha", "prior_release_id", "release_policy_sha256", "maintenance_case",
            "activation_descriptor_sha256"}
            or scope.get("action") != ACTION
            or scope.get("maintenance_case") != IT_GLUE_ACTIVATION_CASE
            or scope.get("activation_descriptor_sha256") != IT_GLUE_ACTIVATION_SHA256
            or not isinstance(files, list) or len(files) != 2
            or any(not isinstance(row, dict) or set(row) != {
                "path", "mode", "before_sha256", "after_sha256"} for row in files)
            or files[0].get("path") != str(INSTALLED) or files[0].get("mode") != "0444"
            or not isinstance(files[0]["before_sha256"], str)
            or not isinstance(files[0]["after_sha256"], str)
            or (files[0]["before_sha256"], files[0]["after_sha256"])
                not in IT_GLUE_CONTROLLER_TRANSITIONS
            or files[1].get("path") != str(POLICY) or files[1].get("mode") != "0600"):
        deny("CONTROLLER_ACTIVATION_SCOPE_DENIED")
    # The native plan independently proves this policy changes its host pin
    # only. Both complete policy images remain bound to the original decision.
    for key in ("before_sha256", "after_sha256"):
        require_hash(files[1][key], "CONTROLLER_ACTIVATION_POLICY_IMAGE")
    if files[1]["before_sha256"] == files[1]["after_sha256"]:
        deny("CONTROLLER_ACTIVATION_POLICY_PIN_UNCHANGED")
    return True


@dataclass(frozen=True)
class RootFile:
    path: Path
    mode: int
    before: bytes
    after: bytes


@dataclass(frozen=True)
class Upgrade:
    candidate_sha: str
    rollback_sha: str
    files: tuple[RootFile, RootFile]

    def scope(self) -> dict:
        return {
            "action": ACTION,
            "candidate_sha": self.candidate_sha,
            "rollback_sha": self.rollback_sha,
            "files": [
                {
                    "path": str(file.path), "mode": format(file.mode, "04o"),
                    "before_sha256": sha256(file.before).hexdigest(),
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

    before_pin = sha256(installed_controller).hexdigest()
    after_pin = sha256(candidate_controller).hexdigest()
    if (policy["file_sha256"].get("host") != before_pin
            or installed_policy.count(before_pin.encode()) != 1
            or before_pin == after_pin):
        deny("CONTROLLER_UPGRADE_HOST_PIN_MISMATCH")
    proposed = installed_policy.replace(before_pin.encode(), after_pin.encode(), 1)
    expected = dict(policy, file_sha256={**policy["file_sha256"], "host": after_pin})
    if json.loads(proposed) != expected:
        deny("CONTROLLER_UPGRADE_POLICY_DELTA")
    return Upgrade(candidate_sha, rollback_sha, (
        RootFile(INSTALLED, 0o444, installed_controller, candidate_controller),
        RootFile(POLICY, 0o600, installed_policy, proposed),
    ))


def apply_under_held_transaction(
    upgrade: Upgrade,
    *,
    revalidate: Callable[[], Upgrade],
    consume_and_record_rollback: Callable[[Upgrade], None],
    replace: Callable[[Path, bytes, bytes, int], None],
    restore: Callable[[list[tuple[Path, bytes, bytes, int]]], None],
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
            change = (file.path, file.before, file.after, file.mode)
            attempted.append(change)
            replace(*change)
        verify(upgrade, False)
    except BaseException:
        restore(attempted)
        verify(upgrade, True)
        raise
