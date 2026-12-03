"""Is the agent setup consistent? Reads the project's agent files and says what would stop them working.

Only inconsistencies are reported: a project with no agent setup at all has nothing to report. Every check reads
and never writes, and a file it cannot understand is ignored rather than treated as a fault, since the file is not
Keel's. Messages name files and commands, never machine paths or values.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

# The agent files Keel writes (keel.agents) and this module reads. They live here so that the doctor can use
# them without importing the agent text generator, which imports the tools, which import the doctor.
HOOK_COMMAND = "keel briefing --hook"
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


def _registered_for_user(project: Path, home: Path) -> bool:
    """Whether Claude Code's own config registers Keel for this project (`claude mcp add`), or for the user."""
    config = _json(home / ".claude.json")
    if not isinstance(config, dict):
        return False
    scoped = config.get("projects")
    entry = scoped.get(str(project)) if isinstance(scoped, dict) else None
    return _registers_keel(config) or _registers_keel(entry)


def wiring_problems(
    project: Path,
    *,
    which: Callable[[str], str | None] = shutil.which,
    home: Path | None = None,
) -> list[str]:
    """What is inconsistent in the agent setup of `project`, as short sentences that end with the fix."""
    home = Path.home() if home is None else home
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
    return problems
