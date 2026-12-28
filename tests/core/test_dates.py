"""Tests for date extraction, validation, and conflict detection."""

import csv
from datetime import datetime, timezone
from pathlib import Path

from PIL import ExifTags, Image

from memory_lane.cli import main
from memory_lane.core.metadata import get_capture_datetime, has_date_conflict


def _make_takeout_meta(
    media_path: Path, timestamp: datetime, field: str = "photoTakenTime"
) -> Path:
    epoch = int(timestamp.replace(tzinfo=timezone.utc).timestamp())
    meta = {
        "title": media_path.name,
        field: {
            "timestamp": str(epoch),
            "formatted": timestamp.strftime("%d %b %Y, %H:%M:%S UTC"),
        },
    }
    meta_path = media_path.parent / f"{media_path.name}.supplemental-metadata.json"
    meta_path.write_text(str(meta).replace("'", '"'), encoding="utf-8")
    return meta_path


def _create_image(path: Path, *, exif_datetime: datetime | None = None) -> None:
    img = Image.new("RGB", (10, 10), color="red")
    if exif_datetime is not None:
        exif = img.getexif()
        exif[ExifTags.Base.DateTime] = exif_datetime.strftime("%Y:%m:%d %H:%M:%S")
        img.save(path, exif=exif)
    else:
        img.save(path)


def _read_csv_rows(csv_path: Path) -> tuple[object, list[dict[str, str]]]:
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
    return reader.fieldnames or [], rows


def test_get_capture_datetime_ignores_bogus_exif(tmp_path: Path) -> None:
    bogus_exif = datetime(1946, 3, 23, 15, 51, 15)
    good_json = datetime(2012, 3, 23, 15, 50, 44)
    img = tmp_path / "VID_20120323_165044.mp4"
    # Use .jpg extension so we can inject EXIF easily, but file pattern includes VID_*.
    img = img.with_suffix(".jpg")
    _create_image(img, exif_datetime=bogus_exif)
    _make_takeout_meta(img, good_json, field="photoTakenTime")

    captured = get_capture_datetime(img)
    # JSON and filename agree against EXIF. The filename has the local time.
    assert captured == datetime(2012, 3, 23, 16, 50, 44)


def test_date_conflict_is_flagged_as_error(tmp_path: Path) -> None:
    exif_dt = datetime(2023, 6, 10, 14, 22, 1)
    json_dt = datetime(2024, 6, 10, 14, 22, 1)
    img = tmp_path / "photo.jpg"
    _create_image(img, exif_datetime=exif_dt)
    _make_takeout_meta(img, json_dt, field="photoTakenTime")

    csv_path = tmp_path / "audit.csv"
    main(["organize", "parse", str(img), "--log-level", "ERROR", "-o", str(csv_path)])

    _header, rows = _read_csv_rows(csv_path)
    errors = rows[0]["errors"].split(",")
    warnings = rows[0]["warnings"].split(",")
    assert "date_conflict" in errors
    assert "date_conflict" not in warnings
    assert "embedded=" in rows[0]["date_sources"]
    assert "json_photo=" in rows[0]["date_sources"]


def test_filename_date_parsed_for_video(tmp_path: Path) -> None:
    video = tmp_path / "VID_20120323_165044.mp4"
    video.write_text("dummy video content")

    csv_path = tmp_path / "audit.csv"
    main(["organize", "parse", str(video), "--log-level", "ERROR", "-o", str(csv_path)])

    _header, rows = _read_csv_rows(csv_path)
    assert rows[0]["datetime"].startswith("2012-03-23")
    assert "filename=" in rows[0]["date_sources"]


def test_has_date_conflict_requires_different_dates() -> None:
    sources_same = {
        "embedded": datetime(2023, 6, 10, 10, 0, 0),
        "json_photo": datetime(2023, 6, 10, 14, 30, 0),
    }
    assert not has_date_conflict(sources_same)

    sources_different = {
        "embedded": datetime(2023, 6, 10, 10, 0, 0),
        "json_photo": datetime(2024, 6, 10, 10, 0, 0),
    }
    assert has_date_conflict(sources_different)

    sources_one = {
        "embedded": datetime(2023, 6, 10, 10, 0, 0),
        "json_photo": None,
    }
    assert not has_date_conflict(sources_one)
