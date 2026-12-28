"""Tests for Google Photos / Google Takeout side-car metadata handling."""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path, PosixPath

from PIL import ExifTags, Image

from memory_lane import enumerate_files
from memory_lane.constants import COLUMN_BEST_NAME, COLUMN_DATETIME, COLUMN_FILENAME
from memory_lane.core.formats.google_photos import (
    find_takeout_metadata,
    get_takeout_capture_datetime,
    parse_takeout_datetime,
)


def _make_takeout_meta(
    media_path: Path, timestamp: datetime, field: str = "photoTakenTime"
) -> Path:
    """Write a fake Takeout side-car JSON next to *media_path*."""
    epoch = int(timestamp.replace(tzinfo=timezone.utc).timestamp())
    meta = {
        "title": media_path.name,
        field: {
            "timestamp": str(epoch),
            "formatted": timestamp.strftime("%d %b %Y, %H:%M:%S UTC"),
        },
    }
    meta_path = media_path.parent / f"{media_path.name}.supplemental-metadata.json"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    return meta_path


def _create_image(path: Path, *, exif_datetime: datetime | None = None) -> None:
    img = Image.new("RGB", (10, 10), color="red")
    if exif_datetime is not None:
        exif = img.getexif()
        exif[ExifTags.Base.DateTime] = exif_datetime.strftime("%Y:%m:%d %H:%M:%S")
        img.save(path, exif=exif)
    else:
        img.save(path)


def test_find_takeout_metadata(tmp_path: Path) -> None:
    media = tmp_path / "my_photo.jpg"
    media.write_text("")
    meta = tmp_path / "my_photo.jpg.supplemental-metadata.json"
    meta.write_text("{}")

    assert find_takeout_metadata(media) == meta
    assert find_takeout_metadata(tmp_path / "missing.jpg") is None


def test_parse_takeout_datetime_uses_photo_taken_time(tmp_path: Path) -> None:
    taken = datetime(2021, 12, 25, 6, 30, 0)
    created = datetime(2022, 1, 1, 0, 0, 0)
    meta_path = _make_takeout_meta(tmp_path / "dummy.jpg", taken, field="photoTakenTime")

    # Add an earlier creationTime to prove photoTakenTime is preferred.
    data = json.loads(meta_path.read_text(encoding="utf-8"))
    data["creationTime"] = {
        "timestamp": str(int(created.replace(tzinfo=timezone.utc).timestamp())),
        "formatted": created.strftime("%d %b %Y, %H:%M:%S UTC"),
    }
    meta_path.write_text(json.dumps(data), encoding="utf-8")

    assert parse_takeout_datetime(meta_path) == taken


def test_parse_takeout_datetime_falls_back_to_creation_time(tmp_path: Path) -> None:
    created = datetime(2020, 5, 17, 10, 0, 0)
    meta_path = _make_takeout_meta(tmp_path / "dummy.mp4", created, field="creationTime")
    assert parse_takeout_datetime(meta_path) == created


def test_takeout_date_used_for_image_without_exif(tmp_path: Path) -> None:
    taken = datetime(2021, 7, 4, 14, 30, 0)
    img_path = tmp_path / "screenshot.png"
    _create_image(img_path)
    _make_takeout_meta(img_path, taken)

    df = enumerate_files(PosixPath(tmp_path))
    assert len(df) == 1
    row = df.row(0, named=True)
    assert row[COLUMN_FILENAME] == "screenshot.png"
    assert row[COLUMN_DATETIME] == taken
    assert "2021-07-04-1430-00" in row[COLUMN_BEST_NAME]


def test_exif_date_takes_precedence_over_takeout(tmp_path: Path) -> None:
    exif_dt = datetime(2023, 1, 1, 12, 0, 0)
    takeout_dt = datetime(2022, 6, 15, 8, 0, 0)

    img_path = tmp_path / "photo.jpg"
    _create_image(img_path, exif_datetime=exif_dt)
    _make_takeout_meta(img_path, takeout_dt)

    df = enumerate_files(PosixPath(tmp_path))
    assert df.row(0, named=True)[COLUMN_DATETIME] == exif_dt


def test_takeout_date_used_for_video_without_embedded_metadata(tmp_path: Path) -> None:
    taken = datetime(2019, 9, 25, 12, 11, 35)
    video_path = tmp_path / "clip.mov"
    video_path.write_text("dummy video content")
    _make_takeout_meta(video_path, taken)

    # Set a recent modification time so we can be sure it is not used.
    video_path.touch()
    # Move mtime back to guarantee it differs from the takeout date.
    new_mtime = (taken - timedelta(days=365)).timestamp()
    os.utime(video_path, (new_mtime, new_mtime))

    df = enumerate_files(PosixPath(tmp_path))
    assert len(df) == 1
    assert df.row(0, named=True)[COLUMN_DATETIME] == taken


def test_get_takeout_capture_datetime_returns_none_without_sidecar(tmp_path: Path) -> None:
    img_path = tmp_path / "orphan.png"
    _create_image(img_path)
    assert get_takeout_capture_datetime(img_path) is None


def test_parse_takeout_datetime_returns_none_for_malformed_file(tmp_path: Path) -> None:
    bad_meta = tmp_path / "bad.png.supplemental-metadata.json"
    bad_meta.write_text("not json", encoding="utf-8")
    assert parse_takeout_datetime(bad_meta) is None


def test_enumerate_files_auto_recurse_for_takeout_dump(tmp_path: Path) -> None:
    """A folder with Takeout side-cars in subfolders is automatically scanned recursively."""
    album_dir = tmp_path / "Takeout" / "Google Photos" / "Album"
    album_dir.mkdir(parents=True)
    taken = datetime(2020, 8, 15, 20, 0, 0)
    img_path = album_dir / "photo.png"
    _create_image(img_path)
    _make_takeout_meta(img_path, taken)

    df = enumerate_files(PosixPath(tmp_path))
    assert len(df) == 1
    row = df.row(0, named=True)
    assert row[COLUMN_FILENAME] == "Takeout/Google Photos/Album/photo.png"
    assert row[COLUMN_DATETIME] == taken


def test_enumerate_files_stays_flat_for_regular_folder(tmp_path: Path) -> None:
    """A plain folder without Takeout markers is scanned flat."""
    (tmp_path / "sub").mkdir()
    _create_image(tmp_path / "root.jpg")
    _create_image(tmp_path / "sub" / "nested.jpg")

    df = enumerate_files(PosixPath(tmp_path))
    assert len(df) == 1
    assert df.row(0, named=True)[COLUMN_FILENAME] == "root.jpg"
