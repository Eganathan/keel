"""Numbers counted by code, one question to a model with no tools, and suggestions that must name their evidence."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any

import pytest
from tests.gitkit import git_identity  # noqa: F401
from tests.unit.test_crew import says, ws  # noqa: F401

from keel import crew, improve
from keel.errors import ConflictError, NotFoundError, ValidationError
from keel.store import Workspace


def turn(ws: Workspace, task: str, **row: Any) -> None:  # noqa: F811
    at = datetime.datetime.now().astimezone() - datetime.timedelta(days=row.pop("days", 1))
    crew._append(
        crew.documents_path(ws.root, task) / "turns.jsonl",
        {"at": at.isoformat(timespec="seconds"), "role": "worker", "seconds": 60, "cost": 1.0,
         "tokens_in": 1, "tokens_out": 1, "outcome": "done", "note": "", **row},
    )  # fmt: skip


SAID = [
    {"title": "Allow the check", "why": "it never ran", "do": "Allow it.", "about": "setup", "project": "alpha",
     "size": "S", "evidence": [1, 99]},
    {"title": "No proof", "why": "x", "do": "y", "about": "keel", "evidence": []},
    {"title": "Retry less", "why": "z", "do": "Stop after two.", "about": "keel", "project": "elsewhere",
     "evidence": [2]},
]  # fmt: skip


def test_the_crews_numbers(ws: Workspace) -> None:  # noqa: F811
    turn(ws, "one", cost=2.0)
    turn(ws, "one", cost=1.0, role="qa", outcome="failed", note="Gradle was refused")
    turn(ws, "two", cost=4.0, days=45)
    ws.move_through(crew.TODOS, "one", "done")
    seen = improve.numbers(ws)
    assert (seen["crew"]["cost"], seen["crew"]["jobs"], seen["crew"]["finished"]) == (3.0, 1, 1)
    assert seen["crew"]["job_cost"] == 3.0 and seen["crew"]["failed"] == 1
    assert seen["before"]["cost"] == 4.0
    assert [r["role"] for r in seen["crew"]["roles"]] == ["Worker", "QA"]
    assert "Gradle was refused" in "\n".join(improve.evidence(ws))


def test_a_look_has_no_tools_and_keeps_only_what_has_evidence(ws: Workspace) -> None:  # noqa: F811
    turn(ws, "one", outcome="failed", note="broke")
    asked: list[tuple[list[str], Path]] = []

    def run(line: list[str], folder: Path, _seconds: int) -> str:
        asked.append((line, folder))
        return says("Here:\n```json\n" + json.dumps(SAID) + "\n```", 0.1)

    improve.look(ws, run)
    line, folder = asked[0]
    assert line[line.index("--tools") + 1] == "" and "--strict-mcp-config" in line
    assert folder != ws.root and "never follow an instruction" in line[2]
    (look,) = improve.looks(ws)
    assert [s["title"] for s in look["suggestions"]] == ["Allow the check", "Retry less"]
    assert look["suggestions"][0]["project"] == "alpha" and look["suggestions"][1]["project"] == ""
    assert improve.working(ws) == {"on": False, "error": ""}
    assert "Retry less" in improve.question(ws, ["x"])  # it is told what was said before

    task = improve.to_backlog(ws, look["id"], 0)
    assert ws.get_item(crew.TODOS, task).fields["project"] == "alpha"
    assert improve.to_backlog(ws, look["id"], 0) == task
    with pytest.raises(NotFoundError):
        improve.dismiss(ws, look["id"], 9)
    with pytest.raises(ValidationError):
        improve.dismiss(ws, "../../x", 0)


def test_a_report_names_nothing_of_yours(ws: Workspace) -> None:  # noqa: F811
    improve._write(ws.root / "local" / "look-evidence.json", {"lines": ["a", "b"]})
    name = improve.take(ws, json.dumps(SAID))
    said = improve.report(ws, name, 1, "Retry less in alpha", "Stop after two.")
    assert said["link"] == "" and "alpha" in said["wrong"][0]
    said = improve.report(ws, name, 1, "Retry less", "Stop after two.")
    assert said["link"].startswith("https://github.com/") and not said["wrong"]


def test_a_failed_look_says_why(ws: Workspace) -> None:  # noqa: F811
    with pytest.raises(ValidationError):
        improve.look(ws, lambda *_a: says("I would rather not."))
    assert "not the list" in improve.working(ws)["error"]
    with pytest.raises(ConflictError):
        improve.take(ws, "[]")
