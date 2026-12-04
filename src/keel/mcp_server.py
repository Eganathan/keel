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
from keel.guide import agent_guide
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
                {
                    "content": [{"type": "text", "text": str(error)}],
                    "structuredContent": {
                        "error": {"code": error.code, "message": str(error), **error.detail}
                    },
                    "isError": True,
                }
            )
        text = json.dumps(result, indent=2, ensure_ascii=False)
        payload: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
        if isinstance(result, dict):
            payload["structuredContent"] = result
        return types.CallToolResult.model_validate(payload)

    guide_uri = "keel://guide"

    async def on_list_resources(
        ctx: Any, params: types.PaginatedRequestParams | None
    ) -> types.ListResourcesResult:
        return types.ListResourcesResult.model_validate(
            {
                "resources": [
                    {
                        "uri": guide_uri,
                        "name": "Keel guide for this workspace",
                        "description": "The collections, fields, states and allowed moves of this workspace, "
                        "how to read and change it, and the common tasks. Holds no item data and no secrets.",
                        "mimeType": "text/markdown",
                    }
                ]
            }
        )

    async def on_read_resource(
        ctx: Any, params: types.ReadResourceRequestParams
    ) -> types.ReadResourceResult:
        if str(params.uri) != guide_uri:
            raise ValueError("unknown resource")
        return types.ReadResourceResult.model_validate(
            {
                "contents": [
                    {
                        "uri": guide_uri,
                        "mimeType": "text/markdown",
                        "text": agent_guide(toolbox.workspace),
                    }
                ]
            }
        )

    start_prompt = "keel-start"

    async def on_list_prompts(
        ctx: Any, params: types.PaginatedRequestParams | None
    ) -> types.ListPromptsResult:
        return types.ListPromptsResult.model_validate(
            {
                "prompts": [
                    {
                        "name": start_prompt,
                        "description": "Start a session on this project: the Keel guide, then the briefing.",
                    }
                ]
            }
        )

    async def on_get_prompt(
        ctx: Any, params: types.GetPromptRequestParams
    ) -> types.GetPromptResult:
        if params.name != start_prompt:
            raise ValueError("unknown prompt")
        text = (
            "Start a session on this project's Keel workspace. First read the guide below, then call the "
            "briefing tool and tell me in a few lines what is in flight and anything that needs a decision "
            "(if the briefing has a setup line, call setup_status and follow its mode).\n\n"
            + agent_guide(toolbox.workspace)
        )
        return types.GetPromptResult.model_validate(
            {
                "description": "Start a session with Keel",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }
        )

    return Server(
        "keel",
        version=__version__,
        instructions=INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
        on_list_resources=on_list_resources,
        on_read_resource=on_read_resource,
        on_list_prompts=on_list_prompts,
        on_get_prompt=on_get_prompt,
    )


async def serve(toolbox: Toolbox) -> None:
    server = build_server(toolbox)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def run(workspace_path: str | Path, *, read_only: bool = False) -> None:
    toolbox = Toolbox(Workspace.open(workspace_path), read_only=read_only, client="mcp")
    anyio.run(serve, toolbox)
