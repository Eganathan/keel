"""The tool definitions: one JSON file per tool in `spec/mcp/`. Loading them needs nothing else from Keel, so
anything that describes the tools (the agent instructions, the guide) can use them without importing the tools."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from keel.spec import mcp_dir, validate


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    tier: str
    annotations: Mapping[str, bool]
    input_schema: Mapping[str, Any]


def load_specs() -> dict[str, ToolSpec]:
    specs: dict[str, ToolSpec] = {}
    for path in sorted(mcp_dir().glob("*.json")):
        document = json.loads(path.read_text(encoding="utf-8"))
        validate("tool", document)
        specs[document["name"]] = ToolSpec(
            document["name"],
            document["description"],
            document["tier"],
            document["annotations"],
            document["input_schema"],
        )
    return specs
