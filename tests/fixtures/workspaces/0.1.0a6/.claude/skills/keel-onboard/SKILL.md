---
name: keel-onboard
description: Use when the user asks to onboard, set up or refresh Keel for this folder, or when the briefing reports onboarding pending: folders not registered as projects, projects without docs, or stale docs. Registers the projects, writes their structure, architecture, conventions and command docs, and keeps them current.
---

## Onboarding and refresh (Keel)

When `briefing` has an `onboarding` section (folders not registered as projects, projects without docs, stale
docs), offer to handle it and wait for the user's go-ahead. Never change a project's source files; write only
the Markdown documents below and, through the tools, the workspace.

1. Track projects: call `setup_status`. For the folders it lists, ask the user which to track (in `auto` mode,
   track all of them), then call `apply_setup` with step `projects`: `ids` for the ones to track and `ignore`
   for folder names that are not projects (they are not suggested again). Never move or rename their folders.
2. For each project without docs, read its README, build files, top-level folders and any `CLAUDE.md` or
   `AGENTS.md`, then write these Markdown files under `.keel/docs/<project>/`:
   `structure.md` (what lives where), `architecture.md` (modules or layers, how data and control flow, the key
   decisions and why), `conventions.md` (naming, patterns, rules to follow), `commands.md` (how to build, test,
   run, lint and release). Be factual: write "not found" rather than guess.
3. Register each file with `add_item` into `docs`: `project`, `kind` (structure, architecture, conventions or
   commands), a one-line description, `path` `.keel/docs/<project>/<kind>.md`, and `watches`: the paths,
   relative to the project folder, whose change would make the doc stale (build files, the main source
   folder). Then call `mark_verified` on it.
4. Also write `.keel/docs/hub/structure.md` for the folder above the projects: what each project folder is and
   how they relate, and register it the same way (without `watches`).
5. Refresh: for each stale doc, read what changed in its watched paths since its verified commit (`git log` and
   `git diff --stat` in the project folder), update the Markdown file, then call `mark_verified`.
6. Finish with `doctor`.

<!-- keel-asset v0.1.0a5 sha cc50e1667fc6 -->
