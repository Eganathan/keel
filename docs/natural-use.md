# Natural use: Keel should work without being told to

Status: built, except two items left on purpose (see the changelog under Unreleased). Built: automatic recording (`keel record --hook`), no second terminal for verify and for drafted actions, a quieter session start, a short tool list with `use_tool`, `add_workflow`, `draft_action` edits, `keel upgrade` for existing workspaces, and #60, #61, #62, #63, #64. Left: mirroring the agent's own todo list (the Stop hook already records the outcome, which is what the trial measured, so a second copy of the agent's list would be more machinery for the same result); permissions, mode drafts and delete stay a person's step because they grant power or hold a secret.

## The problem

People who moved from a plain `.ops/` folder to Keel said the folder felt natural: the agent used it without being asked, and nobody had to say "use this tool". With Keel it feels forced, "like training the model to use Keel". They did say Keel organised their scripts and actions better than before, so the value is real; the cost is in how it is used.

Two separate problems, planned separately:

- **A. Friction for the person**: steps that send them to another terminal (verification, approvals).
- **B. Friction for the agent**: the agent does not reach for Keel on its own, and pays more to use it than to read a file.

What was measured (0.1.0a6, fresh command-center workspace): the always-loaded text is now small (AGENTS.md block 1.5 KB, skill 2.5 KB, briefing 0.8 KB on an empty workspace; it was 9.4 KB, 7.7 KB and 3-4 KB in 0.1.0a2). The MCP tool list is 39 tools, about 41 KB (about 10k tokens if the client loads it all). Task cost with real agents has not been measured.

## Principles

1. **Automatic over instructed.** If Keel can learn something from a signal that already exists (a commit, a finished todo), the agent should not have to remember to record it.
2. **Meet the agent's habits.** Agents reach for files and the shell first. Keel should be reachable that way, not in competition with it.
3. **Nudge, do not block.** A reminder at the right moment is natural; a refusal is forcing.
4. **Trusted by default.** People who install Keel have chosen to trust it. No step should send a person to another terminal for something the agent can do.
5. **One source of truth, and lean.** Remove machinery rather than add settings.

## Track A: remove the gates

Remove the person-only steps. Each stays recorded in the audit log, and `.keel/` is in git, so undoing is `git checkout`.

| Today | After |
|---|---|
| `keel verify` is person-only, run in a terminal | The agent runs the item's `verify` command and records the result (`record_verification` exists). `require_verified` stays opt-in. |
| An action waits for a person to approve the hash of its files | `draft_action` saves a usable action. No approval hash, no "waiting" state, no doctor warnings about it. |
| `keel permissions add` asks at a terminal | Setup writes the rules Keel needs. |
| Mode drafts wait for approval | Drafts apply directly. |
| Delete outside a terminal needs `--yes` | No terminal requirement. |

Stays as it is: a secret is only ever `{"secret_ref": "env:NAME"}` (that protects data, not actions), and typing the Telegram bot token is a one-time step in setup, not a gate on the agent.

Effect on the spec: `action.schema.json` describes approval, so its text, the valid and invalid examples and the contract tests change in the same change (`AGENTS.md`). Old approval records in `local/` are ignored; no data migration.

Risk, stated plainly in the docs: an agent-written script runs without a person reading it first.

## Track B: make Keel natural for the agent

1. **Record automatically.** A hook reads signals that already exist and records the work: a commit or a finished todo in the agent's own todo list becomes a todo move and a changelog row. The agent does nothing extra. (This is the answer to "an agent finished two tasks and left Keel empty".)
2. **Mirror the agent's own habits.** When the agent updates its built-in todo list or writes a note, a hook copies it into Keel, so Keel stays current without a new habit.
3. **Fewer tools, named for intent.** Aim for about eight: what's next, start, note, done, add, search, run, and one for everything else. 39 tools in Keel's own vocabulary makes the agent guess, and it costs the tokens measured above. The long tail stays reachable through `find_tool`.
4. **Plain files stay readable.** The guide says reading an item file directly is fine and which commands are for writing, as asked in #33.
5. **Nudge, not enforce.** At the end of a turn, one line: "3 files changed in <project>, nothing recorded". This replaces the blocking hooks in #53.

## Baseline results (2026-12-10)

A tiny Python project, one ordinary bug-fix prompt that never mentions Keel, a fresh headless Claude Code session each time, three runs per variant. "Recorded" means a todo or changelog entry exists afterwards. All 12 runs fixed the bug correctly.

| Variant | Recorded | Agent Keel calls | Turns |
|---|---|---|---|
| Keel as shipped (pointer, skill, MCP tools, full briefing) | 0 of 3 | 0 | 8 |
| Plain `.ops/` folder, one line in `CLAUDE.md` | 3 of 3 | none (file edit) | 6-8 |
| Keel, short briefing and an end-of-turn reminder | 3 of 3 | 4 | 14 (about 40% more) |
| Keel, hook records automatically at stop | 3 of 3 | 0 | 8 |

What it says: instructions at the start of a session did not make the agent record work; a reminder at the end did, at a cost in turns; recording from a hook costs the agent nothing. A longer feature task (one run) also left Keel empty.

Follow-up runs, same method: a feature task (add `top_words`, tests, README), three runs each. Keel as shipped recorded 0 of 3, the plain folder 3 of 3, and the automatic hook 3 of 3 with no agent Keel calls. With session persistence on, the hook titled records from the real first prompt. A question-only task that changes nothing (three runs) produced no records, so there were no false positives. The hook also skips when the agent already recorded the work (checked by hand, not in an agent run).

Limits: three runs each, one small project, two task types. The control's `CLAUDE.md` said "keep them current", which is more direct than Keel's pointer. The reminder was a one-time block, the only way a headless run can be reached. The automatic hook was a scratch prototype (it titled records from the last assistant message; reading the first prompt from the transcript was not exercised). Not yet tried: a larger project, interactive sessions, other agents.

## How we will know it worked

A test with a fresh agent on a handful of ordinary tasks (fix a bug, add a page, finish a todo), with only the pointer-sized AGENTS.md block:

- Does it use Keel without being told?
- Is Keel's state correct afterwards (todo, changelog row)?
- Tokens and tool calls compared with the same tasks in a plain `.ops/` folder.

Track B is judged on that test, not on size alone.

## Order

1. Track A (clear, bounded, removes the complaint people raised).
2. The test above, to get a baseline for Track B.
3. Track B items 1 and 5 (automatic record and the nudge), then 3 (fewer tools), then 2 and 4.

## Open questions

- Which signals are reliable enough to record automatically without creating noise (a commit message, a branch name, the agent's todo list)?
- Can the tool list be cut to about eight without breaking existing agents and the `spec/mcp` contract? Likely needs old names kept as aliases for one release.
- Is `keel verify` the only gate people complained about, or also action approval?

## Related issues

#32, #33 (cost), #53 (enforcing hooks, to be reshaped as nudges), #62 and #64 (action and workflow authoring, affected by removing approval), #63 (claims across MCP and CLI).

## Short tool list, checked with real agents (2026-12-14)
Task: "set up an idea box: a collection called ideas with the states new, exploring, decided and dropped, then add one idea." Both fresh sessions (8 turns, about $0.11 each) found the hidden tools the intended way: `find_tool`, then `use_tool` for `add_workflow` and `add_collection`, then `add_item`. The workflow, the collection and the item were created correctly each time. One task, two runs: it shows the path works, not what it saves.
