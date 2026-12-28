"""Tests for BMP image and WMV video format support."""

import datetime
import struct
from pathlib import Path

from helpers import make_sidecar, parse
from PIL import Image

from memory_lane.cli import main
from memory_lane.core import images, videos
from memory_lane.organize.inspect import inspect_media

_ASF_HEADER_GUID = bytes.fromhex("3026b2758e66cf11a6d900aa0062ce6c")
_ASF_FILE_PROP_GUID = bytes.fromhex("a1dcab8c47a9cf118ee400c00c205365")
_WINDOWS_EPOCH = datetime.datetime(1601, 1, 1)


def _make_bmp(path: Path, color: tuple[int, int, int] = (10, 20, 30)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (8, 8), color=color).save(path, format="BMP")
    return path


def _make_wmv(path: Path, creation_utc: datetime.datetime, duration_s: float = 10.0) -> Path:
    """Write a minimal valid ASF/WMV header containing creation_date and duration."""
    path.parent.mkdir(parents=True, exist_ok=True)
    delta = creation_utc - _WINDOWS_EPOCH
    filetime = int((delta.days * 86400 + delta.seconds) * 10_000_000 + delta.microseconds * 10)
    play_duration = int(duration_s * 10_000_000)

    fp_body = struct.pack(
        "<16sQQQQQQIIII",
        b"\x00" * 16,
        200,
        filetime,
        1,
        play_duration,
        play_duration,
        0,
        2,
        1024,
        1024,
        500_000,
    )
    fp_obj = _ASF_FILE_PROP_GUID + struct.pack("<Q", 24 + len(fp_body)) + fp_body
    hdr_size = 30 + len(fp_obj)
    hdr = _ASF_HEADER_GUID + struct.pack("<QIBB", hdr_size, 1, 1, 2) + fp_obj
    path.write_bytes(hdr)
    return path


def test_bmp_without_date_is_parsed_and_moved(tmp_path: Path) -> None:
    bmp = _make_bmp(tmp_path / "in" / "scan.bmp")
    assert images.get_capture_datetime(bmp) is None
    assert images.get_exif_gps(bmp) == (None, None)
    assert images.get_device_fingerprint(bmp) is None

    audit = tmp_path / "audit.csv"
    rows = parse(audit, bmp)
    assert len(rows) == 1
    assert rows[0]["best_name"].startswith("nodate_scan-")
    assert rows[0]["best_name"].endswith(".bmp")
    assert "no_date" in rows[0]["warnings"].split(",")

    out = tmp_path / "out"
    assert main(["organize", "move", str(audit), str(out), "--log-level", "ERROR"]) == 0
    assert (out / rows[0]["best_name"]).is_file()


def test_bmp_uses_filename_or_takeout_date(tmp_path: Path) -> None:
    bmp_name = _make_bmp(tmp_path / "2021-06-15.bmp", color=(1, 2, 3))
    bmp_takeout = _make_bmp(tmp_path / "old_scan.bmp", color=(4, 5, 6))
    make_sidecar(
        tmp_path / "old_scan.bmp.supplemental-metadata.json",
        taken=datetime.datetime(2019, 8, 10, 12, 0, 0),
    )

    rows = parse(tmp_path / "audit.csv", bmp_name, bmp_takeout)
    assert rows[0]["best_name"].startswith("2021-06-15-0000-00-")
    assert rows[1]["best_name"].startswith("2019-08-10-1200-00-")


def test_wmv_embedded_metadata_is_extracted_and_inspected(tmp_path: Path) -> None:
    taken = datetime.datetime(2015, 7, 20, 14, 30, 0)
    wmv = _make_wmv(tmp_path / "trip.wmv", taken, duration_s=12.5)

    assert videos.get_capture_datetime(wmv) == taken
    assert videos.get_duration(wmv) == datetime.timedelta(seconds=12, microseconds=500_000)
    assert videos.get_apple_creation_date(wmv) is None

    info = inspect_media(wmv)
    assert info["suffix"] == ".wmv"
    assert info["selected"] == taken.isoformat()
    assert not info["date_conflict"]

    audit = tmp_path / "audit.csv"
    rows = parse(audit, wmv)
    assert len(rows) == 1
    assert rows[0]["best_name"].startswith("2015-07-20-1430-00-")
    assert rows[0]["best_name"].endswith(".wmv")
    assert "utc_time" in rows[0]["warnings"].split(",")

    out = tmp_path / "out"
    assert main(["organize", "move", str(audit), str(out), "--log-level", "ERROR"]) == 0
    assert (out / rows[0]["best_name"]).is_file()


def test_wmv_falls_back_to_filename_date_when_unreadable(tmp_path: Path) -> None:
    wmv = tmp_path / "VID_20140901_181500.wmv"
    wmv.write_bytes(b"not a real asf file")

    rows = parse(tmp_path / "audit.csv", wmv)
    assert len(rows) == 1
    assert rows[0]["best_name"].startswith("2014-09-01-1815-00-")
    assert rows[0]["best_name"].endswith(".wmv")
