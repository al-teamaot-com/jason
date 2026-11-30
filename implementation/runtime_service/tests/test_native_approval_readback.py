"""Actual composed native contracts, never a freshly composed readiness substitute."""
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
import os
from types import SimpleNamespace

import pytest

from jason_runtime import native_approval_boundary as native
from jason_runtime.composition import build_runtime_application
from jason_runtime.universal_teams_approval import UniversalApprovalPolicyFile
from kernel.capabilities import CapabilityLifecycle
from test_composition import _settings


@pytest.fixture
def environment(tmp_path, monkeypatch):
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"schema_version": "1.0", "organizations": {"aot": {
        "role_members": {"owner": ["owner"]},
        "capability_roles": {name: ["owner"] for name, _ in native.CONTRACTS.values()},
        "disabled_principals": [], "max_risk": 3, "production_allowed": True,
        "request_retention_allowed": True, "max_ttl_seconds": 1800}}}))
    settings = replace(_settings(tmp_path), universal_approval_mode="enforced",
                       universal_approval_db=tmp_path / "approval.db", universal_approval_policy=policy)
    registration = tmp_path / "registration.json"
    document = dict(schema_version="2.0", ready=True, source_sha="a" * 40,
                    policy_digest=UniversalApprovalPolicyFile(policy).digest(),
                    requester_identity_id="jason-autonomy-worker",
                    contracts=[list(native.PRODUCTION_V2), list(native.MAINTENANCE_V2)])
    registration.write_text(json.dumps(document)); registration.chmod(0o444)
    original_read = native.read_registration
    monkeypatch.setattr(native, "read_registration", lambda: original_read(registration, uid=os.getuid()))
    calls = []
    root = SimpleNamespace(call=lambda *a, **k: calls.append((a, k)))
    boundary = native.NativeApprovalBoundary(root, lambda: datetime.now(timezone.utc),
        tuple(tuple(item) for item in document["contracts"]), document["requester_identity_id"],
        document["policy_digest"], document["source_sha"])
    app = build_runtime_application(settings, native_approval_boundary=boundary)
    return SimpleNamespace(app=app, boundary=boundary, policy=policy, registration=registration,
                           document=document, calls=calls, settings=settings)


def state(env):
    return env.app.dispatch(method="GET", path="/healthz", headers={}, body=b"").body["native_approval"]


def write_registration(env, document):
    env.registration.chmod(0o644)
    env.registration.write_text(json.dumps(document)); env.registration.chmod(0o444)


def test_health_proves_actual_composed_contracts_and_preserves_files(environment, monkeypatch):
    env = environment
    before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (env.policy, env.registration)}
    monkeypatch.setattr("jason_runtime.composition.build_runtime_application",
                        lambda *a, **k: pytest.fail("readback must not recompose"))
    actual = state(env)
    assert actual["status"] == "ready" and actual["workflow_ready"] is True
    for key in ("source_sha", "policy_digest", "requester_identity_id", "contracts"):
        assert actual["loaded_" + key] == actual["current_" + key] == env.document[key]
    assert actual["registered_contracts"] == env.document["contracts"]
    assert actual["loaded_approval_policy_digest"] == actual["current_approval_policy_digest"] == env.document["policy_digest"]
    assert actual["process_id"] == os.getpid() and not env.calls
    assert before == {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in before}


@pytest.mark.parametrize("change", ["source", "policy", "version", "absent", "unsafe_mode", "symlink"])
def test_current_registration_change_does_not_attest_loaded_state(environment, change):
    env = environment
    changed = dict(env.document)
    if change == "source":
        changed["source_sha"] = "b" * 40
    elif change == "policy":
        changed["policy_digest"] = "c" * 64
    elif change == "version":
        changed["contracts"] = [list(native.CONTRACTS["coordinated-release"]), list(native.MAINTENANCE_V2)]
    if change in ("source", "policy", "version"):
        write_registration(env, changed)
    elif change == "absent":
        env.registration.unlink()
    elif change == "unsafe_mode":
        env.registration.chmod(0o644)
    else:
        target = env.registration.with_suffix(".real")
        env.registration.rename(target); env.registration.symlink_to(target)
    actual = state(env)
    assert actual["status"] == "drifted" and not env.calls
    assert actual["loaded_source_sha"] == env.document["source_sha"]
    assert actual["loaded_contracts"] == env.document["contracts"]


def test_current_approval_policy_change_is_drift(environment):
    env = environment
    document = json.loads(env.policy.read_text())
    document["organizations"]["aot"]["max_ttl_seconds"] = 900
    env.policy.write_text(json.dumps(document))
    actual = state(env)
    assert actual["status"] == "drifted" and not env.calls
    assert actual["current_approval_policy_digest"] != actual["loaded_approval_policy_digest"]


def test_removed_or_replaced_actual_contract_is_drift(environment):
    env = environment
    name, version = native.PRODUCTION_V2
    env.app.capabilities.set_lifecycle(capability_name=name, version=version,
                                      lifecycle_status=CapabilityLifecycle.DEPRECATED)
    assert state(env)["status"] == "drifted" and not env.calls


def test_changed_contract_metadata_cannot_reuse_name_and_version(environment):
    env = environment
    cap = env.app.capabilities.get_current(capability_name=native.PRODUCTION_V2[0])
    # A retained object mutation is not a valid registry update; even that cannot
    # preserve the captured contract fingerprint used for readiness.
    cap.metadata["operation"] = "changed"
    assert state(env)["status"] == "drifted" and not env.calls


def test_unwired_actual_recovery_port_is_not_ready(environment):
    env = environment
    env.app.universal_approval_handler.plan_runner.native_handoff_recovery = None
    actual = state(env)
    assert actual["status"] == "drifted" and actual["workflow_ready"] is False and not env.calls


def test_new_registration_requires_recomposition_of_the_actual_application(environment):
    env = environment
    changed = dict(env.document, source_sha="d" * 40)
    write_registration(env, changed)
    assert state(env)["status"] == "drifted"
    new_boundary = replace(env.boundary, source_sha=changed["source_sha"])
    env.app = build_runtime_application(env.settings, native_approval_boundary=new_boundary)
    assert state(env)["status"] == "ready" and not env.calls


def test_inactive_application_cannot_claim_a_later_registration(tmp_path, monkeypatch):
    current = {"value": None}
    monkeypatch.setattr(native, "read_registration", lambda: current["value"])
    app = build_runtime_application(_settings(tmp_path))
    assert app.native_approval_readback()["status"] == "inactive"
    current["value"] = dict(schema_version="2.0", ready=True, source_sha="a" * 40,
        policy_digest="b" * 64, requester_identity_id="jason-autonomy-worker",
        contracts=[list(native.PRODUCTION_V2)])
    actual = app.native_approval_readback()
    assert actual["status"] == "drifted" and actual["workflow_ready"] is False
    assert actual["loaded_contracts"] == actual["registered_contracts"] == []


def test_loaded_boundary_records_the_exact_registration_source(monkeypatch):
    document = dict(schema_version="2.0", ready=True, source_sha="a" * 40,
        policy_digest="b" * 64, requester_identity_id="jason-autonomy-worker",
        contracts=[list(native.PRODUCTION_V2)])
    monkeypatch.setattr(native, "read_registration", lambda: document)
    monkeypatch.setattr(UniversalApprovalPolicyFile, "digest", lambda self: "b" * 64)
    from pathlib import Path
    settings = SimpleNamespace(universal_approval_mode="enforced",
        universal_approval_policy=Path("/var/lib/jason/authority/universal-approval-policy.json"),
        universal_approval_db=Path("/var/lib/jason/openclaw/universal-approvals.sqlite3"),
        authority_db=Path("/var/lib/jason/authority/authority.sqlite3"),
        bindings_db=Path("/var/lib/jason/governed-ticket-shared/teams-identity-bindings.sqlite3"))
    boundary = native.load_installed_native_boundary(settings)
    assert boundary.source_sha == document["source_sha"]
    assert boundary.contracts == (native.PRODUCTION_V2,)
