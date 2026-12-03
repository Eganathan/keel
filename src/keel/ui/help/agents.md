# Agents

Keel gives an AI agent three things: tools, instructions, and a session hook.

## Tools (MCP)

Agents reach Keel through an MCP server, `keel mcp`. It offers tools to read and search, add and update items, move them through a workflow, run the doctor, make PDF reports and, if you set it up, send messages. There is no delete tool: an agent retires an item by moving it to a final state, and deleting stays yours.

Register the server once with the command on the Setup page. Add `--read-only` to the command if the agent should only read.

## Instructions

Setup can write two Claude Code skills (how to use Keel, and how to onboard a folder) and a marked block in `AGENTS.md` for Codex and other agents. They are generated from the tool list, so they cannot drift from the tools.

## The session-start hook

The hook runs `keel briefing --hook` when a Claude Code session starts, so the agent begins knowing what is in flight, each project's branch and uncommitted files, and whether onboarding or doc refreshes are pending. It needs `keel` on your PATH. It is the only thing Setup writes into `.claude/settings.json`, and it keeps everything else in that file.
