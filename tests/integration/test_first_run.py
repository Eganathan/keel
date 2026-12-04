"""A first run through MCP: no workspace yet, the agent previews and creates one, and the full tools appear."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import anyio
from mcp import Client, StdioServerParameters

from keel.bootstrap import Bootstrap
from keel.mcp_server import build_server


def hub(tmp_path: Path) -> Path:
    for name in ("android", "ios"):
        (tmp_path / "projects" / name).mkdir(parents=True)
    (tmp_path / "projects" / "android" / "build.gradle").write_text("")
    return tmp_path


def test_before_a_workspace_only_the_first_run_tools_exist_and_creating_needs_two_calls(
    tmp_path: Path,
) -> None:
    folder = hub(tmp_path)

    async def scenario() -> dict[str, Any]:
        async with Client(build_server(None, bootstrap=Bootstrap(folder))) as client:
            before = {t.name for t in (await client.list_tools()).tools}
            status = (await client.call_tool("setup_status", {})).structured_content
            first = (
                await client.call_tool("init_workspace", {"projects_root": "projects"})
            ).structured_content
            written_after_preview = (folder / ".keel").exists()
            changed = (
                await client.call_tool(
                    "init_workspace", {"projects_root": "projects", "name": "Other"}
                )
            ).structured_content
            second = (
                await client.call_tool(
                    "init_workspace", {"projects_root": "projects", "name": "Other"}
                )
            ).structured_content
            after = {t.name for t in (await client.list_tools()).tools}
            context = (await client.call_tool("get_context", {})).structured_content
            return {
                "before": before,
                "status": status,
                "first": first,
                "written_after_preview": written_after_preview,
                "changed": changed,
                "second": second,
                "after": after,
                "context": context,
            }

    out = anyio.run(scenario)
    assert out["before"] == {"setup_status", "init_workspace"}
    assert out["status"]["workspace"] is False and out["status"]["steps"][0]["state"] == "decide"
    assert out["first"]["status"] == "preview" and "Backlog" in out["first"]["collections"]
    assert out["first"]["project_folders_found"] == ["projects/android"]
    assert out["written_after_preview"] is False  # the preview wrote nothing
    assert out["changed"]["status"] == "preview"  # different arguments need their own preview
    assert out["second"]["status"] == "created"
    assert {"briefing", "add_item", "setup_status"} <= out["after"] and "init_workspace" not in out[
        "after"
    ]
    assert out["context"]["workspace"] == "Other"
    assert (folder / ".keel" / "keel.config.json").is_file()
    assert (
        folder / "projects" / "android" / "build.gradle"
    ).exists()  # the project's own folders are untouched


def test_the_first_run_tools_refuse_bad_requests(tmp_path: Path) -> None:
    folder = hub(tmp_path)

    async def scenario() -> dict[str, Any]:
        async with Client(build_server(None, bootstrap=Bootstrap(folder))) as client:
            bad_root = await client.call_tool("init_workspace", {"projects_root": "nope"})
            other = await client.call_tool("briefing", {})
            return {
                "bad_root": (bad_root.is_error, bad_root.structured_content),
                "other": other.is_error,
            }

    out = anyio.run(scenario)
    assert out["bad_root"][0] is True and out["bad_root"][1]["error"]["code"] == "invalid"
    assert out["other"] is True and not (folder / ".keel").exists()


def test_a_read_only_first_run_cannot_create(tmp_path: Path) -> None:
    async def scenario() -> set[str]:
        async with Client(
            build_server(None, bootstrap=Bootstrap(tmp_path, read_only=True), read_only=True)
        ) as client:
            return {t.name for t in (await client.list_tools()).tools}

    assert anyio.run(scenario) == {"setup_status"}


def test_keel_mcp_started_in_an_empty_folder_offers_the_first_run(tmp_path: Path) -> None:
    folder = hub(tmp_path)
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "keel", "mcp"], cwd=str(folder)
    )

    async def scenario() -> tuple[set[str], str, set[str]]:
        async with Client(params) as client:
            first = {t.name for t in (await client.list_tools()).tools}
            await client.call_tool("init_workspace", {})
            created = (await client.call_tool("init_workspace", {})).structured_content or {}
            after = {t.name for t in (await client.list_tools()).tools}
            return first, str(created.get("status")), after

    first, status, after = anyio.run(scenario)
    assert (
        first == {"setup_status", "init_workspace"} and status == "created" and "briefing" in after
    )
