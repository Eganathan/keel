from __future__ import annotations

from pathlib import Path

import pytest

from keel import modes, modes_builtin
from keel.errors import ConflictError, NotFoundError, ValidationError
from keel.presets import install_tracker
from keel.stamp import read_stamp
from keel.store import Workspace
from keel.tools import Toolbox, ToolError, load_specs


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "project" / ".keel", "Modes")
    install_tracker(workspace)
    return workspace


def test_the_default_modes_are_valid_and_the_read_only_ones_say_so() -> None:
    assert {"plan", "design", "dev", "review", "audit", "release", "debug"} <= set(
        modes_builtin.BUILTIN
    )
    for mode_id in modes_builtin.BUILTIN:
        mode = modes.builtin_mode(mode_id)
        assert mode.title and mode.description and mode.body
    assert modes.builtin_mode("audit").tier == "read"
    assert modes.builtin_mode("review").tier == "read"


def test_a_mode_round_trips_and_a_bad_file_says_why() -> None:
    mode = modes.builtin_mode("plan")
    assert modes.parse("plan", modes.to_text(mode), "builtin") == mode
    for bad in (
        "no frontmatter",
        "---\ntitle: T\n---\nbody",
        "---\ntitle: T\ndescription: D\ntier: admin\n---\n",
        "---\ntitle: T\ndescription: D\ntools: nope\n---\n",
        "---\ntitle: T\ndescription: D\ncontext: Bad Ref\n---\n",
    ):
        with pytest.raises(ValidationError):
            modes.parse("x", bad)
    with pytest.raises(ValidationError):
        modes.parse("Bad Id", modes.to_text(mode))


def test_a_mode_only_narrows_what_an_agent_may_use() -> None:
    specs = load_specs()
    read = modes.builtin_mode("audit")
    allowed = modes.allowed_tools(read)
    assert allowed is not None and all(specs[n].tier == "read" for n in allowed)
    plain = modes.builtin_mode("dev")
    assert modes.allowed_tools(plain) is None
    named = modes.parse(
        "x", "---\ntitle: X\ndescription: D\ntier: read\ntools: briefing, add_item\n---\nb"
    )
    assert modes.allowed_tools(named) == [
        "briefing"
    ]  # a write tool named under a read tier is dropped


def test_the_claude_command_narrows_with_disallowed_tools_and_never_grants(ws: Workspace) -> None:
    text = modes.command_text(modes.builtin_mode("audit"))
    head = text.split("---")[1]
    assert "allowed-tools" not in head.replace("disallowed-tools", "")
    assert "mcp__keel__add_item" in head and "Edit" in head and "description:" in head
    assert read_stamp(text) is not None and read_stamp(text).intact  # type: ignore[union-attr]
    assert "disallowed-tools" not in modes.command_text(modes.builtin_mode("dev"))


def test_fork_new_diff_adopt_and_acknowledge(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = ws.root
    path = modes.fork(root, "review")
    with pytest.raises(ConflictError):
        modes.fork(root, "review")  # a file of yours is never replaced
    assert modes.get(root, "review").source == "forked"
    assert modes.diff(root, "review") == ""
    path.write_text(path.read_text(encoding="utf-8") + "\nMy extra check.\n", encoding="utf-8")
    assert "My extra check" in modes.diff(root, "review")
    monkeypatch.setitem(
        modes_builtin.BUILTIN, "review", modes_builtin.BUILTIN["review"] + "\n7. New.\n"
    )
    assert modes.get(root, "review").changed
    modes.acknowledge(root, "review")
    assert not modes.get(root, "review").changed and "My extra check" in path.read_text(
        encoding="utf-8"
    )
    monkeypatch.setitem(
        modes_builtin.BUILTIN, "review", modes_builtin.BUILTIN["review"] + "\n8. Newer.\n"
    )
    copy = modes.adopt(root, "review")
    assert copy is not None and "My extra check" in copy.read_text(encoding="utf-8")
    assert "Newer" in path.read_text(encoding="utf-8")
    created = modes.new(root, "standup")
    assert modes.get(root, "standup").source == "yours" and created.is_file()
    with pytest.raises(NotFoundError):
        modes.get(root, "missing")


def test_a_broken_user_file_is_reported_and_the_built_in_stays_in_use(ws: Workspace) -> None:
    folder = ws.root / "modes"
    folder.mkdir()
    (folder / "plan.md").write_text("not a mode", encoding="utf-8")
    found, problems = modes.load_all(ws.root)
    assert [p.id for p in problems] == ["plan"]
    assert next(m for m in found if m.id == "plan").source == "builtin"


def test_the_agents_section_is_added_once_and_the_rest_of_the_file_is_kept(ws: Workspace) -> None:
    project = ws.root.parent
    (project / "AGENTS.md").write_text("# Mine\n\nKeep this.\n", encoding="utf-8")
    modes.apply_outputs(project, ws.root, create=True, dry_run=False)
    first = (project / "AGENTS.md").read_text(encoding="utf-8")
    assert first.startswith("# Mine\n\nKeep this.") and "`plan`" in first
    modes.apply_outputs(project, ws.root, create=True, dry_run=False)
    assert (project / "AGENTS.md").read_text(encoding="utf-8") == first


def test_an_agent_can_only_propose_and_a_person_approves(ws: Workspace) -> None:
    box = Toolbox(ws, client="mcp")
    fields = {
        "id": "triage",
        "title": "Triage",
        "description": "Sort new todos",
        "body": "1. Read.\n2. Label.",
        "rules": ["Never close an item."],
    }
    result = box.call("draft_mode", fields)
    assert result["status"] == "pending approval"
    listed = box.call("list_modes", {})
    assert [p["id"] for p in listed["pending_proposals"]] == ["triage"]
    assert "triage" not in [m["id"] for m in listed["modes"]]  # not active
    with pytest.raises(ToolError):
        box.call("get_mode", {"id": "triage"})
    existing = ws.root / "modes" / "triage.md"
    assert not existing.exists()
    modes.approve(ws.root, "triage")
    assert existing.is_file() and "proposed_by" not in existing.read_text(encoding="utf-8")
    assert box.call("get_mode", {"id": "triage"})["rules"] == ["Never close an item."]
    assert modes.list_drafts(ws.root) == []
    # a second proposal over the approved file keeps the old one when approved
    box.call("draft_mode", {**fields, "title": "Triage v2"})
    modes.approve(ws.root, "triage")
    assert len(list((ws.root / "modes" / ".history").glob("triage-*.md"))) == 1
    box.call("draft_mode", {**fields, "id": "other"})
    modes.reject(ws.root, "other")
    assert not (ws.root / "modes" / "other.md").exists()
    assert list((ws.root / "modes" / ".drafts" / ".rejected").glob("other-*.md"))


def test_a_proposal_with_a_secret_or_a_read_only_server_is_refused(ws: Workspace) -> None:
    fields = {
        "id": "bad",
        "title": "Bad",
        "description": "D",
        "body": "use key sk-" + "a1b2c3" * 8,
    }  # secret-scan: allow
    with pytest.raises(ToolError):
        Toolbox(ws, client="mcp").call("draft_mode", fields)
    with pytest.raises(ToolError) as error:
        Toolbox(ws, read_only=True).call("draft_mode", {**fields, "body": "fine"})
    assert error.value.code == "read_only"


def test_get_mode_resolves_context_within_a_budget(ws: Workspace) -> None:
    box = Toolbox(ws, client="mcp")
    for i in range(5):
        box.call(
            "add_item",
            {"collection": "todos", "id": f"t{i}", "title": f"Todo {i}", "description": "x" * 300},
        )
    mode = "---\ntitle: C\ndescription: D\ncontext: todos/t1, todos, nothing\n---\nDo it.\n"
    (ws.root / "modes").mkdir()
    (ws.root / "modes" / "c.md").write_text(mode, encoding="utf-8")
    full = box.call("get_mode", {"id": "c"})
    assert full["truncated"] is False and "Todo 1" in full["context"][0]
    assert "not found" in full["context"][2]
    small = box.call("get_mode", {"id": "c", "token_budget": 100})
    assert small["truncated"] is True
    assert sum(len(c) for c in small["context"]) + len(small["instructions"]) <= 100 * 4 + 5
