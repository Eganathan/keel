from __future__ import annotations

import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from keel import feedback
from keel.cli import main
from keel.errors import ValidationError
from keel.presets import install_tracker
from keel.store import Workspace
from keel.tools import Toolbox, ToolError


class FakeGh:
    """A stand-in for the `gh` client: records what it was asked, answers from a table."""

    def __init__(
        self, *, signed_in: bool = True, issues: list[dict[str, object]] | None = None
    ) -> None:
        self.signed_in = signed_in
        self.issues = issues or []
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(
        self, command: Sequence[str], stdin: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(command), stdin))
        if command[:3] == ["gh", "auth", "status"]:
            return subprocess.CompletedProcess(command, 0 if self.signed_in else 1, "", "")
        if command[:3] == ["gh", "search", "issues"]:
            return subprocess.CompletedProcess(command, 0, json.dumps(self.issues), "")
        if command[:3] in (["gh", "issue", "create"], ["gh", "issue", "comment"]):
            return subprocess.CompletedProcess(command, 0, "https://github.com/o/r/issues/99\n", "")
        raise AssertionError(command)

    def verbs(self) -> list[str]:
        return [" ".join(c[:3]) for c, _ in self.calls]


@pytest.fixture
def ws(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Workspace:
    monkeypatch.delenv("KEEL_FEEDBACK_REPO", raising=False)
    workspace = Workspace.init(tmp_path / "Acme Platform" / ".keel", "Acme Platform")
    install_tracker(workspace)
    return workspace


def fake_token() -> str:
    return "gh" + "p_" + "a1" * 20  # built at run time so the secret scan has nothing to find


def test_text_with_a_secret_an_email_a_path_or_the_workspace_name_is_refused() -> None:
    assert feedback.problems("Doctor warns twice", "Steps: run keel doctor.") == []
    for bad in (
        f"token {fake_token()}",
        "mail me at someone@example.com",
        "it was in /Users/someone/work/app",
        "from the Acme Platform workspace",
    ):
        found = feedback.problems("A title", bad, workspace_name="Acme Platform")
        assert found, bad
        assert all(
            bad not in reason and "someone" not in reason for reason in found
        )  # never echoes it
    assert (
        feedback.problems("", "x")
        and feedback.problems("t", " ")
        and feedback.problems("t" * 200, "b")
    )


def test_the_repository_is_validated_and_can_be_configured(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert feedback.repository(None) == feedback.DEFAULT_REPO
    assert feedback.repository("acme/keel-fork") == "acme/keel-fork"
    monkeypatch.setenv("KEEL_FEEDBACK_REPO", "env/override")
    assert feedback.repository("acme/keel-fork") == "env/override"
    monkeypatch.setenv("KEEL_FEEDBACK_REPO", "not a repo")
    with pytest.raises(Exception, match="owner/name"):
        feedback.repository(None)
    monkeypatch.delenv("KEEL_FEEDBACK_REPO")
    ws.set_feedback_repo("acme/keel-fork")
    assert Workspace.open(ws.root).feedback_repo == "acme/keel-fork"


def test_search_returns_matches_and_none_without_gh() -> None:
    gh = FakeGh(
        issues=[{"number": 3, "title": "Doctor warns twice", "state": "CLOSED", "url": "u"}]
    )
    found = feedback.search("o/r", "doctor warns", gh)
    assert found == [feedback.Match(3, "Doctor warns twice", "CLOSED", "u")]
    assert feedback.search("o/r", "x", FakeGh(signed_in=False)) is None
    assert "--" in gh.calls[-1][0]  # the text can never be read as a flag


def test_the_agent_tool_drafts_and_checks_entirely_offline(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_network(*_: object, **__: object) -> None:
        raise AssertionError("the draft tool must not run gh")

    monkeypatch.setattr(feedback, "_run", no_network)
    box = Toolbox(ws, client="mcp")
    result = box.call(
        "draft_feedback",
        {"title": "Doctor warns twice", "body": "Run keel doctor twice.", "label": "bug"},
    )
    assert result["problems"] == [] and result["command"].startswith("keel feedback add --title")
    assert "--label bug" in result["command"] and result["repo"] == feedback.DEFAULT_REPO
    refused = box.call("draft_feedback", {"title": "T", "body": f"key {fake_token()}"})
    assert refused["problems"] and refused["command"] is None and fake_token() not in str(refused)
    with pytest.raises(ToolError):
        box.call("draft_feedback", {"title": "", "body": "x"})
    assert "draft_feedback" in {t.name for t in Toolbox(ws, read_only=True).tools()}


@pytest.fixture
def gh(monkeypatch: pytest.MonkeyPatch) -> FakeGh:
    fake = FakeGh()
    monkeypatch.setattr(feedback, "_run", fake)
    return fake


def where(ws: Workspace) -> list[str]:
    return ["--workspace", str(ws.root)]


def test_add_is_a_dry_run_until_submit(
    ws: Workspace, gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        main(
            [
                "feedback",
                "add",
                *where(ws),
                "--title",
                "Board is slow",
                "--body",
                "It lags with 200 items.",
            ]
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "Would send" in out and "Nothing was sent" in out and "It lags with 200 items." in out
    assert not any(v.startswith("gh issue") for v in gh.verbs())


def test_add_stops_on_similar_issues_unless_forced_or_commented(
    ws: Workspace, gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    gh.issues = [{"number": 7, "title": "Board is slow", "state": "OPEN", "url": "https://x/7"}]
    args = [
        "feedback",
        "add",
        *where(ws),
        "--title",
        "Board is slow",
        "--body",
        "More detail.",
        "--submit",
    ]
    assert main(args) == 2
    assert "#7" in capsys.readouterr().out and not any(v.startswith("gh issue") for v in gh.verbs())
    assert main([*args, "--comment", "7"]) == 0
    assert "gh issue comment" in gh.verbs()
    assert main([*args, "--force"]) == 0
    assert "gh issue create" in gh.verbs()
    assert "https://github.com/o/r/issues/99" in capsys.readouterr().out
    assert '"feedback_filed"' in (ws.root / "local" / "audit.jsonl").read_text()


def test_add_refuses_unsafe_text_before_anything_is_sent(
    ws: Workspace, gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    code = main(
        ["feedback", "add", *where(ws), "--title", "t", "--body", f"key {fake_token()}", "--submit"]
    )
    assert code == 1 and "public repository" in capsys.readouterr().out
    assert gh.calls == []  # not even a search


def test_without_gh_a_draft_and_a_prefilled_link_are_produced(
    ws: Workspace, gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    gh.signed_in = False
    code = main(
        [
            "feedback",
            "add",
            *where(ws),
            "--title",
            "Board is slow",
            "--body",
            "It lags.",
            "--submit",
            "--label",
            "bug",
        ]
    )
    out = capsys.readouterr().out
    assert (
        code == 0 and "https://github.com/" in out and "issues/new?title=Board%20is%20slow" in out
    )
    drafts = list((ws.root / "local" / "feedback").glob("*.md"))
    assert len(drafts) == 1 and "It lags." in drafts[0].read_text()
    assert "labels=bug" in out


def test_search_and_repo_commands(
    ws: Workspace, gh: FakeGh, capsys: pytest.CaptureFixture[str]
) -> None:
    gh.issues = [{"number": 3, "title": "Doctor warns twice", "state": "CLOSED", "url": "u"}]
    assert main(["feedback", "search", *where(ws), "doctor", "warns"]) == 0
    assert "#3  [CLOSED]  Doctor warns twice" in capsys.readouterr().out
    gh.signed_in = False
    assert main(["feedback", "search", *where(ws), "x"]) == 1
    capsys.readouterr()
    assert main(["feedback", "repo", *where(ws), "acme/keel-fork"]) == 0
    assert "acme/keel-fork" in capsys.readouterr().out
    assert main(["feedback", "repo", *where(ws), "default"]) == 0
    assert feedback.DEFAULT_REPO in capsys.readouterr().out


# -- the labels offered must exist on GitHub, and a refusal must say why ----------------------------------------------------


def _done(code: int, out: str = "", err: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], code, out, err)


def test_the_labels_offered_are_mapped_to_the_ones_the_repository_has() -> None:
    seen: list[list[str]] = []

    def run(command: Sequence[str], body: str | None) -> subprocess.CompletedProcess[str]:
        seen.append(list(command))
        return _done(0, "https://github.com/x/y/issues/1\n")

    feedback.create("x/y", "T", "B", "idea", run)
    feedback.create("x/y", "T", "B", "docs", run)
    feedback.create("x/y", "T", "B", "bug", run)
    assert [c[c.index("--label") + 1] for c in seen] == ["enhancement", "documentation", "bug"]
    assert "labels=enhancement" in feedback.prefilled_link("x/y", "T", "B", "idea")


def test_a_label_the_repository_lacks_does_not_lose_the_report() -> None:
    attempts: list[list[str]] = []

    def run(command: Sequence[str], body: str | None) -> subprocess.CompletedProcess[str]:
        attempts.append(list(command))
        if "--label" in command:
            return _done(1, "", "could not add label: 'enhancement' not found")
        return _done(0, "https://github.com/x/y/issues/2\n")

    assert feedback.create("x/y", "T", "B", "idea", run).endswith("/issues/2")
    assert len(attempts) == 2 and "--label" not in attempts[1]


def test_a_refusal_says_what_github_said_not_only_to_check_the_sign_in() -> None:
    def run(command: Sequence[str], body: str | None) -> subprocess.CompletedProcess[str]:
        return _done(1, "", "HTTP 403: Resource not accessible by personal access token")

    with pytest.raises(ValidationError) as caught:
        feedback.create("x/y", "T", "B", None, run)
    assert "403" in str(caught.value) and "gh auth status" in str(caught.value)
