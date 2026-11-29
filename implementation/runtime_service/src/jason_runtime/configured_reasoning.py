"""Configuration-selected reasoning for the existing engineering request queue.

Opt-in pilot: provider clients must be composed from already authorized resources.
Changing this configuration never grants provider, deployment, or financial authority.
"""
from __future__ import annotations

import json
import math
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


class ConfiguredReasoningClient:
    """Reload the selected route before each request; never fall back implicitly."""

    def __init__(self, config_path: Path, state_dir: Path, clients: Mapping[str, Any], *, now=time.time):
        self.config_path = Path(config_path)
        self.state_dir = Path(state_dir)
        self.clients = dict(clients)
        self.now = now

    def complete(self, **request):
        try:
            config = json.loads(self.config_path.read_text(encoding="utf-8"))
            if (not isinstance(config, dict)
                    or set(config) != {"enabled", "backend", "retry_seconds"}
                    or type(config["enabled"]) is not bool
                    or config["backend"] not in {"local", "openai_api", "codex_subscription"}
                    or type(config["retry_seconds"]) is not int
                    or not 60 <= config["retry_seconds"] <= 86400):
                raise ValueError("invalid engineering reasoning settings")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ReasoningDeferred("invalid reasoning configuration") from exc
        backend = config["backend"]
        if not config["enabled"] or self.clients.get(backend) is None:
            raise ReasoningDeferred("configured route disabled or not authorized")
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
        try:
            result = self.clients[backend].complete(**request)
        except (ConnectorTransportError, ReasoningDeferred) as exc:
            delay = config["retry_seconds"]
            if isinstance(exc, ConnectorTransportError):
                delay = max(delay, exc.retry_after_seconds or 0)
            _atomic_json(pause_path, {"retry_at": self.now() + delay,
                                     "reason": "provider_unavailable"})
            raise ReasoningDeferred("configured provider unavailable") from exc
        pause_path.unlink(missing_ok=True)
        return result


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

    def complete(self, *, system, user, schema, max_output_tokens=160):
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
            except (OSError, ValueError, TypeError, AttributeError, ValidationError) as exc:
                raise ReasoningDeferred("Codex response unavailable or invalid") from exc
            return result
