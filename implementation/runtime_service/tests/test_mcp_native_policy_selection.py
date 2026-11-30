"""MCP selects canonical native approval only from independent Root registration.

No callback worker, extra grant, network call, owner impersonation, or policy edit.
"""
from pathlib import Path

import pytest

from jason_runtime.universal_approval_pilot import DEFAULT_POLICY, settings_defaults


ENV = {"JASON_MCP_RESOURCE_URL": "https://mcp.example.invalid/mcp",
       "JASON_SOURCE_REVISION": "a" * 40}
DIGEST = "b" * 64


def registration(**changes):
    row = dict(schema_version="2.0", ready=True,
               requester_identity_id="jason-autonomy-worker",
               policy_digest=DIGEST,
               contracts=[["release.production.native.promote", "1.0.0"]])
    row.update(changes)
    return row


@pytest.fixture
def policy(tmp_path, monkeypatch):
    path = tmp_path / "universal-approval-policy.json"
    path.write_text("{}")
    path.chmod(0o600)
    from jason_runtime import universal_teams_approval
    class FakePolicy:
        def __init__(self, source):
            assert Path(source) == path
        def document(self):
            return {"schema_version": "2.0", "enabled": True}
        def digest(self):
            return DIGEST
    monkeypatch.setattr(universal_teams_approval, "UniversalApprovalPolicyFile", FakePolicy)
    return path


def select(policy, loader, environ=ENV):
    return settings_defaults(environ, policy.parent, persistent_policy=policy,
                             mcp_native_registration_loader=loader)


def test_exact_root_registration_and_enabled_policy_activate_mcp_native_port(policy):
    assert select(policy, lambda: registration()) == ("enforced", str(policy))


@pytest.mark.parametrize("change", (
    {"schema_version": "3.0"}, {"ready": False},
    {"requester_identity_id": "person-owner"},
    {"policy_digest": "0" * 64}, {"contracts": []},
))
def test_registration_mismatch_remains_off(policy, change):
    assert select(policy, lambda: registration(**change)) == ("off", DEFAULT_POLICY)


def test_missing_or_unreadable_registration_remains_off(policy):
    assert select(policy, lambda: None) == ("off", DEFAULT_POLICY)
    def invalid():
        raise PermissionError("untrusted root registration")
    assert select(policy, invalid) == ("off", DEFAULT_POLICY)


def test_explicit_off_or_invalid_source_never_activates(policy):
    def forbidden():
        raise AssertionError("registration must not be read")
    assert select(policy, forbidden, {**ENV, "JASON_UNIVERSAL_APPROVAL_MODE": "off"}) == (
        "off", DEFAULT_POLICY)
    assert select(policy, forbidden, {**ENV, "JASON_SOURCE_REVISION": ""}) == (
        "off", DEFAULT_POLICY)


def test_untrusted_policy_permissions_or_missing_policy_remain_off(policy):
    policy.chmod(0o666)
    assert select(policy, lambda: registration()) == ("off", DEFAULT_POLICY)
    policy.unlink()
    assert select(policy, lambda: registration()) == ("off", DEFAULT_POLICY)


def test_mcp_without_root_registration_never_inherits_runtime_pilot(tmp_path):
    assert settings_defaults(ENV, tmp_path, persistent_policy=tmp_path / "missing.json",
                             mcp_native_registration_loader=lambda: None) == (
                                 "off", DEFAULT_POLICY)
