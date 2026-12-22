"""`keel usage` against a made-up transcript shaped like Claude Code's."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from keel import usage
from keel.cli import main
from keel.store import Workspace

TYPED_WORDS = "please fix the private thing"


def say(uid: str, *tools: tuple[str, str, dict[str, Any]], cwd: str) -> dict[str, Any]:
    blocks = [{"type": "tool_use", "id": i, "name": n, "input": a} for i, n, a in tools]
    used = {"output_tokens": 10, "input_tokens": 1, "cache_read_input_tokens": 100}
    message = {"id": uid, "model": "m", "usage": used, "content": blocks}
    return {
        "type": "assistant",
        "message": message,
        "cwd": cwd,
        "timestamp": "2026-11-03T10:00:00Z",
    }


def user(content: Any) -> dict[str, Any]:
    return {"type": "user", "message": {"content": content}}


@pytest.fixture
def setup(tmp_path: Path) -> tuple[Workspace, Path, Path]:
    hub = tmp_path / "hub"
    assert main(["init", str(hub / ".keel"), "--preset", "tracker"]) == 0
    assert main(["add", "projects", "app", "--title", "app", "--description", "x",
                 "--path", "app", "-w", str(hub)]) == 0  # fmt: skip
    workspace = Workspace.open(hub / ".keel")
    config = tmp_path / "claude"
    folder = config / "projects" / usage._encoded(hub / "app")
    folder.mkdir(parents=True)
    cwd = str(hub / "app")
    read = ("Read", {"file_path": "/a.py"})
    rows = [
        {"type": "user", "cwd": cwd, "timestamp": "2026-11-03T10:00:00Z",
         "message": {"content": TYPED_WORDS}},
        say("m1", ("t1", *read), cwd=cwd),
        say("m1", ("t2", *read), cwd=cwd),  # the same answer on a second line
        user([{"type": "tool_result", "tool_use_id": "t2", "is_error": True,
               "content": "keel guard G4 (a push needs the owner's approval): no"}]),  # fmt: skip
        {"type": "system", "subtype": "compact_boundary"},
        user("[Request interrupted by user]"),
        user("<bash-stdout>output</bash-stdout>"),
        {"type": "user", "origin": {"kind": "task-notification"}, "message": {"content": "done"}},
    ]  # fmt: skip
    (folder / "s1.jsonl").write_text("\n".join(map(json.dumps, rows)) + "\nbroken\n")
    other = config / "projects" / "-somewhere-else"
    other.mkdir()
    (other / "s2.jsonl").write_text(json.dumps(say("x", cwd="/somewhere/else")))
    return workspace, config, folder / "s1.jsonl"


def test_sessions_become_numbers_without_any_text(setup: tuple[Workspace, Path, Path]) -> None:
    workspace, config, _ = setup
    assert usage.collect(workspace, config) == 1
    text = usage.month_path(workspace.root, "2026-11").read_text()
    assert TYPED_WORDS not in text and "a.py" not in text
    row = json.loads(text)["sessions"]["s1"]
    assert row["project"] == "app" and row["turns"] == 1 and row["output_tokens"] == 10
    assert (row["reads"], row["rereads"], row["compactions"], row["interrupts"]) == (2, 1, 1, 1)
    assert row["prompts"] == 1 and row["failures"] == {"Read": 1} and row["refused"] == {"G4": 1}


def test_only_grown_sessions_are_counted_again_and_history_is_kept(
    setup: tuple[Workspace, Path, Path],
) -> None:
    workspace, config, transcript = setup
    usage.collect(workspace, config)
    assert usage.collect(workspace, config) == 0
    transcript.write_text(transcript.read_text() + json.dumps(say("m2", cwd="/x")) + "\n")
    assert usage.collect(workspace, config) == 1
    transcript.unlink()  # Claude Code removes old transcripts; the numbers stay
    usage.collect(workspace, config)
    assert usage.load_month(workspace.root, "2026-11")["sessions"]["s1"]["turns"] == 2


def test_the_report_points_out_problems_and_a_month_is_due_until_reviewed(
    setup: tuple[Workspace, Path, Path],
) -> None:
    workspace, config, _ = setup
    usage.collect(workspace, config)
    text = "\n".join(usage.report(workspace.root, "2026-11"))
    assert "app: 1 sessions" in text and "tool calls failed" in text and "G4" in text
    assert usage.waiting_review(workspace.root, "2026-11-30") == ""
    assert usage.waiting_review(workspace.root, "2026-12-01") == "2026-11"
    assert usage.mark_reviewed(workspace.root, "2026-11")
    assert usage.waiting_review(workspace.root, "2026-12-01") == ""
    assert not usage.mark_reviewed(workspace.root, "2020-01")


def test_a_relative_workspace_path_finds_the_same_sessions(
    setup: tuple[Workspace, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, config, _ = setup
    monkeypatch.chdir(workspace.root.parent)
    assert usage.collect(Workspace.open(".keel"), config) == 1
