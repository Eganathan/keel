"""Release hygiene: the pieces of a release that drift if nobody checks them."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

from keel import __version__

ROOT = Path(__file__).resolve().parents[1]


def project() -> dict[str, Any]:
    data: dict[str, Any] = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return data["project"]  # type: ignore[no-any-return]


def test_the_package_and_the_module_report_the_same_version() -> None:
    assert project()["version"] == __version__


def test_the_version_is_a_valid_pep_440_release() -> None:
    assert re.fullmatch(r"\d+\.\d+\.\d+((a|b|rc)\d+)?", __version__)


def test_the_changelog_has_a_section_for_this_version() -> None:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## \[{re.escape(__version__)}\]", text, re.M)


def test_every_third_party_action_is_pinned_to_a_full_commit_sha() -> None:
    uses = [
        line.split("uses:", 1)[1].split("#")[0].strip()
        for path in (ROOT / ".github" / "workflows").glob("*.yml")
        for line in path.read_text(encoding="utf-8").splitlines()
        if "uses:" in line
    ]
    assert uses
    for action in uses:
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", action), f"not pinned to a commit: {action}"


def test_the_package_says_what_it_is_for_the_index() -> None:
    meta = project()
    assert meta["license"] == {"file": "LICENSE"}
    assert any("Alpha" in c for c in meta["classifiers"])
    assert {"Homepage", "Issues"} <= set(meta["urls"])


def test_the_security_policy_names_a_way_to_report_privately() -> None:
    text = (ROOT / "SECURITY.md").read_text(encoding="utf-8")
    assert "Report a vulnerability" in text
    assert "to be added" not in text


def test_the_lockfile_records_this_version() -> None:
    """CI installs with `--locked`, which refuses a lockfile that names another version of this package."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    recorded = next(p["version"] for p in lock["package"] if p["name"] == project()["name"])
    assert recorded == __version__, "run `uv lock` and commit uv.lock after changing the version"
