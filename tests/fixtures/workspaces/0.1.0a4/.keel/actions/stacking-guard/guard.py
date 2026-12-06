"""Stacking guard: count the project's todos waiting in testing and say so. Reads only."""

import json
import sys
from pathlib import Path

LIMIT = 2


def main() -> None:
    document = json.load(sys.stdin)
    event = document.get("event") or {}
    project = event.get("project")
    waiting = []
    items = Path(document["workspace"]) / "collections" / "todos" / "items"
    for path in sorted(items.glob("*.json")):
        item = json.loads(path.read_text(encoding="utf-8"))
        same = item.get("fields", {}).get("project") == project
        if item.get("state") == "testing" and same and item["id"] != event.get("id"):
            waiting.append(item["id"])
    if len(waiting) >= LIMIT:
        names = ", ".join(waiting[:5])
        print(
            json.dumps(
                {
                    "message": f"{len(waiting)} todos of {project or 'this project'} already wait in testing "
                    f"({names}): confirm or finish them before starting more.",
                    "block": True,
                    "reason": f"{len(waiting)} todos already wait in testing: {names}",
                }
            )
        )
    else:
        print(json.dumps({}))


if __name__ == "__main__":
    main()
