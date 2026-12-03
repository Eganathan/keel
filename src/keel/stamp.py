"""A version stamp for generated text, so Keel can tell what it wrote, whether a person has changed it since, and
whether Keel's own text has moved on.

The stamp is one comment line at the end of the text: `<!-- keel-asset v<version> sha <12 hex> -->`. The sha covers
everything above the line. It carries no path, name or address. Three questions are answered from it:

- *intact*: does the text above the stamp still hash to it, with nothing added below? If not, a person edited it, and Keel leaves it alone.
- *current*: does the stamp's sha equal the sha of what this Keel would generate now? If not, it is stale.
- *version*: which Keel wrote it, for messages. Two versions that generate the same text are both current.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from keel import __version__

_STAMP = re.compile(
    r"^<!-- keel-asset v(?P<version>\S+) sha (?P<sha>[0-9a-f]{12}) -->[ \t]*$", re.M
)


def content_sha(body: str) -> str:
    return hashlib.sha256(body.strip().encode("utf-8")).hexdigest()[:12]


def stamp(body: str) -> str:
    """`body` followed by its stamp line."""
    return f"{body.rstrip(chr(10))}\n\n<!-- keel-asset v{__version__} sha {content_sha(body)} -->\n"


@dataclass(frozen=True)
class Stamp:
    version: str
    sha: str
    body: str  # the text above the stamp line
    after: str = ""  # anything written after the stamp line

    @property
    def intact(self) -> bool:
        """True while the text above the stamp is as it was written and nothing was added below it."""
        return content_sha(self.body) == self.sha and not self.after.strip()


def read_stamp(text: str) -> Stamp | None:
    """The stamp at the end of `text`, or None when there is none."""
    found = list(_STAMP.finditer(text))
    if not found:
        return None
    last = found[-1]
    return Stamp(last["version"], last["sha"], text[: last.start()], text[last.end() :])
