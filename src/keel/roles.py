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
    document: str = (
        ""  # a role with a document only reads; its reply is the document the owner approves
    )

    @property
    def writes(self) -> bool:
        return not self.document


ROLES = {
    role.id: role
    for role in (
        Role(
            "planner",
            "Planner",
            "Turn the request into a short requirements document and design for this project. Read the code first. "
            "Sections: Goal; Requirements (each one testable); Out of scope; Design (files, interfaces, data); "
            "Risks and open questions. As short as the task allows.",
            "design.md",
        ),
        Role(
            "manager",
            "Project manager",
            "Check the approved design against this project's conventions and the owner's working preferences, "
            "correct it where it disagrees, and turn it into a plan. Sections: Tasks (small, in order, each with how "
            "it is checked); Flow (a plain-text diagram in a code block of how the data moves); Changes to the "
            "design, if any.",
            "plan.md",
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
