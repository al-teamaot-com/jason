"""Production old-MCP Root entrypoint denied, including absent/drifted policy."""
from contextlib import contextmanager
import inspect
from pathlib import Path
import pytest

from tools import owner_objective_current_install as old


@pytest.mark.parametrize("effective_policy", ["present", "missing", "symlink", "unreadable", "legacy_channel"])
def test_production_legacy_root_entrypoint_denies_without_touching_host(
    monkeypatch, effective_policy
):
    events=[]
    host=object.__new__(old.InitialAnchorHost)
    @contextmanager
    def lock():
        events.append("root-lock-enter")
        yield
        events.append("root-lock-exit")
    monkeypatch.setattr(host,"lock",lock)
    monkeypatch.setattr(host,"inspect",lambda:events.append("read-root-source"))
    channel=Path("/etc/jason-owner-release/normal-release-policy/deployment.json")
    def fail_if_checked(path):
        if Path(path)==channel:
            events.append("policy-access:"+effective_policy)
            if effective_policy=="missing":return False
            if effective_policy=="unreadable":raise PermissionError("POLICY_UNREADABLE")
            return True
        return False
    monkeypatch.setattr(old.os.path,"lexists",fail_if_checked)
    with pytest.raises(PermissionError,match="INITIAL_NEW_MCP_RELEASE_FORBIDDEN_SIGNED_TEAMS"):
        host.apply_initial(None,"owner-mcp-"+"a"*32)
    # Even a missing or malformed policy cannot revive old MCP release.
    # No Root lock, source inspection, approval consumption or mutation.
    assert events==[]


def test_historical_root_transaction_not_in_production_cli():
    code=inspect.getsource(old.main)
    assert "host.apply_initial(plan, args.approval_id)" in code
    assert "_historical_pre_teams_initial" not in code
    assert callable(old.InitialAnchorHost._historical_pre_teams_initial)
    assert callable(old.InitialAnchorHost.recover_initial)
