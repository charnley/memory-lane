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


def get_device_fingerprint(file_path: Path) -> str | None:
    """Return a hash that identifies the camera as precisely as its EXIF allows.

    Uses make and model, plus the serial number or else the owner's name. Phones
    write neither, so two phones of the same model are indistinguishable. The
    software version is left out on purpose: it would turn one phone into a new
    device after every update.
    """
    if file_path.suffix.lower() not in IMAGE_EXTENSIONS:
        return None

    with Image.open(file_path) as img:
        exif = img.getexif()
        details = exif.get_ifd(ExifTags.IFD.Exif)

    def read(tag: ExifTags.Base) -> str:
        return str(details.get(tag) or exif.get(tag) or "").strip("\0 ")

    model = read(ExifTags.Base.Model)
    if not model:
        return None

    parts = [read(ExifTags.Base.Make), model]
    serial = read(ExifTags.Base.BodySerialNumber)
    owner = read(ExifTags.Base.CameraOwnerName) or read(ExifTags.Base.Artist)
    if serial.strip("0"):  # Some cameras write only zeros
        parts += ["serial", serial]
    elif owner:
        parts += ["owner", owner]
    return hashlib.sha1("\0".join(parts).encode()).hexdigest()
