"""Marks that wrap code are drawn, not left as stars; code itself is never read as marks."""

from __future__ import annotations

from keel.minimd import to_html


def test_bold_and_links_may_hold_code() -> None:
    drawn = to_html("**tools (`sites/tools`): no.** and [the `x` page](https://example.com/x)")
    assert "<strong>tools (<code>sites/tools</code>): no.</strong>" in drawn
    assert '<a href="https://example.com/x">the <code>x</code> page</a>' in drawn
    assert "**" not in drawn


def test_what_is_inside_code_stays_as_written() -> None:
    drawn = to_html("`a ** b` and `<b>` and `[x](y)`")
    assert "<code>a ** b</code>" in drawn and "<code>&lt;b&gt;</code>" in drawn
    assert "<code>[x](y)</code>" in drawn and "<strong>" not in drawn


def test_code_in_a_links_address_cannot_leave_the_address() -> None:
    drawn = to_html('[x](https://example.com/`" id="task-approve" style="position:fixed`)')
    assert 'id="task-approve"' not in drawn and "<a " not in drawn
