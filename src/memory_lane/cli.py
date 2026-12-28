"""Root CLI for Memory Lane.

Each feature package exposes a ``register_subcommands(subparsers, add_common_args=...)``
function that attaches its own command group to the top-level parser.

Typical organize workflow:

    find /path/to/dump -type f | memory-lane organize parse -o audit.csv 2>log.txt
    memory-lane organize resolve audit.csv
    memory-lane organize move audit.csv /path/to/sorted --dry-run
    memory-lane organize move audit.csv /path/to/sorted
    memory-lane organize undo /path/to/sorted/memory-lane-undo-<time>.jsonl
"""

import argparse
import logging
import sys
from importlib.metadata import PackageNotFoundError, version
from typing import Optional

from memory_lane.completion import register_subcommands as register_completion
from memory_lane.organize.cli import register_subcommands as register_organize

_LOG_FORMAT = "%(levelname)s: %(message)s"
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def _get_version() -> str:
    try:
        return version("memory-lane")
    except PackageNotFoundError:
        return "0.1.0"


def add_logging_argument(
    parser: argparse.ArgumentParser, *, default: object = argparse.SUPPRESS
) -> None:
    """Add ``--log-level`` to a parser without clobbering parent values."""
    parser.add_argument(
        "--log-level",
        default=default,
        choices=LOG_LEVELS,
        help="Logging verbosity",
    )


def setup_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(level=level, format=_LOG_FORMAT)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="memory-lane",
        description="Organize, map, and turn shared photo collections into trip books.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {_get_version()}")
    add_logging_argument(parser, default="INFO")

    subparsers = parser.add_subparsers(dest="group", metavar="COMMAND", required=True)
    register_organize(subparsers, add_common_args=add_logging_argument)
    register_completion(
        subparsers, build_root_parser=build_parser, add_common_args=add_logging_argument
    )
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    if argv is None:
        argv = sys.argv[1:]

    parser = build_parser()
    args = parser.parse_args(argv)
    if hasattr(args, "validate"):
        args.validate(args)
    setup_logging(args.log_level)
    return int(args.func(args))
