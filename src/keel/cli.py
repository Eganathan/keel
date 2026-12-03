"""Command line entry point. M0 only: `keel --version`. The other commands arrive with M1 to M4."""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from keel import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="keel", description="Keel: agent-ready project workspaces."
    )
    parser.add_argument("--version", action="version", version=f"keel {__version__}")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    build_parser().parse_args(argv)
    return 0
