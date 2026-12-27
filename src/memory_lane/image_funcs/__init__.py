import datetime
import hashlib
from pathlib import Path, PosixPath

import pillow_heif  # type: ignore
from PIL import ExifTags, Image

from memory_lane.constants import EXIF_DEVICE, EXIF_DEVICE_FINGERPRINT, IMAGE_EXTENSIONS

# Register HEIF/HEIC support for Pillow
pillow_heif.register_heif_opener()


def _dms_to_float(dms, ref):
    """Convert PIL GPS DMS rationals to a signed decimal coordinate."""
    degrees = dms[0][0] / dms[0][1]
    minutes = dms[1][0] / dms[1][1]
    seconds = dms[2][0] / dms[2][1]
    value = degrees + minutes / 60 + seconds / 3600
    if ref in ("S", "W"):
        value = -value
    return value


def get_exif_gps(file_path: Path) -> tuple[float | None, float | None]:
    """Read GPS latitude/longitude from a JPEG/HEIC/PNG EXIF, if present."""
    try:
        with Image.open(file_path) as img:
            exif = img.getexif()
            if not exif:
                return None, None
            gps_info = exif.get(ExifTags.Base.GPSInfo)
            if not gps_info:
                return None, None
            gps = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_info.items()}
            lat = gps.get("GPSLatitude")
            lat_ref = gps.get("GPSLatitudeRef")
            lon = gps.get("GPSLongitude")
            lon_ref = gps.get("GPSLongitudeRef")
            if lat and lon:
                return _dms_to_float(lat, lat_ref), _dms_to_float(lon, lon_ref)
    except Exception:
        return None, None
    return None, None


def get_image_metadata():

    return


def get_capture_datetime(file_path: Path) -> datetime.datetime | None:

    with Image.open(file_path) as img:
        exif = img.getexif()

        if not exif:
            return None

        creation_time_str = exif.get(ExifTags.Base.DateTime)

    if not creation_time_str:
        return None

    return datetime.datetime.strptime(creation_time_str, "%Y:%m:%d %H:%M:%S")


def get_device_fingerprint(file_path: Path):

    if file_path.suffix not in IMAGE_EXTENSIONS:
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
