"""`keel docs`: which projects have no docs and which docs have gone stale, and the prompt that gets an agent to fix it.

Kept out of `cli.py`, which only registers it. It reads and prints; it never writes a doc: an agent does that, with the
`keel-onboard` skill, when the person asks."""

from __future__ import annotations

import argparse
import json
from typing import Any

from keel.briefing import onboarding
from keel.freshness import stale_docs
from keel.projects import project_paths
from keel.store import Workspace


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    docs = commands.add_parser(
        "docs",
        parents=parents,
        help="which projects have no docs and which docs are stale, and the prompt to give an agent to refresh them",
    )
    docs.add_argument(
        "--prompt",
        action="store_true",
        help="print the instruction to give your agent (it changes nothing itself)",
    )


def gather(workspace: Workspace) -> tuple[list[str], list[dict[str, object]]]:
    """(projects with no docs, stale docs with their reasons), every one: not capped like the briefing."""
    missing = list(
        onboarding(workspace, None, project_paths(workspace)).get("projects_without_docs", [])
    )
    return missing, [s.to_document() for s in stale_docs(workspace)]


def prompt_for(missing: list[str], stale: list[dict[str, object]]) -> str:
    parts = ["Use the keel-onboard skill."]
    if missing:
        parts.append(f"Write the missing docs for: {', '.join(missing)}.")
    if stale:
        names = ", ".join(str(s["id"]) for s in stale)
        parts.append(
            f"Refresh these stale docs: {names}. For each, read what changed in its watched paths since it was "
            "verified, update the Markdown, then mark it verified."
        )
    parts.append(
        "Finish with keel doctor, and tell me in a few lines what you changed. Do not edit any project's source files."
    )
    return " ".join(parts)


def run(args: argparse.Namespace, workspace: Workspace) -> int:
    missing, stale = gather(workspace)
    if getattr(args, "json", False):
        print(
            json.dumps(
                {"missing": missing, "stale": stale, "prompt": prompt_for(missing, stale)}, indent=2
            )
        )
        return 0
    if args.prompt:
        if not (missing or stale):
            print("nothing to refresh: every project has docs and none is stale")
            return 0
        print(prompt_for(missing, stale))
        return 0
    if not (missing or stale):
        print("docs are up to date: every project has docs and none is stale")
        return 0
    for project in missing:
        print(f"missing  {project}: no docs yet")
    for doc in stale:
        commits = int(str(doc["commits"]))
        reason = (
            f"{commits} commit{'s' if commits != 1 else ''} touched its watched paths"
            if commits
            else str(doc["reason"])
        )
        print(f"stale    {doc['id']} ({doc['project']}): {reason}")
    print("\nTo refresh them, give your agent the prompt from: keel docs --prompt")
    return 0
