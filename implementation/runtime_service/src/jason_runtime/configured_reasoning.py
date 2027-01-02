"""Configuration-selected reasoning for the existing engineering request queue.

Opt-in pilot: provider clients must be composed from already authorized resources.
Changing this configuration never grants provider, deployment, or financial authority.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
import math
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Mapping

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from connectors.core.contracts import ConnectorTransportError
from orchestrator.model_runtime_adapter import (
    openai_structured_output_compatible_schema,
    openai_structured_output_restore_optional_values,
)
from jason_runtime.support_repair_reasoning import ReasoningDeferred, _atomic_json


_SHORT_WINDOW_MINUTES = 300
_WEEKLY_WINDOW_MINUTES = 10080


@dataclass(frozen=True)
class WeeklyAllowanceReservation:
    """Trusted, atomically committed upper bounds in provider allowance basis points.

    All totals include this request and other outstanding reservations. The
    provider adapter must retain the charge on unknown outcomes and prove
    included-only enforcement, not merely OAuth or an observed percentage.
    """
    observed_at: int
    weekly_resets_at: int
    short_resets_at: int
    daily_resets_at: int
    daily_autonomous_committed_bps: int
    autonomous_committed_bps: int
    weekly_committed_bps: int
    short_committed_bps: int
    request_weekly_bps: int
    request_short_bps: int
    included_only: bool

    def permits(self, *, now: float, autonomous_percent: int,
                emergency_reserve_percent: int, daily_autonomous_bps: int) -> bool:
        values = (self.observed_at, self.weekly_resets_at, self.short_resets_at,
                  self.autonomous_committed_bps, self.weekly_committed_bps,
                  self.short_committed_bps, self.request_weekly_bps,
                  self.request_short_bps, self.daily_resets_at, self.daily_autonomous_committed_bps,
                  autonomous_percent, emergency_reserve_percent, daily_autonomous_bps)
        if any(type(value) is not int for value in values):
            return False
        if type(now) not in (int, float) or not math.isfinite(now):
            return False
        return (
            self.included_only is True
            and 1 <= autonomous_percent <= 30
            and 10 <= emergency_reserve_percent <= 100 - autonomous_percent
            and 1 <= daily_autonomous_bps <= autonomous_percent * 100
            and 0 <= now - self.observed_at <= 60
            and self.observed_at < self.weekly_resets_at <= self.observed_at + _WEEKLY_WINDOW_MINUTES * 60
            and self.observed_at < self.short_resets_at <= self.observed_at + _SHORT_WINDOW_MINUTES * 60
            and self.observed_at < self.daily_resets_at <= self.observed_at + 86400
            and now < min(self.weekly_resets_at, self.short_resets_at, self.daily_resets_at)
            and self.request_weekly_bps <= self.daily_autonomous_committed_bps <= daily_autonomous_bps
            and self.daily_autonomous_committed_bps <= self.autonomous_committed_bps
            and 0 < self.request_weekly_bps <= self.autonomous_committed_bps
            <= autonomous_percent * 100
            and self.autonomous_committed_bps <= self.weekly_committed_bps
            <= (100 - emergency_reserve_percent) * 100
            and 0 < self.request_short_bps <= self.short_committed_bps <= 10000
        )


class ConfiguredReasoningClient:
    """Reload the selected route before each request; never fall back implicitly."""

    def __init__(self, config_path: Path, state_dir: Path, clients: Mapping[str, Any], *,
                 now=time.time, reserve_subscription=None):
        self.config_path = Path(config_path)
        self.state_dir = Path(state_dir)
        self.clients = dict(clients)
        self.now = now
        self.reserve_subscription = reserve_subscription
        self.completed_backend = None
        self.completed_client = None
        self.completed_seconds = None
        self.completed_reservation = None
        self.completed_configured_model = None

    def _role_client(self, config, request):
        """Select only a bounded local model for an exact existing contract."""
        from .support_repair_reasoning import _search_schema, _local_edit_schema, _acceptance_schema
        from orchestrator.model_runtime_adapter import (ModelRuntimeAdapter,
            ollama_extended_generation_schema, validate_extended_local_result)
        from orchestrator.ollama_reasoning import OllamaStructuredJsonClient
        roles = config["role_models"]
        schemas = {"search_plan": _search_schema(), "edit_plan": _local_edit_schema(),
                   "acceptance_review": _acceptance_schema()}
        kind = next((key for key, schema in schemas.items() if request.get("schema") == schema), None)
        adapter = self.clients.get("local")
        if (kind is None or not isinstance(adapter, ModelRuntimeAdapter)
                or adapter.schema_adapter is not ollama_extended_generation_schema
                or adapter.result_adapter is not validate_extended_local_result
                or not isinstance(adapter.client, OllamaStructuredJsonClient)
                or adapter.client.base_url.rstrip("/") != "http://jason-ollama:11434"
                or adapter.client.output_token_limit != 4096
                or adapter.client.context_tokens != 32768):
            raise ReasoningDeferred("local role route not provisioned")
        return replace(adapter, client=replace(adapter.client, model=roles[kind]))

    def complete(self, **request):
        self.completed_backend = None
        self.completed_client = None
        self.completed_seconds = None
        self.completed_reservation = None
        self.completed_configured_model = None
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
            if (not isinstance(config, dict)
                    or not {"enabled", "backend", "retry_seconds"} <= set(config)
                    or not set(config) <= {"enabled", "backend", "retry_seconds",
                                           "role_models", "weekly_budget"}
                    or type(config["enabled"]) is not bool
                    or config["backend"] not in {"local", "openai_api", "codex_subscription"}
                    or type(config["retry_seconds"]) is not int
                    or not 60 <= config["retry_seconds"] <= 86400):
                raise ValueError("invalid engineering reasoning settings")
            if config["backend"] == "openai_api":
                raise ValueError("paid API execution requires separate authorization")
            if config["backend"] == "codex_subscription" and "weekly_budget" not in config:
                raise ValueError("subscription budget required")
            if "weekly_budget" in config:
                budget = config["weekly_budget"]
                if (not isinstance(budget, dict)
                        or not {"autonomous_percent", "emergency_reserve_percent"} <= set(budget)
                        or not set(budget) <= {"autonomous_percent", "emergency_reserve_percent", "daily_autonomous_bps"}
                        or any(type(value) is not int for value in budget.values())
                        or not 1 <= budget["autonomous_percent"] <= 30
                        or not 10 <= budget["emergency_reserve_percent"]
                        <= 100 - budget["autonomous_percent"]
                        or config["backend"] == "openai_api"):
                    raise ValueError("invalid weekly subscription budget")
                budget.setdefault("daily_autonomous_bps", budget["autonomous_percent"] * 100 // 7)
                if not 1 <= budget["daily_autonomous_bps"] <= budget["autonomous_percent"] * 100:
                    raise ValueError("invalid daily subscription budget")
            if "role_models" in config:
                roles = config["role_models"]
                if (config["backend"] != "local" or not isinstance(roles, dict)
                        or set(roles) != {"search_plan", "edit_plan", "acceptance_review"}
                        or any(model not in ("qwen3.5:4b", "qwen3.5:9b") for model in roles.values())):
                    raise ValueError("invalid local role settings")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ReasoningDeferred("invalid reasoning configuration") from exc
        backend = config["backend"]
        if not config["enabled"] or self.clients.get(backend) is None:
            raise ReasoningDeferred("configured route disabled or not authorized")
        selected = self._role_client(config, request) if "role_models" in config else self.clients[backend]
        pause_path = self.state_dir / (backend + ".json")
        try:
            if pause_path.exists():
                pause = json.loads(pause_path.read_text(encoding="utf-8"))
                retry_at = pause["retry_at"]
                if type(retry_at) not in {int, float} or not math.isfinite(retry_at):
                    raise ValueError("invalid retry timestamp")
                if retry_at > self.now():
                    raise ReasoningDeferred("configured route cooling down")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ReasoningDeferred("invalid provider pause state") from exc
        # Local inference does not consume the ChatGPT subscription allowance.
        # The configured limit is policy, not authority to spend: the separately
        # provisioned adapter must make an atomic, durable reservation bound to
        # this exact request and guarantee no credits or metered API overflow.
        # Never call a model to discover whether it can be called for free.
        reservation = None
        if "weekly_budget" in config and backend == "codex_subscription":
            if self.reserve_subscription is None:
                raise ReasoningDeferred("weekly allowance reservation unavailable")
            try:
                reservation = self.reserve_subscription(selected, request, dict(config["weekly_budget"]))
                allowed = (type(reservation) is WeeklyAllowanceReservation
                           and reservation.permits(now=self.now(), **config["weekly_budget"]))
            except Exception as exc:
                raise ReasoningDeferred("weekly allowance reservation unavailable") from exc
            if not allowed:
                raise ReasoningDeferred("weekly allowance or included-only protection unavailable")
        started = time.monotonic()
        try:
            result = selected.complete(**request)
        except (ConnectorTransportError, ReasoningDeferred) as exc:
            delay = config["retry_seconds"]
            if isinstance(exc, ConnectorTransportError):
                delay = max(delay, exc.retry_after_seconds or 0)
            _atomic_json(pause_path, {"retry_at": self.now() + delay,
                                     "reason": "provider_unavailable"})
            raise ReasoningDeferred("configured provider unavailable") from exc
        pause_path.unlink(missing_ok=True)
        self.completed_backend = backend
        self.completed_client = selected
        if "role_models" in config:
            self.completed_configured_model = selected.model
        self.completed_reservation = reservation
        self.completed_seconds = round(time.monotonic() - started, 3)
        return result

    def completion_evidence(self):
        if self.completed_backend is None:
            return None
        evidence = {"backend": self.completed_backend,
                    "duration_seconds": self.completed_seconds}
        if self.completed_configured_model is not None:
            # Configured tag, not attestation of the served model digest.
            evidence["configured_model"] = self.completed_configured_model
        if self.completed_reservation is not None:
            evidence["weekly_allowance"] = asdict(self.completed_reservation)
        if isinstance(self.completed_client, CodexSubscriptionClient):
            evidence["usage"] = dict(self.completed_client.last_usage)
        return evidence


def _codex_allowance_readback(result: Mapping[str, Any], *, now: int):
    """Normalize a provider rate-limit read, never a spending reservation."""
    try:
        if type(now) is not int or not isinstance(result, dict):
            raise ValueError("invalid readback")
        bucket = result["rateLimits"]
        buckets = result.get("rateLimitsByLimitId")
        if buckets is not None:
            if not isinstance(buckets, dict) or buckets.get("codex") != bucket:
                raise ValueError("ambiguous Codex bucket")
        if not isinstance(bucket, dict) or bucket.get("limitId") != "codex":
            raise ValueError("unknown allowance bucket")
        windows = {}
        for name in ("primary", "secondary"):
            window = bucket[name]
            duration = window["windowDurationMins"]
            used = window["usedPercent"]
            resets = window["resetsAt"]
            if (type(duration) is not int or duration not in (_SHORT_WINDOW_MINUTES, _WEEKLY_WINDOW_MINUTES)
                    or duration in windows or type(used) is not int
                    or not 0 <= used <= 100 or type(resets) is not int
                    or not now < resets <= now + duration * 60):
                raise ValueError("invalid allowance window")
            windows[duration] = (used, resets)
        short_used, short_reset = windows[_SHORT_WINDOW_MINUTES]
        weekly_used, weekly_reset = windows[_WEEKLY_WINDOW_MINUTES]
        credits = bucket.get("credits")
        credit_status = "unknown"
        if isinstance(credits, dict):
            if credits.get("unlimited") is True or credits.get("hasCredits") is True:
                credit_status = "available"
            elif credits.get("unlimited") is False and credits.get("hasCredits") is False:
                credit_status = "none_reported"
        reached = bucket.get("rateLimitReachedType")
        return {"observed_at": now, "weekly_used_percent": weekly_used,
                "weekly_resets_at": weekly_reset, "short_used_percent": short_used,
                "short_resets_at": short_reset, "workspace_credit_status": credit_status,
                "provider_limit_reached": reached is not None,
                "dispatch_authorized": False}
    except (KeyError, TypeError, ValueError) as exc:
        raise ReasoningDeferred("provider allowance readback invalid or unavailable") from exc


class CodexSubscriptionClient:
    """Use the official CLI as a reasoning-only client, not a shell executor."""

    def __init__(self, *, executable: Path, auth_home: Path, scratch: Path,
                 timeout_seconds: int, model: str | None = None, run=subprocess.run):
        self.executable = str(Path(executable).resolve(strict=True))
        self.auth_home = Path(auth_home).resolve(strict=True)
        self.scratch = Path(scratch).resolve(strict=True)
        if type(timeout_seconds) is not int or not 5 <= timeout_seconds <= 300:
            raise ValueError("invalid Codex timeout")
        self.timeout_seconds = timeout_seconds
        self.model = model
        self.run = run
        self.last_usage = {}

    def read_allowance(self):
        """Read the documented app-server account limits; never start a turn.

        Diagnostic only; no per-request upper bound, atomic reservation or
        provider-enforced credit prohibition is implied by the result.
        """
        with tempfile.TemporaryDirectory(dir=self.scratch) as directory:
            env = {"PATH": "/usr/bin:/bin", "HOME": directory,
                   "CODEX_HOME": str(self.auth_home), "LANG": "C.UTF-8"}
            try:
                with subprocess.Popen(
                    ["/usr/bin/timeout", "--kill-after=2s", "10", self.executable,
                     "app-server", "--listen", "stdio://", "-c", "analytics.enabled=false"],
                    cwd=directory, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, start_new_session=True,
                ) as process:
                    def send(message):
                        process.stdin.write((json.dumps(message) + "\n").encode())
                        process.stdin.flush()

                    def response(identifier):
                        # Bound both response size and unsolicited notifications.
                        for _ in range(32):
                            line = process.stdout.readline(65537)
                            if not line or len(line) > 65536 or not line.endswith(b"\n"):
                                raise ValueError("invalid or missing app-server response")
                            message = json.loads(line)
                            if not isinstance(message, dict):
                                raise ValueError("invalid app-server response")
                            if "id" not in message and isinstance(message.get("method"), str):
                                continue
                            if (type(message.get("id")) is not int or message["id"] != identifier
                                    or "error" in message or not isinstance(message.get("result"), dict)):
                                raise ValueError("unexpected app-server response")
                            return message["result"]
                        raise ValueError("app-server response not received")

                    try:
                        send({"id": 0, "method": "initialize",
                              "params": {"clientInfo": {"name": "jason_allowance_readback",
                                                         "version": "1.0"}}})
                        response(0)
                        send({"method": "initialized"})
                        send({"id": 1, "method": "account/read",
                              "params": {"refreshToken": False}})
                        account = response(1).get("account")
                        if not isinstance(account, dict) or account.get("type") != "chatgpt":
                            raise ValueError("subscription authentication unavailable")
                        send({"id": 2, "method": "account/rateLimits/read"})
                        result = response(2)
                        return _codex_allowance_readback(result, now=int(time.time()))
                    finally:
                        # Stop the disposable read process, not the installed service.
                        process.stdin.close()
                        try:
                            process.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            try:
                                os.killpg(process.pid, signal.SIGKILL)
                            except ProcessLookupError:
                                pass
                            process.wait(timeout=2)
            except (OSError, ValueError, TypeError, subprocess.TimeoutExpired) as exc:
                raise ReasoningDeferred("Codex allowance readback unavailable") from exc

    def complete(self, *, system, user, schema, max_output_tokens=160):
        self.last_usage = {}
        with tempfile.TemporaryDirectory(dir=self.scratch) as directory:
            root = Path(directory)
            # No inherited API key or production/provider credentials.
            env = {"PATH": "/usr/bin:/bin", "HOME": directory,
                   "CODEX_HOME": str(self.auth_home), "LANG": "C.UTF-8"}
            def invoke(args, *, prompt=None, timeout):
                try:
                    return self.run(
                        ["/usr/bin/timeout", "--kill-after=5s", str(timeout),
                         self.executable, *args], cwd=root, env=env,
                        input=prompt, stdin=subprocess.DEVNULL if prompt is None else None,
                        capture_output=True, text=True, timeout=timeout + 10, check=False,
                    )
                except (OSError, subprocess.TimeoutExpired) as exc:
                    raise ReasoningDeferred("Codex unavailable") from exc

            auth = invoke(["login", "status"], timeout=10)
            if auth.returncode or "Logged in using ChatGPT" not in auth.stdout + auth.stderr:
                raise ReasoningDeferred("ChatGPT subscription authentication unavailable")

            schema_path = root / "schema.json"
            schema_path.write_text(json.dumps(openai_structured_output_compatible_schema(schema)),
                                   encoding="utf-8")
            output = root / "result.json"
            args = ["exec", "--sandbox", "read-only", "--skip-git-repo-check",
                    "--ignore-user-config", "--ephemeral", "--color", "never", "--json",
                    "--disable", "shell_tool", "--disable", "unified_exec",
                    "--disable", "apps", "--disable", "plugins",
                    "-c", 'web_search="disabled"', "--output-schema", str(schema_path),
                    "--output-last-message", str(output)]
            if self.model:
                args += ["--model", self.model]
            args += ["-"]
            prompt = (system + "\nUse only the supplied evidence. Do not call tools. "
                      + f"Keep the response within approximately {max_output_tokens} tokens.\n\n"
                      + user)
            completed = invoke(args, prompt=prompt, timeout=self.timeout_seconds)
            if completed.returncode:
                raise ReasoningDeferred("Codex request unavailable")
            try:
                events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
                if (not any(e.get("type") == "turn.completed" for e in events)
                        or any(e.get("type") in {"error", "turn.failed"} for e in events)
                        or any(e.get("item", {}).get("type") not in {"agent_message", "reasoning"}
                               for e in events if "item" in e)):
                    raise ValueError("unexpected Codex event")
                result = json.loads(output.read_text(encoding="utf-8"))
                result = openai_structured_output_restore_optional_values(result, schema)
                Draft202012Validator(schema).validate(result)
                for event in events:
                    if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
                        self.last_usage = {
                            key: value for key, value in event["usage"].items()
                            if key in {"input_tokens", "cached_input_tokens",
                                       "cache_write_input_tokens", "output_tokens",
                                       "reasoning_output_tokens"}
                            and type(value) is int and value >= 0
                        }
            except (OSError, ValueError, TypeError, AttributeError, ValidationError) as exc:
                raise ReasoningDeferred("Codex response unavailable or invalid") from exc
            return result


def compose_engineering_reasoner(local_client, *, spool: Path, environment: Mapping[str, str],
                                api_client=None, reserve_subscription=None):
    """Opt into JAR in the existing maintenance loop, with separately provisioned routes.

    No configuration path means the unchanged local-only production route.
    The selection file cannot authorize an unprovisioned backend.
    """
    config_path = environment.get("JASON_ENGINEERING_REASONING_CONFIG", "").strip()
    if not config_path:
        return local_client
    clients = {"local": local_client}
    if api_client is not None:
        clients["openai_api"] = api_client
    bindings = [environment.get(name, "").strip() for name in (
        "JASON_ENGINEERING_CODEX_EXECUTABLE",
        "JASON_ENGINEERING_CODEX_AUTH_HOME",
        "JASON_ENGINEERING_CODEX_SCRATCH",
    )]
    if all(bindings):
        try:
            clients["codex_subscription"] = CodexSubscriptionClient(
                executable=Path(bindings[0]), auth_home=Path(bindings[1]),
                scratch=Path(bindings[2]), timeout_seconds=int(environment.get(
                    "JASON_ENGINEERING_CODEX_TIMEOUT_SECONDS", "120")),
                model=environment.get("JASON_ENGINEERING_CODEX_MODEL") or None,
            )
        except (OSError, ValueError):
            # Unavailable provisioning must not enable an alternative billing route.
            pass
    return ConfiguredReasoningClient(Path(config_path), spool / "reasoning" / "provider-pause", clients,
                                     reserve_subscription=reserve_subscription)

