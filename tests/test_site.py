"""The landing page in `site/` describes Keel, so what it says must stay true: the generated Guide and Specs pages
match the repository, and the numbers the page and the README quote are the real ones."""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType

from keel.toolspec import load_specs

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"


def generator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("site_docs", SITE / "scripts" / "docs.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_generated_guide_and_specs_pages_are_current() -> None:
    stale = [
        name
        for name, content in generator().pages().items()
        if (SITE / "src" / name).read_text(encoding="utf-8") != content
    ]
    assert not stale, f"run `uv run python site/scripts/docs.py` (out of date: {stale})"


def test_the_specs_page_lists_every_tool_once() -> None:
    page = (SITE / "src" / "specs.html").read_text(encoding="utf-8")
    ids = re.findall(r'class="panel tool"[^>]*id="tool-([a-z_]+)"', page)
    assert sorted(ids) == sorted(load_specs())


def test_the_tool_count_quoted_in_the_site_and_the_readme_is_the_real_one() -> None:
    count = len(load_specs())
    for path in (SITE / "src" / "index.html", ROOT / "README.md"):
        quoted = {
            int(n)
            for n in re.findall(
                r"\b(\d+)(?:-tool| MCP tools| tool definitions)", path.read_text(encoding="utf-8")
            )
        }
        assert quoted == {count}, (
            f"{path.name} quotes {sorted(quoted)} tools, the specs define {count}"
        )


def test_the_page_names_no_employer_or_private_project() -> None:
    for path in [*SITE.glob("src/*.html"), *SITE.glob("src/partials/*.html"), SITE / "README.md"]:
        text = path.read_text(encoding="utf-8").lower()
        assert "zoho" not in text and "ammasamrith" not in text, path.name


def test_every_screenshot_the_site_and_the_readme_show_exists() -> None:
    """A moved or missing image would leave a broken picture on the landing page and on PyPI."""
    page = (SITE / "src" / "index.html").read_text(encoding="utf-8")
    used = set(re.findall(r'src="(img/[^"]+)"', page))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    prefix = "https://raw.githubusercontent.com/Eganathan/keel/main/"
    used |= {
        f"img/{Path(u).name}"
        for u in re.findall(rf"\(({re.escape(prefix)}site/src/img/[^)]+)\)", readme)
    }
    assert used, "the page shows no screenshots"
    missing = sorted(name for name in used if not (SITE / "src" / name).is_file())
    assert not missing, f"missing screenshots: {missing} (run scripts/screenshots.py)"
    page_alts = re.findall(r"<img [^>]*>", page)
    assert page_alts and all('alt="' in tag and 'alt=""' not in tag for tag in page_alts), (
        "every picture needs a description"
    )
