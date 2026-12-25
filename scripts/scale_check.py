"""How Keel behaves on a big workspace: time the common reads and measure the size of what git sees.

    uv run python scripts/scale_check.py [items] [memo_megabytes]

It builds a throwaway workspace of made-up data (never a real one), in a temporary folder, and prints one line per
operation. It is a measurement, not a test: run it before a release and compare with the numbers in `docs/scale.md`.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# a machine with no settings: its add-ons and memory would be asked over the network, which is not Keel's own speed
os.environ["HOME"] = os.environ["KEEL_HOME"] = tempfile.mkdtemp(prefix="keel-scale-home-")
os.environ.pop("SMRITI", None)

from keel.discover import track  # noqa: E402
from keel.doctor import diagnose  # noqa: E402
from keel.presets import install_command_center  # noqa: E402
from keel.store import Workspace  # noqa: E402
from keel.tools import Toolbox  # noqa: E402

PROJECTS = [f"project-{n}" for n in range(8)]


def build(hub: Path, items: int, memo_mb: float) -> Workspace:
    for name in PROJECTS:
        (hub / "projects" / name).mkdir(parents=True)
        (hub / "projects" / name / "README.md").write_text(f"# {name}\n", encoding="utf-8")
    ws = Workspace.init(hub / ".keel", "Scale")
    install_command_center(ws, definition_of_done=False)
    ws.set_projects("projects")
    track(ws, PROJECTS)
    box = Toolbox(ws, client="cli")
    for n in range(items):
        project = PROJECTS[n % len(PROJECTS)]
        box.call(
            "add_item",
            {
                "collection": "todos",
                "id": f"todo-{n:05d}",
                "title": f"Task {n} for {project}: change the thing that handles case {n}",
                "description": f"Details for task {n}. "
                + "The behaviour should be checked on device. " * 6,
                "fields": {"project": project, "priority": ("P0", "P1", "P2", "P3")[n % 4]},
            },
        )
        if n % 3 == 1:
            box.call(
                "move_item",
                {"collection": "todos", "id": f"todo-{n:05d}", "to_state": "in-progress"},
            )
    docs = hub / ".keel" / "docs"
    docs.mkdir(exist_ok=True)
    per_memo = 20_000
    for n in range(int(memo_mb * 1_000_000 // per_memo)):
        project = PROJECTS[n % len(PROJECTS)]
        (docs / f"memo-{n:04d}.md").write_text(
            f"# Memo {n}\n\n"
            + f"A paragraph about how project {project} works, with detail. " * (per_memo // 55),
            encoding="utf-8",
        )
        box.call(
            "add_item",
            {
                "collection": "docs",
                "id": f"memo-{n:04d}",
                "title": f"Memo {n}: {project}",
                "description": f"How {project} works, part {n}.",
                "path": f".keel/docs/memo-{n:04d}.md",
                "fields": {"project": project, "kind": "memo"},
            },
        )
    return ws


def timed(label: str, fn, repeat: int = 3) -> None:  # type: ignore[no-untyped-def]
    best = min(_once(fn) for _ in range(repeat))
    print(f"{label:46} {best * 1000:8.0f} ms")


def _once(fn) -> float:  # type: ignore[no-untyped-def]
    start = time.perf_counter()
    fn()
    return time.perf_counter() - start


def main() -> int:
    items = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    memo_mb = float(sys.argv[2]) if len(sys.argv) > 2 else 3.0
    with tempfile.TemporaryDirectory() as folder:
        hub = Path(folder) / "hub"
        hub.mkdir()
        start = time.perf_counter()
        ws = build(hub, items, memo_mb)
        print(
            f"built {items} todos and {memo_mb} MB of memos in {time.perf_counter() - start:.1f} s"
        )
        box = Toolbox(Workspace.open(ws.root), client="cli")
        timed("open the workspace", lambda: Workspace.open(ws.root))
        timed(
            "list_items todos (default, 50 rows)",
            lambda: box.call("list_items", {"collection": "todos"}),
        )
        timed(
            "list_items todos state=open limit=100",
            lambda: box.call("list_items", {"collection": "todos", "state": "open", "limit": 100}),
        )
        timed(
            "list_items todos for one project",
            lambda: box.call("list_items", {"collection": "todos", "project": PROJECTS[0]}),
        )
        timed("get_item", lambda: box.call("get_item", {"collection": "todos", "id": "todo-00007"}))
        timed("search (word in memos)", lambda: box.call("search", {"query": "behaviour"}))
        timed("search (word in titles)", lambda: box.call("search", {"query": "handles case 77"}))
        timed("briefing (whole workspace)", lambda: box.call("briefing", {"all_projects": True}))
        timed("briefing (one project)", lambda: box.call("briefing", {"project": PROJECTS[0]}))
        timed("doctor", lambda: diagnose(ws.root))
        timed(
            "add_item",
            lambda: box.call(
                "add_item",
                {
                    "collection": "todos",
                    "id": f"x-{time.perf_counter_ns()}",
                    "title": "T",
                    "description": "d",
                },
            ),
            repeat=3,
        )
        files = [
            p
            for p in ws.root.rglob("*")
            if p.is_file() and "local" not in p.relative_to(ws.root).parts
        ]
        size = sum(p.stat().st_size for p in files)
        print(f"{len(files)} files, {size / 1_000_000:.1f} MB under .keel/")
        git = ["git", "-C", str(hub)]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run(
            [*git, "-c", "user.email=a@example.com", "-c", "user.name=a", "commit", "-qm", "first"],
            check=True,
        )
        box.call(
            "move_item", {"collection": "todos", "id": "todo-00003", "to_state": "in-progress"}
        )
        box.call(
            "update_item", {"collection": "todos", "id": "todo-00005", "fields": {"priority": "P0"}}
        )
        stat = (
            subprocess.run([*git, "diff", "--stat"], capture_output=True, text=True, check=True)
            .stdout.strip()
            .splitlines()
        )
        print("after moving one item and editing another, git changed:")
        print("\n".join("  " + line for line in stat[-4:]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
