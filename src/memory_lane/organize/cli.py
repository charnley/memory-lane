"""CLI commands for organizing media collections (parse, resolve, move, undo, inspect)."""

import argparse
import csv
import json
import logging
import shlex
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable

import polars as pl

from memory_lane.constants import SUPPORTED_EXTENSIONS
from memory_lane.core.metadata import has_month_first
from memory_lane.core.naming import safe_stem
from memory_lane.organize.audit import AUDIT_SCHEMA, flag_name_conflicts, parse_row
from memory_lane.organize.inspect import inspect_media
from memory_lane.organize.mover import MovePlan, build_plan, execute_plan, undo
from memory_lane.organize.resolver import (
    SOURCES,
    Audit,
    ResolveError,
    parse_date,
    resolve_interactively,
    use_date,
    use_source,
)
from memory_lane.organize.tags import ErrorTag, WarningTag


def _iter_paths(files: list[str]) -> Iterable[Path]:
    """Yield file paths from the command line or stdin."""
    source = files if files else sys.stdin
    for line in source:
        line = line.rstrip("\n")
        if not line:
            continue
        path = Path(line)
        if path.is_file():
            yield path
        else:
            logging.warning("Path not found or not a regular file: %s", path)


def _log_tag_summary(rows: list[dict[str, Any]]) -> None:
    """Log how often each warning and error occurs, and what it means."""
    logging.info("Parsed %d files", len(rows))
    for column, tags in (("errors", ErrorTag), ("warnings", WarningTag)):
        counts = Counter(tag for row in rows for tag in row.get(column, "").split(","))
        for tag in tags:
            if counts[tag.value]:
                logging.info("%6d %-16s %s", counts[tag.value], tag, tag.description)


def parse_media(args: argparse.Namespace) -> int:
    """Read file paths, extract metadata, and write an audit CSV."""
    if args.output is not None and args.output.exists() and not args.force:
        logging.error(
            "%s already exists and may hold your decisions. Use --force to replace it.",
            args.output,
        )
        return 1

    rows: list[dict[str, Any]] = []
    unsupported: Counter[str] = Counter()

    for path in _iter_paths(args.files):
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            logging.debug("Ignoring unsupported extension for %s", path)
            if suffix != ".json":  # Side-cars are expected
                unsupported[suffix or "(no extension)"] += 1
            continue

        try:
            row = parse_row(path, month_first=args.month_first)
        except Exception as exc:
            logging.error("Failed to parse %s: %s", path, exc)
            # Keep the file in the CSV, so that it cannot be forgotten.
            row = {
                "path": str(path),
                "filename": path.name,
                "best_name": f"{safe_stem(path.name) or 'unnamed'}{suffix}",
                "errors": ErrorTag.PARSE_FAILED.value,
            }
        else:
            if row["warnings"]:
                logging.warning("%s warnings: %s", path, row["warnings"])
            if row["errors"]:
                logging.error("%s errors: %s", path, row["errors"])
        rows.append(row)

    if unsupported:
        summary = ", ".join(f"{count} {suffix}" for suffix, count in unsupported.most_common())
        logging.warning("Not in the CSV, unsupported file types: %s", summary)

    american = sum(has_month_first(row["filename"]) for row in rows)
    if american and not args.month_first:
        logging.warning(
            "%d filenames have a date with the month first. If they all do, use --month-first",
            american,
        )

    for best_name, paths in flag_name_conflicts(rows):
        logging.error("best_name conflict for %s: %s", best_name, ", ".join(paths))

    _log_tag_summary(rows)

    df = pl.DataFrame(rows, schema=AUDIT_SCHEMA)
    if args.output is None:
        df.write_csv(sys.stdout)
    else:
        df.write_csv(args.output)
    return 0


def _log_not_moved(plan: MovePlan, csv_path: Path) -> None:
    """Explain which files stay where they are, and why."""
    if plan.duplicates:
        logging.info("Not moved, %d exact duplicates:", len(plan.duplicates))
        for src, same in plan.duplicates:
            logging.info("  %s (same content as %s)", src, same)
    if plan.needs_review:
        logging.info("Not moved, %d need a decision:", len(plan.needs_review))
        for src, errors in plan.needs_review:
            logging.info("  %s (%s)", src, errors)
        logging.info(
            "  Settle uncertain dates with: memory-lane organize resolve %s",
            shlex.quote(str(csv_path)),
        )
    if plan.filtered:
        logging.info("Not moved, %d skipped by --skip-warnings", plan.filtered)
    if plan.missing:
        logging.error("Not moved, %d no longer exist:", len(plan.missing))
        for src in plan.missing:
            logging.error("  %s", src)


def move_media(args: argparse.Namespace) -> int:
    """Rename media files according to an audit CSV produced by ``organize parse``."""
    if not args.csv.is_file():
        logging.error("CSV file not found: %s", args.csv)
        return 1
    try:
        # Read everything as text: names and tags must never be guessed to be numbers.
        df = pl.read_csv(args.csv, infer_schema=False)
    except pl.exceptions.PolarsError as exc:
        logging.error("Could not read %s: %s", args.csv, exc)
        return 1

    required = {"path", "best_name"} | ({"datetime"} if args.by_year_month else set())
    missing_cols = required - set(df.columns)
    if missing_cols:
        logging.error("CSV is missing required columns: %s", ", ".join(sorted(missing_cols)))
        return 1

    plan = build_plan(
        df.iter_rows(named=True),
        args.target,
        by_year_month=args.by_year_month,
        skip_warnings=args.skip_warnings,
        allow_errors=args.allow_errors,
    )
    logging.info("Plan: %d to move, %d already done", len(plan.moves), plan.already_done)
    if plan.problems:
        for problem in plan.problems:
            logging.error("%s", problem)
        logging.error("Nothing was moved. Fix the CSV and try again.")
        return 1

    if args.dry_run:
        for src, dest in plan.moves:
            logging.info("Would move %s -> %s", src, dest)
        _log_not_moved(plan, args.csv)
        return 1 if plan.missing else 0

    moved, failed, log_path = execute_plan(plan, args.target)
    _log_not_moved(plan, args.csv)
    logging.info("Moved %d files, %d failed", moved, failed)
    if log_path is not None:
        logging.info("Undo with: memory-lane organize undo %s", shlex.quote(str(log_path)))
    return 1 if failed or plan.missing else 0


def resolve_media(args: argparse.Namespace) -> int:
    """Settle date conflicts in an audit CSV. No photo is touched."""
    if not args.csv.is_file():
        logging.error("CSV file not found: %s", args.csv)
        return 1
    failed = 0
    try:
        audit = Audit(args.csv)
        if args.file is not None:
            date = parse_date(args.date) if args.date is not None else None
            rows = audit.find(args.file)
            for row in rows:
                if date is not None:
                    use_date(row, date)
                else:
                    use_source(row, args.use)
            audit.save()
            settled = 1
            logging.info("%s -> %s", rows[0]["path"], rows[0]["best_name"])
        elif args.all:
            settled = 0
            for row in audit.conflicts():
                try:
                    use_source(row, args.use, allow_suspicious=False)
                    settled += 1
                    logging.info("%s -> %s", row["path"], row["best_name"])
                except ResolveError as exc:
                    logging.error("%s", exc)
                    failed += 1
            if settled:
                audit.save()
        else:
            settled = resolve_interactively(audit)
    except (ResolveError, OSError, UnicodeDecodeError, csv.Error) as exc:
        logging.error("%s", exc)
        return 1
    logging.info("Settled %d files, %d left", settled, len(audit.conflicts()))
    return 1 if failed else 0


def _check_resolve_args(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.file is not None and args.use is None and args.date is None:
        parser.error("--file needs --use or --date")
    if args.all and args.use is None:
        parser.error("--all needs --use")
    if args.file is None and not args.all and (args.use or args.date):
        parser.error("--use and --date need --file or --all")


def undo_media(args: argparse.Namespace) -> int:
    """Reverse a previous ``organize move``."""
    if not args.log.is_file():
        logging.error("Undo log not found: %s", args.log)
        return 1
    restored, failed = undo(args.log)
    logging.info("Restored %d files, %d failed", restored, failed)
    return 1 if failed else 0


def _print_inspect(result: dict[str, Any]) -> None:
    print(f"File: {result['path']}")
    print(f"Type: {result['suffix']}")
    if result.get("mtime"):
        print(f"Modification time: {result['mtime']}")

    for source_name, source_value in result.get("sources", {}).items():
        print(f"\n{source_name}:")
        if source_value is None:
            print("  (none)")
        elif isinstance(source_value, dict):
            for key, value in source_value.items():
                print(f"  {key}: {value}")
        else:
            print(f"  {source_value}")

    print(f"\nselected (used by parse): {result.get('selected')}")
    if result.get("date_conflict"):
        print("date_conflict: yes")
    else:
        print("date_conflict: no")
    print(f"suspicious_date: {'yes' if result.get('suspicious_date') else 'no'}")


def inspect_media_cmd(args: argparse.Namespace) -> int:
    """Inspect a single media file and print every date source."""
    result = inspect_media(args.path, month_first=args.month_first)
    if "error" in result:
        logging.error(result["error"])
        return 1

    if args.json:
        print(json.dumps(result, indent=2, default=str))
        return 0

    _print_inspect(result)
    return 0


def register_subcommands(
    subparsers: Any,
    *,
    add_common_args: Callable[[argparse.ArgumentParser], None],
) -> None:
    """Register the ``organize`` command group on the root CLI parser."""
    organize_parser = subparsers.add_parser(
        "organize",
        help="Audit, resolve dates, and rename/move media files",
        description="Audit, resolve conflicting dates, rename/move, undo, and inspect media files.",
    )
    add_common_args(organize_parser)
    org_subparsers = organize_parser.add_subparsers(
        dest="organize_command", metavar="ACTION", required=True
    )

    parse_parser = org_subparsers.add_parser(
        "parse", help="Parse media metadata and write an audit CSV"
    )
    parse_parser.add_argument(
        "files",
        nargs="*",
        help="Media files to parse (read from stdin if omitted)",
    )
    parse_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output CSV file (default: stdout)",
    )
    parse_parser.add_argument(
        "--force",
        action="store_true",
        help="Replace the output file if it exists, including decisions made with 'resolve'",
    )
    parse_parser.add_argument(
        "--month-first",
        action="store_true",
        help="Read dates like 08-03-2024 in filenames as 3 August. The default is 8 March. "
        "Only matters if both are possible.",
    )
    add_common_args(parse_parser)
    parse_parser.set_defaults(func=parse_media)

    resolve_parser = org_subparsers.add_parser(
        "resolve",
        help="Choose a date where it is uncertain",
        description="Settle conflicting and suspicious dates in an audit CSV. Asks about each, unless "
        "--file or --all is given. Only the CSV is changed.",
    )
    resolve_parser.add_argument("csv", type=Path, help="CSV file produced by 'organize parse'")
    which = resolve_parser.add_mutually_exclusive_group()
    which.add_argument(
        "--file",
        metavar="PATH",
        help="Set the date of this file, also if it has no conflict. "
        "The filename is enough if it is unique.",
    )
    which.add_argument("--all", action="store_true", help="Settle all of them with --use")
    how = resolve_parser.add_mutually_exclusive_group()
    how.add_argument("--use", choices=SOURCES, help="Use the date from this source")
    how.add_argument("--date", help="Use this date, like 1987-06-15 or '1987-06-15 14:30:00'")
    add_common_args(resolve_parser)
    resolve_parser.set_defaults(
        func=resolve_media,
        validate=lambda args: _check_resolve_args(resolve_parser, args),
    )

    move_parser = org_subparsers.add_parser("move", help="Rename media files from an audit CSV")
    move_parser.add_argument("csv", type=Path, help="CSV file produced by 'organize parse'")
    move_parser.add_argument(
        "target",
        type=Path,
        help="Destination directory for the renamed files",
    )
    move_parser.add_argument(
        "--by-year-month",
        action="store_true",
        help="Organize files into YYYY-MM subfolders based on the detected date",
    )
    move_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be moved without renaming anything",
    )
    move_parser.add_argument(
        "--skip-warnings",
        action="append",
        default=[],
        choices=[tag.value for tag in WarningTag],
        metavar="TAG",
        help="Do not move files with this warning (can be given multiple times). One of: "
        + "; ".join(f"{tag} ({tag.description})" for tag in WarningTag),
    )
    move_parser.add_argument(
        "--allow-errors",
        action="store_true",
        help="Also move rows with something in the 'errors' column, such as date_conflict. "
        "By default they stay put until you settle them with 'organize resolve'.",
    )
    add_common_args(move_parser)
    move_parser.set_defaults(func=move_media)

    undo_parser = org_subparsers.add_parser("undo", help="Move files back using an undo log")
    undo_parser.add_argument("log", type=Path, help="Undo log written by 'organize move'")
    add_common_args(undo_parser)
    undo_parser.set_defaults(func=undo_media)

    inspect_parser = org_subparsers.add_parser(
        "inspect", help="Show every date source found in a single file"
    )
    inspect_parser.add_argument("path", type=Path, help="Media file to inspect")
    inspect_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON instead of human-readable text",
    )
    inspect_parser.add_argument(
        "--month-first",
        action="store_true",
        help="Read dates like 08-03-2024 in filenames as 3 August. The default is 8 March. "
        "Only matters if both are possible.",
    )
    add_common_args(inspect_parser)
    inspect_parser.set_defaults(func=inspect_media_cmd)
