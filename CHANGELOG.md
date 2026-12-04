# Changelog

Notable changes to Keel. Versions follow [PEP 440](https://peps.python.org/pep-0440/); `a` marks an alpha.

## Unreleased

- `keel upgrade` now refreshes the agent files that 0.1.0a1 wrote, which had no stamp: Keel recognises the exact text each pre-stamp release generated, so an unedited file is brought current and a file you changed is kept. Nothing needs `--force` after an ordinary upgrade. The a1 fixture workspace now carries those files, so the contract test covers it.
- You choose which folders Keel tracks as projects: `keel projects --root projects` makes the folders under `projects/` suggested; `--track android ios` tracks them, `--untrack` stops (the work stays, the folder is not suggested again), `--ignore docs,archive` hides folders for good, and `--auto` counts every folder there as a project the moment it exists (the first item filed against it registers it). Two folders that make the same id both keep one, and a project filter on a folder that is not tracked says how to track it. The doctor warns about work that names a project nobody tracks, and `keel projects` shows a tracked project whose folder is gone. Without a root, discovery works as before. The config gains the optional `projects_root`, `projects_auto` and `projects_ignore`, written only when you ask.
- Who changed what (#27): every write in the audit log now records the actor (`KEEL_ACTOR`, or the client; an MCP server adds its process id). `keel history [collection] [id] [--actor NAME]` and the read-only `get_history` tool list changes newest first, with no values. There is deliberately no `keel undo` and no second copy of item data: `.keel/` is meant to be committed, so `git log -p -- .keel/` shows what changed and `git checkout -- .keel/<path>` restores it.
- A collection can be named by its title as well as its id (`keel list Backlog`), in the CLI, the UI and agent tools; an unknown name lists the valid ids. (#2)
- A refused move now names the states the item can move to from where it is. (#15)
- Smooth upgrades (#26): `keel upgrade` (after installing a newer Keel) backs up the workspace, applies data-format migrations in order and all-or-nothing, refreshes the agent files, and runs the doctor; `--dry-run` previews and `--undo` restores. A workspace written by a newer Keel is refused, with the command that upgrades Keel, instead of being written to. The skills and the AGENTS.md block Keel generates now carry a version stamp, so `keel update-agent` refreshes only the ones that are out of date and keeps anything you edited (`--force` replaces it); the doctor warns about stale ones. A fixture workspace made by each released version is opened, upgraded and probed by a contract test, and the changelog cannot list a release without one.
- `keel list` aligns its columns, shows the priority, and ends with totals ("showing 14 of 19 (open 14, done 5)") and the flags to narrow or script it. `--state` takes a list (`open,in-progress`) or `!done`; the `list_items` tool does too and returns `by_state`. (#3, #8)
- `keel init-agent --write mcp` (and a Setup step in the UI) registers the Keel MCP server in the project's `.mcp.json`, with no machine paths and without replacing an entry you wrote. The session-start text now says what to do when the MCP tools are not available: use the same commands through the CLI. (#1)
- The doctor warns when the agent setup cannot work: the hook or the MCP registration is there but `keel` is not on the PATH, or the hook is there without the MCP server. It says the fix. A project with no agent setup is not nagged. (#6)
- `keel update` edits an existing item from the command line (title, description, url, path, parent, tags, fields, secret references), validated like `add`; `keel mark-verified` records that a doc is up to date. Both were agent-only before. (#4, #12)
- Importers: `--state` and `--set NAME=VALUE` give every imported item a state and fields; `import docs` takes `--project` and `--kind`. A dry run now warns about a checklist imported without `--project` into a workspace with projects, and about linked files that cannot be found (a wrong `--root`), in the CLI and the UI. The doctor's message for a missing linked file says which folder it looked in and points at `--root`, and `import docs` says in its help and the guide that it links the files rather than copying them. (#7, #9, #10, #11, #13)
- Opening the UI without its session link now shows a page that says why and what to do (run `keel ui` again; install with `uv tool install` if `keel` is not found), and the quick start says `keel` must be installed. (#14)
- `get_schema` tool and `keel schema [collection]`: one call returns each collection's fields (type, required), states with the states each can move to, what each move requires, and a ready-to-adapt `add` example. An unknown field in `add`/`update` now lists the fields the collection defines. (#24)
- `keel agent-guide`: a one-page guide for an agent that has never seen Keel (collections with their fields and states, read and write commands, JSON shapes, ids, common tasks such as a todo with a project and priority or a changelog row). It is generated from the workspace, so it matches the collections as they are, and is built from small sections so it can grow. `keel --help`, the session-start text and the generated skill point to it. (#5)
- Smaller reads: `list`, `search` and `show` take `--fields a,b` (plus id; a collection field by its bare name), `--format tsv|compact`, and `list` takes `--count` and `--group-by FIELD`; the `list_items` and `search` tools take `fields` too, so agents pay for only what they need. Formats and field lookup live in `keel/output.py` and a new format is one function. (#18)
- Batch writes: the `batch` tool (tool 22) and `keel batch FILE|-` apply many add, update and move operations in one call, all or nothing. Each runs through the single tool's own checks, in order (a later one can build on an earlier one), a failure puts everything back and names the operation, and `--dry-run` proves a batch would succeed. One audit entry per batch. A tool becomes batchable by adding its name to one list. (#19)
- `keel move ... --through` (and `through` on `move_item`, so also in a batch) walks the shortest run of allowed moves to a later state, checking every rule on the way, for recording work that is already done. All or nothing: a refused step puts the item back and names the step. (#15)

## [0.1.0a1] - 2026-12-03

First alpha. It works and is tested, but expect rough edges and changes between alphas.

### What is in

- **Workspace and data:** a hidden `.keel/` folder of small JSON files (collections, items, sub-items, workflows with rules), validated against JSON Schemas, with atomic writes.
- **For your agent:** an MCP server (20 tools) for Claude Code and other MCP clients, a session-start briefing hook for Claude Code, generated skills and an `AGENTS.md` block for other agents, and onboarding that registers project folders and writes short docs per project.
- **Work by stage (`command-center` preset):** a backlog, a Now list (planning, ready for implementation, implementation, testing, on hold, ready, completed, archived), a changelog with a dev-to-live status, and overflow of finished work into the changelog after a retention period (90 days by default, your setting).
- **Web UI** (`keel ui`, local only): setup wizard, home, add/edit/move/delete items, Markdown docs, import, connectors, PDF reports and help.
- **Messages and reports:** Telegram, Cliq and email, with a PDF report option; secrets are environment variables or system-keychain entries and are never stored or shown.
- **Doctor:** file checks, probes of every read tool, a check for edited core files, and safe repairs with undo.
- **Safety:** agents cannot delete, never see secret values, and send messages only after you see a preview; every write is audited.

### Known limits

- **A new user starts from a terminal:** the MCP server does not start in a folder with no workspace, so `keel init` (or the setup page) comes first. An agent-led first run is planned.
- **Not tested in a long real Claude Code session yet.** The tools are tested through the MCP client library and the UI in a real browser.
- **Only Claude Code gets the session-start hook.** Other agents are told to call `briefing` first, which is less reliable.
- **Not built yet:** plugins, replying in a chat to drive a session, a daily focus with carry-over, `confirm` for changelog rows, generated slash commands, an RSS reader.
- **Windows:** there is no supported keychain; use environment variables.
- Data formats are `schema_version` 0 and may still change between alphas.
