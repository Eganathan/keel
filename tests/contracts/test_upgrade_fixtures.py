"""The upgrade guarantee: a workspace made by any released Keel opens, reads and upgrades cleanly with this one.

Each folder under tests/fixtures/workspaces/ is a real workspace created by that release (see CONTRIBUTING.md,
"Releasing", for how to add one). Every format this Keel has ever shipped therefore keeps working, whatever the
next features change.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from keel.assets import asset_statuses
from keel.briefing import briefing
from keel.cli import main
from keel.doctor import diagnose
from keel.health import probe
from keel.store import Workspace
from keel.upgrade import pending, upgrade, workspace_format

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "workspaces"
VERSIONS = sorted(p.name for p in FIXTURES.iterdir() if p.is_dir())


@pytest.fixture(params=VERSIONS)
def copy(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    target = tmp_path / "project"
    shutil.copytree(FIXTURES / request.param, target)
    return target / ".keel"


def test_every_release_in_the_changelog_has_a_fixture_workspace() -> None:
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    released = re.findall(r"^## \[(\d[^\]]*)\]", changelog, re.M)
    assert released, "the changelog lists no release"
    missing = [v for v in released if v not in VERSIONS]
    assert not missing, f"add a fixture workspace made by each of: {missing}"


def test_a_released_workspace_opens_and_every_item_reads(copy: Path) -> None:
    pending(copy)  # the migrations to this Keel's format exist (no gap)
    if pending(copy):
        upgrade(copy)
    ws = Workspace.open(copy)
    items = sum(len(ws.list_items(c.id)) for c in ws.list_collections())
    assert items > 0 and ws.list_workflows()


def test_the_upgrade_command_leaves_a_released_workspace_healthy(
    copy: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The very command a person runs after installing a newer Keel, on a workspace the old Keel made."""
    assert main(["upgrade", "--workspace", str(copy)]) == 0, capsys.readouterr().out
    report = diagnose(copy)
    assert report.errors == 0, [f.message for f in report.findings if f.severity == "error"]
    capsys.readouterr()
    assert main(["upgrade", "--workspace", str(copy)]) == 0
    out = capsys.readouterr().out
    assert "fields: added" not in out and "data: up to date" in out  # a second run changes nothing
    assert workspace_format(copy) >= 0


def test_every_read_tool_still_works_on_a_released_workspace(copy: Path) -> None:
    assert main(["upgrade", "--workspace", str(copy)]) == 0
    assert [f for f in probe(copy) if f.severity == "error"] == []
    assert briefing(Workspace.open(copy), None)["collections"]


def test_the_upgrade_leaves_the_agent_files_of_a_released_workspace_current(copy: Path) -> None:
    """Files an older Keel wrote and nobody edited are refreshed by `keel upgrade`, with nothing to force."""
    assert main(["upgrade", "--workspace", str(copy)]) == 0
    stuck = [s for s in asset_statuses(copy.parent) if s.state not in {"current", "missing"}]
    assert stuck == [], [(s.label, s.state) for s in stuck]
