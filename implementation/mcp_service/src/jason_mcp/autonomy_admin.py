"""Legacy read-only promotion scope inspection.

Promotion requests now use the existing execute_governed_capability surface with
playbook.json.manage. Neither an arbitrary --approved-by string nor this legacy
helper may write the promotion store without the original signed Teams plan.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from autonomous_remediation.playbook_autonomy_approval import (
    PlaybookAutonomyApproval,
    SQLitePlaybookAutonomyApprovalStore,
)


class AutonomyPromotionAdminError(RuntimeError):
    pass


def _registry_entry(
    *, registry_path: Path, playbook_id: str
) -> tuple[Mapping[str, Any], str]:
    raw_bytes = registry_path.read_bytes()
    fingerprint = hashlib.sha256(raw_bytes).hexdigest()
    document = json.loads(raw_bytes.decode("utf-8"))
    playbooks = document.get("playbooks")
    if not isinstance(playbooks, list):
        raise AutonomyPromotionAdminError("PLAYBOOK_REGISTRY_INVALID")

    matches = [
        item
        for item in playbooks
        if isinstance(item, Mapping)
        and str(item.get("id") or "").strip() == playbook_id
    ]
    if len(matches) != 1:
        raise AutonomyPromotionAdminError("PLAYBOOK_REGISTRY_EXACT_MATCH_REQUIRED")
    return matches[0], fingerprint


def registered_autonomy_scope(
    *, registry_path: Path, playbook_id: str
) -> dict[str, Any]:
    entry, registry_fingerprint = _registry_entry(
        registry_path=registry_path, playbook_id=playbook_id
    )
    if str(entry.get("lifecycle") or "").strip().casefold() != "production":
        raise AutonomyPromotionAdminError("PLAYBOOK_NOT_PRODUCTION")
    if entry.get("enabled") is not True:
        raise AutonomyPromotionAdminError("PLAYBOOK_NOT_ENABLED")

    autonomy = entry.get("autonomy")
    if not isinstance(autonomy, Mapping):
        raise AutonomyPromotionAdminError("PLAYBOOK_AUTONOMY_METADATA_REQUIRED")
    if str(autonomy.get("activation") or "").strip().casefold() != "autonomous":
        raise AutonomyPromotionAdminError("PLAYBOOK_AUTONOMY_NOT_ACTIVATED")

    version = str(entry.get("version") or "").strip()
    policy_id = str(autonomy.get("policy_id") or "").strip()
    capabilities = autonomy.get("allowed_capabilities")
    if not version or not policy_id:
        raise AutonomyPromotionAdminError("PLAYBOOK_AUTONOMY_SCOPE_INCOMPLETE")
    if not isinstance(capabilities, list) or not capabilities:
        raise AutonomyPromotionAdminError("PLAYBOOK_AUTONOMY_CAPABILITIES_REQUIRED")

    normalized = tuple(str(item).strip() for item in capabilities)
    if any(
        not item or any(token in item for token in ("*", "?", "[", "]"))
        for item in normalized
    ):
        raise AutonomyPromotionAdminError("PLAYBOOK_AUTONOMY_EXACT_CAPABILITIES_REQUIRED")
    if len(set(normalized)) != len(normalized):
        raise AutonomyPromotionAdminError("PLAYBOOK_AUTONOMY_CAPABILITIES_DUPLICATE")

    return {
        "playbook_id": playbook_id,
        "playbook_version": version,
        "policy_id": policy_id,
        "allowed_capabilities": normalized,
        "registry_sha256": registry_fingerprint,
    }


def promote_registered_playbook(
    *,
    store: SQLitePlaybookAutonomyApprovalStore,
    registry_path: Path,
    playbook_id: str,
    approved_by: str,
) -> tuple[PlaybookAutonomyApproval, bool, dict[str, Any]]:
    raise AutonomyPromotionAdminError("PLAYBOOK_AUTONOMY_SIGNED_TEAMS_PLAN_REQUIRED")


def append_admin_audit(
    *,
    audit_path: Path,
    actor: str,
    record: PlaybookAutonomyApproval,
    created: bool,
    scope: Mapping[str, Any],
) -> None:
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": "playbook.autonomy.promoted" if created else "playbook.autonomy.promotion.reused",
        "approved_by": actor,
        "approval_id": record.approval_id,
        "playbook_id": record.playbook_id,
        "playbook_version": record.playbook_version,
        "policy_id": record.policy_id,
        "allowed_capabilities": list(record.allowed_capabilities),
        "registry_sha256": scope["registry_sha256"],
        "status": record.status,
    }
    with audit_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")


def _main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("playbook_id")
    parser.add_argument("--approved-by", required=True)
    parser.add_argument(
        "--store",
        default="/var/lib/jason/openclaw/playbook-autonomy.sqlite3",
    )
    parser.add_argument(
        "--registry",
        default="/app/implementation/autonomous_remediation/playbook_registry.json",
    )
    parser.add_argument(
        "--audit",
        default="/var/lib/jason/openclaw/autonomy-promotion-admin.jsonl",
    )
    parser.parse_args()
    # Do not open or initialize a store before rejecting the obsolete direct path.
    print(json.dumps({"status": "rejected",
        "error_code": "PLAYBOOK_AUTONOMY_SIGNED_TEAMS_PLAN_REQUIRED",
        "instruction": "Request playbook.json.manage through execute_governed_capability."},
        sort_keys=True))
    return 2


if __name__ == "__main__":
    raise SystemExit(_main())
