"""Builders shared by the edge-case tests."""

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import ExifTags, Image

from memory_lane.cli import main

EXIF_FORMAT = "%Y:%m:%d %H:%M:%S"


def make_image(
    path: Path,
    *,
    original: datetime | str | None = None,
    modified: datetime | str | None = None,
    model: str | None = None,
    extra: dict[ExifTags.Base, str] | None = None,
    gps: tuple[Any, ...] | None = None,
    color: int = 0,
) -> Path:
    """Write a tiny image. Give files a different *color* to make their content differ.

    *original* is EXIF DateTimeOriginal and *modified* is EXIF DateTime. *extra*
    holds other tags for the Exif sub-directory. *gps* is
    ``(lat_dms, lat_ref, lon_dms, lon_ref)``.
    """

    def text(value: datetime | str) -> str:
        return value.strftime(EXIF_FORMAT) if isinstance(value, datetime) else value

    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (8, 8), color=(color % 256, color // 256, 0))
    exif = img.getexif()
    if original is not None:
        exif.get_ifd(ExifTags.IFD.Exif)[ExifTags.Base.DateTimeOriginal] = text(original)
    if modified is not None:
        exif[ExifTags.Base.DateTime] = text(modified)
    if model is not None:
        exif[ExifTags.Base.Model] = model
    for tag, value in (extra or {}).items():
        exif.get_ifd(ExifTags.IFD.Exif)[tag] = value
    if gps is not None:
        ifd = exif.get_ifd(ExifTags.IFD.GPSInfo)
        ifd[ExifTags.GPS.GPSLatitude], ifd[ExifTags.GPS.GPSLatitudeRef] = gps[0], gps[1]
        ifd[ExifTags.GPS.GPSLongitude], ifd[ExifTags.GPS.GPSLongitudeRef] = gps[2], gps[3]
    img.save(path, exif=exif)
    return path


def make_sidecar(
    path: Path,
    *,
    taken: datetime | None = None,
    uploaded: datetime | None = None,
    title: str | None = None,
    geo: tuple[float, float] | None = None,
) -> Path:
    """Write a Takeout JSON to exactly *path*. Times are UTC, as in a real export."""
    data: dict[str, Any] = {}
    for field, value in (("photoTakenTime", taken), ("creationTime", uploaded)):
        if value is not None:
            epoch = int(value.replace(tzinfo=timezone.utc).timestamp())
            data[field] = {"timestamp": str(epoch)}
    if title is not None:
        data["title"] = title
    if geo is not None:
        data["geoData"] = {"latitude": geo[0], "longitude": geo[1]}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict[str, Any]]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def parse(csv_path: Path, *files: Path) -> list[dict[str, str]]:
    """Run ``memory-lane organize parse`` and return the CSV rows."""
    assert main(["organize", "parse", *map(str, files), "-o", str(csv_path)]) == 0
    return read_csv(csv_path)


def media_in(folder: Path) -> list[Path]:
    """Everything below *folder*, except undo logs."""
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix != ".jsonl")
