"""The small process that stands between Keel and a script that keeps running: it waits for the script and records how
it ended, so the answer is there whether or not whoever started it is still around. Run as
`python -m keel.runner <exit-file> <lock-fd> <command...>`, in its own session (see `keel.runs`).

It and every process the script starts hold the run's lock file open, which is how Keel knows the run is alive."""

from __future__ import annotations

import datetime
import json
import signal
import subprocess
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    exit_file, lock, command = Path(argv[0]), int(argv[1]), argv[2:]
    for name in ("SIGTERM", "SIGINT", "SIGHUP"):
        number = getattr(signal, name, None)
        if number is not None:  # stay to record the end; the script gets the default again
            signal.signal(number, lambda *_: None)
    try:
        code = subprocess.Popen(command, pass_fds=(lock,)).wait()  # noqa: S603 - an approved script
    except OSError as error:
        print(f"could not start: {error.strerror or error}", flush=True)
        code = 127
    ended = datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")
    temporary = exit_file.with_name(f".{exit_file.name}.tmp")
    temporary.write_text(json.dumps({"exit_code": code, "ended": ended}), encoding="utf-8")
    temporary.replace(exit_file)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
