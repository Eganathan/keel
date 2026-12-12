# `keel edit`: many file changes in one shell call

Status: tried and removed. The spike below found it no cheaper, so the code was not kept; this note records the idea and the result.

## Why
Agents spend turns and tokens on shell mechanics: `cat` to read, `sed -i` or a heredoc to change, quoting fixes, a re-read to check, then the same again for the next file. One command that applies a whole change, all or nothing, with a preview, costs one turn and cannot half-apply.

## What it is not
Not a new MCP tool (every tool definition is loaded into every session) and not a new syntax (models would have to learn it, which is the "training the model" problem). It is a command an agent already can run from Bash, reading a patch format models already write: the `apply_patch` envelope.

## The format
```
*** Begin Patch
*** Update File: src/app.py
@@ def total(items):
 context line kept
-line removed
+line added
 context line kept
*** Add File: notes/new.txt
+first line
+second line
*** Delete File: old/unused.py
*** Update File: a.py
*** Move to: b.py
*** End Patch
```
- A hunk is lines starting with a space (kept), `-` (removed) or `+` (added). There are no line numbers: the kept and removed lines are found in the file, so a change made against a file that has since moved on is refused instead of landing in the wrong place.
- The text to find must occur once. If it occurs more than once, the `@@ text` line narrows it (the first match after a line containing that text); if that is still not one place, the patch is refused and says how many matches there were.
- `Move to` renames the file (after any hunks of that section are applied). `Add File` fails if the file exists. `Delete File` fails if it does not.
- Operations run in order on an in-memory copy, so a later one sees an earlier one's result.

## Rules
- All or nothing: every operation is checked and every result computed before the first write; if a write then fails, the files already written are put back.
- Paths are relative to the project folder (the current folder, or `--root`). Absolute paths, `..`, and anything that resolves outside it (symlinks included) are refused.
- Never touched: `.git/`, `.keel/` (Keel's data goes through Keel's own commands), `.env`, `.env.*`, and key files (`*.pem`, `*.key`, `id_rsa*`, `id_ed25519*`).
- A file's own line ending (LF or CRLF) and its final newline are kept.

## Command
`keel edit [FILE]` reads the patch from FILE or, with no file or `-`, from stdin. `--dry-run` prints the diff and writes nothing. `--root DIR` sets the project folder. The summary lists each file as `updated`, `added`, `deleted` or `moved` with its lines added and removed. It needs no Keel workspace.

## Spike (decides whether this stays)
Same small tasks, a fresh headless agent each time, plain shell versus shell with `keel edit` mentioned in one line of the project's agent file. Compare turns, tokens and failed edits. If `keel edit` is not clearly cheaper, it is removed.

## Result (2026-12-12)
Task: rename a function across four files (code, tests, README) and add an optional argument with a test. A fresh headless Claude Code session each time, three runs per variant, all finished with no `price_total` left.

| Variant | Turns | Cost | Shell calls |
|---|---|---|---|
| Plain shell | 6, 6, 6 | $0.090 to $0.100 | 5 |
| One line in CLAUDE.md pointing at `keel edit` | 7, 7, 8 | $0.098 to $0.106 | 6 to 7 (2 were `keel edit`) |

The agent used `keel edit` when told it existed, but it still cost about one more turn and a few percent more. With the agent already chaining several edits into one shell call, there was nothing left to save on a task this size. Larger or messier changes were not tried, so this is not proof it never helps, only that it is not worth keeping for now.
