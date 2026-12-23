"""Skills kept as saved copies, and pictures of this machine's pages only."""

from __future__ import annotations

from pathlib import Path

import pytest

from keel import shot, skills
from keel.errors import KeelError, ValidationError

URL = "https://example.com/skills/testing/skill.md"


def test_a_skill_is_saved_once_and_changes_only_when_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    published = {"text": "# Testing\nfirst\n"}
    monkeypatch.setattr(skills, "fetch", lambda url: published["text"])
    assert skills.keep(tmp_path, URL) == "testing"
    published["text"] = "# Testing\nsecond\n"
    skills.keep(tmp_path, URL)
    assert "first" in skills.saved(tmp_path, "testing")  # adding again takes nothing new

    diff = skills.check(tmp_path, URL)
    assert "-first" in diff and "+second" in diff and "first" in skills.saved(tmp_path, "testing")
    published["text"] = "# Testing\nthird\n"
    assert skills.accept(tmp_path, "testing")  # exactly what was shown
    assert "second" in skills.saved(tmp_path, "testing")
    assert not skills.accept(tmp_path, "testing")


def test_a_sites_llms_file_is_named_after_the_site() -> None:
    assert skills.name_of("https://design.example.com/llms.txt") == "design"


@pytest.mark.parametrize(
    "url", ["http://example.com/skills/a/skill.md", "file:///etc/passwd", "https://example.com/"]
)
def test_only_a_proper_https_skill_address_is_fetched(url: str) -> None:
    with pytest.raises((ValidationError, KeelError)):
        skills.name_of(url)
        skills.fetch(url)


def test_only_this_machine_can_be_photographed(tmp_path: Path) -> None:
    folder = tmp_path / "project"
    folder.mkdir()
    (folder / "page.html").write_text("<p>hi</p>")
    (tmp_path / "secret.txt").write_text("x")
    assert shot.address("http://localhost:8000/a", folder) == "http://localhost:8000/a"
    assert shot.address("page.html", folder).startswith("file://")
    for target in ["https://example.com", "../secret.txt", "file:///etc/hosts", "nothing.html"]:
        with pytest.raises(ValidationError):
            shot.address(target, folder)


def test_the_browser_has_no_way_out_and_a_missing_picture_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("KEEL_BROWSER", "true")
    line = shot.command("http://localhost/", tmp_path / "a.png", 390, 800, "p")
    assert "--proxy-server=http://127.0.0.1:9" in line and "--window-size=390,800" in line
    monkeypatch.chdir(tmp_path)
    with pytest.raises(KeelError, match="took no picture"):
        shot.take("http://localhost/", tmp_path / "a.png")
