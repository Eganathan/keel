"""Projects in a hub workspace: one workspace at the command-center folder, project folders beneath it.

A project is an item of the `projects` collection. Its `path` is its folder relative to the project root (the
parent of `.keel`). An item belongs to a project when its `project` field names it, or when its own `path` lies
inside the project's folder (so a doc under `android/` belongs to the android project without a field).
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

from keel.errors import NotFoundError
from keel.model import Item

if (
    TYPE_CHECKING
):  # the store uses this module, so it is only named here, never imported at run time
    from keel.store import Workspace

PROJECTS = "projects"


def project_dir(workspace: Workspace) -> Path:
    """The folder the workspace serves: the parent of `.keel`, or the workspace folder itself."""
    return workspace.root.parent if workspace.root.name == ".keel" else workspace.root


def _clean(path: str) -> str:
    return PurePosixPath(path.strip().strip("/")).as_posix().removeprefix("./")


def project_paths(workspace: Workspace) -> dict[str, str]:
    """Project id -> its folder, for the projects that have one. Empty when there is no projects collection."""
    try:
        items = workspace.list_items(PROJECTS, skip_invalid=True)
    except NotFoundError:
        return {}
    return {i.id: _clean(i.path) for i in items if i.path and _clean(i.path) not in {"", "."}}


def project_ids(workspace: Workspace) -> list[str]:
    try:
        return [i.id for i in workspace.list_items(PROJECTS, skip_invalid=True)]
    except NotFoundError:
        return []


def check_project(workspace: Workspace, project: str) -> None:
    known = project_ids(workspace)
    if project not in known:
        listing = ", ".join(known) if known else "none defined"
        raise NotFoundError(f"project {project} does not exist (known projects: {listing})")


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
