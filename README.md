# Keel

One standard place for what a project tracks (todos, root-cause analyses, releases, docs, links, test accounts, and any category you define), that **people and AI agents both work in**. Agents such as Claude Code, Codex or Gemini CLI reach it through an MCP server; you reach it from the command line. Everything is small JSON files in your repository, so it is diffable, reviewable and yours.

Why bother: without it, an agent starts every session knowing nothing about your backlog, your release state or where your docs are. With it, the agent asks the workspace, and the rules you set (a todo cannot be tested until it has a changelog entry) apply to the agent as much as to you.

**Status: early (pre-release).** Works: the data layer, workflows, the MCP server, the command line, importers, a doctor and agent instructions. Not yet: a UI, connectors (Telegram, Cliq), plugins, session hooks, sprints. It is not on PyPI yet and has no licence chosen, so it is for trying out, not for depending on. See [what is not there yet](#what-is-not-there-yet).

## Quick start (about ten minutes)

You need Python 3.11 or newer and [uv](https://docs.astral.sh/uv/getting-started/installation/).

**1. Install**

```sh
uv tool install "keelhq[mcp] @ git+https://github.com/Eganathan/keel.git"
keel --version
```

To update later, run the same command with `--force`. To try it without installing, put `uvx --from "keelhq[mcp] @ git+https://github.com/Eganathan/keel.git"` in front of any `keel` command below.

**2. Create a workspace in your project**

```sh
cd your-project
keel init --preset tracker
```

This makes a hidden `.keel/` folder (so your project's own folders stay what people see) with todos, RCAs, releases, a changelog, projects and docs, and the workflows that go with them. Commit `.keel/` to git; its `local/` folder (the audit log) is git-ignored already.

**3. Try it by hand**

```sh
keel add todos first-todo --title "Try Keel" --description "Add one todo and move it along."
keel move todos first-todo in-progress
keel list todos
keel search keel
keel briefing               # what is in flight, per project
keel doctor                 # checks every file; "0 errors, 0 warnings" is what you want
```

**4. Connect an AI agent**

For Claude Code (use the absolute path of your project's `.keel` folder):

```sh
claude mcp add keel -- keel mcp --workspace /absolute/path/to/your-project/.keel
```

Add `--read-only` after `keel mcp` if the agent should only read and search. Codex, Gemini CLI and others read MCP servers from their own settings: the command to register is `keel mcp --workspace /absolute/path/to/your-project/.keel`; check each tool's current documentation for where it goes.

**5. Tell the agent how to use it**

```sh
keel init-agent --write skill        # Claude Code skills: how to use Keel, and how to onboard a folder
keel init-agent --write agents-md    # a marked block in AGENTS.md (Codex and others)
keel init-agent --write all          # both of those
keel init-agent --write hooks        # session start: Claude Code runs the briefing for you
```

The `hooks` option adds one `SessionStart` hook to `.claude/settings.json` (keeping everything else in the file, and refusing a file it cannot read) that runs `keel briefing --hook`, so every session starts with what is in flight, each project's git branch and uncommitted files, and the workspace's health, without the agent having to remember to ask. It needs `keel` on your PATH (`uv tool install` puts it there) and is the only option that touches settings, which is why `all` does not include it. Without `--write` the command only prints the text. The instructions are generated from the tool specs, so they always match the tools, and rerunning replaces only the marked block in `AGENTS.md`.

**6. Ask the agent**

Start your agent in the project and try: "what is open in this project?", "add a todo to fix the login retry, high priority", "move fix-login to testing". The agent calls `briefing` first, then searches, then changes things; a move that breaks a rule is refused with the reason, and every change is recorded in `.keel/local/audit.jsonl`.

## One command center for many projects

Keel is built for a single folder that holds several projects, the way a team or one person keeps one place above many repositories. Put the workspace at that folder and start your agent there:

```
my-command-center/         <- run Claude Code here; this folder holds .keel/
  .keel/                   <- todos, RCAs, releases, docs, accounts for every project
  android/                 <- a project (its own git repo, if you like)
  blog/
  project2/
```

Register each project once, with its folder, then tag its work with `project`:

```sh
keel add projects android --title "Android app" --description "The Android client." --path android
keel add todos fix-login --title "Fix login" --description "Fails on retry." --field project=android
keel briefing --project android   # that project's work, what is unassigned, and every project's counts
keel briefing --all               # the whole command center
keel search login --project android
```

An item belongs to a project through its `project` field, or because its `path` lies inside the project's folder (so a doc under `android/` belongs to android without any field). In the agent, the same is `briefing`, `list_items` and `search` with `project`. Started inside a project folder (say `android/app`), `briefing` focuses on that project by itself; started at the hub it shows everything, and the agent narrows down when you say "work on android". Keep work for different companies in separate workspaces: Keel never reads across them.

## Onboarding: the first time, and every time after

The first session in a folder is for teaching Keel what is there, so later sessions start informed.

```sh
keel discover            # a dry run: lists the project folders (git repositories or folders with a build file)
keel discover --apply    # registers them in the projects collection
```

`discover` is a plain scan, with no AI: it reads the git branch and remote (credentials are stripped), guesses the stack from files such as `build.gradle`, `package.json` or `pyproject.toml`, and takes the description from the README. It looks two folders down and skips hidden and dependency folders.

The reading is the agent's job. With the session hook installed, the briefing says when onboarding is pending: folders not yet registered, projects with no docs, or docs gone stale. The agent then offers to follow the `keel-onboard` skill (the same steps are in the `AGENTS.md` block for other agents), and after you agree it:

1. registers the projects you confirm,
2. reads each project and writes `structure.md`, `architecture.md`, `conventions.md` and `commands.md` under `.keel/docs/<project>/`, plus `.keel/docs/hub/structure.md` for the folder above the projects,
3. registers each file as a docs item with the paths it `watches`, and calls `mark_verified`, which records the commit it is true as of.

From then on the briefing flags a doc as stale when a commit touched one of its watched paths after that commit, and the agent refreshes it from the git history and verifies it again. Nothing in a project's own source is ever changed. Workspaces made before this feature get the new docs fields with `keel preset tracker`.

## Bring in what you already have

Importers never write unless you pass `--apply`, never overwrite unless you pass `--overwrite`, and give each item an id derived from its content, so running one twice changes nothing.

```sh
keel import checklist backlog.md --collection todos --project blog     # "- [ ]" / "- [x]" bullets
keel import docs notes/ --collection docs --root . --tag notes          # one item per Markdown file
keel import json projects.json --collection projects --id-key id --title-key name --field stack
```

Run without `--apply` first: it prints what would be created. Then run `keel doctor`. Anything specific to your folder layout belongs in a small script that calls these commands, not in Keel.

## Make it yours: your own categories

A collection is a folder with a `collection.json`. Create `.keel/collections/test-accounts/collection.json`:

```json
{
  "schema_version": 0,
  "id": "test-accounts",
  "title": "Test accounts",
  "description": "Accounts used by tests and demos. Passwords are references, never values.",
  "view": "table",
  "sensitive": true,
  "fields": [
    { "name": "email", "label": "Email", "type": "text", "required": true },
    { "name": "password", "label": "Password", "type": "secret" }
  ]
}
```

Field types: `text`, `url`, `number`, `date`, `tags`, `path`, `secret`. Then add items (an agent can add collections too, with the `add_collection` tool):

```sh
keel add test-accounts staging-admin --title "Staging admin" --description "Admin of staging." \
  --field email=qa@example.com --secret password=env:STAGING_PW
```

**Secrets are never stored.** A secret field holds only a reference (`env:STAGING_PW`); the value stays in your environment or `.env`. Agents see `••••`, and every tool result and error is scrubbed of any referenced value. `"sensitive": true` masks every field of the collection. Items can have sub-items (`--parent`), links (`--url`) and a file they describe (`--path`). To give a collection a lifecycle, add a workflow (see `.keel/workflows/` after `init --preset tracker` for examples, and [`spec/`](spec/README.md) for the format).

## What an agent can and cannot do

- It can read, search, add, update and move items, and run the doctor.
- It cannot delete: there is no delete tool. It retires an item by moving it to a final state; `keel delete` is yours.
- It cannot see a secret value, and cannot change state without passing the workflow's rules.
- Every write is audited (tool, target, outcome, never a value). `--read-only` removes the write tools entirely.

The fourteen tools are defined in [`spec/mcp/`](spec/mcp/): `briefing`, `discover`, `get_context`, `list_collections`, `list_workflows`, `list_items`, `get_item`, `search`, `doctor`, `add_collection`, `add_item`, `update_item`, `move_item`, `mark_verified`.

## Commands

| Command | What it does |
|---|---|
| `keel init [--preset tracker]` | create a workspace (default folder `.keel`) |
| `keel context` / `collections` | what the workspace holds |
| `keel briefing [--project P \| --all]` | what is in flight, for a project or the whole workspace, and what onboarding is pending |
| `keel discover [--apply]` | find the project folders and register them |
| `keel preset tracker` | install or update the tracker preset in an existing workspace |
| `keel list <collection> [--state S] [--project P]` / `show <collection> <id>` / `search <words> [--project P]` | read |
| `keel add` / `keel move <collection> <id> <state>` | write; the same checks as the agent's tools |
| `keel delete <collection> <id>` | people only; asks, or needs `--yes` outside a terminal |
| `keel import checklist\|docs\|json` | bring existing files in |
| `keel doctor [--strict]` | check every file; exit 1 on errors |
| `keel init-agent [--write skill\|agents-md\|all]` | agent instructions |
| `keel mcp [--read-only]` | the MCP server on stdio |

Every command finds the workspace from any folder inside the project; `-w PATH` or `KEEL_WORKSPACE` overrides. `--json` prints JSON.

## What is not there yet

Be clear about the gap between this and a full project command centre:

- **Only Claude Code gets a hook.** `--write hooks` is for Claude Code's `SessionStart`; for other agents the `AGENTS.md` block tells the agent to call `briefing` first, which is less reliable than a hook.
- **No hooks or slash commands.** Keel does not install session-start or after-edit hooks, or commands like `/daily`. The plan is to offer them as opt-in generated files, like `init-agent`.
- **No UI, connectors or plugins**, no sprints with carry-over, no OS keychain for secrets (`env:` only).
- **The doctor only reads.** It reports problems; it does not repair them.

## Design and principles

- **Spec first.** The JSON Schemas in [`spec/`](spec/README.md) are the product; the Python code implements them, and contract tests keep the two together. Another implementation could follow.
- **Two layers.** An installed core and your workspace (data, config). Customising never means editing the core.
- **Flexible at the edges.** A few building blocks (collections, workflows, rules, tools); everything else is data.
- **Safe by default.** Secrets are references; agents cannot delete; writes are audited.

The full design, including parts not built yet, is in [`docs/design.md`](docs/design.md).

| | Milestone |
|---|---|
| M0 | Repository scaffold, CI, secret scan, schemas, contract tests (done) |
| M1 | Data layer, collections, items, sub-items, secrets, search, workflows and rules (done; sprints later) |
| M2 | MCP server: generic tools, safety tiers, audit log (done) |
| M3 | Doctor (file checks done; probes, drift check and repairs later) |
| M4 | CLI, importers, presets, agent instructions (first version done) |
| M5 | Minimal UI on the same core |

## Develop

Requires Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
bash scripts/check_secrets.sh
```

Read [`AGENTS.md`](AGENTS.md) and [`CONTRIBUTING.md`](CONTRIBUTING.md) first: the specification changes together with its example and its contract test. Licence: not chosen yet.
