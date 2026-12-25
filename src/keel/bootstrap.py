"""Keel before a workspace exists: the two tools an agent needs for a first run.

`keel mcp` started in a folder with no workspace serves only these. `setup_status` says there is nothing yet and
proposes creating one; `init_workspace` previews what it would create and, on a second identical call, creates it
(the same two-step pattern as `send_message`: the person sees the plan before anything is written). Once it has
run, `created` is set and the server swaps in the full toolbox.

It writes only the hidden `.keel` folder. It never touches the project's own folders.
"""

from __future__ import annotations

import hashlib
import tempfile
import time
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from keel import private, whatsnew
from keel.discover import project_folders
from keel.errors import ConflictError, NotFoundError, ValidationError
from keel.presets import install_command_center, install_tracker
from keel.setup import MODE_TEXT
from keel.spec import validate_with
from keel.store import Workspace
from keel.toolspec import ToolSpec, load_specs

NAMES = ("setup_status", "init_workspace")


def _installed(preset: str, definition_of_done: bool) -> tuple[list[str], list[str]]:
    """The collections and workflows a preset installs, found by installing it in a throwaway folder, so the
    preview can never differ from what is created."""
    with tempfile.TemporaryDirectory() as scratch:
        probe = Workspace.init(Path(scratch) / ".keel", "probe")
        if preset == "tracker":
            install_tracker(probe, definition_of_done=definition_of_done)
        else:
            install_command_center(probe, definition_of_done=definition_of_done)
        return (
            [c.title for c in probe.list_collections()],
            [w.id for w in probe.list_workflows()],
        )


class Bootstrap:
    CONFIRM_SECONDS = 300

    def __init__(self, folder: Path, *, read_only: bool = False) -> None:
        self.folder = folder
        self.read_only = read_only
        self.created: Workspace | None = None
        self._pending: dict[str, float] = {}
        specs = load_specs()
        self._specs = {n: specs[n] for n in NAMES}
        self._validators = {
            n: Draft202012Validator(dict(s.input_schema)) for n, s in self._specs.items()
        }

    def tools(self) -> list[ToolSpec]:
        return [s for s in self._specs.values() if not (self.read_only and s.tier != "read")]

    def call(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        spec = self._specs.get(name)
        if spec is None:
            raise NotFoundError(
                "no workspace yet: only setup_status and init_workspace are available"
            )
        if spec.tier != "read" and self.read_only:
            raise ConflictError(f"{name} is not available: this server is read-only")
        args = dict(arguments or {})
        validate_with(self._validators[name], args, f"arguments of {name}")
        return self._status() if name == "setup_status" else self._init(args)

    def _found(self) -> list[str]:
        return [p.relative_to(self.folder).as_posix() for p in project_folders(self.folder)]

    def _suggested_root(self) -> str | None:
        return "projects" if (self.folder / "projects").is_dir() else None

    def _status(self) -> dict[str, Any]:
        return {
            "workspace": False,
            "mode": "ask",
            "summary": f"there is no Keel workspace in {self.folder.name} yet",
            "instructions": MODE_TEXT["ask"]
            + " Offer to create one with init_workspace: describe in a sentence what Keel does "
            "(todos, docs and releases for these projects, shared with you), call init_workspace once to get "
            "the preview, show it, and create it only if they agree.",
            "steps": [
                {
                    "id": "workspace",
                    "title": "Workspace",
                    "state": "decide",
                    "detail": f"No workspace in {self.folder.name}. Folders that look like projects: "
                    f"{', '.join(self._found()) or 'none found'}.",
                    "question": "Create a Keel workspace here (a hidden .keel folder; your own folders are not touched)?",
                    "options": ["command-center", "tracker", "no"],
                    "default": "command-center",
                    "action": {"tool": "init_workspace", "arguments": {}},
                }
            ],
        }

    def _init(self, args: dict[str, Any]) -> dict[str, Any]:
        target = self.folder / ".keel"
        if (target / Workspace.CONFIG).is_file():
            raise ConflictError("a workspace already exists here: restart the session to use it")
        preset = args.get("preset", "command-center")
        dod = bool(args.get("definition_of_done", False))
        root = args.get("projects_root")
        if root is not None and not (self.folder / root.strip("/")).is_dir():
            raise ValidationError("the projects root must be an existing folder inside this folder")
        name = args.get("name") or self.folder.name
        fingerprint = f"{name}\0{preset}\0{dod}\0{root}"
        token = hashlib.sha256(fingerprint.encode()).hexdigest()[:16]
        now = time.monotonic()
        self._pending = {k: t for k, t in self._pending.items() if t > now}
        if token not in self._pending:
            self._pending[token] = now + self.CONFIRM_SECONDS
            collections, workflows = _installed(preset, dod)
            return {
                "status": "preview",
                "creates": f"a hidden {target.name}/ folder in {self.folder.name}/ and nothing else",
                "name": name,
                "preset": preset,
                "collections": collections,
                "workflows": workflows,
                "projects_root": root,
                "project_folders_found": self._found(),
                "suggestion": None
                if root
                else (
                    f"{self._suggested_root()}/ exists: pass projects_root to treat its folders as projects"
                    if self._suggested_root()
                    else None
                ),
                "next": "show this to the user; if they agree, call init_workspace again with the same arguments",
            }
        del self._pending[token]
        workspace = Workspace.init(target, name)
        whatsnew.begin(workspace)
        (install_tracker if preset == "tracker" else install_command_center)(
            workspace, definition_of_done=dod
        )
        if root:
            workspace.set_projects(root.strip("/"))
        self.created = workspace
        created: dict[str, Any] = {
            "status": "created",
            "workspace": name,
            "next": "the full set of Keel tools is available now: call setup_status for what is left "
            "(tracking projects, agent files, the session hook)",
        }
        here = private.layout(workspace)
        if here.applies and not here.settled:
            created["where_it_lives"] = (
                "This folder is a git repository. Ask the user where .keel/ should live: in this repository "
                "(fine if it is private) or out of it, in a repository of its own (right if it is public). "
                "Either is fine; they decide, with `keel private` or the Setup page. Do not commit .keel/ "
                "before they have."
            )
        return created
