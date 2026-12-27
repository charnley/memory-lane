"""File-level helpers: dates and GPS."""

import datetime
import os
import re
from pathlib import Path
from typing import Mapping, Optional

from memory_lane import image_funcs, video_funcs
from memory_lane.constants import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS
from memory_lane.formats.google_photos import metadata as google_photos_metadata

# QuickTime/Unix epoch-zero values that clearly mean "camera did not set a date"
# rather than a real historical capture date.
_EPOCH_SENTINELS = (
    datetime.datetime(1904, 1, 1, 0, 0, 0),
    datetime.datetime(1970, 1, 1, 0, 0, 0),
)

_FILENAME_DATE_PATTERNS = [
    # 2024-01-20 12.56.42.ext / 2024-01-20_12.56.42.ext
    re.compile(r"(\d{4})-(\d{2})-(\d{2})[ _](\d{2})\.(\d{2})\.(\d{2})"),
    # 2024-01-20-1256-42.ext
    re.compile(r"(\d{4})-(\d{2})-(\d{2})-(\d{2})(\d{2})-(\d{2})"),
    # VID_20120323_165044.ext / IMG_20120323_165044.ext / P_20120323_165044.ext
    re.compile(r"[A-Za-z]+_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})"),
    # 2015-04-02.ext
    re.compile(r"(\d{4})-(\d{2})-(\d{2})"),
]


def _is_epoch_sentinel(dt: datetime.datetime) -> bool:
    """Return True if *dt* is a known "timestamp not set" epoch value."""
    for sentinel in _EPOCH_SENTINELS:
        if dt == sentinel:
            return True
    return False


def _is_usable_source(dt: Optional[datetime.datetime]) -> bool:
    return dt is not None and not _is_epoch_sentinel(dt)


def _parse_filename_datetime(file_path: Path) -> Optional[datetime.datetime]:
    """Try to extract a capture date from the filename."""
    text = file_path.stem
    for pattern in _FILENAME_DATE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        groups = match.groups()
        try:
            if len(groups) == 6:
                return datetime.datetime(
                    int(groups[0]),
                    int(groups[1]),
                    int(groups[2]),
                    int(groups[3]),
                    int(groups[4]),
                    int(groups[5]),
                )
            if len(groups) == 3:
                return datetime.datetime(int(groups[0]), int(groups[1]), int(groups[2]))
        except ValueError:
            continue
    return None


def _embedded_capture_datetime(file_path: Path) -> Optional[datetime.datetime]:
    suffix = file_path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return image_funcs.get_capture_datetime(file_path)
    if suffix in VIDEO_EXTENSIONS:
        return video_funcs.get_capture_datetime(file_path)
    return None


def _takeout_capture_datetimes(
    file_path: Path,
) -> tuple[Optional[datetime.datetime], Optional[datetime.datetime]]:
    """Return (photo_taken_time, creation_time) from a Takeout side-car JSON."""
    meta_path = google_photos_metadata.find_takeout_metadata(file_path)
    if meta_path is None:
        return None, None
    return (
        google_photos_metadata.parse_takeout_photo_taken_time(meta_path),
        google_photos_metadata.parse_takeout_creation_time(meta_path),
    )


def get_datetime_sources(file_path: Path) -> dict[str, Optional[datetime.datetime]]:
    """Return all candidate capture dates found for a file.

    Keys:
      - ``embedded``: EXIF/container date
      - ``json_photo``: Takeout JSON ``photoTakenTime``
      - ``json_creation``: Takeout JSON ``creationTime``
      - ``filename``: date parsed from the filename
    """
    photo_taken, creation = _takeout_capture_datetimes(file_path)
    return {
        "embedded": _embedded_capture_datetime(file_path),
        "json_photo": photo_taken,
        "json_creation": creation,
        "filename": _parse_filename_datetime(file_path),
    }


def _same_date(a: datetime.datetime, b: datetime.datetime) -> bool:
    """Return True if the calendar dates are at most one day apart (timezones differ)."""
    return abs((a.date() - b.date()).days) <= 1


def _group_dates(
    sources: Mapping[str, Optional[datetime.datetime]],
) -> list[list[datetime.datetime]]:
    """Cluster dates that are within one day of each other."""
    clusters: list[list[datetime.datetime]] = []
    for value in sources.values():
        if value is None:
            continue
        added = False
        for cluster in clusters:
            if all(_same_date(value, other) for other in cluster):
                cluster.append(value)
                added = True
                break
        if not added:
            clusters.append([value])
    return clusters


def select_capture_datetime(
    sources: dict[str, Optional[datetime.datetime]], suffix: str
) -> Optional[datetime.datetime]:
    """Pick a capture date from the available sources.

    The strategy is consensus first: if two or more independent sources agree
    within a day, use that date. This handles the common QuickTime-epoch
    misread without discarding genuine historical dates just because they are
    old.

    If no consensus exists, fall back to source priority. For images the
    embedded EXIF date is usually most trustworthy; for videos the container
    metadata is the one most likely to contain epoch bugs, so JSON and filename
    take precedence.
    """
    usable = {k: v for k, v in sources.items() if _is_usable_source(v)}
    if not usable:
        return None

    # creationTime is when the file was uploaded to Google, not when it was taken.
    # It is a last resort, and must not help outvote the camera.
    clusters = _group_dates({k: v for k, v in usable.items() if k != "json_creation"})
    clusters.sort(key=lambda cluster: len(cluster), reverse=True)
    if clusters and len(clusters[0]) >= 2:
        return clusters[0][0]

    if suffix.lower() in IMAGE_EXTENSIONS:
        priority = ("embedded", "json_photo", "filename", "json_creation")
    else:
        priority = ("json_photo", "filename", "json_creation", "embedded")
    for source in priority:
        if source in usable:
            return usable[source]
    return None


def get_capture_datetime(file_path: Path) -> Optional[datetime.datetime]:
    """Get the capture date from embedded metadata, JSON, or the filename.

    Falls back to the file's modification time only through :func:`get_datetime`.
    """
    sources = get_datetime_sources(file_path)
    return select_capture_datetime(sources, file_path.suffix)


def has_date_conflict(sources: Mapping[str, Optional[datetime.datetime]]) -> bool:
    """Return True if two or more sources disagree by more than one day.

    This flags rows where, for example, the embedded metadata, Takeout JSON,
    and filename all tell different stories, so a human can decide which date
    is correct. The upload time and "clock not set" dates say nothing about when
    the picture was taken, so they do not count.
    """
    dates = [
        value
        for key, value in sources.items()
        if value is not None and key != "json_creation" and not _is_epoch_sentinel(value)
    ]
    for i in range(len(dates)):
        for j in range(i + 1, len(dates)):
            if not _same_date(dates[i], dates[j]):
                return True
    return False


def get_datetime(file_path: Path) -> Optional[datetime.datetime]:
    """Get the capture date, falling back to file modification time if needed."""
    time = get_capture_datetime(file_path)
    if time is None:
        stat = os.stat(file_path)
        return datetime.datetime.fromtimestamp(stat.st_mtime)
    return time


def get_gps(file_path: Path) -> tuple[Optional[float], Optional[float]]:
    """Get GPS coordinates from Takeout metadata or embedded EXIF."""
    meta_path = google_photos_metadata.find_takeout_metadata(file_path)
    if meta_path is not None:
        lat, lon = google_photos_metadata.parse_takeout_gps(meta_path)
        if lat is not None and lon is not None:
            return lat, lon

    if file_path.suffix.lower() in IMAGE_EXTENSIONS:
        return image_funcs.get_exif_gps(file_path)

    return None, None
