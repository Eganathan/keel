from __future__ import annotations

import pytest

from keel import __version__
from keel.cli import main


def test_version_is_defined() -> None:
    assert __version__


def test_cli_version_flag_exits_cleanly(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert __version__ in capsys.readouterr().out
