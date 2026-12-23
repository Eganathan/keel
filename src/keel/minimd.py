"""A small Markdown to HTML converter for reports: headings, paragraphs, lists, tables, quotes, code and the
usual inline styles. Everything is escaped, raw HTML is never passed through, only http(s) links become links,
and images are never loaded (their alt text is shown), so a report page can pull nothing from the network."""

from __future__ import annotations

import html
import re

_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s\x00]+)\)")  # no code span in an address
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(
    r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])|(?<![\w])_(?!\s)(.+?)(?<!\s)_(?![\w])"
)
_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_RULE = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_NUMBER = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_TABLE_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")


def _inline(text: str) -> str:
    code: list[str] = []

    def hold(
        found: re.Match[str],
    ) -> str:  # set aside, so marks may wrap it and none are read inside it
        code.append(f"<code>{html.escape(found[1])}</code>")
        return f"\x00{len(code) - 1}\x00"

    escaped = html.escape(re.sub(r"`([^`]+)`", hold, text.replace("\x00", "")))
    escaped = _IMAGE.sub(lambda m: m.group(1), escaped)
    escaped = _LINK.sub(lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', escaped)
    escaped = _BOLD.sub(r"<strong>\1</strong>", escaped)
    escaped = _ITALIC.sub(lambda m: f"<em>{m.group(1) or m.group(2)}</em>", escaped)
    return re.sub("\x00(\\d+)\x00", lambda m: code[int(m[1])], escaped)


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def to_html(markdown: str) -> str:
    lines = markdown.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            out.append("<p>" + _inline(" ".join(s.strip() for s in paragraph)) + "</p>")
            paragraph.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("```"):
            flush()
            code: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            out.append(
                "<pre><code>" + html.escape("\n".join(code) + "\n", quote=False) + "</code></pre>"
            )
            continue
        heading = _HEADING.match(line)
        if heading:
            flush()
            level = len(heading.group(1))
            out.append(f"<h{level}>{_inline(heading.group(2).strip())}</h{level}>")
        elif _RULE.match(line):
            flush()
            out.append("<hr>")
        elif (
            line.lstrip().startswith("|")
            and i + 1 < len(lines)
            and _TABLE_SEPARATOR.match(lines[i + 1])
        ):
            flush()
            head = "".join(f"<th>{_inline(c)}</th>" for c in _cells(line))
            rows: list[str] = []
            i += 2
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(
                    "<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in _cells(lines[i])) + "</tr>"
                )
                i += 1
            out.append(
                f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"
            )
            continue
        elif _BULLET.match(line) or _NUMBER.match(line):
            flush()
            pattern, tag = (_BULLET, "ul") if _BULLET.match(line) else (_NUMBER, "ol")
            items: list[str] = []
            while i < len(lines) and (match := pattern.match(lines[i])):
                items.append(f"<li>{_inline(match.group(1).strip())}</li>")
                i += 1
            out.append(f"<{tag}>{''.join(items)}</{tag}>")
            continue
        elif line.lstrip().startswith(">"):
            flush()
            quoted: list[str] = []
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                quoted.append(lines[i].lstrip()[1:].strip())
                i += 1
            out.append("<blockquote><p>" + _inline(" ".join(quoted)) + "</p></blockquote>")
            continue
        elif not line.strip():
            flush()
        else:
            paragraph.append(line)
        i += 1
    flush()
    return "\n".join(out)
