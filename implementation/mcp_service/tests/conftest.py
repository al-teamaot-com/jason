"""Explicit installation states for the MCP compatibility suites."""
import pytest


@pytest.fixture
def legacy_owner_installation(monkeypatch, tmp_path):
    """Neither the coordinated profile nor its activation exists in legacy mode.

    Isolate only these file locations. Keep the actual policy reader, identity
    checks and every approval decision intact.
    """
    from jason_mcp import owner_policy
    absent = tmp_path / "not-installed"
    monkeypatch.setattr(owner_policy, "POLICY_PATH", absent / owner_policy.POLICY_PATH.name)
    monkeypatch.setattr(owner_policy, "CURRENT_ACTIVATION", absent / owner_policy.CURRENT_ACTIVATION.name)
