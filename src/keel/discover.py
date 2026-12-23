"""Find the projects of a hub folder: folders that are git repositories or hold a build file.

A plain, read-only scan (no AI): it looks two levels down, skips hidden and dependency folders, and does not
descend into a folder once that folder is a project. Remote URLs lose any credentials before they are shown.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from keel.errors import NotFoundError, ValidationError
from keel.gitinfo import is_repository, run_git, warm
from keel.ids import slug
from keel.importers import DESCRIPTION_CAP, describe_markdown
from keel.model import FieldValue, Item
from keel.projects import (
    PROJECTS,
    SKIP,
    folder_candidates,
    folder_projects,
    project_dir,
    registered_projects,
)
from keel.store import Workspace

MAX_DEPTH = 2
MARKERS: tuple[tuple[str, str], ...] = (
    ("build.gradle", "android/gradle"),
    ("build.gradle.kts", "android/gradle"),
    ("settings.gradle", "android/gradle"),
    ("Package.swift", "swift"),
    ("package.json", "node"),
    ("pyproject.toml", "python"),
    ("requirements.txt", "python"),
    ("setup.py", "python"),
    ("go.mod", "go"),
    ("Cargo.toml", "rust"),
    ("pom.xml", "java"),
    ("composer.json", "php"),
    ("Gemfile", "ruby"),
)
SUFFIXES: tuple[tuple[str, str], ...] = (
    (".xcodeproj", "ios"),
    (".xcworkspace", "ios"),
    (".sln", "dotnet"),
    (".csproj", "dotnet"),
)


@dataclass(frozen=True)
class Candidate:
    path: str  # relative to the project folder, with forward slashes
    id: str
    title: str
    description: str
    stack: str
    repository: str | None
    branch: str | None
    registered: bool

    def to_item(self) -> Item:
        fields: dict[str, FieldValue] = {}
        if self.stack:
            fields["stack"] = self.stack
        if self.repository:
            fields["repository"] = self.repository
        if self.branch:
            fields["branch"] = self.branch
        return Item(
            id=self.id,
            collection=PROJECTS,
            title=self.title,
            description=self.description,
            path=self.path,
            fields=fields,
        )

    def to_document(self) -> dict[str, object]:
        return {
            "path": self.path,
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "stack": self.stack,
            "repository": self.repository,
            "branch": self.branch,
            "registered": self.registered,
        }


def normalize_remote(remote: str) -> str | None:
    """An https URL for a git remote, without credentials; None when the remote is not a network address."""
    text = remote.strip()
    if not text:
        return None
    host: str
    path: str
    if "://" in text:
        parsed = urlparse(text)
        if parsed.scheme not in {"http", "https", "ssh", "git"} or not parsed.hostname:
            return None
        host, path = parsed.hostname, parsed.path
    elif "@" in text.split(":")[0] and ":" in text:
        host_part, path = text.split(":", 1)
        host = host_part.split("@", 1)[1]
        path = "/" + path.lstrip("/")
    else:
        return None
    path = path.removesuffix(".git").rstrip("/")
    return f"https://{host}{path}" if path else None


def _stack(folder: Path) -> list[str]:
    found: list[str] = []
    names = {p.name for p in folder.iterdir()}
    for marker, label in MARKERS:
        if marker in names and label not in found:
            found.append(label)
    for name in sorted(names):
        for suffix, label in SUFFIXES:
            if name.endswith(suffix) and label not in found:
                found.append(label)
    return found


def _describe(folder: Path, name: str) -> str:
    readme = next(
        (p for p in sorted(folder.glob("README*")) if p.suffix.lower() in {".md", ""}), None
    )
    if readme is not None:
        try:
            _, description = describe_markdown(
                readme.read_text(encoding="utf-8", errors="replace"), name
            )
        except OSError:
            return f"Project in {name}."
        if not description.startswith("Document:"):
            return description[:DESCRIPTION_CAP]
    return f"Project in {name}."


def _walk(folder: Path, depth: int, skipped: set[str], out: list[Path]) -> None:
    for entry in sorted(folder.iterdir()):
        if not entry.is_dir() or entry.name.startswith(".") or entry.name in skipped:
            continue
        if is_repository(entry) or _stack(entry):
            out.append(entry)
        elif depth < MAX_DEPTH:
            _walk(entry, depth + 1, skipped, out)


def project_folders(base: Path, ignore: set[str] | None = None) -> list[Path]:
    """The folders under `base` that look like projects (a git repository or a build file), before any workspace
    exists to register them in."""
    found: list[Path] = []
    _walk(base, 1, SKIP | (ignore or set()), found)
    return found


def discover(workspace: Workspace) -> list[Candidate]:
    """The project folders under the workspace's project folder, each marked registered or not."""
    base = project_dir(workspace).resolve()
    folders: list[Path] = []
    if workspace.projects_root:  # every folder under the root is a project
        folders = [base / path for path in folder_candidates(workspace).values()]
    else:
        _walk(base, 1, SKIP | set(workspace.projects_ignore), folders)
    registered = {
        i.path.strip("/") for i in registered_projects(workspace) if i.path
    }  # a folder alone is not registered
    taken = (
        {i.id for i in workspace.list_items(PROJECTS, skip_invalid=True)}
        if _has_projects(workspace)
        else set()
    )
    warm(
        (folder, question)
        for folder in folders
        if is_repository(folder)
        for question in (("config", "--get", "remote.origin.url"), ("branch", "--show-current"))
    )
    return [_candidate(base, folder, registered, taken) for folder in folders]


def _candidate(base: Path, folder: Path, registered: set[str], taken: set[str]) -> Candidate:
    """What Keel knows about one project folder; `taken` (ids in use) is updated with the id chosen."""
    relative = folder.relative_to(base).as_posix()
    project_id = slug(folder.name)
    if relative not in registered and project_id in taken:
        project_id = slug(relative.replace("/", "-"))
    taken.add(project_id)
    git = is_repository(folder)
    remote = run_git(folder, "config", "--get", "remote.origin.url") if git else None
    return Candidate(
        path=relative,
        id=project_id,
        title=folder.name,
        description=_describe(folder, folder.name),
        stack=", ".join(_stack(folder)),
        repository=normalize_remote(remote) if remote else None,
        branch=(run_git(folder, "branch", "--show-current") or None) if git else None,
        registered=relative in registered,
    )


def track_folder(workspace: Workspace, relative: str) -> Candidate | None:
    """Track one folder, chosen by a person (for example in the folder picker), as a project. The folder must
    exist inside the project folder and not be hidden or inside `.keel`. Returns the new project, or None when
    the folder is already tracked."""
    base = project_dir(workspace).resolve()
    folder = (base / relative.strip().strip("/")).resolve()
    try:
        parts = folder.relative_to(base).parts
    except ValueError:
        raise ValidationError("that folder is outside the project folder") from None
    if not parts or not folder.is_dir() or any(p.startswith(".") for p in parts):
        raise ValidationError("choose an existing, visible folder inside the project folder")
    registered = {i.path.strip("/") for i in registered_projects(workspace) if i.path}
    if "/".join(parts) in registered:
        return None
    taken = {i.id for i in registered_projects(workspace)}
    candidate = _candidate(base, folder, registered, taken)
    workspace.add_item(candidate.to_item())
    return candidate


def _has_projects(workspace: Workspace) -> bool:
    return any(c.id == PROJECTS for c in workspace.list_collections(skip_invalid=True))


def ensure_registered(workspace: Workspace, project: str) -> bool:
    """With automatic tracking, give a project that exists only as a folder its record in `projects`, the first
    time work is filed against it. Returns whether a record was created; without automatic tracking, or for a
    project that is registered or not a folder of the workspace, nothing happens."""
    if not workspace.projects_auto or project not in folder_projects(workspace):
        return False
    if not _has_projects(workspace) or project in {i.id for i in workspace.list_items(PROJECTS)}:
        return False
    return track(workspace, [project]) == [project]


def track(workspace: Workspace, ids: list[str]) -> list[str]:
    """Register the found folders `ids` as projects. Returns the ids registered now; one already registered is
    skipped, one that is no folder of the workspace raises NotFoundError (and nothing is registered)."""
    found = {c.id: c for c in discover(workspace)}
    unknown = [i for i in ids if i not in found]
    if unknown:
        raise NotFoundError(
            f"no folder to track as {', '.join(unknown)} (found: {', '.join(found) or 'none'})"
        )
    done = []
    for project in ids:
        if not found[project].registered:
            workspace.add_item(found[project].to_item())
            done.append(project)
    return done


def untrack(workspace: Workspace, project: str) -> None:
    """Stop tracking a project: remove its record and, when its folder is under the projects root, ignore the
    folder so it is not suggested again. Its todos and docs stay where they are."""
    record = next((i for i in registered_projects(workspace) if i.id == project), None)
    if record is None:
        raise NotFoundError(f"project {project} is not tracked")
    workspace.delete_item(PROJECTS, project)
    root = workspace.projects_root
    if root and record.path and record.path.strip("/").startswith(root.strip("/") + "/"):
        name = record.path.strip("/").split("/")[-1]
        workspace.set_projects(root, [*workspace.projects_ignore, name])


def overview(workspace: Workspace) -> list[dict[str, object]]:
    """Every project and folder the workspace knows, for listing: tracked (registered, or counted because the
    root is tracked automatically) or found (only suggested), and whether its folder exists."""
    automatic = set(folder_projects(workspace))
    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    for candidate in discover(workspace):
        seen.add(candidate.id)
        tracked = candidate.registered or candidate.id in automatic
        rows.append(
            {
                "id": candidate.id,
                "path": candidate.path,
                "state": "tracked" if tracked else "found",
                "folder": True,
            }
        )
    base = project_dir(workspace)
    for item in registered_projects(workspace):
        if item.id not in seen:
            exists = item.path is not None and (base / item.path).is_dir()
            rows.append(
                {"id": item.id, "path": item.path or "", "state": "tracked", "folder": exists}
            )
    return rows
