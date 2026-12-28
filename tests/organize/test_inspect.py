"""Tests for the ``memory-lane organize inspect`` command."""

from datetime import datetime
from pathlib import Path

from PIL import ExifTags, Image

from memory_lane.organize.inspect import inspect_media


def _create_image(path: Path, *, exif_datetime: datetime | None = None) -> None:
    img = Image.new("RGB", (10, 10), color="red")
    if exif_datetime is not None:
        exif = img.getexif()
        exif[ExifTags.Base.DateTime] = exif_datetime.strftime("%Y:%m:%d %H:%M:%S")
        img.save(path, exif=exif)
    else:
        img.save(path)


def test_inspect_returns_error_for_unsupported_file(tmp_path: Path) -> None:
    unsupported = tmp_path / "notes.txt"
    unsupported.write_text("hello")
    result = inspect_media(unsupported)
    assert "error" in result
    assert "unsupported" in result["error"].lower()


def test_inspect_image_shows_embedded_exif_date(tmp_path: Path) -> None:
    taken = datetime(2023, 6, 10, 14, 22, 1)
    img = tmp_path / "photo.jpg"
    _create_image(img, exif_datetime=taken)

    result = inspect_media(img)
    assert result["path"] == str(img)
    assert result["sources"]["embedded"].get("DateTime") == taken.strftime("%Y:%m:%d %H:%M:%S")
    assert result["selected"] == taken.isoformat()
    assert not result["date_conflict"]


def test_inspect_video_uses_filename_date(tmp_path: Path) -> None:
    video = tmp_path / "VID_20120323_165044.mp4"
    video.write_text("dummy mp4")

    result = inspect_media(video)
    assert result["sources"]["filename"] == "2012-03-23T16:50:44"
    assert result["selected"].startswith("2012-03-23")
