"""`@backlog:` references: one resolver, a fixed copy for the agents, and an item that outlives its crew job."""

# ruff: noqa: F811  (a fixture is named like the argument that asks for it)

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from tests.gitkit import git_identity  # noqa: F401  (a fixture)
from tests.unit.test_crew import ws  # noqa: F401  (a fixture)

from keel import backlog, crew, crew_cli, crew_log
from keel.cli import main
from keel.errors import KeelError
from keel.model import Item
from keel.store import Workspace


def item(ws: Workspace, code: str, title: str, project: str = "alpha", **fields: str) -> None:
    ws.add_item(
        Item(
            id=code,
            collection="todos",
            title=title,
            description=f"text of {code}",
            fields={**({"project": project} if project else {}), **fields},
        )
    )


def request_of(ws: Workspace, task: str) -> str:
    return (crew.documents_path(ws.root, task) / "request.md").read_text(encoding="utf-8")


def change(ws: Workspace, code: str, **changes: Any) -> None:
    ws.update_item(replace(ws.get_item("todos", code), **changes))


def test_a_code_and_an_exact_title_find_the_same_item(ws: Workspace) -> None:
    item(ws, "alpha-login", "Fix login redirect")
    for text in (
        "@backlog:alpha-login",
        "@backlog:Alpha-Login keep the old address",
        'please @backlog:"fix LOGIN redirect".',
    ):
        assert [i.id for i in backlog.resolve(ws, text)] == ["alpha-login"], text
    assert backlog.resolve(ws, "no reference here, a@backlog:alpha-login") == []


def test_a_title_that_fits_several_items_is_refused_with_their_codes(ws: Workspace) -> None:
    item(ws, "alpha-login", "Fix login")
    item(ws, "alpha-login-2", "Fix login")
    with pytest.raises(KeelError, match=r"alpha-login\b.*alpha-login-2.*code"):
        backlog.resolve(ws, '@backlog:"Fix login"')


def test_no_match_names_the_nearest_items(ws: Workspace) -> None:
    item(ws, "alpha-login", "Fix login redirect")
    with pytest.raises(KeelError, match="alpha-login"):
        backlog.resolve(ws, "@backlog:alpha-logn")


def test_a_crew_job_and_two_projects_are_refused(ws: Workspace) -> None:
    item(ws, "alpha-login", "Login")
    item(ws, "beta-menu", "Menu", project="beta")
    with pytest.raises(KeelError, match="already a crew job"):
        backlog.resolve(ws, "@backlog:one")
    with pytest.raises(KeelError, match=r"alpha-login is in alpha.*beta-menu is in beta"):
        backlog.resolve(ws, "@backlog:alpha-login @backlog:beta-menu")


def test_a_refusal_writes_nothing(ws: Workspace) -> None:
    item(ws, "alpha-login", "Login")
    with pytest.raises(KeelError):
        crew_cli.add_task(ws, "alpha", "@backlog:alpha-login @backlog:nothing-here")
    assert "crew" not in ws.get_item("todos", "alpha-login").tags
    assert not crew.documents_path(ws.root, "alpha-login").exists()
    assert crew_log.read(ws.root, "alpha-login") == []


def test_the_item_becomes_the_job_and_agents_read_a_fixed_copy(ws: Workspace) -> None:
    item(ws, "alpha-login", "Fix login redirect", acceptance="the old address works")
    item(ws, "extra", "Also the footer", project="")
    before = len(ws.list_items("todos"))
    task = crew_cli.add_task(ws, "beta", "@backlog:alpha-login and @backlog:extra, gently", "quick")

    assert task == "alpha-login" and len(ws.list_items("todos")) == before
    job = ws.get_item("todos", task)
    assert "crew" in job.tags and job.fields["project"] == "alpha"  # the item's project wins
    copy = request_of(ws, task)
    for part in (
        "and @backlog:extra, gently",
        "## From the backlog: Fix login redirect",
        "Code: alpha-login",
        "Copied: ",
        "text of alpha-login",
        "Acceptance: the old address works",
        "Code: extra",
        "text of extra",
    ):
        assert part in copy, part
    assert [r["text"] for r in crew_log.read(ws.root, task)] == [copy.strip()]
    assert backlog.codes(copy) == ["alpha-login", "extra"]

    change(ws, "alpha-login", title="Changed later", description="rewritten later")
    change(ws, "alpha-login", fields={**job.fields, "notes": "a note added later"})
    asked = crew.prompt(ws, ws.get_item("todos", task), crew.load_state(ws.root)[task])
    assert "text of alpha-login" in asked and request_of(ws, task) == copy
    for later in ("Changed later", "rewritten later", "a note added later"):
        assert later not in asked


def test_an_item_without_a_project_takes_the_one_chosen(ws: Workspace) -> None:
    item(ws, "loose", "Loose end", project="")
    task = crew_cli.add_task(ws, "beta", "@backlog:loose")
    assert task == "loose" and ws.get_item("todos", task).fields["project"] == "beta"


def test_a_finished_item_is_reopened_only_when_the_owner_says_so(ws: Workspace) -> None:
    item(ws, "alpha-old", "Old work")
    for state in ("in-progress", "testing", "done"):
        ws.move_through("todos", "alpha-old", state)
    crew.remember(ws.root, "alpha-old", step=2, session="s", status="done", flow="full")
    with pytest.raises(backlog.Finished, match="alpha-old is done"):
        crew_cli.add_task(ws, "alpha", "@backlog:alpha-old")
    assert ws.get_item("todos", "alpha-old").state == "done"

    crew_cli.add_task(ws, "alpha", "@backlog:alpha-old", "quick", reopen=True)
    assert ws.get_item("todos", "alpha-old").state == "open"
    assert crew.load_state(ws.root)["alpha-old"] == {"flow": "quick"}


def test_the_terminal_names_the_move_that_reopens(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    item(ws, "alpha-old", "Old work")
    for state in ("in-progress", "testing"):
        ws.move_through("todos", "alpha-old", state)
    ask = ["ask", "@alpha", "@backlog:alpha-old", "-w", str(ws.root.parent)]
    assert main(ask) != 0
    assert "keel move todos alpha-old in-progress" in capsys.readouterr().err
    assert main(["move", "todos", "alpha-old", "in-progress", "-w", str(ws.root.parent)]) == 0
    assert main(ask) == 0
    assert "crew" in ws.get_item("todos", "alpha-old").tags


def test_deleting_the_job_keeps_the_backlog_item(ws: Workspace) -> None:
    item(ws, "alpha-login", "Login")
    crew_cli.add_task(ws, "alpha", "@backlog:alpha-login")
    crew.delete(ws, "alpha-login")
    kept = ws.get_item("todos", "alpha-login")
    assert "crew" not in kept.tags and kept.state == "open"
    assert not crew.documents_path(ws.root, "alpha-login").exists()
    assert "alpha-login" not in crew.load_state(ws.root)

    plain = crew_cli.add_task(ws, "alpha", "add a clock")
    crew.delete(ws, plain)
    assert plain not in {i.id for i in ws.list_items("todos")}


def test_a_code_is_read_whole_so_a_typo_never_picks_a_shorter_one(ws: Workspace) -> None:
    item(ws, "alpha", "Alpha itself")
    for text in ("@backlog:alpha_login", "@backlog:alphaé"):
        with pytest.raises(KeelError, match="no backlog item"):
            backlog.resolve(ws, text)


def test_curly_quotes_name_a_title_too(ws: Workspace) -> None:
    item(ws, "alpha-login", "Fix login redirect")
    found = backlog.resolve(ws, "please @backlog:\u201cFix login redirect\u201d")
    assert [i.id for i in found] == ["alpha-login"]


@pytest.mark.parametrize(
    "text",
    [
        "@backlog:",
        "fix it @backlog:  ",
        "@backlog: alpha-login",
        '@backlog:"Fix login redirect',
        "do @backlog:'Fix login redirect' now",
        '@backlog:"" and more',
        "@backlog:alpha-login and @backlog:",
    ],
)
def test_an_unfinished_reference_starts_nothing(ws: Workspace, text: str) -> None:
    item(ws, "alpha-login", "Fix login redirect")
    before = len(ws.list_items("todos"))
    with pytest.raises(KeelError, match="@backlog:<code>"):
        crew_cli.add_task(ws, "alpha", text)
    assert len(ws.list_items("todos")) == before
    assert "crew" not in ws.get_item("todos", "alpha-login").tags


def test_words_about_the_reference_itself_are_an_ordinary_job(ws: Workspace) -> None:
    for text in (
        "fix the @backlog: suggestions",
        "document `@backlog:<code>` in the guide",
        "mail me@backlog:x",
    ):
        assert backlog.resolve(ws, text) == [], text


def test_one_item_named_twice_is_copied_once(ws: Workspace) -> None:
    item(ws, "alpha-login", "Login")
    text = '@backlog:alpha-login @backlog:"Login"'
    assert [i.id for i in backlog.resolve(ws, text)] == ["alpha-login"]


def test_a_very_long_request_and_item_are_copied_whole(ws: Workspace) -> None:
    item(ws, "alpha-long", "Long")
    change(ws, "alpha-long", description="d" * 20000)
    crew_cli.add_task(ws, "alpha", "@backlog:alpha-long " + "w " * 10000)
    copy = request_of(ws, "alpha-long")
    assert "d" * 20000 in copy and copy.count("w ") >= 9999


def test_a_dropped_item_reopens_and_an_item_in_progress_is_not_asked_about(ws: Workspace) -> None:
    item(ws, "alpha-gone", "Gone", drop_reason="not now")
    ws.move_through("todos", "alpha-gone", "dropped")
    with pytest.raises(backlog.Finished):
        crew_cli.add_task(ws, "alpha", "@backlog:alpha-gone")
    crew_cli.add_task(ws, "alpha", "@backlog:alpha-gone", reopen=True)
    back = ws.get_item("todos", "alpha-gone")
    assert back.state == "open" and "drop_reason" not in back.fields

    item(ws, "alpha-busy", "Busy")
    ws.move_through("todos", "alpha-busy", "in-progress")
    crew_cli.add_task(ws, "alpha", "@backlog:alpha-busy")
    assert ws.get_item("todos", "alpha-busy").state == "in-progress"


def test_an_item_in_an_unknown_project_writes_nothing(ws: Workspace) -> None:
    item(ws, "stray", "Stray", project="nowhere")
    with pytest.raises(KeelError, match="nowhere"):
        crew_cli.add_task(ws, "alpha", "@backlog:stray")
    assert "crew" not in ws.get_item("todos", "stray").tags
    assert not crew.documents_path(ws.root, "stray").exists()
