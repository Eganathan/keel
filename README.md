# Keel

A solid base for agent-ready project workspaces. Keel gives a team one standard place for what it tracks (todos, root-cause analyses, releases, docs, links, scripts, projects, notes, and any category you define), an MCP server so AI agents such as Claude, Codex or Gemini CLI can read and update it, and a `doctor` that keeps it healthy.

**Status: M1b, data layer and workflows.** A Python library only; no command line, MCP server or UI yet. The specification and the contract tests come first; the code that satisfies them follows milestone by milestone. Licence: not chosen yet. Do not publish.

## What works today

A Python API for a workspace of collections and items (`keel.store.Workspace`, `keel.search.search`) with schema validation, secret references, masked search results, and workflows whose moves are checked against rules (`Workspace.move`, `keel.presets.install_tracker`), plus the command `keel --version`. No CLI commands, MCP server or UI yet. The README stays short on purpose: it describes what exists, not what is planned, so it never promises something the code does not do. The full design, written ahead of the code, is in [`docs/design.md`](docs/design.md). The contract is in [`spec/`](spec/README.md).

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
| M2 | MCP server: generic read and write tools, safety tiers and guards |
| M3 | `keel doctor`: schema checks, route and tool probes, drift check, repairs with rollback |
| M4 | CLI: `keel init`, presets |
| M5 | Minimal UI on the same core |

Nothing after M0 starts before the contract tests of the milestone before it pass.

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
