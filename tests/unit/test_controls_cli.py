"""The terminal side of Controls: what a person types when there is no agent."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from keel import actions, actions_cli, runs
from keel.cli import main
from keel.store import Workspace

SERVER = """import os, time
print("serving " + os.environ["KEEL_ARG_SITE"] + " at http://localhost:4321/", flush=True)
while True:
    time.sleep(0.1)
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    workspace = Workspace.init(tmp_path / ".keel", "CLI")
    actions.draft(
        workspace.root,
        "preview",
        {
            "title": "Preview",
            "description": "A pretend server, for tests.",
            "tier": "read",
            "args": ["site"],
            "background": True,
            "run": "preview.py",
        },
        "Stop it when done.",
        SERVER,
    )
    actions.approve(workspace.root, "preview", by="test")
    return workspace.root


def keel(root: Path, *words: str) -> int:
    return main([*words, "--workspace", str(root)])


@pytest.mark.skipif(sys.platform == "win32", reason="background actions need macOS or Linux")
def test_a_server_is_started_listed_read_and_stopped_from_the_terminal(
    root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    try:
        assert keel(root, "run", "preview", "--arg", "site=blog") == 0
        assert "http://localhost:4321/" in capsys.readouterr().out
        assert keel(root, "actions", "running") == 0
        out = capsys.readouterr().out
        assert "preview" in out and "running" in out and "site=blog" in out
        assert keel(root, "actions", "log", "preview") == 0
        assert "serving blog" in capsys.readouterr().out
        assert keel(root, "stop", "preview") == 0
        assert "stopped 1" in capsys.readouterr().out
        assert keel(root, "stop", "preview") == 1
        assert "not running" in capsys.readouterr().out
    finally:
        runs.stop(root, "preview", grace=1.0)


def test_off_and_on_from_the_terminal(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions_cli, "_person", lambda: True)
    assert keel(root, "actions", "off", "preview") == 0
    assert "switched off" in capsys.readouterr().out
    monkeypatch.setattr(actions_cli, "_person", lambda: False)  # an agent's shell
    assert keel(root, "actions", "on", "preview") == 1
    assert "switched off by the user" in capsys.readouterr().err
    monkeypatch.setattr(actions_cli, "_person", lambda: True)
    assert keel(root, "actions", "on", "preview") == 0
    assert actions.get(root, "preview").status == "approved"


def test_skills_from_the_terminal(
    root: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(actions_cli, "_person", lambda: True)
    folder = root.parent / ".claude" / "skills" / "release"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\ndescription: Releases.\n---\n", encoding="utf-8")
    assert keel(root, "skills") == 0
    assert "release" in capsys.readouterr().out
    assert keel(root, "skills", "off", "release") == 0
    assert keel(root, "skills", "list") == 0
    assert " off " in capsys.readouterr().out
    assert keel(root, "skills", "on", "release") == 0
