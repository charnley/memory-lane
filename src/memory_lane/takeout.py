"""Helpers for reading Google Photos / Google Takeout side-car metadata."""

import datetime
import json
from pathlib import Path
from typing import Optional, Tuple

from memory_lane.constants import GOOGLE_PHOTOS_METADATA_SUFFIX


def find_takeout_metadata(media_path: Path) -> Optional[Path]:
    """Return the path to a Takeout side-car JSON file for *media_path*, if it exists."""
    candidate = media_path.parent / f"{media_path.name}{GOOGLE_PHOTOS_METADATA_SUFFIX}"
    if candidate.is_file():
        return candidate
    return None


def parse_takeout_gps(json_path: Path) -> Tuple[Optional[float], Optional[float]]:
    """Read GPS coordinates from a Takeout JSON side-car, if available."""
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None, None

    for field in ("geoDataExif", "geoData"):
        container = data.get(field)
        if not isinstance(container, dict):
            continue
        try:
            lat = float(container.get("latitude", 0.0))
            lon = float(container.get("longitude", 0.0))
            if lat or lon:
                return lat, lon
        except (TypeError, ValueError):
            continue

    return None, None


def looks_like_takeout_dump(folder: Path) -> bool:
    """Return True if *folder* appears to be a Google Photos Takeout dump.

    The heuristic checks for a ``Takeout/Google Photos`` layout or for any
    ``*.supplemental-metadata.json`` side-car files anywhere underneath the folder.
    """
    if (folder / "Takeout" / "Google Photos").is_dir():
        return True
    return any(folder.rglob(f"*{GOOGLE_PHOTOS_METADATA_SUFFIX}"))


def parse_takeout_datetime(json_path: Path) -> Optional[datetime.datetime]:
    """Parse the capture date from a Takeout JSON metadata file.

    Prefers ``photoTakenTime`` over ``creationTime`` over the generic ``date``
    field. Returns a timezone-naive UTC datetime.
    """
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None

    for field in ("photoTakenTime", "creationTime", "date"):
        container = data.get(field)
        if not isinstance(container, dict):
            continue
        timestamp = container.get("timestamp")
        if timestamp is None:
            continue
        try:
            epoch = int(timestamp)
            dt = datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc)
            return dt.replace(tzinfo=None)
        except (TypeError, ValueError, OverflowError):
            continue

    return None


def get_takeout_capture_datetime(media_path: Path) -> Optional[datetime.datetime]:
    """Get the capture date for *media_path* from its Takeout JSON, if available."""
    meta_path = find_takeout_metadata(media_path)
    if meta_path is None:
        return None
    return parse_takeout_datetime(meta_path)
