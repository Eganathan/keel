# Keel design

Status: draft, v0. This is the design the code follows. When code and this document disagree, fix one of them in the same change. The specification itself (`spec/`) is the contract; this document explains why it looks the way it does.

## Purpose

A solid, reusable base for project workspaces that people and AI agents (Claude, Codex, Gemini CLI and others) work in together. It gives a team one standard place for what it tracks, an MCP server so an agent can read and update that state, connectors to chat tools, and a `doctor` that keeps the workspace healthy. It is meant for any team, project or company, personal or corporate.

What a team tracks: todos and sprints, root-cause analyses, releases, docs, links and references, scripts and internal tools, projects and notes, settings, and any category the team defines.

## Principles

1. **Spec first.** JSON Schemas, MCP tool definitions and config formats are the product. Code implements them. They are language neutral, so another implementation can follow.
2. **Two layers.** An installed core, read-only for users, and a user workspace (data, config, workflows, rules, plugins, overrides). Customising never means editing the core. This is what makes updates and self-repair safe: a change is only a fault relative to a spec, and the core can be replaced without touching the team's content.
3. **Few building blocks, flexible at the edges.** Opinionated defaults and presets, then data, then plugins, then a fork as a last resort.
4. **Secrets are references.** Never values, never shown to the model.
5. **Safe by default.** Outbound and action tools are off or ask first; plugins run out of process with declared permissions; nothing changes the core silently.
6. **Solid base before features.** Each milestone passes its contract tests before the next starts.

## Building blocks

1. **Collection and item**: user-defined categories with items and sub-items, each with a title, a description and links. Test accounts, product links, API references, internal docs and environments are all collections.
2. **Workflow**: states and the allowed moves between them (for todos, RCAs, releases).
3. **Rules**: what must happen at a move (for example moving to "testing" needs a changelog row). A team states its own process as data.
4. **Views**: how a collection is shown (table, tree, cards, link list, sprint board).
5. **Tools**: registered scripts and actions, each with a description, a safety tier and guards.
6. **Connectors**: chat and report targets (Telegram, Zoho Cliq, later Slack and email).
7. **Modules and plugins**: new behaviour that the first six cannot express.

Flexibility ladder, so most teams never reach the top: use a preset as is; edit data and configuration; write a plugin; fork the core.

Test of the design: three very different uses must work with only these blocks and no new code: a mobile app team, a client engagement (environments, credentials, runbooks, tickets), and a non-software project.

## Collections

A collection has an id, title, description, an optional light field list (text, url, path, number, date, tags, secret), a view and a sensitivity flag. An item has an id, title, description, url or path, tags, extra fields, a parent (for sub-items) and a last-verified date. Storage (decided in M1): `collections/<id>/collection.json` plus one file per item in `collections/<id>/items/`, so git diffs stay small and merges rare; writes are atomic. Search covers title, tags, description, url, path and field values; secret fields are never searched and always shown masked; in a collection marked `sensitive` no field value is searched and all are masked. Deleting an item with sub-items is refused unless asked to cascade. A field of type secret holds `{"secret_ref": "env:NAME"}` or `{"secret_ref": "keychain:NAME"}`.

## Todos, sprints, releases

Todos carry an optional `sprint`. A sprint is one small file (name, dates, goal, status). Closing a sprint carries unfinished items over. Estimates, velocity and a Scrum or Kanban workflow are optional and grow from this later. Sprints link to releases; an RCA item can be a work item. Syncing with an external tracker is a plugin, not core.

## Core, workspace and healing

- The core: server, module loader, registry, `doctor`. Installed as a package, treated as read-only.
- The workspace: collections and their data, configuration, workflows, rules, plugins, overrides. Rebuildable from `keel init` plus this layer.
- **Contracts the doctor checks:** schemas for items, collections, workflows and config; a module contract (each module declares routes, tools, settings and a `check()`, optionally a `repair()`); a versioned core API that plugins declare compatibility with.
- **Probes:** `doctor` calls every registered route and tool, expects success under a latency limit, and runs each module's `check()`.
- **Isolation:** a failing or slow module or plugin is contained (timeouts, background work, a degraded marker) and never freezes the shell.
- **Repairs are reviewable:** snapshot or commit first, repair as a diff, one-step rollback. Safe fixes may be automatic; the rest are proposals.
- **Drift:** the core ships checksums. If core files were edited, `doctor` reports "modified core", stops at reporting, and points to an `overrides/` folder.
- **Updates** are chosen by the team (pinned versions, changelog shown). Nothing rewrites code that agents execute by itself.
- **Upgrades are a command, not a chore.** A workspace's data format is the `schema_version` in its config. A newer format than the installed Keel understands is refused (never written); an older one is brought forward by ordered migrations in `keel upgrade`, which snapshots first, restores on failure and can undo. Files Keel generates into a project carry a version stamp so `keel update-agent` refreshes only what is stale and keeps hand edits. A fixture workspace per released version is opened, upgraded and probed by a contract test, so no release can strand an older workspace.

## MCP server

Generic tools over the collections and the tracked areas, each with a title and description an agent can read:

- Read: `get_context`, `list_collections`, `list_items`, `list_todos`, `list_rcas`, `list_releases`, `list_sprints`, `list_scripts`, `search`, `get_status`.
- Write (local files only): `add_collection`, `add_item`, `add_subitem`, `update_item`, `add_todo`, `update_todo`, `add_rca`, `add_memo`, `log_change`, `plan_sprint`, `close_sprint`.
- Outbound (leaves the machine, confirmation by default): `send_report`.
- Action on accounts or devices: `run_script`, `run_test_set` (with guards).

Safety tiers: read, write, outbound, action. Guards live inside the tool (for example a daily sign-in budget for a test tool). Rules such as "moving a todo to testing needs a changelog row" are enforced by the tools, so they hold for every agent.

## CLI and importers (as built)

A workspace lives in a hidden `.keel/` folder at the project root by default; `find_workspace` looks for `keel.config.json` or `.keel/keel.config.json` from the current folder upward, so no flag is needed inside a project. Local-only state (the audit log, later secrets) goes in `local/` inside the workspace, which `keel init` git-ignores. The CLI reads and writes through the same Toolbox as the MCP server (client `cli`), so a person and an agent get the same checks, masking and audit trail; `keel delete` exists for people only and is audited. Importers (`checklist`, `docs`, `json`) are generic; a team's folder names go in its own wiring script. Importing history uses `keep_state` on the store (add or update with a known state) so a `done` item need not walk the workflow; normal adds always start at the initial state. A workspace is checked as it would be on a real add (`check_item`) during a dry run.

## MCP in M2 (as built)

`keel mcp --workspace <folder> [--read-only]` serves thirty-three tools over stdio (the count grows as tools are added: a tool is one file in `spec/mcp/` plus one `_tool_<name>` method, and nothing else needs to change). Each tool is a file in `spec/mcp/` (name, description, tier, MCP hints, input schema); `keel.tools.Toolbox` implements them with no protocol code, and `keel.mcp_server` is a thin adapter over the official `mcp` SDK, installed as the optional extra `keelhq[mcp]`, so the SDK can be replaced without touching the tools. Writes are on by default and `--read-only` turns them off. Delete is not exposed. Write calls go to `local/audit.jsonl` inside the workspace, without values. Results use the masked view and pass through a scrubber that removes the current value of every environment variable the workspace refers to, and token-shaped text. Lists are capped (100 items, 50 search hits). The tools run synchronously, which is fine for one local client.

## Secrets and the model

1. Config and items hold references; values live in an untracked `.env` or, better, the OS keychain.
2. MCP tools use secrets inside the server. A tool result or resource never contains a secret; secret fields come back masked unless a tool is explicitly allowed to read them (off by default).
3. Tool results, logs, reports and errors are scrubbed of secret values and common token patterns.
4. `keel init` generates deny rules for each supported agent's permission or ignore mechanism (covering `.env`, the secrets folder and key files). They depend on the agent honouring them.
5. Child processes get secrets by environment only, never on a command line or in output.
6. `doctor` checks that `.env` is git-ignored, that no secret patterns sit in tracked or agent-readable files, and that test or debug output holds none.
7. Limit, stated plainly: an agent allowed to run shell commands as the user can still read a `.env` file. The hard protections are the keychain, permission denies and a sandbox.

## Agents, hooks and scripts

- Rules are enforced in the core first. Hooks are agent-specific and optional.
- The platform defines neutral events: session start, before a tool, after a tool, task finished, needs input, failure. A hook is a script attached to an event.
- **Agent adapters are plugins** (kind `agent-adapter`): each declares its target agent, the events it can map and the files it writes. The core keeps the event model and the rule enforcement. One reference adapter (Claude Code hooks plus the generic `AGENTS.md`) ships as an example and a contract test. An adapter writes files that run commands, so it is the highest-trust plugin kind: it declares the `action` tier and its output is shown for review before it is written.
- What each agent supports changes often: verify against its current documentation when an adapter is written.
- Scripts are a registry, not loose files: title, description, command, arguments, what it changes, safety tier. Rules for a script: plain bash or Python, no agent assumptions, `--help`, a dry run for anything that changes files, idempotent, never prints a secret, a meaningful exit code.
- Notifications ("task finished", "needs input") are a connector, not a hook.

## Plugins

Plugins are separate processes speaking MCP over stdio, so they can be written in any language, can be timed out or killed without touching the core, and run with declared permissions. Kinds: test runner, connector, tracker sync, view, search provider, agent adapter. A plugin registers its tools, settings and pages through the same module registry as built-in modules and declares each tool's safety tier. Installing one is an explicit, reviewed step.

## The harness as its own project

The workspace tracks Keel itself the same way it tracks any project (a `platform` project): its own todos, RCAs and releases, decisions, runbooks, a health log of `doctor` results over time, a feedback inbox, and upgrade notes. The loop: `doctor`, the health log and agent proposals create platform todos; a person reviews; the fix goes through the same Definition of Done as any code. Nothing changes the harness without a person approving it.

## Connectors

`keel connect <name>` guides setup: store the token or webhook in an untracked env file or the keychain, send one test message, report success or the masked error. Sending stays off until switched on. Telegram bot or channel and Zoho Cliq webhook or bot first; Slack and email later as plugins.

## Contributing with an AI model

Docs written for people and agents, an `AGENTS.md`, and scaffolds (`keel new plugin`, `keel new module`) that start from something already passing. Most contributions are plugins; core changes begin with an issue and a short decision record. CI gates every pull request (contract tests, lint, type check, secret scan, licence headers, docs build, a declared safety tier). `keel contribute` packages a plugin from a user's workspace into a pull-request-ready folder and sanitises it first (strips config and data, scans for secrets, flags company names, internal URLs and emails). A person reviews and merges.

## Stack and decisions

- Python core: pydantic for schemas and contract checks, the standard library's HTTP server for the local UI (no framework), the Python MCP SDK. Fast route to a solid, readable base; plugins can be any language.
- Considered: Go (single binary, strong isolation; slower iteration, younger MCP SDK, awkward in-process plugins). Reversible, because the contracts are language neutral.
- Local first: one person, files on disk, shared through git. A shared team mode can come later.
- Name: Keel (the beam a ship is built on). Command `keel`, PyPI distribution `keelhq`.

## Milestones

| | Goal |
|---|---|
| M0 | Scaffold, CI, secret scan, first schemas, contract tests (done) |
| M1a | Data layer: collections, items, sub-items, secret references, validation, search (done) |
| M1b | Workflows and rules: states, moves, Definition-of-Done style rules; todos, RCAs, releases and a changelog as collections with workflows (done; sprints and their carry-over come later) |
| M2 | MCP server: generic read and write tools, safety tiers and guards (done: no delete, audit log; ten tools, the doctor made it eleven) |
| M3 | `doctor`: file checks (read-only: `keel doctor` and the `doctor` tool), probes, drift check, safe repairs with undo (all done) |
| M4 | CLI: `keel init`, presets |
| M5 | Minimal UI on the same core |
| After M5 | The command-center preset and overflow (done); `confirm`, daily focus, slash commands, rules import (planned) |

After those: connectors, sprints, the plugin loader, agent adapters, richer UI.

## Before this goes public

Done: the licence is MIT (`LICENSE`), the employer's approval has been received, the repository has no private history, third-party CI actions are pinned to commit SHAs, `SECURITY.md` points to GitHub private vulnerability reporting, examples use fake data only, and 0.1.0a1 is published on PyPI as `keelhq`. Still to do: the trademark and domain part of the name search (GitHub and PyPI are done).

## Open questions

Which modules are core and which optional; the plugin discovery and trust model; the exact workflow and rule schemas (M1); whether a shared team mode is ever needed.

## Work by stage, the changelog and overflow (as built)

- **`state_since`** on every workflow item: the day it entered its current state, set by Keel on creation and on each move (importers may bring a date). About 31 bytes an item.
- **`retention_days`** in the workspace config (default 90, integer of at least 1).
- **Preset `command-center`** (`keel init --preset command-center`, `--dod` for the changelog-before-testing rule): collections `now` (workflow `work`), `todos` titled Backlog (with a release field), `changelog` (workflow `changelog`; fields date, type, project, version, entry, todo, plan, priority), `rcas`, `releases`, `projects`, `docs`. Work stages: planning (initial), ready-for-implementation, implementation, testing, on-hold, ready, completed (final), archived (final, for dropped work). Forward one stage at a time; testing back to implementation; on hold from any open stage and back to planning, ready-for-implementation or implementation; archived from any open stage or on hold; a completed entry can be reopened. Changelog status: dev, testing, mr, qa, ready, live, plus archived.
- **Overflow** (`keel.flow`): an entry in a final stage of `work` whose `state_since` is more than the retention period ago becomes a changelog row (live for completed, archived for archived) and leaves `now`. Lossless: the row keeps title, full description, date, type, project, release, plan, priority and the sub-item hierarchy; an entry already named by a changelog row's `entry` keeps that row; an id clash gets `-log`; a parent waits until all its sub-items are also finished and old; entries in other stages never move. It is idempotent.
- **Agent surface:** `overflow_due` (read: what is due), `overflow` (write: do it, audited, only after the user agreed to the list) and `set_retention`. The briefing carries a `housekeeping` note when entries are due, so the agent raises it at the start of a session. The CLI (`keel overflow`, a dry run without `--apply`; `keel retention`) exists for scripts and hooks.
- **Why a pair of tools and no delete:** the existing rule that no tool is destructive holds because everything is recorded in the changelog before it leaves `now`.

Not yet: `confirm` (changelog rows to live), daily focus with carry-over, generated slash commands and hooks, importers for an existing `now.md`.

## Controls: running actions without an agent (as built)

The need: a local server an agent started has to be visible and stoppable by a person, and a saved chore has to work when no model is at hand. There is one concept, the action; nothing here is a second registry.

- **Run without an agent.** Every action with a script runs from the Controls page or `keel run`. `arg_help` and `choices` in the manifest become a labelled form; each argument also arrives as `KEEL_ARG_<NAME>`, so wrapping an existing script is one line. An action with no script is shown as "needs an agent".
- **Keeps running** (`background: true`, `keel.runs`): for servers, pollers and long jobs. A small runner process (`keel.runner`) in its own session starts the script and records how it ended, so it outlives the page, the terminal and the agent session. It and its children hold a lock file; the lock, not a process number, says whether it is alive, so stopping never signals a process Keel did not start. One copy per set of arguments. Local addresses the script prints become Open links. Output is scrubbed of referenced secrets when shown; the log file itself holds what the script printed, in `local/`, replaced at each start. No restart, no start at boot, no scheduler (`cron` with `keel run` covers that). macOS and Linux.
- **Switches** (`keel.switches`): off is separate from approval, so saving an action again never switches it back on, and what a person switched off only a person switches on. An agent is told apart as a tool call or a command with no terminal. This is a switch, not a sandbox: a program that edits files can edit the switch.
- **Skills** are switched with Claude Code's own `skillOverrides` in the project's `.claude/settings.local.json`, keyed by folder name (checked against Claude Code 2.1: the `name` in the frontmatter does not count). Skill files are never changed. Plugin skills are not covered by that setting.
- **Agent tools:** `list_actions` (now with what is running and the skills), `run_action`, `stop_action`, `set_switch`. They sit behind `use_tool`, apart from `run_action`.

## Where the workspace lives (as built, `keel.private`, `keel.sync`)

The need (#59): a public project should not publish its todos, notes and docs, yet the workspace should still be versioned and reach other machines. A private project repository can keep `.keel/` in place. Both are right, so Keel asks and never decides: no default, no guess from a remote's address, no network call to find out. The answer lives in `local/workspace-home` (per machine).

- **Keeping it out** adds `.keel/` and the generated agent files that the project does not track to the project's `.git/info/exclude` in a marked block (local to the clone; `.gitignore` is never touched; the path is relative to the repository's top, so a project inside a bigger repository works), makes `.keel/` a repository of its own with one commit, and sets `origin` if given. Tracked files cannot be ignored, so those under `.keel/` are offered for `git rm --cached` (staged, never committed, history never rewritten) and tracked agent files are left and reported.
- **No machinery of our own:** the installed `git` does the work (so no token is handled), every call turns hooks off and the `ext::` transport off, and the remote address is refused if it could be read as an option. Sync is fetch, summary, merge, check, push. Items are one file each, so only a change to the same item on two machines conflicts; then the merge is aborted and the item named. After a merge the doctor runs, and if it reports more errors than before, the workspace is reset to the commit it started from (it was saved first, so nothing is lost). A remote holding a symbolic link, a `local/` folder or no `keel.config.json` is refused before anything is applied. Approval is a hash kept in `local/`, so an action that arrives is unapproved on this machine without any extra rule.
- **Asked everywhere a person starts:** `keel init` (at a terminal; otherwise a note), `keel setup --guided`, the setup checklist (a `decide` step with no default, so agent `auto` mode cannot choose), the first-run page and the Setup page, which also has Save, Check for changes and Sync now. `init_workspace` tells the agent to ask. The doctor warns only when the person's choice is not carried out.
- **Person-only:** `keel private` and `keel sync` need a terminal and a typed yes, or a click on the page; `keel save` (a local commit) works anywhere. No MCP tool exists for any of them, so the tool list is unchanged and an agent cannot push the workspace's repository.
- **Not built:** merging inside one item, scheduled sync, and moving a workspace back into the project (copy it out, remove `.keel/.git` and the block yourself).

## Doctor, first version (as built)

`keel doctor` (and the read-only `doctor` MCP tool) reads every file of a workspace on its own and reports findings instead of stopping at the first bad file; it never writes. Each finding has a severity, a code, the file, and a value-free message.

- **Errors** (exit code 1): missing or invalid JSON, schema violations, an id that does not match its file or folder, an item that does not fit its collection (unknown field, wrong type, missing required field), a bad `url` or `last_verified`, a state outside the workflow, a missing parent, a parent cycle, a collection naming a missing workflow, a workflow with unknown states or rules naming a missing collection or field.
- **Warnings** (exit 0, or 1 with `--strict`): a state unreachable from the initial state, an `env:` secret whose variable is not set (the variable's name only), a `keychain:` reference whose entry is not found (the entry's name only), an item `path` that does not exist (relative to the project folder, the parent of `.keel`), leftover temporary files from an interrupted write.
- `Workspace.list_collections` and `list_items` take `skip_invalid=True`, so the secret scrubber and the MCP server still start on a damaged workspace and the doctor can be run through an agent.

### Deeper checks and repairs (as built, `keel.health`)

- `keel doctor --deep` adds **probes** (every read tool is called once, as an agent would; a failure is an error, a call over 2 seconds a warning) and a **drift check** (the installed package's files are compared with the hashes recorded at install; edited or missing files give one "modified core" warning that points to the workspace or an `overrides/` folder; a source checkout has nothing to compare and reports nothing).
- `keel doctor --fix` makes the only repairs judged safe and mechanical: leftover `.tmp-` files from an interrupted write are **moved** (never deleted) into `local/repair-backup/<time>/`, and `local/` is added to `.gitignore`. A manifest records each step, and `keel doctor --undo` puts everything back (it refuses if a moved file's place has been taken). Items, collections and workflows are never touched.

Not yet: migrations, and repairs beyond those two.

## Agent instructions (as built)

`keel init-agent` turns the tool specs into instructions an agent follows: call `get_context` first, look before adding, change state only with `move_item`, keep secrets as references, no delete tool, run `doctor` after bulk changes. One text, two forms: a Claude Code skill (`.claude/skills/keel/SKILL.md`, with a `description` that says when to use it) and a block between `<!-- keel:begin -->` and `<!-- keel:end -->` in `AGENTS.md`. The command only prints unless `--write` is given; a rerun replaces only the marked block; broken markers are refused rather than guessed at. The text reads no workspace items, so nothing private can appear in it. Whether Gemini CLI reads `AGENTS.md` by default is not verified here; check its documentation for its context-file setting.

## Hub workspaces and the briefing (as built)

The intended shape is one workspace at a command-center folder that holds several project folders. A project is an item of the `projects` collection; its `path` is its folder relative to the parent of `.keel`. An item belongs to a project when its `project` field names it or its own `path` lies inside the project's folder (prefix match on whole path segments, so `android-extra` is not inside `android`). `list_items`, `search` and `briefing` take `project`; an unknown project is refused with the list of known ones.

`briefing` (tool and `keel briefing`) is built only from workflow states: a state that is neither initial nor final is *in flight*, the initial state is *open*, a final state is *done*. It lists in-flight items (up to 10 per state) and the first open ones (5), counts done, shows each project's in-flight and open counts, how many items of a collection have no project when a project is focused, and the doctor's error and warning counts. Titles of items in a `sensitive` collection are never listed. With no `project` and no `all_projects`, the tool infers the project from the server's current folder, else shows the whole workspace.

Session start: `keel briefing --hook` prints Claude Code `SessionStart` JSON (`hookSpecificOutput.additionalContext`, the form the TIB `session_context.sh` hook uses) and exits 0 silently when there is no workspace, so it never blocks or clutters a session. `keel init-agent --write hooks` merges one `SessionStart` entry into `.claude/settings.json`, once, keeping every other setting and refusing a file that is not valid JSON or has hooks of an unexpected shape. `--write all` deliberately leaves settings alone. The briefing also shows, per project folder that is itself a git repository, its branch and number of uncommitted files.

Not built: several workspaces at once (layers such as personal, team and project), hooks for agents other than Claude Code, and onboarding (reading a codebase into docs and keeping them current).

## Onboarding (as built)

`discover` (tool and `keel discover`) is deterministic: it walks two levels below the project folder, skips hidden and dependency folders (`node_modules`, `vendor`, `build`, `Pods` and similar), treats a folder as a project when it is a git repository or holds a build marker (`build.gradle`, `package.json`, `pyproject.toml`, `go.mod`, `Cargo.toml`, `pom.xml`, an `.xcodeproj` and others), and does not descend into a project. It reads the branch and `remote.origin.url` through read-only git calls; remotes are normalised to an https URL and any user information is dropped, so a token embedded in a URL never reaches a file or a result. Registration goes through the same dry-run-then-apply path as the importers, so it is repeatable and never overwrites.

Freshness: a `docs` item may carry `watches` (paths relative to its project folder) and `verified_commit`. It is stale when `git rev-list --count <verified>..HEAD -- <watches>` is above zero, when it was never verified, or when the commit is unknown (rebased away). `mark_verified` (a write tool) sets `verified_commit` to the project's HEAD and `last_verified` to today. The briefing's `onboarding` section lists unregistered folders, projects with no docs belonging to them, and stale docs; it is omitted when nothing is pending, and when it is not, the session hook adds a line asking the agent to offer onboarding and wait for the user's go-ahead.

The reading and writing of documents is the agent's job, guided by the `keel-onboard` skill and the same steps in the `AGENTS.md` block. Markdown documents live in `.keel/docs/<project>/` (plain text, so an agent may write them directly; the JSON files stay behind the tools). `keel preset tracker` adds the new docs fields (`project`, `kind`, `watches`, `verified_commit`) to an existing workspace without changing anything else.

## Outbound connectors (as built)

Settings are in `<workspace>/local/connectors.json` (schema `spec/schemas/connectors.schema.json`), git-ignored because chat ids and variable names are personal; the shared `keel.config.json` no longer has `connectors` or `safety`. A connector has a `kind` (`telegram` with named `chats`, or `cliq`, one webhook per channel) and a `secret_ref` that can only be `env:NAME`. The master switch `outbound` is `off` (the send tool is not offered and calls are refused), `confirm` or `on`. `keel connect` writes a connector and moves `off` to `confirm`; it never writes a value.

`send_message` has the `outbound` tier (MCP `openWorldHint` true). Rules, all enforced in the core and tested against a local HTTP server: only named targets can be addressed, so an agent cannot pick a raw chat id; the text is scrubbed of referenced secret values before it leaves; in `confirm` mode the first call returns a preview and the identical call within five minutes sends (the command line, which a person types, sends at once); text over 12,000 characters is refused and shorter text is split at 4,000; at most 20 sends an hour per server process; plain `http` is refused except to this machine; errors say "HTTP 401" or "could not be reached" and never include an address or token, since both can hold a key; the audit log records connector, target name and outcome (`preview` or `sent`), never the text. The doctor warns when a connector's variable is not set.

Not built: inbound messages.

## Reports, attachments and email (as built)

`render_report` (write tier) turns Markdown into a PDF: `keel.minimd` converts it (escaping everything, only http(s) links, images shown as their alt text), `keel.report` wraps it in a page whose content policy allows nothing from the network and runs `--headless --print-to-pdf` of the first Chromium-based browser it finds (`KEEL_BROWSER`, then Chrome, Chromium, Edge or Brave on the path, then the usual macOS and Windows install paths; a `KEEL_BROWSER` that points nowhere is an error, never silently replaced). The browser gets a throw-away profile, its stderr is never passed on (it can hold file paths), and the result must start with `%PDF-`. The file is written atomically to `local/reports/<name>.pdf`.

`send_message` accepts `attachment`: only a name that matches `^[A-Za-z0-9][A-Za-z0-9._-]*\.pdf$` and exists in `local/reports/` (so no path can be named and no other file can be sent), up to 20 MB. Telegram sends it with `sendDocument` (the text as the caption if it fits in 1,024 characters, else as messages first), Cliq with the `/files` upload and the text as its `comments` array (the form the TIB script uses), email as a MIME attachment. The `email` connector has a host, a From address, named recipients (the only addresses that can be mailed), `security` (`starttls`, `ssl`, or `none` only to this machine), and an optional username with a `secret_ref` for the password; a subject is flattened to one line so it cannot add headers.

TLS: Python's own certificate check failed on the machine this was built on ("self-signed certificate in certificate chain", a network that re-signs traffic), as did any plain `urllib` call, which is why the TIB script used `curl`. All HTTPS and SMTP here use `truststore`, which asks the operating system, and verified a real HTTPS request on that machine.

## The web UI (as built, first phase)

`keel ui` runs `keel.ui.server`: Python's standard-library `ThreadingHTTPServer` on 127.0.0.1 serving one page (plain JavaScript, no build step, files inside the package) and a small JSON API. Everything the page does goes through the same `Toolbox` (as client `ui`, which like the command line needs no second call to send), importers, `discover`, `plan_agent_files` and doctor as everything else, so rules, masking and the audit log are identical. FastAPI was in the first plan and is not used: a local page and a small API do not need a framework.

Access: the server prints a link with a one-time session token; the first request exchanges it for an HTTP-only, same-site cookie and redirects to a clean URL. Every request must carry that cookie and a local `Host` name (stops DNS rebinding); API requests also need a custom `X-Keel` header, which a page on another site cannot add without a CORS preflight the server never answers. POST bodies must be JSON and at most 1 MB; writes are serialised by a lock (a workspace has one writer). Responses carry a content-security policy that allows only this origin.

API: `GET /api/state`, `/api/setup/status`, `/api/setup/discover`, `/api/setup/agent?what=`, `/api/help[/name]`; `POST /api/call` (any tool the toolbox offers), `/api/setup/init`, `/api/setup/discover` (registers only folders `discover` itself found), `/api/setup/agent` (writes the previewed files). Errors become 404 (not found), 409 (conflict, including a settings file the setup refuses to overwrite) or 400 with a message.

Pages: first-run welcome (creates `.keel`), Home (what needs you, what is running, what finished lately; three steps for a new workspace), the palette (`palette.js`), collection and item pages (add, edit, move, delete with confirmation, docs, import), Connectors (add or replace a connector with a secret given as an environment variable or keychain entry name, the master switch, remove, and a send form that shows the preview in confirm mode), Reports (make a PDF from Markdown, open it, send it), Setup (workspace, projects, agent files with diffs, MCP command, doctor) and Help (six pages shipped in the package). API additions: `GET /api/connectors`, `/api/reports`, `/report/<name>.pdf` (a PDF in the reports folder by exact name only); `POST /api/connectors/save`, `/remove`, `/outbound`. Next: an RSS reader, sprints, sidebar rename and reorder.

## The crew, flows and the Crew page (as built)

- **Writer** (flow `write`): one role that changes files, with no QA or designer after it; the owner is the reviewer. A reply goes back to the same session. It has no web search: it reads the project, and a role that both reads project files and writes them should not also send queries out.
- **The owner's library** (`keel.skills`, `crew/skills/`): skills, specs and resources, saved from an address or written on the Library page (its own sidebar entry); an entry can be renamed, and a role given its address keeps it. `@name` or `@kind:name` in anything the owner writes on a job adds it to the prompts of everyone on it, labelled by kind (a resource is material, not instructions); a role's standing skills stay on the Roles page. One a role uses cannot be removed until the role lets it go.
- **Commands from a workspace wait for the owner.** `checks` and `previews` in `crew/config.json` travel with git, so each runs only after the owner allows that exact command on this machine (kept in Keel's machine folder, never in the workspace). Ship and Try it show it and ask; until then a job's history says the check was not run.
- **Voice** (`voiceButton` in `components.js`) uses the browser's own speech to text, asking for on-device first; where only the maker's service is possible the owner is told once. Keel handles no audio.

The crew (`keel.crew`) is plain code that moves a tagged todo along; no model decides what happens next.

- **Front door.** `auto`, the page's default, starts with the project manager on a small model: it writes `brief.md` and names the kind of work. A question (`research`) or a small fix (`quick`) starts at once; a feature (`full`) or interface change (`ui`) waits for the owner's yes to the brief, who may give it to another team. A kind that cannot be read is treated as a feature.
- **Teams.** `research` is one researcher, read-only with web search and no web fetch; `quick` is worker, QA; `full` is planner, worker, QA; `ui` is planner, worker, designer, QA; no flow is one agent. Code has the last word: changed code gets QA, changed interface files get a designer, and a designer with nothing to look at is skipped. A document that needs a yes (`brief.md`, `design.md`) stops the job; a role that writes a document may only read the project.
- **The job folder** `crew/work/<task>/` holds `request.md` (the owner's words), the documents and `history.md`, which Keel writes from each outcome: role, model, result and files changed. Each step is a fresh session handed these, not the conversation. Agents are given `request.md` as the task; only a todo queued with `keel crew add`, which has none, is read live.
- **From the backlog** (`keel.backlog`, the only resolver). `@backlog:<code>` or `@backlog:"Exact title"` in a new job makes that todo the job: no second todo, and no link stored on the item. `request.md` gets a time-stamped copy of each named item, and the first one is tagged `crew`. Every refusal (half-typed reference, no match, shared title, already a crew job, two projects, finished and not confirmed) comes before anything is written. **Start crew** on a card or item page is only a link that fills the Crew form. Deleting such a job keeps the item: the codes in its own `request.md` say so.
- **Models** (`keel.team`). Each role has one (`models` in `crew/config.json` overrides). A manager may raise it, never lower it; a role that failed twice gets one try on the next one up. Nothing above opus is ever picked by code or a manager.
- **Checks.** When a writing role commits, Keel runs the project's check itself (`checks` in `crew/config.json`, else read from `go.mod`, `pyproject.toml` or `package.json`). A failure goes back once, then asks the owner.
- **The designer is optional** (`designer` in `crew/config.json`, or its box on the Roles page). Off, no team has one; QA photographs each changed screen and the owner judges the design.
- **No MCP servers** are loaded in a crew session (unless `allowed_tools` names one): agents are not to read or write Keel, which keeps the record itself.
- **Cost.** A continued session reports its running total, so what was already counted is taken off.
- **Follow-ups** on finished work go to the project manager first. A question it answers itself (`followup.md`) and nothing else runs; a change calls the team it names. A follow-up whose worker commits nothing is not checked.
- **The job page** (`timeline` in `crew.js`) is one column from the left edge. A card stays on top: name, state, then cost, time worked and tokens (start, end and the rest on hover), then one chip per role with its turns and model (its tokens on hover). Below it one line from start to end: how long a turn took stands left of the line (its times and cost on hover); right of it who (the role's tag, click for the full reply), two lines of what happened, only what needs an eye (a failed check, new dependencies, sent back; all passed is one tick by the name), then steps, reply or document and screenshots on one line, opening in place. A button you pressed is one line. Files changed hang off the end. Removing a job is bottom left, going on with it bottom right. The page uses the text face at 14px and 12px; the code face is for code.
- **To verify** (`keel.to_verify`). A build's worker ends with a `## To verify` section (`RUN:`, `OPEN:`, steps); one that commits without it goes back. It is saved as `verify.md`, shown on top of the job page at once, followed by QA, and put first in the hand-over. For a web page Keel serves the project its own way and opens that path; a live address is refused. A `RUN:` command is never run by Keel until the owner reads it and keeps it for the project.
- **Sending back.** QA and the designer can end with `CREW: BACK` and a list: the worker gets it, then the same reviewer looks again. After two rounds the owner chooses: another round, or go on as it is.
- **Hand-over.** A job the project manager opened (it has a `brief.md`) is closed by it: `handover.md` says, for each thing asked, done or not, how to try it and what was skipped. Telegram, if set up, says it is ready.
- **Try and ship** (`keel.ship`). Both are the owner's click on a finished job. Try serves the project on localhost (`previews` in `crew/config.json`, else a Hugo site or an `index.html`). Ship runs the project's check, then pushes exactly the commit shown, to `main` or `master` only, through the guard's one-time approval. It refuses a dirty folder, a remote that moved on and a discarded job, never forces, and warns when a push starts a workflow. Pull requests are not built.
- **The record.** Each turn's role, model, time, cost, tokens and outcome go to `turns.jsonl` in the job folder; the owner's 1 to 5 rating and words to `ratings.jsonl`. The words are also learned for that project.
- **Stopping.** The owner can have a job wait before a later role, stop one job, or stop everything in a project.
- **Role cards** (`keel.roles`) say a role's purpose, steps, hand-back, never-do and what Keel checks. They have layers: Keel's card, the owner's additions in `crew/roles/<id>.md` (kept on upgrade), or the owner's own card in `crew/roles/<id>.replace.md`, which records which card it replaced so a later change is shown. The Roles page edits them and each role's model. `rules` in `crew/config.json` names files read into every prompt; the owner's corrections are kept in `crew/learnings.jsonl`. The guard keeps agents out of all of `.keel/crew/`.
- **Skills** (`keel.skills`). A role can be given `skill.md` addresses (`skills` in `crew/config.json`). Keel saves a copy under `crew/skills/` and prompts use only the copy; `keel crew skills check` shows what changed, and nothing changes until accepted.
- **Screenshots** (`keel shot`). A localhost page or a file in the current folder, taken with the installed Chrome, Chromium or Edge, with every other address sent to a proxy that does not exist. In a crew job they go to the job folder's `evidence/`, and the job's page shows them.
- **The page** shows the conversation from `local/crew-log/` (each message and tool use, recorded as the agent works, known secrets scrubbed), and is where jobs are given, answered, approved and stopped. An agent starts only on a click or a command; no MCP tool gives, approves or stops.
- **Compaction** (`keel compact`, a dry run without `--apply`): old finished items move unchanged to `archive/` with a monthly line per project in `history/`; `--restore` brings one back. People only.

## One web UI per profile (as built)

A second `keel ui` used to take the next port, so old servers stayed up, running old code. Now the one in use writes `ui.json` (with the profile's name when there is one) in its Keel home: port, folder, and a key readable by the owner only, which can only ask "are you there" and "stop". A second server finds it, and its page asks which of the two stays. A note nobody answers for is taken over. Only `keel ui` takes part; servers built by tests and screenshots do not.

## GitHub issues (as built)

Other assistants file what they find as issues, where nobody working in Keel sees them. `keel.issues` reads the open ones with the owner's `gh`, one call per repository, into `local/issues.json`: a cache, never records, so there is nothing to keep in step. A repository that cannot be read keeps its last list and says why. An issue's text is a stranger's on a public repository: the briefing carries counts only, and the text given to a job is quoted so that it sets no `Budget:` or `Files:` and names no backlog item or skill. No MCP tool was added; agents use `keel issues`. Other hosts are not built.

**Pull requests** (`keel.pulls`) are read the same way into `local/pulls.json`. A review fetches `refs/pull/N/head` into `refs/keel/`, which the guard allows (it refuses new branches only), and queues the `review` flow: a `reviewer` role with the read-only tools and no web, told the two commits to diff. Nothing is checked out, because running a stranger's change runs their code with the owner's access. Merging is `gh pr merge --match-head-commit`, reachable only from the page: no command, MCP tool or agent has it. Another host would need the same three things: a list, a ref to fetch and a merge; where that add-on lives is not designed yet.

## The main chat (as built)

The need: every small question opened Claude Code. A prompt coach that reviewed each new job first was built with it and removed before release: the owner found it added a step without helping.

**Chat** (`keel.chat`, `keel.ui.chat_api`). One detached `claude -p` per message, resuming one session, in the folder that holds the projects. It loads none of the owner's settings (`--setting-sources ""`), so their allow rules cannot widen it; only reading tools exist (`--tools`); `Read`, `Glob` and `Grep` get no allow rule, so they work in the projects' folders and are refused outside them (tried); Keel's records come through `keel mcp --read-only`; pages open only on sites the owner typed. A change is a `JOB:` block in an answer, which the page shows as a card; only the owner's click makes a job of it, through the same route as the Crew page.

**Conversation component** (`UI.thread`, `UI.message`, `UI.composer` in `components.js`), used by the Chat page and, for its messages, the crew job page. The design system has none yet, so the owner chose (December 2026) to build it in Keel and move it there once Keel has enough components of its own.

**Tried with real calls (Claude Code, December 2026), on fake files:**

- The model can change when a session is resumed.
- `total_cost_usd` of a resumed session is the total so far, so Keel subtracts what it already counted.
- A `Read(**/.env*)` deny rule also hides the file from Grep and Glob, and refuses `cat`, `head` and `git diff --no-index` on it. `git log --output=` and redirecting into a file were refused.
- From the parent folder `git -C <project> log` needs its own allow rule when no settings are loaded.
- haiku left out `END JOB`, so a block also ends at a blank line.
- Changing model mid-conversation reads the whole conversation again at the new model's price: the first sonnet answer after a haiku one cost $0.08 against $0.005.
- Not settled: whether `--max-budget-usd` in a resumed session counts what was spent before. The chat passes the crew's budget for each answer.

