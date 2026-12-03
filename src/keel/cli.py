"""Command line entry point. M2: `keel --version` and `keel mcp`. More commands arrive with M4."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence

from keel import __version__
from keel.errors import KeelError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="keel", description="Keel: agent-ready project workspaces."
    )
    parser.add_argument("--version", action="version", version=f"keel {__version__}")
    commands = parser.add_subparsers(dest="command")
    mcp = commands.add_parser("mcp", help="Run the MCP server on stdio (needs keelhq[mcp]).")
    mcp.add_argument(
        "--workspace",
        default=os.environ.get("KEEL_WORKSPACE"),
        help="the workspace folder (default: the KEEL_WORKSPACE environment variable)",
    )
    mcp.add_argument("--read-only", action="store_true", help="offer only the read tools")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "mcp":
        if not args.workspace:
            print("keel mcp: give --workspace or set KEEL_WORKSPACE", file=sys.stderr)
            return 2
        try:
            from keel.mcp_server import run
        except ImportError:
            print("keel mcp needs the MCP library: pip install 'keelhq[mcp]'", file=sys.stderr)
            return 2
        try:
            run(args.workspace, read_only=args.read_only)
        except KeelError as error:
            print(f"keel mcp: {error}", file=sys.stderr)
            return 1
        return 0
    parser.print_help()
    return 0
