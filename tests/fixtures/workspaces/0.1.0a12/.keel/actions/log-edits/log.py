"""Log edits: one line per file Claude Code changed. The path is kept, never the content."""

import datetime
import json
import os
import sys
from pathlib import Path

LIMIT = 1_000_000  # bytes; then the log starts again and the last one is kept beside it


def main() -> None:
    document = json.load(sys.stdin)
    event = document.get("event") or {}
    path = event.get("relative_path") or event.get("path")
    if path and os.environ.get("KEEL_CHECK") != "1":  # a check run writes nothing
        log = Path(document["workspace"]) / "local" / "edits.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        if log.is_file() and log.stat().st_size > LIMIT:
            log.replace(log.with_name("edits.log.1"))
        line = {
            "at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
            "tool": event.get("tool"),
            "path": path,
        }
        with log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")  # JSON, so a strange path cannot add lines
    print(json.dumps({}))


if __name__ == "__main__":
    main()
