"""`keel feedback`: file an issue on the Keel repository, with a duplicate check, from a terminal or an agent's draft.

Reports go to a public repository by default, so the text is checked before anything leaves the machine: a secret-
shaped string, an email address, an absolute path of this machine or the workspace's own name is refused, and
nothing about the workspace is ever added to the report. Searching and filing use the `gh` command-line client when
it is installed and signed in; otherwise a local draft and a prefilled link are produced and a person sends it.

Nothing here submits on its own: the command defaults to showing what would be sent, and the agent tool only drafts.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from urllib.parse import quote

from keel.errors import ValidationError
from keel.scrub import looks_like_secret

DEFAULT_REPO = "Eganathan/keel"
REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
LABELS = ("bug", "idea", "docs")
MAX_TITLE = 120
MAX_BODY = 8000
MAX_LINK = 6000  # a longer prefilled link is cut off by browsers and servers
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z0-9.-]+")
_PATH = re.compile(r"(?:/Users/|/home/|[A-Za-z]:\\Users\\)[^\s'\"`)]+")

Runner = Callable[[Sequence[str], str | None], subprocess.CompletedProcess[str]]


def _run(command: Sequence[str], stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - a fixed gh command, arguments passed as a list
        list(command), input=stdin, capture_output=True, text=True, timeout=30, check=False
    )


def repository(configured: str | None = None) -> str:
    """The repository to file on: `KEEL_FEEDBACK_REPO`, else the workspace's `feedback_repo`, else the default."""
    repo = os.environ.get("KEEL_FEEDBACK_REPO", "").strip() or configured or DEFAULT_REPO
    if not REPO_PATTERN.match(repo):
        raise ValidationError("the feedback repository must look like owner/name")
    return repo


def problems(title: str, body: str, *, workspace_name: str | None = None) -> list[str]:
    """Why this text must not be sent as it is. Messages never repeat the offending text."""
    found = []
    if not title.strip():
        found.append("the title is empty")
    if len(title) > MAX_TITLE:
        found.append(f"the title is over {MAX_TITLE} characters")
    if not body.strip():
        found.append("the body is empty")
    if len(body) > MAX_BODY:
        found.append(f"the body is over {MAX_BODY} characters")
    text = f"{title}\n{body}"
    if looks_like_secret(text):
        found.append("it contains something shaped like a secret or a key; remove it")
    if _EMAIL.search(text):
        found.append("it contains an email address; remove it")
    if _PATH.search(text):
        found.append("it contains a file path from this machine; describe the place instead")
    if workspace_name and len(workspace_name) >= 6 and workspace_name.lower() in text.lower():
        found.append(
            "it contains the name of this workspace; this report is public, so leave it out"
        )
    return found


@dataclass(frozen=True)
class Match:
    number: int
    title: str
    state: str
    url: str


def gh_ready(run: Runner | None = None) -> bool:
    """Whether the `gh` client is installed and signed in."""
    run = run or _run
    try:
        return run(["gh", "auth", "status"], None).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def search(repo: str, text: str, run: Runner | None = None) -> list[Match] | None:
    """Issues (open and closed) on `repo` that look like `text`, or None when `gh` cannot be used."""
    run = run or _run
    if not gh_ready(run):
        return None
    query = re.sub(r"\s+", " ", text).strip()[:200]
    done = run(
        [
            "gh",
            "search",
            "issues",
            "--repo",
            repo,
            "--limit",
            "8",
            "--json",
            "number,title,state,url",
            "--",
            query,
        ],
        None,
    )
    if done.returncode != 0:
        return None
    try:
        rows = json.loads(done.stdout or "[]")
        return [
            Match(int(r["number"]), str(r["title"]), str(r["state"]), str(r["url"])) for r in rows
        ]
    except (ValueError, KeyError, TypeError):
        return None


def prefilled_link(repo: str, title: str, body: str, label: str | None = None) -> str:
    link = f"https://github.com/{repo}/issues/new?title={quote(title)}&body={quote(body)}"
    if label:
        link += f"&labels={quote(github_label(label))}"
    return link if len(link) <= MAX_LINK else link[:MAX_LINK].rsplit("%", 1)[0]


GITHUB_LABELS = {
    "bug": "bug",
    "idea": "enhancement",
    "docs": "documentation",
}  # ours -> the ones GitHub repositories have


def github_label(label: str) -> str:
    return GITHUB_LABELS.get(label, label)


def create(repo: str, title: str, body: str, label: str | None, run: Runner | None = None) -> str:
    """File the issue with `gh` and return its address. If the repository has no such label, file it without one
    rather than lose the report."""
    run = run or _run
    command = ["gh", "issue", "create", "--repo", repo, "--title", title, "--body-file", "-"]
    done = run([*command, *(["--label", github_label(label)] if label else [])], body)
    if done.returncode != 0 and label and "label" in (done.stderr or "").lower():
        done = run(command, body)
    if done.returncode != 0:
        reason = " ".join((done.stderr or "").split())[:160]
        raise ValidationError(
            "gh could not create the issue"
            + (f" ({reason})" if reason else "")
            + ": check that you are signed in (gh auth status)"
        )
    return done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""


def comment(repo: str, number: int, body: str, run: Runner | None = None) -> str:
    run = run or _run
    done = run(["gh", "issue", "comment", str(number), "--repo", repo, "--body-file", "-"], body)
    if done.returncode != 0:
        raise ValidationError(
            "gh could not add the comment; check the issue number and that you are signed in"
        )
    return done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
