"""Unix-friendly CLI for Memory Lane.

Typical workflow:

    find /path/to/dump -type f | memory-lane parse -o audit.csv 2>log.txt
    # inspect audit.csv, edit best_name / add metadata if needed
    memory-lane move audit.csv /path/to/sorted --dry-run
    memory-lane move audit.csv /path/to/sorted
    # or organize by year-month
    memory-lane move audit.csv /path/to/sorted --by-year-month
    # skip Google Photos edited/motion/effects variants
    memory-lane move audit.csv /path/to/sorted --skip-warnings google_variant
"""

import argparse
import logging
import sys
from pathlib import Path
from typing import Iterable, Optional

import polars as pl

from memory_lane import get_filename_hash
from memory_lane.constants import DATE_FORMAT, SUPPORTED_EXTENSIONS
from memory_lane.file_funcs import (
    get_capture_datetime,
    get_datetime_sources,
    get_gps,
    has_date_conflict,
    rename_file,
)
from memory_lane.formats.google_photos import find_takeout_metadata, origin
from memory_lane.image_funcs import get_device_fingerprint
from memory_lane.inspect import inspect_media

_LOG_FORMAT = "%(levelname)s: %(message)s"

_COLUMNS = [
    "path",
    "filename",
    "datetime",
    "year_month",
    "date_sources",
    "author",
    "hash",
    "origin",
    "best_name",
    "gps_latitude",
    "gps_longitude",
    "has_takeout",
    "warnings",
    "errors",
]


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


def parse_media(args: argparse.Namespace) -> int:
    """Read file paths, extract metadata, and write an audit CSV."""
    rows: list[dict] = []

    for path in _iter_paths(args.files):
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_EXTENSIONS:
            logging.debug("Ignoring unsupported extension for %s", path)
            continue

        try:
            file_hash = get_filename_hash(path)
            sources = get_datetime_sources(path)
            dt = get_capture_datetime(path)
            author = get_device_fingerprint(path)
            lat, lon = get_gps(path)
            meta_path = find_takeout_metadata(path)
            has_takeout = meta_path is not None

            warnings: list[str] = []
            errors: list[str] = []
            if dt is None:
                warnings.append("no_date")
            if author is None:
                warnings.append("no_author")
            if lat is None or lon is None:
                warnings.append("no_gps")
            if has_date_conflict(sources):
                errors.append("date_conflict")

            if warnings:
                logging.warning("%s warnings: %s", path, ", ".join(warnings))
            if errors:
                logging.error("%s errors: %s", path, ", ".join(errors))

            date_label = dt.strftime(DATE_FORMAT) if dt is not None else "unknown_date"
            best_name = f"{date_label}-{file_hash[:5]}{suffix}"
            year_month = dt.strftime("%Y-%m") if dt is not None else ""
            origin_value = origin(path.name)
            if origin_value != "original":
                warnings.append("google_variant")

            date_sources = ";".join(
                f"{key}={value.isoformat()}" for key, value in sources.items() if value is not None
            )

            rows.append(
                {
                    "path": str(path),
                    "filename": path.name,
                    "datetime": dt,
                    "year_month": year_month,
                    "date_sources": date_sources,
                    "author": author,
                    "hash": file_hash,
                    "origin": origin_value,
                    "best_name": best_name,
                    "gps_latitude": lat,
                    "gps_longitude": lon,
                    "has_takeout": has_takeout,
                    "warnings": ",".join(warnings),
                    "errors": ",".join(errors),
                }
            )
        except Exception as exc:
            logging.error("Failed to parse %s: %s", path, exc)

    if rows:
        df = pl.DataFrame(rows, schema=_COLUMNS)
    else:
        df = pl.DataFrame([], schema={col: pl.String for col in _COLUMNS})
        df = df.with_columns(pl.col("datetime").cast(pl.Datetime))

    if args.output is None:
        df.write_csv(sys.stdout)
    else:
        df.write_csv(args.output)
    return 0


def _choose_destination(args: argparse.Namespace, row: dict[str, object]) -> Path:
    """Pick the destination directory for a file."""
    if args.by_year_month and row.get("year_month"):
        return args.target / str(row["year_month"])
    return args.target


def move_media(args: argparse.Namespace) -> int:
    """Rename media files according to an audit CSV produced by ``parse``."""
    if not args.csv.is_file():
        logging.error("CSV file not found: %s", args.csv)
        return 1

    df = pl.read_csv(args.csv)
    missing_cols = {"path", "best_name"} - set(df.columns)
    if missing_cols:
        logging.error("CSV is missing required columns: %s", ", ".join(sorted(missing_cols)))
        return 1

    args.target.mkdir(parents=True, exist_ok=True)
    skip_tags = set(args.skip_warnings) if args.skip_warnings else set()

    for row in df.iter_rows(named=True):
        warnings = str(row.get("warnings", ""))
        if any(tag in warnings.split(",") for tag in skip_tags):
            logging.debug("Skipping %s because of warning tag(s): %s", row["path"], warnings)
            continue

        src = Path(str(row["path"]))
        dest_dir = _choose_destination(args, row)
        dest = dest_dir / str(row["best_name"])

        if not src.exists():
            logging.warning("Source file does not exist: %s", src)
            continue
        if src.resolve() == dest.resolve():
            logging.debug("Skipping already-correct name: %s", src)
            continue

        if args.dry_run:
            logging.info("Would move %s -> %s", src, dest)
            continue

        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            rename_file(src, dest)
            logging.info("Moved %s -> %s", src, dest)
        except Exception as exc:
            logging.error("Failed to move %s: %s", src, exc)

    return 0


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
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity",
    )
    parse_parser.set_defaults(func=parse_media)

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
        help="Ignore rows with these warning tags (can be given multiple times). "
        "Useful values: google_variant, no_date, no_author, no_gps.",
    )
    move_parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity",
    )
    move_parser.set_defaults(func=move_media)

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
    inspect_parser.set_defaults(func=inspect_media_cmd)

    args = parser.parse_args(argv)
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


def inspect_media_cmd(args: argparse.Namespace) -> int:
    """Inspect a single media file and print every date source."""
    path = args.path
    result = inspect_media(path)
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
