# What Keel assumes about Claude Code

Keel relies on how Claude Code behaves, and Claude Code changes often. This page lists each assumption, where it lives in the
code, and whether the official documentation says it.

**Checked on 2026-12-25** against the pages on <https://code.claude.com/docs/en/>. This is code read against documentation.
No Claude Code session was run for it, so nothing here says how your version behaves.

"Documented" means a page says it. "Not in the docs" means the pages linked here were searched and do not say it: treat it as
likely to break.

## Where it can bite

1. **Transcripts.** Keel reads Claude Code's session files. The docs call their format internal and subject to change.
2. **A guard that fails open.** If the guard hook times out, or `keel` is not found, Claude Code carries on with the call.
3. **Crew limits.** `--allowedTools` approves tools in advance. It does not limit them, and the owner's own allow rules still
   apply to a crew agent.
4. **Approval check.** `keel doctor` can report the MCP server as approved when Claude Code still holds it as pending.
5. **`CLAUDE_CONFIG_DIR`.** The Telegram hooks and commands ignore it.
6. **Subagents.** Hooks also run inside subagents, and the Telegram hooks do not check which agent they are in.
7. **Command names.** Some mode names are already Claude Code commands.

## Project MCP approval

Code: `wiring.py` (`mcp_approval`, `server_approval`, `wiring_problems`), `agents.py` (`apply_mcp_server`).
Docs: [MCP](https://code.claude.com/docs/en/mcp), [settings reference](https://code.claude.com/docs/en/settings-reference).

| Keel assumes | Docs say |
|---|---|
| A server in `.mcp.json` must be approved once in an interactive session. | Documented. `claude -p`, SDK and most cloud sessions connect it **without asking**. |
| The choice is in `enabledMcpjsonServers`, `enableAllProjectMcpServers` or `disabledMcpjsonServers`, and a rejection wins. | Documented. |
| `claude mcp reset-project-choices` forgets the choice. | Documented. |
| A server added with `claude mcp add` needs no approval. | Documented for local and user scope: approval is about `.mcp.json`. |
| Older versions kept the choice in `~/.claude.json` under `projects`. | Not in the docs. |

**Gap.** In a folder you have not trusted, Claude Code ignores approvals in the committed `.claude/settings.json`, and waits
for trust before using those in `.claude/settings.local.json`. Keel does not check trust, so it can say `approved` too early.
It also does not read managed settings.

## Session hooks and folder trust

Code: `agents.py` (`apply_session_hook`), `cli.py` (`_cmd_briefing`), `capture.py`.
Docs: [hooks](https://code.claude.com/docs/en/hooks), [permissions](https://code.claude.com/docs/en/permissions).

| Keel assumes | Docs say |
|---|---|
| `SessionStart` and `Stop` hooks in `.claude/settings.json` run. | Documented. Interactive sessions run no hook until you trust the folder; `claude -p` runs them without asking. |
| JSON with `hookSpecificOutput.additionalContext` reaches the model at session start. | Documented. Text over 10,000 characters is cut. Keel aims for about 1,200 tokens. |
| Hook input has `cwd`, `session_id`, `hook_event_name`; `Stop` also has `stop_hook_active` and `last_assistant_message`. | Documented. |
| `timeout` and `statusMessage` are accepted. | Documented. |

## The guard hook

Code: `guard.py` (`claude_decision`, `apply_claude_hook`), `guard_cli.py`. Docs: [hooks](https://code.claude.com/docs/en/hooks).

| Keel assumes | Docs say |
|---|---|
| A `PreToolUse` hook can answer `deny` or `ask` with a reason. | Documented. In `claude -p` with nobody to answer, `ask` denies the call. |
| The matcher `Bash\|Edit\|Write\|MultiEdit\|NotebookEdit` covers commands and edits. | A list of exact names is documented; a `Bash` matcher also runs for Monitor commands. `MultiEdit` is not in the tools reference. **`PowerShell` is not matched**, so the hook does not see PowerShell commands. |
| The hook stops the call. | Only when it answers in time. A timeout (Keel sets 10 s), a crash or a missing `keel` does **not** block. The docs offer `onFailure: "block"`; Keel does not set it. |

The git hooks that `keel guard` installs do not depend on Claude Code.

## Action hooks

Code: `hooks.py` (`claude_answer`, `sync_claude`, `command`), `hookfast.py`. This was being written while this page was, so
check it again. Docs: [hooks](https://code.claude.com/docs/en/hooks).

| Keel assumes | Docs say |
|---|---|
| Entries go in `.claude/settings.local.json`. | Documented as a hook location; see the note on where that file sits, below. |
| Approved actions can listen on `SessionStart`, `PreToolUse`, `PostToolUse`, `UserPromptSubmit`, `Stop` and `Notification`. | Documented. |
| `PreToolUse` takes `deny` and `additionalContext`; `Stop` and `UserPromptSubmit` take `decision: "block"`; `systemMessage` is shown to you. | Documented. |
| The command `<python> -P -m keel.hookfast claude <event> \|\| exit 0` fails open on purpose. | Shell form runs in `sh` or Git Bash. On Windows without Git Bash it runs in PowerShell, where the docs warn that hooks written for Bash can fail. |

## Telegram hooks

Code: `notify.py` (`install_hooks`, `_ping`, `ask_permission`, `deliver_midturn`), `hookfast.py`.
Docs: [hooks](https://code.claude.com/docs/en/hooks).

| Keel assumes | Docs say |
|---|---|
| `Stop`, `Notification`, `StopFailure`, `SessionEnd`, `PermissionRequest`, `UserPromptSubmit` and `PostToolUse` exist. | Documented. |
| A `Stop` hook may return `decision: "block"` with a reason, to hand a phone reply back. | Documented. Claude Code ends the turn after 8 such continuations in a row with no tool call. |
| `PermissionRequest` takes `decision.behavior` allow or deny. | Documented. |
| `PostToolUse` takes `additionalContext`, or `continue: false` with `stopReason`. | Documented. |
| A per-hook `timeout` lengthens `SessionEnd`. | Documented: up to 60 s; the default is 1.5 s. |
| A `StopFailure` payload containing "limit", "quota" or "rate" means a usage limit. | The docs give an `error` field with `rate_limit`. Keel searches the whole payload, so a path with "rate" in it also matches. |
| Running background work shows as files `claude-*/*/<session>/tasks/*.output` in the temp folder. | Not in the docs. `Stop` input has a documented `background_tasks` list, which Keel does not use. |
| A hook event belongs to the main conversation. | Not so: tool hooks also fire inside subagents, with `agent_id` set. Keel does not read it, so a phone message may go to a subagent. |

## Tool names and tool limits

Code: `modes.py` (`command_text`), `crew.py` (`command`), `chat.py` (`command`), `permissions.py`.
Docs: [skills](https://code.claude.com/docs/en/skills), [CLI reference](https://code.claude.com/docs/en/cli-reference),
[permissions](https://code.claude.com/docs/en/permissions).

| Keel assumes | Docs say |
|---|---|
| MCP tools are named `mcp__keel__<tool>`, and the rule `mcp__keel` covers them all. | Documented. |
| `.claude/commands/<id>.md` with `disallowed-tools` narrows a mode. | Documented. **It lasts for that turn only**: the next message has the tools back. |
| `--disallowedTools` removes or denies tools. | Documented. A scoped `Bash` rule matches the command as written, so it can be worded around. |
| `--allowedTools` approves tools in advance; `--tools` limits them. | Documented. |
| Rules like `Bash(git add:*)`, `Read(//path/**)` and `WebFetch(domain:example.com)`. | Documented. |

**Gap.** The chat passes `--setting-sources ""` to keep your settings out. The crew does not: your allow rules merge with
the crew's list and can widen what a role may run. Reading roles are held by deny rules for the edit tools, and Keel checks
`git status` afterwards.

**Names that collide.** Claude Code already has `/plan`, `/debug` and `/design`, and `/review` is an alias of its
`/code-review`. The docs say a project command can replace a built-in one in a local terminal session, but **not through an
alias**. So `/review` may run Claude Code's review, not Keel's mode. See
[commands](https://code.claude.com/docs/en/commands) and [skills](https://code.claude.com/docs/en/skills).

## MCP prompt names

Code: `mcp_server.py` (`on_list_prompts`), `modes.py` and `actions.py` (`prompt_name`). Docs:
[MCP prompts](https://code.claude.com/docs/en/mcp#use-mcp-prompts-as-commands).

The prompts `keel-start`, `mode-<id>` and `run-<id>` appear as `/keel:<name> (MCP)`, and `/mcp__keel__<name>` also runs them.
Documented. The docs say arguments are split by spaces; they do not say how several words reach a prompt with one argument,
such as `request`.

## `claude -p` and its stream

Code: `crew.py` (`command`, `run_claude`, `read_answer`, `_own_cost`, `limit_reset`), `crew_log.py` (`events`), `chat.py`.
Docs: [headless](https://code.claude.com/docs/en/headless), [SDK message types](https://code.claude.com/docs/en/agent-sdk/typescript),
[errors](https://code.claude.com/docs/en/errors), [cost tracking](https://code.claude.com/docs/en/agent-sdk/cost-tracking).

| Keel assumes | Docs say |
|---|---|
| The flags `-p`, `--output-format stream-json`, `--verbose`, `--permission-mode`, `--model`, `--resume`, `--add-dir`, `--settings`, `--strict-mcp-config`, `--mcp-config`, `--max-budget-usd`. | Documented. |
| `--setting-sources ""` loads no settings file. | The flag is documented with `user`, `project`, `local`. An empty value is not in the docs. |
| One JSON object per line; `assistant` lines hold `message.content` with `text` and `tool_use`; a `result` line holds `result`, `session_id`, `total_cost_usd`, `usage`. | Documented as SDK message types. |
| A resumed session reports its total cost so far. | Documented; true from v2.1.277. Before that each run started at zero, and Keel may count too little. |
| `--max-budget-usd` counts only this run's spend. | Documented. |
| A missing session says `No conversation found`. | Documented. |
| A usage limit comes back as a short answer such as "You've hit your session limit · resets 3:45pm". | The message is documented. That it arrives as the `result` of a `-p` run is not. The older `Claude AI usage limit reached\|<time>` form is not in the docs. |

## Where settings live

Code: `wiring.py` (`_user_files`), `switches.py`, `permissions.py`, `notify.py` (`claude_settings_path`),
`notify_commands.py`, `actions.py` (`sync_commands`). Docs: [settings](https://code.claude.com/docs/en/settings),
[the .claude folder](https://code.claude.com/docs/en/claude-directory), [skills](https://code.claude.com/docs/en/skills).

| Keel assumes | Docs say |
|---|---|
| User settings are `~/.claude/settings.json`, project ones `.claude/settings.json` and `.claude/settings.local.json`; local wins over project, project over user. | Documented. |
| `CLAUDE_CONFIG_DIR` moves the user files, `.claude.json` included. | Documented. `wiring.py`, `switches.py` and `usage.py` follow it. `notify.py` and `notify_commands.py` use `~/.claude` regardless. |
| The local file sits in the folder that holds `.keel`. | In a git repository, Claude Code keeps it at the repository root (except on Windows and a few other cases). The two differ when `.keel` is in a subfolder of a repository. |
| `skillOverrides` switches a skill off. | Documented. |
| `.claude/commands/` and `.claude/skills/<name>/SKILL.md` become commands and skills. | Documented. Skills are the preferred form now; commands still work. |

## Transcripts

Code: `usage.py` (`transcripts`, `measure`), `notify.py` (`last_reply`, `turn_seconds`).
Docs: [sessions](https://code.claude.com/docs/en/sessions#where-transcripts-are-stored).

Keel assumes session files are at `<config>/projects/<folder name with symbols as ->/<session>.jsonl`. That location is
documented. What is inside each line is not: the page says the format is internal, changes between versions, and that scripts
which parse it can break on any release. The usage numbers in Keel depend on it.

## Checking this again

Read the linked pages again before a release that touches these files, change the date above, and run the interactive
checklist in [`CONTRIBUTING.md`](../CONTRIBUTING.md#releasing).
