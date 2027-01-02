import json
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from connectors.core.contracts import ConnectorTransportError
from jason_runtime.configured_reasoning import ConfiguredReasoningClient, WeeklyAllowanceReservation
from jason_runtime.support_repair_reasoning import (
    ReasoningDeferred, SupportRepairReasoningMaintenance, _request_id,
)


def config(path, backend="codex_subscription", enabled=True):
    value = {"enabled": enabled, "backend": backend, "retry_seconds": 60}
    if backend == "codex_subscription":
        value["weekly_budget"] = {"autonomous_percent": 30, "emergency_reserve_percent": 10}
    path.write_text(json.dumps(value))


def fake_reserver(clock):
    def reserve(_client, _request, _budget):
        now = int(clock())
        return WeeklyAllowanceReservation(
            observed_at=now, weekly_resets_at=now + 604800,
            short_resets_at=now + 18000, daily_resets_at=now + 86400,
            daily_autonomous_committed_bps=1, autonomous_committed_bps=1,
            weekly_committed_bps=1, short_committed_bps=1,
            request_weekly_bps=1, request_short_bps=1, included_only=True)
    return reserve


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
                                         now=lambda: clock[0],
                                         reserve_subscription=fake_reserver(lambda: clock[0]))

    with pytest.raises(ReasoningDeferred):
        build().complete()
    with pytest.raises(ReasoningDeferred):
        build().complete()
    assert subscription.complete.call_count == 1
    api.complete.assert_not_called()
    config(path, "openai_api")
    with pytest.raises(ReasoningDeferred):
        build().complete()
    api.complete.assert_not_called()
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
                                      now=lambda: clock[0],
                                      reserve_subscription=fake_reserver(lambda: clock[0]))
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
    import time
    route = module.compose_engineering_reasoner(local, spool=tmp_path, environment=env,
                                                reserve_subscription=fake_reserver(time.time))
    assert route.complete() == {"ok": True}
    assert route.completed_backend == "codex_subscription"
    local.complete.assert_not_called()
    factory.assert_called_once()



@pytest.mark.parametrize("live_recovery", [False, pytest.param(
    True, marks=pytest.mark.skip(
        reason="live recovery requires a trusted subscription reservation adapter"),
)])
def test_existing_worker_autonomously_recovers_validation_and_provider_pause(tmp_path, monkeypatch, live_recovery):
    """Exercise actual admission, durable spool, retry, tests, and PR boundary.

    The model responses and GitHub endpoint are controlled fixtures; no live
    provider requests, real support tickets, or production writes occur.
    """
    import importlib.util
    import subprocess
    import sys
    from pathlib import Path

    project = Path(__file__).resolve().parents[3]
    tools = project / "tools"
    monkeypatch.syspath_prepend(str(tools))
    spec = importlib.util.spec_from_file_location("jar_worker_fixture", tools / "support_repair_host_worker.py")
    host = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(host)
    gate = host.load_gate(project)
    repo = tmp_path / "repo"
    source = repo / "tools" / "fixture.py"
    test = repo / "tools" / "tests" / "test_fixture.py"
    test.parent.mkdir(parents=True)
    source.write_text("VALUE = 0\n")
    test.write_text("from fixture import VALUE\n\ndef test_value():\n    assert VALUE == 0\n")
    (repo / "SUPPORT.md").write_text(
        "| SUPPORT-OPS-999 | P1 | Open | Fixture | VALUE should be 2 | VALUE equals 2 |\n")
    policy = repo / "config" / "autonomous-repair-release-policy.json"
    policy.parent.mkdir()
    policy.write_text((project / "config" / policy.name).read_text())
    (repo / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()
    git("init", "-q", "-b", "repair/support-ops-999")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "test@example.invalid")
    git("add", ".")
    git("commit", "-qm", "baseline")
    git("update-ref", "refs/remotes/origin/main", git("rev-parse", "HEAD"))

    spool = tmp_path / "spool"
    monkeypatch.setattr(sys, "argv", ["worker", "--repo", str(repo), "--spool", str(spool), "--max-active", "1"])
    actual_run = host.run
    def fixture_run(args, **kwargs):
        if args[:2] == ["git", "fetch"]:
            return ""
        assert args[0] != "gh", "unexpected live GitHub operation"
        return actual_run(args, **kwargs)
    monkeypatch.setattr(host, "run", fixture_run)
    monkeypatch.setattr(host, "load_self_heal_incidents", lambda: [])
    monkeypatch.setattr(host, "open_support_issue_records", lambda _: {
        "SUPPORT-OPS-999": {"title": "P1 SUPPORT-OPS-999: Fixture", "priority": "unknown",
                            "issue_numbers": [999], "issue_count": 1}})
    monkeypatch.setattr(host, "open_prs", lambda _: [])
    monkeypatch.setattr(host, "load_gate", lambda _: gate)
    monkeypatch.setattr(host, "ensure_worktree", lambda *args: repo)
    published = []
    def fixture_publish(_repo, worktree, item, test_path):
        assert worktree == repo and item["id"] == "SUPPORT-OPS-999"
        assert test_path == "tools/tests/test_fixture.py"
        assert source.read_text() == "VALUE = 2\n"
        assert "assert VALUE == 2" in test.read_text()
        git("add", "--", "tools/fixture.py", test_path)
        git("commit", "-qm", "verified fixture repair")
        published.append(git("rev-parse", "HEAD"))
        return 123
    monkeypatch.setattr(host, "commit_and_pr", fixture_publish)

    test_path = "tools/tests/test_fixture.py"
    def edit_result(edits, tests):
        return {"summary": "fixture correction", "edits": edits, "test_paths": tests,
                "blocked_reason": None, "evidence_requests": []}
    model = Mock()
    model.complete.side_effect = [
        {"diagnosis": "VALUE is incorrect", "search_terms": ["fixture", "VALUE"], "blocked_reason": None},
        edit_result([
            {"path": "tools/fixture.py", "old_text": "VALUE = 0", "new_text": "VALUE = 1"},
            {"path": test_path, "old_text": "assert VALUE == 0", "new_text": "assert VALUE == 2"},
        ], [test_path]),
        ReasoningDeferred("fixture quota exhaustion"),
        edit_result([{"path": "tools/fixture.py", "old_text": "VALUE = 1", "new_text": "VALUE = 2"}], []),
    ]
    paid_api = Mock()
    settings = tmp_path / "settings.json"
    config(settings)
    live_client = None
    live_calls = []
    if live_recovery:
        import os
        from jason_runtime.configured_reasoning import compose_engineering_reasoner
        env = dict(os.environ)
        env["JASON_ENGINEERING_REASONING_CONFIG"] = str(settings)
        live_route = compose_engineering_reasoner(Mock(), spool=spool, environment=env)
        live_client = live_route.clients.get("codex_subscription")
        assert live_client is not None, "explicit live subscription provisioning required"
        actual_complete = live_client.complete
        def complete_once(**request):
            assert not live_calls, "one live inference request maximum"
            live_calls.append(True)
            return actual_complete(**request)
        live_client.complete = complete_once
    clock = [1000]
    phases = []
    # One start, repeated normal cycles, no interventions or manual stage changes.
    for cycle in range(12):
        assert host.main() == 0
        state = host.load_state(spool / "state.json")["items"]["SUPPORT-OPS-999"]
        phases.append(state["phase"])
        if state["phase"] == "pr_validating":
            break
        assert state["phase"] in {"diagnosing", "implementing"}, state
        # Reconstruct each cycle to prove durable state and pause across restart.
        backend = live_client if live_recovery and model.complete.call_count == 3 else model
        route = ConfiguredReasoningClient(settings, spool / "pause",
                                          {"codex_subscription": backend, "openai_api": paid_api},
                                          now=lambda: clock[0],
                                          reserve_subscription=(None if live_recovery else fake_reserver(lambda: clock[0])))
        maint = SupportRepairReasoningMaintenance(
            structured_client=route, spool=spool, interval_seconds=1,
            now=lambda: datetime.fromtimestamp(clock[0], tz=timezone.utc))
        processed = maint.tick()
        if live_recovery and live_calls and not processed:
            pytest.fail("live subscription correction deferred; no repeat attempt")
        clock[0] += 30
    assert phases[-1] == "pr_validating"
    assert phases[:3] == ["diagnosing", "implementing", "implementing"]
    assert len(published) == 1 and state["pr_number"] == 123
    assert state["proposal_retries"] == 1
    assert model.complete.call_count == (3 if live_recovery else 4)
    paid_api.complete.assert_not_called()
    assert "Existing changed regression tests are pinned" in model.complete.call_args.kwargs["system"]
    if live_recovery:
        assert len(live_calls) == 1
        receipts = [json.loads(p.read_text()) for p in (spool / "reasoning" / "responses").glob("*.json")]
        live_receipts = [r["reasoning_route"] for r in receipts if r.get("reasoning_route", {}).get("usage")]
        assert len(live_receipts) == 1, "exactly one live correction receipt required"
        assert live_receipts[0]["backend"] == "codex_subscription"
        print("LIVE_JAR_RECOVERY=" + json.dumps(live_receipts[0], sort_keys=True))
    assert len(list((spool / "reasoning" / "requests").glob("*.json"))) == 3
    assert len(list((spool / "reasoning" / "responses").glob("*.json"))) == 3
    assert git("status", "--porcelain") == ""


@pytest.mark.parametrize("kind,model", [
    ("search_plan", "qwen3.5:4b"), ("edit_plan", "qwen3.5:9b"),
    ("acceptance_review", "qwen3.5:4b"),
])
def test_local_role_selection(tmp_path, monkeypatch, kind, model):
    from jason_runtime import support_repair_reasoning as reasoning
    from orchestrator.ollama_reasoning import OllamaStructuredJsonClient
    from orchestrator.model_runtime_adapter import (
        ModelRuntimeAdapter, ollama_extended_generation_schema,
        validate_extended_local_result,
    )
    path = tmp_path / "config.json"
    settings = {"enabled": True, "backend": "local", "retry_seconds": 60,
                "role_models": {"search_plan": "qwen3.5:4b",
                                "edit_plan": "qwen3.5:9b",
                                "acceptance_review": "qwen3.5:4b"}}
    path.write_text(json.dumps(settings))
    local = ModelRuntimeAdapter(
        OllamaStructuredJsonClient(Mock(), "qwen3.5:4b",
                                   output_token_limit=4096, context_tokens=32768),
        ollama_extended_generation_schema, validate_extended_local_result)
    called = []
    def complete(self, **kwargs):
        called.append(self.model)
        return {"fixture": True}
    monkeypatch.setattr(ModelRuntimeAdapter, "complete", complete)
    hosted = Mock()
    route = ConfiguredReasoningClient(path, tmp_path / "pause",
                                      {"local": local, "openai_api": hosted})
    schemas = {"search_plan": reasoning._search_schema(),
               "edit_plan": reasoning._local_edit_schema(),
               "acceptance_review": reasoning._acceptance_schema()}
    assert route.complete(schema=schemas[kind]) == {"fixture": True}
    assert called == [model]
    assert route.completed_client.model == model
    assert route.completion_evidence()["configured_model"] == model
    assert local.model == "qwen3.5:4b"
    with pytest.raises(ReasoningDeferred):
        route.complete(schema={})
    assert route.completion_evidence() is None
    settings["role_models"][kind] = "unapproved"
    path.write_text(json.dumps(settings))
    with pytest.raises(ReasoningDeferred):
        route.complete(schema=schemas[kind])
    settings["role_models"][kind] = model
    settings["backend"] = "openai_api"
    path.write_text(json.dumps(settings))
    with pytest.raises(ReasoningDeferred):
        route.complete(schema=schemas[kind])
    assert called == [model]
    hosted.complete.assert_not_called()
