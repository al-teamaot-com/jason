"""Contract tests for the shared, fail-closed Root JSON publisher.

No Docker or production policy state is accessed; the native worker supplies
the independently verified Owner claim and the current host-release lock.
"""
import json
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from tools import owner_objective_root_json_publication as subject


def policy(enabled):
    return json.dumps({"schema_version": "1.0", "enabled": enabled,
                       "events": {"completed": "safe"}}, sort_keys=True).encode()


def reviewed(policy_id="teams.workflow", *, broken=False):
    left, right = policy(False), policy(True)
    return subject.ReviewedPolicy(
        registration=subject.RegisteredPolicy(
            policy_id, Path("/etc/jason-owner-release/coordinated-readback/")
            / (policy_id.replace(".", "-") + ".json"), "jason-runtime"),
        manifest_sha256="a" * 64,
        disabled=left,
        enabled=right,
        disabled_sha256=subject.digest(left),
        enabled_sha256="f" * 64 if broken else subject.digest(right))


def validate(value):
    if set(value) != {"schema_version", "enabled", "events"}:
        raise ValueError("unknown schema")
    if value["schema_version"] != "1.0":
        raise ValueError("unknown version")


@pytest.fixture
def isolated(monkeypatch):
    state = {"file": None, "restarts": [], "intent": [], "result": [],
             "permit": True, "signed": True, "bad_peer": False}
    service = {"jason-runtime": {"image": "sha256:" + "1" * 64,
                                "id": "a" * 64, "healthy": True},
               "jason-teams-gateway": {"image": "sha256:" + "2" * 64,
                                       "id": "b" * 64, "healthy": True}}
    monkeypatch.setattr(subject.os, "geteuid", lambda: 0)
    monkeypatch.setattr(subject, "_verified_existing", lambda *a, **kw: state["file"])
    def install(*a, **kw):
        assert kw["before"] == state["file"]
        state["file"] = kw["after"]
    monkeypatch.setattr(subject, "_atomic_root_file", install)
    def admit():
        if not state["permit"]:
            raise PermissionError("independent breaker opened")
    def signed(manifest):
        assert manifest == "a" * 64
        if not state["signed"]:
            raise PermissionError("not independently signed")
        return "c" * 64
    def snapshot():
        other = {name: dict(value) for name, value in service.items()}
        if state["bad_peer"] and state["restarts"]:
            other["jason-teams-gateway"]["image"] = "sha256:" + "3" * 64
        return other
    def restart(name):
        state["restarts"].append(name)
        if state.get("fail_restart"):
            raise RuntimeError("restart failed")
    def intent(*args):
        if state["intent"]:
            raise PermissionError("duplicate native intent")
        state["intent"].append(args)
    def result(*args):
        state["result"].append(args)
    callbacks = {
        "schema_validator": validate, "verify_signed_claim": signed,
        "verify_admission": admit, "observe_services": snapshot,
        "restart_one_consumer": restart,
        "read_effective_policy_sha256": lambda name: (
            "0" * 64 if state.get("wrong_readback") else
            sha256(state["file"]).hexdigest()),
        "write_immutable_intent": intent, "write_immutable_result": result,
    }
    return SimpleNamespace(state=state, callbacks=callbacks)


@pytest.mark.parametrize("policy_id", ["teams.workflow", "operations.alerts"])
def test_registered_second_policy_uses_same_publisher_without_new_script(isolated, policy_id):
    plan = reviewed(policy_id)
    outcome = subject.apply_reviewed_policy(plan, **isolated.callbacks)
    assert outcome["status"] == "activated_verified"
    assert isolated.state["file"] == plan.enabled
    assert isolated.state["restarts"] == ["jason-runtime"]
    assert len(isolated.state["intent"]) == len(isolated.state["result"]) == 1


def test_exact_hash_mismatch_denies_without_intent_or_restart(isolated):
    with pytest.raises(subject.PolicyPublicationDenied, match="REVIEWED_POLICY_BYTES"):
        subject.apply_reviewed_policy(reviewed(broken=True), **isolated.callbacks)
    assert not isolated.state["intent"] and not isolated.state["restarts"]


def test_missing_signed_approval_denies_without_mutation(isolated):
    isolated.state["signed"] = False
    with pytest.raises(PermissionError, match="not independently signed"):
        subject.apply_reviewed_policy(reviewed(), **isolated.callbacks)
    assert isolated.state["file"] is None and not isolated.state["restarts"]


def test_disabled_policy_persists_after_failed_restart(isolated):
    isolated.state["fail_restart"] = True
    with pytest.raises(RuntimeError, match="restart failed"):
        subject.apply_reviewed_policy(reviewed(), **isolated.callbacks)
    assert isolated.state["file"] == reviewed().disabled
    assert isolated.state["restarts"] == ["jason-runtime"]
    assert isolated.state["result"][0][2]["status"] == "disabled_rollback_verified"


def test_peer_change_fails_closed_to_disabled(isolated):
    isolated.state["bad_peer"] = True
    with pytest.raises(subject.PolicyPublicationDenied, match="PROTECTED_SERVICE_CHANGED"):
        subject.apply_reviewed_policy(reviewed(), **isolated.callbacks)
    assert isolated.state["file"] == reviewed().disabled
    assert isolated.state["result"][0][2]["status"] == "disabled_rollback_verified"


def test_drift_gate_denies_before_policy_write(isolated):
    isolated.state["permit"] = False
    with pytest.raises(PermissionError, match="independent breaker"):
        subject.apply_reviewed_policy(reviewed(), **isolated.callbacks)
    assert isolated.state["file"] is None


def test_duplicate_claim_denies_before_policy_write(isolated):
    isolated.state["intent"].append(("prior",))
    with pytest.raises(PermissionError, match="duplicate native intent"):
        subject.apply_reviewed_policy(reviewed(), **isolated.callbacks)
    assert isolated.state["file"] is None and not isolated.state["restarts"]


def test_bounded_registration_and_untrusted_path_fail_closed():
    with pytest.raises(subject.PolicyPublicationDenied, match="FIXED_ROOT_POLICY_DIRECTORY"):
        subject.RegisteredPolicy("teams.workflow", Path("relative.json"), "jason-runtime")
    with pytest.raises(subject.PolicyPublicationDenied, match="REGISTERED_CONSUMER"):
        subject.RegisteredPolicy("teams.workflow", Path("/etc/jason-owner-release/coordinated-readback/test.json"), "untrusted")
    with pytest.raises(subject.PolicyPublicationDenied, match="MAXIMUM_BYTES"):
        subject.RegisteredPolicy("teams.workflow", Path("/etc/jason-owner-release/coordinated-readback/test.json"), "jason-runtime", 1000000)

def test_missing_effective_runtime_readback_fails_closed_to_disabled(isolated):
    isolated.state["wrong_readback"] = True
    with pytest.raises(subject.PolicyPublicationDenied, match="DISABLED_CONSUMER_READBACK"):
        subject.apply_reviewed_policy(reviewed(), **isolated.callbacks)
    assert isolated.state["file"] == reviewed().disabled
    assert len(isolated.state["restarts"]) == 1
    assert isolated.state["result"][0][2]["status"] == "disabled_rollback_verified"


def test_non_root_denies_before_signed_claim(isolated, monkeypatch):
    monkeypatch.setattr(subject.os, "geteuid", lambda: 1000)
    with pytest.raises(subject.PolicyPublicationDenied, match="ROOT_ONLY"):
        subject.apply_reviewed_policy(reviewed(), **isolated.callbacks)
    assert not isolated.state["intent"]


def test_nonexistent_file_first_install_error_does_not_restart(isolated, monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("atomic write failed before installing")
    monkeypatch.setattr(subject, "_atomic_root_file", fail)
    with pytest.raises(OSError, match="atomic write failed"):
        subject.apply_reviewed_policy(reviewed(), **isolated.callbacks)
    assert isolated.state["file"] is None
    assert not isolated.state["restarts"]


def test_native_atomic_noreplace_and_exact_replacement(tmp_path, monkeypatch):
    """Real renameat2/replace/fsync path, with Root identity syscalls mocked."""
    monkeypatch.setattr(subject.os, "geteuid", lambda: 0)
    monkeypatch.setattr(subject.os, "fchown", lambda fd, uid, gid: None)
    monkeypatch.setattr(subject, "_root_directory", lambda path: None)
    def existing(path, maximum):
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None
    monkeypatch.setattr(subject, "_verified_existing", existing)
    target = tmp_path / "exact.json"
    subject._atomic_root_file(target, before=None, after=b'{"enabled":false}', maximum=1024)
    assert target.read_bytes() == b'{"enabled":false}'
    assert (target.stat().st_mode & 0o777) == 0o444
    with pytest.raises(subject.PolicyPublicationDenied, match="BEFORE_IMAGE_CHANGED"):
        subject._atomic_root_file(target, before=None, after=b'{"enabled":true}', maximum=1024)
    subject._atomic_root_file(target, before=b'{"enabled":false}',
                              after=b'{"enabled":true}', maximum=1024)
    assert target.read_bytes() == b'{"enabled":true}'
    assert list(tmp_path.iterdir()) == [target]
