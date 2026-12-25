"""A job given in a rush gets a plain name from the manager; a name the owner chose stays."""

from __future__ import annotations

from tests.gitkit import git_identity  # noqa: F401
from tests.unit.test_crew import Agent, quiet, says, ws  # noqa: F401

from keel import crew, crew_cli, team
from keel.store import Workspace
from keel.ui.crew_api import _brief


def test_reading_a_title() -> None:
    assert team.read_title("# Brief\n**TITLE:** Lists show the last page.\nKIND: fix") == (
        "Lists show the last page"
    )
    assert team.read_title("no title") == "" and team.read_title("TITLE: " + "x" * 90) == ""


def test_the_manager_names_a_job_that_has_only_words(ws: Workspace) -> None:  # noqa: F811
    (ws.root / "crew").mkdir(exist_ok=True)
    words = "hey the thing in the list it is broken on last page pls look and fix it because users complain a lot"
    task = crew_cli.add_task(ws, "beta", words, "auto")
    kept = crew_cli.add_task(ws, "beta", "Goal: The list ends well\n\nMore words here", "auto")
    before = ws.get_item(crew.TODOS, kept).title
    agent = Agent(says("TITLE: The last page of a list is whole\nKIND: fix\nCREW: DONE sized"))
    for _ in range(6):
        crew.run_round(ws, crew.Config(), agent, quiet, "beta")
    assert ws.get_item(crew.TODOS, task).title == "The last page of a list is whole"
    assert ws.get_item(crew.TODOS, kept).title == before


def test_a_text_is_cut_between_words() -> None:
    assert _brief("Short.") == "Short."
    long = "One whole sentence that says what this is for. " + "and then many more words " * 20
    assert _brief(long) == "One whole sentence that says what this is for."
    assert _brief("word " * 100).endswith("word…")
