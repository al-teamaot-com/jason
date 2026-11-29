"""Existing MCP ingress requests exact signed plans and never mutates lifecycle directly."""
from types import SimpleNamespace
import asyncio
import json

import pytest

from jason_mcp import server
from jason_runtime.json_playbook_admin import CAPABILITY


@pytest.fixture
def surface(monkeypatch):
    calls = []
    def request(operation):
        def invoke(**arguments):
            calls.append((operation, arguments))
            return {"status": "awaiting_approval", "registry_changed": False, "promotion_changed": False}
        return invoke
    workflow = SimpleNamespace(principal=SimpleNamespace(organization_id="aot"),
        **{operation: request(operation) for operation in
           ("activate", "retire", "promote", "revoke_promotion", "promote_and_activate")})
    app = SimpleNamespace(json_playbook_admin_workflow=workflow)
    monkeypatch.setattr(server, "_authority_admin_owner", lambda: ("canonical-owner", "aot"))
    monkeypatch.setattr(server, "_runtime", lambda: app)
    monkeypatch.setattr(server, "open_json_playbook_registry", lambda *a, **k: pytest.fail("no direct registry"))
    monkeypatch.setattr(server, "_governed_execute", lambda *a, **k: pytest.fail("no direct execution"))
    return app, calls


@pytest.mark.parametrize("operation,arguments", [
    ("activate", {"playbook_id": "activity", "version": "1.0", "expected_fingerprint": "a" * 64}),
    ("retire", {"playbook_id": "activity"}),
    ("promote", {"playbook_id": "activity", "version": "1.0", "duration_seconds": 600}),
    ("revoke_promotion", {"approval_id": "exact-approval", "reason": "owner_revoked"}),
    ("promote_and_activate", {"playbook_id": "activity", "version": "1.0", "duration_seconds": 1800}),
])
def test_existing_generic_surface_requests_same_workflow(surface, operation, arguments):
    _, calls = surface
    result = server.execute_governed_capability(CAPABILITY, {"operation": operation, **arguments})
    assert result["status"] == "awaiting_approval"
    assert result["registry_changed"] is result["promotion_changed"] is False
    assert calls == [(operation, arguments)]


def test_existing_lifecycle_wrappers_use_the_same_signed_request(surface):
    _, calls = surface
    assert server.activate_json_playbook("activity", "1.0")["status"] == "awaiting_approval"
    assert server.retire_json_playbook("activity")["status"] == "awaiting_approval"
    assert calls == [("activate", {"playbook_id": "activity", "version": "1.0", "expected_fingerprint": None}),
                     ("retire", {"playbook_id": "activity"})]


@pytest.mark.parametrize("arguments", [
    None, [], {"operation": []}, {"operation": "other"},
    {"operation": "activate", "playbook_id": "activity"},
    {"operation": "activate", "playbook_id": "activity", "version": "1.0", "explicit_approval": True},
    {"operation": "activate", "playbook_id": "activity", "version": "1.0", "signed_context": {}},
    {"operation": "activate", "playbook_id": "activity", "version": "1.0", "before": {}},
    {"operation": "activate", "playbook_id": "activity", "version": "1.0", "expected_fingerprint": "bad"},
    {"operation": "activate", "playbook_id": "*", "version": "1.0"},
    {"operation": "retire", "playbook_id": "activity", "version": "1.0"},
    {"operation": "promote", "playbook_id": "activity", "version": "1.0", "duration_seconds": True},
    {"operation": "promote", "playbook_id": "activity", "version": "1.0", "duration_seconds": 0},
    {"operation": "promote", "playbook_id": "activity", "version": "1.0", "duration_seconds": 86401},
    {"operation": "revoke_promotion", "approval_id": "exact", "reason": "bad\nreason"},
])
def test_untrusted_control_fields_and_invalid_material_never_reach_workflow(surface, arguments):
    _, calls = surface
    assert server.execute_governed_capability(CAPABILITY, arguments)["status"] == "rejected"
    assert calls == []


def test_owner_authentication_precedes_access_to_runtime(monkeypatch):
    def deny():
        raise PermissionError("AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED")
    monkeypatch.setattr(server, "_authority_admin_owner", deny)
    monkeypatch.setattr(server, "_runtime", lambda: pytest.fail("must authenticate first"))
    for action in (
        lambda: server.execute_governed_capability(CAPABILITY, {"operation": "retire", "playbook_id": "activity"}),
        lambda: server.activate_json_playbook("activity", "1.0"),
        lambda: server.retire_json_playbook("activity"),
    ):
        assert action()["error_code"] == "AUTHORITY_GRANT_ADMIN_OWNER_REQUIRED"


def test_unenrolled_or_cross_organization_request_has_no_fallback(surface):
    app, calls = surface
    app.json_playbook_admin_workflow.principal.organization_id = "other"
    assert server.retire_json_playbook("activity")["error_code"] == "JSON_ADMIN_OWNER_ORGANIZATION_MISMATCH"
    app.json_playbook_admin_workflow = None
    assert server.activate_json_playbook("activity", "1.0")["error_code"] == "JSON_ADMIN_TEAMS_ENROLLMENT_NOT_INSTALLED"
    assert server.retire_json_playbook("activity")["error_code"] == "JSON_ADMIN_TEAMS_ENROLLMENT_NOT_INSTALLED"
    assert calls == []


def test_real_mcp_combined_request_waits_for_original_signed_decision_before_store_changes(tmp_path, monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "runtime_service/tests"))
    from test_json_playbook_admin import environment, approve, PLAYBOOK, VERSION
    env = environment(tmp_path)
    monkeypatch.setattr(server, "_runtime", lambda: SimpleNamespace(json_playbook_admin_workflow=env.workflow))
    monkeypatch.setattr(server, "_authority_admin_owner", lambda: ("approver-a", "org"))
    result = server.execute_governed_capability(CAPABILITY, {"operation": "promote_and_activate",
        "playbook_id": PLAYBOOK, "version": VERSION, "expected_fingerprint": env.document.fingerprint})
    assert result["status"] == "awaiting_approval" and len(env.delivery.requests) == 1, result
    assert env.json_registry.active(PLAYBOOK) is None and not env.promotions.list_all()
    approve(env, result)
    assert env.handler.requests.progress(result["approval_id"])["state"] == "completed"
    assert env.json_registry.active(PLAYBOOK).document.fingerprint == env.document.fingerprint
    assert len(env.promotions.list_all()) == 1
    result = server.retire_json_playbook(PLAYBOOK)
    assert env.json_registry.active(PLAYBOOK) is not None
    approve(env, result)
    assert env.json_registry.active(PLAYBOOK) is None


def test_mcp_health_uses_the_actual_cached_json_workflow(surface, monkeypatch):
    app, _ = surface
    state = {"status": "ready", "selection_status": "ready", "process_id": 42}
    app.json_playbook_admin_enrollment_readback = lambda: dict(state)
    monkeypatch.setattr(server, "_active_action_capabilities", lambda: [])
    monkeypatch.setattr(server, "build_runtime_application", lambda *a, **k: pytest.fail("must not recompose"))
    assert json.loads(asyncio.run(server.healthz(None)).body)["json_playbook_admin_enrollment"] == state
    state["selection_status"] = "unavailable"
    assert json.loads(asyncio.run(server.healthz(None)).body)["json_playbook_admin_enrollment"] == state


def test_actual_sdk_threaded_request_and_runtime_runner_use_same_path_bound_stores(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from dataclasses import replace
    from pathlib import Path
    from threading import get_ident
    try:
        from mcp.server.mcpserver.tools.base import Tool
    except ImportError:
        from mcp.server.fastmcp.tools.base import Tool
    from jason_runtime.http import RuntimeHttpApplication
    from jason_runtime.json_playbook_admin_stores import JsonAdminRegistry, JsonAdminPromotions
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "runtime_service/tests"))
    from test_json_playbook_admin import environment, approve, PLAYBOOK, VERSION
    env = environment(tmp_path)
    env.invoker = replace(env.invoker, registry=JsonAdminRegistry(env.json_registry.path),
        autonomy_store=JsonAdminPromotions(env.promotions.path))
    env.workflow = replace(env.workflow, invoker=env.invoker)
    env.executor.invoker = env.invoker
    env.handler.plan_runner.historical_readonly_receipt = env.invoker.historical_receipt
    env.handler.plan_runner.indeterminate_readback = env.invoker.readback
    app = RuntimeHttpApplication(SimpleNamespace(handle=lambda _: pytest.fail("no ingress")),
        json_playbook_admin_workflow=env.workflow)
    monkeypatch.setattr(server, "_runtime", lambda: app)
    threads = []
    def owner():
        threads.append(get_ident())
        return "approver-a", "org"
    monkeypatch.setattr(server, "_authority_admin_owner", owner)
    tool = Tool.from_function(server.execute_governed_capability)
    arguments = {"capability": CAPABILITY, "arguments": {"operation": "promote_and_activate",
        "playbook_id": PLAYBOOK, "version": VERSION}}
    main_thread = get_ident()
    # The real SDK invokes the synchronous tool through its own worker-thread port.
    # A separate caller thread also preserves this ownership test on older SDKs.
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(lambda: asyncio.run(tool.run(arguments, context=None))).result(timeout=10)
    assert threads and all(thread != main_thread for thread in threads)
    assert result["status"] == "awaiting_approval", result
    assert env.json_registry.active(PLAYBOOK) is None and not env.promotions.list_all()
    approve(env, result)
    assert env.handler.requests.progress(result["approval_id"])["state"] == "completed"
    assert env.json_registry.active(PLAYBOOK).document.fingerprint == env.document.fingerprint
    assert len(env.promotions.list_all()) == 1
    # Historical receipt readers may run on a later SDK worker, without reusing
    # the original issuing or executing SQLite connection or replaying a write.
    with ThreadPoolExecutor(max_workers=1) as pool:
        receipts = list(pool.map(env.invoker.historical_receipt, env.executor.calls))
    assert all(receipt is not None for receipt in receipts) and len(env.executor.calls) == 2
