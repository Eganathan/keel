"""keel docs: what is missing or stale, and the prompt that gets an agent to fix it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.helpers import make_item
from tests.unit import test_onboarding as onboarding_tests

from keel.cli import main
from keel.presets import install_tracker
from keel.store import Workspace

hub = onboarding_tests.hub  # the same hub fixture: a folder of projects under git
add_doc, commit, register_android = (
    onboarding_tests.add_doc,
    onboarding_tests.commit,
    onboarding_tests.register_android,
)


def register_blog(ws: Workspace) -> None:
    from dataclasses import replace

    ws.add_item(make_item("blog", collection="projects", title="Blog", fields={}))
    ws.update_item(replace(ws.get_item("projects", "blog"), path="blog"))


def docs(hub: Workspace, capsys: pytest.CaptureFixture[str], *words: str) -> tuple[int, str]:
    capsys.readouterr()
    code = main(["docs", "--workspace", str(hub.root), *words])
    return code, capsys.readouterr().out


def test_it_lists_the_projects_with_no_docs_and_the_stale_docs_with_why(
    hub: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    sha = register_android(hub)
    register_blog(hub)
    add_doc(hub, sha)
    commit(
        hub.root.parent / "android", "src/main.kt", "changed"
    )  # android-architecture is now stale
    code, out = docs(hub, capsys)
    assert code == 0
    assert "missing" in out and "blog" in out  # a folder-project with no docs
    assert "stale" in out and "android-architecture" in out and "1 commit" in out
    assert "keel docs --prompt" in out


def test_json_gives_both_lists(hub: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    sha = register_android(hub)
    register_blog(hub)
    add_doc(hub, sha)
    commit(hub.root.parent / "android", "src/main.kt", "changed")
    code, out = docs(hub, capsys, "--json")
    data = json.loads(out)
    assert (
        code == 0 and "blog" in data["missing"] and data["stale"][0]["id"] == "android-architecture"
    )


def test_the_prompt_names_each_thing_and_the_steps_and_changes_nothing(
    hub: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    sha = register_android(hub)
    register_blog(hub)
    add_doc(hub, sha)
    commit(hub.root.parent / "android", "src/main.kt", "changed")
    before = sorted(p.name for p in (hub.root / "collections" / "docs" / "items").glob("*.json"))
    code, out = docs(hub, capsys, "--prompt")
    assert code == 0 and "keel-onboard" in out and "blog" in out and "android-architecture" in out
    assert "keel doctor" in out
    assert before == sorted(
        p.name for p in (hub.root / "collections" / "docs" / "items").glob("*.json")
    )


def test_when_there_is_nothing_to_do_it_says_so(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ws = Workspace.init(tmp_path / ".keel", "Plain")
    install_tracker(ws)
    capsys.readouterr()
    assert main(["docs", "--workspace", str(ws.root)]) == 0
    assert "up to date" in capsys.readouterr().out


def test_upgrade_ends_with_one_line_about_docs_when_some_need_attention(
    hub: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    sha = register_android(hub)
    register_blog(hub)
    add_doc(hub, sha)
    commit(hub.root.parent / "android", "src/main.kt", "changed")
    capsys.readouterr()
    main(["upgrade", "--workspace", str(hub.root), "--dry-run"])
    assert "docs: 1 missing, 1 stale (keel docs lists them)" in capsys.readouterr().out
