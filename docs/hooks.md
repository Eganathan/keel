# Hooks

A hook is an action (a Markdown file and a script in `.keel/actions/`) with `on:`. It runs only as the files you
approved. Keel counts how often each ran, blocked and failed, and how long it took.

## Events

| `on:` | When |
| --- | --- |
| `before_move`, `after_move`, `after_add`, `after_update` | Keel items change |
| `session_start` | the briefing is made |
| `claude:session_start`, `claude:prompt_submit`, `claude:stop`, `claude:notification` | Claude Code's events |
| `claude:pre_tool_use`, `claude:post_tool_use` | around each tool call |
| `after_action:<id>` | another action succeeded (at most 3 steps in a chain) |

`match:` narrows it. On the two tool events: `tool=Edit|Write`, `path=src/*.py` (shell-style patterns).

`mode: block` can stop a `before_` move, `claude:pre_tool_use`, `claude:prompt_submit` and `claude:stop`. Everything
else only adds a message.

The script gets JSON on stdin with an `event` object. What is in it is data: never run it as a command. It may print
`{"message": "..."}`, or, to block, `{"block": true, "reason": "..."}`.

## Commands

```sh
keel actions add finish-notice       # also: log-edits, stacking-guard
keel actions new mine --on claude:post_tool_use
keel actions approve mine
keel hooks                           # the table
keel hooks test claude:stop          # what would run; nothing runs
keel hooks pause                     # every hook, this machine
keel hooks resume
```

The web page is Settings, Hooks.

## Claude Code

Approving a `claude:` hook writes one entry per event into the project's `.claude/settings.local.json`; it is this
machine's, like the approval. Restart Claude Code or open `/hooks` once. A hook fails open: an error or a timeout is
silence. Run `keel actions sync` if the Python that runs Keel has moved.

## A repository that carries `local/`

Approvals that git tracks are never used, and that file stays refused after it is untracked. Approve again.
