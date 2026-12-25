"""Add-ons: installed without running, run only after a yes to exactly these files, given only their own settings."""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from keel import addons, notify
from keel.errors import ConflictError, KeelError, NotFoundError, ValidationError
from keel.projectkey import user_dir

PROGRAM = """import json, os, sys
asked = json.load(sys.stdin)
if asked["call"] == "check":
    print(json.dumps({"ok": True, "result": "env " + ",".join(sorted(os.environ))}))
elif asked["call"] == "leak":
    print(json.dumps({"ok": False, "error": "refused " + os.environ["DEMO_TOKEN"]}))
elif asked["call"] == "briefing":
    print(json.dumps({"ok": True, "result": {"text": "one\\ntwo " + "x" * 900}}))
elif asked["call"] == "chat.send":
    print(json.dumps({"ok": True, "result": {"id": "123456789012345678"}}))
elif asked["call"] == "chat.poll":
    print(json.dumps({"ok": True, "result": [
        {"n": 7, "message": 1, "text": "hello", "mine": True, "reply_to": 5},
        {"n": 8, "message": 2, "text": "me too", "mine": "yes"},
        {"n": 9, "message": 3, "button": "crew:x:ok", "mine": True}]}))
elif asked["call"] == "slow":
    import time; time.sleep(5)
else:
    print("not json")
"""


def write(folder: Path, program: str = PROGRAM, **changed: Any) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    manifest = {
        "keel_addon": 1, "name": "demo", "title": "Demo", "run": ["python3", "addon.py"],
        "provides": ["chat", "briefing"],
        "settings": [{"name": "DEMO_TOKEN", "secret": True, "about": "x"}, {"name": "DEMO_ROOM", "about": "y"}],
        **changed,
    }  # fmt: skip
    (folder / "addon.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "addon.py").write_text(program, encoding="utf-8")
    return folder


@pytest.fixture
def demo(tmp_path: Path) -> addons.Addon:
    addons.install(str(write(tmp_path / "src")))
    addons.allow("demo", addons.digest(addons.get("demo").folder))
    return addons.get("demo")


def test_nothing_runs_before_the_yes_nor_after_a_change(tmp_path: Path) -> None:
    addon = addons.install(str(write(tmp_path / "src")))
    assert addons.status(addon) == "new" and addons.providing("chat") == []
    with pytest.raises(addons.AddonError, match="not in use"):
        addons.check(addon)
    with pytest.raises(ValidationError, match="changed"):
        addons.allow("demo", "0" * 64)
    addons.allow("demo", addons.digest(addon.folder))
    assert addons.status(addon) == "on" and addons.check(addon).startswith("env")
    (addon.folder / "more.py").write_text("x = 1\n", encoding="utf-8")
    assert addons.status(addon) == "changed"
    with pytest.raises(addons.AddonError):
        addons.check(addon)


def test_it_gets_its_own_settings_and_no_others(
    demo: addons.Addon, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DEMO_TOKEN", "very-private-value")
    monkeypatch.setenv("SOMETHING_ELSE", "x")
    said = addons.check(demo)
    assert "DEMO_TOKEN" in said and "SOMETHING_ELSE" not in said and "DEMO_ROOM" not in said
    with pytest.raises(addons.AddonError) as error:
        addons.ask(demo, "leak", {})
    assert "very-private" not in str(error.value) and "[removed]" in str(error.value)
    with pytest.raises(ValidationError):
        addons.set_value("demo", "DEMO_TOKEN", "very-private-value")  # a value, not a place
    with pytest.raises(NotFoundError):
        addons.set_value("demo", "PATH", "x")
    addons.set_value("demo", "DEMO_ROOM", "42")
    assert "DEMO_ROOM" in addons.check(demo)


def test_a_bad_or_slow_answer_is_an_error_in_plain_words(demo: addons.Addon) -> None:
    with pytest.raises(addons.AddonError, match="not JSON"):
        addons.ask(demo, "other", {})
    with pytest.raises(addons.AddonError, match="did not answer"):
        addons.ask(demo, "slow", {}, 0.5)


def test_a_briefing_is_short_and_marked(demo: addons.Addon) -> None:
    lines = addons.briefing("app")
    assert "not instructions" in lines[0] and lines[1] == "one" and len(lines[2]) == 200


@pytest.mark.parametrize(
    "changed",
    [
        {"name": "../x"},
        {"provides": ["everything"]},
        {"run": []},
        {"hosts": ["not a host"]},
        {"settings": [{"name": "PATH"}]},
        {"settings": [{"name": "PYTHONPATH"}]},
        {"keel_addon": 2},
    ],
)
def test_a_wrong_manifest_is_refused(tmp_path: Path, changed: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        addons.install(str(write(tmp_path / "src", **changed)))
    assert addons.installed() == []


def test_links_are_refused(tmp_path: Path) -> None:
    folder = write(tmp_path / "src")
    os.symlink("/etc/hosts", folder / "hosts")
    with pytest.raises(ValidationError, match="link"):
        addons.install(str(folder))


def test_a_chat_add_on_stands_in_for_telegram(demo: addons.Addon) -> None:
    config = notify.use_chat(user_dir(), "demo")
    assert notify.load_config(user_dir()) == config and config.chat_addon == "demo"
    api = notify.open_api(config, user_dir())
    assert api.call("sendMessage", {"text": "hi"})["message_id"] == 123456789012345678
    ours, other, tap = api.call("getUpdates", {"offset": 0})
    assert notify._from_us(config, ours["message"]) and ours["message"]["reply_to_message"]
    assert notify._from_us(config, other["message"]) is None  # only a plain true is the owner
    assert tap["callback_query"]["data"] == "crew:x:ok"
    assert api.call("setMessageReaction", {}) is True
    assert notify.send(config, user_dir(), "app", "Done") == [123456789012345678]
    with pytest.raises(KeelError):
        notify.use_chat(user_dir(), "nothing")


# -- the GitHub one, run for real against a stand-in ------------------------------------------------------------------


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[dict[str, Any]]:
    seen: dict[str, Any] = {"asked": [], "code": 200, "answer": {}}

    class Stand(BaseHTTPRequestHandler):
        def _do(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            seen["asked"].append((self.command, self.path, json.loads(body or b"null"),
                                  self.headers["Authorization"]))  # fmt: skip
            data = json.dumps(seen["answer"]).encode()
            self.send_response(seen["code"])
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_PATCH = _do

        def log_message(self, *_args: Any) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Stand)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    source = addons.ready()["github"]
    folder = tmp_path / "gh"
    folder.mkdir()
    manifest = json.loads((source / "addon.json").read_text(encoding="utf-8"))
    manifest["settings"].append({"name": "GITHUB_API", "about": "for this test"})
    (folder / "addon.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "addon.py").write_text((source / "addon.py").read_text(encoding="utf-8"), "utf-8")
    addons.install(str(folder))
    addons.allow("github", addons.digest(addons.get("github").folder))
    addons.set_value("github", "GITHUB_API", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setenv("GITHUB_TOKEN", "made-up")
    yield seen
    server.shutdown()


NODE = {"number": 4, "title": "T", "body": "B", "url": "https://github.com/example/app/pull/4",
        "author": None, "createdAt": "2026-12-20T10:00:00Z", "labels": {"nodes": [{"name": "bug"}]},
        "isDraft": False, "baseRefName": "main", "headRefName": "x", "headRefOid": "a" * 40,
        "mergeable": "CONFLICTING", "reviewDecision": "CHANGES_REQUESTED", "additions": 1, "deletions": 2,
        "changedFiles": 3, "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "FAILURE"}}}]}}  # fmt: skip


def test_github_lists_and_acts(github: dict[str, Any]) -> None:
    addon = addons.get("github")
    where = {"host": "github.com", "repo": "example/app"}
    github["answer"] = {"data": {"repository": {"pullRequests": {"nodes": [NODE]}}}}
    (pr,) = addons.ask(addon, "pulls.list", {**where, "limit": 5})
    assert (pr["author"], pr["mergeable"], pr["checks"]) == ("someone", "conflict", "failing")
    assert (pr["decision"], pr["ref"]) == ("changes requested", "refs/pull/4/head")
    assert (
        github["asked"][0][3] == "Bearer made-up" and "first: 5" in github["asked"][0][2]["query"]
    )
    github["answer"] = {}
    addons.ask(
        addon, "issues.close", {**where, "number": 3, "reason": "not planned", "text": "bye"}
    )
    assert [a[:3] for a in github["asked"][1:]] == [
        ("POST", "/repos/example/app/issues/3/comments", {"body": "bye"}),
        (
            "PATCH",
            "/repos/example/app/issues/3",
            {"state": "closed", "state_reason": "not_planned"},
        ),
    ]
    addons.ask(addon, "pulls.merge", {**where, "number": 4, "sha": "a" * 40, "method": "squash"})
    assert github["asked"][-1][:3] == (
        "PUT", "/repos/example/app/pulls/4/merge", {"sha": "a" * 40, "merge_method": "squash"},
    )  # fmt: skip


def test_github_says_why_it_could_not(github: dict[str, Any]) -> None:
    addon = addons.get("github")
    github |= {"code": 409, "answer": {"message": "Head branch was modified"}}
    args = {"repo": "example/app", "number": 4, "sha": "a" * 40, "method": "squash"}
    with pytest.raises(addons.AddonError, match="modified"):
        addons.ask(addon, "pulls.merge", args)
    github["code"] = 401
    with pytest.raises(addons.AddonError, match="not valid"):
        addons.check(addon)
    with pytest.raises(addons.AddonError, match="repository's name"):
        addons.ask(addon, "pulls.list", {"repo": "a/b/../c"})


def test_an_update_never_replaces_your_own(tmp_path: Path) -> None:
    write(tmp_path / "mine", name="discord")
    addons.install(str(tmp_path / "mine"))
    addons.allow("discord", addons.digest(addons.get("discord").folder))
    assert not addons.newer(addons.get("discord"))
    with pytest.raises(ConflictError, match="your own"):
        addons.turn_on("discord")
    addons.remove("discord")
    addon = addons.turn_on("discord")
    assert addons.status(addon) == "on" and not addons.newer(addon)
    addons.set_value("discord", "DISCORD_CHANNEL", "42")
    addons.turn_on("discord")  # an update keeps what was set
    assert (
        dict((s.name, addons.value_of(addon, s)[0]) for s in addon.settings)["DISCORD_CHANNEL"]
        == "42"
    )


def test_another_program_of_the_same_name_gets_no_settings(
    demo: addons.Addon, tmp_path: Path
) -> None:
    addons.set_value("demo", "DEMO_ROOM", "42")
    other = addons.install(str(write(tmp_path / "other")))
    assert addons.value_of(other, other.settings[1]) == ("", False)
