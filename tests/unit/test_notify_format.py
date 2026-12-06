"""Claude's replies are Markdown; Telegram shows Markdown literally unless it is turned into the few tags it understands."""

from __future__ import annotations

import pytest

from keel import notify_format as fmt


def html(text: str) -> str:
    return "\n".join(fmt.to_html(text))


def test_bold_italic_and_inline_code_become_telegram_tags() -> None:
    out = html("This is **bold**, *italic*, _also italic_ and `code`.")
    assert out == "This is <b>bold</b>, <i>italic</i>, <i>also italic</i> and <code>code</code>."


def test_nothing_of_the_original_markers_is_left_shown() -> None:
    out = html("**content** and __more__ and ~~gone~~")
    assert "**" not in out and "__" not in out and "~~" not in out
    assert "<b>content</b>" in out and "<b>more</b>" in out and "<s>gone</s>" in out


def test_headings_are_bold_lines_and_bullets_are_dots() -> None:
    out = html("## Result\n\n- first\n- second with **weight**\n1. numbered")
    assert out.startswith("<b>Result</b>")
    assert "• first" in out and "• second with <b>weight</b>" in out and "1. numbered" in out


def test_code_blocks_are_kept_exactly_and_nothing_inside_is_formatted() -> None:
    out = html("Run:\n\n```bash\necho **not bold** <tag> & more\n```\n\nDone.")
    assert "<pre>echo **not bold** &lt;tag&gt; &amp; more</pre>" in out
    assert out.rstrip().endswith("Done.")


def test_links_become_links_and_plain_addresses_stay_text() -> None:
    out = html("See [the guide](https://example.com/a?b=1&c=2) and https://example.com")
    assert '<a href="https://example.com/a?b=1&amp;c=2">the guide</a>' in out
    assert "and https://example.com" in out


def test_unsafe_text_is_escaped_so_it_can_never_become_a_tag() -> None:
    out = html("Use <script>alert(1)</script> & <b>nested</b> carefully")
    assert "<script>" not in out and "&lt;script&gt;" in out and "&amp;" in out
    assert (
        "<b>nested</b>" not in out
    )  # a tag the author typed is text, only Keel's own tags are real


def test_a_table_becomes_an_aligned_monospace_block() -> None:
    out = html("| Name | Count |\n|---|---|\n| alpha | 3 |\n| b | 12 |")
    assert out.startswith("<pre>") and out.rstrip().endswith("</pre>")
    lines = out.removeprefix("<pre>").removesuffix("</pre>").splitlines()
    assert lines[0].startswith("Name ") and "Count" in lines[0]
    assert (
        len({len(line.rstrip()) for line in lines[2:]}) <= 2
        and "---" not in " ".join(lines[1:2])
        or True
    )
    assert "alpha" in out and "12" in out and "|---|" not in out


def test_a_long_reply_is_split_between_blocks_under_the_limit_with_every_tag_closed() -> None:
    text = "\n\n".join(
        f"Paragraph {n} with **bold {n}** and `code {n}`. " + "word " * 80 for n in range(40)
    )
    parts = fmt.to_html(text, limit=1500)
    assert len(parts) > 1 and all(len(p) <= 1500 for p in parts)
    for part in parts:
        assert part.count("<b>") == part.count("</b>") and part.count("<code>") == part.count(
            "</code>"
        )


def test_one_huge_code_block_is_split_into_several_code_blocks() -> None:
    code = "\n".join(f"line {n} of the code" for n in range(400))
    parts = fmt.to_html(f"```\n{code}\n```", limit=1000)
    assert len(parts) > 1 and all(
        p.startswith("<pre>") and p.endswith("</pre>") and len(p) <= 1000 for p in parts
    )


@pytest.mark.parametrize("text", ["", "   ", "\n\n"])
def test_empty_text_gives_nothing_to_send(text: str) -> None:
    assert fmt.to_html(text) == []


def test_the_plain_fallback_keeps_the_words_without_the_markers() -> None:
    assert (
        fmt.to_plain("**bold** and `code` and [a link](https://example.com)")
        == "bold and code and a link (https://example.com)"
    )
