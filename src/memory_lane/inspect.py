"""Inspect a single media file and show every date source found."""

import datetime
from pathlib import Path
from typing import Any, Optional

from hachoir.metadata import extractMetadata  # type: ignore
from hachoir.parser import createParser  # type: ignore
from PIL import ExifTags, Image

# Importing image_funcs registers the HEIC opener so Image.open works for .heic.
from memory_lane import image_funcs  # noqa: F401
from memory_lane.constants import IMAGE_EXTENSIONS, SUPPORTED_EXTENSIONS, VIDEO_EXTENSIONS
from memory_lane.file_funcs import (
    _parse_filename_datetime,
    get_capture_datetime,
    has_date_conflict,
)
from memory_lane.formats.google_photos.metadata import (
    find_takeout_metadata,
    parse_takeout_creation_time,
    parse_takeout_photo_taken_time,
)

_EXIF_DATE_TAGS = (
    ExifTags.Base.DateTime,
    ExifTags.Base.DateTimeOriginal,
    ExifTags.Base.DateTimeDigitized,
)


def _format_value(value: Any) -> Any:
    """Format a datetime as ISO; pass other values through."""
    if isinstance(value, datetime.datetime):
        return value.isoformat()
    return value


def _parse_hachoir_date(value: Any) -> Optional[datetime.datetime]:
    """Parse a date string produced by hachoir metadata exporter."""
    if isinstance(value, datetime.datetime):
        return value
    if isinstance(value, str):
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.datetime.strptime(value, fmt)
            except ValueError:
                continue
    return None


def _get_embedded_datetime(path: Path) -> Optional[datetime.datetime]:
    """Return the best embedded capture date, without any validation."""
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        try:
            with Image.open(path) as img:
                exif = img.getexif()
        except Exception:
            return None
        if not exif:
            return None
        for tag in _EXIF_DATE_TAGS:
            value = exif.get(tag)
            if value:
                try:
                    return datetime.datetime.strptime(str(value), "%Y:%m:%d %H:%M:%S")
                except ValueError:
                    continue
        return None

    if suffix in VIDEO_EXTENSIONS:
        try:
            parser = createParser(str(path))
            metadata = extractMetadata(parser)
        except Exception:
            return None
        if not metadata:
            return None
        data = metadata.exportDictionary()
        for group in data.values():
            if not isinstance(group, dict):
                continue
            for key, value in group.items():
                if "creation date" in key.lower():
                    dt = _parse_hachoir_date(value)
                    if dt is not None:
                        return dt
        return None

    return None


def _inspect_image_exif(path: Path) -> dict[str, Any]:
    """Return all date-related EXIF fields found in an image."""
    try:
        with Image.open(path) as img:
            exif = img.getexif()
    except Exception as exc:
        return {"error": f"could not read image: {exc}"}

    if not exif:
        return {}

    result: dict[str, Any] = {}
    for tag in _EXIF_DATE_TAGS:
        value = exif.get(tag)
        if value:
            name = ExifTags.TAGS.get(tag, str(tag)) if hasattr(ExifTags, "TAGS") else str(tag)
            result[name] = value

    gps_info = exif.get(ExifTags.Base.GPSInfo)
    if gps_info and isinstance(gps_info, dict):
        gps = {ExifTags.GPSTAGS.get(k, str(k)): v for k, v in gps_info.items()}
        if gps.get("GPSDateStamp"):
            result["GPSDateStamp"] = gps["GPSDateStamp"]
        if gps.get("GPSTimeStamp"):
            result["GPSTimeStamp"] = gps["GPSTimeStamp"]

    return result


def _inspect_video_metadata(path: Path) -> dict[str, Any]:
    """Return container metadata dates found in a video."""
    try:
        parser = createParser(str(path))
        metadata = extractMetadata(parser)
    except Exception as exc:
        return {"error": f"could not read video metadata: {exc}"}

    if not metadata:
        return {}

    result: dict[str, Any] = {}
    data = metadata.exportDictionary()
    # exportDictionary returns {'Metadata': {...}} or similar.
    for _group_name, items in data.items():
        if not isinstance(items, dict):
            continue
        for key, value in items.items():
            if "date" in key.lower() or "time" in key.lower():
                result[key] = value
    return result


def inspect_media(path: Path) -> dict[str, Any]:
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

    sources: dict[str, Any] = {}
    datetime_sources: dict[str, Optional[datetime.datetime]] = {}

    if suffix in IMAGE_EXTENSIONS:
        sources["embedded"] = _inspect_image_exif(path)
    elif suffix in VIDEO_EXTENSIONS:
        sources["embedded"] = _inspect_video_metadata(path)
    datetime_sources["embedded"] = _get_embedded_datetime(path)

    meta_path = find_takeout_metadata(path)
    if meta_path is not None:
        photo_dt = parse_takeout_photo_taken_time(meta_path)
        creation_dt = parse_takeout_creation_time(meta_path)
        sources["json_photo"] = _format_value(photo_dt)
        sources["json_creation"] = _format_value(creation_dt)
        datetime_sources["json_photo"] = photo_dt
        datetime_sources["json_creation"] = creation_dt

    filename_dt = _parse_filename_datetime(path)
    sources["filename"] = _format_value(filename_dt)
    datetime_sources["filename"] = filename_dt

    selected = get_capture_datetime(path)

    return {
        "path": str(path),
        "suffix": suffix,
        "sources": sources,
        "selected": _format_value(selected),
        "date_conflict": has_date_conflict(datetime_sources),
        "mtime": datetime.datetime.fromtimestamp(path.stat().st_mtime).isoformat(),
    }
