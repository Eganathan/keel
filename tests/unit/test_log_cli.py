"""`keel log`, and what feeds it: failures of actions, unexpected errors, and the Telegram hook."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from keel import actions, logbook
from keel.cli import main
from keel.doctor import diagnose
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.setenv("KEEL_HOME", str(tmp_path / "home"))
    workspace = Workspace.init(tmp_path / ".keel", "Logs")
    install_tracker(workspace)
    monkeypatch.chdir(tmp_path)
    return workspace


def broken_action(ws: Workspace) -> None:
    folder = ws.root / "actions"
    folder.mkdir()
    (folder / "boom.md").write_text(
        "---\ntitle: Boom\ndescription: Fails.\ntier: read\nrun: boom.py\n---\nx\n"
    )
    (folder / "boom.py").write_text("import sys\nsys.stderr.write('it broke')\nsys.exit(3)\n")
    actions.approve(ws.root, "boom", by="t")


def test_a_failing_action_leaves_a_line_in_the_workspace_log(ws: Workspace) -> None:
    broken_action(ws)
    actions.run(ws.root, "boom")
    [entry] = logbook.workspace_log(ws.root).read(level="warn")
    assert (
        entry.where == "actions"
        and "boom" in entry.facts.get("id", "")
        and "it_broke" in entry.facts.get("error", "")
    )


def test_a_good_action_run_is_not_logged(ws: Workspace) -> None:
    folder = ws.root / "actions"
    folder.mkdir()
    (folder / "ok.md").write_text(
        "---\ntitle: Ok\ndescription: Fine.\ntier: read\nrun: ok.py\n---\nx\n"
    )
    (folder / "ok.py").write_text("print('{}')\n")
    actions.approve(ws.root, "ok", by="t")
    actions.run(ws.root, "ok")
    assert logbook.workspace_log(ws.root).read() == []


def test_an_unexpected_tool_error_is_logged_with_where_it_happened_and_nothing_else(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    box = Toolbox(ws, client="mcp")

    def broken(_: dict[str, object]) -> dict[str, object]:
        raise RuntimeError("secret detail that must not be logged")

    monkeypatch.setitem(box._handlers, "get_context", broken)
    with pytest.raises(Exception, match="failed unexpectedly"):
        box.call("get_context", {})
    [entry] = logbook.workspace_log(ws.root).read(level="error")
    assert (
        entry.where == "tools"
        and entry.facts["tool"] == "get_context"
        and entry.facts["type"] == "RuntimeError"
    )
    assert "secret detail" not in (ws.root / "local" / "keel.log").read_text()


def test_keel_log_shows_both_logs_the_newest_last(
    ws: Workspace, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    logbook.user_log().info("telegram", "ping sent", project="hub")
    logbook.workspace_log(ws.root).warn("actions", "action failed", id="boom")
    assert main(["log"]) == 0
    out = capsys.readouterr().out
    assert "ping sent" in out and "action failed" in out
    assert main(["log", "--level", "warn"]) == 0
    only = capsys.readouterr().out
    assert "action failed" in only and "ping sent" not in only
    assert main(["log", "--json"]) == 0
    assert {d["what"] for d in json.loads(capsys.readouterr().out)} == {
        "ping sent",
        "action failed",
    }


def test_keel_log_can_clear_and_name_its_files(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    logbook.user_log().info("telegram", "ping sent")
    assert main(["log", "--path"]) == 0
    assert "keel.log" in capsys.readouterr().out
    assert main(["log", "--clear"]) == 0
    capsys.readouterr()
    assert main(["log"]) == 0 and "empty" in capsys.readouterr().out


def test_the_doctor_mentions_recent_errors_and_where_to_look(ws: Workspace) -> None:
    logbook.workspace_log(ws.root).error("tools", "tool failed unexpectedly", tool="x")
    findings = [f for f in diagnose(ws.root).to_document()["findings"] if f["code"] == "log-errors"]
    assert findings and "keel log" in findings[0]["message"]
