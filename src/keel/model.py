"""Typed views of the documents. The JSON Schemas stay the source of truth; these only carry the data."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from keel.secrets import MASK, SecretRef

FieldValue = str | int | float | list[str] | SecretRef
SCHEMA_VERSION = 1


@dataclass(frozen=True)
class FieldDef:
    name: str
    type: str
    label: str = ""
    required: bool = False


@dataclass(frozen=True)
class Collection:
    id: str
    title: str
    description: str
    view: str = "table"
    sensitive: bool = False
    fields: tuple[FieldDef, ...] = ()
    workflow: str | None = None

    @classmethod
    def from_document(cls, doc: Mapping[str, Any]) -> Collection:
        return cls(
            id=doc["id"],
            title=doc["title"],
            description=doc["description"],
            view=doc.get("view", "table"),
            sensitive=doc.get("sensitive", False),
            fields=tuple(
                FieldDef(f["name"], f["type"], f.get("label", ""), f.get("required", False))
                for f in doc.get("fields", [])
            ),
            workflow=doc.get("workflow"),
        )

    def describe_fields(self) -> str:
        """The fields this collection defines, as one line for an error message."""
        return ", ".join(f"{f.name} ({f.type})" for f in self.fields) or "none"

    def to_document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "view": self.view,
            "sensitive": self.sensitive,
        }
        if self.fields:
            doc["fields"] = [
                {
                    k: v
                    for k, v in {
                        "name": f.name,
                        "label": f.label,
                        "type": f.type,
                        "required": f.required,
                    }.items()
                    if v != ""
                }
                for f in self.fields
            ]
        if self.workflow is not None:
            doc["workflow"] = self.workflow
        return doc


def _field_to_document(value: FieldValue) -> Any:
    return value.to_document() if isinstance(value, SecretRef) else value


def _field_from_document(value: Any) -> FieldValue:
    if isinstance(value, dict):
        return SecretRef.parse(value["secret_ref"])
    return value  # type: ignore[no-any-return]


@dataclass(frozen=True)
class Item:
    id: str
    collection: str
    title: str
    description: str
    parent: str | None = None
    url: str | None = None
    path: str | None = None
    tags: tuple[str, ...] = ()
    last_verified: str | None = None
    fields: Mapping[str, FieldValue] = field(default_factory=dict)
    state: str | None = None
    state_since: str | None = None

    @classmethod
    def from_document(cls, doc: Mapping[str, Any]) -> Item:
        return cls(
            id=doc["id"],
            collection=doc["collection"],
            title=doc["title"],
            description=doc["description"],
            parent=doc.get("parent"),
            url=doc.get("url"),
            path=doc.get("path"),
            tags=tuple(doc.get("tags", [])),
            last_verified=doc.get("last_verified"),
            fields={k: _field_from_document(v) for k, v in doc.get("fields", {}).items()},
            state=doc.get("state"),
            state_since=doc.get("state_since"),
        )

    def to_document(self) -> dict[str, Any]:
        doc: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "id": self.id,
            "collection": self.collection,
            "title": self.title,
            "description": self.description,
        }
        if self.parent is not None:
            doc["parent"] = self.parent
        for key in ("url", "path", "last_verified"):
            value = getattr(self, key)
            if value is not None:
                doc[key] = value
        if self.state is not None:
            doc["state"] = self.state
        if self.state_since is not None:
            doc["state_since"] = self.state_since
        if self.tags:
            doc["tags"] = list(self.tags)
        if self.fields:
            doc["fields"] = {k: _field_to_document(v) for k, v in self.fields.items()}
        return doc

    def masked_fields(self) -> dict[str, Any]:
        """The fields as they may be shown: every secret reference is replaced by MASK."""
        return {k: MASK if isinstance(v, SecretRef) else v for k, v in self.fields.items()}
