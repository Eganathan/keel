"""Workflows: states, allowed moves, and the rules a move must satisfy. Pure data and checks; no file access."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from keel.errors import ValidationError
from keel.model import SCHEMA_VERSION

ANY = "*"


@dataclass(frozen=True)
class State:
    id: str
    title: str
    initial: bool = False
    final: bool = False


@dataclass(frozen=True)
class Rule:
    type: str  # "require_field", "require_related" or "require_verified"
    field: str = ""  # not used by require_verified
    collection: str | None = None
    message: str = ""

    def describe(self) -> str:
        if self.message:
            return self.message
        if self.type == "require_field":
            return f"field {self.field} must be set"
        if self.type == "require_verified":
            return (
                "a passing verification at the current commit is needed first: run `keel verify`, or "
                "record the result with record_verification"
            )
        return f"an item in {self.collection} must have {self.field} pointing at this item"


@dataclass(frozen=True)
class Move:
    from_state: str
    to: str
    rules: tuple[Rule, ...] = ()


@dataclass(frozen=True)
class Workflow:
    id: str
    title: str
    description: str
    states: tuple[State, ...]
    moves: tuple[Move, ...] = ()

    @classmethod
    def from_document(cls, doc: Mapping[str, Any]) -> Workflow:
        return cls(
            id=doc["id"],
            title=doc["title"],
            description=doc["description"],
            states=tuple(
                State(s["id"], s["title"], s.get("initial", False), s.get("final", False))
                for s in doc["states"]
            ),
            moves=tuple(
                Move(
                    m["from"],
                    m["to"],
                    tuple(
                        Rule(
                            r["type"], r.get("field", ""), r.get("collection"), r.get("message", "")
                        )
                        for r in m.get("rules", [])
                    ),
                )
                for m in doc.get("moves", [])
            ),
        )

    def to_document(self) -> dict[str, Any]:
        def rule_doc(rule: Rule) -> dict[str, Any]:
            doc: dict[str, Any] = {"type": rule.type}
            if rule.field:
                doc["field"] = rule.field
            if rule.collection:
                doc["collection"] = rule.collection
            if rule.message:
                doc["message"] = rule.message
            return doc

        doc: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "states": [
                {
                    k: v
                    for k, v in {
                        "id": s.id,
                        "title": s.title,
                        "initial": s.initial,
                        "final": s.final,
                    }.items()
                    if v is not False
                }
                for s in self.states
            ],
        }
        if self.moves:
            doc["moves"] = [
                {
                    "from": m.from_state,
                    "to": m.to,
                    **({"rules": [rule_doc(r) for r in m.rules]} if m.rules else {}),
                }
                for m in self.moves
            ]
        return doc

    @property
    def initial(self) -> State:
        return next(s for s in self.states if s.initial)

    def next_states(self, from_state: str) -> list[str]:
        """The states an item in `from_state` can move to, in the order the workflow lists them."""
        found: list[str] = []
        for move in self.moves:
            if (
                move.from_state in (from_state, ANY)
                and move.to != from_state
                and move.to not in found
            ):
                found.append(move.to)
        return found

    def path(self, from_state: str, to: str) -> list[str] | None:
        """The shortest run of allowed moves from `from_state` to `to`, as the states entered, or None when there
        is none (or when they are the same state)."""
        if from_state == to:
            return None
        came_from: dict[str, str] = {}
        queue = [from_state]
        seen = {from_state}
        while queue:
            here = queue.pop(0)
            for nxt in self.next_states(here):
                if nxt in seen:
                    continue
                seen.add(nxt)
                came_from[nxt] = here
                if nxt == to:
                    steps = [to]
                    while came_from[steps[-1]] != from_state:
                        steps.append(came_from[steps[-1]])
                    return steps[::-1]
                queue.append(nxt)
        return None

    def find_move(self, from_state: str, to: str) -> Move | None:
        """The move from `from_state` to `to`; an exact match wins over a `*` (any state) move."""
        for wanted in (from_state, ANY):
            for move in self.moves:
                if move.from_state == wanted and move.to == to:
                    return move
        return None

    def check(self) -> None:
        """Consistency the JSON Schema cannot express. Raises ValidationError."""
        problems: list[str] = []
        ids = [s.id for s in self.states]
        if len(ids) != len(set(ids)):
            problems.append("state ids must be unique")
        if sum(1 for s in self.states if s.initial) != 1:
            problems.append("exactly one state must be initial")
        known = set(ids)
        for move in self.moves:
            if move.from_state != ANY and move.from_state not in known:
                problems.append(f"a move starts from an unknown state ({move.from_state})")
            if move.to not in known:
                problems.append(f"a move goes to an unknown state ({move.to})")
            for rule in move.rules:
                if rule.type == "require_related" and not rule.collection:
                    problems.append("a require_related rule needs a collection")
        if problems:
            raise ValidationError(f"invalid workflow {self.id}", problems)
