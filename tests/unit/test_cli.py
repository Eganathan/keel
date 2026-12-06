from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from keel.cli import main
from keel.model import Collection, FieldDef
from keel.store import Workspace


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--preset", "tracker"]) == 0
    return tmp_path


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_init_makes_a_hidden_workspace_with_a_gitignore(project: Path) -> None:
    workspace = project / ".keel"
    assert (workspace / "keel.config.json").is_file()
    assert "local/" in (workspace / ".gitignore").read_text()
    assert json.loads((workspace / "keel.config.json").read_text())["name"] == project.name


def test_commands_find_the_hidden_workspace_from_a_subfolder(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "src" / "deep").mkdir(parents=True)
    monkeypatch.chdir(project / "src" / "deep")
    code, out, _ = run(capsys, "context")
    assert code == 0 and "todos (0 items, workflow todo)" in out


def test_no_workspace_is_a_clear_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    code, _, err = run(capsys, "context")
    assert code == 1 and "no Keel workspace" in err


def test_add_show_move_list_search(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = run(
        capsys,
        "add",
        "todos",
        "fix-login",
        "--title",
        "Fix login",
        "--description",
        "Login fails.",
        "--field",
        "priority=high",
        "--tag",
        "auth",
    )
    assert code == 0 and "todos/fix-login  [open]" in out
    assert run(capsys, "move", "todos", "fix-login", "in-progress")[0] == 0
    code, out, _ = run(capsys, "list", "todos", "--state", "in-progress")
    assert code == 0 and "fix-login  [in-progress]  high  Fix login" in out
    code, out, _ = run(capsys, "search", "login")
    assert "todos/fix-login" in out
    code, out, _ = run(capsys, "show", "todos", "fix-login", "--json")
    assert json.loads(out)["fields"] == {"priority": "high"}
    code, _, err = run(capsys, "move", "todos", "fix-login", "done")
    assert code == 1 and "does not allow" in err


def test_a_secret_is_given_as_a_reference_and_shown_masked(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    Workspace.open(project / ".keel").create_collection(
        Collection("accounts", "Accounts", "Logins.", fields=(FieldDef("password", "secret"),))
    )
    code, _, _ = run(
        capsys,
        "add",
        "accounts",
        "admin",
        "--title",
        "Admin",
        "--description",
        "Admin login.",
        "--secret",
        "password=env:ADMIN_LOGIN",
    )
    assert code == 0
    _, shown, _ = run(capsys, "show", "accounts", "admin")
    assert "password: ••••" in shown and "ADMIN_LOGIN" not in shown


def test_a_text_field_cannot_hold_a_secret_reference(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(
        capsys,
        "add",
        "projects",
        "site",
        "--title",
        "Site",
        "--description",
        "The site.",
        "--secret",
        "branch=env:SITE_LOGIN",
    )
    assert code == 1 and "secret_ref" in err


def test_delete_needs_yes_outside_a_terminal_and_is_audited(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(capsys, "add", "docs", "note", "--title", "Note", "--description", "A note.")
    code, _, err = run(capsys, "delete", "docs", "note")
    assert code == 1 and "--yes" in err
    code, out, _ = run(capsys, "delete", "docs", "note", "--yes")
    assert code == 0 and "deleted note" in out
    audit = [
        json.loads(line)
        for line in (project / ".keel" / "local" / "audit.jsonl").read_text().splitlines()
    ]
    assert [(e["tool"], e["ok"], e["client"]) for e in audit] == [
        ("add_item", True, "cli"),
        ("delete_item", True, "cli"),
    ]


def test_import_checklist_is_a_dry_run_until_apply(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    backlog = project / "blog.md"
    backlog.write_text("- [x] Done thing\n- [ ] Open thing\n", encoding="utf-8")
    code, out, _ = run(
        capsys, "import", "checklist", str(backlog), "--collection", "todos", "--project", "blog"
    )
    assert code == 0 and "dry run" in out and "2 to create" in out
    _, listing, _ = run(capsys, "list", "todos")
    assert listing.strip() == ""
    code, out, _ = run(
        capsys,
        "import",
        "checklist",
        str(backlog),
        "--collection",
        "todos",
        "--project",
        "blog",
        "--apply",
    )
    assert code == 0 and "applied" in out
    _, listing, _ = run(capsys, "list", "todos")
    assert "[done]" in listing and "[open]" in listing


def test_import_json_and_docs(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    registry = project / "projects.json"
    registry.write_text(
        json.dumps([{"id": "blog", "name": "Blog", "stack": "Hugo"}]), encoding="utf-8"
    )
    code, out, _ = run(
        capsys,
        "import",
        "json",
        str(registry),
        "--collection",
        "projects",
        "--id-key",
        "id",
        "--title-key",
        "name",
        "--field",
        "stack",
        "--apply",
    )
    assert code == 0 and "1 to create" in out
    docs = project / "notes"
    docs.mkdir()
    (docs / "plan.md").write_text("# Plan\n\nThe plan.\n", encoding="utf-8")
    code, out, _ = run(
        capsys,
        "import",
        "docs",
        str(docs),
        "--collection",
        "docs",
        "--root",
        str(project),
        "--apply",
    )
    assert code == 0
    _, shown, _ = run(capsys, "show", "docs", "notes-plan")
    assert "path: notes/plan.md" in shown


def test_mcp_for_a_workspace_that_was_asked_for_by_name_but_is_missing_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no workspace and none named, `keel mcp` serves the first-run tools instead (see
    tests/integration/test_first_run.py); a workspace named but missing is still an error."""
    monkeypatch.chdir(tmp_path)
    code, _, err = run(capsys, "mcp", "--workspace", str(tmp_path / "nope"))
    assert code == 1 and "not a Keel workspace" in err


def test_doctor_deep_runs_the_probes_and_reports_a_broken_item(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(capsys, "doctor", "--deep")[0] == 0
    items = project / ".keel" / "collections" / "todos" / "items"
    items.mkdir(parents=True, exist_ok=True)
    (items / "broken.json").write_text("{\n", encoding="utf-8")
    code, out, _ = run(capsys, "doctor", "--deep")
    assert code == 1
    assert "probe" in out


def test_doctor_fix_moves_a_leftover_file_aside_and_undo_puts_it_back(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    items = project / ".keel" / "collections" / "todos" / "items"
    items.mkdir(parents=True, exist_ok=True)
    stray = items / ".tmp-x.json"
    stray.write_text("{", encoding="utf-8")
    code, out, _ = run(capsys, "doctor", "--fix")
    assert code == 0 and "moved" in out and not stray.exists()
    code, out, _ = run(capsys, "doctor", "--undo")
    assert code == 0 and stray.read_text(encoding="utf-8") == "{"


def test_doctor_fix_with_nothing_to_fix_says_so(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = run(capsys, "doctor", "--fix")
    assert code == 0 and "nothing to repair" in out


def test_doctor_undo_without_a_backup_is_a_clear_error(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(capsys, "doctor", "--undo")
    assert code != 0 and "no repair" in err


def test_command_center_preset_from_init_and_overflow_through_the_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--preset", "command-center"]) == 0
    ws = Workspace.open(tmp_path / ".keel")
    assert {"now", "changelog", "todos"} <= {c.id for c in ws.list_collections()}
    capsys.readouterr()

    code, out, _ = run(capsys, "retention")
    assert code == 0 and "90" in out
    assert run(capsys, "retention", "30")[0] == 0
    assert Workspace.open(tmp_path / ".keel").retention_days == 30
    assert run(capsys, "retention", "0")[0] == 1

    from dataclasses import replace

    from keel.model import Item

    old = Item(
        "old", "now", "Old work", "Done long ago.", state="completed", state_since="2025-01-01"
    )
    ws.add_item(replace(old), keep_state=True)
    code, out, _ = run(capsys, "overflow")
    assert code == 0 and "old" in out and "dry run" in out.lower()
    assert ws.get_item("now", "old")
    code, out, _ = run(capsys, "overflow", "--apply")
    assert code == 0 and "moved 1" in out
    assert ws.get_item("changelog", "old").state == "live"
    assert '"tool": "overflow"' in (tmp_path / ".keel/local/audit.jsonl").read_text()
    code, out, _ = run(capsys, "overflow", "--apply", "--json")
    assert code == 0 and '"moved": []' in out


def test_preset_command_on_an_existing_workspace(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(capsys, "preset", "command-center")[0] == 0
    assert "now" in {c.id for c in Workspace.open(project / ".keel").list_collections()}


def test_a_collection_title_works_on_the_command_line(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    added = run(capsys, "add", "Todos", "fix-login", "--title", "Fix login", "--description", "x")
    assert added[0] == 0
    code, out, _ = run(capsys, "list", "TODOS")
    assert code == 0 and "fix-login" in out
    code, _, err = run(capsys, "list", "backlog")
    assert code == 1 and "known collections:" in err


def test_list_aligns_columns_shows_priority_and_a_footer_with_totals(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for i in range(3):
        assert (
            run(
                capsys,
                "add",
                "todos",
                f"t{i}",
                "--title",
                f"Todo {i}",
                "--description",
                "x",
                "--field",
                "priority=high" if i == 0 else "priority=low",
            )[0]
            == 0
        )
    assert run(capsys, "move", "todos", "t2", "in-progress")[0] == 0
    code, out, _ = run(capsys, "list", "todos", "--limit", "2")
    lines = out.splitlines()
    assert code == 0 and lines[0].split()[:3] == ["t0", "[open]", "high"]
    assert lines[0].index("Todo 0") == lines[1].index("Todo 1")  # aligned
    assert "showing 2 of 3 (open 2, in-progress 1)" in out and "--limit" in out and "--json" in out
    code, out, _ = run(capsys, "list", "todos", "--state", "!open")
    assert code == 0 and "t2" in out and "t0" not in out and "showing 1 of 1" in out


def test_update_changes_only_what_is_given(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(
        capsys,
        "add",
        "todos",
        "fix-login",
        "--title",
        "Fix login",
        "--description",
        "Placeholder.",
        "--field",
        "priority=high",
        "--url",
        "https://example.com/a",
        "--tag",
        "auth",
    )
    code, out, _ = run(
        capsys,
        "update",
        "todos",
        "fix-login",
        "--description",
        "Login fails on empty password.",
        "--field",
        "priority=low",
    )
    assert code == 0 and "todos/fix-login" in out
    item = json.loads(run(capsys, "show", "todos", "fix-login", "--json")[1])
    assert item["description"] == "Login fails on empty password."
    assert item["title"] == "Fix login" and item["tags"] == ["auth"]  # untouched
    assert item["url"] == "https://example.com/a" and item["fields"] == {"priority": "low"}
    assert (
        run(
            capsys,
            "update",
            "todos",
            "fix-login",
            "--title",
            "Fix the login",
            "--tag",
            "a",
            "--tag",
            "b",
        )[0]
        == 0
    )
    item = json.loads(run(capsys, "show", "todos", "fix-login", "--json")[1])
    assert item["title"] == "Fix the login" and item["tags"] == [
        "a",
        "b",
    ]  # --tag replaces the tags


def test_update_can_clear_a_parent_and_refuses_nothing_to_do_or_unknown_fields(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(capsys, "add", "todos", "epic", "--title", "Epic", "--description", "x")
    run(
        capsys,
        "add",
        "todos",
        "child",
        "--title",
        "Child",
        "--description",
        "x",
        "--parent",
        "epic",
    )
    assert run(capsys, "update", "todos", "child", "--clear-parent")[0] == 0
    assert "parent" not in json.loads(run(capsys, "show", "todos", "child", "--json")[1])
    code, _, err = run(capsys, "update", "todos", "child")
    assert code == 1 and "nothing to change" in err
    code, _, err = run(capsys, "update", "todos", "child", "--field", "nope=1")
    assert code == 1 and "nope" in err
    code, _, err = run(capsys, "update", "todos", "ghost", "--title", "X")
    assert code == 1 and "does not exist" in err


def test_import_state_set_and_project_flags(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    notes = project / "notes"
    notes.mkdir()
    (notes / "plan.md").write_text("# Plan\n\nThe plan.\n", encoding="utf-8")
    base = ["import", "docs", str(notes), "--collection", "docs", "--root", str(project)]
    code, out, _ = run(capsys, *base, "--project", "blog", "--kind", "plan", "--apply")
    assert code == 0, out
    item = json.loads(run(capsys, "show", "docs", "notes-plan", "--json")[1])
    assert item["fields"]["project"] == "blog" and item["fields"]["kind"] == "plan"
    backlog = project / "b.md"
    backlog.write_text("- [ ] One\n- [ ] Two\n", encoding="utf-8")
    code, out, _ = run(
        capsys,
        "import",
        "checklist",
        str(backlog),
        "--collection",
        "todos",
        "--state",
        "in-progress",
        "--set",
        "priority=low",
        "--apply",
    )
    assert code == 0, out
    _, listing, _ = run(capsys, "list", "todos", "--state", "in-progress")
    assert "showing 2 of 2" in listing and listing.count("low") >= 2
    code, _, err = run(
        capsys, "import", "checklist", str(backlog), "--collection", "todos", "--set", "oops"
    )
    assert code == 1 and "NAME=VALUE" in err


def test_import_checklist_warns_without_a_project_when_projects_exist(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (project / "app").mkdir()
    (project / "app" / "package.json").write_text("{}", encoding="utf-8")
    assert run(capsys, "discover", "--apply")[0] == 0
    backlog = project / "b.md"
    backlog.write_text("- [ ] One\n", encoding="utf-8")
    code, out, _ = run(capsys, "import", "checklist", str(backlog), "--collection", "todos")
    assert code == 0 and "warning:" in out and "--project" in out  # a warning is not a failure


def test_schema_prints_fields_states_and_an_add_example(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = run(capsys, "schema", "Todos")
    assert code == 0 and "todos:" in out and "field priority" in out
    assert "open (start) ->" in out and "add: keel add todos my-todos --title" in out
    data = json.loads(run(capsys, "schema", "--json")[1])
    assert {c["id"] for c in data["collections"]} >= {"todos", "rcas"}
    assert run(capsys, "schema", "nope")[0] == 1


def test_agent_guide_prints_a_page_that_matches_the_workspace(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = run(capsys, "agent-guide")
    assert code == 0 and out.startswith("# Using Keel") and "`todos`" in out
    assert "keel agent-guide" in run(capsys, "briefing", "--hook")[1]


def seed_todos(capsys: pytest.CaptureFixture[str]) -> None:
    for name, priority in (("a", "high"), ("b", "low"), ("c", "high")):
        assert (
            run(
                capsys,
                "add",
                "todos",
                name,
                "--title",
                f"Todo {name}",
                "--description",
                "x",
                "--field",
                f"priority={priority}",
            )[0]
            == 0
        )
    assert run(capsys, "move", "todos", "c", "in-progress")[0] == 0


def test_list_fields_format_count_and_group_by(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    seed_todos(capsys)
    code, out, _ = run(capsys, "list", "todos", "--fields", "id,state,priority", "--format", "tsv")
    assert code == 0 and out.splitlines() == [
        "a\topen\thigh",
        "b\topen\tlow",
        "c\tin-progress\thigh",
    ]
    code, out, _ = run(capsys, "list", "todos", "--fields", "id,title", "--format", "compact")
    assert out.splitlines()[0] == "a | Todo a" and "showing" not in out
    assert run(capsys, "list", "todos", "--count")[1].strip() == "3"
    assert run(capsys, "list", "todos", "--state", "open", "--count")[1].strip() == "2"
    code, out, _ = run(capsys, "list", "todos", "--count", "--group-by", "state")
    assert out.splitlines() == ["open 2", "in-progress 1"]
    code, out, _ = run(capsys, "list", "todos", "--count", "--group-by", "priority")
    assert out.splitlines() == ["high 2", "low 1"]
    code, out, _ = run(capsys, "list", "todos", "--group-by", "priority")
    assert "high (2)" in out and "low (1)" in out and "Todo c" in out
    data = json.loads(run(capsys, "list", "todos", "--fields", "title", "--json")[1])
    assert data["items"][0] == {"id": "a", "collection": "todos", "title": "Todo a"}
    with pytest.raises(SystemExit):  # argparse refuses an unknown format
        run(capsys, "list", "todos", "--format", "nope")


def test_show_and_search_take_fields(project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seed_todos(capsys)
    shown = json.loads(run(capsys, "show", "todos", "a", "--fields", "title,priority", "--json")[1])
    assert shown == {"id": "a", "collection": "todos", "title": "Todo a", "priority": "high"}
    code, out, _ = run(capsys, "search", "todo", "--fields", "id,title", "--format", "tsv")
    assert code == 0 and "a\tTodo a" in out.splitlines()


def test_batch_reads_json_lines_from_a_file_or_stdin_and_is_all_or_nothing(
    project: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    lines = [
        {
            "op": "add",
            "collection": "todos",
            "id": "a",
            "title": "A",
            "description": "x",
            "fields": {"priority": "high"},
        },
        {"op": "add", "collection": "Todos", "id": "b", "title": "B", "description": "x"},
        {"op": "move", "collection": "todos", "id": "b", "to_state": "in-progress"},
        {"op": "update", "collection": "todos", "id": "a", "title": "Alpha"},
    ]
    file = project / "ops.jsonl"
    file.write_text("\n".join(json.dumps(line) for line in lines) + "\n\n", encoding="utf-8")
    code, out, _ = run(capsys, "batch", str(file), "--dry-run")
    assert code == 0 and "dry run" in out and "4 operations" in out
    assert run(capsys, "list", "todos")[1].strip() == ""
    code, out, _ = run(capsys, "batch", str(file))
    assert code == 0 and "applied 4 operations" in out and "todos/a" in out
    assert "Alpha" in run(capsys, "list", "todos")[1]
    import io

    monkeypatch.setattr(
        "sys.stdin",
        io.StringIO(
            json.dumps(
                {"op": "add", "collection": "todos", "id": "c", "title": "C", "description": "x"}
            )
            + "\n"
        ),
    )
    assert run(capsys, "batch", "-")[0] == 0
    file.write_text(json.dumps(lines[0]) + "\nnot json\n", encoding="utf-8")
    code, _, err = run(capsys, "batch", str(file))
    assert code == 1 and "line 2" in err
    file.write_text(
        json.dumps(
            {"op": "add", "collection": "todos", "id": "d", "title": "D", "description": "x"}
        )
        + "\n"
        + json.dumps(lines[0])
        + "\n",
        encoding="utf-8",
    )
    code, _, err = run(capsys, "batch", str(file))  # the second line repeats id a: nothing is added
    assert code == 1 and "operation 2" in err and "nothing was changed" in err
    assert (
        "todos/d" not in run(capsys, "list", "todos")[1]
        and "d  " not in run(capsys, "list", "todos")[1]
    )


def test_move_through_from_the_command_line(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(capsys, "add", "todos", "x", "--title", "X", "--description", "x")
    code, _, err = run(capsys, "move", "todos", "x", "testing")
    assert code == 1 and "you can move to" in err
    code, out, _ = run(capsys, "move", "todos", "x", "testing", "--through")
    assert code == 0 and "[testing]" in out


def test_list_where_filters_on_fields_and_upgrade_adds_the_work_fields(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run(
        capsys,
        "add",
        "todos",
        "a",
        "--title",
        "A",
        "--description",
        "x",
        "--field",
        "assignee=human",
    )
    run(capsys, "add", "todos", "b", "--title", "B", "--description", "x")
    code, out, _ = run(
        capsys,
        "list",
        "todos",
        "--where",
        "assignee=human",
        "--format",
        "compact",
        "--fields",
        "id",
    )
    assert code == 0 and out.strip() == "a"
    assert (
        run(
            capsys,
            "list",
            "todos",
            "--where",
            "assignee=!",
            "--format",
            "compact",
            "--fields",
            "id",
        )[1].strip()
        == "b"
    )
    code, _, err = run(capsys, "list", "todos", "--where", "nope=1")
    assert code == 1 and "not a field of todos" in err
    assert run(capsys, "list", "todos", "--where", "oops")[0] == 1
    # a workspace from before the fields existed: take them away, then upgrade gives them back
    collection = project / ".keel" / "collections" / "todos" / "collection.json"
    document = json.loads(collection.read_text())
    document["fields"] = [f for f in document["fields"] if f["name"] not in {"assignee", "notes"}]
    collection.write_text(json.dumps(document))
    code, out, _ = run(capsys, "upgrade")
    assert code == 0 and "fields: added" in out and "assignee" in out
    assert "assignee" in run(capsys, "schema", "todos")[1]


def _fake_mcp(monkeypatch: pytest.MonkeyPatch, *, interrupt: bool) -> list[tuple[Any, ...]]:
    """Replace the real server, which would wait for an agent, with one that returns or is interrupted."""
    import keel.mcp_server as server

    calls: list[tuple[Any, ...]] = []

    def run(root: Any, *, read_only: bool = False, **_: Any) -> None:
        calls.append((root, read_only))
        if interrupt:
            raise KeyboardInterrupt

    monkeypatch.setattr(server, "run", run)
    return calls


def test_keel_mcp_by_hand_says_what_it_is_waiting_for_and_stops_quietly_on_ctrl_c(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Run from a terminal it looks hung: it is waiting for an agent. Say so, and never show a traceback."""
    calls = _fake_mcp(monkeypatch, interrupt=True)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    code, out, err = run(capsys, "mcp")
    assert code == 130 and calls and out == ""
    assert "waiting for an AI agent" in err and "Ctrl+C" in err and "init-agent --write mcp" in err
    assert "Traceback" not in err and "stopped" in err


def test_ctrl_c_stops_it_at_once_only_when_a_person_is_at_a_terminal(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A blocked stdin reader would otherwise make the first Ctrl+C do nothing."""
    import signal

    handlers: list[Any] = []
    monkeypatch.setattr(
        signal, "signal", lambda number, handler: handlers.append((number, handler))
    )
    _fake_mcp(monkeypatch, interrupt=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    run(capsys, "mcp")
    assert [n for n, _ in handlers] == [signal.SIGINT]  # installed for a terminal
    handlers.clear()
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    run(capsys, "mcp")
    assert handlers == []  # an agent launching it keeps the default behaviour


def test_keel_mcp_launched_by_an_agent_writes_nothing_to_the_terminal(
    project: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An agent reads this process's standard output as protocol, so with no terminal there is no hint at all."""
    _fake_mcp(monkeypatch, interrupt=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    code, out, err = run(capsys, "mcp")
    assert code == 0 and out == "" and err == ""


def test_writing_the_mcp_registration_says_the_file_is_new_and_that_claude_code_asks_once(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = run(capsys, "init-agent", "--write", "mcp")
    assert code == 0 and ".mcp.json" in out
    assert "commit it" in out and ".gitignore" in out  # a new, untracked file in the project
    assert "approve" in out and "/mcp" in out and "command line still works" in out
    code, out, _ = run(
        capsys, "init-agent", "--write", "mcp"
    )  # nothing changed: no repeated lecture
    assert "approve" not in out and "already up to date" in out


def test_keel_ui_says_it_keeps_the_terminal_busy(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["ui", "--help"])
    help_text = " ".join(capsys.readouterr().out.split())
    assert "foreground" in help_text and "separate terminal" in help_text


def test_show_with_fields_that_leave_out_the_title_still_prints(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`--fields state` used to crash with a KeyError because the printer assumed a title."""
    assert (
        run(capsys, "add", "todos", "t1", "--title", "A title", "--description", "A description")[0]
        == 0
    )
    code, out, err = run(capsys, "show", "todos", "t1", "--fields", "state")
    assert (
        code == 0
        and "todos/t1" in out
        and "open" in out
        and "A title" not in out
        and "Traceback" not in err
    )
