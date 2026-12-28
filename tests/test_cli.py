"""Tests for the ``memory-lane organize`` CLI."""

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PIL import ExifTags, Image

from memory_lane.cli import main


def _read_csv_rows(csv_path: Path) -> tuple[object, list[Any]]:
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        rows: list[Any] = list(reader)
    return reader.fieldnames or [], rows


def _read_csv_value(csv_path: Path, column: str, row_index: int = 0) -> str:
    _header, rows = _read_csv_rows(csv_path)
    return rows[row_index][column]


def _make_takeout_meta(media_path: Path, timestamp: datetime) -> Path:
    epoch = int(timestamp.replace(tzinfo=timezone.utc).timestamp())
    meta = {
        "title": media_path.name,
        "photoTakenTime": {
            "timestamp": str(epoch),
            "formatted": timestamp.strftime("%d %b %Y, %H:%M:%S UTC"),
        },
        "geoData": {
            "latitude": 12.34,
            "longitude": 56.78,
            "altitude": 0.0,
            "latitudeSpan": 0.0,
            "longitudeSpan": 0.0,
        },
    }
    meta_path = media_path.parent / f"{media_path.name}.supplemental-metadata.json"
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    return meta_path


def _create_image(path: Path, exif_datetime: datetime | None = None) -> None:
    img = Image.new("RGB", (10, 10), color="red")
    if exif_datetime is not None:
        exif = img.getexif()
        exif[ExifTags.Base.DateTime] = exif_datetime.strftime("%Y:%m:%d %H:%M:%S")
        img.save(path, exif=exif)
    else:
        img.save(path)


def test_parse_command_writes_audit_csv(tmp_path: Path) -> None:
    taken = datetime(2022, 5, 1, 10, 30, 0)
    img = tmp_path / "album" / "takeout.png"
    img.parent.mkdir()
    _create_image(img)
    _make_takeout_meta(img, taken)

    exif_dt = datetime(2023, 3, 15, 8, 0, 0)
    img_exif = tmp_path / "photo.jpg"
    _create_image(img_exif, exif_datetime=exif_dt)

    csv_path = tmp_path / "audit.csv"
    main(
        ["organize", "parse", str(img), str(img_exif), "--log-level", "ERROR", "-o", str(csv_path)]
    )

    assert csv_path.is_file()
    text = csv_path.read_text(encoding="utf-8")
    assert (
        "path,filename,datetime,date_sources,author,hash,origin,best_name,gps_latitude,gps_longitude,has_takeout,warnings,errors"
        in text
    )
    assert "takeout.png" in text
    assert "2022-05" in text
    assert "2022-05-01-1030-00" in text
    assert "2023-03-15-0800-00" in text


def test_move_command_renames_files_by_year_month(tmp_path: Path) -> None:
    taken = datetime(2022, 5, 1, 10, 30, 0)
    src_dir = tmp_path / "source" / "album"
    src_dir.mkdir(parents=True)
    img = src_dir / "takeout.png"
    _create_image(img)
    _make_takeout_meta(img, taken)

    csv_path = tmp_path / "audit.csv"
    main(["organize", "parse", str(img), "--log-level", "ERROR", "-o", str(csv_path)])

    best_name = _read_csv_value(csv_path, "best_name")
    target = tmp_path / "sorted"
    main(
        ["organize", "move", str(csv_path), str(target), "--by-year-month", "--log-level", "ERROR"]
    )

    expected = target / "2022-05" / best_name
    assert expected.is_file()
    assert not img.exists()


def test_parse_command_detects_edited_variants(tmp_path: Path) -> None:
    taken = datetime(2022, 5, 1, 10, 30, 0)
    original = tmp_path / "photo.jpg"
    edited = tmp_path / "photo-edited.jpg"
    _create_image(original, exif_datetime=taken)
    _create_image(edited)

    csv_path = tmp_path / "audit.csv"
    main(
        [
            "organize",
            "parse",
            str(original),
            str(edited),
            "--log-level",
            "ERROR",
            "-o",
            str(csv_path),
        ]
    )

    original_origin = _read_csv_value(csv_path, "origin", row_index=0)
    edited_origin = _read_csv_value(csv_path, "origin", row_index=1)
    edited_warnings = _read_csv_value(csv_path, "warnings", row_index=1)

    assert original_origin == "original"
    assert edited_origin == "edited"
    assert "google_variant" in edited_warnings.split(",")


def test_move_command_can_skip_google_variants(tmp_path: Path) -> None:
    taken = datetime(2022, 5, 1, 10, 30, 0)
    original = tmp_path / "source" / "photo.jpg"
    edited = tmp_path / "source" / "photo-edited.jpg"
    original.parent.mkdir(parents=True)
    _create_image(original, exif_datetime=taken)
    _create_image(edited)

    csv_path = tmp_path / "audit.csv"
    main(
        [
            "organize",
            "parse",
            str(original),
            str(edited),
            "--log-level",
            "ERROR",
            "-o",
            str(csv_path),
        ]
    )

    target = tmp_path / "sorted"
    main(
        [
            "organize",
            "move",
            str(csv_path),
            str(target),
            "--skip-warnings",
            "google_variant",
            "--log-level",
            "ERROR",
        ]
    )

    assert (target / _read_csv_value(csv_path, "best_name", row_index=0)).is_file()
    # The edited variant should not have been moved.
    assert not (target / _read_csv_value(csv_path, "best_name", row_index=1)).exists()
    assert edited.exists()


def test_move_command_renames_files_flat(tmp_path: Path) -> None:
    taken = datetime(2022, 5, 1, 10, 30, 0)
    src_dir = tmp_path / "source" / "album"
    src_dir.mkdir(parents=True)
    img = src_dir / "takeout.png"
    _create_image(img)
    _make_takeout_meta(img, taken)

    csv_path = tmp_path / "audit.csv"
    main(["organize", "parse", str(img), "--log-level", "ERROR", "-o", str(csv_path)])

    best_name = _read_csv_value(csv_path, "best_name")
    target = tmp_path / "sorted"
    main(["organize", "move", str(csv_path), str(target), "--log-level", "ERROR"])

    expected = target / best_name
    assert expected.is_file()
    assert not img.exists()


def test_move_command_dry_run_does_not_rename(tmp_path: Path) -> None:
    taken = datetime(2022, 5, 1, 10, 30, 0)
    src_dir = tmp_path / "source" / "album"
    src_dir.mkdir(parents=True)
    img = src_dir / "takeout.png"
    _create_image(img)
    _make_takeout_meta(img, taken)

    csv_path = tmp_path / "audit.csv"
    main(["organize", "parse", str(img), "--log-level", "ERROR", "-o", str(csv_path)])

    target = tmp_path / "sorted"
    original_mtime = img.stat().st_mtime
    main(["organize", "move", str(csv_path), str(target), "--dry-run", "--log-level", "ERROR"])

    assert img.is_file()
    assert img.stat().st_mtime == original_mtime


def test_global_log_level_before_command_group(tmp_path: Path) -> None:
    img = tmp_path / "photo.jpg"
    _create_image(img, exif_datetime=datetime(2023, 3, 15, 8, 0, 0))
    csv_path = tmp_path / "audit.csv"

    assert main(["--log-level", "ERROR", "organize", "parse", str(img), "-o", str(csv_path)]) == 0
    assert csv_path.is_file()


def test_organize_inspect_json_output(tmp_path: Path, capsys: Any) -> None:
    taken = datetime(2023, 3, 15, 8, 0, 0)
    img = tmp_path / "photo.jpg"
    _create_image(img, exif_datetime=taken)

    assert main(["organize", "inspect", str(img), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["selected"] == taken.isoformat()
    assert payload["date_conflict"] is False
