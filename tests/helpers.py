"""Shared test data. Fake values only."""

from __future__ import annotations

from keel.model import Collection, FieldDef, FieldValue, Item

ACCOUNTS = Collection(
    id="test-accounts",
    title="Test accounts",
    description="Accounts used by tests and demos.",
    fields=(
        FieldDef("email", "text", "Email", True),
        FieldDef("password", "secret", "Password"),
        FieldDef("data_center", "text"),
        FieldDef("visits", "number"),
        FieldDef("since", "date"),
        FieldDef("labels", "tags"),
        FieldDef("home", "url"),
    ),
)

LINKS = Collection(
    id="product-links",
    title="Product links",
    description="Links to the product's public pages.",
    view="links",
)


def make_item(
    item_id: str = "staging-admin",
    *,
    collection: str = "test-accounts",
    title: str = "Staging admin account",
    description: str = "Admin user of the staging workspace.",
    parent: str | None = None,
    fields: dict[str, FieldValue] | None = None,
    url: str | None = None,
    last_verified: str | None = None,
) -> Item:
    return Item(
        id=item_id,
        collection=collection,
        title=title,
        description=description,
        parent=parent,
        url=url,
        last_verified=last_verified,
        fields=fields if fields is not None else {"email": "qa@example.com"},
    )


class FakeOS:
    """Stands in for the operating system's keychain command: records what was asked, answers from a dict."""

    def __init__(self, entries: dict[str, str], platform: str = "darwin") -> None:
        self.entries = entries
        self.platform = platform
        self.asked: list[list[str]] = []

    def __call__(self, command: list[str]) -> str | None:
        self.asked.append(command)
        name = command[command.index("-a") + 1] if "-a" in command else command[-1]
        if name not in self.entries:
            return None
        return (
            self.entries[name] + "\n"
            if ("-w" in command or "lookup" in command)
            else "attributes\n"
        )
