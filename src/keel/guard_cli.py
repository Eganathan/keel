"""`keel guard`: install the rules, give an approval, run the drill. Registered from `cli.py`, which stays small.

`run` and `claude-hook` are called by git and by Claude Code, not by a person."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from keel import guard, guard_drill


def keel_command() -> list[str]:
    """How a hook should call Keel: the `keel` on the path, else this interpreter running the package."""
    found = shutil.which("keel")
    return [found] if found else [sys.executable, "-m", "keel"]


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    top = commands.add_parser(
        "guard",
        help="rules enforced by code: no AI attribution, no new branches, the right author, a push only after your yes",
        description="Git's own hooks refuse what the owner ruled out, for any tool or model; a Claude Code hook "
        "refuses the usual ways round them. Settings are in the workspace's guard/config.json; refusals are "
        "logged to guard/events.jsonl. It stops mistakes, not an adversary.",
    )
    sub = top.add_subparsers(dest="guard_command", required=True)

    install = sub.add_parser(
        "install", parents=parents, help="put the git hooks in one or more repositories"
    )
    install.add_argument("repos", nargs="*", help="repository folders (default: the current one)")
    install.add_argument(
        "--force", action="store_true", help="move aside a hook that is not Keel's"
    )
    install.add_argument(
        "--claude",
        action="store_true",
        help="also add the Claude Code hook to the project's .claude/settings.json",
    )

    uninstall = sub.add_parser(
        "uninstall", parents=parents, help="take Keel's git hooks out (the owner's call)"
    )
    uninstall.add_argument("repos", nargs="*")

    sub.add_parser(
        "status", parents=parents, help="what is installed here, and which settings apply"
    )
    approve = sub.add_parser(
        "approve",
        parents=parents,
        help="the owner's yes for one push of this repository (good for a few minutes)",
    )
    approve.add_argument("--minutes", type=int, help="how long it lasts (default: the setting)")
    allow = sub.add_parser(
        "allow-branch", parents=parents, help="the owner's yes to one more branch here"
    )
    allow.add_argument("name")
    rep = sub.add_parser("report", parents=parents, help="refusals by rule and by repository")
    rep.add_argument(
        "--days", type=int, default=90, help="how far back (default 90, the hot window)"
    )
    sub.add_parser("drill", parents=parents, help="prove the rules hold, in a throwaway repository")

    run = sub.add_parser("run", parents=parents, help="called by a git hook")
    run.add_argument("hook", choices=guard.HOOKS)
    run.add_argument("rest", nargs=argparse.REMAINDER)
    sub.add_parser(
        "claude-hook", parents=parents, help="called by Claude Code before a command or a file edit"
    )


def run(args: argparse.Namespace, workspace: Callable[[], Path]) -> int:
    which = args.guard_command
    if which == "run":
        return _run_hook(args, workspace)
    if which == "claude-hook":
        return _claude_hook(workspace)
    if which == "drill":
        return _drill()
    if which == "install":
        return _install(args, workspace)
    repo = Path.cwd()
    if which == "uninstall":
        for target in _repos(args.repos):
            print(
                "\n".join(guard.uninstall(target)) or f"{target.name}: nothing of Keel's to remove."
            )
        return 0
    ws = _workspace_for(args, workspace, repo)
    if ws is None:
        print("keel guard: no workspace found; give one with -w.", file=sys.stderr)
        return 2
    if which == "report":
        print("\n".join(guard.report(ws, args.days)))
        return 0
    if which == "status":
        print("\n".join(guard.status(repo, ws)))
        return 0
    if which == "approve":
        until = guard.approve_push(repo, guard.load_config(ws), args.minutes)
        left = max(1, round((until - time.time()) / 60))
        print(f"{repo.name}: one push is approved for the next {left} minute(s).")
        return 0
    guard.allow_branch(repo, args.name)
    print(f"{repo.name}: branch '{args.name}' is now allowed.")
    return 0


def _repos(given: list[str]) -> list[Path]:
    return [Path(r).resolve() for r in given] or [Path.cwd()]


def _workspace_for(
    args: argparse.Namespace, workspace: Callable[[], Path], repo: Path
) -> Path | None:
    if args.workspace:
        return Path(args.workspace)
    known = guard.workspace_of(repo)
    if known is not None:
        return known
    try:
        return workspace()
    except Exception:  # no workspace in sight: say so rather than guess
        return None


def _install(args: argparse.Namespace, workspace: Callable[[], Path]) -> int:
    ws = Path(args.workspace) if args.workspace else workspace()
    ws = ws.resolve()
    code = 0
    for repo in _repos(args.repos):
        try:
            lines = guard.install(repo, ws, keel_command(), force=args.force)
        except subprocess.CalledProcessError:
            lines = [f"{repo}: not a git repository."]
            code = 1
        print("\n".join(lines))
    if args.claude:
        target = ws.parent / ".claude" / "settings.json"
        try:
            existing = target.read_text(encoding="utf-8") if target.exists() else ""
            text = guard.apply_claude_hook(existing)
        except ValueError as error:
            print(f"keel guard: {error}", file=sys.stderr)
            return 1
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(
            f"Claude Code hook added to {target.relative_to(ws.parent)} (restart Claude Code or open /hooks once)."
        )
    print(
        f"Settings: {guard.config_path(ws)} (the author email is not checked until you list one)."
    )
    return code


def _run_hook(args: argparse.Namespace, workspace: Callable[[], Path]) -> int:
    rest = [a for a in args.rest if a != "--"] if args.rest[:1] == ["--"] else list(args.rest)
    try:
        ws = Path(args.workspace) if args.workspace else workspace()
        text = sys.stdin.read() if args.hook in {"reference-transaction", "pre-push"} else ""
        refusals = guard.run_hook(args.hook, rest, text, Path.cwd(), ws)
    except (
        Exception
    ) as error:  # closed on purpose: a guard that cannot check does not wave work through
        print(
            f"keel guard: could not check ({type(error).__name__}: {error}). Nothing was let through; "
            "if this keeps happening, tell the owner (they can run `keel guard uninstall`).",
            file=sys.stderr,
        )
        return 1
    for refusal in refusals:
        print(refusal, file=sys.stderr)
    return 1 if refusals else 0


def _claude_hook(workspace: Callable[[], Path]) -> int:
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        return 0
    answer = guard.claude_decision(payload) if isinstance(payload, dict) else None
    if answer is None:
        return 0
    try:
        reason = answer["hookSpecificOutput"]["permissionDecisionReason"]
        rule = reason.split()[2]
        if answer["hookSpecificOutput"]["permissionDecision"] == "deny":
            guard.record(
                workspace(), "claude-hook", Path.cwd(), [guard.Refusal(rule, reason[:120])]
            )
    except Exception:  # logging is best effort
        pass
    print(json.dumps(answer))
    return 0


def _drill() -> int:
    steps = guard_drill.run(keel_command())
    for step in steps:
        print(
            ("pass  " if step.ok else "FAIL  ")
            + step.name
            + (f"\n      {step.detail}" if step.detail else "")
        )
    failed = [s for s in steps if not s.ok]
    print(f"\n{len(steps) - len(failed)} of {len(steps)} checks passed.")
    return 1 if failed else 0
