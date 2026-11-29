"""Enforced shared mode cannot issue alternate authenticated human decisions."""

import inspect
import pytest
from jason_mcp import server


ADMIN_DECISIONS = tuple(sorted(
    name for name,value in vars(server).items() if inspect.isfunction(value) and
    value.__module__ == server.__name__ and
    name.startswith(("approve_","authorize_","revoke_","grant_","bulk_approve_","bulk_revoke_"))
    and not name.startswith("_") and name!="approve_release_candidate"
))


@pytest.mark.parametrize("name",ADMIN_DECISIONS)
def test_enforced_mode_disallows_unmigrated_legacy_decision(monkeypatch,name):
    monkeypatch.setenv("JASON_UNIVERSAL_APPROVAL_MODE","enforced")
    def unexpected(*a,**kw):
        pytest.fail("legacy identity or mutation path entered")
    monkeypatch.setattr(server,"_runtime",unexpected)
    monkeypatch.setattr(server,"_authenticated_identity",unexpected)
    monkeypatch.setattr(server,"_authenticated_write_identity",unexpected)
    f=getattr(server,name)
    # These are the existing tool functions. Invalid placeholder values must
    # never be examined by the legacy path in enforced mode.
    args={p.name:None for p in inspect.signature(f).parameters.values()
          if p.default is inspect.Parameter.empty}
    out=f(**args)
    assert out["status"]=="rejected"
    assert out["error_code"]=="SIGNED_TEAMS_DECISION_REQUIRED"
    assert out["executed"] is False


@pytest.mark.parametrize("decision",["approve","deny"])
def test_workflow_decisions_require_teams_before_audit_or_execution(monkeypatch,decision):
    monkeypatch.setenv("JASON_UNIVERSAL_APPROVAL_MODE","enforced")
    monkeypatch.setattr(server,"_authenticated_identity",
                        lambda:pytest.fail("legacy decision authentication invoked"))
    out=server.workflow_approval("procapproval-exact",decision,"a"*64)
    assert out["error_code"]=="workflow_approval_not_authorized"
    assert out["reason"]=="SIGNED_TEAMS_DECISION_REQUIRED"


def test_guard_follows_existing_mode_and_handler(monkeypatch):
    monkeypatch.setenv("JASON_UNIVERSAL_APPROVAL_MODE","off")
    assert not server._shared_teams_required()
    monkeypatch.setenv("JASON_UNIVERSAL_APPROVAL_MODE","enforced")
    assert server._shared_teams_required()
    monkeypatch.setenv("JASON_UNIVERSAL_APPROVAL_MODE","invalid")
    with pytest.raises(PermissionError):
        server._shared_teams_required()
