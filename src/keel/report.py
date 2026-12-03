"""PDF reports: Markdown to HTML to PDF through a Chromium-based browser (Chrome, Chromium, Edge or Brave).

No Python dependency: the browser's own `--headless --print-to-pdf` does the work, in a throw-away profile so
the user's browser data is never touched. The page carries a content policy that allows nothing from the
network. Files land in `<workspace>/local/reports/`, which is git-ignored, and are the only files a message may
attach. Messages from the browser are never passed on: they can hold file paths.
"""

from __future__ import annotations

import datetime
import html
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from keel.errors import KeelError

NAMES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "chrome",
    "microsoft-edge",
    "microsoft-edge-stable",
    "brave-browser",
)
KNOWN_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
)
TIMEOUT = 60

STYLE = """
body { font: 11pt/1.5 -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; color: #1a1a1a; margin: 0; }
h1 { font-size: 20pt; margin: 0 0 4pt; } h2 { font-size: 15pt; margin: 18pt 0 4pt; } h3 { font-size: 12pt; }
.meta { color: #666; font-size: 9pt; margin-bottom: 14pt; }
table { border-collapse: collapse; margin: 8pt 0; } th, td { border: 1px solid #bbb; padding: 3pt 7pt; text-align: left; }
th { background: #f0f0f0; } code, pre { font-family: Menlo, Consolas, monospace; font-size: 9.5pt; }
pre { background: #f6f6f6; padding: 8pt; white-space: pre-wrap; } blockquote { border-left: 3px solid #bbb; margin: 8pt 0; padding-left: 10pt; color: #444; }
"""


class ReportError(KeelError):
    """A report could not be made. The text names no file path and quotes nothing from the browser."""


def reports_dir(root: Path) -> Path:
    return root / "local" / "reports"


def find_browser(environ: dict[str, str] | None = None) -> str | None:
    """The browser to use: `KEEL_BROWSER` if set (and then nothing else), else the first Chromium-based one found."""
    env = os.environ if environ is None else environ
    chosen = env.get("KEEL_BROWSER")
    if chosen:
        return chosen if Path(chosen).is_file() or shutil.which(chosen) else None
    for name in NAMES:
        found = shutil.which(name)
        if found:
            return found
    return next((p for p in KNOWN_PATHS if Path(p).is_file()), None)


def html_page(title: str, body: str, *, show_title: bool = True) -> str:
    today = datetime.date.today().isoformat()
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        f"<title>{html.escape(title)}</title><style>{STYLE}</style></head><body>"
        f"{f'<h1>{html.escape(title)}</h1>' if show_title else ''}"
        f'<div class="meta">{today}</div>{body}</body></html>'
    )


def render_pdf(page: str, destination: Path) -> int:
    """Write `page` as a PDF to `destination` (replacing it). Returns the size in bytes."""
    browser = find_browser()
    if browser is None:
        raise ReportError(
            "no Chromium-based browser found (Chrome, Chromium, Edge or Brave): install one, "
            "or set KEEL_BROWSER to its path"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "report.html"
        source.write_text(page, encoding="utf-8")
        target = Path(tmp) / "report.pdf"
        command = [
            browser,
            "--headless",
            "--disable-gpu",
            "--no-pdf-header-footer",
            f"--user-data-dir={Path(tmp) / 'profile'}",
            f"--print-to-pdf={target}",
            source.as_uri(),
        ]
        try:
            subprocess.run(
                command, capture_output=True, timeout=TIMEOUT, check=False, stdin=subprocess.DEVNULL
            )
        except (OSError, subprocess.SubprocessError):
            raise ReportError("the browser could not be run") from None
        if not target.is_file() or not target.read_bytes()[:5] == b"%PDF-":
            raise ReportError("the browser did not produce a PDF")
        staged = destination.with_name(f".tmp-{destination.name}")
        shutil.copyfile(target, staged)
        os.replace(staged, destination)
    return destination.stat().st_size
