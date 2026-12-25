---
title: Finish notice
description: Shows a notification on this computer when Claude Code finishes answering.
tier: read
run: notice.py
tests: tests.json
timeout: 10
on: claude:stop
---
This runs by itself when Claude Code stops; nobody calls it. It uses `osascript` on macOS and `notify-send` on Linux, sends
nothing off the machine, and does nothing where neither is there.
