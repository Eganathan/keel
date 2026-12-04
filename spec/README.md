# Keel specification (v0, draft)

The schemas here are the contract. Code implements them; contract tests in `tests/contracts/` check them.

| File | What it defines |
|---|---|
| `schemas/collection.schema.json` | A user-defined category: title, description, optional fields, view, sensitivity |
| `schemas/item.schema.json` | An entry of a collection, sub-items by `parent`, secret fields as references |
| `schemas/config.schema.json` | Workspace configuration: projects, modules, connectors, safety policy |
| `schemas/workflow.schema.json` | States, allowed moves and the rules (`require_field`, `require_related`, `require_verified`) a move must satisfy |
| `schemas/tool.schema.json` | One MCP tool: name, agent-facing description, tier, hints and input schema |
| `mcp/*.json` | The tools of the MCP server (the server registers its tools from these files) |
| `examples/` | Valid and invalid documents the tests use. Fake data only. |

## Conventions

- Every document has `schema_version` (0 for now; it changes only with a migration).
- Every collection and item has a `title` and a `description`: agents read them to find and reuse things.
- `state_since` on an item is the day it entered its current state. Keel sets it on creation and on every move; nobody writes it by hand. The `retention_days` config setting (default 90) says how long finished work stays in `now` before it overflows into the changelog.
- A secret is `{"secret_ref": "env:NAME"}` or `{"secret_ref": "keychain:NAME"}`. Never a value.
- Schema ids use the `urn:keel:spec:` prefix and are versioned.

## To come (by milestone)

- Daily focus with carry-over, and a `confirm` tool (move changelog rows to live).
- M3: doctor check catalogue and the module contract (`check()`, `repair()`).
