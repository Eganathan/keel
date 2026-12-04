"""Importing a browser's exported bookmarks into the Quick links collection."""

from __future__ import annotations

from pathlib import Path

import pytest

from keel import quicklinks
from keel.cli import main
from keel.importers import bookmark_warnings, bookmarks_items, run_import
from keel.store import Workspace

EXPORT = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Bookmarks</TITLE>
<H1>Bookmarks</H1>
<DL><p>
    <DT><H3>Stores</H3>
    <DL><p>
        <DT><A HREF="https://apps.example.com/app" ADD_DATE="1">App Store</A>
        <DT><A HREF="https://play.example.com/app">Play Store</A>
        <DT><H3>Beta</H3>
        <DL><p>
            <DT><A HREF="https://beta.example.com">TestFlight</A>
        </DL><p>
    </DL><p>
    <DT><H3>Tools</H3>
    <DL><p>
        <DT><A HREF="https://build.example.com">Build &amp; deploy</A>
        <DT><A HREF="javascript:alert(1)">Bookmarklet</A>
        <DT><A HREF="file:///etc/passwd">A local file</A>
    </DL><p>
    <DT><A HREF="https://status.example.com">Status page</A>
</DL><p>
"""


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "p" / ".keel", "Bookmarks")
    quicklinks.install_quick_links(workspace)
    return workspace


@pytest.fixture
def export(tmp_path: Path) -> Path:
    path = tmp_path / "bookmarks.html"
    path.write_text(EXPORT, encoding="utf-8")
    return path


def test_folders_become_groups_and_bookmarks_become_links_inside_them(export: Path) -> None:
    items = bookmarks_items(export, "links")
    groups = {i.title: i for i in items if i.url is None}
    links = {i.title: i for i in items if i.url}
    assert set(groups) == {
        "Stores",
        "Stores / Beta",
        "Tools",
    }  # a nested folder is flattened into its path
    assert (
        links["App Store"].parent == groups["Stores"].id
        and links["TestFlight"].parent == groups["Stores / Beta"].id
    )
    assert (
        links["Build & deploy"].parent == groups["Tools"].id and links["Status page"].parent is None
    )
    assert (
        links["App Store"].url == "https://apps.example.com/app"
        and links["App Store"].description == "Bookmark: apps.example.com"
    )


def test_only_web_addresses_are_imported_and_the_rest_are_reported(export: Path) -> None:
    items = bookmarks_items(export, "links")
    assert not any(i.url and not i.url.startswith(("http://", "https://")) for i in items)
    assert "Bookmarklet" not in {i.title for i in items}
    assert any("2 bookmarks are not web addresses" in w for w in bookmark_warnings(export))


def test_a_second_import_changes_nothing_because_ids_are_stable(
    ws: Workspace, export: Path
) -> None:
    first = run_import(ws, "links", bookmarks_items(export, "links"), apply=True)
    assert len(first.created) == 8 and not first.problems
    again = run_import(ws, "links", bookmarks_items(export, "links"), apply=True)
    assert not again.created and len(again.unchanged) == 8
    entries = {e["title"]: e for e in quicklinks.entries(ws)}
    assert [c["title"] for c in entries["Stores"]["children"]] == ["App Store", "Play Store"]
    assert entries["Status page"]["url"] == "https://status.example.com"
    assert quicklinks.pinned(ws) == []  # importing never pins: you choose what goes in the sidebar


def test_the_command_previews_then_applies(
    ws: Workspace, export: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    where = ["--workspace", str(ws.root)]
    assert main(["import", "bookmarks", str(export), "--collection", "links", *where]) == 0
    assert "dry run" in capsys.readouterr().out and ws.list_items("links") == []
    assert (
        main(["import", "bookmarks", str(export), "--collection", "links", "--apply", *where]) == 0
    )
    assert len(ws.list_items("links")) == 8


def test_a_file_that_is_not_bookmarks_is_refused_in_plain_words(
    ws: Workspace, tmp_path: Path
) -> None:
    empty = tmp_path / "x.html"
    empty.write_text("<html><body>nothing here</body></html>", encoding="utf-8")
    with pytest.raises(ValueError, match="no bookmarks"):
        bookmarks_items(empty, "links")
