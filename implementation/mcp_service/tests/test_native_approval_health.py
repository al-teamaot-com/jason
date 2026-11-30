"""MCP health reads the retained application used by ordinary tools."""
import asyncio
from functools import lru_cache
import json
from types import SimpleNamespace

import pytest
from jason_mcp import server


def test_health_uses_and_warms_only_the_single_retained_runtime(monkeypatch):
    composed = []
    state = {"status": "ready", "workflow_ready": True,
             "loaded_source_sha": "a" * 40, "loaded_contracts": [["release.production.native.promote", "2.0.0"]]}
    app = SimpleNamespace(native_approval_readback=lambda: dict(state))
    @lru_cache(maxsize=1)
    def retained():
        composed.append(app)
        return app
    monkeypatch.setattr(server, "_runtime", retained)
    monkeypatch.setattr(server, "_active_action_capabilities", lambda: [])
    monkeypatch.setattr(server, "build_runtime_application", lambda *a, **k: pytest.fail("no separate composition"))
    assert json.loads(asyncio.run(server.healthz(None)).body)["native_approval"] == state
    assert server._runtime() is app and composed == [app]
    state["status"] = "drifted"
    state["workflow_ready"] = False
    assert json.loads(asyncio.run(server.healthz(None)).body)["native_approval"] == state
    assert composed == [app]
