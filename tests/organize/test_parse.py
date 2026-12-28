"""Edge cases for ``parse``: every file is accounted for, on any size of collection."""

import logging
from datetime import datetime
from pathlib import Path

import pytest
from helpers import make_image, make_sidecar, parse

from memory_lane.cli import main
from memory_lane.core.images import get_device_fingerprint, get_exif_gps
from memory_lane.organize.audit import enumerate_files

TAKEN = datetime(2020, 5, 5, 10, 0, 0)


@pytest.mark.parametrize("column", ["datetime", "author", "gps_latitude"])
def test_first_value_late_in_a_large_collection(tmp_path: Path, column: str) -> None:
    """The first 120 photos have no date/author/GPS, but the next one does.

    Column types were guessed from the first 100 rows, so ``parse`` crashed at the
    very end and wrote no CSV.
    """
    files = [make_image(tmp_path / f"{i:03}.jpg", color=i) for i in range(120)]
    files.append(make_image(tmp_path / "last.jpg", original=TAKEN, model="Canon"))
    make_sidecar(tmp_path / "last.jpg.supplemental-metadata.json", geo=(55.5, 12.5))

    rows = parse(tmp_path / "audit.csv", *files)
    assert len(rows) == 121
    assert rows[0][column] == ""
    assert rows[-1][column] != ""


def test_enumerate_files_on_a_large_collection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Python function guessed column types in the same way."""
    files = [make_image(tmp_path / f"{i:03}.jpg", color=i) for i in range(120)]
    files.append(make_image(tmp_path / "last.jpg", model="Canon"))
    # Folder order is random, so pin it to have the only author come last.
    monkeypatch.setattr(Path, "iterdir", lambda _self: iter(files))
    assert len(enumerate_files(tmp_path)) == 121


def test_corrupt_photo_is_listed_but_not_moved(tmp_path: Path) -> None:
    """A damaged file used to be missing from the CSV, with only a log line.

    It is now listed as ``parse_failed``, and ``move`` leaves it alone.
    """
    broken = tmp_path / "in" / "broken.jpg"
    broken.parent.mkdir()
    broken.write_bytes(b"not a jpeg")
    audit = tmp_path / "audit.csv"

    rows = parse(audit, broken)
    assert rows[0]["path"] == str(broken)
    assert rows[0]["errors"] == "parse_failed"

    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 0
    assert broken.exists()


def test_unsupported_files_are_reported(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """GIFs, RAW files and old videos were skipped without a word.

    They still are, but the user is told how many. Side-car JSON is expected.
    """
    files = [tmp_path / name for name in ("a.gif", "b.GIF", "c.3gp", "a.jpg.json")]
    for file in files:
        file.write_text("x")

    with caplog.at_level(logging.WARNING):
        parse(tmp_path / "audit.csv", *files)
    assert "2 .gif, 1 .3gp" in caplog.text
    assert "json" not in caplog.text


def test_uppercase_extension_has_an_author(tmp_path: Path) -> None:
    """Most cameras write ``IMG_1.JPG``. Those photos never got an author."""
    upper = make_image(tmp_path / "a.JPG", model="Canon")
    lower = make_image(tmp_path / "b.jpg", model="Canon")
    assert get_device_fingerprint(upper) is not None
    assert get_device_fingerprint(upper) == get_device_fingerprint(lower)


def test_embedded_gps_is_read(tmp_path: Path) -> None:
    """GPS stored in the photo was never found. South and west must be negative."""
    gps = ((33.0, 30.0, 0.0), "S", (70.0, 45.0, 0.0), "W")
    img = make_image(tmp_path / "a.jpg", gps=gps)
    assert get_exif_gps(img) == pytest.approx((-33.5, -70.75))
