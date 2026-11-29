"""Dormant composition, exact selection custody and mixed local-plan recovery."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from jason_runtime import composition
from jason_runtime import json_playbook_admin as admin
from jason_runtime.authority_grant_actions import ACTIONS
from jason_runtime.http import RuntimeHttpApplication
from jason_runtime.json_playbook_admin_readback import build_json_admin_readback
from test_json_playbook_admin import environment, policy


def settings(tmp_path, selection_path=None):
    return SimpleNamespace(registered_json_shadow_policy=selection_path,
        registered_json_shadow_registry=tmp_path / "private" / "json.db",
        autonomy_promotion_db=tmp_path / "private" / "promotions.db", universal_approval_mode="enforced")


def compose(settings, **overrides):
    args = dict(settings=settings, handler=None, authority=None, capabilities=None,
        providers=None, execution_ledger=None, invokers=None, now=None)
    return composition._compose_json_playbook_admin(**{**args, **overrides})


@pytest.mark.parametrize("enabled", [None, False])
def test_absent_or_disabled_enrollment_opens_no_registry_or_promotion_store(tmp_path, monkeypatch, enabled):
    value = None if enabled is None else admin.validate_policy({**policy(), "enabled": False})
    monkeypatch.setattr(admin, "load_installed_policy", lambda: value)
    config = settings(tmp_path, tmp_path / "legacy-policy.json")
    workflow, probe, invokers = compose(config)
    assert workflow is None and invokers == {}
    assert probe()["status"] == "inactive" and probe()["selection_status"] == "not_loaded"
    assert not config.registered_json_shadow_registry.parent.exists()


@pytest.mark.parametrize("mode,selection,reason", [
    ("enforced", Path("/different/reviewed-selection.json"), "paths conflict"),
    ("observe", None, "enforced Teams"),
    ("enforced", None, "enforced Teams"),
])
def test_missing_shared_handler_or_conflicting_selection_is_rejected_before_store_creation(
        tmp_path, monkeypatch, mode, selection, reason):
    monkeypatch.setattr(admin, "load_installed_policy", lambda: admin.validate_policy(policy()))
    config = settings(tmp_path, selection)
    config.universal_approval_mode = mode
    with pytest.raises(PermissionError, match=reason):
        compose(config)
    assert not config.registered_json_shadow_registry.parent.exists()


def test_enabled_composition_requires_current_canonical_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(admin, "load_installed_policy", lambda: admin.validate_policy(policy()))
    monkeypatch.setattr("kernel.owner_authorization_policy.read_policy", lambda: SimpleNamespace(enabled=False))
    config = settings(tmp_path)
    with pytest.raises(PermissionError, match="canonical Owner"):
        compose(config, handler=SimpleNamespace(issuer=object()))
    assert not config.registered_json_shadow_registry.parent.exists()


@pytest.mark.parametrize("loaded", [False, True])
def test_composed_workflow_uses_only_the_selection_loaded_by_this_process(tmp_path, monkeypatch, loaded):
    env = environment(tmp_path)
    monkeypatch.setattr(admin, "load_installed_policy", lambda: env.enrollment)
    monkeypatch.setattr("kernel.owner_authorization_policy.read_policy", lambda: env.owner)
    monkeypatch.setattr(admin, "register_actions", lambda **kwargs: True)
    monkeypatch.setattr(admin, "installed_selections", lambda: env.selections)
    config = settings(tmp_path, admin.SELECTION_POLICY_PATH if loaded else None)
    bound = {}
    workflow, probe, invokers = compose(config, handler=env.handler, authority=env.authority,
        capabilities=env.capabilities, execution_ledger=env.execution_ledger,
        invokers=SimpleNamespace(register=lambda name, invoker: bound.update({name: invoker})))
    assert invokers == bound and bound[admin.CAPABILITY] is workflow.invoker
    assert workflow.issuer is env.handler.issuer
    assert workflow.invoker.registry.path == config.registered_json_shadow_registry
    if loaded:
        assert workflow.invoker.selection_loader() == env.selections
        assert probe()["selection_status"] == "ready"
    else:
        with pytest.raises(PermissionError, match="has not loaded"):
            workflow.invoker.selection_loader()
        assert probe()["selection_status"] == "not_loaded" and probe()["status"] == "drifted"
    assert not env.executor.calls


def test_fixed_selection_default_preserves_explicit_environment_and_missing_file(tmp_path, monkeypatch):
    fixed = tmp_path / "fixed-selection.json"
    monkeypatch.setattr(admin, "SELECTION_POLICY_PATH", fixed)
    monkeypatch.delenv("JASON_REGISTERED_JSON_SHADOW_POLICY", raising=False)
    assert composition._effective_registered_json_shadow_policy() is None
    fixed.write_text("{}")
    assert composition._effective_registered_json_shadow_policy() == fixed
    monkeypatch.setenv("JASON_REGISTERED_JSON_SHADOW_POLICY", "/explicit/selection.json")
    assert composition._effective_registered_json_shadow_policy() == Path("/explicit/selection.json")
    monkeypatch.setenv("JASON_REGISTERED_JSON_SHADOW_POLICY", "")
    assert composition._effective_registered_json_shadow_policy() is None
    monkeypatch.delenv("JASON_REGISTERED_JSON_SHADOW_POLICY")
    fixed.unlink()
    fixed.symlink_to(tmp_path / "absent")
    assert composition._effective_registered_json_shadow_policy() == fixed


def test_mixed_authority_and_json_plan_recovery_keeps_all_existing_ports():
    calls = []
    def invoker(name):
        return SimpleNamespace(historical_receipt=lambda request: calls.append((name, "historical", request)) or name,
            readback=lambda request: calls.append((name, "readback", request)) or name)
    grant, json_admin = invoker("grant"), invoker("json")
    runner = SimpleNamespace(
        readonly_recovery_selector=lambda steps: bool(steps) and all(s.capability_name == "existing" for s in steps),
        historical_readonly_receipt=lambda request: "previous_receipt",
        indeterminate_readback=lambda request: "previous_readback")
    mapping = {name: grant for name in ACTIONS}
    mapping[admin.CAPABILITY] = json_admin
    composition._bind_local_action_recovery(runner, mapping)
    mixed = tuple(SimpleNamespace(capability_name=name) for name in (*ACTIONS, admin.CAPABILITY))
    assert runner.readonly_recovery_selector(mixed) is True
    assert runner.readonly_recovery_selector(()) is False
    assert runner.readonly_recovery_selector((SimpleNamespace(capability_name="existing"),)) is True
    assert runner.readonly_recovery_selector((*mixed, SimpleNamespace(capability_name="unknown"))) is False
    mapping.clear()  # Composition captured the installed map; external mutation cannot change recovery.
    assert [runner.historical_readonly_receipt(request) for request in mixed] == ["grant", "grant", "json"]
    assert [runner.indeterminate_readback(request) for request in mixed] == ["grant", "grant", "json"]
    assert runner.historical_readonly_receipt(SimpleNamespace(capability_name="existing")) == "previous_receipt"
    assert runner.indeterminate_readback(SimpleNamespace(capability_name="existing")) == "previous_readback"
    assert len(calls) == 6


def ready(tmp_path, *, selection_path=admin.SELECTION_POLICY_PATH):
    env = environment(tmp_path)
    issuer = replace(env.handler.issuer, native_boundary=SimpleNamespace(policy_digest=env.handler.issuer.policy.digest()))
    env.handler = replace(env.handler, issuer=issuer)
    env.workflow = replace(env.workflow, issuer=issuer)
    probe = build_json_admin_readback(policy=env.enrollment, workflow=env.workflow,
        capabilities=env.capabilities, handler=env.handler, selection_path=selection_path,
        selection_loader=lambda: env.selections, policy_loader=lambda: env.enrollment)
    return env, probe


def test_actual_http_json_readback_reports_exact_loaded_workflow_and_validated_selection(tmp_path):
    env, probe = ready(tmp_path)
    app = RuntimeHttpApplication(SimpleNamespace(handle=lambda _: pytest.fail("no ingress")),
        json_playbook_admin_workflow=env.workflow, json_playbook_admin_enrollment_readback=probe)
    state = app.dispatch(method="GET", path="/healthz", headers={}, body=b"").body["json_playbook_admin_enrollment"]
    assert state["status"] == "ready" and state["workflow_ready"]
    assert state["loaded_policy_sha256"] == state["current_policy_sha256"] == env.enrollment.digest
    assert [row["name"] for row in state["contracts"]] == [admin.CAPABILITY]
    assert state["selection_status"] == "ready" and len(state["selection_bindings_sha256"]) == 64
    assert state["effective_selection_path"] == state["required_selection_path"] == str(admin.SELECTION_POLICY_PATH)
    assert not env.executor.calls


@pytest.mark.parametrize("selection_path", [None, Path("/different/selection.json")])
def test_missing_or_other_consumer_selection_cannot_claim_ready(tmp_path, selection_path):
    _, probe = ready(tmp_path, selection_path=selection_path)
    assert probe()["status"] == "drifted" and probe()["selection_status"] == "not_loaded"
    assert probe()["workflow_ready"] is False


def test_changed_selected_binding_changes_readback_and_invalid_selection_revokes_readiness(tmp_path):
    env, probe = ready(tmp_path)
    first = probe()["selection_bindings_sha256"]
    env.selections = (replace(env.selections[0], enabled=True),)
    assert probe()["selection_bindings_sha256"] != first
    def invalid():
        raise RuntimeError("Root selection validation failed")
    probe = build_json_admin_readback(policy=env.enrollment, workflow=env.workflow,
        capabilities=env.capabilities, handler=env.handler, selection_path=admin.SELECTION_POLICY_PATH,
        selection_loader=invalid, policy_loader=lambda: env.enrollment)
    assert probe()["status"] == "drifted" and probe()["selection_status"] == "unavailable"
    assert not env.executor.calls


def test_fixed_selection_readiness_is_independent_of_admin_enrollment(tmp_path):
    env = environment(tmp_path)
    probe = build_json_admin_readback(policy=None, workflow=None,
        capabilities=env.capabilities, handler=None, selection_path=admin.SELECTION_POLICY_PATH,
        selection_loader=lambda: env.selections, policy_loader=lambda: None)
    state = probe()
    assert state["status"] == "inactive" and state["workflow_ready"] is False
    assert state["selection_status"] == "ready" and len(state["selection_bindings_sha256"]) == 64
    assert state["contracts"] == [] and state["loaded_policy_sha256"] is None
    assert not env.executor.calls


def test_readback_captures_actual_store_instances_and_detects_instance_drift(tmp_path):
    env, probe = ready(tmp_path)
    state = probe()
    assert state["registry_path"] == str(env.workflow.invoker.registry.path)
    assert state["promotion_db"] == str(env.workflow.invoker.autonomy_store.path)
    env.workflow.invoker.registry.path = tmp_path / "foreign.sqlite3"
    assert probe()["status"] == "drifted"
    assert probe()["workflow_ready"] is False
    assert not env.executor.calls


def test_readback_rejects_configured_path_that_is_not_the_instantiated_store(tmp_path):
    env = environment(tmp_path)
    with pytest.raises(ValueError, match="store settings and instances differ"):
        build_json_admin_readback(policy=env.enrollment, workflow=env.workflow,
            capabilities=env.capabilities, handler=env.handler, selection_path=admin.SELECTION_POLICY_PATH,
            selection_loader=lambda: env.selections, policy_loader=lambda: env.enrollment,
            registry_path=tmp_path / "foreign.sqlite3", promotion_db=env.workflow.invoker.autonomy_store.path)
    assert not env.executor.calls
