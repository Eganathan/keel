---
title: Daily focus
description: Today's focus with carry-over. Lists what is in progress and for how many days each item has been carried, flags anything carried five days or more, and suggests open P0 and P1 todos when nothing is in progress.
tier: write
run: daily.py
args: date, project
tests: tests.json
timeout: 10
---
Run this first thing in the day (and whenever the user asks "what is my focus today").

1. Call `run_action` with id `daily` (add `project` to narrow it). Show the `text` it returns as it is.
2. Items marked `[x3]` have been in progress for three days in a row. At `x5` or more the action says **stuck**: ask the user
   whether to finish it, split it, or put it back to open. Do not decide for them.
3. When the action says it suggests todos, offer them; start one only after the user picks it (`start_item`).

The action keeps its own small record of who was in focus on which day in `local/daily-state.json`. Running it twice on the same
day changes nothing.
