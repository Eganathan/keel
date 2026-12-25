"""The box that reaches anything (Cmd or Ctrl and K), and Home: what the page's code promises, and the API they use."""

from __future__ import annotations

import re
from pathlib import Path

from tests.ui.test_crew_page import git_identity, live, new, root, started, ws_of  # noqa: F401
from tests.ui.test_server import Client

from keel import crew

STATIC = Path(__file__).parents[2] / "src" / "keel" / "ui" / "static"


def text(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_the_page_loads_it_and_the_top_bar_opens_it() -> None:
    page = text("index.html")
    assert "/static/palette.js" in page
    assert 'id="search-box"' in page and 'aria-haspopup="dialog"' in page
    assert 'getElementById("search-box").onclick = openPalette' in text("palette.js")


def test_every_settings_and_library_tab_can_be_found_by_what_it_is_for() -> None:
    tabs = re.search(r"const SECTION_TABS = \{(.*?)\n\};", text("app.js"), re.DOTALL)
    about = re.search(r"const PAGE_ABOUT = \{(.*?)\n\};", text("palette.js"), re.DOTALL)
    assert tabs and about
    pages = re.findall(r'\["([a-z-]+)", "', tabs[1])
    described = set(re.findall(r'(?:^|[\s,])"?([a-z~/-]+)"?: "', about[1]))
    assert len(pages) > 10 and not set(pages) - described


def test_it_is_a_combobox_with_a_list_for_readers_and_keyboards() -> None:
    script = text("palette.js")
    for part in ('role="combobox"', 'role="listbox"', 'role="option"', "aria-activedescendant"):
        assert part in script, part


def test_a_search_brings_what_a_row_shows(live: Client) -> None:  # noqa: F811
    todo = {"collection": "todos", "id": "clock", "title": "A <b>clock</b>", "description": "tick"}
    assert live.post("/api/call", {"tool": "add_item", "arguments": todo})[0] == 200
    asked = {"tool": "search", "arguments": {"query": "clock", "limit": 12}}
    hit = live.post("/api/call", asked)[1]["result"]["hits"][0]
    assert (hit["collection"], hit["id"], hit["title"]) == ("todos", "clock", "A <b>clock</b>")


def test_a_job_brings_what_its_preview_needs_without_its_conversation(
    live: Client,  # noqa: F811
    root: Path,  # noqa: F811
    started: list[str],  # noqa: F811
) -> None:
    live.post("/api/crew/guard", {"project": "app"})
    task = new(live)[1]["id"]
    crew.remember(ws_of(root).root, task, status="approval", question="Is **this** right?")
    row = live.get("/api/crew")[1]["tasks"][0]
    assert {
        "status",
        "broke",
        "question",
        "permit",
        "held_back",
        "asks_team",
        "kind",
        "state",
    } <= set(row)
    seen = live.get(f"/api/crew/task?id={task}&since=999999999")[1]
    assert seen["log"] == [] and "<strong>this</strong>" in seen["question_html"]
