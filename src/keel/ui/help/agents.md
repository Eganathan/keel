# Agents

Keel gives an AI agent three things: tools, instructions, and a session hook.

## Tools (MCP)

Agents reach Keel through an MCP server, `keel mcp`. It offers tools to read and search, add and update items, move them through a workflow, run the doctor, make PDF reports and, if you set it up, send messages. There is no delete tool: an agent retires an item by moving it to a final state, and deleting stays yours.

Register the server once with the command on the Setup page. Add `--read-only` to the command if the agent should only read.

## Instructions

Setup can write two Claude Code skills (how to use Keel, and how to onboard a folder) and a marked block in `AGENTS.md` for Codex and other agents. They are generated from the tool list, so they cannot drift from the tools.

## Actions and the Controls page

An **action** is a saved script. An agent can write one, and you can run it without an agent: on the **Controls** page, or with `keel run <id>`. One that keeps running, such as a local server, shows there with its log, an **Open** button for its address and **Stop** (`keel stop <id>` in a terminal). The same page switches actions and project skills off and on. What you switch off, an agent cannot switch back on.

## Modes

A mode is a named way of working (plan, review, audit, dev, release ...). The **Modes** page lists the built-in ones, yours and your forks; fork a built-in to change it, and see what changed if a new Keel improves the original. When an agent proposes a mode it waits on that page with **Approve**, **Edit** and **Reject**; nothing is active until you click. **Generate commands** writes Claude Code commands (`/review`) and an AGENTS.md section from the same definitions, previewing the files first. A mode can only narrow what an agent may do. Your files are never overwritten or deleted.

## The session-start hook

The hook runs `keel briefing --hook` when a Claude Code session starts, so the agent begins knowing what is in flight, each project's branch and uncommitted files, and whether onboarding or doc refreshes are pending. It needs `keel` on your PATH. It is the only thing Setup writes into `.claude/settings.json`, and it keeps everything else in that file.
