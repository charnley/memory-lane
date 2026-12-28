"""Inspect a single media file and show every date source found."""

import datetime
from pathlib import Path
from typing import Any

from hachoir.metadata import extractMetadata  # type: ignore
from hachoir.parser import createParser  # type: ignore
from PIL import ExifTags, Image

# Importing image_funcs registers the HEIC opener so Image.open works for .heic.
from memory_lane import image_funcs, video_funcs
from memory_lane.constants import IMAGE_EXTENSIONS, SUPPORTED_EXTENSIONS, VIDEO_EXTENSIONS
from memory_lane.file_funcs import (
    get_datetime_sources,
    has_date_conflict,
    has_suspicious_date,
    select_capture_datetime,
)
from memory_lane.formats.google_photos import find_takeout_metadata


def _format_value(value: Any) -> Any:
    """Format a datetime as ISO; pass other values through."""
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    return value


def _inspect_image_exif(path: Path) -> dict[str, Any]:
    """Return all date-related EXIF fields found in an image."""
    try:
        result: dict[str, Any] = dict(image_funcs.get_exif_dates(path))
        with Image.open(path) as img:
            gps = img.getexif().get_ifd(ExifTags.IFD.GPSInfo)
    except Exception as exc:
        return {"error": f"could not read image: {exc}"}

    for tag in (ExifTags.GPS.GPSDateStamp, ExifTags.GPS.GPSTimeStamp):
        if gps.get(tag):
            result[tag.name] = gps[tag]
    return result


def _inspect_video_metadata(path: Path) -> dict[str, Any]:
    """Return container metadata dates found in a video."""
    try:
        parser = createParser(str(path))
        metadata = extractMetadata(parser)
    except Exception as exc:
        return {"error": f"could not read video metadata: {exc}"}

    result: dict[str, Any] = {}
    apple_date = video_funcs.get_apple_creation_date(path)
    if apple_date is not None:
        result["Apple creation date"] = apple_date
    if not metadata:
        return result

    data = metadata.exportDictionary()
    # exportDictionary returns {'Metadata': {...}} or similar.
    for _group_name, items in data.items():
        if not isinstance(items, dict):
            continue
        for key, value in items.items():
            if "date" in key.lower() or "time" in key.lower():
                result[key] = value
    return result


def inspect_media(path: Path, *, month_first: bool = False) -> dict[str, Any]:
    """Collect every capture date source available for *path*."""
    if not path.is_file():
        return {"path": str(path), "error": "not a file"}

    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        return {
            "path": str(path),
            "error": f"unsupported extension {suffix!r}",
            "supported": SUPPORTED_EXTENSIONS,
        }

    try:
        datetime_sources = get_datetime_sources(path, month_first=month_first)
    except Exception as exc:
        return {"path": str(path), "error": f"could not read {path}: {exc}"}

    sources: dict[str, Any] = {}
    if suffix in IMAGE_EXTENSIONS:
        sources["embedded"] = _inspect_image_exif(path)
    elif suffix in VIDEO_EXTENSIONS:
        sources["embedded"] = _inspect_video_metadata(path)
    has_takeout = find_takeout_metadata(path) is not None
    for key in ("json_photo", "json_creation"):
        if has_takeout or datetime_sources[key] is not None:
            sources[key] = _format_value(datetime_sources[key])
    if datetime_sources["companion"] is not None:
        sources["companion"] = _format_value(datetime_sources["companion"])
    sources["filename"] = _format_value(datetime_sources["filename"])

    selected = select_capture_datetime(datetime_sources, suffix)

    return {
        "path": str(path),
        "suffix": suffix,
        "sources": sources,
        "selected": _format_value(selected),
        "date_conflict": has_date_conflict(datetime_sources),
        "suspicious_date": has_suspicious_date(datetime_sources, suffix),
        "mtime": datetime.datetime.fromtimestamp(path.stat().st_mtime).isoformat(),
    }
