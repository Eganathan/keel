from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel.cli import main
from keel.errors import ValidationError
from keel.presets import install_tracker
from keel.spec import validate
from keel.store import Workspace
from keel.tools import Toolbox, ToolError
from keel.workflow import Move, Rule, State, Workflow


def git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / "ws", "Verify")
    install_tracker(workspace, require_verification=True)
    git(workspace.root, "init", "-q", "-b", "main")
    (workspace.root / "a.txt").write_text("one")
    git(workspace.root, "add", "a.txt")
    git(workspace.root, "commit", "-q", "-m", "one")
    workspace.add_item(
        make_item(
            "x",
            collection="todos",
            title="X",
            fields={"acceptance": "Login works with an empty password refused."},
        )
    )
    workspace.move("todos", "x", "in-progress")
    return workspace


def to_testing(box: Toolbox) -> dict[str, object]:
    result: dict[str, object] = box.call(
        "move_item", {"collection": "todos", "id": "x", "to_state": "testing"}
    )
    return result


def record(box: Toolbox, passed: bool, summary: str = "") -> dict[str, object]:
    args: dict[str, object] = {"collection": "todos", "id": "x", "passed": passed}
    if summary:
        args["summary"] = summary
    result: dict[str, object] = box.call("record_verification", args)
    return result


def test_the_rule_is_part_of_the_workflow_spec_and_describes_itself() -> None:
    rule = Rule("require_verified", "")
    assert "verification" in rule.describe() and "keel verify" in rule.describe()
    flow = Workflow(
        "w",
        "W",
        "d",
        (State("a", "A", initial=True), State("b", "B", final=True)),
        (Move("a", "b", (rule,)),),
    )
    document = flow.to_document()
    validate("workflow", document)
    assert document["moves"][0]["rules"] == [{"type": "require_verified"}]
    assert Workflow.from_document(document) == flow
    with pytest.raises(ValidationError):
        validate(
            "workflow",
            {
                **document,
                "moves": [
                    {"from": "a", "to": "b", "rules": [{"type": "require_verified", "field": "x"}]}
                ],
            },
        )


def test_moving_on_is_refused_without_a_passing_verification(ws: Workspace) -> None:
    box = Toolbox(ws, client="alice")
    with pytest.raises(ToolError) as caught:
        to_testing(box)
    assert "no passing verification" in str(caught.value) and "record_verification" in str(
        caught.value
    )
    record(box, False, "3 tests failed")
    with pytest.raises(ToolError):
        to_testing(box)
    item = ws.get_item("todos", "x")
    assert str(item.fields["verify_result"]).startswith("fail") and "3 tests failed" in str(
        item.fields["verify_result"]
    )


def test_a_passing_verification_at_the_current_commit_lets_the_item_move(ws: Workspace) -> None:
    box = Toolbox(ws, client="alice")
    recorded = record(box, True, "all 120 tests pass")
    head = git(ws.root, "rev-parse", "--short", "HEAD")
    assert recorded["fields"]["verified_commit"] == head  # type: ignore[index]
    assert to_testing(box)["state"] == "testing"


def test_the_verification_goes_stale_when_the_code_moves_on(ws: Workspace) -> None:
    box = Toolbox(ws, client="alice")
    record(box, True)
    (ws.root / "a.txt").write_text("two")
    git(ws.root, "commit", "-qam", "two")
    with pytest.raises(ToolError) as caught:
        to_testing(box)
    assert "verification was at commit" in str(caught.value) and "now at" in str(caught.value)
    record(box, True)
    assert to_testing(box)["state"] == "testing"


def test_without_a_repository_a_passing_result_is_enough(tmp_path: Path) -> None:
    plain = Workspace.init(tmp_path / "plain", "Plain")
    install_tracker(plain, require_verification=True)
    plain.add_item(make_item("x", collection="todos", title="X", fields={}))
    plain.move("todos", "x", "in-progress")
    box = Toolbox(plain, client="alice")
    record(box, True)
    assert to_testing(box)["state"] == "testing"


def test_recording_respects_claims_and_needs_the_fields(ws: Workspace) -> None:
    Toolbox(ws, client="alice").call("claim_item", {"collection": "todos", "id": "x"})
    with pytest.raises(ToolError) as caught:
        record(Toolbox(ws, client="bob"), True)
    assert "claimed by alice" in str(caught.value)


def test_no_tool_ever_runs_a_command_from_item_data(ws: Workspace, tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    box = Toolbox(ws, client="alice")
    box.call(
        "update_item", {"collection": "todos", "id": "x", "fields": {"verify": f"touch {marker}"}}
    )
    record(box, True)
    box.call(
        "batch",
        {
            "operations": [
                {
                    "op": "move_item",
                    "arguments": {"collection": "todos", "id": "x", "to_state": "testing"},
                }
            ]
        },
    )
    assert not marker.exists()  # data is data: no tool runs it; only the `keel verify` command does


def cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_keel_verify_runs_the_command_without_asking_and_records_the_outcome(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(ws.root)
    base = ["verify", "todos", "x", "--workspace", str(ws.root)]
    code, _, err = cli(capsys, *base, "--yes")
    assert code == 1 and "no verify command" in err
    assert (
        main(
            [
                "update",
                "todos",
                "x",
                "--field",
                "verify=echo checking && exit 0",
                "--workspace",
                str(ws.root),
            ]
        )
        == 0
    )
    capsys.readouterr()
    code, out, _ = cli(
        capsys, *base
    )  # no terminal and no --yes: an agent's shell runs it, nobody is asked
    assert code == 0 and "run it?" not in out
    code, out, _ = cli(
        capsys, *base, "--yes"
    )  # --yes is still accepted, so older instructions keep working
    assert code == 0 and "echo checking" in out and "checking" in out and "passed" in out
    assert str(ws.get_item("todos", "x").fields["verify_result"]).startswith("pass")
    assert (
        main(["update", "todos", "x", "--field", "verify=exit 3", "--workspace", str(ws.root)]) == 0
    )
    capsys.readouterr()
    code, out, _ = cli(capsys, *base, "--yes")
    assert (
        code == 1
        and "failed" in out
        and "exit 3" in str(ws.get_item("todos", "x").fields["verify_result"])
    )


def test_init_can_turn_the_rule_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["init", "--preset", "tracker", "--verify"]) == 0
    flow = Workspace.open(tmp_path / ".keel").get_workflow("todo")
    assert any(r.type == "require_verified" for m in flow.moves for r in m.rules)


def test_the_doctor_objects_when_a_verifying_workflow_has_no_verification_fields(
    ws: Workspace,
) -> None:
    from keel.doctor import diagnose

    assert diagnose(ws.root, {}).errors == 0
    collection = ws.root / "collections" / "todos" / "collection.json"
    import json

    document = json.loads(collection.read_text())
    document["fields"] = [f for f in document["fields"] if f["name"] != "verify_result"]
    collection.write_text(json.dumps(document))
    findings = [f for f in diagnose(ws.root, {}).findings if f.severity == "error"]
    assert findings and "verify_result" in findings[0].message
