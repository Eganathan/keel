"""The MCP server: a thin adapter that offers a Toolbox over stdio. Needs the `mcp` extra (keelhq[mcp]).

All behaviour lives in `keel.tools`. Nothing here may print to stdout: stdout carries the protocol.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import anyio
from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from keel import __version__, actions, modes
from keel.bootstrap import Bootstrap
from keel.guide import agent_guide
from keel.store import Workspace
from keel.tools import CORE_TOOLS, Toolbox, ToolError
from keel.toolspec import ToolSpec

INSTRUCTIONS = (
    "Keel is a project workspace: collections of items (todos, root-cause analyses, releases, links, "
    "accounts, docs and more), search, and workflows. Call get_context first to see what exists. "
    "Secret values are never returned: secret fields show as masked and are stored only as references. "
    "Change an item's state only with move_item. Only the everyday tools are listed. Not sure which tool does something, or a tool you need is not "
    "listed? Call find_tool with the task in plain words, then run it with use_tool."
)


class _Live:
    """What the server currently serves: the full toolbox, or (before a workspace exists) the bootstrap."""

    def __init__(
        self, toolbox: Toolbox | None, bootstrap: Bootstrap | None, read_only: bool
    ) -> None:
        self.toolbox = toolbox
        self.bootstrap = bootstrap
        self.read_only = read_only


def _listed(live: _Live) -> list[ToolSpec]:
    """The tools a client is shown. Showing all of them costs every session thousands of tokens and makes an agent
    guess between near-twins, so the client sees the core ones plus `use_tool`, which reaches any other by name
    (`find_tool` says which). A read-only server, the first-run server and KEEL_TOOLS=all show everything."""
    if live.toolbox is None:
        return list(live.bootstrap.tools())  # type: ignore[union-attr]
    everything = live.toolbox.tools()
    if live.toolbox.read_only or os.environ.get("KEEL_TOOLS") == "all":
        return [s for s in everything if s.name != "use_tool"]
    return [s for s in everything if s.name in CORE_TOOLS]


def build_server(
    toolbox: Toolbox | None, *, bootstrap: Bootstrap | None = None, read_only: bool = False
) -> Server[Any]:
    """The MCP server. With no `toolbox`, `bootstrap` serves the two first-run tools until `init_workspace`
    creates a workspace; then the full toolbox takes over and clients are told the tool list changed."""
    live = _Live(toolbox, bootstrap, read_only)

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
                    for spec in _listed(live)
                ]
            }
        )

    async def on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        try:
            if live.toolbox is None:
                assert live.bootstrap is not None
                result = _first_run(live, params)
                if live.bootstrap.created is not None:
                    live.toolbox = Toolbox(
                        live.bootstrap.created, read_only=live.read_only, client="mcp"
                    )
                    await ctx.session.send_tool_list_changed()
            else:
                result = live.toolbox.call(params.name, params.arguments or {})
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
                        "text": _guide(live),
                    }
                ]
            }
        )

    start_prompt = "keel-start"

    async def on_list_prompts(
        ctx: Any, params: types.PaginatedRequestParams | None
    ) -> types.ListPromptsResult:
        prompts: list[dict[str, Any]] = [
            {
                "name": start_prompt,
                "description": "Start a session on this project: the Keel guide, then the briefing.",
            }
        ]
        if (
            live.toolbox is not None
        ):  # one prompt per mode, so any MCP client gets the same ways of working
            for mode in modes.load_all(live.toolbox.workspace.root)[0]:
                prompts.append(
                    {
                        "name": modes.prompt_name(mode.id),
                        "description": mode.description,
                        "arguments": [
                            {
                                "name": "request",
                                "description": "What to work on",
                                "required": False,
                            }
                        ],
                    }
                )
            for row in actions.listing(live.toolbox.workspace.root):
                if row.status == "approved" and row.action is not None and not row.action.on:
                    prompts.append(
                        {
                            "name": actions.prompt_name(row.id),
                            "description": row.action.description,
                            "arguments": [
                                {
                                    "name": "request",
                                    "description": "What to use it for",
                                    "required": False,
                                }
                            ],
                        }
                    )
        return types.ListPromptsResult.model_validate({"prompts": prompts})

    async def on_get_prompt(
        ctx: Any, params: types.GetPromptRequestParams
    ) -> types.GetPromptResult:
        if params.name.startswith(modes.prompt_name("")) and live.toolbox is not None:
            mode = modes.get(live.toolbox.workspace.root, params.name[len(modes.prompt_name("")) :])
            request = (params.arguments or {}).get("request", "").strip()
            body = modes.instructions(mode) + (f"\nRequest: {request}\n" if request else "")
            return types.GetPromptResult.model_validate(
                {
                    "description": mode.description,
                    "messages": [{"role": "user", "content": {"type": "text", "text": body}}],
                }
            )
        if params.name.startswith(actions.prompt_name("")) and live.toolbox is not None:
            row = actions.get(
                live.toolbox.workspace.root, params.name[len(actions.prompt_name("")) :]
            )
            if row.status != "approved" or row.action is None:
                raise ValueError("that action is not approved")
            request = (params.arguments or {}).get("request", "").strip()
            return types.GetPromptResult.model_validate(
                {
                    "description": row.action.description,
                    "messages": [
                        {
                            "role": "user",
                            "content": {
                                "type": "text",
                                "text": actions.prompt_text(row.action, request),
                            },
                        }
                    ],
                }
            )
        if params.name != start_prompt:
            raise ValueError("unknown prompt")
        text = (
            "Start a session on this project's Keel workspace. First read the guide below, then call the "
            "briefing tool and tell me in a few lines what is in flight and anything that needs a decision "
            "(if the briefing has a setup line, call setup_status and follow its mode).\n\n"
            + _guide(live)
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


def _guide(live: _Live) -> str:
    if live.toolbox is None:
        return "There is no Keel workspace here yet: call setup_status, then init_workspace.\n"
    return agent_guide(live.toolbox.workspace)


def _first_run(live: _Live, params: types.CallToolRequestParams) -> dict[str, Any]:
    from keel.errors import KeelError

    assert live.bootstrap is not None
    try:
        return live.bootstrap.call(params.name, params.arguments or {})
    except KeelError as error:
        raise ToolError(str(error), code=error.code, detail=error.detail) from error


async def serve(
    toolbox: Toolbox | None, bootstrap: Bootstrap | None = None, read_only: bool = False
) -> None:
    server = build_server(toolbox, bootstrap=bootstrap, read_only=read_only)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def run(
    workspace_path: str | Path | None, *, read_only: bool = False, folder: Path | None = None
) -> None:
    """Serve the workspace at `workspace_path`; with None, serve the first-run tools for `folder` (the folder
    the server was started in) until a workspace is created there."""
    if workspace_path is None:
        anyio.run(serve, None, Bootstrap(folder or Path.cwd(), read_only=read_only), read_only)
        return
    toolbox = Toolbox(Workspace.open(workspace_path), read_only=read_only, client="mcp")
    anyio.run(serve, toolbox)
