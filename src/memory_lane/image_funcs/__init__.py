import datetime
import hashlib
import math
from pathlib import Path, PosixPath

import pillow_heif  # type: ignore
from PIL import ExifTags, Image

from memory_lane.constants import EXIF_DEVICE, EXIF_DEVICE_FINGERPRINT, IMAGE_EXTENSIONS

# Register HEIF/HEIC support for Pillow
pillow_heif.register_heif_opener()


def _dms_to_float(dms, ref) -> float | None:
    """Convert degrees/minutes/seconds to a signed decimal coordinate."""
    degrees, minutes, seconds = (float(x) for x in dms)
    value = degrees + minutes / 60 + seconds / 3600
    if not math.isfinite(value):
        return None
    return -value if ref in ("S", "W") else value


def get_exif_gps(file_path: Path) -> tuple[float | None, float | None]:
    """Read GPS latitude/longitude from a JPEG/HEIC/PNG EXIF, if present."""
    try:
        with Image.open(file_path) as img:
            gps = img.getexif().get_ifd(ExifTags.IFD.GPSInfo)
        lat = _dms_to_float(gps[ExifTags.GPS.GPSLatitude], gps.get(ExifTags.GPS.GPSLatitudeRef))
        lon = _dms_to_float(gps[ExifTags.GPS.GPSLongitude], gps.get(ExifTags.GPS.GPSLongitudeRef))
    except Exception:  # Missing or malformed; GPS is optional
        return None, None
    if lat is None or lon is None:
        return None, None
    return lat, lon


def get_image_metadata():

    return


def get_exif_dates(file_path: Path) -> dict[str, str]:
    """Return the raw EXIF date strings, most trustworthy first.

    ``DateTimeOriginal`` is when the picture was taken. ``DateTime`` is when the
    file was last changed, so editing software overwrites it.
    """
    with Image.open(file_path) as img:
        exif = img.getexif()
        details = exif.get_ifd(ExifTags.IFD.Exif)

    dates: dict[str, str] = {}
    for tag in (
        ExifTags.Base.DateTimeOriginal,
        ExifTags.Base.DateTimeDigitized,
        ExifTags.Base.DateTime,
    ):
        # The first two belong in the Exif sub-directory, but not all software agrees.
        value = details.get(tag) or exif.get(tag)
        if value:
            dates[tag.name] = str(value)
    return dates


def get_capture_datetime(file_path: Path) -> datetime.datetime | None:
    """Return the first valid EXIF date. Placeholders like ``0000:00:00`` are ignored."""
    for value in get_exif_dates(file_path).values():
        try:
            return datetime.datetime.strptime(value.strip("\0 "), "%Y:%m:%d %H:%M:%S")
        except ValueError:
            continue
    return None


def get_device_fingerprint(file_path: Path):

    if file_path.suffix.lower() not in IMAGE_EXTENSIONS:
        return None

    with Image.open(file_path) as img:
        exif = img.getexif()

        if not exif:
            return None

        device_model = exif.get(ExifTags.Base.Model)
        # device_make = exif.get(ExifTags.Base.Make)
        # device_software = exif.get(ExifTags.Base.Software)

    # fp = {
    #     EXIF_DEVICE: device_model,
    #     EXIF_MAKE: device_make,
    #     EXIF_SOFTWARE: device_software,
    # }

    if device_model is not None:

        sha1 = hashlib.sha1()
        sha1.update(device_model.encode())
        return sha1.hexdigest()

    return None
