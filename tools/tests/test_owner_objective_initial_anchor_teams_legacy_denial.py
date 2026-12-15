"""Only Root-enabled signed Owner OAuth is admitted; missing/Teams policy denies."""
from contextlib import contextmanager
import inspect
import json
from pathlib import Path
import pytest

from tools import owner_objective_current_install as old

POLICY = Path("/etc/jason-owner-release/normal-release-policy/deployment.json")
OWNER = {"schema_version":"1.0", "production_freeze":False,
         "release_approval_channel":"legacy_oauth_owner"}


@pytest.mark.parametrize("effective_policy", [
    "teams_only", "missing", "symlink", "unreadable", "unknown", "frozen", "numeric_zero", "absent_channel",
])
def test_production_mcp_root_entrypoint_denies_without_proof_or_effect(
    monkeypatch, effective_policy
):
    events = []
    host = object.__new__(old.InitialAnchorHost)
    @contextmanager
    def lock():
        events.append("root-lock-enter")
        try:
            yield
        finally:
            events.append("root-lock-exit")
    monkeypatch.setattr(host, "lock", lock)
    monkeypatch.setattr(host, "_mcp_initial_locked",
                        lambda *args: pytest.fail("unauthorized signed execution"))
    def read(path, uid, mode, maximum=None):
        assert Path(path) == POLICY and (uid,mode,maximum)==(0,0o644,4096)
        if effective_policy in ("missing", "symlink", "unreadable"):
            raise PermissionError("root file missing, alias or not readable")
        value = dict(OWNER)
        if effective_policy == "teams_only":
            value["release_approval_channel"] = "signed_teams_owner_only"
        if effective_policy == "unknown":
            value["release_approval_channel"] = "unexpected"
        if effective_policy == "frozen":
            value["production_freeze"] = True
        if effective_policy == "numeric_zero":
            value["production_freeze"] = 0
        if effective_policy == "absent_channel":
            del value["release_approval_channel"]
        return json.dumps(value).encode()
    monkeypatch.setattr(old, "read", read)
    with pytest.raises(PermissionError,match="INITIAL_OWNER_OAUTH_CHANNEL_REQUIRED"):
        host.apply_initial(None,"owner-mcp-"+"a"*32)
    assert events == ["root-lock-enter","root-lock-exit"]


def test_production_signed_owner_route_keeps_original_locked_proof(monkeypatch):
    events=[]
    host=object.__new__(old.InitialAnchorHost)
    @contextmanager
    def lock():
        events.append("lock-enter")
        yield
        events.append("lock-exit")
    monkeypatch.setattr(host,"lock",lock)
    monkeypatch.setattr(old,"read",lambda *a,**k:json.dumps(OWNER).encode())
    monkeypatch.setattr(host,"_mcp_initial_locked",
                        lambda p,a:events.append(("verify-signed-owner",a)) or "approved")
    assert host.apply_initial(None,"owner-mcp-"+"a"*32) == "approved"
    assert events==["lock-enter",("verify-signed-owner","owner-mcp-"+"a"*32),"lock-exit"]


def test_historical_root_transaction_not_in_production_cli():
    code=inspect.getsource(old.main)
    assert "host.apply_initial(plan, args.approval_id)" in code
    assert "_historical_pre_teams_initial" not in code
    assert callable(old.InitialAnchorHost._historical_pre_teams_initial)
    assert callable(old.InitialAnchorHost.recover_initial)
