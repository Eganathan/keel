from __future__ import annotations

import json
from pathlib import Path

import pytest

from keel.errors import ValidationError
from keel.ids import slug
from keel.importers import (
    apply_defaults,
    checklist_items,
    describe_markdown,
    docs_items,
    import_warnings,
    json_items,
    make_title,
    parse_checklist,
    run_import,
)
from keel.presets import install_tracker
from keel.store import Workspace

BACKLOG = """# Blog backlog

- [x] Published the first article: a long piece about backends (`abc1234` on main), with diagrams.
- [ ] Unify the theme with the design system:
  - Adapt the stylesheet to the shared tokens.
  - Verify light and dark themes.
- [ ] Decide on the next step.

## Later

- [ ] Add a search page
Some stray text ends the bullet above.
  - not a child of anything
"""


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Import test")
    install_tracker(workspace)
    return workspace


@pytest.fixture
def backlog(tmp_path: Path) -> Path:
    path = tmp_path / "blog.md"
    path.write_text(BACKLOG, encoding="utf-8")
    return path


def test_parse_checklist_keeps_nested_lines_and_stops_at_other_text() -> None:
    entries = parse_checklist(BACKLOG)
    assert [(e.done, e.first.split()[0]) for e in entries] == [
        (True, "Published"),
        (False, "Unify"),
        (False, "Decide"),
        (False, "Add"),
    ]
    assert entries[1].extra == [
        "  - Adapt the stylesheet to the shared tokens.",
        "  - Verify light and dark themes.",
    ]
    assert entries[3].extra == []  # the stray line is not a child


def test_make_title_cuts_at_a_colon_or_full_stop_and_caps_the_length() -> None:
    assert (
        make_title("Unify the theme with the design system: adapt it")
        == "Unify the theme with the design system"
    )
    assert (
        make_title("Fix it. Then more") == "Fix it. Then more"
    )  # a cut this early would leave too little
    long = make_title("word " * 60)
    assert len(long) <= 90 and long.endswith("…")
    assert make_title("**Bold** `code` text") == "Bold code text"


def test_slug_is_a_valid_id() -> None:
    assert slug("Hello, World! 2026") == "hello-world-2026"
    assert slug("!!!") == "item"


def test_checklist_items_map_state_fields_and_description(ws: Workspace, backlog: Path) -> None:
    items = checklist_items(ws, backlog, "todos", project="blog")
    assert [i.state for i in items] == ["done", "open", "open", "open"]
    first, second = items[0], items[1]
    assert first.id.startswith("blog-published-the-first-article-")
    assert first.fields == {"project": "blog", "source": "blog.md:3"}
    assert second.description.splitlines() == [
        "Unify the theme with the design system:",
        "- Adapt the stylesheet to the shared tokens.",
        "- Verify light and dark themes.",
    ]
    assert checklist_items(ws, backlog, "todos", project="blog") == items  # ids are stable


def test_dry_run_writes_nothing_and_apply_is_idempotent(ws: Workspace, backlog: Path) -> None:
    candidates = checklist_items(ws, backlog, "todos", project="blog")
    dry = run_import(ws, "todos", candidates)
    assert (len(dry.created), dry.applied) == (4, False)
    assert ws.list_items("todos") == []

    applied = run_import(ws, "todos", candidates, apply=True)
    assert len(applied.created) == 4 and not applied.problems
    assert [i.state for i in ws.list_items("todos")].count("done") == 1

    again = run_import(ws, "todos", candidates, apply=True)
    assert (len(again.created), len(again.unchanged)) == (0, 4)


def test_changed_bullets_are_skipped_unless_overwrite(ws: Workspace, backlog: Path) -> None:
    run_import(ws, "todos", checklist_items(ws, backlog, "todos", project="blog"), apply=True)
    backlog.write_text(
        BACKLOG.replace("- [ ] Decide on the next step.", "- [x] Decide on the next step.")
    )
    changed = checklist_items(ws, backlog, "todos", project="blog")

    skipped = run_import(ws, "todos", changed, apply=True)
    assert len(skipped.skipped) == 1 and not skipped.updated

    updated = run_import(ws, "todos", changed, apply=True, overwrite=True)
    assert len(updated.updated) == 1
    states = {i.title: i.state for i in ws.list_items("todos")}
    assert states["Decide on the next step."] == "done"


def test_a_duplicate_in_one_import_is_reported(ws: Workspace, tmp_path: Path) -> None:
    path = tmp_path / "twice.md"
    path.write_text("- [ ] Same thing\n- [ ] Same thing\n", encoding="utf-8")
    report = run_import(ws, "todos", checklist_items(ws, path, "todos", project="p"))
    assert len(report.created) == 1 and len(report.problems) == 1


def test_describe_markdown_uses_the_heading_and_first_plain_paragraph() -> None:
    text = "# Memo title\n\n| a | b |\n|---|---|\n\nFirst paragraph\ncontinues here.\n\nSecond.\n"
    assert describe_markdown(text, "fallback") == ("Memo title", "First paragraph continues here.")
    assert describe_markdown("- only a list\n", "stem") == ("stem", "Document: stem")


def test_docs_items_point_at_files_relative_to_the_root(ws: Workspace, tmp_path: Path) -> None:
    root = tmp_path / "repo"
    (root / "memo").mkdir(parents=True)
    (root / "memo" / "plan.md").write_text("# The plan\n\nWhat we will do.\n", encoding="utf-8")
    (root / "memo" / "notes.md").write_text("no heading, just text\n", encoding="utf-8")
    items = docs_items(root / "memo", "docs", root=root, tag="ops")
    by_id = {i.id: i for i in items}
    plan = by_id["memo-plan"]
    assert (plan.title, plan.description, plan.path) == (
        "The plan",
        "What we will do.",
        "memo/plan.md",
    )
    assert plan.tags == ("ops",)
    assert by_id["memo-notes"].title == "notes"
    report = run_import(ws, "docs", items, apply=True)
    assert len(report.created) == 2 and not report.problems


def test_json_items_map_keys_and_reject_other_shapes(ws: Workspace, tmp_path: Path) -> None:
    path = tmp_path / "projects.json"
    path.write_text(
        json.dumps(
            [
                {
                    "id": "blog",
                    "name": "Blog",
                    "description": "Writing.",
                    "url": "https://example.com",
                    "path": "sites/blog",
                    "stack": "Hugo",
                    "workflow": "pages.yml",
                }
            ]
        ),
        encoding="utf-8",
    )
    (item,) = json_items(
        path,
        "projects",
        id_key="id",
        title_key="name",
        description_key="description",
        url_key="url",
        path_key="path",
        field_keys={"stack": "stack", "workflow": "deploy_workflow"},
    )
    assert (item.id, item.title, item.url, item.path) == (
        "blog",
        "Blog",
        "https://example.com",
        "sites/blog",
    )
    assert item.fields == {"stack": "Hugo", "deploy_workflow": "pages.yml"}
    assert not run_import(ws, "projects", [item], apply=True).problems

    path.write_text('{"not": "a list"}', encoding="utf-8")
    with pytest.raises(ValidationError):
        json_items(path, "projects", id_key="id", title_key="name")


# -- giving every imported item a state and fields, and warning about likely mistakes -------------------------


def test_defaults_give_every_item_a_state_and_fields(ws: Workspace, backlog: Path) -> None:
    items = checklist_items(ws, backlog, "todos", project="blog")
    given = apply_defaults(items, state="in-progress", fields={"priority": "low"})
    assert {i.state for i in given} == {"in-progress"}
    assert all(i.fields["priority"] == "low" and i.fields["project"] == "blog" for i in given)
    assert apply_defaults(items) == items  # nothing asked, nothing changed
    report = run_import(ws, "todos", given, apply=True)
    assert len(report.created) == 4 and not report.problems
    assert {i.state for i in ws.list_items("todos")} == {
        "in-progress"
    }  # no walk through the workflow


def test_an_unknown_default_state_is_a_problem_not_a_crash(ws: Workspace, backlog: Path) -> None:
    given = apply_defaults(checklist_items(ws, backlog, "todos"), state="nope")
    assert len(run_import(ws, "todos", given).problems) == 4


def register(ws: Workspace, name: str) -> None:
    from tests.helpers import make_item

    ws.add_item(make_item(name, collection="projects", title=name, fields={}))


def test_a_checklist_without_a_project_warns_in_a_workspace_with_projects(
    ws: Workspace, backlog: Path
) -> None:
    items = checklist_items(ws, backlog, "todos")
    assert import_warnings(ws, "todos", items, kind="checklist", project=None) == []
    register(ws, "blog")
    [warning] = import_warnings(ws, "todos", items, kind="checklist", project=None)
    assert "--project" in warning and "1 registered project" in warning
    assert import_warnings(ws, "todos", items, kind="checklist", project="blog") == []
    report = run_import(ws, "todos", items, warnings=[warning])
    assert report.warnings == [warning] and not report.problems
    assert any(line.startswith("  warning: ") for line in report.lines())


def test_docs_whose_files_cannot_be_found_warn_about_the_root(ws: Workspace) -> None:
    notes = (
        ws.root / "notes"
    )  # this workspace is not a hidden .keel, so its own folder is the project folder
    notes.mkdir()
    (notes / "plan.md").write_text("# Plan\n\nThe plan.\n", encoding="utf-8")
    right = docs_items(notes, "docs", root=ws.root)  # stored as notes/plan.md
    wrong = docs_items(notes, "docs")  # stored as plan.md
    assert import_warnings(ws, "docs", right, kind="docs", project=None) == []
    [warning] = import_warnings(ws, "docs", wrong, kind="docs", project=None)
    assert "1 of 1" in warning and "--root" in warning and ".keel" in warning


def test_a_dry_run_lets_a_child_name_a_parent_from_the_same_run(tmp_path: Path) -> None:
    """A preview must not report a problem for a good import: the parent is not written yet, but it is accepted."""
    from tests.helpers import make_item

    workspace = Workspace.init(tmp_path / ".keel", "Tree")
    install_tracker(workspace)
    parent = make_item("group", collection="docs", title="Group", fields={})
    child = make_item("leaf", collection="docs", title="Leaf", parent="group", fields={})
    preview = run_import(workspace, "docs", [parent, child], apply=False)
    assert preview.problems == [] and preview.created == ["group", "leaf"]
    assert workspace.list_items("docs") == []  # nothing was written
    assert run_import(workspace, "docs", [parent, child], apply=True).problems == []
