"""The "To verify" section: read from the builder's answer, and only ever a page of this machine is opened."""

from __future__ import annotations

from pathlib import Path

from keel import to_verify

REPLY = """Did it.

## To verify
**RUN:** `hugo server --port {port}`
- OPEN: http://localhost:1313/diagram/#style=circuit
```sh
# not a heading
```
### Then
Paste the sample.

## Not done
Nothing."""


def test_the_section_is_read_up_to_the_next_heading_of_its_rank() -> None:
    text = to_verify.section(REPLY)
    assert "# not a heading" in text and "Paste the sample." in text and "Not done" not in text
    assert to_verify.run_command(text) == "hugo server --port {port}"
    assert to_verify.path_of(text) == "/diagram/#style=circuit"
    assert (
        to_verify.joined("http://localhost:9/", text) == "http://localhost:9/diagram/#style=circuit"
    )
    assert to_verify.section("no steps here") == ""


def test_a_screen_named_in_words_is_not_a_page() -> None:
    assert to_verify.path_of("OPEN: the Settings screen") == ""
    assert to_verify.check("p", Path("."), {}, "OPEN: the Settings screen") == ""


def test_a_live_address_is_refused(tmp_path: Path) -> None:
    said = to_verify.check("p", tmp_path, {}, "OPEN: https://tools.example.com/diagram/")
    assert "not pushed" in said


def test_a_page_is_opened_on_this_machine(tmp_path: Path) -> None:
    assert (
        to_verify.check("p", tmp_path, {}, "OPEN: /") == ""
    )  # nothing Keel can serve: nothing to say
    (tmp_path / "index.html").write_text("hi")
    assert to_verify.check("p", tmp_path, {}, "OPEN: /") == ""
    assert "404" in to_verify.check("p", tmp_path, {}, "OPEN: /nowhere/")


def test_a_file_of_the_project_named_as_the_page_is_read_as_its_path(tmp_path: Path) -> None:
    reply = f"## To verify\nRUN: open {tmp_path}/index.html\nOPEN: `{tmp_path}/index.html`\n"
    text = to_verify.section(reply, tmp_path)
    assert to_verify.path_of(text) == "/index.html"
    assert f"RUN: open {tmp_path}/index.html" in text  # a command keeps its real file
    other = to_verify.section(f"## To verify\n- **OPEN:** file://{tmp_path}/a/b.html", tmp_path)
    assert to_verify.path_of(other) == "/a/b.html"


def test_the_checker_is_never_told_to_do_what_it_may_not() -> None:
    told = " ".join(to_verify.FOLLOW.split())
    assert "do not start a server" in told and "never stop to ask the owner" in told
