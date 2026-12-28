"""Unix-friendly CLI for Memory Lane.

Typical workflow:

    find /path/to/dump -type f | memory-lane parse -o audit.csv 2>log.txt
    # choose a date for files where the sources disagree
    memory-lane resolve audit.csv
    memory-lane move audit.csv /path/to/sorted --dry-run
    memory-lane move audit.csv /path/to/sorted
    # or organize by year-month
    memory-lane move audit.csv /path/to/sorted --by-year-month
    # skip Google Photos edited/motion/effects variants
    memory-lane move audit.csv /path/to/sorted --skip-warnings google_variant
    # put everything back
    memory-lane undo /path/to/sorted/memory-lane-undo-<time>.jsonl
"""

import argparse
import csv
import logging
import shlex
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Optional

import polars as pl

from memory_lane import format_best_name, get_filename_hash, safe_stem
from memory_lane.constants import SUPPORTED_EXTENSIONS
from memory_lane.file_funcs import (
    get_author,
    get_date_warnings,
    get_datetime_sources,
    get_gps,
    has_date_conflict,
    has_month_first,
    has_suspicious_date,
    looks_resaved,
    select_capture_source,
)
from memory_lane.formats.google_photos import find_takeout_metadata, origin
from memory_lane.inspect import inspect_media
from memory_lane.mover import MovePlan, build_plan, execute_plan, undo
from memory_lane.resolver import (
    SOURCES,
    Audit,
    ResolveError,
    parse_date,
    resolve_interactively,
    use_date,
    use_source,
)
from memory_lane.tags import ErrorTag, WarningTag

_LOG_FORMAT = "%(levelname)s: %(message)s"

# Explicit, because guessing types from the first rows fails on large collections.
_SCHEMA: dict[str, Any] = {
    "path": pl.String,
    "filename": pl.String,
    "datetime": pl.Datetime,
    "date_sources": pl.String,
    "author": pl.String,
    "hash": pl.String,
    "origin": pl.String,
    "best_name": pl.String,
    "gps_latitude": pl.Float64,
    "gps_longitude": pl.Float64,
    "has_takeout": pl.Boolean,
    "warnings": pl.String,
    "errors": pl.String,
}


def _setup_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    logging.basicConfig(level=level, format=_LOG_FORMAT)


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


def _parse_row(path: Path, *, month_first: bool) -> dict:
    """Extract everything the audit CSV needs to know about one file."""
    suffix = path.suffix.lower()
    file_hash = get_filename_hash(path)
    sources = get_datetime_sources(path, month_first=month_first)
    date_source = select_capture_source(sources, suffix)
    dt = sources[date_source] if date_source is not None else None
    author = get_author(path)
    lat, lon = get_gps(path)
    origin_value = origin(path.name)

    warnings = get_date_warnings(date_source, dt, suffix)
    errors: list[ErrorTag] = []
    if author is None:
        # With a camera model it is an original, whatever the name.
        if date_source != "embedded_local" and looks_resaved(path.name):
            warnings.append(WarningTag.MAYBE_RESAVED)
        warnings.append(WarningTag.NO_AUTHOR)
    if lat is None or lon is None:
        warnings.append(WarningTag.NO_GPS)
    if origin_value != "original":
        warnings.append(WarningTag.GOOGLE_VARIANT)
    if has_date_conflict(sources):
        errors.append(ErrorTag.DATE_CONFLICT)
    if has_suspicious_date(sources, suffix):
        errors.append(ErrorTag.SUSPICIOUS_DATE)

    return {
        "path": str(path),
        "filename": path.name,
        "datetime": dt,
        "date_sources": ";".join(
            f"{key}={value.isoformat()}" for key, value in sources.items() if value is not None
        ),
        "author": author,
        "hash": file_hash,
        "origin": origin_value,
        "best_name": format_best_name(dt, file_hash, path.name),
        "gps_latitude": lat,
        "gps_longitude": lon,
        "has_takeout": find_takeout_metadata(path) is not None,
        "warnings": ",".join(warnings),
        "errors": ",".join(errors),
    }


def _log_tag_summary(rows: list[dict]) -> None:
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

    rows: list[dict] = []
    unsupported: Counter[str] = Counter()

    for path in _iter_paths(args.files):
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            logging.debug("Ignoring unsupported extension for %s", path)
            if suffix != ".json":  # Side-cars are expected
                unsupported[suffix or "(no extension)"] += 1
            continue

        try:
            row = _parse_row(path, month_first=args.month_first)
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

    _log_tag_summary(rows)
    df = pl.DataFrame(rows, schema=_SCHEMA)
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
            "  Settle uncertain dates with: memory-lane resolve %s", shlex.quote(str(csv_path))
        )
    if plan.filtered:
        logging.info("Not moved, %d skipped by --skip-warnings", plan.filtered)
    if plan.missing:
        logging.error("Not moved, %d no longer exist:", len(plan.missing))
        for src in plan.missing:
            logging.error("  %s", src)


def move_media(args: argparse.Namespace) -> int:
    """Rename media files according to an audit CSV produced by ``parse``."""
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
        logging.info("Undo with: memory-lane undo %s", shlex.quote(str(log_path)))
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
    """Reverse a previous ``move``."""
    if not args.log.is_file():
        logging.error("Undo log not found: %s", args.log)
        return 1
    restored, failed = undo(args.log)
    logging.info("Restored %d files, %d failed", restored, failed)
    return 1 if failed else 0


def main(argv: Optional[list[str]] = None) -> int:
    if argv is None:
        argv = sys.argv[1:]

    parser = argparse.ArgumentParser(prog="memory-lane", description="Organize your memories")
    parser.add_argument("--version", action="version", version="%(prog)s 0.1.0")
    subparsers = parser.add_subparsers(dest="command", required=True)

    parse_parser = subparsers.add_parser(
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
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity",
    )
    parse_parser.add_argument(
        "--month-first",
        action="store_true",
        help="Read dates like 08-03-2024 in filenames as 3 August. The default is 8 March. "
        "Only matters if both are possible.",
    )
    parse_parser.set_defaults(func=parse_media)

    resolve_parser = subparsers.add_parser(
        "resolve",
        help="Choose a date where it is uncertain",
        description="Settle conflicting and suspicious dates in an audit CSV. Asks about each, unless "
        "--file or --all is given. Only the CSV is changed.",
    )
    resolve_parser.add_argument("csv", type=Path, help="CSV file produced by 'parse'")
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
    resolve_parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity",
    )
    resolve_parser.set_defaults(func=resolve_media)

    move_parser = subparsers.add_parser("move", help="Rename media files from an audit CSV")
    move_parser.add_argument("csv", type=Path, help="CSV file produced by 'parse'")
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
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity",
    )
    move_parser.add_argument(
        "--allow-errors",
        action="store_true",
        help="Also move rows with something in the 'errors' column, such as date_conflict. "
        "By default they stay put until you settle them with 'resolve'.",
    )
    move_parser.set_defaults(func=move_media)

    undo_parser = subparsers.add_parser("undo", help="Move files back using an undo log")
    undo_parser.add_argument("log", type=Path, help="Undo log written by 'move'")
    undo_parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity",
    )
    undo_parser.set_defaults(func=undo_media)

    inspect_parser = subparsers.add_parser(
        "inspect", help="Show every date source found in a single file"
    )
    inspect_parser.add_argument("path", type=Path, help="Media file to inspect")
    inspect_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON instead of human-readable text",
    )
    inspect_parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity",
    )
    inspect_parser.add_argument(
        "--month-first",
        action="store_true",
        help="Read dates like 08-03-2024 in filenames as 3 August. The default is 8 March. "
        "Only matters if both are possible.",
    )
    inspect_parser.set_defaults(func=inspect_media_cmd)

    args = parser.parse_args(argv)
    if args.command == "resolve":
        _check_resolve_args(resolve_parser, args)
    _setup_logging(args.log_level)
    return args.func(args)


def _print_inspect(result: dict) -> None:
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
    path = args.path
    result = inspect_media(path, month_first=args.month_first)
    if "error" in result:
        logging.error(result["error"])
        return 1

    if args.json:
        import json

        print(json.dumps(result, indent=2, default=str))
        return 0

    _print_inspect(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
