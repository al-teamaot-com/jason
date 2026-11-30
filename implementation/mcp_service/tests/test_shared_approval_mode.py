"""Configured shared request routes fail closed without disabling other verified channels."""

from types import SimpleNamespace
import pytest
from jason_mcp import server


@pytest.mark.parametrize("mode,expected", [("off", False), ("enforced", True)])
def test_configured_request_route_uses_existing_mode(monkeypatch, mode, expected):
    monkeypatch.setenv("JASON_UNIVERSAL_APPROVAL_MODE", mode)
    assert server._shared_teams_required() is expected


def test_composed_request_handler_never_falls_back_to_caller_approval(monkeypatch):
    monkeypatch.setenv("JASON_UNIVERSAL_APPROVAL_MODE", "off")
    assert server._shared_teams_required(
        SimpleNamespace(universal_approval_handler=object()))


def test_invalid_request_mode_fails_closed(monkeypatch):
    monkeypatch.setenv("JASON_UNIVERSAL_APPROVAL_MODE", "invalid")
    with pytest.raises(PermissionError):
        server._shared_teams_required()
