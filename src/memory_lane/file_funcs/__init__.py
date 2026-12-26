import datetime
import logging
import os
from hashlib import md5
from pathlib import Path
from typing import Dict, List, Optional

from hachoir.metadata import extractMetadata  # type: ignore
from hachoir.parser import createParser  # type: ignore
from hachoir.stream import InputIOStream  # type: ignore
from PIL import ExifTags, Image

from memory_lane import image_funcs, takeout, video_funcs
from memory_lane.constants import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS


def get_capture_datetime(file_path: Path) -> Optional[datetime.datetime]:
    """Get the capture date from embedded metadata or a Takeout side-car JSON.

    Unlike :func:`get_datetime`, this does *not* fall back to the file
    modification time, which makes it suitable for auditing missing metadata.
    """
    if file_path.suffix.lower() in IMAGE_EXTENSIONS:
        time = image_funcs.get_capture_datetime(file_path)
    elif file_path.suffix.lower() in VIDEO_EXTENSIONS:
        time = video_funcs.get_capture_datetime(file_path)
    else:
        time = None

    if time is None:
        time = takeout.get_takeout_capture_datetime(file_path)

    return time


def get_datetime(file_path: Path) -> Optional[datetime.datetime]:
    """Get the capture date, falling back to file modification time if needed."""
    time = get_capture_datetime(file_path)
    if time is None:
        stat = os.stat(file_path)
        return datetime.datetime.fromtimestamp(stat.st_mtime)
    return time


def get_gps(file_path: Path) -> tuple[Optional[float], Optional[float]]:
    """Get GPS coordinates from Takeout metadata or embedded EXIF."""
    meta_path = takeout.find_takeout_metadata(file_path)
    if meta_path is not None:
        lat, lon = takeout.parse_takeout_gps(meta_path)
        if lat is not None and lon is not None:
            return lat, lon

    if file_path.suffix.lower() in IMAGE_EXTENSIONS:
        return image_funcs.get_exif_gps(file_path)

    return None, None


def rename_file(path1: Path, path2: Path):
    path1.rename(path2)
