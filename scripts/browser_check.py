"""Drive the real UI in a headless browser: projects in the sidebar, the folder picker, bulk moves, the board, notes,
a new collection, and the older create/move/edit/delete flow. Not part of `pytest` (it needs a browser).

    uv run --with playwright python scripts/browser_check.py

The first time, install a browser for the Playwright version you run (`uv run --with playwright playwright install
chromium`); if you already have browsers from another version, pin that one: `--with "playwright==1.58.0"`.

It builds its own workspace in a temporary folder, starts the UI server on a free port, and exits non-zero on any
failed check or browser error.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1])
)  # so the tests' fake Telegram can be reused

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
    from tests.helpers import ACCOUNTS, make_item

    from keel.discover import track
    from keel.secrets import SecretRef

    ws.create_collection(ACCOUNTS)  # one secret reference that is not set, for the Secrets page
    ws.add_item(
        make_item(
            "probe",
            fields={"email": "a@example.com", "password": SecretRef("env", "KEEL_BROWSER_MISSING")},
        )
    )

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
    box.call(  # an agent's proposal, waiting for a person on the Modes page
        "draft_mode",
        {
            "id": "triage",
            "title": "Triage",
            "description": "Sort new todos",
            "body": "1. Read.\n2. Label.",
        },
    )


def controls_page(page, base: str, hub: Path) -> None:  # type: ignore[no-untyped-def]
    """The Controls page: approve an action a person added, run it with a picked argument, switch it off and on,
    start and stop a server, switch a skill, delete."""
    folder = hub / ".keel" / "actions"
    folder.mkdir(exist_ok=True)
    (folder / "hello.md").write_text(
        "---\ntitle: Hello\ndescription: Says hello.\ntier: read\nrun: hello.py\nargs: who\n"
        "arg.who: Whom to greet\nchoices.who: team, world\n---\nShow the greeting.\n",
        encoding="utf-8",
    )
    (folder / "hello.py").write_text(
        "import os\nprint('hi ' + os.environ['KEEL_ARG_WHO'])\n", encoding="utf-8"
    )
    (folder / "serve.md").write_text(
        "---\ntitle: Serve\ndescription: A pretend server.\ntier: read\nrun: serve.py\nbackground: true\n"
        "---\nStop it when done.\n",
        encoding="utf-8",
    )
    (folder / "serve.py").write_text(
        "import time\nprint('http://localhost:4321/', flush=True)\nwhile True:\n    time.sleep(0.2)\n",
        encoding="utf-8",
    )
    skill = hub / ".claude" / "skills" / "release"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text("---\ndescription: Releases.\n---\n", encoding="utf-8")
    page.evaluate("h => (location.hash = h)", "#/controls")
    page.wait_for_selector("h1:has-text('Actions')")
    page.wait_for_selector("[data-review='hello']")
    check("waiting for you" in page.inner_text("main"), "a new action waits for the person")
    for name in ("hello", "serve"):
        page.click(f"[data-review='{name}']")
        page.wait_for_selector(f"#review-{name} pre")
        page.click(f"[data-approve='{name}']")
        page.wait_for_selector(f"[data-run='{name}']")
    check(
        (hub / ".claude" / "commands" / "hello.md").is_file(), "approving writes its slash command"
    )
    page.select_option("#arg-hello-who", "team")
    page.click("[data-run='hello']")
    page.wait_for_selector("#out-hello pre")
    check("hi team" in page.inner_text("#out-hello"), "it runs with the argument picked")
    page.click("[data-run='serve']")
    page.wait_for_selector("#runs [data-stop]")
    check(
        page.get_attribute("#runs a.button", "href") == "http://localhost:4321/",
        "a running server has an Open link",
    )
    page.click("#runs [data-log]")
    page.wait_for_selector("#runs pre:has-text('localhost:4321')")
    page.click("#runs [data-stop]")
    page.wait_for_selector("#runs .pill:has-text('stopped')")
    check(True, "the server stops from the page")
    page.click("[data-off='hello']")
    page.wait_for_selector("[data-on='hello']")
    check(page.query_selector("[data-run='hello']") is None, "an action that is off has no Run")
    check(
        not (hub / ".claude" / "commands" / "hello.md").exists(),
        "switching off removes the command",
    )
    page.click("[data-on='hello']")
    page.wait_for_selector("[data-run='hello']")
    page.click("[data-skill='release']")
    page.wait_for_selector("[data-skill='release'][data-to='1']")
    check(
        '"release": "off"' in (hub / ".claude" / "settings.local.json").read_text(),
        "a skill is switched off in the local settings",
    )
    for name in ("hello", "serve"):
        page.click(f"[data-remove='{name}']")
        page.wait_for_selector("dialog[open]")
        page.click("dialog [data-yes]")
        page.wait_for_selector(f"[data-remove='{name}']", state="detached")
    page.wait_for_selector("text=No actions yet")
    check(not (folder / "hello.md").exists(), "deleting removes the files")


FAKE_REF = "env:FAKE_BOT"


def extensions_page(page) -> None:  # type: ignore[no-untyped-def]
    """Settings > Telegram: without it the page says how to set it up (in a terminal); with it, settings save from the
    page and Pause pauses it. Tool lists sit in the Library (a refused address is covered by the API test)."""
    page.evaluate("h => (location.hash = h)", "#/tool-lists")
    page.wait_for_selector("[data-reg-add]")
    check(
        page.locator("#nav a.active").inner_text() == "Library",
        "tool lists are part of the Library",
    )
    page.evaluate("h => (location.hash = h)", "#/extensions")
    page.wait_for_selector("h1:has-text('Telegram')")
    check(page.locator("#to-settings.active").count() == 1, "Telegram is a tab of Settings")
    check(
        "keel setup --guided" in page.inner_text("main"),
        "no Telegram: the page says how to set it up",
    )
    from keel import notify

    notify.save_config(notify.user_dir(), notify.Config(token_ref=FAKE_REF, chat_id="42"))
    page.evaluate("h => (location.hash = h)", "#/home")
    page.evaluate("h => (location.hash = h)", "#/extensions")
    page.wait_for_selector("[data-switch='midturn']")
    page.uncheck("[data-switch='midturn']")
    page.wait_for_selector("[data-switch='midturn']:not(:checked)")
    page.wait_for_selector(
        "#toast:has-text('Saved')"
    )  # the box unticks before the server has answered
    check(notify.load_config(notify.user_dir()).midturn is False, "unticking a switch saves it")  # type: ignore[union-attr]
    page.click("[data-pause='1']")
    page.wait_for_selector("text=Resume")
    check(notify.is_paused(notify.user_dir()), "Pause pauses Telegram")
    page.click("[data-pause='0']")
    page.wait_for_selector("text=Pause")


def modes_page(page, base: str) -> None:  # type: ignore[no-untyped-def]
    """The Modes page: built-in and forked modes, the proposal an agent made (approve, edit, reject) and the preview
    before generating files."""
    page.evaluate("h => (location.hash = h)", "#/modes")
    page.wait_for_selector("h1:has-text('Modes')")
    page.wait_for_selector("[data-draft='triage']")
    body = page.inner_text("main")
    check(
        all(m in body for m in ("plan", "review", "audit", "release")) and "built-in" in body,
        "the Modes page lists the built-in modes",
    )
    check(
        "waiting for your approval" in body.lower() and "not active until you approve" in body,
        "an agent's proposal waits for approval",
    )
    page.click("[data-edit='triage']")
    page.wait_for_selector("#mode-text")
    page.fill("#mode-text", page.input_value("#mode-text") + "3. Report.\n")
    page.click("[data-approve]")
    page.wait_for_selector("[data-save]")  # the active mode's page, not the proposal's
    page.evaluate("h => (location.hash = h)", "#/modes")
    page.wait_for_selector("h1:has-text('Modes')")
    page.wait_for_timeout(400)
    check(
        "waiting for your approval" not in page.inner_text("main").lower()
        and "yours" in page.inner_text("main"),
        "approving a proposal makes it one of your modes",
    )
    page.evaluate("h => (location.hash = h)", "#/modes/review")
    page.wait_for_selector("[data-fork]")
    page.click("[data-fork]")
    page.wait_for_selector("[data-save]")
    check("forked" in page.inner_text("main"), "a built-in is forked into your own file")
    page.evaluate("h => (location.hash = h)", "#/modes")
    page.wait_for_selector("[data-sync]")
    page.click("[data-sync]")
    page.wait_for_selector("dialog[open]")
    check(
        "would create" in page.inner_text("dialog"), "generating commands previews the files first"
    )
    page.click("dialog [data-yes]")
    page.wait_for_timeout(900)
    page.click("[data-sync]")
    page.wait_for_selector("dialog[open]")
    check("up to date" in page.inner_text("dialog"), "after writing, the files are up to date")
    page.click("dialog [data-no]")


def connectors(page, base: str, fake, fake_base: str) -> None:  # type: ignore[no-untyped-def]
    """The guided Telegram setup against a fake Bot API: instructions, a secret panel, a check, finding chats,
    saving and a test message, then the health shown on the card."""
    fake.reply(
        "getMe",
        200,
        {"ok": True, "result": {"id": 9, "first_name": "Keel Bot", "username": "keel_helper_bot"}},
    )
    fake.reply(
        "getUpdates",
        200,
        {
            "ok": True,
            "result": [
                {
                    "update_id": 1,
                    "message": {
                        "date": 5,
                        "chat": {"id": 4242, "type": "private", "first_name": "Asha"},
                    },
                }
            ],
        },
    )
    page.goto(base + "#/connectors")
    page.wait_for_selector("[data-kind]")
    check(page.locator("[data-kind]").count() == 3, "three kinds of connector are offered")
    page.click("[data-kind=telegram]")
    page.wait_for_selector("#tg-name")
    page.select_option("#tg-source", "env")
    page.fill("#tg-secret", "KEEL_BROWSER_TOKEN")
    check(
        "export KEEL_BROWSER_TOKEN" in page.inner_text("#tg-howto"),
        "the page shows the exact command to save the secret",
    )
    page.click("#tg-verify")
    page.wait_for_selector("#tg-status.ok-text")
    check("Found" in page.inner_text("#tg-status"), "the page confirms the secret is set")
    page.click("summary:has-text('Advanced')")
    page.fill("#tg-base", fake_base)
    page.click("#tg-check")
    page.wait_for_selector("#tg-check-out.ok-text")
    check("keel_helper_bot" in page.inner_text("#tg-check-out"), "the token check names the bot")
    page.click("#tg-find")
    page.wait_for_selector("[data-chat]")
    check("Asha" in page.inner_text("#tg-chats"), "chats that wrote to the bot are listed")
    page.check("[data-chat='0']")
    page.fill("[data-chat-name='0']", "asha")
    page.click("#tg-save")
    page.wait_for_selector("[data-test-to]")
    page.click("[data-test-to='asha']")
    page.wait_for_selector("#tg-test [role=status].ok-text")
    check(
        any(
            method == "sendMessage" and payload["chat_id"] == "4242"
            for method, payload in fake.calls
        ),
        "the test message reached the chosen chat",
    )
    page.click("#setup-finish")
    page.wait_for_selector("[data-connector=telegram]")
    check(
        "verified" in page.inner_text("[data-connector=telegram]"),
        "the connector shows it was verified",
    )
    page.click("[data-check=telegram]")
    page.wait_for_timeout(700)
    check(
        "verified just now" in page.inner_text("[data-connector=telegram]"),
        "a check refreshes the health",
    )
    page.click("[data-remove=telegram]")
    page.click("dialog [data-yes]")
    page.wait_for_selector("[data-connector=telegram]", state="detached")
    # email: the port follows the security choice, and a connection that cannot be made is said in plain words
    page.click("[data-kind=email]")
    page.wait_for_selector("#em-host")
    page.select_option("#em-security", "ssl")
    check(
        page.get_attribute("#em-port", "placeholder") == "465",
        "the email port follows the security choice",
    )
    page.select_option("#em-security", "none")
    page.fill("#em-host", "127.0.0.1")
    page.fill("#em-port", "9")
    page.click("#em-check")
    page.wait_for_selector("#em-check-out.bad-text")
    out = page.inner_text("#em-check-out")
    check(
        "could not be reached" in out and "127.0.0.1" not in out,
        "a mail server that cannot be reached is explained without its address",
    )
    # Cliq: an address with no key is flagged by shape
    page.click("#back-kinds")
    page.click("[data-kind=cliq]")
    page.wait_for_selector("#cq-name")
    os.environ["KEEL_BROWSER_CLIQ"] = "https://cliq.example.com/api/v2/channelsbyname/team/message"
    page.select_option("#cq-source", "env")
    page.fill("#cq-secret", "KEEL_BROWSER_CLIQ")
    page.click("#cq-check")
    page.wait_for_selector("#cq-check-out")
    check("key" in page.inner_text("#cq-check-out"), "a Cliq address without a key is flagged")


def quick_links(page, base: str) -> None:  # type: ignore[no-untyped-def]
    """Quick links: add the collection from the sidebar, add groups and a link, pin and reorder, and use them."""
    page.goto(base + "#/home")
    page.wait_for_selector("#add-quick-links")
    page.click("#add-quick-links")
    page.wait_for_selector("#ql-grp")
    for title, description in (
        ("Stores", "Where the apps are listed"),
        ("Tools", "Build and logs"),
    ):
        page.fill("#qg-title", title)
        page.fill("#qg-desc", description)
        page.click("#ql-grp button[type=submit]")
        page.wait_for_selector(f"#pin-order [data-pin-id='{title.lower()}']")
    page.fill("#ql-title", "App Store")
    page.fill("#ql-url", "https://apps.example.com/app")
    page.fill("#ql-desc", "The iOS listing")
    page.select_option("#ql-group", "stores")
    page.click("#ql-link button[type=submit]")
    page.wait_for_selector("main a.ql-link:has-text('App Store')")
    page.fill("#ql-title", "Build tool")
    page.fill("#ql-url", "https://build.example.com")
    page.fill("#ql-desc", "The CI dashboard")
    page.select_option("#ql-group", "tools")
    page.click("#ql-link button[type=submit]")
    page.wait_for_selector("main a.ql-link:has-text('Build tool')")
    check(page.locator("nav .ql-head").count() == 2, "pinned groups appear in the sidebar")
    page.click("nav [data-ql='stores']")
    link = page.locator("nav a.ql-link", has_text="App Store")
    check(
        link.is_visible()
        and link.get_attribute("target") == "_blank"
        and "noopener" in (link.get_attribute("rel") or ""),
        "a group opens in place and its links open in a new tab safely",
    )
    check(
        page.locator("nav .ql-head").first.inner_text().startswith("Stores"),
        "pins appear in the order they were added",
    )
    page.click("[data-up='tools']")
    page.wait_for_timeout(600)
    check(
        page.locator("nav .ql-head").first.inner_text().startswith("Tools"),
        "moving an entry up reorders the sidebar",
    )
    page.click("[data-unpin='stores']")
    page.wait_for_timeout(600)
    check(page.locator("nav .ql-head").count() == 1, "unpinning removes it from the sidebar")


def bookmarks(page, base: str, hub: Path) -> None:  # type: ignore[no-untyped-def]
    """Import a browser's exported bookmarks into Quick links from the Import page: preview, then import."""
    (hub / "bookmarks.html").write_text(
        '<DL><p><DT><H3>Stores</H3><DL><p><DT><A HREF="https://apps.example.com/a">App Store</A><DT><A HREF="https://play.example.com/a">Play Store</A></DL><p>'
        '<DT><A HREF="javascript:alert(1)">Bookmarklet</A></DL><p>',
        encoding="utf-8",
    )
    page.goto(base + "#/import")
    page.wait_for_selector("#imp-kind")
    page.select_option("#imp-kind", "bookmarks")
    page.fill("#imp-path", "bookmarks.html")
    page.click("#import-form button[type=submit]")
    page.wait_for_selector("#imp-go")
    text = page.inner_text("main")
    check(
        "3 to create" in text.replace("\n", " ") and "web address" in text,
        "the bookmarks preview counts groups and links and warns about scripts",
    )
    page.click("#imp-go")
    page.wait_for_timeout(800)
    page.goto(base + "#/links")
    page.wait_for_selector("h1:has-text('Quick links')")
    page.wait_for_timeout(300)
    check(
        "App Store" in page.inner_text("main") and "Stores" in page.inner_text("main"),
        "imported bookmarks appear on the Quick links page, unpinned",
    )


def run(url: str, fake, fake_base: str, hub: Path) -> None:  # type: ignore[no-untyped-def]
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
        page.select_option("#project-switch", "android")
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
        quick_links(page, base)
        bookmarks(page, base, hub)
        page.goto(base + "#/secrets")
        page.wait_for_selector("h1:has-text('Secrets')")
        page.wait_for_timeout(300)
        text = page.inner_text("main")
        check(
            "KEEL_BROWSER_MISSING" in text and "missing" in text.lower(),
            "the Secrets page lists a secret that is not set",
        )
        check(
            "export KEEL_BROWSER_MISSING" in text and "test-accounts/probe: password" in text,
            "it shows the command to save it and where it is used",
        )
        connectors(page, base, fake, fake_base)
        modes_page(page, base)
        controls_page(page, base, hub)
        extensions_page(page)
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


def git(folder: Path, *args: str) -> str:
    import subprocess

    done = subprocess.run(
        ["git", "-C", str(folder), *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def home_flow(root: Path) -> None:
    """Where the workspace lives: the first-run question for a git project (both answers), the Setup step, and
    save and sync by click, against a bare folder standing in for a remote."""
    for name, value in (
        ("GIT_AUTHOR_NAME", "Check"),
        ("GIT_COMMITTER_NAME", "Check"),
        ("GIT_AUTHOR_EMAIL", "check@example.com"),
        ("GIT_COMMITTER_EMAIL", "check@example.com"),
        ("GIT_CONFIG_GLOBAL", str(root / "gitconfig")),
    ):
        os.environ[name] = value
    out, kept, bare = root / "public-app", root / "private-app", root / "remote.git"
    for folder in (out, kept):
        folder.mkdir()
        git(folder, "init", "-q", "-b", "main")
        (folder / "main.go").write_text("package main\n")
        git(folder, "add", ".")
        git(folder, "commit", "-q", "-m", "first")
    git(root, "init", "-q", "--bare", "-b", "main", str(bare))
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for folder, answer in ((out, "separate"), (kept, "project")):
            server, token = build_server(folder / ".keel", folder, port=0)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            base = f"http://127.0.0.1:{server.server_address[1]}/"
            page = browser.new_context(viewport={"width": 1100, "height": 900}).new_page()
            page.on("pageerror", lambda e: failures.append(f"page error: {e}"))
            page.on(
                "console", lambda m: m.type == "error" and failures.append(f"console: {m.text}")
            )
            page.goto(f"{base}?t={token}")
            page.wait_for_selector("h1:has-text('Welcome')")
            check(
                "git repository" in page.inner_text("main")
                and "Either is fine" in page.inner_text("main"),
                f"{answer}: the first-run page asks where the workspace should live",
            )
            page.click("#ws-create")
            page.wait_for_selector("#toast:not([hidden])")
            check(
                not (folder / ".keel").exists(),
                f"{answer}: nothing is created until a choice is made",
            )
            page.select_option("#ws-home", answer)
            if answer == "separate":
                page.fill("#ws-remote", str(bare))
            page.click("#ws-create")
            page.wait_for_selector("h1:has-text('Setup')")
            page.wait_for_selector("text=Where the workspace lives >> nth=-1")
            text = page.inner_text("main")
            if answer == "project":
                check(
                    "kept in this repository" in text, "keeping it in the repository is remembered"
                )
                check(
                    not (folder / ".keel" / ".git").exists(),
                    "keeping it makes no repository of its own",
                )
            else:
                check(
                    "in its own repository" in text,
                    "the Setup step shows it is in its own repository",
                )
                check(
                    git(folder, "status", "--porcelain") == "",
                    "the project's repository sees nothing of Keel",
                )
                page.click("#sync-check")
                page.wait_for_selector("#sync-out pre")
                check(
                    "no such branch yet" in page.inner_text("#sync-out"),
                    "checking shows what would happen",
                )
                check(git(bare, "branch", "--list") == "", "checking sent nothing")
                page.click("#sync-run")
                page.wait_for_selector("#toast:has-text('sent to')", timeout=10000)
                check(
                    "main" in git(bare, "branch", "--list"),
                    "Sync now sends the workspace to the remote",
                )
                (folder / ".keel" / "docs").mkdir(exist_ok=True)
                (folder / ".keel" / "docs" / "n.md").write_text("hello\n")
                page.reload()
                page.wait_for_selector("#sync-save")
                page.click("#sync-save")
                page.wait_for_selector("#toast:has-text('Saved 1')")
                check(
                    git(folder / ".keel", "log", "-1", "--format=%s").startswith("Keel: "),
                    "Save commits what changed",
                )
            page.context.close()
            server.shutdown()
            server.server_close()
        browser.close()


def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        hub = Path(folder) / "hub"
        hub.mkdir()
        os.environ["KEEL_HOME"] = str(
            Path(folder) / "keel-home"
        )  # never the real machine-wide folder
        build(hub)
        from tests.helpers import start_fake_telegram

        fake, fake_base, stop_fake = start_fake_telegram()
        os.environ["KEEL_BROWSER_TOKEN"] = ":".join(
            ["555555555", "D" * 30]
        )  # a fake bot token, in parts for the scan
        server, token = build_server(hub / ".keel", hub, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            run(f"http://127.0.0.1:{server.server_address[1]}/?t={token}", fake, fake_base, hub)
        finally:
            server.shutdown()
            server.server_close()
            stop_fake()
        home_flow(Path(folder))
    print("FAILED: " + "; ".join(failures) if failures else "all checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
