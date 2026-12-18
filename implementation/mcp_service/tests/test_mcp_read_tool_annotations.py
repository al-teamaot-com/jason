"""MCP catalog classification is advisory; Jason authorization stays authoritative."""

import asyncio

import pytest

from jason_mcp import server


# Deliberate allowlist for the initial repair. Additional tools remain
# conservatively classified until their full behavior has been reviewed.
READ_TOOLS = {
    "jason_mcp_status": False,
    "discover_capabilities": False,
    "execute_read_capability": True,
}


def test_sdk_tool_catalog_publishes_only_reviewed_read_annotations():
    tools = asyncio.run(server.mcp.list_tools())
    catalog = {
        tool.name: tool.model_dump(by_alias=True, exclude_none=True)
        for tool in tools
    }

    read_tools = {
        name
        for name, tool in catalog.items()
        if (tool.get("annotations") or {}).get("readOnlyHint") is True
    }
    assert read_tools == set(READ_TOOLS)
    for name, open_world in READ_TOOLS.items():
        annotations = catalog[name]["annotations"]
        assert annotations["readOnlyHint"] is True
        assert annotations["destructiveHint"] is False
        assert annotations["openWorldHint"] is open_world

    # These mixed/mutating tools must not acquire read-only treatment.
    for name in (
        "execute_governed_capability",
        "approve_release_candidate",
        "workflow_approval",
        "grant_exact_authority",
        "revoke_exact_authority_grant",
        "stage_json_playbook",
        "process_procurement_invoice",
    ):
        assert (catalog[name].get("annotations") or {}).get("readOnlyHint") is not True


@pytest.mark.parametrize("capability", ["service.ticket.update", "not.registered"])
def test_annotated_read_tool_still_rejects_write_or_unknown_capability(
    monkeypatch, capability
):
    monkeypatch.setattr(
        server,
        "_discoverable_capabilities",
        lambda: [
            {"capability": "service.ticket.read", "read_only": True},
            {"capability": "service.ticket.update", "read_only": False},
        ],
    )
    monkeypatch.setattr(
        server,
        "_governed_read",
        lambda **kwargs: pytest.fail("write or unknown capability reached read execution"),
    )
    tool = server.mcp._tool_manager.get_tool("execute_read_capability")
    result = asyncio.run(
        tool.run({"capability": capability, "arguments": {}}, context=None)
    )
    assert result["status"] == "rejected"
    assert result["error_code"] == "capability_not_active_read_only"
