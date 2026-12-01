"""Disposable component-aware preflight tests. No real root request or host write."""
import json
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_release_manager_host_runner import runner

SHA = "a" * 40


def baseline():
    return {"schema_version": "1.0", "complete": True, "revision": SHA,
            "host_revision": SHA, "runtime_revision": SHA, "mcp_revision": SHA,
            "host_release": "/opt/jason/releases/" + SHA,
            "release_manager_source_revision": SHA,
            "desired_state_policy_digest": "b" * 64,
            "mobile_release_approval_policy_digest": "c" * 64,
            "mobile_release_approval_mode": "owner_reviewed",
            "scheduled_control_units": {"worker": True}}


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "DEFAULT_STATE", tmp_path)
    monkeypatch.setattr(runner, "COORDINATED_READBACK", tmp_path / "receipt.json")
    monkeypatch.setattr(runner, "COORDINATED_DRAFT_READBACK", tmp_path / "draft.json")
    (tmp_path / "receipt.json").write_text("{}")
    helper = tmp_path / "native-reader.py"
    monkeypatch.setattr(runner, "_trusted_coordinated_health_reader", lambda: helper)
    monkeypatch.setattr(runner.os, "geteuid", lambda: 1000)
    old = baseline()
    live = dict(old, runtime_revision="d" * 40, mcp_revision="e" * 40,
                coordinated_readback_sha256="f" * 64)
    calls = []
    def read(argv, **kw):
        assert argv == ["/usr/bin/python3", "-I", "-B", str(helper), "--capture-native-health"]
        assert kw["timeout"] == 90
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout=json.dumps(live))
    monkeypatch.setattr(runner.subprocess, "run", read)
    return tmp_path, old, live, calls


def test_mixed_component_revisions_are_valid_for_readonly_recovery(context):
    root, old, live, calls = context
    assert runner._coordinated_breaker_manifest(root, old) == live
    assert len(calls) == 1


def test_missing_receipt_preserves_legacy_preflight(context):
    root, old, _, calls = context
    (root / "receipt.json").unlink()
    assert runner._coordinated_breaker_manifest(root, old) is None
    assert not calls


def test_draft_receipt_denies_without_legacy_fallback(context):
    root, old, _, calls = context
    (root / "draft.json").write_text("{}")
    with pytest.raises(runner.ReleaseManagerError, match="unsupported"):
        runner._coordinated_breaker_manifest(root, old)
    assert not calls


@pytest.mark.parametrize("field,value", [
    ("complete", False), ("host_revision", "9"*40),
    ("coordinated_readback_sha256", "not-verified"),
    ("scheduled_control_units", {"worker": False}),
    ("mobile_release_approval_policy_digest", "9"*64),
])
def test_changed_native_health_fails_closed(context, field, value):
    root, old, live, _ = context
    live[field] = value
    with pytest.raises(runner.ReleaseManagerError):
        runner._coordinated_breaker_manifest(root, old)


def test_coordinated_mode_requires_root_transition_without_local_write(context, monkeypatch):
    root, old, live, _ = context
    monkeypatch.setattr(runner, "load_control_state", lambda _: {
        "last_known_good": {"manifest": old}, "circuit_breaker": {"state": "open"}})
    monkeypatch.setattr(runner, "capture_production_manifest", lambda _: pytest.fail("legacy capture called"))
    monkeypatch.setattr(runner, "save_control_state", lambda *args: pytest.fail("local breaker write"))
    class Protected:
        def lstat(self):
            return SimpleNamespace(st_mode=stat.S_IFREG|0o600,st_uid=0,st_nlink=1)
        def stat(self): return self.lstat()
        def exists(self): return True
        def is_symlink(self): return False
    monkeypatch.setattr(runner, "control_state_path", lambda _: Protected())
    requests=[]
    monkeypatch.setattr(runner, "request_root_control_transition",
                        lambda path, **kw: requests.append((path,kw)))
    closed={"circuit_breaker":{"state":"closed","revalidated_revision":SHA}}
    monkeypatch.setattr(runner, "_read_protected_snapshot", lambda *args: closed)
    assert runner.revalidate_circuit_breaker(root)==closed
    assert requests==[(root,{"action":"revalidate","revision":SHA})]


def test_coordinated_mode_rejects_unprotected_control_file(context, monkeypatch):
    root, old, _, _ = context
    monkeypatch.setattr(runner, "load_control_state", lambda _: {
        "last_known_good":{"manifest":old},"circuit_breaker":{"state":"open"}})
    path=root/"unprotected.json"
    path.write_text("{}");path.chmod(0o600)
    monkeypatch.setattr(runner,"control_state_path",lambda _:path)
    monkeypatch.setattr(runner,"request_root_control_transition",lambda *a,**kw:pytest.fail("request"))
    monkeypatch.setattr(runner,"save_control_state",lambda *a,**kw:pytest.fail("write"))
    with pytest.raises(runner.ReleaseManagerError,match="protected root transition"):
        runner.revalidate_circuit_breaker(root)


def test_only_root_accepted_engineering_timer_retirement_is_allowed(context, monkeypatch):
    root, old, live, _ = context
    old["scheduled_control_units"] = {"worker": True, "jason-pmv4-engineering.timer": "active"}
    live["scheduled_control_units"] = {"worker": True}
    monkeypatch.setattr(runner, "accepted_engineering_manager_routing", lambda: {
        "status": "verified_system_manager", "engineering_retired": True,
        "operational_ready": True})
    assert runner._coordinated_breaker_manifest(root, old) == live


@pytest.mark.parametrize("proof", [None, {"status": "unverified"},
    {"status": "verified_system_manager", "engineering_retired": False, "operational_ready": True},
    {"status": "verified_system_manager", "engineering_retired": True, "operational_ready": False}])
def test_retired_timer_without_valid_root_retirement_proof_denies(context, monkeypatch, proof):
    root, old, live, _ = context
    old["scheduled_control_units"] = {"worker": True, "jason-pmv4-engineering.timer": "active"}
    live["scheduled_control_units"] = {"worker": True}
    monkeypatch.setattr(runner, "accepted_engineering_manager_routing", lambda: proof)
    with pytest.raises(runner.ReleaseManagerError):
        runner._coordinated_breaker_manifest(root, old)


def test_retirement_cannot_mask_another_changed_control_unit(context, monkeypatch):
    root, old, live, _ = context
    old["scheduled_control_units"] = {"worker": True, "jason-pmv4-engineering.timer": "active"}
    live["scheduled_control_units"] = {"worker": False}
    monkeypatch.setattr(runner, "accepted_engineering_manager_routing", lambda: pytest.fail("never consult proof"))
    with pytest.raises(runner.ReleaseManagerError):
        runner._coordinated_breaker_manifest(root, old)
