from __future__ import annotations

import json
from pathlib import Path

import pytest

from autonomous_remediation.playbook_autonomy_approval import (
    SQLitePlaybookAutonomyApprovalStore,
)
from jason_mcp.autonomy_admin import (
    AutonomyPromotionAdminError,
    promote_registered_playbook,
    registered_autonomy_scope,
)


def _registry(path: Path, *, activation: str = "autonomous") -> Path:
    path.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "playbooks": [
                    {
                        "id": "dns_agent_diagnostic",
                        "version": "1.0.0",
                        "lifecycle": "production",
                        "enabled": True,
                        "autonomy": {
                            "activation": activation,
                            "policy_id": "playbook-autonomy:dns_agent_diagnostic",
                            "allowed_capabilities": [
                                "automation.component.execute",
                                "service.ticket.note.create",
                                "service.ticket.update",
                            ],
                        },
                    }
                ],
            }
        )
    )
    return path


def test_registered_scope_requires_source_autonomous_activation(tmp_path: Path):
    path = _registry(tmp_path / "registry.json", activation="shadow")
    with pytest.raises(
        AutonomyPromotionAdminError, match="PLAYBOOK_AUTONOMY_NOT_ACTIVATED"
    ):
        registered_autonomy_scope(
            registry_path=path,
            playbook_id="dns_agent_diagnostic",
        )


@pytest.mark.parametrize("actor", ["person-al", "person-other", ""])
def test_legacy_caller_identity_cannot_replace_signed_plan(monkeypatch, tmp_path: Path, actor):
    monkeypatch.setenv("JASON_DATTO_COMPONENT_APPROVAL_OWNER_IDENTITIES", "person-al")
    path = _registry(tmp_path / "registry.json")
    store = SQLitePlaybookAutonomyApprovalStore(tmp_path / "promotion.sqlite3")
    try:
        with pytest.raises(AutonomyPromotionAdminError, match="PLAYBOOK_AUTONOMY_SIGNED_TEAMS_PLAN_REQUIRED"):
            promote_registered_playbook(store=store, registry_path=path,
                playbook_id="dns_agent_diagnostic", approved_by=actor)
        assert not store.list_all()
    finally:
        store.close()


def test_legacy_cli_rejects_before_creating_any_file(tmp_path, monkeypatch, capsys):
    import sys
    from jason_mcp import autonomy_admin
    store = tmp_path / "absent" / "promotion.sqlite3"
    audit = tmp_path / "absent" / "audit.jsonl"
    monkeypatch.setattr(sys, "argv", ["autonomy-admin", "activity", "--approved-by", "person-al",
        "--store", str(store), "--audit", str(audit), "--registry", str(tmp_path / "missing.json")])
    assert autonomy_admin._main() == 2
    assert json.loads(capsys.readouterr().out)["error_code"] == "PLAYBOOK_AUTONOMY_SIGNED_TEAMS_PLAN_REQUIRED"
    assert not store.parent.exists() and not audit.exists()
