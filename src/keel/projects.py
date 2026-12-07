"""Projects in a hub workspace: one workspace at the command-center folder, project folders beneath it.

A project is an item of the `projects` collection. Its `path` is its folder relative to the project root (the
parent of `.keel`). An item belongs to a project when its `project` field names it, or when its own `path` lies
inside the project's folder (so a doc under `android/` belongs to the android project without a field).
"""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from keel.errors import NotFoundError
from keel.ids import slug
from keel.model import Item

if (
    TYPE_CHECKING
):  # the store uses this module, so it is only named here, never imported at run time
    from keel.store import Workspace

PROJECTS = "projects"
SKIP = {"node_modules", "vendor", "build", "dist", "target", "venv", "env", "__pycache__", "Pods"}


def project_dir(workspace: Workspace) -> Path:
    """The folder the workspace serves: the parent of `.keel`, or the workspace folder itself."""
    return workspace.root.parent if workspace.root.name == ".keel" else workspace.root


def _clean(path: str) -> str:
    return PurePosixPath(path.strip().strip("/")).as_posix().removeprefix("./")


def folder_candidates(workspace: Workspace) -> dict[str, str]:
    """Project id -> folder, for every folder under the workspace's projects root (none when no root is set).

    Hidden folders, dependency folders and those the workspace ignores are left out. Ids come from the folder
    name; two names that make the same id get `-2`, `-3`, so no folder is dropped."""
    root = workspace.projects_root
    if not root:
        return {}
    folder = project_dir(workspace) / root
    if not folder.is_dir():
        return {}
    skipped = SKIP | set(workspace.projects_ignore)
    found: dict[str, str] = {}
    for entry in sorted(folder.iterdir()):
        if entry.is_dir() and not entry.name.startswith(".") and entry.name not in skipped:
            base, number = slug(entry.name), 2
            project = base
            while project in found:
                project, number = f"{base}-{number}", number + 1
            found[project] = f"{_clean(root)}/{entry.name}"
    return found


def folder_projects(workspace: Workspace) -> dict[str, str]:
    """The folders that count as projects with no registration: all of `folder_candidates` when the workspace
    tracks its root automatically, else none."""
    return folder_candidates(workspace) if workspace.projects_auto else {}


def registered_projects(workspace: Workspace) -> list[Item]:
    """The items of the projects collection (none when there is no such collection)."""
    try:
        return workspace.list_items(PROJECTS, skip_invalid=True)
    except NotFoundError:
        return []


def project_paths(workspace: Workspace) -> dict[str, str]:
    """Project id -> its folder: registered projects (their own path wins) and the folders under the root."""
    paths = folder_projects(workspace)
    for item in registered_projects(workspace):
        if item.path and _clean(item.path) not in {"", "."}:
            paths[item.id] = _clean(item.path)
    return paths


def project_ids(workspace: Workspace) -> list[str]:
    """Registered projects, then folders under the root that are not registered yet."""
    ids = [i.id for i in registered_projects(workspace)]
    return ids + [pid for pid in folder_projects(workspace) if pid not in ids]


SELF_NAMES = (
    "workspace",
    "hub",
)  # reserved: "this item is about the workspace itself, not one project"


def workspace_names(workspace: Workspace) -> set[str]:
    """The names that mean the workspace itself: the reserved words, its own name and its folder's name."""
    own = {str(workspace.config.get("name", "")), project_dir(workspace).name}
    return {*SELF_NAMES, *(re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-") for n in own if n)}


def check_project(workspace: Workspace, project: str) -> None:
    known = project_ids(workspace)
    if project not in known and project not in workspace_names(workspace):
        if project in folder_candidates(workspace):
            raise NotFoundError(
                f"project {project} is a folder that is not tracked yet; "
                f"track it with: keel projects --track {project}"
            )
        listing = ", ".join(known) if known else "none defined"
        raise NotFoundError(f"project {project} does not exist (known projects: {listing})")


def project_problems(workspace: Workspace) -> list[str]:
    """Items that name a project which is not tracked, one line per project, each ending with the fix."""
    known = set(project_ids(workspace)) | workspace_names(workspace)
    suggested = folder_candidates(workspace)
    count: dict[str, int] = {}
    for collection in workspace.list_collections(skip_invalid=True):
        if collection.id == PROJECTS:
            continue
        for item in workspace.list_items(collection.id, skip_invalid=True):
            name = item.fields.get("project")
            if isinstance(name, str) and name and name not in known:
                count[name] = count.get(name, 0) + 1
    problems = []
    for name, n in sorted(count.items()):
        fix = (
            f"it is a folder that is not tracked yet; track it with: keel projects --track {name}"
            if name in suggested
            else "no such project or folder; fix the name or track the project"
        )
        problems.append(f"{n} item(s) name the project {name}, which is not tracked: {fix}")
    return problems


def project_of_folder(workspace: Workspace, folder: Path) -> str | None:
    """The project whose folder contains `folder` (the deepest one wins), or None."""
    base = project_dir(workspace).resolve()
    best: tuple[int, str] | None = None
    for project, relative in project_paths(workspace).items():
        root = (base / relative).resolve()
        try:
            folder.resolve().relative_to(root)
        except ValueError:
            continue
        if best is None or len(root.parts) > best[0]:
            best = (len(root.parts), project)
    return None if best is None else best[1]


def _under(path: str, folder: str) -> bool:
    cleaned = _clean(path)
    return cleaned == folder or cleaned.startswith(folder + "/")


def belongs_to(item: Item, project: str, paths: dict[str, str]) -> bool:
    if item.collection == PROJECTS:
        return item.id == project
    if item.fields.get("project") == project:
        return True
    folder = paths.get(project)
    return bool(folder and item.path and _under(item.path, folder))


def is_assigned(item: Item, paths: dict[str, str]) -> bool:
    """Whether the item belongs to some project (by field or by path), or is a project itself."""
    if item.collection == PROJECTS or item.fields.get("project"):
        return True
    return bool(item.path and any(_under(item.path, folder) for folder in paths.values()))


def item_folder(workspace: Workspace, item: Item) -> Path:
    """The folder whose repository holds an item's work: its project's folder, else the workspace's own."""
    base = project_dir(workspace)
    folder = project_paths(workspace).get(str(item.fields.get("project") or ""))
    return base / folder if folder else base
