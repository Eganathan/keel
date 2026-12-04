"""Drive the real UI in a headless browser: projects in the sidebar, the folder picker, bulk moves, the board, notes,
a new collection, and the older create/move/edit/delete flow. Not part of `pytest` (it needs a browser).

    uv run --with playwright python scripts/browser_check.py

The first time, install a browser for the Playwright version you run (`uv run --with playwright playwright install
chromium`); if you already have browsers from another version, pin that one: `--with "playwright==1.58.0"`.

It builds its own workspace in a temporary folder, starts the UI server on a free port, and exits non-zero on any
failed check or browser error.
"""

from __future__ import annotations

import sys
import tempfile
import threading
from pathlib import Path

from keel.presets import install_command_center
from keel.projects import PROJECTS
from keel.store import Workspace
from keel.tools import Toolbox
from keel.ui.server import build_server

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sys.exit(
        "playwright is not installed: uv run --with playwright python scripts/browser_check.py"
    )

failures: list[str] = []


def check(ok: bool, message: str) -> None:
    print(("ok   " if ok else "FAIL ") + message)
    if not ok:
        failures.append(message)


def build(hub: Path) -> None:
    for name in ("android", "ios", "server"):
        (hub / "projects" / name).mkdir(parents=True)
    ws = Workspace.init(hub / ".keel", "Hub")
    install_command_center(ws)
    ws.set_projects("projects")
    box = Toolbox(ws, client="cli")
    from keel.discover import track

    track(ws, ["android", "ios"])
    for i in (1, 2, 3):
        box.call(
            "add_item",
            {
                "collection": "todos",
                "id": f"t{i}",
                "title": f"Android task {i}",
                "description": "d",
                "fields": {"project": "android"},
            },
        )
    box.call(
        "add_item",
        {
            "collection": "todos",
            "id": "s1",
            "title": "iOS task",
            "description": "d",
            "fields": {"project": "ios"},
        },
    )
    for i in range(18):  # enough in one column to need the "show more" button
        box.call(
            "add_item",
            {
                "collection": "todos",
                "id": f"ios-{i}",
                "title": f"iOS chore {i}",
                "description": "d",
                "fields": {"project": "ios"},
            },
        )
    box.call(
        "add_item",
        {
            "collection": "now",
            "id": "n1",
            "title": "Ship login",
            "description": "d",
            "fields": {"project": "android"},
        },
    )
    assert PROJECTS in {c.id for c in ws.list_collections()}


def run(url: str) -> None:
    base = url.split("?")[0]
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_context(viewport={"width": 1280, "height": 860}).new_page()
        page.on("pageerror", lambda e: failures.append(f"page error: {e}"))
        page.on("console", lambda m: m.type == "error" and failures.append(f"console: {m.text}"))
        page.goto(url)
        page.wait_for_selector("h1")
        page.wait_for_timeout(500)
        nav = lambda: page.inner_text("nav")  # noqa: E731
        check(
            "android" in nav() and "ios" in nav() and "1 folder found" in nav(),
            "sidebar lists projects and the found folder",
        )
        page.click("nav >> text=android")
        page.wait_for_selector("h1:has-text('android')")
        check("#/p/android/home" in page.url, "a project has its own address")
        page.click("nav >> text=Backlog")
        page.wait_for_selector("h1:has-text('Backlog')")
        page.wait_for_timeout(300)
        check(
            page.locator("tbody tr").count() == 3 and "iOS task" not in page.inner_text("main"),
            "a collection is filtered to the project",
        )
        page.locator("input[data-select]").nth(0).check()
        page.locator("input[data-select]").nth(1).check()
        check(page.is_visible("#bulk"), "ticking rows shows the bulk bar")
        page.click("#bulk-go")
        page.wait_for_timeout(700)
        page.click("text=Board")
        page.wait_for_selector(".board")
        check(page.locator(".kcard").count() == 3, "the board shows the project's cards")
        page.goto(base + "#/p/ios/board/todos")
        page.wait_for_selector(".board")
        page.wait_for_timeout(500)
        print(
            "   board cards:",
            page.locator(".kcard").count(),
            "more:",
            page.locator("[data-more]").count(),
            page.inner_text("main")[:120].replace("\n", " | "),
        )
        check(
            page.locator(".kcard").count() == 15 and page.locator("[data-more]").count() == 1,
            "a long board column shows 15 cards and a button for the rest",
        )
        overflow = page.evaluate(
            "[...document.querySelectorAll('.kmove')].some(s => s.getBoundingClientRect().right > s.closest('.kcard').getBoundingClientRect().right + 1)"
        )
        check(not overflow, "the Move select stays inside its card")
        page.click("[data-more]")
        page.wait_for_timeout(200)
        check(
            page.locator(".kcard").count() == 19 and page.locator("[data-more]").count() == 0,
            "the button reveals the rest",
        )
        page.goto(base + "#/p/android/new/todos")
        page.wait_for_selector("#title")
        page.wait_for_timeout(300)
        check(page.input_value("#f-project") == "android", "a new item starts with the project")
        page.goto(base + "#/board/now")
        page.wait_for_selector(".board")
        page.wait_for_timeout(300)
        columns = page.locator(".col")
        first = next(i for i, c in enumerate(columns.all()) if c.locator(".kcard").count())
        page.locator(".kcard").first.locator("a").drag_to(columns.nth(first + 1))
        page.wait_for_timeout(900)
        check(
            page.locator(".col").nth(first + 1).locator(".kcard").count() == 1,
            "dragging a card to the next column moves it",
        )
        page.goto(base + "#/p/android/c/todos/t1")
        page.wait_for_selector("#note-text")
        page.fill("#note-text", "Tried the retry fix")
        page.click("#note-form button")
        page.wait_for_timeout(700)
        check("Tried the retry fix" in page.inner_text("main"), "a note is added to an item")
        page.goto(base + "#/home")
        page.wait_for_selector("h1")
        page.wait_for_timeout(400)
        page.click("#add-project")
        page.wait_for_selector("dialog.picker[open]")
        page.click("dialog.picker [data-go='projects']")
        page.wait_for_timeout(400)
        check(
            page.locator("dialog.picker ul.folders li strong").all_inner_texts()
            == ["android", "ios", "server"],
            "the picker lists the folders",
        )
        page.locator("dialog.picker input[data-path='projects/server']").check()
        page.click("dialog.picker [data-yes]")
        page.wait_for_timeout(900)
        check(
            "server" in nav() and "folder found" not in nav(),
            "a ticked folder becomes a tracked project",
        )
        page.click("#add-collection")
        page.wait_for_selector("#collection-form")
        page.fill("#c-title", "Product links")
        page.fill("#c-description", "Links to the products")
        page.fill("[data-fname]", "owner")
        page.click("#collection-form button[type=submit]")
        page.wait_for_selector("h1:has-text('Product links')", timeout=5000)
        check("Product links" in nav(), "a new collection appears in the sidebar")
        page.goto(base + "#/p/server/home")
        page.wait_for_selector("h1:has-text('server')")
        page.click("#untrack")
        page.wait_for_selector("dialog[open]")
        page.click("dialog [data-yes]")
        page.wait_for_timeout(900)
        check(
            "server"
            not in nav()
            .replace("folder found", "")
            .split("COLLECTIONS")[0]
            .lower()
            .replace("projects", ""),
            "stopping tracking removes it from the sidebar",
        )
        page.goto(base + "#/setup")
        page.wait_for_selector("#setup-mode")
        page.select_option("#setup-mode", "auto")
        page.wait_for_timeout(700)
        check(
            page.input_value("#setup-mode") == "auto",
            "the agent setup mode can be switched",
        )
        page.goto(base + "#/c/todos")
        page.wait_for_selector("h1:has-text('Backlog')")
        page.click("text=New item")
        page.fill("#title", "Fix signup bug")
        page.fill("#description", "Signup fails on empty name")
        page.click("button[type=submit]")
        page.wait_for_selector("text=Move to")
        page.click("#delete")
        page.wait_for_selector("dialog[open]")
        page.click("dialog [data-yes]")
        page.wait_for_selector("text=Fix signup bug", state="detached", timeout=5000)
        check(True, "create and delete an item")
        browser.close()


def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        hub = Path(folder) / "hub"
        hub.mkdir()
        build(hub)
        server, token = build_server(hub / ".keel", hub, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            run(f"http://127.0.0.1:{server.server_address[1]}/?t={token}")
        finally:
            server.shutdown()
            server.server_close()
    print("FAILED: " + "; ".join(failures) if failures else "all checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
