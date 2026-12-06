---
title: Stacking guard
description: Warns before more work is started while two or more todos of the same project already wait in testing.
tier: read
run: guard.py
tests: tests.json
timeout: 5
on: before_move
match: collection=todos, to=in-progress
mode: advise
---
This listens by itself; nobody calls it. When a todo is about to move to `in-progress` and its project already has two or more
todos in `testing`, the move still goes ahead but the result carries the warning. Tell the user in one line and suggest
confirming or finishing what is waiting (`confirm` lists it).

To make it refuse instead, change `mode: advise` to `mode: block` (and approve it again: a changed file stops until approved).
