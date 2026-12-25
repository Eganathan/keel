"""The Library's API: browse a catalogue, read a page before keeping it, give it to roles; and platforms."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.ui.test_crew_page import git_identity, live, root, started, ws_of  # noqa: F401
from tests.ui.test_server import Client

from keel import catalogue, crew, skills

LIST = """# A site
## Skills
- [Making a Change](https://example.com/skills/making-a-change/index.md): One change, start to end.
- [Elsewhere](https://other.example/skills/x/skill.md): not this site
## Specs
- [Web App](/specs/web-app-spec/index.md)
## Trove
- [A talk](https://example.com/trove/a-talk/index.md): worth reading
"""


@pytest.fixture(autouse=True)
def web(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    asked: list[str] = []

    def fetch(url: str) -> str:
        asked.append(url)
        return LIST if url.endswith("llms.txt") else "# Page\n\n<script>x</script> Words.\n"

    monkeypatch.setattr(skills, "fetch", fetch)
    monkeypatch.setattr(catalogue, "_read", {})
    return asked


def test_a_list_gives_only_its_own_sites_pages() -> None:
    found = catalogue.parse(LIST, "https://example.com/llms.txt")
    assert [(e.name, e.kind) for e in found] == [
        ("making-a-change", "skill"),
        ("web-app-spec", "spec"),
        ("a-talk", "resource"),
    ]


def test_browse_read_keep_and_give(live: Client, root: Path, web: list[str]) -> None:  # noqa: F811
    assert live.get("/api/crew/skills")[0] == 200 and web == []  # nothing is read unasked
    crew.save_setting(ws_of(root).root, "catalogues", ["https://example.com/llms.txt"])
    entry = live.get("/api/crew/browse")[1]["entries"][0]
    assert entry["name"] == "making-a-change" and not entry["kept"]
    page = live.get(f"/api/crew/page?url={entry['url']}")[1]
    assert "Words" in page["html"] and "<script>" not in page["html"]
    assert live.get("/api/crew/page?url=https://example.com/other.md")[0] == 400
    assert live.post("/api/crew/library", {"act": "add", "url": entry["url"]})[0] == 200
    assert live.get("/api/crew/browse")[1]["entries"][0]["kept"]
    give = {"act": "give", "name": "making-a-change", "roles": ["qa", "worker"]}
    assert live.post("/api/crew/library", give)[0] == 200
    assert live.get("/api/crew/skills")[1]["skills"][0]["roles"] == ["Worker", "QA"]
    assert live.post("/api/crew/library", {**give, "roles": []})[0] == 200
    assert crew.load_config(ws_of(root).root).skills == {}
    assert live.post("/api/crew/library", {**give, "roles": ["nobody"]})[0] == 400


def test_one_written_here_is_given_and_keeps_its_role_when_renamed(
    live: Client,  # noqa: F811
    root: Path,  # noqa: F811
) -> None:
    post = live.post
    assert post("/api/crew/library", {"act": "save", "name": "tone", "text": "Be kind."})[0] == 200
    give = {"act": "give", "name": "tone", "roles": ["worker"]}
    assert post("/api/crew/library", give)[0] == 200
    text = crew.skill_texts(ws_of(root).root, crew.load_config(ws_of(root).root).skills["worker"])
    assert "Be kind." in "".join(text)
    edit = {"act": "edit", "name": "tone", "to": "voice", "text": "Be kind."}
    assert post("/api/crew/library", edit)[0] == 200
    entry = live.get("/api/crew/skills")[1]["skills"][0]
    assert (entry["name"], entry["roles"], entry["url"]) == ("voice", ["Worker"], "")


def test_a_catalogue_is_added_only_when_it_lists_something(live: Client) -> None:  # noqa: F811
    add = {"act": "add", "url": "https://example.com/llms.txt"}
    assert live.post("/api/crew/catalogue", add)[0] == 200
    assert add["url"] in live.get("/api/crew/browse")[1]["catalogues"]
    assert live.post("/api/crew/catalogue", {**add, "url": "https://example.com/x"})[0] == 400
    assert live.post("/api/crew/catalogue", {**add, "act": "remove"})[0] == 200


def test_platforms_choose_allow_and_fetch(live: Client, root: Path) -> None:  # noqa: F811
    folder = root / "app"
    (folder / "gradlew").write_text("", encoding="utf-8")
    (folder / "build.gradle").write_text("id 'com.android.application'", encoding="utf-8")
    seen = live.get("/api/crew/platforms")[1]
    row = next(p for p in seen["projects"] if p["project"] == "app")
    assert row["found"] == "android" and row["held"] and "android-app-spec" in seen["missing"]
    assert live.post("/api/crew/platform", {"project": "app", "allow": "rm -rf /"})[0] == 409
    assert live.post("/api/crew/platform", {"project": "app", "allow": row["check"]})[0] == 200
    assert live.post("/api/crew/platform", {"project": "app", "platform": "web"})[0] == 200
    row = live.get("/api/crew/platforms")[1]["projects"][0]
    assert row["chosen"] == "web" and not row["held"]
    assert live.post("/api/crew/standard", {})[1]["failed"] == []
    assert live.get("/api/crew/platforms")[1]["missing"] == []
