---
name: keel
description: Use when the user asks about this project's todos, sprints, RCAs, releases, changelog, docs, links, test accounts, projects or notes, or wants to add, find, update or move any of them. Works on the project's Keel workspace through the keel MCP tools.
---

## Project workspace (Keel)

This project keeps its todos, RCAs, releases, docs, links, accounts, projects and notes in a Keel workspace
(the hidden `.keel/` folder), reached through the `keel` MCP server. Use it instead of editing those records
by hand, and do not edit the JSON files under `.keel/` directly: the tools validate every change. (Markdown
documents under `.keel/docs/` are plain text and may be written directly.)

How to work:

1. Call `briefing` first: what is in flight, open and done, and each project's state. When the user names a
   project ("work on android"), pass `project` to `briefing`, `list_items` and `search` to stay inside it.
   Call `get_context` to learn what the workspace holds.
2. Look before you add: `search`, then `list_items` or `get_item`.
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
- To send a report, make it with `render_report` (Markdown in, PDF out) and pass its name as `attachment`;
  only reports made that way can be attached.

Tools:

- `add_collection` (write): Create a collection: a category such as test accounts, product links or API references.
- `add_item` (write): Add an item to a collection.
- `briefing` (read): What is in flight, open and done, state by state, for each workflow collection.
- `discover` (read): Scan the workspace's project folder for projects (git repositories or folders with a build file) and say which are already registered in the projects collection.
- `doctor` (read): Check the workspace's files for problems and report them without changing anything.
- `get_context` (read): Start here: learn what the workspace holds before searching or changing anything.
- `get_item` (read): Get one item by collection and id.
- `list_collections` (read): List the collections: id, title, description, fields and workflow of each.
- `list_connectors` (read): List the outbound connectors (Telegram chats, Cliq channels) the user has set up.
- `list_items` (read): List the items of one collection, optionally only the children of a parent, only the top-level items, or only items in a given workflow state.
- `list_workflows` (read): List the workflows: their states, the allowed moves between states, and the rules a move must satisfy.
- `mark_verified` (write): Record that a doc is up to date.
- `move_item` (write): Move an item to another state of its collection's workflow, for example from in-progress to testing.
- `overflow` (write): Move the finished entries listed by overflow_due out of the now collection into the changelog, so now does not bloat.
- `overflow_due` (read): List the entries of the now collection that are finished (Completed or Archived) and older than the retention period (the workspace's retention_days, default 90, or `days`).
- `render_report` (write): Make a PDF report from Markdown (headings, lists, tables, code, bold and italic; raw HTML and images are not rendered) using a Chromium-based browser on this machine.
- `search` (read): Search items across all collections (or one).
- `send_message` (outbound): Send a message through a connector the user set up (see list_connectors): Telegram, a Cliq channel or email.
- `set_retention` (write): Set how many days finished work (Completed or Archived entries of now) stays before it overflows into the changelog.
- `update_item` (write): Change an existing item.

Without MCP, the same from a terminal: `keel context`, `keel search <words>`, `keel list <collection>`,
`keel show <collection> <id>`, `keel add`, `keel move`, `keel doctor`.
