"""PDF reports through a Chromium-based browser. A fake browser stands in, so no real browser is needed."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from keel.cli import main
from keel.presets import install_tracker
from keel.report import find_browser
from keel.store import Workspace
from keel.tools import Toolbox, ToolError

FAKE = """#!/bin/sh
for arg in "$@"; do
  case "$arg" in
    --print-to-pdf=*) out="${arg#--print-to-pdf=}" ;;
    file://*) src="${arg#file://}" ;;
  esac
done
[ -n "$FAKE_FAIL" ] && { echo "boom with /secret/path" >&2; exit 1; }
[ -n "$FAKE_HTML_COPY" ] && cp "$src" "$FAKE_HTML_COPY"
printf '%%PDF-1.4 fake' > "$out"
"""


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "p" / ".keel", "Reports")
    install_tracker(workspace)
    return workspace


@pytest.fixture
def fake_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    script = tmp_path / "fake-chromium"
    script.write_text(FAKE, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("KEEL_BROWSER", str(script))
    return script


def test_the_browser_is_found_from_the_setting_or_the_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("KEEL_BROWSER", raising=False)
    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/bin/chromium" if name == "chromium" else None
    )
    monkeypatch.setattr("keel.report.KNOWN_PATHS", ())
    assert find_browser() == "/usr/bin/chromium"
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert find_browser() is None
    monkeypatch.setenv("KEEL_BROWSER", str(tmp_path / "nope"))
    assert find_browser() is None  # a setting that points nowhere is not silently replaced


def test_render_report_writes_a_pdf_under_local_reports(
    ws: Workspace, fake_browser: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tmp_path / "seen.html"
    monkeypatch.setenv("FAKE_HTML_COPY", str(seen))
    result = Toolbox(ws).call(
        "render_report",
        {"title": "Weekly <status>", "markdown": "## Done\n\n- one\n- **two**", "name": "weekly"},
    )
    assert result["name"] == "weekly.pdf" and result["bytes"] > 0
    pdf = ws.root / "local" / "reports" / "weekly.pdf"
    assert pdf.read_bytes().startswith(b"%PDF")
    html = seen.read_text()
    assert (
        "Weekly &lt;status&gt;" in html
        and "<h2>Done</h2>" in html
        and "<strong>two</strong>" in html
    )
    assert "default-src 'none'" in html  # the page can load nothing from the network


def test_the_default_name_comes_from_the_title(ws: Workspace, fake_browser: Path) -> None:
    result = Toolbox(ws).call("render_report", {"title": "Sprint 12: Review!", "markdown": "x"})
    assert result["name"].startswith("sprint-12-review") and result["name"].endswith(".pdf")


def test_unsafe_names_are_refused(ws: Workspace, fake_browser: Path) -> None:
    for bad in ("../x", "a/b", "x.pdf", ""):
        with pytest.raises(ToolError):
            Toolbox(ws).call("render_report", {"title": "t", "markdown": "x", "name": bad})


def test_no_browser_gives_a_clear_message(ws: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KEEL_BROWSER", raising=False)
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.setattr("keel.report.KNOWN_PATHS", ())
    with pytest.raises(ToolError) as caught:
        Toolbox(ws).call("render_report", {"title": "t", "markdown": "x"})
    assert "KEEL_BROWSER" in str(caught.value) and "Chrome" in str(caught.value)


def test_a_failing_browser_leaks_nothing(
    ws: Workspace, fake_browser: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_FAIL", "1")
    with pytest.raises(ToolError) as caught:
        Toolbox(ws).call("render_report", {"title": "t", "markdown": "x", "name": "bad"})
    assert "secret/path" not in str(caught.value) and "did not produce" in str(caught.value)
    assert not (ws.root / "local" / "reports" / "bad.pdf").exists()


def test_render_report_is_a_write_tool(ws: Workspace) -> None:
    assert "render_report" not in {t.name for t in Toolbox(ws, read_only=True).tools()}
    assert "render_report" in {t.name for t in Toolbox(ws).tools()}


def test_report_command_renders_a_file_and_the_briefing(
    ws: Workspace,
    fake_browser: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(ws.root.parent)
    notes = tmp_path / "notes.md"
    notes.write_text("# Notes\n\nhello", encoding="utf-8")
    assert main(["report", str(notes), "--title", "Notes", "--name", "notes"]) == 0
    assert (ws.root / "local" / "reports" / "notes.pdf").is_file()
    assert main(["report", "--briefing", "--name", "briefing"]) == 0
    assert "briefing.pdf" in capsys.readouterr().out
    assert main(["report"]) == 1


@pytest.mark.skipif(find_browser() is None, reason="no Chromium-based browser on this machine")
def test_a_real_browser_makes_a_real_pdf(ws: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KEEL_BROWSER", raising=False)
    result = Toolbox(ws).call(
        "render_report",
        {"title": "Real", "markdown": "# Hello\n\n| a | b |\n|---|---|\n| 1 | 2 |", "name": "real"},
    )
    data = (ws.root / "local" / "reports" / "real.pdf").read_bytes()
    assert data.startswith(b"%PDF") and result["bytes"] == len(data) and os.name


def test_the_title_is_not_printed_twice(
    ws: Workspace, fake_browser: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = tmp_path / "seen.html"
    monkeypatch.setenv("FAKE_HTML_COPY", str(seen))
    Toolbox(ws).call(
        "render_report", {"title": "Status", "markdown": "# Status\n\ntext", "name": "a"}
    )
    assert seen.read_text().count("<h1>") == 1
    Toolbox(ws).call("render_report", {"title": "Status", "markdown": "text only", "name": "b"})
    assert seen.read_text().count("<h1>") == 1
