"""Find the right tool from a task in plain words.

The model sees every tool's name and description, and picks from them. With many tools that pick gets worse, so Keel
can be asked: `find_tool` takes a sentence and returns the few tools (and saved actions) that do it. The index is the
tools the server actually offers, the workspace's actions, and a short list of plain-language hints for the tools
people ask for by task rather than by name. It reads nothing outside the machine and costs a few hundred tokens.

Ranking is a weighted word match, deterministic and explainable: a word in the tool's name counts most, then a hint,
then the description, then an argument name. Nothing is learned and nothing is guessed."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from keel.toolspec import ToolSpec

WEAKEST = 0.35  # a result must score at least this much of the best one to be shown

STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "do",
        "for",
        "from",
        "have",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "so",
        "than",
        "that",
        "the",
        "their",
        "then",
        "there",
        "this",
        "to",
        "up",
        "us",
        "was",
        "we",
        "what",
        "when",
        "where",
        "which",
        "who",
        "will",
        "with",
        "you",
        "your",
        "can",
        "could",
        "should",
        "would",
        "want",
        "need",
        "please",
        "just",
        "some",
        "any",
        "all",
        "about",
        "get",
        "use",
        "using",
        "right",
        "now",
    ]
)

# What people say when they mean a tool, in the words they use. Each is plain data: add a line to teach the search.
HINTS: dict[str, str] = {
    "briefing": "what is in flight now status overview summary start of session where things stand progress where we left off last session next steps",
    "confirm": "confirm verified shipped live released works testing done changelog finished for real",
    "start_item": "start begin work on todo claim take pick up branch",
    "finish_item": "finish complete close work done todo changelog row release claim",
    "claim_item": "claim reserve lock own working on so nobody else",
    "release_item": "release give up unclaim hand back",
    "move_item": "move change state status advance workflow in progress testing done",
    "add_item": "add create new todo item entry record write down",
    "update_item": "update edit change fields title description priority",
    "add_note": "note progress remember next step leave a comment for the next session",
    "search": "search find look for text about words keyword todos items notes docs across everything",
    "list_items": "list show all items todos filter by state project",
    "get_item": "show open read one item details",
    "doctor": "check problems health errors validate broken repair workspace files",
    "draft_action": "save script reusable repeat repeating automate automation action chore listener hook write a script",
    "list_actions": "saved scripts actions available reusable what can i run",
    "send_message": "send message telegram chat team notify email tell",
    "render_report": "report pdf export summary document",
    "mark_verified": "doc verified up to date fresh stale docs",
    "get_schema": "how to use fields states collections allowed moves guide",
    "setup_status": "setup checklist what is left to configure onboarding",
    "draft_feedback": "feedback report bug idea issue problem with keel",
    "batch": "many several bulk together at once operations all or nothing",
    "get_history": "history changed who did it when audit trail previous log of changes",
    "add_collection": "new kind of collection category type create define track a new thing",
    "add_workflow": "new workflow states moves statuses stages custom process define own states",
    "list_collections": "kinds of things collections categories what does this workspace track",
    "list_workflows": "workflows states moves allowed transitions rules which exist",
    "record_verification": "tests passed verified verification result build lint ran green",
    "overflow": "archive old items overflow retention trim move out of the way",
    "overflow_due": "due overflow archive old items what is old enough",
    "set_retention": "retention keep how long archive after days",
    "list_modes": "modes roles design review audit available",
    "get_mode": "mode role switch read the mode instructions",
    "draft_mode": "create a mode role new custom",
    "discover": "discover find unknown folders projects not tracked yet new",
    "init_workspace": "create new workspace start keel here initialise first time",
    "apply_setup": "apply setup decision track projects ask auto",
    "list_connectors": "connectors telegram email cliq configured channels",
    "run_action": "run execute saved script action now start server local preview",
    "stop_action": "stop kill shut down local server preview background poller job running",
    "set_switch": "switch turn off on disable enable an action skill listener trigger",
}


@dataclass(frozen=True)
class Doc:
    kind: str  # tool or action
    name: str
    summary: str
    tier: str = ""
    arguments: tuple[str, ...] = ()
    required: tuple[str, ...] = ()
    how: str = ""
    status: str = ""
    hints: str = ""
    description: str = ""
    extra: dict[str, str] = field(default_factory=dict)


def words(text: str) -> list[str]:
    """Lowercase words with the filler removed and a light stem, so `todos` meets `todo` and `finishing` meets `finish`."""
    found = []
    for raw in re.findall(r"[a-z0-9]+", text.lower()):
        if raw in STOPWORDS or len(raw) < 2:
            continue
        for suffix in ("ing", "ed", "es", "s"):
            if raw.endswith(suffix) and len(raw) - len(suffix) >= 3:
                raw = raw[: -len(suffix)]
                break
        found.append(raw)
    return found


def first_sentence(text: str, limit: int = 160) -> str:
    sentence = re.split(r"(?<=[.!?])\s", " ".join(text.split()), maxsplit=1)[0]
    return sentence if len(sentence) <= limit else sentence[: limit - 1].rstrip() + "…"


def from_spec(spec: ToolSpec) -> Doc:
    properties = spec.input_schema.get("properties", {})
    required = tuple(spec.input_schema.get("required", ()))
    return Doc(
        kind="tool",
        name=spec.name,
        summary=first_sentence(spec.description),
        tier=spec.tier,
        arguments=tuple(properties),
        required=required,
        hints=HINTS.get(spec.name, ""),
        description=spec.description,
    )


def _fields(doc: Doc) -> tuple[set[str], set[str], set[str], set[str]]:
    return (
        set(words(doc.name.replace("_", " ").replace("-", " "))),
        set(words(doc.hints)),
        set(words(doc.description + " " + doc.summary)),
        set(words(" ".join(doc.arguments))),
    )


def _score(query: list[str], doc: Doc, weight: dict[str, float]) -> float:
    name, hint, text, args = _fields(doc)
    total = 0.0
    for word in query:
        total += weight[word] * (
            4 * (word in name) + 3 * (word in hint) + 1 * (word in text) + 0.5 * (word in args)
        )
    matched = sum(1 for w in query if w in name | hint | text | args)
    return total * (
        0.5 + matched / max(1, len(query)) / 2
    )  # a match on most of the words beats a match on one


def search(query: str, docs: list[Doc], limit: int = 5) -> list[Doc]:
    """The best `limit` documents for `query`, best first; ties by name, so the answer never wobbles."""
    asked = list(dict.fromkeys(words(query)))
    if not asked:
        return []
    seen = [set().union(*_fields(d)) for d in docs]
    weight = {  # a word few tools contain says more than one most of them contain
        w: math.log(1 + len(docs) / max(1, sum(1 for words_ in seen if w in words_))) for w in asked
    }
    scored = [(_score(asked, d, weight), d) for d in docs]
    scored = [(s, d) for s, d in scored if s > 0]
    scored.sort(key=lambda pair: (-pair[0], pair[1].name))
    if scored:  # leave out matches far weaker than the best: they only cost the reader attention
        scored = [(s, d) for s, d in scored if s >= scored[0][0] * WEAKEST]
    return [d for _, d in scored[:limit]]
