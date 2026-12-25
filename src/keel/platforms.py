"""What kind of project this is, and what that changes for the crew: the spec its work must meet, a check to suggest
and the program its writers may run. The steps of a job are the same everywhere (the generic skills); only the spec
differs. Both are saved copies the owner fetched, so nothing is read from the web while an agent works."""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from keel import skills
from keel.errors import KeelError

SITE = "https://qref.eknath.dev"
READ_CAP = 200_000  # characters of one build file


@dataclass(frozen=True)
class Platform:
    id: str
    title: str
    spec: str


PLATFORMS = {
    p.id: p
    for p in (
        Platform("web", "Web", "web-app-spec"),
        Platform("android", "Android", "android-app-spec"),
        Platform("cmp", "Compose Multiplatform", "compose-multiplatform-app-spec"),
        Platform("ios", "iOS", "ios-app-spec"),
        Platform("macos", "macOS", "macos-app-spec"),
        Platform("windows", "Windows", "windows-app-spec"),
        Platform("cli", "Command line", "command-line-tool-spec"),
    )
}

# what a role is given on any platform; the platform's spec is added for the roles that design, build or judge
GENERIC = {
    "worker": ("making-a-change",),
    "qa": ("verifying-work",),
    "closer": ("handing-over-work",),
}
MEETS_SPEC = frozenset({"planner", "designer", "worker", "qa", "reviewer"})


def _read(path: Path) -> str:
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            return handle.read(READ_CAP)
    except OSError:
        return ""


def _any(folder: Path, *patterns: str) -> bool:
    return any(next(folder.glob(pattern), None) for pattern in patterns)


def _gradle(folder: Path) -> str:
    """The build files' text; "" for a project that is not Gradle."""
    if not _any(folder, "settings.gradle*", "build.gradle*"):
        return ""
    files: Iterable[Path] = (
        *sorted(folder.glob("*.gradle*")),
        folder / "gradle" / "libs.versions.toml",
        *sorted(folder.glob("*/build.gradle*"))[:40],
    )
    return "\n".join(_read(f) for f in files) or " "


def detect(folder: Path) -> str:
    """The platform the project's files name; "" when they name none."""
    if built := _gradle(folder):
        if "org.jetbrains.compose" in built:
            return "cmp"
        return "android" if "com.android." in built else "cli"
    if _any(folder, "*.xcodeproj", "*.xcworkspace"):
        project = next(folder.glob("*.xcodeproj/project.pbxproj"), None)
        return "macos" if project and "SDKROOT = macosx" in _read(project) else "ios"
    if _any(folder, "hugo.*", "package.json", "index.html"):
        return "web"
    if _any(folder, "*.sln", "*.csproj"):
        return "windows"
    if _any(folder, "pyproject.toml", "go.mod", "Cargo.toml", "Package.swift", "*.sh"):
        return "cli"
    return ""


def of(folder: Path, chosen: str = "") -> str:
    """The owner's choice for the project, else what its files say."""
    return chosen if chosen in PLATFORMS else detect(folder)


def suggested_check(folder: Path) -> str:
    """A check for a project Keel does not run one for by itself. It runs only after the owner's yes."""
    if not (folder / "gradlew").is_file() or not (built := _gradle(folder)):
        return ""
    if "org.jetbrains.compose" in built:
        named = re.search(r"\bjvm\(\s*\"(\w+)\"", built)
        return f"./gradlew {named[1] if named else 'jvm'}Test"
    return "./gradlew testDebugUnitTest" if "com.android." in built else "./gradlew test"


def tools_for(check: str) -> list[str]:
    """What a writer may run once the owner allowed this check: Gradle itself, or exactly that command."""
    try:
        words = shlex.split(check)
    except ValueError:
        return []
    if not words or any(c in check for c in ",()*\n"):
        return []
    return ["Bash(./gradlew:*)"] if words[0] == "./gradlew" else [f"Bash({check}:*)"]


def address(name: str) -> str:
    """Where a standard page is published. A spec has no skill file, so its Markdown copy is taken."""
    if name.endswith("-spec"):
        return f"{SITE}/specs/{name}/index.md"
    return f"{SITE}/skills/{name}/skill.md"


def names_for(role: str, platform: str) -> list[str]:
    names = list(GENERIC.get(role, ()))
    if role in MEETS_SPEC and platform in PLATFORMS:
        names.append(PLATFORMS[platform].spec)
    return names


def standard(platforms: Iterable[str]) -> list[str]:
    """Every page the crew uses for these platforms."""
    specs = [PLATFORMS[p].spec for p in dict.fromkeys(platforms) if p in PLATFORMS]
    return [name for names in GENERIC.values() for name in names] + specs


def fetch_standard(root: Path, platforms: Iterable[str]) -> tuple[list[str], list[str]]:
    """Save a first copy of each page not here yet; what was saved, and what could not be."""
    got, failed = [], []
    for name in standard(platforms):
        if skills.saved(root, name):
            continue
        try:
            skills.keep(root, address(name))
        except KeelError as error:
            failed.append(f"{name}: {error}")
            continue
        if name.endswith("-spec"):
            skills.set_kind(root, name, "spec")
        got.append(name)
    return got, failed


def addresses(root: Path, role: str, platform: str, own: list[str]) -> list[str]:
    """The role's own skills, then the standard ones that are saved here and not already among them."""
    have = {skills.name_for(root, url) for url in own}
    more = [n for n in names_for(role, platform) if n not in have and skills.saved(root, n)]
    return [*own, *(skills.source(root, n) or address(n) for n in more)]
