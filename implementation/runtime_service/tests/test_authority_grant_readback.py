"""Actual application readback cannot attest a freshly composed substitute."""
from dataclasses import replace
from types import SimpleNamespace
import json

import pytest
from jason_runtime.authority_grant_readback import build_enrollment_readback
from jason_runtime.authority_grant_actions import ACTIONS, validate_policy
from jason_runtime.http import RuntimeHttpApplication
from test_authority_grant_actions import environment


def ready_environment(tmp_path):
    e = environment(tmp_path)
    issuer = replace(e.handler.issuer, native_boundary=SimpleNamespace(policy_digest=e.handler.issuer.policy.digest()))
    e.handler = replace(e.handler, issuer=issuer)
    e.workflow = replace(e.workflow, issuer=issuer)
    probe = build_enrollment_readback(policy=e.enrollment, workflow=e.workflow,
        capabilities=e.registry, handler=e.handler, policy_loader=lambda: e.enrollment)
    return e, probe


def test_running_http_application_reports_its_loaded_contracts_without_effects(tmp_path):
    e, probe = ready_environment(tmp_path)
    app = RuntimeHttpApplication(SimpleNamespace(handle=lambda _: pytest.fail("no ingress")),
        authority_grant_enrollment_readback=probe)
    response = app.dispatch(method="GET", path="/healthz", headers={}, body=b"")
    state = response.body["authority_grant_enrollment"]
    assert state["status"] == "ready" and state["workflow_ready"]
    assert state["loaded_policy_sha256"] == state["current_policy_sha256"] == e.enrollment.digest
    assert state["loaded_approval_policy_sha256"] == state["current_approval_policy_sha256"]
    assert state["native_policy_sha256"] == state["loaded_approval_policy_sha256"]
    assert [x["name"] for x in state["contracts"]] == list(ACTIONS)
    assert all(x["version"] == "1.0.0" and x["contract_token"] for x in state["contracts"])
    assert state["process_id"] > 0 and e.executor.calls == []


@pytest.mark.parametrize("change", ["authority_policy", "approval_policy", "authority_absent", "workflow", "native_digest"])
def test_changed_current_material_cannot_restore_loaded_readiness(tmp_path, change):
    e, probe = ready_environment(tmp_path)
    if change == "authority_policy":
        e.enrollment = validate_policy({**e.enrollment.document, "maximum_grant_seconds": 60})
    elif change == "approval_policy":
        doc = json.loads(e.policy.read_text())
        doc["policy_version"] = "replacement"
        e.policy.write_text(json.dumps(doc))
    elif change == "authority_absent":
        e.enrollment = None
    elif change == "workflow":
        e.handler = replace(e.handler, issuer=replace(e.handler.issuer))
    else:
        e.handler.issuer.native_boundary.policy_digest = "f" * 64
    assert probe()["status"] == "drifted"
    assert not e.executor.calls


def test_disabled_process_cannot_claim_newly_installed_enabled_policy(tmp_path):
    e = environment(tmp_path)
    probe = build_enrollment_readback(policy=None, workflow=None, capabilities=e.registry,
        handler=e.handler, policy_loader=lambda: e.enrollment)
    assert probe()["status"] == "drifted"
    e.enrollment = None
    assert probe()["status"] == "inactive"


def test_missing_live_file_is_reported_as_drift_without_new_composition(tmp_path):
    e, _ = ready_environment(tmp_path)
    def missing():
        raise PermissionError("current root policy not trusted")
    probe = build_enrollment_readback(policy=e.enrollment, workflow=e.workflow,
        capabilities=e.registry, handler=e.handler, policy_loader=missing)
    assert probe()["status"] == "drifted"


def test_removed_live_capability_is_drift_not_cached_ready(tmp_path):
    e, _ = ready_environment(tmp_path)
    state = {"missing": False}
    def get_current(**kwargs):
        if state["missing"]:
            raise LookupError("registered action is no longer current")
        return e.registry.get_current(**kwargs)
    registry = SimpleNamespace(get_current=get_current)
    invoker = replace(e.invoker, capabilities=registry)
    workflow = replace(e.workflow, invoker=invoker)
    probe = build_enrollment_readback(policy=e.enrollment, workflow=workflow,
        capabilities=registry, handler=e.handler, policy_loader=lambda: e.enrollment)
    assert probe()["status"] == "ready"
    state["missing"] = True
    assert probe()["status"] == "drifted"
