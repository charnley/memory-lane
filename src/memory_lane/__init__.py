import datetime
import hashlib
import re
import unicodedata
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
from memory_lane.file_funcs import get_author, get_datetime
from memory_lane.formats.google_photos import looks_like_takeout_dump

BUF_SIZE = 65536

NO_DATE_PREFIX = "nodate_"
# Filenames can be 255 bytes, and a letter up to 4 bytes.
_MAX_STEM_LENGTH = 50

_SCHEMA: dict[str, Any] = {
    COLUMN_FILENAME: pl.String,
    COLUMN_HASH: pl.String,
    COLUMN_DATETIME: pl.Datetime,
    COLUMN_AUTHOR: pl.String,
    COLUMN_BEST_NAME: pl.String,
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

    return pl.DataFrame(rows, schema=_SCHEMA)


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

    return pl.DataFrame(duplicate_rows, schema=_SCHEMA), pl.DataFrame(unique_rows, schema=_SCHEMA)


def safe_stem(filename: str) -> str:
    """Return the name without extension, with only characters that need no escaping.

    Letters such as ``æ`` and ``é`` are fine in a shell, so they are kept.
    """
    # macOS stores é as e + accent. Combine them, or the accent is lost.
    stem = unicodedata.normalize("NFC", Path(filename).stem)
    stem = re.sub(r"[^\w.-]+", "_", stem)
    stem = re.sub(r"_*-[_-]*|_{2,}", lambda m: "-" if "-" in m[0] else "_", stem)
    # A leading dash looks like an option, and a leading dot hides the file.
    return stem.strip("_-.")


def format_best_name(dt: datetime.datetime | None, file_hash: str, filename: str) -> str:
    """Build ``<date>-<short hash>.<ext>``, or ``nodate_<name>-<short hash>.<ext>``."""
    short_hash = file_hash[:5]
    suffix = Path(filename).suffix.lower()
    if dt is not None:
        return f"{dt.strftime(DATE_FORMAT)}-{short_hash}{suffix}"
    # Do not repeat what we added ourselves, when a renamed file is parsed again.
    stem = safe_stem(filename).removeprefix(NO_DATE_PREFIX).removesuffix(short_hash)
    stem = stem.rstrip("_-.")[:_MAX_STEM_LENGTH].rstrip("_-.")
    return f"{NO_DATE_PREFIX}{stem or 'unnamed'}-{short_hash}{suffix}"


def get_best_name(row: dict[str, Any]) -> str:
    """Build a destination filename from a row dictionary."""
    return format_best_name(row[COLUMN_DATETIME], row[COLUMN_HASH], row[COLUMN_FILENAME])
