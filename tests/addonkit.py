"""An add-on for github.com that is never run: tests say what it answers and see what it was asked."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from keel import addons, issues


def fake_host(monkeypatch: pytest.MonkeyPatch, start: dict[str, Any]) -> dict[str, Any]:
    fake: dict[str, Any] = {"asked": [], "error": "", **start}
    addon = addons.Addon("github", Path("unused"), title="GitHub", hosts=["github.com"])

    def ask(_addon: addons.Addon, call: str, args: dict[str, Any], _seconds: float) -> Any:
        fake["asked"].append((call, args))
        if fake["error"]:
            raise addons.AddonError(fake["error"])
        return fake["answer"]

    monkeypatch.setattr(issues, "hosts", lambda: {"github.com": addon})
    monkeypatch.setattr(addons, "ask", ask)
    monkeypatch.setattr(addons, "providing", lambda what: [addon] if what == "code" else [])
    return fake
