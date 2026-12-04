from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from keel import __version__
from keel.agents import BEGIN, END, agents_md_block, onboard_skill_text, skill_text
from keel.assets import asset_problems, asset_statuses, update_assets
from keel.cli import main
from keel.stamp import read_stamp, stamp


def states(project: Path) -> dict[str, str]:
    return {
        s.path.name if s.path.name != "SKILL.md" else s.path.parent.name: s.state
        for s in asset_statuses(project)
    }


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--preset", "tracker"]) == 0
    return tmp_path


def test_a_stamp_round_trips_and_covers_the_content() -> None:
    text = stamp("hello\nworld")
    found = read_stamp(text)
    assert (
        found is not None and found.version == __version__ and found.body.strip() == "hello\nworld"
    )
    assert found.intact and found.sha == read_stamp(stamp("hello\nworld")).sha  # type: ignore[union-attr]
    assert read_stamp(text.replace("world", "there")).intact is False  # type: ignore[union-attr]
    assert read_stamp("no stamp here") is None


def test_every_generated_asset_carries_a_stamp_and_still_holds_no_links_or_addresses() -> None:
    block = agents_md_block().removeprefix(BEGIN + "\n").removesuffix(END + "\n")
    for text in (skill_text(), onboard_skill_text(), block):
        found = read_stamp(text)
        assert found is not None and found.intact
        assert "http" not in text and "@" not in text.replace("@keel", "")
    assert agents_md_block().startswith(BEGIN) and agents_md_block().rstrip().endswith(END)


def test_nothing_installed_means_every_asset_is_missing(project: Path) -> None:
    assert set(states(project).values()) == {"missing"}
    assert asset_problems(project) == []  # not installed is not a fault


def test_installed_assets_are_current(project: Path) -> None:
    assert main(["init-agent", "--write", "all"]) == 0
    assert set(states(project).values()) == {"current"} and asset_problems(project) == []


def test_text_written_by_an_older_keel_is_stale_and_update_refreshes_it(project: Path) -> None:
    assert main(["init-agent", "--write", "all"]) == 0
    skill = project / ".claude" / "skills" / "keel" / "SKILL.md"
    skill.write_text(
        stamp("---\nname: keel\ndescription: zzold\n---\n\nzzold text"), encoding="utf-8"
    )
    assert states(project)["keel"] == "stale"
    [problem] = asset_problems(project)
    assert "keel update-agent" in problem and "out of date" in problem
    done = update_assets(project)
    assert [r.action for r in done if r.status.state == "stale"] == ["updated"]
    assert states(project)["keel"] == "current" and "zzold text" not in skill.read_text()


def test_a_hand_edited_asset_is_kept_unless_forced(project: Path) -> None:
    assert main(["init-agent", "--write", "all"]) == 0
    skill = project / ".claude" / "skills" / "keel" / "SKILL.md"
    skill.write_text(skill.read_text() + "\nMy own rule.\n", encoding="utf-8")
    assert (
        states(project)["keel"] == "edited" and asset_problems(project) == []
    )  # a choice, not a fault
    result = {r.status.label: r.action for r in update_assets(project)}
    assert "kept" in result["Claude skill: how to use Keel"] and "My own rule." in skill.read_text()
    update_assets(project, force=True)
    assert "My own rule." not in skill.read_text() and states(project)["keel"] == "current"


def test_a_file_without_a_stamp_is_reported_and_replaced_only_when_forced(project: Path) -> None:
    skill = project / ".claude" / "skills" / "keel" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: keel\ndescription: legacy\n---\n\nlegacy\n", encoding="utf-8")
    assert states(project)["keel"] == "unstamped"
    assert "older Keel" in asset_problems(project)[0]
    assert "legacy" in skill.read_text() and update_assets(project)[0].action.startswith("kept")
    update_assets(project, force=True)
    assert states(project)["keel"] == "current"


def test_the_agents_md_block_is_refreshed_in_place_and_the_rest_is_kept(project: Path) -> None:
    agents = project / "AGENTS.md"
    old = f"{BEGIN}\n{stamp('zzold block text')}{END}\n"
    agents.write_text(f"# Mine\n\nkeep me\n\n{old}\nand me\n", encoding="utf-8")
    assert states(project)["AGENTS.md"] == "stale"
    update_assets(project)
    text = agents.read_text()
    assert text.startswith("# Mine\n\nkeep me") and text.rstrip().endswith("and me")
    assert "zzold block text" not in text and states(project)["AGENTS.md"] == "current"


def test_update_agent_on_the_command_line(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init-agent", "--write", "all"]) == 0
    capsys.readouterr()
    skill = project / ".claude" / "skills" / "keel-onboard" / "SKILL.md"
    skill.write_text(
        stamp("---\nname: keel-onboard\ndescription: zzold\n---\n\nzzold"), encoding="utf-8"
    )
    assert main(["update-agent", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "would update" in out and "zzold" in skill.read_text()
    assert main(["update-agent"]) == 0
    out = capsys.readouterr().out
    assert "updated" in out and "up to date" in out and "zzold" not in skill.read_text()
    assert main(["update-agent"]) == 0 and "nothing to update" in capsys.readouterr().out


A1 = Path(__file__).resolve().parents[1] / "fixtures" / "workspaces" / "0.1.0a1"


def _a1_project(tmp_path: Path) -> Path:
    project = tmp_path / "project"
    shutil.copytree(A1, project)
    return project


def test_unedited_files_from_a_release_before_stamps_are_refreshed_by_default(
    tmp_path: Path,
) -> None:
    project = _a1_project(tmp_path)
    states = {s.path.name: (s.state, s.version) for s in asset_statuses(project)}
    assert states == {"SKILL.md": ("stale", "0.1.0a1"), "AGENTS.md": ("stale", "0.1.0a1")}
    results = update_assets(project)
    assert all(r.action == "updated" for r in results)
    assert {s.state for s in asset_statuses(project)} == {"current"}
    assert asset_problems(project) == []


def test_a_pre_stamp_file_a_person_edited_is_kept(tmp_path: Path) -> None:
    project = _a1_project(tmp_path)
    skill = project / ".claude" / "skills" / "keel" / "SKILL.md"
    skill.write_text(skill.read_text(encoding="utf-8") + "\nOur team rule: always ask first.\n")
    states = {
        s.path.parent.name: s.state for s in asset_statuses(project) if s.path.name == "SKILL.md"
    }
    assert states["keel"] == "unstamped" and states["keel-onboard"] == "stale"
    update_assets(project)
    assert "Our team rule" in skill.read_text(encoding="utf-8")  # untouched without --force
