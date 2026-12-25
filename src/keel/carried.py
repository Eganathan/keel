"""Whether a workspace's `local/` folder came with the repository. What is in it (approvals, connector settings) is
this machine's word, so a folder that git tracks, and that a clone would bring along, is not believed."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from keel.gitinfo import run_git

WHY = (
    "git tracks this workspace's local/ folder, so its settings and approvals may be someone else's and are not "
    "used. Take it out with `git rm -r -f .keel/local`, which deletes it, then set them again"
)


@lru_cache(maxsize=64)
def carried(root: Path) -> bool:
    if not (root / "local").is_dir():
        return False
    return bool(run_git(root, "ls-files", "--", "local"))
