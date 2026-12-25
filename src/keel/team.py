"""What code, not a model, decides about a job: which roles each kind of work gets, which model each role runs on,
whether the interface was touched, and whether the project's checks pass. A project manager suggests; this has the
last word."""

from __future__ import annotations

import json
import re
import shlex
import subprocess
from pathlib import Path

# the manager's word for the work -> the flow it starts
FLOW_OF = {"research": "research", "write": "write", "fix": "quick", "feature": "full", "ui": "ui"}
WAITS = {"feature", "ui"}  # the owner says yes to the brief of these before anything is built
LADDER = ("haiku", "sonnet", "opus")  # anything dearer is never picked by code or by a manager
MODELS = {
    "manager": "haiku",
    "planner": "opus",
    "researcher": "sonnet",
    "reviewer": "sonnet",
    "writer": "sonnet",
    "worker": "sonnet",
    "qa": "sonnet",
    "designer": "sonnet",
    "closer": "haiku",
    "chat": "sonnet",  # not a role: the main chat
}
ENGINES = ("claude",)  # others come later; a model is named `sonnet` or `claude:sonnet`
_KIND = re.compile(r"(?im)^[\s*_#-]*KIND\s*:[\s*_]*(answer|research|write|fix|feature|ui)\b")
_TITLE = re.compile(r"(?m)^[\s*_#-]*TITLE\s*:[\s*_]*(.+)$")
_MODELS = re.compile(r"(?im)^[\s*_#-]*MODELS\s*:\s*(.+)$")
_STYLES = (".html", ".css", ".scss", ".sass", ".less", ".jsx", ".tsx", ".vue", ".svelte")
_SCREEN_CODE = (".js", ".ts", ".kt", ".swift", ".dart")
_SCREEN_FOLDERS = {"ui", "static", "components", "pages", "screens", "layouts", "views"}
_DEPENDENCIES = re.compile(
    r"(^|/)(package\.json|go\.mod|pyproject\.toml|requirements[^/]*\.txt|Cargo\.toml|Gemfile|"
    r"build\.gradle(\.kts)?|libs\.versions\.toml|Package\.swift|pubspec\.yaml)$"
)
CHECK_SECONDS = 900
TAIL = 1500  # characters of a failed check handed back


def read_brief(text: str) -> tuple[str, dict[str, str]]:
    """The kind of work and any models the manager named. An unreadable kind is the careful one: a feature."""
    kind = _KIND.search(text)
    named: dict[str, str] = {}
    if line := _MODELS.search(text):
        for role, model in re.findall(r"([a-z]+)\s*=\s*([a-z0-9:.-]+)", line[1].lower()):
            named[role] = model
    return (kind[1].lower() if kind else "feature"), named


def read_title(text: str) -> str:
    """The short name the manager gave the job, or ""."""
    found = _TITLE.search(text)
    title = " ".join(found[1].split()).strip("*_`\"' .") if found else ""
    return title if 5 <= len(title) <= 80 else ""


def plain_name(model: str) -> str:
    """`claude:sonnet` -> `sonnet`; an engine Keel cannot run is refused, not guessed."""
    engine, _, name = model.rpartition(":")
    if engine and engine not in ENGINES:
        raise ValueError(f"crew/config.json: {engine} is not an engine Keel can run yet")
    return name


def model_for(
    configured: dict[str, str], single: str, named: dict[str, str], role: str, failures: int
) -> str:
    """The owner's choice for the role, else their one model, else the default. A manager may only raise it, and a
    role that failed twice gets one try on the next model up. Neither ever goes past the ladder."""
    model = plain_name(configured.get(role) or single or MODELS.get(role, "sonnet"))
    wanted = named.get(role, "").removeprefix("claude:")
    if model in LADDER and wanted in LADDER and LADDER.index(wanted) > LADDER.index(model):
        model = wanted
    if failures >= 2 and model in LADDER:
        model = LADDER[min(LADDER.index(model) + 1, len(LADDER) - 1)]
    return model


def touches_interface(files: list[str]) -> bool:
    for name in files:
        path = Path(name.lower())
        if path.parts and path.parts[0] in {"test", "tests"}:
            continue
        if path.suffix in _STYLES:
            return True
        if path.suffix in _SCREEN_CODE and _SCREEN_FOLDERS & set(path.parts[:-1]):
            return True
    return False


def dependency_files(files: list[str]) -> list[str]:
    return [name for name in files if _DEPENDENCIES.search(name)]


def check_command(folder: Path, configured: str) -> list[str]:
    """What proves the project still works: the owner's command for it, else one read from the project."""
    if configured:
        return shlex.split(configured)
    if any((folder / f"hugo.{kind}").is_file() for kind in ("toml", "yaml", "json")):
        return ["hugo", "--renderToMemory", "--quiet"]
    if (folder / "go.mod").is_file():
        return ["go", "test", "./..."]
    if (folder / "pyproject.toml").is_file() and (folder / "tests").is_dir():
        return ["uv", "run", "pytest", "-q"]
    try:
        scripts = json.loads((folder / "package.json").read_text(encoding="utf-8"))["scripts"]
        if "test" in scripts and "no test specified" not in scripts["test"]:
            return ["npm", "test"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return []


def run_check(folder: Path, command: list[str]) -> str:
    """Empty when the check passes, else what it said. Keel runs it itself rather than taking a role's word."""
    try:
        done = subprocess.run(
            command,
            cwd=folder,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=CHECK_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        return f"{command[0]} could not be run ({type(error).__name__})"
    if done.returncode == 0:
        return ""
    return f"exit {done.returncode}\n{(done.stdout + done.stderr).strip()[-TAIL:]}"
