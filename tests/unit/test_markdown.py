from __future__ import annotations

from keel.minimd import to_html


def test_headings_paragraphs_and_inline_styles() -> None:
    html = to_html("# Title\n\nSome **bold**, *italic* and `code` text\nsecond line.\n")
    assert "<h1>Title</h1>" in html
    assert (
        "<p>Some <strong>bold</strong>, <em>italic</em> and <code>code</code> text second line.</p>"
        in html
    )


def test_lists_and_tables() -> None:
    html = to_html("- one\n- two\n\n1. first\n2. second\n\n| a | b |\n|---|---|\n| 1 | 2 |\n")
    assert "<ul><li>one</li><li>two</li></ul>" in html
    assert "<ol><li>first</li><li>second</li></ol>" in html
    assert "<table>" in html and "<th>a</th>" in html and "<td>2</td>" in html


def test_code_blocks_are_kept_literally_and_escaped() -> None:
    html = to_html("```\n<b>not bold</b> **nor this**\n```\n")
    assert "<pre><code>&lt;b&gt;not bold&lt;/b&gt; **nor this**\n</code></pre>" in html


def test_raw_html_and_script_are_escaped() -> None:
    html = to_html("<script>alert(1)</script>\n\n**<img src=x onerror=y>**")
    assert "<script>" not in html and "<img" not in html
    assert "&lt;script&gt;" in html


def test_only_http_links_become_links_and_images_are_never_loaded() -> None:
    html = to_html(
        "[ok](https://example.com/a) [bad](javascript:alert(1)) ![pic](https://example.com/x.png)"
    )
    assert '<a href="https://example.com/a">ok</a>' in html
    assert 'href="javascript' not in html
    assert "<img" not in html
