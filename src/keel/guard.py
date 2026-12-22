"""The guard: a few rules the owner set, enforced by code at the point where work leaves the machine.

Two layers. Git's own hooks are the floor, so they hold for any tool, any model and any person at a terminal:
`commit-msg` (no AI attribution, the right author and committer, only an allowed branch), `reference-transaction` (no new branches)
and `pre-push` (only allowed branches, and only with the owner's one-time approval). On top of that a Claude Code hook
(`claude_decision`) refuses the usual ways round the floor and makes the owner click for an approval.

Each rule has a short id and is written once, here. A refusal says the id and what to do, and is appended to the
workspace's `guard/events.jsonl` so a report can show where work goes wrong by rule. Reading git state is free; nothing
here ever pushes, rewrites history or touches a remote.

Limits, stated plainly: this stops mistakes, not an adversary. A tool that changes where git looks for hooks, or
deletes `.git/hooks`, can switch the floor off, which is why the Claude Code layer (`guard_shell`) refuses those.
Which email may commit is a setting, and so are the approval minutes."""

from __future__ import annotations

import contextlib
import datetime
import json
import re
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from keel import guard_shell

RULES: dict[str, str] = {
    "G1": "no AI attribution in a commit message",
    "G2": "no new branches",
    "G3": "commit as the allowed author",
    "G4": "a push needs the owner's approval",
    "G5": "do not skip or change the guard",
}

HOOKS = ("commit-msg", "reference-transaction", "pre-push")
MARK = "# keel-guard"
ZEROS = re.compile(r"^0+$")

DEFAULT_FORBID = [
    r"^\s*co-authored-by\s*:",
    r"^\W*generated (with|by)\b.*\b(ai|claude|anthropic|chatgpt|openai|gpt[-\d.]*|copilot|gemini|codex|cursor)\b",
]


@dataclass(frozen=True)
class Refusal:
    rule: str
    what: str

    def __str__(self) -> str:
        return f"keel guard {self.rule} ({RULES[self.rule]}): {self.what}"


@dataclass
class Config:
    forbid: list[str] = field(default_factory=lambda: list(DEFAULT_FORBID))
    allowed_emails: list[str] = field(default_factory=list)  # empty: the author is not checked
    no_new_branches: bool = True
    push_approval: bool = True
    approval_minutes: int = 30


def config_path(workspace: Path) -> Path:
    return workspace / "guard" / "config.json"


def events_path(workspace: Path) -> Path:
    return workspace / "guard" / "events.jsonl"


def load_config(workspace: Path) -> Config:
    """The settings, with the defaults for anything not set. A file that is there but cannot be understood raises,
    so a typo never switches a rule off quietly."""
    try:
        text = config_path(workspace).read_text(encoding="utf-8")
    except FileNotFoundError:
        return Config()
    raw = json.loads(text)
    if not isinstance(raw, dict):
        raise ValueError("guard/config.json is not a JSON object")
    base = Config()

    def texts(key: str, default: list[str]) -> list[str]:
        value = raw.get(key, default)
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise ValueError(f"guard/config.json: {key} must be a list of texts")
        return value

    def switch(key: str, default: bool) -> bool:
        value = raw.get(key, default)
        if not isinstance(value, bool):
            raise ValueError(f"guard/config.json: {key} must be true or false")
        return value

    minutes = raw.get("approval_minutes", base.approval_minutes)
    if not isinstance(minutes, int):
        raise ValueError("guard/config.json: approval_minutes must be a number")
    return Config(
        forbid=texts("forbid_in_message", base.forbid),
        allowed_emails=[e.lower() for e in texts("allowed_emails", base.allowed_emails)],
        no_new_branches=switch("no_new_branches", base.no_new_branches),
        push_approval=switch("push_approval", base.push_approval),
        approval_minutes=minutes,
    )


def write_default_config(workspace: Path) -> bool:
    """Write the settings file once, with the defaults. False if it already exists (it is never overwritten)."""
    path = config_path(workspace)
    if path.exists():
        return False
    base = Config()
    document = {
        "forbid_in_message": base.forbid,
        "allowed_emails": base.allowed_emails,
        "no_new_branches": base.no_new_branches,
        "push_approval": base.push_approval,
        "approval_minutes": base.approval_minutes,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    return True


# -- git ---------------------------------------------------------------------------------------------------------


def _git(repo: Path, *args: str, check: bool = True) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=check
    )
    return done.stdout.strip()


def gitdir(repo: Path) -> Path:
    """The repository's own git folder, the same one from every linked worktree of it."""
    path = Path(_git(repo, "rev-parse", "--git-common-dir"))
    return path if path.is_absolute() else (repo / path).resolve()


def state_dir(repo: Path) -> Path:
    return gitdir(repo) / "keel-guard"


def heads(repo: Path) -> list[str]:
    out = _git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return [line for line in out.splitlines() if line]


def allowed_branches(repo: Path) -> set[str]:
    try:
        text = (state_dir(repo) / "branches").read_text(encoding="utf-8")
    except OSError:
        return set()
    return {line.strip() for line in text.splitlines() if line.strip()}


def allow_branch(repo: Path, name: str) -> None:
    """Add a branch to the repository's allowed list (the owner's decision: the guard never does this by itself)."""
    names = allowed_branches(repo) | {name}
    folder = state_dir(repo)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "branches").write_text("\n".join(sorted(names)) + "\n", encoding="utf-8")


def workspace_of(repo: Path) -> Path | None:
    """The workspace this repository answers to, as recorded when the hooks were installed."""
    try:
        text = (state_dir(repo) / "workspace").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return Path(text) if text else None


def _short(ref: str) -> str:
    return ref.removeprefix("refs/heads/")


# -- the rules ---------------------------------------------------------------------------------------------------


def check_message(text: str, cfg: Config) -> list[Refusal]:
    """G1: a trailer or line that says an AI wrote or co-wrote the change."""
    out: list[Refusal] = []
    # `git commit -v` puts the diff under a scissors line; it is not part of the message
    text = re.split(r"^. -+ >8 -+$", text, maxsplit=1, flags=re.MULTILINE)[0]
    for pattern in cfg.forbid:
        try:
            found = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
        except re.error:
            continue
        if found:
            line = found.group(0).strip()[:60]
            out.append(
                Refusal("G1", f"the message contains '{line}'; remove that line and commit again.")
            )
    return out


def check_author(ident: str, cfg: Config, who: str = "author") -> list[Refusal]:
    """G3: the author's email must be one the owner listed (nothing is checked while the list is empty)."""
    if not cfg.allowed_emails:
        return []
    found = re.search(r"<([^>]*)>", ident)
    email = found.group(1).lower() if found else ""
    if email in cfg.allowed_emails:
        return []
    return [
        Refusal(
            "G3",
            f"the {who} email '{email or 'none'}' is not allowed here; set it with "
            "`git config user.email` in this repository (not globally).",
        )
    ]


def check_current_branch(repo: Path, cfg: Config) -> list[Refusal]:
    """G2 at a commit: the branch being committed to must be on the allowed list (catches a rename or a copy)."""
    if not cfg.no_new_branches:
        return []
    branch = _git(repo, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    if not branch:  # detached, or in the middle of a rebase: nothing to say
        return []
    known = allowed_branches(repo)
    if branch in known or (not known and len(heads(repo)) <= 1):
        if not known:
            allow_branch(repo, branch)
        return []
    return [
        Refusal(
            "G2",
            f"'{branch}' is not an allowed branch here; commit on one of: {', '.join(sorted(known))}.",
        )
    ]


def check_new_branches(repo: Path, transaction: str, cfg: Config) -> list[Refusal]:
    """G2 for `git checkout -b`, `git switch -c`, `git branch NAME`: a branch created in a ref transaction."""
    if not cfg.no_new_branches:
        return []
    known = allowed_branches(repo)
    existing = heads(repo)
    out: list[Refusal] = []
    for line in transaction.splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        old, new, ref = parts
        if not (ZEROS.match(old) and not ZEROS.match(new) and ref.startswith("refs/heads/")):
            continue
        name = _short(ref)
        if name in known:
            continue
        if not known and not existing:  # the first branch of a new repository
            allow_branch(repo, name)
            continue
        out.append(
            Refusal(
                "G2", f"creating the branch '{name}' is not allowed; work on the existing branch."
            )
        )
    return out


def check_push(repo: Path, stdin_text: str, cfg: Config) -> tuple[list[Refusal], bool]:
    """G2 and G4 at a push. Returns the refusals and whether the push has anything in it."""
    known = allowed_branches(repo)
    out: list[Refusal] = []
    pushing = False
    for line in stdin_text.splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        local_ref, local_sha, remote_ref, remote_sha = parts
        pushing = True
        if ZEROS.match(local_sha) or not cfg.no_new_branches:  # a deletion still needs a yes
            continue
        if local_ref.startswith("refs/heads/") and _short(local_ref) not in known:
            out.append(
                Refusal(
                    "G2", f"'{_short(local_ref)}' is not an allowed branch; it will not be pushed."
                )
            )
        if (
            remote_ref.startswith("refs/heads/")
            and ZEROS.match(remote_sha)
            and _short(remote_ref) not in known
        ):
            out.append(
                Refusal("G2", f"this push would create '{_short(remote_ref)}' on the remote.")
            )
    if pushing and cfg.push_approval and not approval_valid(repo):
        out.append(
            Refusal(
                "G4",
                "no approval to push. Ask the owner; once they say yes, run `keel guard approve` "
                "(it is good for one push, within a few minutes).",
            )
        )
    return out, pushing


def approval_path(repo: Path) -> Path:
    return state_dir(repo) / "push-approval.json"


def approval_valid(repo: Path) -> bool:
    try:
        until = float(json.loads(approval_path(repo).read_text(encoding="utf-8"))["until"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return time.time() < until


def approve_push(repo: Path, cfg: Config, minutes: int | None = None) -> float:
    """The owner's yes for one push of this repository. Returns when it runs out (epoch seconds)."""
    until = time.time() + 60 * (minutes if minutes is not None else cfg.approval_minutes)
    path = approval_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"until": until}), encoding="utf-8")
    return until


def _use_approval(repo: Path) -> None:
    with contextlib.suppress(OSError):
        approval_path(repo).unlink()


# -- running a hook ----------------------------------------------------------------------------------------------


def record(workspace: Path, hook: str, repo: Path, refusals: list[Refusal]) -> None:
    """One line per refusal in the workspace's guard log. Best effort: a log that cannot be written changes nothing."""
    when = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    try:
        path = events_path(workspace)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for r in refusals:
                row = {
                    "at": when,
                    "rule": r.rule,
                    "hook": hook,
                    "repo": repo.name,
                    "what": r.what[:160],
                }
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def report(workspace: Path, days: int = 90) -> list[str]:
    """Refusals of the last `days` days, counted by rule and by repository, as short lines for a person to read."""
    since = datetime.datetime.now().astimezone() - datetime.timedelta(days=days)
    by_rule: dict[str, int] = {}
    by_repo: dict[str, int] = {}
    last: dict[str, str] = {}
    try:
        lines = events_path(workspace).read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            row = json.loads(line)
            when = datetime.datetime.fromisoformat(row["at"])
            rule, repo = str(row["rule"]), str(row["repo"])
        except (ValueError, KeyError, TypeError):
            continue
        if when < since:
            continue
        by_rule[rule] = by_rule.get(rule, 0) + 1
        by_repo[repo] = by_repo.get(repo, 0) + 1
        last[rule] = str(row.get("what", ""))
    if not by_rule:
        return [f"No refusals in the last {days} days."]
    out = [f"Refusals in the last {days} days: {sum(by_rule.values())}"]
    for rule, count in sorted(by_rule.items(), key=lambda item: -item[1]):
        out.append(f"  {rule} {RULES.get(rule, '?')}: {count}  (latest: {last[rule][:70]})")
    out.append(
        "  by repository: "
        + ", ".join(f"{r} {n}" for r, n in sorted(by_repo.items(), key=lambda i: -i[1]))
    )
    return out


def run_hook(
    hook: str, args: list[str], stdin_text: str, repo: Path, workspace: Path
) -> list[Refusal]:
    """What the named git hook refuses (an empty list means: carry on)."""
    if not workspace.is_dir():
        raise FileNotFoundError(f"the workspace {workspace} is not there; install the guard again")
    cfg = load_config(workspace)
    refusals: list[Refusal] = []
    if hook == "commit-msg":
        text = Path(args[0]).read_text(encoding="utf-8", errors="replace") if args else ""
        refusals += check_message(text, cfg)
        refusals += check_author(_git(repo, "var", "GIT_AUTHOR_IDENT"), cfg)
        if not refusals or refusals[-1].rule != "G3":
            refusals += check_author(_git(repo, "var", "GIT_COMMITTER_IDENT"), cfg, "committer")
        refusals += check_current_branch(repo, cfg)
    elif hook == "reference-transaction":
        if args and args[0] == "prepared":
            refusals += check_new_branches(repo, stdin_text, cfg)
    elif hook == "pre-push":
        found, pushing = check_push(repo, stdin_text, cfg)
        refusals += found
        if pushing and not found:
            _use_approval(repo)
    if refusals:
        record(workspace, hook, repo, refusals)
    return refusals


# -- installing the git hooks ------------------------------------------------------------------------------------


def _stub(hook: str, command: list[str], workspace: Path) -> str:
    call = f"{shlex.join(command)} guard run --workspace {shlex.quote(str(workspace))} {hook} --"
    head = (
        f"#!/bin/sh\n{MARK}: installed by `keel guard install`; `keel guard uninstall` removes it\n"
    )
    if hook == "reference-transaction":
        return (
            head
            + '[ "$1" = prepared ] || exit 0\n'
            + "input=$(cat)\n"
            + "printf '%s\\n' \"$input\" | grep -Eq '^0+ [0-9a-f]+ refs/heads/' || exit 0\n"
            + f'printf \'%s\\n\' "$input" | exec {call} "$@"\n'
        )
    return head + f'exec {call} "$@"\n'


def hooks_folder(repo: Path) -> Path:
    path = Path(_git(repo, "rev-parse", "--git-path", "hooks"))
    return path if path.is_absolute() else repo / path


def install(repo: Path, workspace: Path, command: list[str], force: bool = False) -> list[str]:
    """Put the three hooks in one repository. Says what it did and what it left alone; never overwrites a hook that
    is not ours (unless `force`, which moves it aside), and never touches a shared `core.hooksPath`."""
    lines: list[str] = []
    if _git(repo, "config", "--get", "core.hooksPath", check=False):
        return [
            f"{repo.name}: core.hooksPath is set, so hooks are shared with other repositories; left alone."
        ]
    folder = hooks_folder(repo)
    folder.mkdir(parents=True, exist_ok=True)
    for hook in HOOKS:
        path = folder / hook
        if path.exists() and MARK not in path.read_text(encoding="utf-8", errors="replace"):
            if not force:
                lines.append(
                    f"{repo.name}: {hook} already exists and is not Keel's; left alone (use --force to move it aside)."
                )
                continue
            path.rename(folder / f"{hook}.before-keel")
        path.write_text(_stub(hook, command, workspace), encoding="utf-8")
        path.chmod(0o755)
        lines.append(f"{repo.name}: {hook} installed.")
    write_default_config(workspace)
    state = state_dir(repo)
    state.mkdir(parents=True, exist_ok=True)
    (state / "workspace").write_text(str(workspace.resolve()) + "\n", encoding="utf-8")
    if not (state / "branches").exists():
        for name in heads(repo):
            allow_branch(repo, name)
    return lines


def uninstall(repo: Path) -> list[str]:
    folder = hooks_folder(repo)
    lines: list[str] = []
    for hook in HOOKS:
        path = folder / hook
        if path.exists() and MARK in path.read_text(encoding="utf-8", errors="replace"):
            path.unlink()
            lines.append(f"{repo.name}: {hook} removed.")
    return lines


def status(repo: Path, workspace: Path) -> list[str]:
    folder = hooks_folder(repo)
    have = [
        h
        for h in HOOKS
        if (folder / h).exists()
        and MARK in (folder / h).read_text(encoding="utf-8", errors="replace")
    ]
    lines = [
        f"{repo.name}: {len(have)} of {len(HOOKS)} hooks installed"
        + (f" ({', '.join(have)})" if have else "")
    ]
    lines.append(f"  allowed branches: {', '.join(sorted(allowed_branches(repo))) or 'none yet'}")
    lines.append(
        "  push approval: " + ("given, waiting for a push" if approval_valid(repo) else "none")
    )
    cfg = load_config(workspace)
    lines.append(
        "  allowed emails: "
        + (", ".join(cfg.allowed_emails) if cfg.allowed_emails else "not set (author not checked)")
    )
    return lines


# -- the Claude Code layer ---------------------------------------------------------------------------------------

_EDITS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
CLAUDE_COMMAND = "keel guard claude-hook"
CLAUDE_MATCHER = "Bash|Edit|Write|MultiEdit|NotebookEdit"


def _unhooks(path: str, tool: str, tool_input: dict[str, Any]) -> bool:
    """An edit of a Claude Code settings file that takes the guard's hook out of it."""
    if not re.search(r"(^|/)\.claude/settings(\.local)?\.json$", path):
        return False
    if tool == "Write":
        try:
            current = Path(path).read_text(encoding="utf-8")
        except OSError:
            return False
        return CLAUDE_COMMAND in current and CLAUDE_COMMAND not in str(
            tool_input.get("content", "")
        )
    edits = tool_input.get("edits") or [tool_input]
    return any(
        CLAUDE_COMMAND in str(e.get("old_string", ""))
        and CLAUDE_COMMAND not in str(e.get("new_string", ""))
        for e in edits
        if isinstance(e, dict)
    )


def claude_decision(payload: dict[str, Any]) -> dict[str, Any] | None:
    """The answer to a Claude Code PreToolUse hook: deny, ask the owner, or None to carry on."""
    tool = str(payload.get("tool_name", ""))
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    found: list[guard_shell.Finding] = []
    if tool == "Bash":
        command = str(tool_input.get("command", ""))
        try:
            found = guard_shell.judge(command, str(payload.get("cwd", "")))
        except guard_shell.Unreadable:
            if re.search(r"git|keel", command):
                found = [
                    guard_shell.Finding(
                        guard_shell.ASK,
                        "G5",
                        "this command could not be read (an unclosed quote or bracket).",
                    )
                ]
    elif tool in _EDITS:
        path = str(tool_input.get("file_path") or tool_input.get("notebook_path") or "")
        finding = guard_shell.protected(path, str(payload.get("cwd", "")))
        if finding:
            found = [finding]
        elif _unhooks(path, tool, tool_input):
            found = [guard_shell.UNHOOK]
    if not found:
        return None
    first = next((f for f in found if f.kind == guard_shell.DENY), found[0])
    return _decision(first.kind, Refusal(first.rule, first.why))


def _decision(kind: str, refusal: Refusal) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": kind,
            "permissionDecisionReason": str(refusal),
        }
    }


def apply_claude_hook(existing: str) -> str:
    """A Claude Code settings file with the guard's PreToolUse hook added once (an older, narrower one is widened).

    Everything else in the file is kept. Raises ValueError if the file is not shaped as Claude Code expects, so a
    file we do not understand is never overwritten."""
    try:
        settings: Any = json.loads(existing) if existing.strip() else {}
    except json.JSONDecodeError as error:
        raise ValueError("settings.json is not valid JSON; fix it by hand first") from error
    if not isinstance(settings, dict):
        raise ValueError("settings.json is not a JSON object; fix it by hand first")
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        raise ValueError(
            "settings.json has a hooks entry that is not an object; fix it by hand first"
        )
    groups = hooks.setdefault("PreToolUse", [])
    if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
        raise ValueError("settings.json has a PreToolUse entry that is not a list of groups")
    present = False
    for group in groups:
        if any(
            isinstance(h, dict) and h.get("command") == CLAUDE_COMMAND
            for h in group.get("hooks", [])
        ):
            present = True
            group["matcher"] = CLAUDE_MATCHER
    if not present:
        groups.append(
            {
                "matcher": CLAUDE_MATCHER,
                "hooks": [{"type": "command", "command": CLAUDE_COMMAND, "timeout": 10}],
            }
        )
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"
