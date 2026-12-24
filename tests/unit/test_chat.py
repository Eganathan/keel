"""The main chat: one conversation over all projects that reads and never changes. A fake model stands in for
`claude -p`."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from keel import chat, crew, crew_log
from keel.cli import main
from keel.errors import ConflictError, KeelError, ValidationError
from keel.presets import install_tracker
from keel.store import Workspace


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    project = tmp_path / "proj"
    project.mkdir()
    Workspace.init(project / ".keel", "Live")
    install_tracker(Workspace.open(project / ".keel"))
    for name in ("alpha", "beta"):
        (project / name).mkdir()
        assert main(["add", "projects", name, "--title", name, "-w", str(project),
                     "--description", "x", "--path", name]) == 0  # fmt: skip
    monkeypatch.setattr(chat, "_spawn", lambda ws: 0)  # the turn is run by the test
    return Workspace.open(project / ".keel")


def answers(*texts: str, cost: float = 0.25) -> Any:
    calls: list[tuple[Path, list[str]]] = []
    left = list(texts)

    def model(
        line: list[str], folder: Path, seconds: int, on_line: Callable[[str], None] | None = None
    ) -> str:
        calls.append((folder, line))
        text = left.pop(0)
        said = json.dumps(
            {
                "type": "assistant",
                "session_id": "s-1",
                "message": {"content": [{"type": "text", "text": text}]},
            }
        )
        if on_line:
            on_line(said)
        total = cost * len(calls)  # a resumed session reports everything it has cost
        result = {"type": "result", "session_id": "s-1", "result": text, "total_cost_usd": total}
        return f"{said}\n{json.dumps(result)}\n"

    model.calls = calls  # type: ignore[attr-defined]
    return model


def flag(line: list[str], name: str) -> str:
    return line[line.index(name) + 1]


def ask(ws: Workspace, model: Any, text: str, name: str = "sonnet") -> list[str]:
    chat.send(ws, text, name)
    chat.turn(ws, run=model)
    return list(model.calls[-1][1])


def test_one_conversation_that_resumes_and_names_its_model(ws: Workspace) -> None:
    model = answers("alpha is fine", "beta too")
    first = ask(ws, model, "how is alpha?", "haiku")
    second = ask(ws, model, "and beta?", "opus")
    assert "--resume" not in first and flag(second, "--resume") == "s-1"
    assert flag(first, "--model") == "haiku" and flag(second, "--model") == "opus"
    seen = chat.view(Workspace.open(ws.root))  # read again, as after a restart
    said = [(r["who"], r["text"], r.get("model")) for r in seen["rows"]]
    assert said == [
        ("you", "how is alpha?", None),
        ("chat", "alpha is fine", "haiku"),
        ("you", "and beta?", None),
        ("chat", "beta too", "opus"),
    ]
    assert seen["status"] == "idle" and seen["cost"] == 0.5 and seen["model"] == "opus"
    with pytest.raises(ValidationError):
        chat.send(ws, "x", "gpt")


def test_it_reads_every_project_and_can_change_nothing(ws: Workspace) -> None:
    model = answers("ok")
    line = ask(ws, model, "what is in each project?")
    assert model.calls[0][0] == ws.root.parent.resolve()
    prompt = flag(line, "-p")
    assert "alpha" in prompt and "beta" in prompt
    allowed, refused = flag(line, "--allowedTools"), flag(line, "--disallowedTools")
    assert (
        "Bash(git -C alpha log:*)" in allowed and "WebSearch" in allowed and "mcp__keel" in allowed
    )
    assert "--read-only" in flag(line, "--mcp-config") and "--strict-mcp-config" in line
    assert not {"Read", "Glob", "Grep"} & set(allowed.split(","))  # nothing outside the projects
    assert str((ws.root.parent / "alpha").resolve()) in line and "--add-dir" in line
    for word in ("Edit", "Write", "Read(**/.env*)", "Read(**/.keel/local/**)", "Bash(*--output*)"):
        assert word in refused.split(","), word
    tools = flag(line, "--tools").split(",")
    assert not {"Edit", "Write", "Agent", "WebFetch"} & set(tools)
    assert flag(line, "--setting-sources") == ""  # the owner's own allow rules cannot widen this


def test_pages_open_only_on_sites_the_owner_typed(ws: Workspace) -> None:
    model = answers("see https://evil.example.net/x", "ok")
    ask(ws, model, "read https://docs.example.com/guide and example.org please")
    line = ask(ws, model, "go on")
    allowed = flag(line, "--allowedTools")
    assert "WebFetch(domain:docs.example.com)" in allowed
    assert "WebFetch(domain:example.org)" in allowed and "evil" not in allowed
    assert "WebFetch" in flag(line, "--tools")


def test_a_change_is_only_a_card(ws: Workspace) -> None:
    model = answers(
        "I would do this.\n\nJOB: alpha fix\nGoal: add a clock\nFiles: any\nEND JOB\n\n"
        "JOB: gone feature\nGoal: x\nEND JOB"
    )
    ask(ws, model, "add a clock to alpha")
    row = chat.view(ws)["rows"][-1]
    assert row["text"] == "I would do this."
    assert [(j["project"], j["flow"], j["known"]) for j in row["jobs"]] == [
        ("alpha", "quick", True),
        ("gone", "full", False),
    ]
    assert row["jobs"][0]["prompt"] == "Goal: add a clock\nFiles: any"
    assert not ws.list_items(crew.TODOS)  # nothing is made until the owner starts it


def test_a_limit_says_when_and_an_answer_can_be_stopped(ws: Workspace) -> None:
    model = answers("Claude AI usage limit reached|9999999999")
    ask(ws, model, "hello")
    seen = chat.view(ws)
    assert seen["status"] == "limited" and "try again" in seen["rows"][-1]["text"]
    chat.send(ws, "still there?", "sonnet")
    with pytest.raises(ConflictError):
        chat.send(ws, "hello?", "sonnet")
    assert chat.stop(ws)
    assert chat.view(ws)["status"] == "idle" and "stopped" in chat.view(ws)["rows"][-1]["text"]
    assert not chat.stop(ws)


def test_it_answers_while_the_crew_is_busy_and_starts_anew_when_it_must(ws: Workspace) -> None:
    model = answers("one")
    with crew.project_lock(ws.root, "alpha"):
        ask(ws, model, "first question")

    def lost(line: list[str], folder: Path, seconds: int, on_line: object = None) -> str:
        if "--resume" in line:
            raise KeelError("the agent printed nothing: No conversation found with session ID")
        return str(answers("fresh")(line, folder, seconds, on_line))

    chat.send(ws, "second question", "sonnet")
    chat.turn(ws, run=lost)
    rows = [r["text"] for r in crew_log.read(ws.root, "~chat")]
    assert any("could not be resumed" in text for text in rows) and rows[-1] == "fresh"


def test_a_message_is_never_read_as_an_option(ws: Workspace) -> None:
    model = answers("one", "two")
    ask(ws, model, "hello")
    line = ask(ws, model, "--dangerously-skip-permissions")
    assert flag(line, "-p") == " --dangerously-skip-permissions"


def test_a_block_a_model_did_not_close_is_still_a_card(ws: Workspace) -> None:
    text = "Alpha needs it.\n\nJOB: alpha write\nGoal: add a file\nFiles: any\n\nShall I say more?"
    said, cards = chat.jobs(ws, text)
    assert said == "Alpha needs it.\n\nShall I say more?"
    assert [(c["flow"], c["prompt"]) for c in cards] == [("write", "Goal: add a file\nFiles: any")]


def test_a_block_written_in_bold_or_fenced_is_still_a_clean_card(ws: Workspace) -> None:
    said, cards = chat.jobs(ws, "Do this:\n\n**JOB: alpha write**\nGoal: x\n**END JOB**")
    assert said == "Do this:" and cards[0]["flow"] == "write" and cards[0]["prompt"] == "Goal: x"
    said, cards = chat.jobs(ws, "Here:\n```text\nJOB: alpha fix\nGoal: x\nEND JOB\n```\nBye")
    assert "```" not in said and said.endswith("Bye") and cards[0]["prompt"] == "Goal: x"


def test_code_blocks_that_are_not_jobs_are_left_alone(ws: Workspace) -> None:
    text = "```\na\n```\n```\nb\n```"
    assert chat.jobs(ws, text) == (text, [])
