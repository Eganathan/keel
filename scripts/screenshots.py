"""Make the screenshots of the web page that the README and the landing page show.

    uv run --with "playwright==1.58.0" python scripts/screenshots.py

It builds a throwaway demo workspace with made-up data (never a real one), serves it on a free local port, drives the
real page in a headless browser and writes PNGs to `site/src/img/`. Run it again after the page changes, then run
`npm run docs` in `site/` only if the guide changed (the screenshots are plain files, not generated pages).
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from keel import (  # noqa: E402
    actions,
    crew,
    crew_cli,
    crew_log,
    guard,
    permissions,
    quicklinks,
    runs,
    setup_guided,
)
from keel.agents import plan_agent_files, write_plans  # noqa: E402
from keel.cli import main as keel  # noqa: E402
from keel.connector_checks import record  # noqa: E402
from keel.discover import track  # noqa: E402
from keel.doctor import diagnose  # noqa: E402
from keel.presets import install_command_center  # noqa: E402
from keel.store import Workspace  # noqa: E402
from keel.tools import Toolbox  # noqa: E402
from keel.ui.server import build_server  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sys.exit(
        'playwright is not installed: uv run --with "playwright==1.58.0" python scripts/screenshots.py'
    )

OUT = ROOT / "site" / "src" / "img"
PROJECTS = ("android", "ios", "server", "web")

TODOS = [  # id, project, title, description, priority, state
    (
        "login-retry",
        "android",
        "Retry login after a network drop",
        "Users on flaky mobile networks get a blank screen; retry with backoff and show progress.",
        "P1",
        "in-progress",
    ),
    (
        "dark-icons",
        "android",
        "Dark mode icons look washed out",
        "Replace the grey icons with the new set from design.",
        "P2",
        "open",
    ),
    (
        "widget",
        "android",
        "Home screen widget for today's tasks",
        "A small widget that lists what is due today.",
        "P3",
        "open",
    ),
    (
        "push-perms",
        "ios",
        "Ask for push permission at the right moment",
        "Move the prompt from launch to after the first completed task.",
        "P1",
        "testing",
    ),
    (
        "tablet-layout",
        "ios",
        "iPad layout breaks in landscape",
        "The sidebar overlaps the content under 1000 points.",
        "P2",
        "open",
    ),
    (
        "rate-limit",
        "server",
        "Rate limit the public sign-up endpoint",
        "Ten requests a minute per address, with a friendly error.",
        "P1",
        "in-progress",
    ),
    (
        "db-index",
        "server",
        "Slow query on the activity feed",
        "Add the missing index and check the query plan.",
        "P2",
        "testing",
    ),
    (
        "sso-docs",
        "server",
        "Document the single sign-on flow",
        "A short page for partners: endpoints, errors and a worked example.",
        "P3",
        "open",
    ),
    (
        "pricing",
        "web",
        "Update the pricing page copy",
        "Match the new plan names and add the comparison table.",
        "P2",
        "open",
    ),
    (
        "lighthouse",
        "web",
        "Get Lighthouse above 95 on mobile",
        "Defer the chat widget and compress the hero image.",
        "P2",
        "in-progress",
    ),
]
CHANGELOG = [  # id, title, description, state
    ("release-2-4", "Release 2.4 shipped", "Android and iOS 2.4 are live in both stores.", "live"),
    (
        "sso-fix",
        "Fixed expired single sign-on tokens",
        "Tokens now refresh silently instead of logging people out.",
        "live",
    ),
    (
        "feed-speedup",
        "Activity feed is twice as fast",
        "Added the index and trimmed the payload; waiting for the next deploy.",
        "dev",
    ),
]
LINKS = [  # id, title, description, url, parent
    ("stores", "Stores", "Where the apps are listed", None, None),
    (
        "app-store",
        "App Store",
        "The iOS listing: ratings and release notes",
        "https://apps.example.com/acme",
        "stores",
    ),
    (
        "play-store",
        "Play Store",
        "The Android listing: ratings and release notes",
        "https://play.example.com/acme",
        "stores",
    ),
    ("internal", "Internal docs", "Runbooks and the single sign-on guide", None, None),
    (
        "sso-docs-link",
        "SSO guide",
        "How partners connect with single sign-on",
        "https://docs.example.com/sso",
        "internal",
    ),
    (
        "runbook",
        "Runbook",
        "On-call steps when something breaks",
        "https://docs.example.com/runbook",
        "internal",
    ),
    ("tools", "Tools", "Build, deploy and logs", None, None),
    ("build", "Build tool", "The CI dashboard", "https://ci.example.com", "tools"),
    ("logs", "Production logs", "Search the last seven days", "https://logs.example.com", "tools"),
    ("status", "Status page", "Is it down? Check here first", "https://status.example.com", None),
]


ACTIONS = [  # id, what the manifest says, the instructions, the script
    (
        "preview",
        {
            "title": "Preview the website",
            "description": "Runs the website on this machine with drafts, until it is stopped.",
            "tier": "read",
            "args": ["drafts"],
            "arg_help": {"drafts": "Leave empty to include them"},
            "choices": {"drafts": ["no"]},
            "background": True,
        },
        "Stop it when you are done.",
        "import time\nprint('Web server is available at http://localhost:1313/', flush=True)\n"
        "while True:\n    time.sleep(1)\n",
    ),
    (
        "release-notes",
        {
            "title": "Draft the release notes",
            "description": "Lists what shipped since a version, ready to paste.",
            "tier": "read",
            "args": ["since"],
            "arg_help": {"since": "A version, for example 2.4"},
        },
        "Read them before sending.",
        "print('notes')\n",
    ),
]


# jobs of the crew: project, flow, the job, its state, and what was said: minutes ago, who, text
JOBS: list[tuple[str, str, str, dict[str, object], list[tuple[float, str, str]]]] = [
    (
        "android",
        "quick",
        "Show progress while a login is retried",
        {"status": "done", "step": 1, "total_cost": 0.62},
        [
            (64, "you", "Show progress while a login is retried"),
            (64, "keel", "Worker started on sonnet"),
            (62, "tool", "Read app/login.js"),
            (61, "worker", "The retry already waits longer each time; nothing tells the person."),
            (58, "tool", "Edit app/login.js"),
            (
                56,
                "worker",
                "The button now shows a spinner and the number of the try. 41 tests pass.",
            ),
            (
                56,
                "keel",
                "Worker: The button shows a spinner and the number of the try. 41 tests pass.",
            ),
            (56, "keel", "QA started on sonnet"),
            (53, "qa", "Checked with the network off, slow and back. It recovers and says so."),
            (52, "keel", "Ready to check: a login that is retried now shows its progress."),
        ],
    ),
    (
        "web",
        "full",
        "Add a comparison table to the pricing page",
        {
            "status": "approval",
            "step": 0,
            "total_cost": 0.21,
            "question": "plan.md is ready for your approval: one table, no new dependency.",
        },
        [
            (22, "you", "Add a comparison table to the pricing page"),
            (22, "keel", "Planner started on opus"),
            (18, "keel", "plan.md is ready for your approval: one table, no new dependency."),
        ],
    ),
    (
        "ios",
        "quick",
        "Ask for push permission after the first finished task",
        {
            "status": "waiting",
            "step": 0,
            "total_cost": 0.18,
            "question": "Should people who said no be asked again? I recommend once, after a week.",
        },
        [
            (15, "you", "Ask for push permission after the first finished task"),
            (15, "keel", "Worker started on sonnet"),
            (
                12,
                "keel",
                "Should people who said no be asked again? I recommend once, after a week.",
            ),
        ],
    ),
    (
        "server",
        "quick",
        "Limit sign-ups to ten a minute for each address",
        {"status": "running", "step": 0, "total_cost": 0.24, "ran": "sonnet"},
        [
            (6, "you", "Limit sign-ups to ten a minute for each address"),
            (6, "keel", "Worker started on sonnet"),
            (1, "worker", "The limit works; now the friendly error."),
            (0.2, "tool", "Edit src/signup/limit.js"),
        ],
    ),
]


def add_crew(ws: Workspace, hub: Path) -> None:
    """Jobs in every state. No agent runs: their records are written as an agent's work would have left them."""
    for name in PROJECTS:
        repo = hub / "projects" / name
        for line in (
            ["init", "-q", "-b", "main"],
            ["add", "README.md", "package.json"],
            ["-c", "user.name=Demo", "-c", "user.email=demo@example.com", "commit", "-qm", "Start"],
        ):
            subprocess.run(["git", "-C", str(repo), *line], check=True)
        guard.install(repo, ws.root, [sys.executable, "-m", "keel"])
    for project, flow, job, state, said in JOBS:
        task = crew_cli.add_task(ws, project, job, flow)
        crew.remember(ws.root, task, pid=os.getpid(), **state)
        now = datetime.datetime.now().astimezone()
        rows = [
            {
                "at": (now - datetime.timedelta(minutes=ago)).isoformat(timespec="seconds"),
                "who": who,
                "text": text,
            }
            for ago, who, text in said
        ]
        crew_log.path(ws.root, task).write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
        )
        if state["status"] == "running":
            crew.remember(ws.root, task, since=now.timestamp() - 6 * 60)
        if state["status"] == "done":
            ws.move_through(crew.TODOS, task, "testing")


def add_costs(ws: Workspace) -> None:
    """Made-up turns, so Home has a week of costs and one job behind an expensive day."""
    tasks = sorted(crew.load_state(ws.root))
    now = datetime.datetime.now().astimezone()
    for ago, job, cost, outcome in (
        (6, 1, 1.9, "done"), (5, 2, 2.4, "done"), (4, 1, 1.2, "done"), (2, 2, 2.8, "done"),
        (1, 1, 2.1, "done"), (0, 1, 0.9, "done"), (0, 0, 3.1, "failed"), (0, 0, 2.6, "done"),
    ):  # fmt: skip
        path = crew.documents_path(ws.root, tasks[job]) / "turns.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        at = (now - datetime.timedelta(days=ago)).isoformat(timespec="seconds")
        row = {"at": at, "role": "worker", "cost": cost, "seconds": 300, "outcome": outcome}
        with path.open("a", encoding="utf-8") as out:
            out.write(json.dumps(row) + "\n")


def build(hub: Path) -> Workspace:
    for name in PROJECTS:
        (hub / "projects" / name).mkdir(parents=True)
        (hub / "projects" / name / "README.md").write_text(
            f"# {name}\n\nPart of the Acme product.\n", encoding="utf-8"
        )
        (hub / "projects" / name / "package.json").write_text("{}\n", encoding="utf-8")
    ws = Workspace.init(hub / ".keel", "Acme HQ")
    install_command_center(ws, definition_of_done=True)
    ws.set_projects("projects")
    track(ws, list(PROJECTS))
    box = Toolbox(ws, client="cli")
    for item_id, project, title, description, priority, state in TODOS:
        box.call(
            "add_item",
            {
                "collection": "todos",
                "id": item_id,
                "title": title,
                "description": description,
                "fields": {"project": project, "priority": priority},
            },
        )
        if state != "open":
            box.call("move_item", {"collection": "todos", "id": item_id, "to_state": "in-progress"})
        if state == "testing":
            box.call(
                "add_item",
                {
                    "collection": "changelog",
                    "id": f"{item_id}-row",
                    "title": title,
                    "description": "Ready for testing.",
                    "fields": {"entry": item_id},
                },
            )
            box.call("move_item", {"collection": "todos", "id": item_id, "to_state": "testing"})
    for item_id, title, description, state in CHANGELOG:
        box.call(
            "add_item",
            {"collection": "changelog", "id": item_id, "title": title, "description": description},
        )
        if state == "live":
            box.call("move_item", {"collection": "changelog", "id": item_id, "to_state": "live"})
    box.call(
        "add_item",
        {
            "collection": "now",
            "id": "launch-24",
            "title": "Launch 2.5",
            "description": "Everything for the 2.5 release.",
            "fields": {"project": "android"},
        },
    )
    for project in PROJECTS:  # one doc per project, so the page shows nothing pending
        folder = ws.root / "docs" / project
        folder.mkdir(parents=True)
        (folder / "architecture.md").write_text(
            f"# {project} architecture\n\nHow {project} is put together.\n", encoding="utf-8"
        )
        box.call(
            "add_item",
            {
                "collection": "docs",
                "id": f"{project}-architecture",
                "title": f"{project}: architecture",
                "description": f"How the {project} project is put together.",
                "path": f".keel/docs/{project}/architecture.md",
                "fields": {"project": project, "kind": "architecture"},
            },
        )
    quicklinks.install_quick_links(ws)
    for item_id, title, description, url, parent in LINKS:
        box.call(
            "add_item",
            {
                "collection": "links",
                "id": item_id,
                "title": title,
                "description": description,
                **({"url": url} if url else {}),
                **({"parent": parent} if parent else {}),
            },
        )
    quicklinks.set_pinned(ws, ["stores", "internal", "tools", "status"])
    (ws.root / "local").mkdir(exist_ok=True)
    (ws.root / "local" / "connectors.json").write_text(
        json.dumps(
            {
                "schema_version": 0,
                "outbound": "confirm",
                "connectors": {
                    "team": {
                        "kind": "telegram",
                        "secret_ref": "env:ACME_BOT_TOKEN",
                        "chats": {"team": "-1001234567", "me": "424242"},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    record(ws.root, "team", ok=True, note="bot @acme_hq_bot")
    for what in ("all", "hooks", "mcp"):
        write_plans(plan_agent_files(hub, what))
    keel(["modes", "none", "--workspace", str(ws.root)])
    # what a person would have done once in Claude Code: allow Keel's rules and approve its MCP server
    permissions.add(ws, [s.id for s in permissions.suggestions(ws)])
    setup_guided.decline_telegram()
    local = hub / ".claude" / "settings.local.json"
    settings = json.loads(local.read_text(encoding="utf-8"))
    settings["enabledMcpjsonServers"] = ["keel"]
    local.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    for action_id, fields, instructions, script in ACTIONS:
        actions.draft(
            ws.root, action_id, {**fields, "run": f"{action_id}.py"}, instructions, script
        )
        actions.approve(ws.root, action_id, by="demo")
    add_crew(ws, hub)
    return ws


def shoot(url: str) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    base = url.split("?")[0]
    shots = [
        ("home", "#/home", "dark", None),
        ("home-light", "#/home", "light", None),
        ("project", "#/p/android/home", "dark", None),
        ("board", "#/board/todos", "dark", None),
        ("crew", "#/crew", "dark", None),
        ("crew-job", "#/crew/android-show-progress-while-a-login-is-retried", "dark", None),
        ("settings", "#/settings", "dark", None),
        ("controls", "#/controls", "dark", None),
    ]
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for name, route, scheme, _ in shots:
            page = browser.new_context(
                viewport={"width": 1360, "height": 860}, color_scheme=scheme
            ).new_page()
            page.goto(url)
            page.wait_for_selector("h1")
            page.goto(base + route)
            page.wait_for_timeout(700)
            if name in {"home", "home-light", "project"}:
                for group in ("stores", "tools"):  # show the sidebar's quick links open
                    head = page.locator(f"nav [data-ql='{group}']")
                    if head.count() and head.get_attribute("aria-expanded") != "true":
                        head.click()
                page.wait_for_timeout(200)
            page.screenshot(path=str(OUT / f"{name}.png"))
            print("wrote", OUT / f"{name}.png")
        browser.close()


def main() -> int:
    with tempfile.TemporaryDirectory() as folder:
        hub = Path(folder) / "acme"
        hub.mkdir()
        # never the real machine's settings: they would show in the pictures
        os.environ["KEEL_HOME"] = str(Path(folder) / "keel-home")
        os.environ["CLAUDE_CONFIG_DIR"] = str(Path(folder) / "claude-config")
        named = Path(folder) / "gitconfig"
        named.write_text(
            "[user]\n\tname = Asha Rao\n\temail = asha@example.com\n", encoding="utf-8"
        )
        os.environ["GIT_CONFIG_GLOBAL"] = str(named)  # Home greets by git's name
        ws = build(hub)
        add_costs(ws)
        os.environ["ACME_BOT_TOKEN"] = ":".join(
            ["1", "x" * 30]
        )  # a fake token, so the demo connector reads as ready
        for finding in diagnose(ws.root).findings:  # a demo for a promo should say "healthy"
            print("doctor:", finding.severity, finding.code, finding.message[:160])
        server, token = build_server(hub / ".keel", hub, port=0)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            actions.run(ws.root, "preview")  # so the Controls page shows something running
            with crew.project_lock(ws.root, "server"):  # its agent is at work
                shoot(f"http://127.0.0.1:{server.server_address[1]}/?t={token}")
        finally:
            runs.stop(ws.root, "preview")
            server.shutdown()
            server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
