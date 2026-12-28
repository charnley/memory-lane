"""Audit CSV generation, media enumeration, and duplicate splitting."""

from pathlib import Path
from typing import Any

import polars as pl

from memory_lane.constants import (
    COLUMN_AUTHOR,
    COLUMN_BEST_NAME,
    COLUMN_DATETIME,
    COLUMN_FILENAME,
    COLUMN_HASH,
    SUPPORTED_EXTENSIONS,
)
from memory_lane.core.formats.google_photos import (
    find_takeout_metadata,
    looks_like_takeout_dump,
    origin,
)
from memory_lane.core.hashing import get_filename_hash
from memory_lane.core.metadata import (
    get_author,
    get_datetime,
    get_datetime_sources,
    get_gps,
    has_date_conflict,
    has_suspicious_date,
    looks_resaved,
    select_capture_source,
)
from memory_lane.core.naming import format_best_name
from memory_lane.organize.tags import ErrorTag, WarningTag, get_date_warnings

# Explicit, because guessing types from the first rows fails on large collections.
AUDIT_SCHEMA: dict[str, Any] = {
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

_ENUMERATE_SCHEMA: dict[str, Any] = {
    COLUMN_FILENAME: pl.String,
    COLUMN_HASH: pl.String,
    COLUMN_DATETIME: pl.Datetime,
    COLUMN_AUTHOR: pl.String,
    COLUMN_BEST_NAME: pl.String,
}


def parse_row(path: Path, *, month_first: bool = False) -> dict[str, Any]:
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


def enumerate_files(dir: Path, recursive: bool | None = None) -> pl.DataFrame:
    """Enumerate all supported media files under *dir*.

    By default the scan is flat. If *recursive* is ``None``, recursion is
    enabled automatically when the folder looks like a Google Photos Takeout
    dump (``Takeout/Google Photos`` or side-car JSON files in subfolders).
    """
    if recursive is None:
        recursive = looks_like_takeout_dump(dir)

    if recursive:
        iterator = dir.rglob("*")
    else:
        iterator = dir.iterdir()

    rows: list[dict[str, Any]] = []
    for x in iterator:
        if not x.is_file():
            continue
        if x.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue

        file_hash = get_filename_hash(x)
        dt = get_datetime(x)
        author = get_author(x)
        rel_path = str(x.relative_to(dir))
        best_name = format_best_name(dt, file_hash, rel_path)

        rows.append(
            {
                COLUMN_FILENAME: rel_path,
                COLUMN_HASH: file_hash,
                COLUMN_DATETIME: dt,
                COLUMN_AUTHOR: author,
                COLUMN_BEST_NAME: best_name,
            }
        )

    return pl.DataFrame(rows, schema=_ENUMERATE_SCHEMA)


def cut_duplicates(pdf: pl.DataFrame) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Split a media DataFrame into duplicate and unique rows."""
    rows = pdf.to_dicts()
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups.setdefault(row[COLUMN_HASH], []).append(row)

    unique_rows: list[dict[str, Any]] = []
    duplicate_rows: list[dict[str, Any]] = []

    for group in groups.values():
        if len(group) == 1:
            unique_rows.append(group[0])
            continue

        best_row = max(
            group,
            key=lambda r: (
                int(r[COLUMN_DATETIME] is not None) + int(r[COLUMN_AUTHOR] is not None)
            ),
        )
        unique_rows.append(best_row)
        duplicate_rows.extend(row for row in group if row is not best_row)

    return (
        pl.DataFrame(duplicate_rows, schema=_ENUMERATE_SCHEMA),
        pl.DataFrame(unique_rows, schema=_ENUMERATE_SCHEMA),
    )
