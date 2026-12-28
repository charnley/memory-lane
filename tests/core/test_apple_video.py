"""Edge cases for the local time that iPhones store in videos."""

import struct
from datetime import datetime
from pathlib import Path

import pytest
from helpers import parse

from memory_lane.core import videos as video_funcs
from memory_lane.organize.inspect import inspect_media

KEY = b"com.apple.quicktime.creationdate"
EXPORTED = datetime(2024, 8, 28, 14, 27, 8)


def _atom(kind: bytes, content: bytes) -> bytes:
    return struct.pack(">I4s", len(content) + 8, kind) + content


def _make_video(
    path: Path, date: str | None, *, mp4: bool = False, moov_first: bool = False
) -> Path:
    """Write the skeleton of an iPhone video, with *EXPORTED* as container date."""
    seconds = int((EXPORTED - datetime(1904, 1, 1)).total_seconds())
    header = struct.pack(">IIIII", 0, seconds, seconds, 600, 1200) + bytes(80)
    moov = _atom(b"mvhd", header)
    if date is not None:
        names = [b"com.apple.quicktime.make", KEY]
        values = [b"Apple", date.encode()]
        keys = struct.pack(">II", 0, 2) + b"".join(_atom(b"mdta", name) for name in names)
        items = b"".join(
            _atom(struct.pack(">I", i), _atom(b"data", struct.pack(">II", 1, 0) + value))
            for i, value in enumerate(values, start=1)
        )
        meta = _atom(b"hdlr", bytes(24)) + _atom(b"keys", keys) + _atom(b"ilst", items)
        moov += _atom(b"meta", (bytes(4) if mp4 else b"") + meta)
    parts = [_atom(b"mdat", b"video" * 100), _atom(b"moov", moov)]
    if moov_first:
        parts.reverse()
    path.write_bytes(_atom(b"ftyp", b"qt  " + bytes(4) + b"qt  ") + b"".join(parts))
    return path


@pytest.mark.parametrize("mp4", [False, True])
@pytest.mark.parametrize("moov_first", [False, True])
def test_exported_video_keeps_its_recording_time(
    tmp_path: Path, mp4: bool, moov_first: bool
) -> None:
    """Real case: filmed on 24 August, exported on the 28th, and named after the 28th.

    It is local time, so there is no UTC warning. The export time is no conflict.
    """
    video = _make_video(
        tmp_path / "Img_9985.mov", "2024-08-24T17:17:40+0200", mp4=mp4, moov_first=moov_first
    )
    (row,) = parse(tmp_path / "audit.csv", video)
    assert row["best_name"].startswith("2024-08-24-1717-40")
    assert row["date_sources"] == "embedded_local=2024-08-24T17:17:40"
    assert "utc_time" not in row["warnings"]
    assert row["errors"] == ""


@pytest.mark.parametrize("date", [None, "2024-08-24T15:17:40Z", "garbage", ""])
def test_without_usable_local_time_use_the_normal_date(tmp_path: Path, date: str | None) -> None:
    """Not an iPhone, a time in UTC, or a damaged field: work as before, and warn."""
    video = _make_video(tmp_path / "x.mov", date)
    (row,) = parse(tmp_path / "audit.csv", video)
    assert row["best_name"].startswith("2024-08-28-1427-08")
    assert "utc_time" in row["warnings"]


def test_damaged_video_does_not_crash(tmp_path: Path) -> None:
    """Cut the file at every position, as after an interrupted copy."""
    video = _make_video(tmp_path / "x.mov", "2024-08-24T17:17:40+0200", moov_first=True)
    content = video.read_bytes()
    for length in range(len(content)):
        video.write_bytes(content[:length])
        video_funcs.get_local_capture_datetime(video)


def test_inspect_shows_the_apple_date(tmp_path: Path) -> None:
    """``inspect`` shows both dates, to explain why the container date is not used."""
    video = _make_video(tmp_path / "x.mov", "2024-08-24T17:17:40+0200")
    result = inspect_media(video)
    assert result["sources"]["embedded"]["Apple creation date"] == "2024-08-24T17:17:40+0200"
    assert "2024-08-28 14:27:08" in str(result["sources"]["embedded"])
    assert result["selected"] == "2024-08-24T17:17:40"
