"""Claude's replies are Markdown; Telegram shows Markdown literally. This turns the Markdown a reply uses into the few
HTML tags Telegram understands (bold, italic, strikethrough, code, code blocks, links), turns headings into bold lines,
bullets into dots and tables into aligned monospace blocks, and splits a long reply between blocks, never inside one.

Everything the author typed is escaped first, so a reply can never put a tag of its own into a message: only the tags
made here exist. If Telegram still refuses a message, the caller sends the plain version (`to_plain`)."""

from __future__ import annotations

import re

LIMIT = 3800  # Telegram allows 4096 characters; leave room for the header
_FENCE = re.compile(r"^```[^\n]*\n(.*?)^```[ \t]*$", re.S | re.M)
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _inline(text: str) -> str:
    """Bold, italic, strikethrough, code and links inside one line or paragraph."""
    codes: list[str] = []

    def hold(match: re.Match[str]) -> str:
        codes.append(f"<code>{escape(match.group(1))}</code>")
        return f"\x00{len(codes) - 1}\x00"

    text = re.sub(r"`([^`\n]+)`", hold, text)  # code first: nothing inside it is formatted
    links: list[str] = []

    def link(match: re.Match[str]) -> str:
        links.append(
            f'<a href="{escape(match.group(2)).replace(chr(34), "&quot;")}">{_inline(match.group(1))}</a>'
        )
        return f"\x01{len(links) - 1}\x01"

    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", link, text)
    text = escape(text)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: f"<b>{m.group(1) or m.group(2)}</b>", text)
    text = re.sub(r"~~(.+?)~~", r"<s>\1</s>", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", text)
    text = re.sub(r"(?<![\w_])_(?!\s)([^_\n]+?)(?<!\s)_(?![\w_])", r"<i>\1</i>", text)
    text = re.sub(r"\x01(\d+)\x01", lambda m: links[int(m.group(1))], text)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], text)


def _table(lines: list[str]) -> str:
    rows = [
        [c.strip() for c in line.strip().strip("|").split("|")]
        for line in lines
        if not _TABLE_SEP.match(line)
    ]
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    sizes = [max(len(r[i]) for r in rows) for i in range(width)]
    shown = ["  ".join(cell.ljust(sizes[i]) for i, cell in enumerate(r)).rstrip() for r in rows]
    shown.insert(1, "  ".join("-" * n for n in sizes))
    return "<pre>" + escape("\n".join(shown)) + "</pre>"


def _blocks(markdown: str) -> list[str]:
    """The reply as HTML blocks: paragraphs, lists, tables and code blocks, each already safe."""
    blocks: list[str] = []
    text = markdown.replace("\r\n", "\n").strip("\n")
    position = 0
    pieces: list[tuple[str, str]] = []
    for fence in _FENCE.finditer(text):
        pieces.append(("text", text[position : fence.start()]))
        pieces.append(("code", fence.group(1).rstrip("\n")))
        position = fence.end()
    pieces.append(("text", text[position:]))
    for kind, body in pieces:
        if kind == "code":
            blocks.append(f"<pre>{escape(body)}</pre>")
            continue
        for paragraph in re.split(r"\n\s*\n", body):
            lines = paragraph.strip("\n").split("\n")
            if not "".join(lines).strip():
                continue
            if len(lines) >= 2 and "|" in lines[0] and _TABLE_SEP.match(lines[1]):
                blocks.append(_table(lines))
                continue
            out: list[str] = []
            for line in lines:
                heading = re.match(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$", line)
                bullet = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
                if heading:
                    out.append(f"<b>{_inline(heading.group(1))}</b>")
                elif bullet:
                    out.append(f"{bullet.group(1)}• {_inline(bullet.group(2))}")
                else:
                    out.append(_inline(line))
            blocks.append("\n".join(out))
    return blocks


def _split_pre(block: str, limit: int) -> list[str]:
    """One code block longer than the limit becomes several, each closed."""
    inner = block.removeprefix("<pre>").removesuffix("</pre>")
    parts: list[str] = []
    current: list[str] = []
    size = 0
    for line in inner.split("\n"):
        if current and size + len(line) + 1 > limit - len("<pre></pre>"):
            parts.append("<pre>" + "\n".join(current) + "</pre>")
            current, size = [], 0
        current.append(line[: limit - 20])
        size += len(line) + 1
    parts.append("<pre>" + "\n".join(current) + "</pre>")
    return parts


def to_html(markdown: str, limit: int = LIMIT) -> list[str]:
    """The reply as one or more messages of Telegram HTML, each at most `limit` characters, split between blocks."""
    messages: list[str] = []
    current = ""
    for block in _blocks(markdown):
        pieces = (
            _split_pre(block, limit)
            if block.startswith("<pre>") and len(block) > limit
            else [block]
        )
        for piece in pieces:
            joined = piece if not current else current + "\n\n" + piece
            if current and len(joined) > limit:
                messages.append(current)
                current = piece
            else:
                current = joined
    if current.strip():
        messages.append(current)
    return messages


def to_plain(markdown: str) -> str:
    """The reply without Markdown markers, for when Telegram refuses the formatted message."""
    text = re.sub(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)", r"\1 (\2)", markdown)
    text = re.sub(r"```[^\n]*\n(.*?)```", r"\1", text, flags=re.S)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"~~(.+?)~~", r"\1", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    return re.sub(r"^\s{0,3}#{1,6}\s+", "", text, flags=re.M)
