"""The role cards of the crew. A card is what an agent is told it is for, and whether it may change files.

The owner changes a card by writing `crew/roles/<id>.md` in the workspace: its text replaces the built-in one."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path


@dataclass(frozen=True)
class Role:
    id: str
    title: str
    brief: str
    document: str = ""  # a role with a document only reads; its reply is that document
    approval: bool = True  # whether the owner says yes to the document before the work goes on

    @property
    def writes(self) -> bool:
        return not self.document


ROLES = {
    role.id: role
    for role in (
        Role(
            "planner",
            "Planner",
            "Turn the request and brief into a short requirements document and design for this project. Read the "
            "code and the project's conventions first. Sections: Goal; Requirements (each one testable); Out of "
            "scope; Design (files, interfaces, data); Flow (a plain-text diagram in a code block of how the data "
            "moves); Tasks (small, in order, each with how it is checked); Risks and open questions. As short as "
            "the task allows.",
            "design.md",
        ),
        Role(
            "manager",
            "Project manager",
            "You are the front door: read the request and enough of the project to size the work. Do not design "
            "or build. Write a short brief with these sections: The request (the owner's exact words); What is "
            "needed (fuller, each point testable); Assumptions; Open questions; Stages. Then two lines:\n"
            "KIND: one of research (a question to answer, nothing changes), fix (a small change), feature "
            "(needs a design), ui (a feature the user sees).\n"
            "MODELS: only if this job is harder than usual, such as `planner=opus worker=opus`, and say why.",
            "brief.md",
        ),
        Role(
            "researcher",
            "Researcher",
            "Answer the question. Read the project where it bears on it, and search the web when the answer is "
            "not in the project. Say what you checked, what you are guessing, and give your recommendation first. "
            "Never put anything from the project's files into a web search.",
            "answer.md",
            approval=False,
        ),
        Role(
            "worker",
            "Worker",
            "Build what was asked, and what the approved documents say, in small commits. Do not widen the scope. "
            "Run the project's checks.",
        ),
        Role(
            "qa",
            "QA",
            "Check the work against the requirements: write or extend unit tests and, where there is a user "
            "interface, UI tests; run them; fix plain bugs you find and say what you fixed. If a requirement is not "
            "met and you cannot fix it, end with CREW: FAILED.",
        ),
        Role(
            "designer",
            "Designer",
            "Look at what the user sees: make it clear, lean and consistent with the project's existing design. "
            "Change only presentation, run the checks and commit. If there is no user interface, change nothing and "
            "say so.",
        ),
    )
}


def role(root: Path, name: str) -> Role:
    card = ROLES[name]
    try:
        own = (root / "crew" / "roles" / f"{name}.md").read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return card
    return replace(card, brief=own) if own else card


def heading(card: Role) -> str:
    return f"Your role: {card.title}."


def title_of(prompt: str) -> str:
    """The role a prompt was written for ("" for a plain task)."""
    for card in ROLES.values():
        if heading(card) in prompt:
            return card.title
    return ""
