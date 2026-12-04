"""The Modes page's API: list, fork, edit, and decide an agent's proposals."""

from __future__ import annotations

from pathlib import Path

from tests.ui.test_server import Client, live, project  # noqa: F401 - the fixtures


def test_the_modes_page_lists_forks_and_decides_proposals(live: Client, project: Path) -> None:  # noqa: F811
    status, data = live.get("/api/modes")
    assert status == 200 and {"plan", "review", "audit"} <= {m["id"] for m in data["modes"]}
    assert all(m["source"] == "builtin" for m in data["modes"])
    assert live.post("/api/modes/fork", {"id": "review"})[0] == 200
    assert live.post("/api/modes/fork", {"id": "review"})[0] == 409  # your file is never replaced
    status, one = live.get("/api/modes/one?id=review")
    assert one["source"] == "forked" and one["editable"] and one["diff"] == ""
    text = one["text"].replace("Review", "My review", 1)
    assert live.post("/api/modes/save", {"id": "review", "text": text})[0] == 200
    assert live.post("/api/modes/save", {"id": "review", "text": "nonsense"})[0] == 400
    assert live.get("/api/modes/one?id=plan")[1]["editable"] is False
    # an agent proposes through the tool; only the page's own approve call makes it active
    status, result = live.post(
        "/api/call",
        {
            "tool": "draft_mode",
            "arguments": {"id": "triage", "title": "Triage", "description": "d", "body": "1. Go."},
        },
    )
    assert status == 200 and result["result"]["status"] == "pending approval"
    drafts = live.get("/api/modes")[1]["drafts"]
    assert [d["id"] for d in drafts] == ["triage"]
    assert not (project / ".keel" / "modes" / "triage.md").exists()
    edited = live.get("/api/modes/one?id=triage&draft=1")[1]["text"] + "\nExtra step.\n"
    assert live.post("/api/modes/approve", {"id": "triage", "text": edited})[0] == 200
    assert "Extra step" in (project / ".keel" / "modes" / "triage.md").read_text(encoding="utf-8")
    assert live.get("/api/modes")[1]["drafts"] == []
    live.post(
        "/api/call",
        {
            "tool": "draft_mode",
            "arguments": {"id": "no", "title": "No", "description": "d", "body": "x"},
        },
    )
    assert live.post("/api/modes/reject", {"id": "no"})[0] == 200
    assert live.post("/api/modes/reject", {"id": "no"})[0] == 404


def test_the_modes_sync_previews_before_it_writes(live: Client, project: Path) -> None:  # noqa: F811
    status, preview = live.post("/api/modes/sync", {})
    assert status == 200 and preview["written"] is False
    assert not (project / ".claude" / "commands").exists()
    assert live.post("/api/modes/sync", {"write": True})[1]["written"] is True
    assert (project / ".claude" / "commands" / "plan.md").is_file()
