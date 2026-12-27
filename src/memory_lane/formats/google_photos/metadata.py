"""Helpers for reading Google Photos / Google Takeout side-car metadata."""

import datetime
import json
from pathlib import Path
from typing import Optional, Tuple

from memory_lane.constants import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS
from memory_lane.formats.google_photos.variants import original_name, split_counter

GOOGLE_PHOTOS_METADATA_SUFFIX = ".supplemental-metadata.json"


# Takeout cuts the side-car name, without ".json", to this many characters.
_MAX_SIDECAR_STEM = 46


def _title_matches(json_path: Path, filename: str) -> bool:
    """Check a side-car's own ``title``, for when its filename is ambiguous."""
    try:
        title = json.loads(json_path.read_text(encoding="utf-8"))["title"]
    except (OSError, ValueError, KeyError, TypeError):
        return False
    # Takeout can also have cut the media filename, so compare what is left of it.
    return isinstance(title, str) and title.startswith(Path(filename).stem)


def _find_sidecar(folder: Path, filename: str) -> Optional[Path]:
    exact = folder / f"{filename}{GOOGLE_PHOTOS_METADATA_SUFFIX}"
    if exact.is_file():
        return exact

    # The counter moves: foo(1).jpg has foo.jpg.supplemental-metadata(1).json
    base, counter = split_counter(filename)
    full = base + GOOGLE_PHOTOS_METADATA_SUFFIX[: -len(".json")]
    # Long names are cut short: <name>.supplemental-me.json, or just <name>.json
    for length in range(len(full), len(base) - 1, -1):
        candidate = folder / f"{full[:length]}{counter}.json"
        if candidate.is_file():
            return candidate

    # Even the media name itself was cut. Similar names now share a prefix, so
    # only accept the side-car if it says it belongs to this file.
    if len(base) > _MAX_SIDECAR_STEM:
        candidate = folder / f"{base[:_MAX_SIDECAR_STEM]}{counter}.json"
        if candidate.is_file() and _title_matches(candidate, base):
            return candidate
    return None


def find_takeout_metadata(media_path: Path) -> Optional[Path]:
    """Return the path to a Takeout side-car JSON file for *media_path*, if it exists.

    Edited variants have no side-car of their own and use that of the original.
    The same goes for the video of a Live Photo, which uses that of the picture.
    """
    names = [media_path.name]
    original = original_name(media_path.name)
    if original != media_path.name:
        names.append(original)
    if media_path.suffix.lower() in VIDEO_EXTENSIONS:
        for suffix in IMAGE_EXTENSIONS:
            names += [media_path.stem + suffix.upper(), media_path.stem + suffix]
    for name in names:
        found = _find_sidecar(media_path.parent, name)
        if found is not None:
            return found
    return None


def _parse_takeout_field(json_path: Path, field: str) -> Optional[datetime.datetime]:
    """Parse a specific timestamp field from a Takeout JSON side-car."""
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return None

    container = data.get(field)
    if not isinstance(container, dict):
        return None
    timestamp = container.get("timestamp")
    if timestamp is None:
        return None
    try:
        epoch = int(timestamp)
        dt = datetime.datetime.fromtimestamp(epoch, tz=datetime.timezone.utc)
        return dt.replace(tzinfo=None)
    except (TypeError, ValueError, OverflowError):
        return None


def parse_takeout_datetime(json_path: Path) -> Optional[datetime.datetime]:
    """Parse the capture date from a Takeout JSON metadata file.

    Prefers ``photoTakenTime`` over ``creationTime`` over the generic ``date``
    field. Returns a timezone-naive UTC datetime.
    """
    for field in ("photoTakenTime", "creationTime", "date"):
        dt = _parse_takeout_field(json_path, field)
        if dt is not None:
            return dt
    return None


def parse_takeout_photo_taken_time(json_path: Path) -> Optional[datetime.datetime]:
    """Parse ``photoTakenTime`` from a Takeout JSON side-car."""
    return _parse_takeout_field(json_path, "photoTakenTime")


def parse_takeout_creation_time(json_path: Path) -> Optional[datetime.datetime]:
    """Parse ``creationTime`` from a Takeout JSON side-car."""
    return _parse_takeout_field(json_path, "creationTime")


def get_takeout_capture_datetime(media_path: Path) -> Optional[datetime.datetime]:
    """Get the capture date for *media_path* from its Takeout JSON, if available."""
    meta_path = find_takeout_metadata(media_path)
    if meta_path is None:
        return None
    return parse_takeout_datetime(meta_path)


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
