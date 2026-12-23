"""`keel shot`: a picture of a page on this machine, taken with the browser already installed. It is how a crew role
sees an interface it changed. Only this machine's addresses and files in the current folder can be photographed,
and the browser is given no way out to the network."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from keel.errors import KeelError, ValidationError

EVIDENCE = "KEEL_CREW_EVIDENCE"  # set for a crew agent: where its job keeps what it saw
SECONDS = 60
_NAMES = ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "chrome")
_MAC = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
)
_HERE = {"localhost", "127.0.0.1", "::1"}


def browser() -> str:
    if own := os.environ.get("KEEL_BROWSER"):
        return own
    for name in _NAMES:
        if found := shutil.which(name):
            return found
    for path in _MAC:
        if Path(path).is_file():
            return path
    raise KeelError("no Chrome, Chromium or Edge was found; set KEEL_BROWSER to one")


def address(target: str, folder: Path) -> str:
    """The address to open, if it is on this machine or a file under `folder`."""
    parsed = urlparse(target)
    if parsed.scheme in {"http", "https"}:
        if parsed.hostname in _HERE:
            return target
        raise ValidationError("only this machine's addresses can be photographed (localhost)")
    path = (folder / target).resolve()
    if parsed.scheme or not path.is_file() or not path.is_relative_to(folder.resolve()):
        raise ValidationError("give a localhost address or a file inside this folder")
    return path.as_uri()


def command(url: str, out: Path, width: int, height: int, profile: str) -> list[str]:
    return [
        browser(),
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--no-first-run",
        f"--user-data-dir={profile}",
        # everything that is not this machine goes to a proxy that is not there
        "--proxy-server=http://127.0.0.1:9",
        "--proxy-bypass-list=localhost;127.0.0.1;[::1]",
        f"--window-size={width},{height}",
        "--virtual-time-budget=4000",
        f"--screenshot={out}",
        url,
    ]


def take(target: str, out: Path, width: int = 1280, height: int = 800) -> Path:
    url = address(target, Path.cwd())
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="keel-shot-") as profile:
        try:
            line = command(url, out.resolve(), width, height, profile)
            subprocess.run(line, capture_output=True, timeout=SECONDS, check=False)
        except subprocess.TimeoutExpired:
            pass  # some pages keep the browser open after the picture is written
        except OSError as error:
            raise KeelError(f"the browser could not be started ({type(error).__name__})") from None
    if not out.is_file() or not out.stat().st_size:
        raise KeelError("the browser took no picture; is the page being served?")
    return out


def register(commands: Any, parents: list[argparse.ArgumentParser]) -> None:
    shot = commands.add_parser(
        "shot",
        parents=parents,
        help="a picture of a page on this machine, for a crew job's evidence",
        description="Photograph a localhost page or a file in this folder with the installed browser.",
    )
    shot.add_argument("target", help="http://localhost:… or a file here")
    shot.add_argument("--name", default="screen", help="file name, without .png")
    shot.add_argument("--width", type=int, default=1280)
    shot.add_argument("--height", type=int, default=800)


def run(args: argparse.Namespace) -> int:
    name = "".join(c for c in args.name if c.isalnum() or c in "-_") or "screen"
    folder = os.environ.get(EVIDENCE) or "."
    out = take(args.target, Path(folder) / f"{name}.png", args.width, args.height)
    print(out)
    return 0
