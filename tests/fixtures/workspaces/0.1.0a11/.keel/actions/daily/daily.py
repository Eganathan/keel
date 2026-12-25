"""Daily focus with carry-over. Reads the todos, keeps one small state file, prints today's focus.

Input (JSON on stdin): {"args": {"date": "YYYY-MM-DD", "project": "..."}, "workspace": "<path to .keel>"}.
Output (JSON on stdout): {"text": "...", "focus": [...], "stuck": [...], "suggested": [...]}.
"""

import datetime
import json
import os
import sys
from pathlib import Path

STUCK_AT = 5  # days carried before it is flagged
PULL = ("P0", "P1", "high")  # priorities pulled in on an empty day
SUGGEST = 5


def todos(workspace: Path, project: str | None) -> list[dict]:
    found = []
    for path in sorted((workspace / "collections" / "todos" / "items").glob("*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        if project is None or item.get("fields", {}).get("project") == project:
            found.append(item)
    return found


def main() -> None:
    document = json.load(sys.stdin)
    args = document.get("args", {})
    workspace = Path(document["workspace"])
    today = args.get("date") or datetime.date.today().isoformat()
    items = todos(workspace, args.get("project"))
    focus = [i for i in items if i.get("state") == "in-progress"]

    state_path = workspace / "local" / "daily-state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    previous = state.get("carried", {})
    if state.get("day") == today:
        carried = previous  # the same day again: nothing moves
    else:
        carried = {i["id"]: (previous[i["id"]] + 1 if i["id"] in previous else 0) for i in focus}
    if os.environ.get("KEEL_CHECK") != "1":  # a check run must not change the record
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({"day": today, "carried": carried}), encoding="utf-8")

    lines = [f"Focus for {today}"]
    stuck = []
    for item in focus:
        days = carried.get(item["id"], 0)
        mark = f" [x{days}]" if days else ""
        flag = ""
        if days >= STUCK_AT:
            flag = "  <- stuck: finish it, split it or put it back"
            stuck.append(item["id"])
        lines.append(f"  {item['id']}: {item['title']}{mark}{flag}")
    suggested = []
    if not focus:
        lines.append("  nothing is in progress")
        rank = {p: n for n, p in enumerate(PULL)}
        open_urgent = [
            i
            for i in items
            if i.get("state") == "open" and i.get("fields", {}).get("priority") in rank
        ]
        open_urgent.sort(key=lambda i: (rank[i["fields"]["priority"]], i["id"]))
        suggested = [i["id"] for i in open_urgent[:SUGGEST]]
        if suggested:
            lines.append("Suggested (open, highest priority first):")
            lines += [
                f"  {i['id']} [{i['fields']['priority']}]: {i['title']}"
                for i in open_urgent[:SUGGEST]
            ]
    print(
        json.dumps(
            {
                "text": "\n".join(lines),
                "focus": [i["id"] for i in focus],
                "stuck": stuck,
                "suggested": suggested,
            }
        )
    )


if __name__ == "__main__":
    main()
