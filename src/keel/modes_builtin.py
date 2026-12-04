"""The built-in modes: short checklists in the shape teams commonly use.

They are common-practice starting points, not a certified standard. They live in the package, so a new release can
improve them with nothing to overwrite; nothing is copied into a workspace until a person forks one
(`keel modes fork <id>`). A mode may only narrow what an agent does (`tier`, `tools`), never widen it.
"""

from __future__ import annotations

BUILTIN: dict[str, str] = {
    "plan": """---
title: Plan
description: Analyse a request and agree a short plan before any code is written
rules:
  - Do not change files or the workspace until the person approves the plan.
  - Ask only what the person must decide; look everything else up yourself.
---
Use this before building anything that is not trivial.

1. Restate the request in one or two sentences, in the person's words.
2. Look around first: call `briefing` and `search` for related items, notes and docs; read the folders and files
   the request touches; check what tools, rules and permissions are available to you here.
3. Ask questions only when the answer is really the person's to give (a product choice, a priority, a trade-off).
   Never ask what the code or the workspace already tells you. Group the questions and offer a default for each.
4. Write a brief plan: the steps, the files or items affected, the risks, and how you will know it works.
5. Stop and wait for approval. Do not start building on silence.
6. After approval, build it step by step, keep the plan's items up to date, and report what was done, what was
   not, and anything the person should check.
""",
    "design": """---
title: Design
description: Shape a solution and record the decision before building it
rules:
  - Write the design down in the workspace, not only in the chat.
---
Use this when the question is "how should we build it", not "build it".

1. State the problem and who it is for, in a few lines.
2. List the constraints you must keep (existing behaviour, rules, deadlines).
3. Offer two or three options with their cost and risk; recommend one and say why.
4. Note what is out of scope, and what would make you change the choice.
5. Record the decision as a note or doc through Keel and list the follow-up todos. Do not start building.
""",
    "dev": """---
title: Dev
description: Take a todo, do the work in small steps, and finish it properly
---
Use this to work one item from start to finish.

1. Call `briefing`, pick the item (or take the one named), and `claim_item` it so nobody else works on it.
2. Read the item, its notes and related docs. If it is unclear, ask before you start.
3. Work in small steps. Write or update the test first, then the code. Keep changes within the item's scope.
4. Leave a progress line with `add_note` at each natural stopping point, so a later session can resume.
5. Run the project's checks. Do not finish while they fail.
6. Finish with `finish_item` and its changelog entry in plain words (what changed and why), then `release_item`
   if you are not continuing with it.
""",
    "review": """---
title: Review
description: Review a change for correctness, tests, security, readability and scope
tier: read
rules:
  - Do not edit files; report findings with where and why.
---
Use this to review a change, a branch or a pull request.

1. Correctness: does it do what the item or request says, including edge cases and failure paths?
2. Tests: is the new behaviour covered, do the tests fail without the change, and do they pass now?
3. Security: untrusted input, secrets in code or logs, permissions, new dependencies.
4. Readability: names, size of functions, comments that explain why, no dead code.
5. Scope: only what was asked; unrelated edits are listed separately.
6. Report: blocking problems first, then suggestions, then what is good. Say plainly if you did not check
   something.
""",
    "audit": """---
title: Audit
description: Read-only inspection of the workspace or the code, reporting what you find
tier: read
rules:
  - Read only. Change nothing, in files or in the workspace.
---
Use this to find out the state of things without touching them.

1. Say what you are auditing and what you are not.
2. Read through `briefing`, `doctor`, `search` and `list_items`, and the files in scope. Never print secrets.
3. Record each finding with evidence (item id, file and line, or the command output) and how serious it is.
4. Separate facts from guesses, and mark what you could not check.
5. End with a short list of suggested follow-ups. Do not create them; the person decides.
""",
    "release": """---
title: Release
description: Prepare a release: what is done, what is left, and the notes
---
Use this when getting a version out.

1. Call `briefing` and list what is finished since the last release and what is still open or blocked.
2. Check the changelog covers every finished item in plain words, and that the version number is right.
3. Run the project's full checks and note the result; do not release on a failing check.
4. Draft the release notes: what is new, what changed, anything a person must do after upgrading.
5. Show the notes and the list to the person and wait for approval before tagging, publishing or sending
   anything.
""",
    "debug": """---
title: Debug
description: Find the root cause of a problem before fixing it
---
Use this when something is broken and the cause is not yet known.

1. Reproduce the problem and write down exactly how, with the expected and the actual result.
2. Form one hypothesis at a time; test it with the smallest experiment. Note what you ruled out.
3. Find the root cause, not just the symptom. Say how you know it is the cause.
4. Add a test that fails because of it, then fix it, then confirm the test passes.
5. Record the cause, the fix and how to spot it again as a note on the item.
""",
}
