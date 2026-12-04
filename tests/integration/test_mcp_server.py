"""The MCP server through the real SDK client: in process, and as a subprocess over stdio."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import anyio
from mcp import Client, StdioServerParameters

from keel.mcp_server import build_server
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox

READ_TOOLS = {
    "get_context",
    "get_schema",
    "list_collections",
    "list_workflows",
    "list_items",
    "get_item",
    "get_history",
    "setup_status",
    "draft_feedback",
    "search",
    "doctor",
    "briefing",
    "discover",
    "list_connectors",
    "overflow_due",
}


def make_workspace(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "MCP test")
    install_tracker(workspace)
    return workspace


def test_in_process_round_trip(tmp_path: Path) -> None:
    toolbox = Toolbox(make_workspace(tmp_path), client="mcp-test")

    async def scenario() -> dict[str, Any]:
        async with Client(build_server(toolbox)) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            added = await client.call_tool(
                "add_item",
                {
                    "collection": "todos",
                    "id": "write-docs",
                    "title": "Write docs",
                    "description": "Docs.",
                },
            )
            found = await client.call_tool("search", {"query": "docs"})
            refused = await client.call_tool(
                "move_item", {"collection": "todos", "id": "write-docs", "to_state": "done"}
            )
            return {
                "names": names,
                "added": added.structured_content,
                "found": found.structured_content,
                "refused": (refused.is_error, refused.content[0].text),  # type: ignore[union-attr]
            }

    out = anyio.run(scenario)
    assert out["names"] > READ_TOOLS
    assert {"add_item", "update_item", "move_item", "add_collection"} <= out["names"]
    assert out["added"]["state"] == "open"
    assert out["found"]["hits"][0]["id"] == "write-docs"
    assert out["refused"][0] is True
    assert "does not allow" in out["refused"][1]


def test_read_only_server_lists_only_read_tools(tmp_path: Path) -> None:
    toolbox = Toolbox(make_workspace(tmp_path), read_only=True)

    async def scenario() -> set[str]:
        async with Client(build_server(toolbox)) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    assert anyio.run(scenario) == READ_TOOLS


def test_stdio_subprocess(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "keel", "mcp", "--workspace", str(workspace.root)]
    )

    async def scenario() -> tuple[set[str], str]:
        async with Client(params) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            context = await client.call_tool("get_context", {})
            return names, str((context.structured_content or {}).get("workspace"))

    names, workspace_name = anyio.run(scenario)
    assert names > READ_TOOLS
    assert workspace_name == "MCP test"
