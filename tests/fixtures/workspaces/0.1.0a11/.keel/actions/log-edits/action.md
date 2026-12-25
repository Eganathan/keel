---
title: Log edits
description: Keeps a list of the files Claude Code changed, in local/edits.log in this workspace.
tier: write
run: log.py
tests: tests.json
timeout: 5
on: claude:post_tool_use
match: tool=Edit|Write|MultiEdit|NotebookEdit
---
This runs by itself after Claude Code edits or writes a file; nobody calls it. One line per change (time, tool, path) goes to
`local/edits.log`, which stays on this machine. The file's content is never kept.
