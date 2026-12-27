import datetime
from pathlib import Path

from hachoir.metadata import extractMetadata  # type: ignore
from hachoir.parser import createParser  # type: ignore

DATE_PROPERTY = "creation_date"

# TODO Not possible to get device information?


def get_duration(file_path: Path) -> datetime.timedelta | None:
    """Return the length of a video, or None if it cannot be read."""
    metadata = extractMetadata(createParser(str(file_path)))
    if not metadata or not metadata.has("duration"):
        return None
    duration = metadata.get("duration")
    return duration if isinstance(duration, datetime.timedelta) else None


def get_capture_datetime(file_path: Path):

    parser = createParser(str(file_path))
    metadata = extractMetadata(parser)

    if not metadata:
        return None

    if not metadata.has(DATE_PROPERTY):
        return None

    time = metadata.get(DATE_PROPERTY)

    if time is None:
        return None

    # Some containers carry a timezone. The rest of the code compares naive UTC times.
    if isinstance(time, datetime.datetime) and time.tzinfo is not None:
        time = time.astimezone(datetime.timezone.utc).replace(tzinfo=None)

    return time
