import datetime
import hashlib
from pathlib import Path, PosixPath
from typing import Any

import polars as pl

from memory_lane.constants import (
    COLUMN_AUTHOR,
    COLUMN_BEST_NAME,
    COLUMN_DATETIME,
    COLUMN_FILENAME,
    COLUMN_HASH,
    DATE_FORMAT,
    SUPPORTED_EXTENSIONS,
)
from memory_lane.file_funcs import get_datetime
from memory_lane.formats.google_photos import looks_like_takeout_dump
from memory_lane.image_funcs import get_device_fingerprint

BUF_SIZE = 65536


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
        author = get_device_fingerprint(x)
        rel_path = str(x.relative_to(dir))
        best_name = _format_best_name(dt, file_hash, Path(rel_path).suffix)

        rows.append(
            {
                COLUMN_FILENAME: rel_path,
                COLUMN_HASH: file_hash,
                COLUMN_DATETIME: dt,
                COLUMN_AUTHOR: author,
                COLUMN_BEST_NAME: best_name,
            }
        )

    df = pl.DataFrame(rows)
    if rows:
        df = df.select(
            COLUMN_FILENAME, COLUMN_HASH, COLUMN_DATETIME, COLUMN_AUTHOR, COLUMN_BEST_NAME
        )
    else:
        df = pl.DataFrame(
            schema={
                COLUMN_FILENAME: pl.String,
                COLUMN_HASH: pl.String,
                COLUMN_DATETIME: pl.Datetime,
                COLUMN_AUTHOR: pl.String,
                COLUMN_BEST_NAME: pl.String,
            }
        )
    return df


def get_filename_hash(filename: Path) -> str:
    sha1 = hashlib.sha1()
    with open(filename, "rb") as f:
        while True:
            data = f.read(BUF_SIZE)
            if not data:
                break
            sha1.update(data)
    return sha1.hexdigest()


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

    schema = {
        COLUMN_FILENAME: pl.String,
        COLUMN_HASH: pl.String,
        COLUMN_DATETIME: pl.Datetime,
        COLUMN_AUTHOR: pl.String,
        COLUMN_BEST_NAME: pl.String,
    }
    return pl.DataFrame(duplicate_rows, schema=schema), pl.DataFrame(unique_rows, schema=schema)


def _format_best_name(dt: datetime.datetime | None, file_hash: str, suffix: str) -> str:
    if dt is not None:
        str_date = dt.strftime(DATE_FORMAT)
    else:
        str_date = "unknown_date"
    return f"{str_date}-{file_hash[:5]}{suffix}"


def get_best_name(row: dict[str, Any]) -> str:
    """Build a destination filename from a row dictionary."""
    dt = row[COLUMN_DATETIME]
    suffix = Path(row[COLUMN_FILENAME]).suffix
    file_hash = row[COLUMN_HASH]
    return _format_best_name(dt, file_hash, suffix)
