import json
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from connectors.core.contracts import ConnectorTransportError
from jason_runtime.configured_reasoning import ConfiguredReasoningClient
from jason_runtime.support_repair_reasoning import (
    ReasoningDeferred, SupportRepairReasoningMaintenance, _request_id,
)


def config(path, backend="codex_subscription", enabled=True):
    path.write_text(json.dumps({"enabled": enabled, "backend": backend,
                                "retry_seconds": 60}))


def test_configuration_switch_pause_resume_and_restart(tmp_path):
    path = tmp_path / "config.json"
    config(path)
    clock = [1000]
    subscription = Mock()
    subscription.complete.side_effect = [
        ConnectorTransportError("quota", status_code=429, retry_after_seconds=120),
        {"ok": "subscription"},
    ]
    api = Mock()
    api.complete.return_value = {"ok": "api"}
    clients = {"codex_subscription": subscription, "openai_api": api}
    def build():
        return ConfiguredReasoningClient(path, tmp_path / "pause", clients,
                                         now=lambda: clock[0])

    with pytest.raises(ReasoningDeferred):
        build().complete()
    with pytest.raises(ReasoningDeferred):
        build().complete()
    assert subscription.complete.call_count == 1
    api.complete.assert_not_called()
    config(path, "openai_api")
    assert build().complete() == {"ok": "api"}
    config(path)
    clock[0] += 119
    with pytest.raises(ReasoningDeferred):
        build().complete()
    clock[0] += 1
    assert build().complete() == {"ok": "subscription"}
    assert subscription.complete.call_count == 2


def test_configuration_cannot_enable_an_unprovided_backend(tmp_path):
    path = tmp_path / "config.json"
    config(path, "openai_api")
    subscription = Mock()
    client = ConfiguredReasoningClient(path, tmp_path / "pause",
                                      {"codex_subscription": subscription})
    with pytest.raises(ReasoningDeferred):
        client.complete()
    config(path, enabled=False)
    with pytest.raises(ReasoningDeferred):
        client.complete()
    path.write_text('{"enabled": true, "backend": "unknown"}')
    with pytest.raises(ReasoningDeferred):
        client.complete()
    subscription.complete.assert_not_called()


def test_existing_queue_remains_pending_then_resumes(tmp_path):
    path = tmp_path / "config.json"
    config(path)
    clock = [1000]
    subscription = Mock()
    subscription.complete.side_effect = [
        ReasoningDeferred("quota"),
        {"diagnosis": "fixture", "search_terms": ["fixture"], "blocked_reason": None},
    ]
    fallback = Mock()
    route = ConfiguredReasoningClient(path, tmp_path / "pause",
                                      {"codex_subscription": subscription},
                                      now=lambda: clock[0])
    spool = tmp_path / "spool"
    request = {"kind": "search_plan", "support_item": "SUPPORT-OPS-999",
               "title": "Fixture", "evidence": "Observed failure",
               "acceptance": "Regression passes", "context": {}}
    request["request_id"] = _request_id(request)
    requests = spool / "reasoning" / "requests"
    requests.mkdir(parents=True)
    filename = request["request_id"] + ".json"
    (requests / filename).write_text(json.dumps(request))
    worker = SupportRepairReasoningMaintenance(
        structured_client=route, fallback_structured_client=fallback,
        spool=spool, interval_seconds=1,
        now=lambda: datetime.fromtimestamp(clock[0], tz=timezone.utc))
    response = spool / "reasoning" / "responses" / filename
    assert worker.tick() is False
    assert not response.exists()
    clock[0] += 1
    assert worker.tick() is False
    assert subscription.complete.call_count == 1
    clock[0] += 59
    assert worker.tick() is True
    receipt = json.loads(response.read_text())
    assert receipt["status"] == "succeeded"
    assert receipt["reasoning_route"]["backend"] == "codex_subscription"
    assert receipt["reasoning_route"]["duration_seconds"] >= 0
    assert worker.tick() is False
    assert subscription.complete.call_count == 2
    fallback.complete.assert_not_called()


def test_subscription_client_rejects_api_auth_before_inference(tmp_path):
    from jason_runtime.configured_reasoning import CodexSubscriptionClient
    executable = tmp_path / "codex"
    executable.touch()
    auth_home = tmp_path / "auth"
    auth_home.mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    runner = Mock()
    runner.return_value = Mock(returncode=0, stdout="Logged in using API key", stderr="")
    client = CodexSubscriptionClient(executable=executable, auth_home=auth_home,
                                     scratch=scratch, timeout_seconds=30, run=runner)
    with pytest.raises(ReasoningDeferred):
        client.complete(system="test", user="test", schema={"type": "object"})
    assert runner.call_count == 1
    assert "OPENAI_API_KEY" not in runner.call_args.kwargs["env"]


def test_subscription_client_structured_result_and_tool_rejection(tmp_path):
    from pathlib import Path
    from subprocess import CompletedProcess
    from jason_runtime.configured_reasoning import CodexSubscriptionClient

    executable = tmp_path / "codex"
    executable.touch()
    auth_home = tmp_path / "auth"
    auth_home.mkdir()
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    kind = ["agent_message"]

    def run(args, **kwargs):
        assert "OPENAI_API_KEY" not in kwargs["env"]
        if "login" in args:
            return CompletedProcess(args, 0, "Logged in using ChatGPT", "")
        assert "read-only" in args
        output = Path(args[args.index("--output-last-message") + 1])
        output.write_text('{"ok":true}')
        events = [{"type": "item.completed", "item": {"type": kind[0]}},
                  {"type": "turn.completed", "usage": {
                      "input_tokens": 12, "output_tokens": 4, "unknown": 2}}]
        return CompletedProcess(args, 0, "\n".join(map(json.dumps, events)), "")

    client = CodexSubscriptionClient(executable=executable, auth_home=auth_home,
                                     scratch=scratch, timeout_seconds=30, run=run)
    schema = {"type": "object", "required": ["ok"],
              "properties": {"ok": {"type": "boolean"}}, "additionalProperties": False}
    assert client.complete(system="test", user="test", schema=schema) == {"ok": True}
    assert client.last_usage == {"input_tokens": 12, "output_tokens": 4}
    kind[0] = "command_execution"
    with pytest.raises(ReasoningDeferred):
        client.complete(system="test", user="test", schema=schema)


def test_corrupt_pause_fails_closed(tmp_path):
    path = tmp_path / "config.json"
    config(path)
    state_dir = tmp_path / "pause"
    state_dir.mkdir()
    (state_dir / "codex_subscription.json").write_text('{"retry_at": "NaN"}')
    subscription = Mock()
    client = ConfiguredReasoningClient(path, state_dir, {"codex_subscription": subscription})
    with pytest.raises(ReasoningDeferred):
        client.complete()
    subscription.complete.assert_not_called()


def test_composition_preserves_default_and_refuses_unprovisioned_route(tmp_path):
    from jason_runtime.configured_reasoning import compose_engineering_reasoner

    local = Mock()
    assert compose_engineering_reasoner(local, spool=tmp_path, environment={}) is local
    path = tmp_path / "config.json"
    config(path)
    env = {"JASON_ENGINEERING_REASONING_CONFIG": str(path)}
    route = compose_engineering_reasoner(local, spool=tmp_path, environment=env)
    with pytest.raises(ReasoningDeferred):
        route.complete()
    local.complete.assert_not_called()
    config(path, "local")
    local.complete.return_value = {"ok": True}
    assert route.complete() == {"ok": True}
    assert route.completed_backend == "local"
    assert route.completed_client is local
    config(path, "openai_api")
    with pytest.raises(ReasoningDeferred):
        route.complete()
    assert route.completed_backend is None
    assert route.completed_client is None


def test_composition_provisions_subscription_route_without_paid_fallback(tmp_path, monkeypatch):
    from jason_runtime import configured_reasoning as module

    local = Mock()
    subscription = Mock()
    subscription.complete.return_value = {"ok": True}
    factory = Mock(return_value=subscription)
    monkeypatch.setattr(module, "CodexSubscriptionClient", factory)
    path = tmp_path / "config.json"
    config(path)
    env = {
        "JASON_ENGINEERING_REASONING_CONFIG": str(path),
        "JASON_ENGINEERING_CODEX_EXECUTABLE": str(tmp_path / "codex"),
        "JASON_ENGINEERING_CODEX_AUTH_HOME": str(tmp_path / "auth"),
        "JASON_ENGINEERING_CODEX_SCRATCH": str(tmp_path / "scratch"),
    }
    route = module.compose_engineering_reasoner(local, spool=tmp_path, environment=env)
    assert route.complete() == {"ok": True}
    assert route.completed_backend == "codex_subscription"
    local.complete.assert_not_called()
    factory.assert_called_once()
