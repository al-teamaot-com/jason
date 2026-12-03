"""Actual Root signed-release-policy custody contract; pure and fail closed."""
import json
import pytest
from tools import owner_objective_bounded_engineering_release as native


def policy(**extra):
    row={
        "schema_version":"1.0",
        "production_freeze":False,
        "release_approval_channel":"signed_teams_owner_only",
    }
    row.update(extra)
    return json.dumps(row,sort_keys=True).encode()


def test_root_policy_reader_uses_original_root_owned_0644_custody(monkeypatch):
    read=[]
    def exact(path,uid,mode,maximum=0):
        read.append((path,uid,mode,maximum))
        return policy()
    monkeypatch.setattr(native.install,"read",exact)
    assert native.signed_teams_root_release_policy()==policy()
    assert read==[(native.manager.RELEASE_CHANNEL_POLICY_TARGET,0,0o644,4096)]


@pytest.mark.parametrize("change",[
    {"release_approval_channel":"legacy_oauth_owner"},
    {"release_approval_channel":"owner_reviewed"},
    {"release_approval_channel":None},
    {"production_freeze":True},
    {"production_freeze":0},
    {"schema_version":"2.0"},
    {"extra_root_authority":True},
])
def test_new_release_reader_denies_changed_effective_root_policy(monkeypatch,change):
    monkeypatch.setattr(native.install,"read",lambda *args,**kwargs:policy(**change))
    with pytest.raises(PermissionError,match="CURRENT_ROOT_SIGNED_TEAMS_CHANNEL_REQUIRED"):
        native.signed_teams_root_release_policy()


def test_release_reader_denies_malformed_duplicate_or_wrong_custody(monkeypatch):
    duplicates=b'{"schema_version":"1.0","schema_version":"1.0","production_freeze":false,"release_approval_channel":"signed_teams_owner_only"}'
    monkeypatch.setattr(native.install,"read",lambda *args,**kwargs:duplicates)
    with pytest.raises(PermissionError,match="DUPLICATE_KEY"):
        native.signed_teams_root_release_policy()
    def wrong_custody(*args,**kwargs):
        raise PermissionError("FILE_IDENTITY")
    monkeypatch.setattr(native.install,"read",wrong_custody)
    with pytest.raises(PermissionError,match="FILE_IDENTITY"):
        native.signed_teams_root_release_policy()
