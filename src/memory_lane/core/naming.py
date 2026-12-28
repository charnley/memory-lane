"""Canonical media filename generation."""

import datetime
import re
import unicodedata
from pathlib import Path
from typing import Any

from memory_lane.constants import COLUMN_DATETIME, COLUMN_FILENAME, COLUMN_HASH, DATE_FORMAT

NO_DATE_PREFIX = "nodate_"
# Filenames can be 255 bytes, and a letter up to 4 bytes.
_MAX_STEM_LENGTH = 50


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
