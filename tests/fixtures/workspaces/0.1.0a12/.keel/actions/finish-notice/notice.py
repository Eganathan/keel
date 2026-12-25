"""Finish notice: a desktop notification when Claude Code stops. Nothing is sent off the machine."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

SHOW = 'display notification (item 1 of argv) with title "Keel"'


def main() -> None:
    document = json.load(sys.stdin)
    text = f"Claude Code finished in {Path(document['workspace']).parent.name}"
    # the text is passed as an argument, never put into a script or a shell line
    if shutil.which("osascript"):
        command = ["osascript", "-e", "on run argv", "-e", SHOW, "-e", "end run", text]
    elif shutil.which("notify-send"):
        command = ["notify-send", "Keel", text]
    else:
        command = []
    if command and os.environ.get("KEEL_CHECK") != "1":  # a check run shows nothing
        subprocess.run(command, capture_output=True, timeout=5, check=False)
    print(json.dumps({}))


if __name__ == "__main__":
    main()
