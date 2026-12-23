"""Is the agent setup consistent? Reads the project's agent files and says what would stop them working.

Only inconsistencies are reported: a project with no agent setup at all has nothing to report. Every check reads
and never writes, and a file it cannot understand is ignored rather than treated as a fault, since the file is not
Keel's. Messages name files and commands, never machine paths or values.
"""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

# The agent files Keel writes (keel.agents) and this module reads. They live here so that the doctor can use
# them without importing the agent text generator, which imports the tools, which import the doctor.
HOOK_COMMAND = "keel briefing --hook"
STOP_COMMAND = "keel record --hook"  # records finished work when an agent stops (keel.capture)
MCP_FILE = ".mcp.json"

INSTALL = 'uv tool install --prerelease allow "keelhq[mcp]"'


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _has_hook(settings: Any) -> bool:
    hooks = settings.get("hooks") if isinstance(settings, dict) else None
    groups = hooks.get("SessionStart") if isinstance(hooks, dict) else None
    if not isinstance(groups, list):
        return False
    for group in groups:
        entries = group.get("hooks") if isinstance(group, dict) else None
        if isinstance(entries, list) and any(
            isinstance(h, dict) and h.get("command") == HOOK_COMMAND for h in entries
        ):
            return True
    return False


def _registers_keel(config: Any) -> bool:
    servers = config.get("mcpServers") if isinstance(config, dict) else None
    return isinstance(servers, dict) and "keel" in servers


def _user_files(home: Path | None) -> tuple[Path, Path]:
    """The user's `settings.json` and `.claude.json`. CLAUDE_CONFIG_DIR moves both into that folder; a `home` that
    is passed in (tests) is used as it is."""
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    if home is None and configured:
        return Path(configured) / "settings.json", Path(configured) / ".claude.json"
    home = Path.home() if home is None else home
    return home / ".claude" / "settings.json", home / ".claude.json"


def _registered_for_user(project: Path, home: Path | None) -> bool:
    """Whether Claude Code's own config registers Keel for this project (`claude mcp add`), or for the user."""
    config = _json(_user_files(home)[1])
    if not isinstance(config, dict):
        return False
    scoped = config.get("projects")
    entry = scoped.get(str(project)) if isinstance(scoped, dict) else None
    return _registers_keel(config) or _registers_keel(entry)


def _names(document: Any, key: str) -> list[str]:
    value = document.get(key) if isinstance(document, dict) else None
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def mcp_approval(project: Path, home: Path | None = None) -> str:
    """Whether Claude Code has approved the project's `.mcp.json` server for Keel: `approved`, `rejected` or
    `pending`. A project server is not usable until it is approved once in an interactive session; the choice is
    kept in the project's `.claude/settings.local.json` (or the user's settings, or, in older versions, the user's
    `.claude.json`). A rejection anywhere wins. It is a best-effort read of files that are Claude Code's, so
    `pending` means "not confirmed approved", never a certainty."""
    user_settings, user_config = _user_files(home)
    claude_json = _json(user_config)
    scoped = claude_json.get("projects") if isinstance(claude_json, dict) else None
    sources = [
        _json(project / ".claude" / "settings.local.json"),
        _json(project / ".claude" / "settings.json"),
        _json(user_settings),
        scoped.get(str(project)) if isinstance(scoped, dict) else None,
    ]
    if any("keel" in _names(source, "disabledMcpjsonServers") for source in sources):
        return "rejected"
    for source in sources:
        if "keel" in _names(source, "enabledMcpjsonServers") or (
            isinstance(source, dict) and source.get("enableAllProjectMcpServers") is True
        ):
            return "approved"
    return "pending"


def server_approval(project: Path, home: Path | None = None) -> str | None:
    """The approval state of the `.mcp.json` server, or None when none is needed: the server is also registered
    with `claude mcp add`."""
    return None if _registered_for_user(project, home) else mcp_approval(project, home)


def wiring_problems(
    project: Path,
    *,
    which: Callable[[str], str | None] = shutil.which,
    home: Path | None = None,
) -> list[str]:
    """What is inconsistent in the agent setup of `project`, as short sentences that end with the fix."""
    hook = _has_hook(_json(project / ".claude" / "settings.json"))
    project_mcp = _registers_keel(_json(project / MCP_FILE))
    problems: list[str] = []
    if (hook or project_mcp) and which("keel") is None:
        what = (
            "the session-start hook and the MCP server run"
            if hook and project_mcp
            else ("the session-start hook runs" if hook else "the MCP server runs")
        )
        problems.append(
            f"agent setup: {what} `keel`, which is not on the PATH, so it silently does nothing; "
            f"install it with: {INSTALL}"
        )
    if hook and not project_mcp and not _registered_for_user(project, home):
        problems.append(
            "agent setup: the session-start hook tells the agent to use Keel's MCP tools, but the "
            "server is not registered (.mcp.json or `claude mcp add`); register it with: "
            "keel init-agent --write mcp"
        )
    if project_mcp and which("keel") is not None:
        approval = server_approval(project, home)
        if approval == "rejected":
            problems.append(
                "agent setup: Claude Code was told not to use Keel's MCP server in this project, so the agent has "
                "no Keel tools; reset the choice with: claude mcp reset-project-choices, then start `claude` "
                "here and approve it"
            )
        elif approval == "pending":
            problems.append(
                "agent setup: Keel's MCP server is in .mcp.json but Claude Code has not approved it yet (it "
                "shows as 'Pending approval'), so the agent has no Keel tools until you do: start `claude` in "
                "this folder and approve it when asked, or run /mcp. The keel command line still works meanwhile"
            )
    return problems
