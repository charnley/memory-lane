"""Video container metadata extraction (duration, creation date, Apple local date)."""

import datetime
import struct
from pathlib import Path
from typing import Iterator

from hachoir.metadata import extractMetadata  # type: ignore
from hachoir.parser import createParser  # type: ignore

DATE_PROPERTY = "creation_date"

_APPLE_DATE_KEY = b"com.apple.quicktime.creationdate"
_QUICKTIME_EXTENSIONS = (".mov", ".mp4")
_MAX_MOOV_SIZE = 256 * 1024 * 1024


def get_duration(file_path: Path) -> datetime.timedelta | None:
    """Return the length of a video, or None if it cannot be read."""
    metadata = extractMetadata(createParser(str(file_path)))
    if not metadata or not metadata.has("duration"):
        return None
    duration = metadata.get("duration")
    return duration if isinstance(duration, datetime.timedelta) else None


def _iter_atoms(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    """Yield (type, content) of the QuickTime atoms in *data*."""
    position = 0
    while position + 8 <= len(data):
        size, kind = struct.unpack_from(">I4s", data, position)
        header = 8
        if size == 1 and position + 16 <= len(data):
            (size,) = struct.unpack_from(">Q", data, position + 8)
            header = 16
        elif size == 0:  # Until the end
            size = len(data) - position
        if size < header:
            return
        yield kind, data[position + header : position + size]
        position += size


def _read_moov(file_path: Path) -> bytes:
    """Return the metadata part of a video, skipping over the video itself."""
    with open(file_path, "rb") as f:
        while len(head := f.read(8)) == 8:
            size, kind = struct.unpack(">I4s", head)
            header = 8
            if size == 1:
                extended = f.read(8)
                if len(extended) < 8:
                    return b""
                (size,) = struct.unpack(">Q", extended)
                header = 16
            if kind == b"moov":
                content = size - header if size else -1
                return f.read(content) if content <= _MAX_MOOV_SIZE else b""
            if size < header:
                return b""
            f.seek(size - header, 1)
    return b""


def get_apple_creation_date(file_path: Path) -> str | None:
    """Return the raw date that iPhones store, like ``2024-08-24T15:58:33+0200``."""
    if file_path.suffix.lower() not in _QUICKTIME_EXTENSIONS:
        return None
    moov = dict(_iter_atoms(_read_moov(file_path)))
    meta = dict(_iter_atoms(moov.get(b"meta", b"")))
    if b"keys" not in meta:  # In MP4, unlike MOV, four bytes come first
        meta = dict(_iter_atoms(moov.get(b"meta", b"")[4:]))

    # "keys" lists the names. "ilst" has the values, by position in that list.
    names = [name for _namespace, name in _iter_atoms(meta.get(b"keys", b"")[8:])]
    if _APPLE_DATE_KEY not in names:
        return None
    position = struct.pack(">I", names.index(_APPLE_DATE_KEY) + 1)
    item = dict(_iter_atoms(meta.get(b"ilst", b""))).get(position, b"")
    value = dict(_iter_atoms(item)).get(b"data", b"")[8:]
    return value.decode("utf-8", errors="replace") or None


def get_local_capture_datetime(file_path: Path) -> datetime.datetime | None:
    """Return the local time at which an iPhone recorded a video.

    Unlike the container date, it survives exporting and sharing.
    """
    value = get_apple_creation_date(file_path)
    if value is None or value.endswith("Z"):  # Z is UTC, so not known to be local
        return None
    try:
        return datetime.datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return None


def get_capture_datetime(file_path: Path):
    parser = createParser(str(file_path))
    metadata = extractMetadata(parser)

    if not metadata:
        return None

    if not metadata.has(DATE_PROPERTY):
        return None

    time = metadata.get(DATE_PROPERTY)

    if not isinstance(time, datetime.datetime):
        return None

    # Some containers carry a timezone. The rest of the code compares naive UTC times.
    if time.tzinfo is not None:
        time = time.astimezone(datetime.timezone.utc).replace(tzinfo=None)

    return time
