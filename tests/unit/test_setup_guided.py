"""keel setup --guided: Telegram and the permission rules, asked once, in one sitting, by a person."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

from keel import notify, permissions, setup_guided
from keel.cli import main
from keel.presets import install_tracker
from keel.setup import setup_status
from keel.store import Workspace

FAKE_REF = "env:FAKE_BOT"


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    w = Workspace.init(tmp_path / ".keel", "Guided")
    install_tracker(w)
    return w


def answers(*given: str) -> tuple[Callable[[str], str], list[str]]:
    queue, asked = list(given), []

    def ask(question: str) -> str:
        asked.append(question)
        return queue.pop(0)

    return ask, asked


def fake_telegram_setup() -> int:
    notify.save_config(notify.user_dir(), notify.Config(token_ref=FAKE_REF, chat_id="1"))
    return 0


def run(ws: Workspace, *given: str, **kwargs: object) -> tuple[int, list[str], list[str]]:
    ask, asked = answers(*given)
    lines: list[str] = []
    code = setup_guided.run(ws, ask=ask, out=lines.append, interactive=True, **kwargs)  # type: ignore[arg-type]
    return code, asked, lines


def test_an_agent_with_no_terminal_is_told_a_person_answers_these(ws: Workspace) -> None:
    lines: list[str] = []
    assert setup_guided.run(ws, interactive=False, out=lines.append) == 2
    assert "yourself in a terminal" in lines[0]


def test_yes_sets_telegram_up_and_then_asks_for_the_rules_that_depend_on_it(ws: Workspace) -> None:
    code, asked, _ = run(ws, "y", "y", add_telegram=fake_telegram_setup)
    assert code == 0 and len(asked) == 2
    rules = json.loads((ws.root.parent / ".claude" / "settings.local.json").read_text())[
        "permissions"
    ]["allow"]
    assert "Bash(git push origin main)" in rules  # only offered because Telegram is now on
    assert "mcp__keel" in rules


def test_not_now_changes_nothing_and_asks_again_next_time(ws: Workspace) -> None:
    run(ws, "n", "n", add_telegram=fake_telegram_setup)
    assert not setup_guided.telegram_on() and not permissions.declined(ws)
    assert not (ws.root.parent / ".claude" / "settings.local.json").exists()
    states = {s["id"]: s["state"] for s in setup_status(ws)["steps"]}
    assert states["telegram"] == "decide" and states["permissions"] == "decide"


def test_never_is_remembered_and_setup_stops_asking(ws: Workspace) -> None:
    run(ws, "never", "never", add_telegram=fake_telegram_setup)
    states = {s["id"]: s["state"] for s in setup_status(ws)["steps"]}
    assert states["telegram"] == "done" and states["permissions"] == "done"
    code, asked, lines = run(ws, add_telegram=fake_telegram_setup)
    assert code == 0 and asked == [] and any("you said never" in line for line in lines)


def test_a_failed_telegram_setup_says_how_to_try_again_and_goes_on(ws: Workspace) -> None:
    _, asked, lines = run(ws, "y", "n", add_telegram=lambda: 1)
    assert len(asked) == 2 and any("keel extensions add telegram" in line for line in lines)


def test_the_command_refuses_without_a_terminal(
    ws: Workspace, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert main(["setup", "--guided", "--workspace", str(ws.root)]) == 2
    assert "terminal" in capsys.readouterr().out


def test_the_checklist_points_a_person_to_the_one_command(ws: Workspace) -> None:
    steps = {s["id"]: s for s in setup_status(ws)["steps"]}
    assert steps["telegram"]["action"] == {"command": "keel setup --guided"}
    assert steps["permissions"]["action"] == {"command": "keel setup --guided"}
