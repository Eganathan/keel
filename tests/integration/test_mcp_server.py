"""The MCP server through the real SDK client: in process, and as a subprocess over stdio."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters

from keel import actions, runs
from keel.mcp_server import build_server
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox

READ_TOOLS = {
    "find_tool",
    "list_actions",
    "get_context",
    "get_schema",
    "list_collections",
    "list_workflows",
    "list_items",
    "get_item",
    "get_history",
    "setup_status",
    "draft_feedback",
    "list_modes",
    "get_mode",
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
    assert {"add_item", "update_item", "move_item", "use_tool", "find_tool"} <= out["names"]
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
    assert {"get_context", "use_tool", "add_item"} <= names
    assert workspace_name == "MCP test"


def test_the_guide_is_a_resource_and_a_prompt_and_errors_carry_a_code(tmp_path: Path) -> None:
    toolbox = Toolbox(make_workspace(tmp_path), client="mcp-test")

    async def scenario() -> dict[str, Any]:
        async with Client(build_server(toolbox)) as client:
            resources = await client.list_resources()
            guide = await client.read_resource("keel://guide")
            prompts = await client.list_prompts()
            prompt = await client.get_prompt("keel-start")
            mode = await client.get_prompt("mode-review", {"request": "look at the PR"})
            await client.call_tool(
                "add_item",
                {"collection": "todos", "id": "x", "title": "X", "description": "d"},
            )
            refused = await client.call_tool(
                "move_item", {"collection": "todos", "id": "x", "to_state": "done"}
            )
            return {
                "uris": [str(r.uri) for r in resources.resources],
                "guide": guide.contents[0].text,  # type: ignore[union-attr]
                "prompts": [p.name for p in prompts.prompts],
                "prompt": prompt.messages[0].content.text,  # type: ignore[union-attr]
                "mode": mode.messages[0].content.text,  # type: ignore[union-attr]
                "error": refused.structured_content,
                "is_error": refused.is_error,
            }

    out = anyio.run(scenario)
    assert out["uris"] == ["keel://guide"] and "# Using Keel" in out["guide"]
    assert (
        out["prompts"][0] == "keel-start"
        and "mode-review" in out["prompts"]
        and "Correctness" in out["mode"]
        and "look at the PR" in out["mode"]
        and "briefing" in out["prompt"]
        and "# Using Keel" in out["prompt"]
    )
    assert out["is_error"] is True
    error = out["error"]["error"]
    assert (
        error["code"] == "move_not_allowed"
        and error["allowed"] == ["in-progress", "dropped"]
        and "does not allow" in error["message"]
    )


def test_an_approved_action_is_a_prompt_and_a_waiting_one_is_not(tmp_path: Path) -> None:
    from keel import actions

    workspace = make_workspace(tmp_path)
    folder = workspace.root / "actions"
    folder.mkdir()
    for name in ("daily", "waiting"):
        (folder / f"{name}.md").write_text(
            f"---\ntitle: {name.title()}\ndescription: Test {name}.\ntier: read\nrun: {name}.py\nargs: note\n---\nShow the result.\n",
            encoding="utf-8",
        )
        (folder / f"{name}.py").write_text("print('ok')\n", encoding="utf-8")
    actions.approve(workspace.root, "daily", by="test")
    toolbox = Toolbox(workspace, client="mcp-test")

    async def scenario() -> tuple[list[str], str]:
        async with Client(build_server(toolbox)) as client:
            names = [p.name for p in (await client.list_prompts()).prompts]
            got = await client.get_prompt("run-daily", {"request": "focus on docs"})
            return names, got.messages[0].content.text  # type: ignore[union-attr]

    names, text = anyio.run(scenario)
    assert "run-daily" in names and "run-waiting" not in names
    assert "run_action" in text and "daily" in text and "Show the result." in text
    assert "focus on docs" in text


def test_the_server_lists_a_small_core_and_reaches_the_rest_through_use_tool(
    tmp_path: Path,
) -> None:
    toolbox = Toolbox(make_workspace(tmp_path), client="mcp-test")

    async def scenario() -> tuple[set[str], dict[str, Any], bool]:
        async with Client(build_server(toolbox)) as client:
            names = {tool.name for tool in (await client.list_tools()).tools}
            made = await client.call_tool(
                "use_tool",
                {
                    "name": "add_collection",
                    "arguments": {"id": "ideas", "title": "Ideas", "description": "Ideas."},
                },
            )
            again = await client.call_tool("use_tool", {"name": "use_tool", "arguments": {}})
            return names, made.structured_content or {}, again.is_error

    names, made, nested_refused = anyio.run(scenario)
    assert len(names) <= 16 and {"use_tool", "find_tool", "briefing", "add_item"} <= names
    assert "add_collection" not in names
    assert made["id"] == "ideas"
    assert nested_refused


def test_an_unlisted_tool_that_is_not_offered_is_refused_through_use_tool(tmp_path: Path) -> None:
    toolbox = Toolbox(make_workspace(tmp_path), client="mcp-test")  # no connector: sending is off
    try:
        toolbox.call("use_tool", {"name": "send_message", "arguments": {}})
    except Exception as error:
        assert "not available" in str(error) or "unknown" in str(error)
    else:
        raise AssertionError("send_message must not run through use_tool while sending is off")


def test_keel_tools_all_lists_every_tool(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("KEEL_TOOLS", "all")
    toolbox = Toolbox(make_workspace(tmp_path), client="mcp-test")

    async def scenario() -> set[str]:
        async with Client(build_server(toolbox)) as client:
            return {tool.name for tool in (await client.list_tools()).tools}

    assert "add_collection" in anyio.run(scenario)


@pytest.mark.skipif(sys.platform == "win32", reason="background actions need macOS or Linux")
def test_a_server_an_agent_starts_outlives_the_session_and_can_be_stopped(tmp_path: Path) -> None:
    """The real server over stdio: the started script must not hold up the protocol, nor die with the session."""
    workspace = make_workspace(tmp_path)
    actions.draft(
        workspace.root,
        "serve",
        {
            "title": "Serve",
            "description": "A pretend server.",
            "tier": "read",
            "background": True,
            "run": "serve.py",
        },
        "Stop it when done.",
        "import time\nprint('http://localhost:4321/', flush=True)\nwhile True:\n    time.sleep(0.1)\n",
    )
    actions.approve(workspace.root, "serve", by="test")
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "keel", "mcp", "--workspace", str(workspace.root)]
    )

    async def scenario() -> Any:
        with anyio.fail_after(30):
            async with Client(params) as client:
                started = await client.call_tool("run_action", {"id": "serve"})
                listed = await client.call_tool(
                    "use_tool", {"name": "list_actions", "arguments": {}}
                )
                return started.structured_content, listed.structured_content

    try:
        started, listed = anyio.run(scenario)
        assert started["ok"] and started["output"]["urls"] == ["http://localhost:4321/"]
        assert listed["running"][0]["state"] == "running"
        time.sleep(0.5)  # the session is over
        assert [r.state for r in runs.listing(workspace.root)] == ["running"]
        assert runs.stop(workspace.root, "serve") == 1
    finally:
        runs.stop(workspace.root, "serve", grace=1.0)
