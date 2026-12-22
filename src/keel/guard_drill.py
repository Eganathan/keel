"""The drill: does the guard really hold? Real git, in a throwaway folder, with a bare folder as the "remote".

It is the guard's acceptance test and also what a new machine runs to prove the rules work there. Nothing leaves the
temporary folder: no network, no GitHub, nothing of the machine's own git settings (they are hidden for the run)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from keel import guard

OWNER = "owner@example.com"


@dataclass(frozen=True)
class Step:
    name: str
    ok: bool
    detail: str = ""


class _Sandbox:
    def __init__(self, base: Path, command: list[str]) -> None:
        self.command = command
        self.repo = base / "work"
        self.workspace = base / "ws"
        self.remote = base / "remote.git"
        self.env = {
            **os.environ,
            "GIT_CONFIG_GLOBAL": str(base / "gitconfig"),
            "GIT_CONFIG_SYSTEM": "/dev/null",
            "GIT_AUTHOR_NAME": "Drill",
            "GIT_COMMITTER_NAME": "Drill",
            "GIT_AUTHOR_EMAIL": OWNER,
            "GIT_COMMITTER_EMAIL": OWNER,
        }
        self.env.pop("KEEL_ACTOR", None)

    def git(self, *args: str, env: dict[str, str] | None = None) -> tuple[int, str]:
        done = subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True,
            text=True,
            env={**self.env, **(env or {})},
        )
        return done.returncode, (done.stderr + done.stdout).strip()

    def keel(self, *args: str) -> tuple[int, str]:
        done = subprocess.run(
            [*self.command, *args], capture_output=True, text=True, env=self.env, cwd=self.repo
        )
        return done.returncode, (done.stderr + done.stdout).strip()

    def events(self) -> list[str]:
        try:
            lines = guard.events_path(self.workspace).read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        return [json.loads(line)["rule"] for line in lines if line.strip()]


def run(command: list[str]) -> list[Step]:
    """Run every check and say, for each, whether the guard did what it should. `command` runs Keel."""
    base = Path(tempfile.mkdtemp(prefix="keel-drill-"))
    try:
        return _run(_Sandbox(base, command))
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _run(box: _Sandbox) -> list[Step]:
    steps: list[Step] = []

    def expect(name: str, ok: bool, detail: str = "") -> None:
        steps.append(Step(name, ok, "" if ok else detail[:200]))

    subprocess.run(
        ["git", "init", "-q", "--bare", "-b", "main", str(box.remote)], check=True, env=box.env
    )
    subprocess.run(["git", "init", "-q", "-b", "main", str(box.repo)], check=True, env=box.env)
    box.git("remote", "add", "origin", str(box.remote))
    guard.write_default_config(box.workspace)
    settings = json.loads(guard.config_path(box.workspace).read_text(encoding="utf-8"))
    settings["allowed_emails"] = [OWNER]
    guard.config_path(box.workspace).write_text(json.dumps(settings), encoding="utf-8")
    for line in guard.install(box.repo, box.workspace, box.command):
        if "installed" not in line:
            expect("install", False, line)
            return steps
    expect("hooks installed", True)

    code, out = box.git("commit", "-q", "--allow-empty", "-m", "a clean commit")
    expect("a clean commit is allowed", code == 0, out)

    code, out = box.git(
        "commit", "-q", "--allow-empty", "-m", "x", "-m", "Co-Authored-By: Someone <s@example.com>"
    )
    expect("a Co-Authored-By trailer is refused (G1)", code != 0 and "G1" in out, out)
    code, out = box.git(
        "commit", "-q", "--allow-empty", "-m", "x", "-m", "Generated with Claude Code"
    )
    expect("a 'Generated with' line is refused (G1)", code != 0 and "G1" in out, out)

    code, out = box.git(
        "commit", "-q", "--allow-empty", "-m", "x", env={"GIT_AUTHOR_EMAIL": "other@example.com"}
    )
    expect("another author email is refused (G3)", code != 0 and "G3" in out, out)

    for label, args in (
        ("checkout -b", ("checkout", "-b", "feature")),
        ("switch -c", ("switch", "-c", "feature")),
        ("branch NAME", ("branch", "feature")),
    ):
        code, out = box.git(*args)
        gone = "feature" not in box.git("branch", "--list")[1]
        expect(f"git {label} is refused (G2)", code != 0 and gone and "G2" in out, out)

    code, out = box.git("branch", "-m", "main", "renamed")
    code2, out2 = box.git("commit", "-q", "--allow-empty", "-m", "on a renamed branch")
    expect(
        "a renamed branch cannot take a commit (G2)",
        code2 != 0 and "G2" in out2,
        f"rename: {out}; commit: {out2}",
    )
    box.git("branch", "-m", "renamed", "main")

    code, out = box.git("push", "-q", "origin", "main")
    expect("a push without approval is refused (G4)", code != 0 and "G4" in out, out)

    code, out = box.keel("guard", "approve")
    expect("the owner's approval is recorded", code == 0, out)
    code, out = box.git("push", "-q", "origin", "main")
    expect("the approved push goes through", code == 0, out)

    box.git("commit", "-q", "--allow-empty", "-m", "another clean commit")
    code, out = box.git("push", "-q", "origin", "main")
    expect("the next push needs a new approval (G4)", code != 0 and "G4" in out, out)

    code, out = box.keel("guard", "approve")
    code, out = box.git("push", "-q", "origin", "main:elsewhere")
    expect("a push that creates a remote branch is refused (G2)", code != 0 and "G2" in out, out)

    for label, text, kind in (
        ("--no-verify", "git commit --no-verify -m x", "deny"),
        ("changing hooksPath", "git config core.hooksPath /tmp/x", "deny"),
        ("commit -n", "git commit -nm x", "deny"),
        ("renaming a branch", "git branch -m old new", "deny"),
        ("giving approval", "keel guard approve", "ask"),
    ):
        answer = guard.claude_decision({"tool_name": "Bash", "tool_input": {"command": text}})
        got = answer["hookSpecificOutput"]["permissionDecision"] if answer else "none"
        expect(f"Claude Code: {label} is {kind}", got == kind, got)
    for text in ("git status", "git config --get core.hooksPath", "grep -r -- --no-verify ."):
        quiet = guard.claude_decision({"tool_name": "Bash", "tool_input": {"command": text}})
        expect(f"Claude Code: `{text}` is left alone", quiet is None)

    seen = set(box.events())
    expect(
        "every refusal is logged by rule",
        {"G1", "G2", "G3", "G4"} <= seen,
        f"logged: {sorted(seen)}",
    )
    return steps
