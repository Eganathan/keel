---
name: keel
description: Use when the user asks about this project's todos, sprints, RCAs, releases, changelog, docs, links, test accounts, projects or notes, or wants to add, find, update or move any of them. Works on the project's Keel workspace through the keel MCP tools.
---

## Working in this project's Keel workspace

Keel holds this project's todos, RCAs, releases, docs, links and notes in the hidden `.keel/` folder. The tools validate
every change, so do not edit its JSON files by hand (Markdown under `.keel/docs/` is plain text and may be written
directly). Call `get_schema` once to see the collections, their fields and states, and how to add and move things.

How to work:

1. Look before you add: `search`, then `list_items` or `get_item`. If a task mentions a store, a doc or a tool, check
   the pinned quick links first (`list_items` on `links`: the briefing names them, the descriptions and addresses are
   there).
2. Check a change with `dry_run` on `add_item`, `update_item` or `move_item` when unsure; a real error carries a `code`
   and the fix as data (`allowed`, `unmet`, `claimed_by`).
3. Give every item a short title and a description a teammate can read cold.
4. To hand work over: `claim_item`, then `start_item`, `add_note` as you go, and `finish_item`. Work whose `assignee`
   is `human` is the user's: do not start it. Several changes at once: `batch`.
5. Run `doctor` after a bulk change. If the briefing has a `housekeeping` note, show the user `overflow_due` and call
   `overflow` only after they agree; change the period with `set_retention` only when asked.
6. If the user names a mode (plan, review, audit...), call `get_mode` and follow it. If the briefing has a `setup`
   line, call `setup_status` and follow its mode: ask the user, or in `auto` apply the defaults and report.

Rules:

- Write tools missing means the server runs read-only: say so instead of editing files another way.
- `send_message`: the first call returns a preview. Show it, and only if the user agrees call again with identical
  arguments. Never put a secret in a message. A report to attach is made with `render_report` first.
- A problem with Keel itself: call `draft_feedback`, show the user the draft, and give them the command it returns.
  Never file it for them.

Without MCP, the same from a terminal: `keel context`, `keel search <words>`, `keel list <collection>`,
`keel show <collection> <id>`, `keel add`, `keel move`, `keel doctor`.

<!-- keel-asset v0.1.0a12 sha f480f719e7a5 -->
