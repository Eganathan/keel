"""The MCP server: a thin adapter that offers a Toolbox over stdio. Needs the `mcp` extra (keelhq[mcp]).

All behaviour lives in `keel.tools`. Nothing here may print to stdout: stdout carries the protocol.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anyio
from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from keel import __version__
from keel.store import Workspace
from keel.tools import Toolbox, ToolError

INSTRUCTIONS = (
    "Keel is a project workspace: collections of items (todos, root-cause analyses, releases, links, "
    "accounts, docs and more), search, and workflows. Call get_context first to see what exists. "
    "Secret values are never returned: secret fields show as masked and are stored only as references. "
    "Change an item's state only with move_item."
)


def build_server(toolbox: Toolbox) -> Server[Any]:
    async def on_list_tools(
        ctx: Any, params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        # Built from plain dictionaries with the protocol's own (camelCase) names: the same shape as the spec files.
        return types.ListToolsResult.model_validate(
            {
                "tools": [
                    {
                        "name": spec.name,
                        "description": spec.description,
                        "inputSchema": dict(spec.input_schema),
                        "annotations": dict(spec.annotations),
                    }
                    for spec in toolbox.tools()
                ]
            }
        )

    async def on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        try:
            result = toolbox.call(params.name, params.arguments or {})
        except ToolError as error:
            return types.CallToolResult.model_validate(
                {"content": [{"type": "text", "text": str(error)}], "isError": True}
            )
        text = json.dumps(result, indent=2, ensure_ascii=False)
        payload: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
        if isinstance(result, dict):
            payload["structuredContent"] = result
        return types.CallToolResult.model_validate(payload)

    return Server(
        "keel",
        version=__version__,
        instructions=INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


async def serve(toolbox: Toolbox) -> None:
    server = build_server(toolbox)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def run(workspace_path: str | Path, *, read_only: bool = False) -> None:
    toolbox = Toolbox(Workspace.open(workspace_path), read_only=read_only, client="mcp")
    anyio.run(serve, toolbox)
