"""Every secret the workspace refers to, and whether it can be found. Never the value.

A reference lives in an item's secret field or in a connector (`secret_ref`). This lists each distinct reference once,
with where it is used and whether it is available to this process: an environment variable is checked in this
process's environment, a keychain entry is only checked for (so asking never shows an access dialog). Missing ones come
first. An agent's tools run in their own process, so "found" here says what this process sees, not what the agent sees.
"""

from __future__ import annotations

from typing import Any

from keel import pai
from keel.connectors import load_connectors
from keel.errors import KeelError
from keel.secrets import SecretRef, keychain_has
from keel.store import Workspace


def _uses(workspace: Workspace) -> dict[tuple[str, str], list[str]]:
    uses: dict[tuple[str, str], list[str]] = {}
    for collection in workspace.list_collections(skip_invalid=True):
        for item in workspace.list_items(collection.id, skip_invalid=True):
            for field, value in item.fields.items():
                if isinstance(value, SecretRef):
                    uses.setdefault((value.scheme, value.name), []).append(
                        f"{collection.id}/{item.id}: {field}"
                    )
    try:
        connectors = load_connectors(workspace.root)["connectors"]
    except KeelError:
        connectors = {}
    for name, connector in connectors.items():
        reference = connector.get("secret_ref")
        if reference:
            ref = SecretRef.parse(str(reference))
            uses.setdefault((ref.scheme, ref.name), []).append(f"connector {name}")
    return uses


def secrets(workspace: Workspace) -> list[dict[str, Any]]:
    found = []
    for (scheme, name), used_by in _uses(workspace).items():
        available = bool(pai.environment().get(name)) if scheme == "env" else keychain_has(name)
        found.append(
            {"scheme": scheme, "name": name, "found": available, "used_by": sorted(used_by)}
        )
    return sorted(found, key=lambda s: (s["found"], s["scheme"], s["name"]))
