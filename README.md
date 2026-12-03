# Keel

A solid base for agent-ready project workspaces. Keel gives a team one standard place for what it tracks (todos, root-cause analyses, releases, docs, links, scripts, projects, notes, and any category you define), an MCP server so AI agents such as Claude, Codex or Gemini CLI can read and update it, and a `doctor` that keeps it healthy.

**Status: M2 plus a command line, importers and a first doctor.** No UI or connectors yet. The specification and the contract tests come first; the code that satisfies them follows milestone by milestone. Licence: not chosen yet. Do not publish.

## What works today

A Python API for a workspace of collections and items (`keel.store.Workspace`, `keel.search.search`) with schema validation, secret references, masked search results, and workflows whose moves are checked against rules (`Workspace.move`, `keel.presets.install_tracker`), an MCP server (`keel mcp`) that lets an AI agent read, search, add, update and move items, a command line (`keel init`, `context`, `list`, `show`, `search`, `add`, `move`, `delete`) and importers for Markdown checklists, Markdown folders and JSON lists. No CLI commands, MCP server or UI yet. The README stays short on purpose: it describes what exists, not what is planned, so it never promises something the code does not do. The full design, written ahead of the code, is in [`docs/design.md`](docs/design.md). The contract is in [`spec/`](spec/README.md).

## Principles

- **Spec first.** The JSON Schemas in `spec/` are the product. The code implements them. They are language neutral so another implementation can follow.
- **Two layers.** An installed, read-only core and a user workspace (data, config, plugins, overrides). Customising never means editing the core, which is what makes safe updates and self-repair possible.
- **Flexible at the edges.** A few building blocks (collections, workflows, rules, views, tools, connectors, plugins); everything else is data.
- **Secrets are references.** A secret field holds `env:NAME` or `keychain:NAME`, never a value. MCP tools use secrets inside the server and never return them to the model.
- **Safe by default.** Outbound and action tools are off or ask first. Plugins run out of process with declared permissions.

## Milestones

| | Goal |
|---|---|
| M0 | Repository scaffold, CI, secret scan, first schemas, contract tests (done) |
| M1a | Data layer: collections, items, sub-items, secret references, validation, search (done) |
| M1b | Workflows and rules; todos, RCAs, releases and a changelog built on them (done; sprints later) |
| M2 | MCP server: generic read and write tools, safety tiers and guards (done; no delete tool yet) |
| M3 | `keel doctor`: file checks (first version done, read-only); route and tool probes, drift check and repairs with rollback later |
| M4 | CLI: `keel init`, presets (first version done: init, read, add, move, delete, import) |
| M5 | Minimal UI on the same core |

Nothing after M0 starts before the contract tests of the milestone before it pass.

## Use from the command line

A workspace is an ordinary folder of small JSON files. By default it lives in a hidden `.keel/` folder at the project root, so a project's own folders stay what people see; every command finds it from any folder inside the project.

```sh
keel init --preset tracker           # creates .keel/ with todos, RCAs, releases, changelog, projects, docs
keel add todos fix-login --title "Fix login" --description "Login fails on retry." --field priority=high
keel move todos fix-login in-progress
keel list todos --state in-progress
keel search login
keel context                         # what the workspace holds
keel doctor                          # check the files; exit 1 on errors (--strict: on warnings too)
keel delete todos fix-login --yes    # people only: agents have no delete tool
```

Importers bring existing files in. They are read-only on the source, a dry run unless you pass `--apply`, never overwrite unless you pass `--overwrite`, and give each item an id derived from its content, so running one twice changes nothing:

```sh
keel import checklist backlog.md --collection todos --project blog     # "- [ ]" / "- [x]" bullets
keel import docs notes/ --collection docs --root . --tag notes          # one item per Markdown file
keel import json projects.json --collection projects --id-key id --title-key name --field stack
```

Anything specific to one person's folder layout belongs in a small script that calls these commands, not in Keel.

## Use with an AI agent

Install with the MCP extra and point the server at a workspace folder:

```sh
pip install 'keelhq[mcp]'
keel mcp --workspace /path/to/workspace            # all tools
keel mcp --workspace /path/to/workspace --read-only  # read and search only
```

In Claude Code: `claude mcp add keel -- keel mcp --workspace /path/to/workspace`. Tell the agent how to use it with `keel init-agent`: it prints instructions (generated from the tool specs, so they match the tools) and, with `--write skill`, writes a Claude Code skill to `.claude/skills/keel/SKILL.md`; with `--write agents-md` it puts a marked block into `AGENTS.md` (read by Codex and other agents), updating only that block on a rerun; `--write all` does both. Nothing is written unless you pass `--write`. Codex and Gemini CLI also read MCP servers from their own settings; check each tool's current documentation for the exact syntax.

The eleven tools (`spec/mcp/`): `get_context` (call it first), `list_collections`, `list_workflows`, `list_items`, `get_item`, `search`, `doctor` (read-only health check), and the write tools `add_collection`, `add_item`, `update_item`, `move_item`. Secret fields are always shown masked and are stored only as references. Every result and error is scrubbed of secret values, and each write call is recorded in `<workspace>/local/audit.jsonl` (tool, target, outcome, never a value). There is no delete tool yet: an agent can move an item to a final state, and deleting stays a person's action.

## Develop

Requires Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).

```sh
uv sync                      # create the environment
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest                # contract tests pass; M1 acceptance tests are expected failures
bash scripts/check_secrets.sh
uv run keel --version
```
