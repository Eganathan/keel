"""The small frontmatter format shared by modes and actions: a `---` block of `key: value` lines, then Markdown.

A list is `a, b` on one line or `- item` lines below the key. Comments (`#`) and blank lines are skipped. It is not
YAML, on purpose: nothing here can run, anchor, tag or nest, so a file an agent wrote is as safe to read as plain text."""

from __future__ import annotations

from typing import Any

from keel.errors import ValidationError


def split(text: str, what: str = "file") -> tuple[dict[str, Any], str]:
    """The frontmatter values and the body of `text`. `what` names the kind of file in error messages."""
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise ValidationError(f"a {what} starts with a --- frontmatter block")
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ValidationError(f"the frontmatter of a {what} is not closed with ---") from None
    values: dict[str, Any] = {}
    key: str | None = None
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if key is not None and line.lstrip().startswith("- "):
            values.setdefault(key, [])
            if isinstance(values[key], list):
                values[key].append(line.lstrip()[2:].strip())
            continue
        name, sep, value = line.partition(":")
        if not sep or not name.strip() or name.startswith((" ", "\t")):
            raise ValidationError(
                f"a frontmatter line must look like key: value ({line.strip()!r})"
            )
        key = name.strip().lower()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = value[1:-1]
        values[key] = value if value else []
    return values, "\n".join(lines[end + 1 :]).strip("\n")


def as_list(value: Any) -> tuple[str, ...]:
    """A frontmatter list: `a, b` or `[a, b]` on one line, or the `- item` lines already gathered."""
    if isinstance(value, str):
        value = value.strip("[]").split(",")
    return tuple(str(v).strip() for v in value if str(v).strip())


def as_text(values: dict[str, Any], key: str) -> str:
    value = values.get(key, "")
    return " ".join(value).strip() if isinstance(value, list) else str(value).strip()
