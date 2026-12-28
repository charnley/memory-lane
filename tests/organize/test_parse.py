"""Edge cases for ``parse``: every file is accounted for, on any size of collection."""

import logging
from datetime import datetime
from pathlib import Path

import pytest
from helpers import make_image, make_sidecar, parse

from memory_lane.cli import main
from memory_lane.core.images import get_device_fingerprint, get_exif_gps
from memory_lane.organize.audit import enumerate_files, flag_name_conflicts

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


def test_parse_flags_best_name_conflict_between_different_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Two different files that collide on the 5-char short hash must be flagged in the CSV."""
    first = make_image(tmp_path / "a.jpg", original=TAKEN, color=1)
    second = make_image(tmp_path / "b.jpg", original=TAKEN, color=2)
    other = make_image(tmp_path / "c.jpg", original=TAKEN, color=3)

    # Same first 5 hex chars, different full SHA-1 hashes.
    fake_hashes = {
        first: "abcde" + "1" * 35,
        second: "abcde" + "2" * 35,
        other: "99999" + "3" * 35,
    }
    monkeypatch.setattr("memory_lane.organize.audit.get_filename_hash", lambda p: fake_hashes[p])

    audit = tmp_path / "audit.csv"
    with caplog.at_level(logging.ERROR):
        rows = parse(audit, first, second, other)

    by_path = {row["path"]: row for row in rows}
    assert "name_conflict" in by_path[str(first)]["errors"].split(",")
    assert "name_conflict" in by_path[str(second)]["errors"].split(",")
    assert by_path[str(other)]["errors"] == ""
    assert "best_name conflict" in caplog.text

    # ``move`` leaves conflicting files untouched while still moving clean files.
    out = tmp_path / "out"
    assert main(["organize", "move", str(audit), str(out), "--log-level", "ERROR"]) == 0
    assert first.exists()
    assert second.exists()
    assert not other.exists()
    assert (out / by_path[str(other)]["best_name"]).is_file()


def test_parse_does_not_flag_exact_duplicates_as_name_conflict(tmp_path: Path) -> None:
    """Exact duplicates share both hash and best_name, so they are not a conflict."""
    first = make_image(tmp_path / "dir1" / "photo.jpg", original=TAKEN, color=1)
    second = tmp_path / "dir2" / "copy.jpg"
    second.parent.mkdir()
    second.write_bytes(first.read_bytes())

    rows = parse(tmp_path / "audit.csv", first, second)
    assert rows[0]["best_name"] == rows[1]["best_name"]
    assert rows[0]["errors"] == ""
    assert rows[1]["errors"] == ""


def test_parse_flags_two_unreadable_files_with_same_name(tmp_path: Path) -> None:
    """Two corrupt files with the same name have no hash and collide on best_name."""
    a = tmp_path / "dir1" / "broken.jpg"
    b = tmp_path / "dir2" / "broken.jpg"
    a.parent.mkdir()
    b.parent.mkdir()
    a.write_bytes(b"corrupt a")
    b.write_bytes(b"corrupt b")

    rows = parse(tmp_path / "audit.csv", a, b)
    for row in rows:
        errors = row["errors"].split(",")
        assert "parse_failed" in errors
        assert "name_conflict" in errors


def test_flag_name_conflicts_is_case_insensitive() -> None:
    rows = [
        {
            "path": "/a/Photo.jpg",
            "best_name": "nodate_Photo-12345.jpg",
            "hash": "1" * 40,
            "errors": "",
        },
        {
            "path": "/b/photo.jpg",
            "best_name": "nodate_photo-12345.jpg",
            "hash": "2" * 40,
            "errors": "",
        },
    ]
    conflicts = flag_name_conflicts(rows)
    assert len(conflicts) == 1
    assert rows[0]["errors"] == "name_conflict"
    assert rows[1]["errors"] == "name_conflict"
