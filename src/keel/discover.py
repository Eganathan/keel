"""Find the projects of a hub folder: folders that are git repositories or hold a build file.

A plain, read-only scan (no AI): it looks two levels down, skips hidden and dependency folders, and does not
descend into a folder once that folder is a project. Remote URLs lose any credentials before they are shown.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from keel.gitinfo import is_repository, run_git
from keel.ids import slug
from keel.importers import DESCRIPTION_CAP, describe_markdown
from keel.model import FieldValue, Item
from keel.projects import PROJECTS, SKIP, folder_projects, project_dir, registered_projects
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


def _walk(base: Path, folder: Path, depth: int, out: list[Path]) -> None:
    for entry in sorted(folder.iterdir()):
        if not entry.is_dir() or entry.name.startswith(".") or entry.name in SKIP:
            continue
        if is_repository(entry) or _stack(entry):
            out.append(entry)
        elif depth < MAX_DEPTH:
            _walk(base, entry, depth + 1, out)


def discover(workspace: Workspace) -> list[Candidate]:
    """The project folders under the workspace's project folder, each marked registered or not."""
    base = project_dir(workspace).resolve()
    folders: list[Path] = []
    if workspace.projects_root:  # every folder under the root is a project
        folders = [base / path for path in folder_projects(workspace).values()]
    else:
        _walk(base, base, 1, folders)
    registered = {
        i.path.strip("/") for i in registered_projects(workspace) if i.path
    }  # a folder alone is not registered
    taken = (
        {i.id for i in workspace.list_items(PROJECTS, skip_invalid=True)}
        if _has_projects(workspace)
        else set()
    )
    found: list[Candidate] = []
    for folder in folders:
        relative = folder.relative_to(base).as_posix()
        project_id = slug(folder.name)
        if relative not in registered and project_id in taken:
            project_id = slug(relative.replace("/", "-"))
        taken.add(project_id)
        remote = (
            run_git(folder, "config", "--get", "remote.origin.url")
            if is_repository(folder)
            else None
        )
        found.append(
            Candidate(
                path=relative,
                id=project_id,
                title=folder.name,
                description=_describe(folder, folder.name),
                stack=", ".join(_stack(folder)),
                repository=normalize_remote(remote) if remote else None,
                branch=run_git(folder, "branch", "--show-current") or None
                if is_repository(folder)
                else None,
                registered=relative in registered,
            )
        )
    return found


def _has_projects(workspace: Workspace) -> bool:
    return any(c.id == PROJECTS for c in workspace.list_collections(skip_invalid=True))


def ensure_registered(workspace: Workspace, project: str) -> bool:
    """Give a project that exists only as a folder its record in `projects`, the first time work is filed
    against it. Returns whether a record was created; a project that is already registered, or is not a folder
    of the workspace, is left alone."""
    if not _has_projects(workspace) or project in {i.id for i in workspace.list_items(PROJECTS)}:
        return False
    for candidate in discover(workspace):
        if candidate.id == project and not candidate.registered:
            workspace.add_item(candidate.to_item())
            return True
    return False
