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
