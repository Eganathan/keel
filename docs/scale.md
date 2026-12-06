# How Keel behaves on a big workspace

Measured with `uv run python scripts/scale_check.py 1000 3` (1,000 todos across 8 projects and 3 MB of Markdown memos, about
1,300 files under `.keel/`, on a laptop). The script builds throwaway made-up data, so you can run it yourself and compare.
Times are the best of three, in milliseconds.

| Operation | Before the speed-ups | 0.1.0a3 |
|---|---|---|
| list todos (default, 50 rows) | 54 | 12 |
| search (words in memos) | 67 | 18 |
| add an item | 121 | 29 |
| briefing (whole workspace) | 748 | 190 |
| doctor | 266 | 123 |
| get one item | 1 | 1 |

Git stays quiet: moving one item and editing another changes exactly two files, one line each.

## Why it is fast enough, and where it would stop being

Items are one small file each, so a change touches one file and a diff is readable. Reads remember what they already read, by
the file's modified time, size and inode, so only files that changed are read again. A briefing reads every item once and
runs the doctor once, which is the part that grows with the workspace (about 0.2 ms per item).

Past a few thousand items the briefing and the doctor would be the first to feel slow. If you get there, tell us: the next step
is an index file kept next to the items, which is a format-compatible addition (see `stability.md`).
