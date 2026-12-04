---
name: keel
description: Use when the user asks about this project's todos, sprints, RCAs, releases, changelog, docs, links, test accounts, projects or notes, or wants to add, find, update or move any of them. Works on the project's Keel workspace through the keel MCP tools.
---

## Project workspace (Keel)

This project keeps its todos, RCAs, releases, docs, links, accounts, projects and notes in a Keel workspace
(the hidden `.keel/` folder), reached through the `keel` MCP server. Use it instead of editing those records
by hand, and do not edit the JSON files under `.keel/` directly: the tools validate every change. (Markdown
documents under `.keel/docs/` are plain text and may be written directly.) New to this workspace? Call the
`get_schema` tool (or run `keel agent-guide` in a terminal) first: it lists the collections, their fields and states,
and how to add and move things.

How to work:

0. If the briefing has a `setup` line, call `setup_status`: it lists what is left (which folders to track, agent
   files, the session hook, the MCP registration, project docs) and its `mode` says how to treat a decision.
   In `ask` mode put each question to the user in plain words and apply only what they choose; in `auto` mode
   the user asked you to set things up, so apply the defaults and tell them briefly what you did. Never change
   a setup mode to `auto` yourself unless the user asked for it.
1. Call `briefing` first: what is in flight, open and done, and each project's state. When the user names a
   project ("work on android"), pass `project` to `briefing`, `list_items` and `search` to stay inside it.
   Call `get_context` to learn what the workspace holds.
2. Look before you add: `search`, then `list_items` or `get_item`. If a task mentions a store, a doc or a tool, check
   the pinned quick links first (the briefing names them; `list_items` on `links` has the descriptions and addresses).
3. Change a state only with `move_item`. If a move is refused, the message says which rule failed; satisfy
   it, do not work around it.
4. Give every item a short title and a description a teammate can read cold.
5. Run `doctor` after a bulk change.
6. If the briefing has a `housekeeping` note, finished work in `now` is older than the retention period: show the
   user `overflow_due`, and call `overflow` only after they agree. Change the period with `set_retention` only
   when asked.

Rules:

- Secrets are references such as `env:NAME`. Never ask for, print or write a secret value; secret fields show
  as masked.
- There is no delete tool. To retire an item, move it to a final state; deleting is a person's action
  (`keel delete`).
- If write tools are missing, the server runs read-only. Say so instead of editing files another way.
- Send a message (`send_message`) only when the user asks. The first call returns a preview: show it to the
  user, and only if they agree call again with identical arguments. Never put a secret in a message.
- To report a problem or an idea about Keel itself, call `draft_feedback` (describe it in general terms, never with
  project data), show the user the draft, and give them the command it returns. Never file it for them: the
  command looks for similar issues and sends only with `--submit`.
- To send a report, make it with `render_report` (Markdown in, PDF out) and pass its name as `attachment`;
  only reports made that way can be attached.

Tools:

- `add_collection` (write): Create a collection: a category such as test accounts, product links or API references.
- `add_item` (write): Add an item to a collection.
- `add_note` (write): Append a dated, signed progress or next-step line to an item (for example what you tried, or what to do next), so a later session resumes from it instead of re-deriving the state from git and chat.
- `apply_setup` (write): Apply a setup decision that only changes the workspace.
- `batch` (write): Apply many add_item, update_item and move_item operations in one call, all or nothing.
- `briefing` (read): What is in flight, open and done, state by state, for each workflow collection.
- `claim_item` (write): Claim an item so no one else works on it at the same time.
- `discover` (read): Scan the workspace's project folder for projects (git repositories or folders with a build file) and say which are already registered in the projects collection.
- `doctor` (read): Check the workspace's files for problems and report them without changing anything.
- `draft_feedback` (read): Prepare a report about a Keel problem or idea for the Keel repository and check it, entirely on this machine.
- `draft_mode` (write): Propose a new mode (or a change to one) when the person asks for it.
- `finish_item` (write): Finish an item.
- `get_context` (read): Start here: learn what the workspace holds before searching or changing anything.
- `get_history` (read): Who changed what and when: the write log, newest first, optionally for one collection, one item or one actor.
- `get_item` (read): Get one item by collection and id.
- `get_mode` (read): Get one mode.
- `get_schema` (read): How to use the collections correctly, in one call.
- `init_workspace` (write): Create a Keel workspace in the folder this server was started in.
- `list_collections` (read): List the collections: id, title, description, fields and workflow of each.
- `list_connectors` (read): List the outbound connectors (Telegram chats, Cliq channels) the user has set up.
- `list_items` (read): List the items of one collection, optionally only the children of a parent, only the top-level items, or only items in given workflow states (`open`, a list such as `open,in-progress`, or a leading `!` to exclude them, such as `!done`).
- `list_modes` (read): List the modes (named ways of working such as plan, review, audit, dev, release) available in this workspace.
- `list_workflows` (read): List the workflows: their states, the allowed moves between states, and the rules a move must satisfy.
- `mark_verified` (write): Record that a doc is up to date.
- `move_item` (write): Move an item to another state of its collection's workflow, for example from in-progress to testing.
- `overflow` (write): Move the finished entries listed by overflow_due out of the now collection into the changelog, so now does not bloat.
- `overflow_due` (read): List the entries of the now collection that are finished (Completed or Archived) and older than the retention period (the workspace's retention_days, default 90, or `days`).
- `record_verification` (write): Record the outcome of verifying an item (you ran its tests, build or lint yourself).
- `release_item` (write): Give up your claim on an item so others can work on it.
- `render_report` (write): Make a PDF report from Markdown (headings, lists, tables, code, bold and italic; raw HTML and images are not rendered) using a Chromium-based browser on this machine.
- `search` (read): Search items across all collections (or one).
- `send_message` (outbound): Send a message through a connector the user set up (see list_connectors): Telegram, a Cliq channel or email.
- `set_retention` (write): Set how many days finished work (Completed or Archived entries of now) stays before it overflows into the changelog.
- `setup_status` (read): The setup checklist for this project.
- `start_item` (write): Start work on an item so the next session can resume it.
- `update_item` (write): Change an existing item.

Without MCP, the same from a terminal: `keel context`, `keel search <words>`, `keel list <collection>`,
`keel show <collection> <id>`, `keel add`, `keel move`, `keel doctor`.

<!-- keel-asset v0.1.0a2 sha e2487eee8248 -->
