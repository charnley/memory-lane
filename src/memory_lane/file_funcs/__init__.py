"""File-level helpers: dates and GPS."""

import datetime
import os
import re
from pathlib import Path
from typing import Iterable, Mapping, Optional

from memory_lane import image_funcs, video_funcs
from memory_lane.companions import iter_companion_pictures
from memory_lane.constants import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS
from memory_lane.formats.google_photos import metadata as google_photos_metadata
from memory_lane.tags import WarningTag

# QuickTime/Unix epoch-zero values that clearly mean "camera did not set a date"
# rather than a real historical capture date.
_EPOCH_SENTINELS = (
    datetime.datetime(1904, 1, 1, 0, 0, 0),
    datetime.datetime(1970, 1, 1, 0, 0, 0),
)

# MP4 counts from 1904, but some phones wrote a Unix time, which counts from 1970.
_QUICKTIME_TO_UNIX = _EPOCH_SENTINELS[1] - _EPOCH_SENTINELS[0]

# A filename in local time and the same moment in UTC differ by at most 14 hours,
# plus the length of a video, as some cameras store when the recording stopped.
_MAX_UTC_OFFSET = datetime.timedelta(hours=15)
_MIN_UTC_OFFSET = datetime.timedelta(minutes=10)

_YMD = r"(?<!\d)(?P<year>(?:19|20)\d{2})(?P<month>\d{2})(?P<day>\d{2})"
_Y_M_D = r"(?<!\d)(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})"
_FILENAME_DATE_PATTERNS = [
    re.compile(pattern)
    for pattern in (
        # 2024-01-20 12.56.42.ext / 2024-01-20_12.56.42.ext
        # WhatsApp Image 2024-01-20 at 12.56.42.ext, but not with AM/PM
        _Y_M_D + r"(?:[ _]| at )(?P<hour>\d{2})\.(?P<minute>\d{2})\.(?P<second>\d{2})(?! ?[AP]M)",
        # 2024-01-20-1256-42.ext
        _Y_M_D + r"-(?P<hour>\d{2})(?P<minute>\d{2})-(?P<second>\d{2})",
        # Photo 20-01-2024, 12 56 42.ext, or with the month first
        r"(?<!\d)(?P<first>\d{2})-(?P<other>\d{2})-(?P<year>(?:19|20)\d{2})(?!\d)"
        r"(?:, (?P<hour>\d{2}) (?P<minute>\d{2}) (?P<second>\d{2}))?",
        # 20240120-12.56 - original name.ext. Before the next, as that name may be in UTC.
        _YMD + r"-(?P<hour>\d{2})\.(?P<minute>\d{2}) - ",
        # VID_20120323_165044.ext / 20160703_095609.ext / Screenshot_20200101-120000.ext
        _YMD + r"[_-](?P<hour>\d{2})(?P<minute>\d{2})(?P<second>\d{2})",
        # IMG-20240120-WA0012.ext, from WhatsApp
        _YMD + r"-WA\d+",
        # 2015-04-02.ext
        _Y_M_D,
    )
]

# Names given by chat apps, or a random ID as used when an app saves a picture.
_RESAVED_NAME = re.compile(
    r"-WA\d{4}|^WhatsApp |^signal-|^received_\d"
    r"|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
    re.IGNORECASE,
)


def looks_resaved(filename: str) -> bool:
    """Return True for names of files that were probably received or saved by an app."""
    return _RESAVED_NAME.search(filename) is not None


def is_epoch_sentinel(dt: datetime.datetime) -> bool:
    """Return True if *dt* is a known "timestamp not set" epoch value."""
    for sentinel in _EPOCH_SENTINELS:
        if dt == sentinel:
            return True
    return False


def _parse_filename_datetime(
    file_path: Path, *, month_first: bool = False
) -> Optional[datetime.datetime]:
    """Try to extract a capture date from the filename.

    *month_first* is for names with American dates, like ``08-03-2024`` for 3 August.
    """
    text = file_path.stem
    for pattern in _FILENAME_DATE_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        found = {name: int(value) for name, value in match.groupdict().items() if value}
        if "first" in found:
            orders = [("day", "month"), ("month", "day")]
            if month_first:
                orders.reverse()
        else:
            orders = [("", "")]
        for first, other in orders:
            # If one order is impossible, as in 08-24-2024, it must be the other.
            parts = {**found, first: found.get("first", 0), other: found.get("other", 0)}
            try:
                return datetime.datetime(
                    parts["year"],
                    parts["month"],
                    parts["day"],
                    parts.get("hour", 0),
                    parts.get("minute", 0),
                    parts.get("second", 0),
                )
            except ValueError:
                continue
    return None


def has_month_first(filename: str) -> bool:
    """Return True if the name has a date that is only possible with the month first."""
    match = re.search(r"(?<!\d)(\d{2})-(\d{2})-(?:19|20)\d{2}(?!\d)", filename)
    return match is not None and int(match[1]) <= 12 < int(match[2]) <= 31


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


def get_datetime_sources(
    file_path: Path, *, month_first: bool = False
) -> dict[str, Optional[datetime.datetime]]:
    """Return all candidate capture dates found for a file and its companion.

    These are the dates of :func:`_get_own_datetime_sources`, plus ``companion``: for
    the video of a Live Photo, the local time at which the picture was taken.
    """
    sources = _get_own_datetime_sources(file_path, month_first=month_first)
    sources["companion"] = None
    picture = find_companion(file_path)
    if picture is None:
        return sources

    picture_sources = _get_own_datetime_sources(picture, month_first=month_first)
    source = select_capture_source(picture_sources, picture.suffix)
    if source in ("json_photo", "json_creation"):
        # One JSON describes both files. It is not local time, so do not claim that.
        sources[source] = sources[source] or picture_sources[source]
    elif source is not None:
        sources["companion"] = picture_sources[source]
    return sources


def find_companion(file_path: Path) -> Optional[Path]:
    """Return the picture that *file_path* is the Live Photo video of, if any."""
    for picture in iter_companion_pictures(file_path):
        try:
            picture_date = select_capture_datetime(
                _get_own_datetime_sources(picture), picture.suffix
            )
        except Exception:  # A damaged picture must not take the video down with it
            continue
        own = _get_own_datetime_sources(file_path)
        own_dates = [own[key] for key in ("embedded_local", "embedded", "json_photo", "filename")]
        if picture_date is None or all(
            date is None or is_epoch_sentinel(date) or abs(date - picture_date) <= _MAX_UTC_OFFSET
            for date in own_dates
        ):
            return picture
    return None


def _get_own_datetime_sources(
    file_path: Path, *, month_first: bool = False
) -> dict[str, Optional[datetime.datetime]]:
    """Return all candidate capture dates found for the file itself.

    Keys:
      - ``embedded_local``: local time that iPhones store in a video. The container date
        of such a video is left out, as it changes to the time of export.
      - ``embedded``: EXIF/container date
      - ``json_photo``: Takeout JSON ``photoTakenTime``
      - ``json_creation``: Takeout JSON ``creationTime``
      - ``filename``: date parsed from the filename
    """
    photo_taken, creation = _takeout_capture_datetimes(file_path)
    from_filename = _parse_filename_datetime(file_path, month_first=month_first)
    is_video = file_path.suffix.lower() in VIDEO_EXTENSIONS
    embedded_local = video_funcs.get_local_capture_datetime(file_path) if is_video else None
    embedded = _embedded_capture_datetime(file_path) if embedded_local is None else None
    if embedded is not None and is_video:
        embedded = _fix_quicktime_epoch(embedded, (photo_taken, from_filename))
    return {
        "embedded_local": embedded_local,
        "embedded": embedded,
        "json_photo": photo_taken,
        "json_creation": creation,
        "filename": from_filename,
    }


def _fix_quicktime_epoch(
    embedded: datetime.datetime, others: Iterable[Optional[datetime.datetime]]
) -> datetime.datetime:
    """Correct a video date that is 66 years too early, if another source confirms it."""
    if embedded >= _EPOCH_SENTINELS[1]:
        return embedded
    corrected = embedded + _QUICKTIME_TO_UNIX
    if any(other is not None and _same_date(corrected, other) for other in others):
        return corrected
    return embedded


def _same_date(a: datetime.datetime, b: datetime.datetime) -> bool:
    """Return True if the calendar dates are at most one day apart (timezones differ)."""
    return abs((a.date() - b.date()).days) <= 1


def _group_dates(sources: Mapping[str, datetime.datetime]) -> list[list[str]]:
    """Cluster the sources whose dates are within one day of each other."""
    clusters: list[list[str]] = []
    for name, value in sources.items():
        for cluster in clusters:
            if all(_same_date(value, sources[other]) for other in cluster):
                cluster.append(name)
                break
        else:
            clusters.append([name])
    return clusters


def _is_suspicious(date: datetime.datetime, suffix: str) -> bool:
    """Return True if a date probably comes from a clock that was not set.

    Such a clock counts from the start of 1904 or 1970. Digital video did not exist
    before then, so an older one is a misread clock.
    """
    is_old_video = suffix.lower() in VIDEO_EXTENSIONS and date.year < 1970
    return date.year in (1904, 1970) or is_old_video


def has_suspicious_date(sources: Mapping[str, Optional[datetime.datetime]], suffix: str) -> bool:
    """Return True if every date for when the file was made is from an unset clock.

    If only some are, the others disagree with them, and it is a conflict instead.
    """
    dates = [
        date
        for name, date in sources.items()
        if name != "json_creation" and date is not None and not is_epoch_sentinel(date)
    ]
    return bool(dates) and all(_is_suspicious(date, suffix) for date in dates)


def is_utc(source: str, suffix: str) -> bool:
    """Return True if dates from *source* are UTC. Photos embed local time, videos UTC."""
    if source == "embedded":
        return suffix.lower() in VIDEO_EXTENSIONS
    return source in ("json_photo", "json_creation")


def _is_local_version(filename: Optional[datetime.datetime], utc: datetime.datetime) -> bool:
    """Return True if the filename has the local time of the moment *utc*.

    Midnight means that the filename only has a date. Without a difference there
    is nothing to gain, and the filename may itself be UTC, as on Google Pixel.
    """
    if filename is None or filename.time() == datetime.time():
        return False
    return _MIN_UTC_OFFSET <= abs(filename - utc) <= _MAX_UTC_OFFSET


def select_capture_source(
    sources: Mapping[str, Optional[datetime.datetime]], suffix: str
) -> Optional[str]:
    """Pick which of the available sources to take the capture date from.

    The strategy is consensus first: if two or more independent sources agree
    within a day, use that date. This handles the common QuickTime-epoch
    misread without discarding genuine historical dates just because they are
    old.

    If no consensus exists, fall back to source priority. For images the
    embedded EXIF date is usually most trustworthy; for videos the container
    metadata is the one most likely to contain epoch bugs, so JSON and filename
    take precedence.

    If that gives a UTC time, and the filename has the same moment in local time,
    the filename is used instead.

    The video of a Live Photo always follows its picture, so that they sort together.

    Dates from a clock that was not set are only used if there is nothing else. Even
    the upload time is better: it is at least after the picture was taken.
    """
    trusted = {
        name: date
        for name, date in sources.items()
        if date is not None and not is_epoch_sentinel(date) and not _is_suspicious(date, suffix)
    }
    sources = trusted or sources
    if sources.get("companion") is not None:
        return "companion"
    source = _most_reliable_source(sources, suffix)
    if source is not None and is_utc(source, suffix):
        date = sources[source]
        if date is not None and _is_local_version(sources.get("filename"), date):
            return "filename"
    return source


def _most_reliable_source(
    sources: Mapping[str, Optional[datetime.datetime]], suffix: str
) -> Optional[str]:
    usable = {k: v for k, v in sources.items() if v is not None and not is_epoch_sentinel(v)}

    # creationTime is when the file was uploaded to Google, not when it was taken.
    # It is a last resort, and must not help outvote the camera.
    clusters = _group_dates({k: v for k, v in usable.items() if k != "json_creation"})
    largest = max(clusters, key=len, default=[])
    if len(largest) >= 2:
        return largest[0]

    if suffix.lower() in IMAGE_EXTENSIONS:
        priority: tuple[str, ...] = ("embedded", "json_photo", "filename", "json_creation")
    else:
        priority = ("embedded_local", "json_photo", "filename", "embedded", "json_creation")
    return next((source for source in priority if source in usable), None)


def select_capture_datetime(
    sources: Mapping[str, Optional[datetime.datetime]], suffix: str
) -> Optional[datetime.datetime]:
    """Return the date of the source picked by :func:`select_capture_source`."""
    source = select_capture_source(sources, suffix)
    return sources[source] if source is not None else None


def get_date_warnings(
    source: Optional[str], date: Optional[datetime.datetime], suffix: str
) -> list[WarningTag]:
    """Return what is uncertain about a *date* that came from *source*."""
    if source is None or date is None:
        return [WarningTag.NO_DATE]

    warnings = []
    if source == "json_creation":
        warnings.append(WarningTag.UPLOAD_DATE)
    if is_utc(source, suffix):
        warnings.append(WarningTag.UTC_TIME)
    return warnings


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
        if value is not None and key != "json_creation" and not is_epoch_sentinel(value)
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

    picture = find_companion(file_path)
    return get_gps(picture) if picture is not None else (None, None)


def get_author(file_path: Path) -> Optional[str]:
    """Return a hash of the camera. Videos only have one if they belong to a picture."""
    return image_funcs.get_device_fingerprint(find_companion(file_path) or file_path)
