"""Actions that keep running: a server, a poller, a long job. Started, listed, followed and stopped."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from keel import actions, runs
from keel.errors import ConflictError
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="background actions need macOS or Linux"
)

SERVER = """import os, time
print("serving " + os.environ["KEEL_ARG_SITE"] + " at http://localhost:4321/ (Ctrl-C to stop)", flush=True)
while True:
    time.sleep(0.1)
"""


def draft(box: Toolbox, action_id: str = "preview", script: str = SERVER) -> None:
    box.call(
        "draft_action",
        {
            "id": action_id,
            "title": "Preview",
            "description": "A pretend local server, for tests.",
            "tier": "read",
            "args": ["site"],
            "background": True,
            "script": script,
        },
    )


@pytest.fixture
def box(tmp_path: Path) -> Iterator[Toolbox]:
    workspace = Workspace.init(tmp_path / ".keel", "Runs")
    install_tracker(workspace)
    toolbox = Toolbox(workspace, client="mcp")
    draft(toolbox)
    yield toolbox
    for run in runs.listing(workspace.root):  # never leave a process behind
        if run.state == "running":
            runs.stop(workspace.root, run.action, run.args, grace=1.0)


def until(condition: Callable[[], bool], seconds: float = 8.0) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def states(box: Toolbox) -> list[str]:
    return [r.state for r in runs.listing(box.workspace.root)]


def test_it_starts_in_the_background_and_reports_its_link(box: Toolbox) -> None:
    result = actions.run(box.workspace.root, "preview", {"site": "blog"})
    assert result.ok and result.output["state"] == "running"
    assert result.output["urls"] == ["http://localhost:4321/"]
    [run] = runs.listing(box.workspace.root)
    assert run.action == "preview" and run.args == {"site": "blog"} and run.state == "running"
    assert "serving blog" in runs.tail(box.workspace.root, run.key)


def test_a_script_that_prints_its_link_and_then_fails_is_reported_as_failed(box: Toolbox) -> None:
    script = "import sys, time\nprint('http://localhost:4321/', flush=True)\ntime.sleep(0.5)\nsys.exit(1)\n"
    draft(box, "early", script)
    result = actions.run(box.workspace.root, "early")
    assert not result.ok and result.output["state"] == "failed"


def test_each_set_of_arguments_is_its_own_copy(box: Toolbox) -> None:
    root = box.workspace.root
    actions.run(root, "preview", {"site": "blog"})
    actions.run(root, "preview", {"site": "docs"})
    assert states(box) == ["running", "running"]
    with pytest.raises(ConflictError, match="already running"):
        actions.run(root, "preview", {"site": "blog"})


def test_stopping_one_copy_leaves_the_other(box: Toolbox) -> None:
    root = box.workspace.root
    actions.run(root, "preview", {"site": "blog"})
    actions.run(root, "preview", {"site": "docs"})
    runs.stop(root, "preview", {"site": "blog"})
    assert {r.args["site"]: r.state for r in runs.listing(root)} == {
        "blog": "stopped",
        "docs": "running",
    }
    runs.stop(root, "preview")
    assert states(box) == ["stopped", "stopped"]


def test_stopping_ends_the_processes_the_script_started(box: Toolbox, tmp_path: Path) -> None:
    beat = tmp_path / "beat"
    child = (
        f"import time\nwhile True:\n    open({str(beat)!r}, 'a').write('.')\n    time.sleep(0.05)\n"
    )
    script = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {child!r}])\n"
        "while True:\n    time.sleep(0.1)\n"
    )
    draft(box, "parent", script)
    actions.run(box.workspace.root, "parent")
    until(beat.is_file)
    runs.stop(box.workspace.root, "parent")
    size = beat.stat().st_size
    time.sleep(0.4)
    assert beat.stat().st_size == size, "the child is still running"


def test_a_job_that_ends_is_finished_or_failed(box: Toolbox) -> None:
    draft(box, "good", "print('done')\n")
    draft(box, "bad", "import sys\nprint('broke')\nsys.exit(3)\n")
    assert actions.run(box.workspace.root, "good").ok
    failed = actions.run(box.workspace.root, "bad")
    until(lambda: all(r.state != "running" for r in runs.listing(box.workspace.root)))
    found = {r.action: r for r in runs.listing(box.workspace.root)}
    assert found["good"].state == "finished" and found["good"].exit_code == 0
    assert found["bad"].state == "failed" and found["bad"].exit_code == 3
    assert not failed.ok and "broke" in str(failed.output)


def test_it_is_not_cut_off_by_the_time_limit(box: Toolbox) -> None:
    path = box.workspace.root / "actions" / "preview.md"
    path.write_text(
        path.read_text()
        .replace("---\n\n", "---\n")
        .replace("background: true", "background: true\ntimeout: 1")
    )
    actions.approve(box.workspace.root, "preview", by="ui")
    actions.run(box.workspace.root, "preview", {"site": "blog"})
    time.sleep(1.5)
    assert states(box) == ["running"]


def test_switching_it_off_stops_it(box: Toolbox) -> None:
    actions.run(box.workspace.root, "preview", {"site": "blog"})
    actions.switch(box.workspace.root, "preview", False, person=True, by="ui")
    assert states(box) == ["stopped"]


def test_a_changed_action_can_still_be_stopped(box: Toolbox) -> None:
    root = box.workspace.root
    actions.run(root, "preview", {"site": "blog"})
    (root / "actions" / "preview.py").write_text("# changed\n", encoding="utf-8")
    runs.stop(root, "preview")
    assert states(box) == ["stopped"]


def test_removing_it_stops_it_and_forgets_the_log(box: Toolbox) -> None:
    root = box.workspace.root
    actions.run(root, "preview", {"site": "blog"})
    actions.remove(root, "preview")
    assert runs.listing(root) == []
    assert not list((root / "local" / "runs").glob("*.log"))


def test_the_agent_sees_what_is_running_and_stops_it(box: Toolbox) -> None:
    box.call("run_action", {"id": "preview", "args": {"site": "blog"}})
    [running] = box.call("list_actions")["running"]
    assert running["id"] == "preview" and running["state"] == "running"
    assert running["urls"] == ["http://localhost:4321/"] and "serving blog" in running["log_tail"]
    result = box.call("stop_action", {"id": "preview", "args": {}})  # empty means every copy
    assert result["stopped"] == 1 and states(box) == ["stopped"]
    with pytest.raises(ToolError, match="not running"):
        box.call("stop_action", {"id": "preview"})


def test_secrets_are_scrubbed_from_the_log(box: Toolbox, monkeypatch: pytest.MonkeyPatch) -> None:
    value = "-".join(["fake", "value", "for", "the", "scrubber"])
    monkeypatch.setenv("FAKE_CONTROL_SECRET", value)
    item = box.call(
        "add_collection",
        {
            "id": "accounts",
            "title": "Accounts",
            "description": "For the test.",
            "fields": [{"name": "password", "type": "secret"}],
        },
    )
    assert item
    box.call(
        "add_item",
        {
            "collection": "accounts",
            "id": "one",
            "title": "One",
            "description": "One account.",
            "fields": {"password": {"secret_ref": "env:FAKE_CONTROL_SECRET"}},
        },
    )
    draft(box, "leak", "import os\nprint(os.environ['FAKE_CONTROL_SECRET'])\n")
    actions.run(box.workspace.root, "leak")
    until(lambda: all(r.state != "running" for r in runs.listing(box.workspace.root)))
    [run] = runs.listing(box.workspace.root)
    assert value not in runs.tail(box.workspace.root, run.key)


@pytest.mark.parametrize(
    ("log", "urls"),
    [
        ("Web Server is available at http://localhost:1313/ (bind)", ["http://localhost:1313/"]),
        ("Serving on 0.0.0.0 port 8000 (http://0.0.0.0:8000/)", ["http://localhost:8000/"]),
        ("\x1b[32mhttp://127.0.0.1:3000/app.\x1b[0m", ["http://127.0.0.1:3000/app"]),
        ("see https://example.com/docs and http://localhost.example.com/", []),
    ],
)
def test_only_links_to_this_machine_are_offered(log: str, urls: list[str]) -> None:
    assert runs.local_urls(log) == urls
