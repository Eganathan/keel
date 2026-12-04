"""Quick links: groups and links kept as items, pinned in an order, shown in the sidebar and the agent's briefing."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from tests.helpers import make_item

from keel import quicklinks
from keel.briefing import briefing
from keel.briefing_text import render
from keel.doctor import diagnose
from keel.errors import ValidationError
from keel.store import Workspace


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    workspace = Workspace.init(tmp_path / ".keel", "Links")
    quicklinks.install_quick_links(workspace)
    return workspace


def add(
    ws: Workspace,
    item_id: str,
    title: str,
    *,
    url: str | None = None,
    parent: str | None = None,
    pin: int | None = None,
    description: str = "d",
) -> None:
    item = make_item(
        item_id,
        collection="links",
        title=title,
        description=description,
        fields={},
        parent=parent,
        url=url,
    )
    ws.add_item(replace(item, fields={"pin": pin} if pin is not None else {}))


@pytest.fixture
def filled(ws: Workspace) -> Workspace:
    add(ws, "stores", "Stores", pin=2, description="Where the apps are listed")
    add(
        ws,
        "app-store",
        "App Store",
        url="https://apps.example.com/app",
        parent="stores",
        description="iOS listing",
    )
    add(
        ws,
        "play-store",
        "Play Store",
        url="https://play.example.com/app",
        parent="stores",
        description="Android listing",
    )
    add(ws, "tools", "Tools", pin=1)
    add(
        ws,
        "build",
        "Build tool",
        url="https://build.example.com",
        parent="tools",
        description="CI dashboard",
    )
    add(
        ws,
        "ssokit",
        "SSOKIT",
        url="https://sso.example.com/docs",
        pin=3,
        description="Single sign-on SDK docs",
    )
    add(ws, "unpinned", "Unpinned", url="https://u.example.com")
    return ws


def test_installing_is_idempotent_and_adds_the_pin_field_to_an_older_collection(
    ws: Workspace,
) -> None:
    quicklinks.install_quick_links(ws)
    assert [c.id for c in ws.list_collections()] == ["links"]
    assert [f.name for f in ws.get_collection("links").fields] == ["pin"]
    assert quicklinks.has_quick_links(ws) and not quicklinks.has_quick_links(
        Workspace.init(ws.root.parent / "other" / ".keel", "O")
    )


def test_pinned_entries_come_in_pin_order_with_their_links(filled: Workspace) -> None:
    pinned = quicklinks.pinned(filled)
    assert [p["id"] for p in pinned] == ["tools", "stores", "ssokit"]
    stores = pinned[1]
    assert [c["title"] for c in stores["children"]] == ["App Store", "Play Store"]
    assert stores["children"][0] == {
        "id": "app-store",
        "title": "App Store",
        "description": "iOS listing",
        "url": "https://apps.example.com/app",
    }
    assert pinned[2]["url"] == "https://sso.example.com/docs" and pinned[2]["children"] == []


def test_only_web_addresses_can_be_followed(filled: Workspace) -> None:
    item = filled.get_item("links", "ssokit")
    with pytest.raises(
        ValidationError
    ):  # the store already refuses an address that is not http or https
        filled.update_item(replace(item, url="javascript:alert(1)"))
    assert quicklinks.safe_url("https://ok.example.com") and not quicklinks.safe_url("ftp://x")
    assert not quicklinks.safe_url("javascript:alert(1)") and not quicklinks.safe_url(None)


def test_the_order_is_set_by_a_list_of_ids_and_the_rest_are_unpinned(filled: Workspace) -> None:
    quicklinks.set_pinned(filled, ["ssokit", "tools"])
    assert [p["id"] for p in quicklinks.pinned(filled)] == ["ssokit", "tools"]
    assert filled.get_item("links", "stores").fields.get("pin") is None
    assert (
        filled.get_item("links", "ssokit").fields["pin"] == 1
        and filled.get_item("links", "tools").fields["pin"] == 2
    )
    with pytest.raises(ValidationError, match="top-level"):
        quicklinks.set_pinned(
            filled, ["app-store"]
        )  # a link inside a group is not pinned on its own
    with pytest.raises(ValidationError, match="no such"):
        quicklinks.set_pinned(filled, ["nope"])
    assert [p["id"] for p in quicklinks.pinned(filled)] == [
        "ssokit",
        "tools",
    ]  # a refused call changed nothing


def test_the_briefing_tells_the_agent_where_things_are_and_it_is_the_first_to_go_under_a_budget(
    filled: Workspace,
) -> None:
    data = briefing(filled, None)
    lines = quicklinks.briefing_lines(filled)
    assert lines[0] == "Tools: Build tool"
    assert "Stores: App Store, Play Store" in lines
    assert "SSOKIT (Single sign-on SDK docs)" in lines
    text = "\n".join(render(data))
    assert "Where things are (pinned)" in text and "Stores: App Store, Play Store" in text
    assert (
        "https://" not in text
    )  # titles and descriptions, never addresses: the agent asks for those
    tight = "\n".join(render(data, budget=20))
    assert "Where things are" not in tight


def test_a_link_that_looks_like_a_key_is_flagged_without_repeating_it(ws: Workspace) -> None:
    key = "fakehook" + "k" * 20  # built in parts for the secret scan
    add(ws, "hook", "Team webhook", url=f"https://cliq.example.com/api/v2/message?zapikey={key}")
    messages = [f.message for f in diagnose(ws.root).findings if f.code == "secret"]
    assert messages and "links/hook" in messages[0] and "url" in messages[0]
    assert key not in " ".join(messages) and "zapikey" not in " ".join(messages)
