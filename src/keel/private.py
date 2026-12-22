"""Where the workspace lives: in the project's own repository, or in a repository of its own that the project ignores.

Both are fine. A private project repository can hold `.keel/` next to the code, reviewed and merged with it. A public
one should not publish its todos, notes and docs, so the workspace goes in a repository of its own (private if the
person wants) and the project's `.git/info/exclude` hides it. That file is local to one clone, so the project's
`.gitignore` is never touched and nothing shows up in a pull request.

The person decides, in the terminal (`keel private`) or on the Setup page; neither is a default, and Keel never guesses
from a remote's address or goes online to find out. The answer is kept in `local/` of the workspace, per machine.

It uses the installed `git`, so Keel never handles a token and a private remote just works. Every call turns git hooks
off, so a hook in a cloned workspace cannot run. Nothing here commits to the project's repository or rewrites history,
and nothing deletes a file.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from keel.errors import ConflictError, KeelError, NotFoundError, ValidationError
from keel.stamp import read_stamp
from keel.store import Workspace

CHOICE_FILE = "workspace-home"
PROJECT, SEPARATE = "project", "separate"
BEGIN = "# >>> keel: the workspace is kept out of this repository (keel private)"
END = "# <<< keel"
LOCAL_LINE = "local/"
MESSAGE = "Keel workspace"

# What Keel itself generates in the project folder (not the workspace). Hidden only while untracked: a file the
# project already tracks stays where it is, and is reported.
GENERATED = (".mcp.json", "AGENTS.md", ".claude/settings.json")
GENERATED_FOLDERS = (".claude/skills/keel", ".claude/skills/keel-onboard")


# -- git -------------------------------------------------------------------------------------------------


def git(
    folder: Path, *args: str, timeout: int = 60, check: bool = False
) -> subprocess.CompletedProcess[str]:
    """`git -C folder args`, with hooks and the `ext::` transport off. A missing git or a hung call is an error in
    plain words. With `check`, a non-zero exit is an error carrying git's own message."""
    env = dict(os.environ)
    if not sys.stdin.isatty():
        env["GIT_TERMINAL_PROMPT"] = "0"  # a page or an agent cannot type a password
    command = [
        "git",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "protocol.ext.allow=never",
        "-C",
        str(folder),
        *args,
    ]
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=timeout, check=False, env=env
        )
    except FileNotFoundError as error:
        raise ConflictError("git is not installed, or is not on the PATH") from error
    except subprocess.TimeoutExpired as error:
        raise ConflictError(f"git {args[0]} took longer than {timeout} seconds") from error
    except OSError as error:
        raise ConflictError(f"git could not run: {error}") from error
    if check and done.returncode != 0:
        raise ConflictError(said(done) or f"git {args[0]} failed")
    return done


def said(done: subprocess.CompletedProcess[str]) -> str:
    text = (done.stderr or done.stdout or "").strip()
    return " ".join(text.splitlines()[:3])


def _out(done: subprocess.CompletedProcess[str]) -> str:
    return done.stdout.strip() if done.returncode == 0 else ""


def toplevel(folder: Path) -> Path | None:
    top = _out(git(folder, "rev-parse", "--show-toplevel", timeout=10))
    return Path(top).resolve() if top else None


# -- where things are now ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Layout:
    project: Path
    applies: bool  # the workspace is a `.keel` folder inside a git work tree: there is something to decide
    own_repo: bool  # `.keel` is a repository of its own
    hidden: bool  # the project's repository ignores `.keel`
    tracked: tuple[str, ...]  # files under `.keel` that the project's repository tracks
    remote: str | None  # the workspace repository's `origin`
    choice: str | None  # what the person said on this machine

    @property
    def settled(self) -> bool:
        """Nothing left to ask: not applicable, kept out and done, or kept in on purpose."""
        if not self.applies:
            return True
        if self.own_repo and self.hidden:
            return True
        return self.choice == PROJECT and not self.own_repo


def project_of(ws: Workspace) -> Path:
    return ws.root.parent if ws.root.name == ".keel" else ws.root


def choice_of(ws: Workspace) -> str | None:
    path = ws.root / "local" / CHOICE_FILE
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text if text in (PROJECT, SEPARATE) else None


def record_choice(ws: Workspace, choice: str) -> None:
    path = ws.root / "local" / CHOICE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(choice + "\n", encoding="utf-8")


def _ignored(project: Path, rel: str) -> bool:
    return git(project, "check-ignore", "-q", "--", rel, timeout=10).returncode == 0


def _tracked(project: Path, rel: str) -> list[str]:
    done = git(project, "ls-files", "-z", "--", rel, timeout=20)
    return [p for p in done.stdout.split("\0") if p] if done.returncode == 0 else []


def layout(ws: Workspace) -> Layout:
    project = project_of(ws)
    inside = ws.root.name == ".keel" and toplevel(project) is not None
    own = (ws.root / ".git").exists()
    remote = _out(git(ws.root, "remote", "get-url", "origin", timeout=10)) if own else ""
    return Layout(
        project,
        applies=inside,
        own_repo=own,
        hidden=inside and _ignored(project, ".keel"),
        tracked=tuple(_tracked(project, ".keel")) if inside else (),
        remote=remote or None,
        choice=choice_of(ws),
    )


# -- the plan, shown before anything is changed ------------------------------------------------------------


@dataclass(frozen=True)
class Plan:
    hide: tuple[str, ...]  # paths, relative to the project, that go into .git/info/exclude
    kept: tuple[tuple[str, str], ...]  # (path, why it stays visible)
    untrack: tuple[str, ...]  # files the project's repository tracks now
    make_repo: bool  # `.keel` has no repository of its own yet
    exclude_file: Path

    def lines(self) -> list[str]:
        out = [
            f"Hide from this project's repository (added to {self.exclude_file}, local to this clone):"
        ]
        out += [f"  {p}" for p in self.hide]
        if self.make_repo:
            out.append(
                "Make .keel/ a git repository of its own, with one first commit (local/ is never in it)."
            )
        if self.untrack:
            out.append(
                f"Stop tracking {len(self.untrack)} file(s) under .keel/ in this project's repository "
                "(staged for removal, never committed for you). They stay in its history."
            )
        for path, why in self.kept:
            out.append(f"Left as it is: {path} ({why})")
        return out


def generated_files(project: Path) -> list[str]:
    """The files and folders in the project that Keel generated and that exist now."""
    found = [p for p in GENERATED if (project / p).exists()]
    found += [p for p in GENERATED_FOLDERS if (project / p).is_dir()]
    commands = project / ".claude" / "commands"
    if commands.is_dir():
        for path in sorted(commands.glob("*.md")):
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if read_stamp(text) is not None:
                found.append(f".claude/commands/{path.name}")
    return found


def exclude_path(project: Path) -> Path:
    where = _out(git(project, "rev-parse", "--git-path", "info/exclude", timeout=10))
    if not where:
        raise ValidationError(
            f"{project} is not inside a git repository: there is nothing to keep it out of"
        )
    path = Path(where)
    return path if path.is_absolute() else project / path


def plan(ws: Workspace, *, agent_files: bool = True) -> Plan:
    if ws.root.name != ".keel":
        raise ValidationError(
            "this workspace is the project folder itself: there is nothing to hide"
        )
    project = project_of(ws)
    if toplevel(project) is None:
        raise ValidationError(
            f"{project} is not inside a git repository: there is nothing to keep the workspace out of"
        )
    hide = [".keel/"]
    kept: list[tuple[str, str]] = []
    if agent_files:
        for path in generated_files(project):
            if _tracked(project, path):
                kept.append(
                    (
                        path,
                        "the project's repository already tracks it, and it holds instructions, no todos",
                    )
                )
            else:
                hide.append(path + ("/" if (project / path).is_dir() else ""))
    return Plan(
        hide=tuple(hide),
        kept=tuple(kept),
        untrack=tuple(_tracked(project, ".keel")),
        make_repo=not (ws.root / ".git").exists(),
        exclude_file=exclude_path(project),
    )


# -- doing it -------------------------------------------------------------------------------------------


def _block(project: Path, hide: tuple[str, ...]) -> str:
    top = toplevel(project)
    assert top is not None
    rel = project.resolve().relative_to(top).as_posix()
    prefix = "/" if rel == "." else f"/{rel}/"
    lines = [BEGIN] + [prefix + p for p in hide] + [END]
    return "\n".join(lines) + "\n"


def _without_block(text: str) -> str:
    return re.sub(rf"(?ms)^{re.escape(BEGIN)}\n.*?^{re.escape(END)}\n", "", text)


def write_exclude(project: Path, hide: tuple[str, ...]) -> Path:
    """Put Keel's block in `.git/info/exclude`, replacing an earlier one and leaving every other line as it is."""
    path = exclude_path(project)
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    text = _without_block(text)
    if text and not text.endswith("\n"):
        text += "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + _block(project, hide), encoding="utf-8")
    return path


def _clean_remote(url: str) -> str:
    url = url.strip()
    if (
        not url
        or url.startswith("-")
        or any(c in url for c in "\n\r\0")
        or url.lower().startswith("ext::")
    ):
        raise ValidationError("that is not a repository address Keel will use")
    return url


def ensure_local_ignored(root: Path) -> None:
    path = root / ".gitignore"
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    if LOCAL_LINE not in (line.strip() for line in text.splitlines()):
        path.write_text(
            text + ("" if not text or text.endswith("\n") else "\n") + LOCAL_LINE + "\n",
            encoding="utf-8",
        )


def _first_commit(root: Path) -> str | None:
    """Make `.keel` a repository with one commit. Returns a note when the commit could not be made."""
    if git(root, "init", "-q", "-b", "main").returncode != 0:
        git(root, "init", "-q", check=True)  # a git older than 2.28 has no -b
    ensure_local_ignored(root)
    git(root, "add", "-A", check=True)
    if git(root, "ls-files", "--", "local").stdout.strip():
        raise ConflictError(
            "local/ would be committed; remove it from the index and run this again"
        )
    done = git(root, "commit", "-q", "-m", MESSAGE)
    if done.returncode != 0:
        return f"The first commit was not made ({said(done)}). Set git's user.name and user.email, then run keel save."
    return None


def apply(
    ws: Workspace,
    the_plan: Plan,
    *,
    remote: str | None = None,
    untrack: bool = False,
) -> list[str]:
    """Do what the plan says, in an order that leaves the project's repository untouched until the last step that
    must change it. Returns what was done, in words."""
    project = project_of(ws)
    done: list[str] = []
    wanted = _clean_remote(remote) if remote else None
    if untrack and the_plan.untrack:
        git(project, "rm", "-r", "--cached", "-q", "--", ".keel", check=True, timeout=120)
        done.append(
            f"stopped tracking {len(the_plan.untrack)} file(s) under .keel/ (staged: commit it; "
            "the old copies stay in the repository's history)"
        )
    path = write_exclude(project, the_plan.hide)
    done.append(f"hid {len(the_plan.hide)} path(s) in {path}")
    if the_plan.make_repo:
        note = _first_commit(ws.root)
        done.append("made .keel/ a repository of its own")
        if note:
            done.append(note)
    if wanted:
        have = git(ws.root, "remote", "get-url", "origin", timeout=10).returncode == 0
        git(ws.root, "remote", "set-url" if have else "add", "origin", wanted, check=True)
        done.append("set the workspace repository's remote (nothing was sent)")
    record_choice(ws, SEPARATE)
    return done


def keep_in_project(ws: Workspace) -> str:
    """The person chose to keep the workspace in the project's repository: remember it, so setup stops asking."""
    if (ws.root / ".git").exists():
        raise ConflictError(
            ".keel/ is already a repository of its own; to move it back, copy it out and remove .keel/.git yourself"
        )
    record_choice(ws, PROJECT)
    return "kept in the project's repository; setup will not ask again"


def clone(project: Path, url: str, *, agent_files: bool = True) -> list[str]:
    """A new machine: clone the workspace's own repository into `.keel` and hide it from the project."""
    target = project / ".keel"
    if target.exists() and any(target.iterdir()):
        raise ConflictError(f"{target} already exists and is not empty")
    wanted = _clean_remote(url)
    done_clone = git(project, "clone", "-q", "--", wanted, ".keel", timeout=300)
    if done_clone.returncode != 0:
        raise ConflictError(said(done_clone) or "git clone failed")
    try:
        ws = Workspace.open(target)
    except NotFoundError as error:
        raise ConflictError(
            "cloned, but that repository is not a Keel workspace (it has no keel.config.json); "
            f"it is at {target} for you to look at"
        ) from error
    notes = [f"cloned the workspace into {target}"]
    if toplevel(project) is not None:
        hidden = plan(ws, agent_files=agent_files).hide
        notes.append(f"hid {len(hidden)} path(s) in {write_exclude(project, hidden)}")
    record_choice(ws, SEPARATE)
    notes.append(
        "the agent files are not in the repository: recreate them with "
        "`keel init-agent --write all` (and `--write hooks`, `--write mcp` if you use them)"
    )
    return notes


# -- asking ----------------------------------------------------------------------------------------------

QUESTION = (
    "Where should the workspace live? .keel/ holds your todos, notes and docs.\n"
    "  1  in this repository: reviewed and merged with the code (fine for a private repository)\n"
    "  2  out of it, in a repository of its own that this project ignores (right for a public one)"
)


def ask_home(
    ws: Workspace,
    *,
    ask: Callable[[str], str] | None = None,
    out: Callable[[str], None] = print,
) -> str | None:
    """The question, at a terminal. Returns "project", "separate" or None (not now). Changes nothing until a yes."""
    ask = ask or input
    here = layout(ws)
    if here.settled:
        return here.choice
    out(QUESTION)
    reply = ask("1, 2 or [n]ot now: ").strip().lower()
    if reply == "1":
        out(keep_in_project(ws))
        return PROJECT
    if reply != "2":
        out("ok, not now. `keel private` asks again.")
        return None
    return SEPARATE if keep_out(ws, ask=ask, out=out) else None


def keep_out(
    ws: Workspace,
    *,
    ask: Callable[[str], str] | None = None,
    out: Callable[[str], None] = print,
    remote: str | None = None,
    agent_files: bool = True,
) -> bool:
    """Show what keeping the workspace out of the project's repository would do, and do it after a typed yes.
    Returns whether it was done. Asks for the workspace repository's address unless one was given."""
    ask = ask or input
    the_plan = plan(ws, agent_files=agent_files)
    out("\n".join(the_plan.lines()))
    address = remote
    if address is None:
        address = ask("Address of the workspace's own repository (empty for none yet): ").strip()
    if ask("Type yes to do this: ").strip().lower() != "yes":
        out("nothing was changed")
        return False
    untrack = False
    if the_plan.untrack:
        untrack = (
            ask("Stop tracking the .keel/ files this project already commits? Type yes: ")
            .strip()
            .lower()
            == "yes"
        )
    for line in apply(ws, the_plan, remote=address or None, untrack=untrack):
        out(line)
    return True


# -- the doctor's view ---------------------------------------------------------------------------------


def problems(ws: Workspace) -> list[str]:
    """Warnings when what is on disk does not match what the person chose on this machine."""
    try:
        here = layout(ws)
    except KeelError:
        return []
    if not here.applies or here.choice != SEPARATE:
        return []
    found = []
    if here.tracked:
        found.append(
            f"you chose to keep .keel/ out of this project's repository, but it tracks {len(here.tracked)} file(s) "
            "there; keel private stops tracking them"
        )
    elif not here.hidden:
        found.append(
            "you chose to keep .keel/ out of this project's repository, but it does not ignore it yet: run keel private"
        )
    return found
