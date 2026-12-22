"""Save and sync a workspace that lives in a repository of its own (see `keel.private`).

Plain git does the work, so Keel never handles a token. Items are one file each, so two machines that changed
different items merge without a word. Three things stand between a remote and the workspace:

- Incoming changes are shown before anything is applied (`preview`), and a push needs the same yes.
- Nothing is applied that tracks `local/` (audit log, approvals), holds a symlink, or is not a Keel workspace.
- The doctor runs on the merged result; if that is worse than before, the workspace goes back to the commit it was at.

An action or mode that arrives is not approved here: approval is kept per machine, so it waits for a person.
These are commands for a person (the page or a terminal); there is no tool for an agent, so an agent cannot push the
workspace's repository.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from keel.doctor import diagnose
from keel.errors import ConflictError
from keel.private import LOCAL_LINE, ensure_local_ignored, git, said
from keel.store import Workspace

NETWORK = 180  # seconds a fetch or a push may take
NOT_SEPARATE = (
    "the workspace is not in a repository of its own: run keel private (or use the Setup page)"
)


@dataclass(frozen=True)
class Status:
    problem: str | None  # why sync is not possible, in words; None when it is
    branch: str = ""
    remote: str | None = None
    changed: int = 0  # files changed since the last commit
    ahead: int | None = (
        None  # commits not on the remote, as last fetched (None: the remote has no such branch)
    )
    behind: int | None = None  # commits on the remote that are not here

    @property
    def ready(self) -> bool:
        return self.problem is None


def status(ws: Workspace) -> Status:
    if not (ws.root / ".git").exists():
        return Status(NOT_SEPARATE)
    remote = git(ws.root, "remote", "get-url", "origin", timeout=10)
    if remote.returncode != 0:
        return Status(
            "the workspace's repository has no remote: add one with keel private --remote ADDRESS"
        )
    branch = git(ws.root, "rev-parse", "--abbrev-ref", "HEAD", timeout=10).stdout.strip()
    if not branch or branch == "HEAD":
        return Status(
            "the workspace's repository is not on a branch; check it out and run this again"
        )
    changed = len([ln for ln in git(ws.root, "status", "--porcelain").stdout.splitlines() if ln])
    ahead = behind = None
    counts = git(
        ws.root, "rev-list", "--left-right", "--count", f"HEAD...origin/{branch}", timeout=20
    )
    if counts.returncode == 0:
        left, right = counts.stdout.split()
        ahead, behind = int(left), int(right)
    return Status(None, branch, remote.stdout.strip(), changed, ahead, behind)


# -- reading changes --------------------------------------------------------------------------------------


def _kind(path: str) -> str:
    parts = path.split("/")
    if parts[0] == "collections" and len(parts) > 1:
        return parts[1]
    if path == "keel.config.json":
        return "settings"
    return parts[0] if len(parts) > 1 else "other"


def summarize(lines: list[str]) -> list[str]:
    """`git diff --name-status` lines as short words: `todos: 2 changed, 1 added`."""
    words = {"A": "added", "M": "changed", "D": "removed"}
    counts: dict[str, Counter[str]] = {}
    for line in lines:
        letter, _, path = line.partition("\t")
        if not path:
            continue
        counts.setdefault(_kind(path.split("\t")[-1]), Counter())[
            words.get(letter[:1], "changed")
        ] += 1
    return [
        f"{kind}: " + ", ".join(f"{n} {word}" for word, n in c.items())
        for kind, c in sorted(counts.items())
    ]


def _changed_ids(lines: list[str], folder: str) -> list[str]:
    found = []
    for line in lines:
        path = line.partition("\t")[2].split("\t")[-1]
        parts = path.split("/")
        if parts[0] == folder and len(parts) > 1:
            found.append(parts[1].removesuffix(".md").removesuffix(".json"))
    return sorted(set(found))


# -- save ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Saved:
    committed: bool
    message: str = ""
    files: int = 0


def save(ws: Workspace, message: str | None = None) -> Saved:
    """Commit what changed since the last commit. Local only: nothing is sent anywhere."""
    if not (ws.root / ".git").exists():
        raise ConflictError(NOT_SEPARATE)
    ensure_local_ignored(ws.root)
    git(ws.root, "add", "-A", check=True)
    if git(ws.root, "ls-files", "--", "local").stdout.strip():
        raise ConflictError(
            "local/ is tracked in the workspace's repository; remove it from the index first"
        )
    if git(ws.root, "diff", "--cached", "--quiet").returncode == 0:
        return Saved(False)
    changes = git(ws.root, "diff", "--cached", "--name-status").stdout.splitlines()
    text = (message or "").strip() or "Keel: " + "; ".join(summarize(changes))
    done = git(ws.root, "commit", "-q", "-m", text)
    if done.returncode != 0:
        raise ConflictError(
            f"the commit was not made ({said(done)}). Set git's user.name and user.email, then try again."
        )
    return Saved(True, text, len(changes))


# -- looking before applying ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Preview:
    status: Status
    incoming: list[str] = field(default_factory=list)  # `todos: 2 changed`
    commits_in: int = 0
    actions_in: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)  # why the incoming data would not be applied

    def lines(self) -> list[str]:
        """What a person reads before saying yes."""
        s = self.status
        out = [f"Workspace repository: branch {s.branch} on {s.remote}"]
        if s.changed:
            out.append(f"Not saved yet: {s.changed} file(s); sync saves them first.")
        if s.behind is None:
            out.append("The remote has no such branch yet: sync will create it.")
        elif s.behind:
            out.append(
                f"Coming in: {s.behind} commit(s)"
                + (": " + "; ".join(self.incoming) if self.incoming else ".")
            )
        if s.ahead:
            out.append(f"Going out: {s.ahead} commit(s).")
        if self.actions_in:
            out.append(
                f"Actions or modes arriving: {', '.join(self.actions_in)}; they wait for approval on this machine."
            )
        out += [f"Refused: {why}" for why in self.refused]
        if len(out) == 1:
            out.append("Already in step.")
        return out

    @property
    def pushes(self) -> bool:
        """There is something to send (or the remote has no such branch yet)."""
        s = self.status
        return s.changed > 0 or s.ahead is None or bool(s.ahead)


def _refusals(ws: Workspace, upstream: str) -> list[str]:
    found = []
    tree = git(ws.root, "ls-tree", "-r", upstream, timeout=60)
    if tree.returncode != 0:
        return [f"could not read what the remote holds ({said(tree)})"]
    names = {}
    for line in tree.stdout.splitlines():
        meta, _, path = line.partition("\t")
        names[path] = meta.split()[0]
    if "keel.config.json" not in names:
        found.append("the remote branch is not a Keel workspace (it has no keel.config.json)")
    links = sorted(p for p, mode in names.items() if mode == "120000")
    if links:
        found.append(
            f"the remote holds {len(links)} symbolic link(s), which Keel will not apply: {links[0]}"
        )
    if any(p == LOCAL_LINE.rstrip("/") or p.startswith(LOCAL_LINE) for p in names):
        found.append(
            "the remote holds a local/ folder (audit log and approvals), which must never be shared"
        )
    return found


def preview(ws: Workspace) -> Preview:
    """Fetch, and say what would come in. Changes nothing in the workspace."""
    state = status(ws)
    if state.problem:
        raise ConflictError(state.problem)
    git(ws.root, "fetch", "-q", "origin", timeout=NETWORK, check=True)
    state = status(ws)
    upstream = f"origin/{state.branch}"
    if state.behind is None:  # the remote has no such branch yet
        return Preview(state)
    refused = _refusals(ws, upstream) if state.behind else []
    lines = (
        git(ws.root, "diff", "--name-status", f"HEAD...{upstream}", timeout=60).stdout.splitlines()
        if state.behind
        else []
    )
    return Preview(
        state,
        summarize(lines),
        state.behind,
        _changed_ids(lines, "actions") + _changed_ids(lines, "modes"),
        refused,
    )


# -- doing it --------------------------------------------------------------------------------------------


def _conflicts(ws: Workspace) -> list[str]:
    names = git(ws.root, "diff", "--name-only", "--diff-filter=U").stdout.splitlines()
    return sorted({n.split("/")[-1].removesuffix(".json") for n in names if n})


def run(ws: Workspace, *, push: bool = True) -> list[str]:
    """Save, bring in what the remote has, check it, then send what is new. The caller has the person's yes.
    Returns what was done, in words; a refusal or a failure is an error, with the workspace as it was."""
    notes: list[str] = []
    saved = save(ws)
    if saved.committed:
        notes.append(f"saved {saved.files} file(s): {saved.message}")
    seen = preview(ws)
    if seen.refused:
        raise ConflictError("; ".join(seen.refused) + ". Nothing was applied.")
    state = seen.status
    upstream = f"origin/{state.branch}"
    if state.behind:
        before = git(ws.root, "rev-parse", "HEAD", check=True).stdout.strip()
        errors_before = diagnose(ws.root).errors
        fast = git(ws.root, "merge-base", "--is-ancestor", "HEAD", upstream).returncode == 0
        args = ["merge", "--ff-only", upstream] if fast else ["merge", "--no-edit", upstream]
        done = git(ws.root, *args, timeout=120)
        if done.returncode != 0:
            clash = _conflicts(ws)
            git(ws.root, "merge", "--abort")
            if clash:
                raise ConflictError(
                    f"the same item changed on both machines: {', '.join(clash[:5])}. Nothing was changed. "
                    f"To resolve it, run git -C .keel merge {upstream}, edit the files git names, "
                    "commit, then run this again."
                )
            raise ConflictError(
                f"the merge did not go through ({said(done)}). Nothing was changed."
            )
        errors_after = diagnose(ws.root).errors
        if errors_after > errors_before:
            git(ws.root, "reset", "--hard", before, check=True)
            raise ConflictError(
                f"what came in failed the doctor ({errors_after} error(s), was {errors_before}); the workspace "
                "is back to how it was. Run keel doctor on the machine that sent it."
            )
        notes.append(
            f"brought in {state.behind} commit(s) ({'fast-forward' if fast else 'merged'}): "
            + ("; ".join(seen.incoming) or "no item changes")
        )
        if seen.actions_in:
            notes.append(
                f"{', '.join(seen.actions_in)} arrived and wait for approval on this machine "
                "(keel actions approve, or the Controls page)"
            )
    if push:
        after = status(ws)
        if after.ahead or after.ahead is None:
            first = after.behind is None
            sent = git(
                ws.root,
                "push",
                "-q",
                *(["-u"] if first else []),
                "origin",
                state.branch,
                timeout=NETWORK,
            )
            if sent.returncode != 0:
                raise ConflictError(
                    f"the remote did not accept the push ({said(sent)}). Run this again to bring in what is new."
                )
            notes.append(f"sent to {state.remote}")
    if not notes:
        notes.append("already in step: nothing to save, bring in or send")
    return notes
