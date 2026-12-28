"""Edge cases for ``move`` and ``undo``: no photo may ever be lost."""

import errno
import os
from datetime import datetime
from pathlib import Path

import pytest
from helpers import make_image, make_sidecar, media_in, parse, write_csv

from memory_lane.cli import main
from memory_lane.organize import mover

TAKEN = datetime(2024, 1, 1, 10, 0, 0)


@pytest.fixture
def two_photos(tmp_path: Path) -> tuple[Path, Path]:
    """Two different photos."""
    return (
        make_image(tmp_path / "in" / "a.jpg", original=TAKEN, color=1),
        make_image(tmp_path / "in" / "b.jpg", original=TAKEN, color=2),
    )


@pytest.fixture
def other_disk(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend the target is on another disk, where files cannot be linked or renamed."""

    def fail(*_args: object, **_kwargs: object) -> None:
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(os, "link", fail)
    monkeypatch.setattr(os, "rename", fail)


# --- Never overwrite ---------------------------------------------------------


@pytest.mark.parametrize("dry_run", [[], ["--dry-run"]])
@pytest.mark.parametrize("names", [("same.jpg", "same.jpg"), ("same.jpg", "SAME.jpg")])
def test_different_photos_with_same_name_stop_the_move(
    tmp_path: Path, two_photos: tuple[Path, Path], names: tuple[str, str], dry_run: list[str]
) -> None:
    """Someone edits the CSV and gives two different photos the same name.

    The second used to replace the first, with exit code 0. Names that differ
    only in case count too: they are one file on macOS, Windows and USB disks.
    A dry run must report it as well.
    """
    a, b = two_photos
    rows = [{"path": a, "best_name": names[0]}, {"path": b, "best_name": names[1]}]
    audit = write_csv(tmp_path / "audit.csv", rows)

    assert main(["organize", "move", str(audit), str(tmp_path / "out"), *dry_run]) == 1
    assert a.exists() and b.exists()
    assert not (tmp_path / "out").exists()


def test_one_collision_stops_everything(tmp_path: Path, two_photos: tuple[Path, Path]) -> None:
    """Row 1 is fine, but row 2 would replace a photo from an earlier import.

    The check covers the whole plan first, so row 1 must not be moved either.
    """
    a, b = two_photos
    existing = make_image(tmp_path / "out" / "b.jpg", color=3)
    before = existing.read_bytes()
    rows = [{"path": a, "best_name": "a.jpg"}, {"path": b, "best_name": "b.jpg"}]
    audit = write_csv(tmp_path / "audit.csv", rows)

    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 1
    assert existing.read_bytes() == before
    assert a.exists() and b.exists()


def test_exact_duplicates_are_left_in_place(tmp_path: Path) -> None:
    """Takeout exports a photo once per album and once per year folder.

    The copies get the same name, and used to silently collapse into one. Now one
    is moved, and the other stays for the user to deal with.
    """
    album = make_image(tmp_path / "in" / "Album" / "x.jpg", original=TAKEN)
    year = make_image(tmp_path / "in" / "2024" / "x.jpg", original=TAKEN)
    audit = tmp_path / "audit.csv"
    parse(audit, album, year)

    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 0
    assert len(media_in(tmp_path / "out")) == 1
    assert not album.exists()
    assert year.exists()


def test_duplicate_with_another_extension(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Real case: the same photo as ``.jpg`` and ``.jpeg``. Both were moved.

    The names differ, so there was no collision to notice. Running ``move`` again must
    not move the second copy after all, and the user is told why it stayed.
    """
    first = make_image(tmp_path / "in" / "Photo.jpg", original=TAKEN)
    second = tmp_path / "in" / "Img_9979.jpeg"
    second.write_bytes(first.read_bytes())
    audit = tmp_path / "audit.csv"
    parse(audit, first, second)
    command = ["organize", "move", str(audit), str(tmp_path / "out")]

    for _ in range(2):
        caplog.clear()
        with caplog.at_level("INFO"):
            assert main(command) == 0
        assert len(media_in(tmp_path / "out")) == 1
        assert second.exists()
        assert "1 exact duplicates" in caplog.text
        assert f"{second} (same content as" in caplog.text


def test_of_duplicates_the_one_with_a_date_is_moved(tmp_path: Path) -> None:
    """The same picture without EXIF, once with a date in its name. That name is better."""
    undated = make_image(tmp_path / "in" / "a.png")
    dated = tmp_path / "in" / "IMG-20240824-WA0012.png"
    dated.write_bytes(undated.read_bytes())
    audit = tmp_path / "audit.csv"
    parse(audit, undated, dated)

    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 0
    (moved,) = media_in(tmp_path / "out")
    assert moved.name.startswith("2024-08-24")
    assert undated.exists()


def test_file_appearing_after_the_check_is_not_overwritten(tmp_path: Path) -> None:
    """Another program creates the destination between the check and the move."""
    src = make_image(tmp_path / "a.jpg", color=1)
    dest = make_image(tmp_path / "b.jpg", color=2)
    before = dest.read_bytes()

    with pytest.raises(FileExistsError):
        mover.safe_move(src, dest)
    assert src.exists()
    assert dest.read_bytes() == before


def test_same_file_listed_twice_is_moved_once(tmp_path: Path) -> None:
    """Overlapping ``find`` commands can list a file twice. That is not a collision."""
    src = make_image(tmp_path / "in" / "a.jpg", original=TAKEN)
    audit = tmp_path / "audit.csv"
    parse(audit, src, src)

    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 0
    assert len(media_in(tmp_path / "out")) == 1


@pytest.mark.parametrize("name", ["../escaped.jpg", "/tmp/escaped.jpg", "sub/x.jpg", "..", ""])
def test_best_name_must_be_a_plain_filename(tmp_path: Path, name: str) -> None:
    """A mistake in the CSV must not put files outside the target folder."""
    src = make_image(tmp_path / "in" / "a.jpg")
    audit = write_csv(tmp_path / "audit.csv", [{"path": src, "best_name": name}])

    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 1
    assert src.exists()


def test_month_folder_follows_the_date(tmp_path: Path) -> None:
    """The month had its own column, which could contradict ``datetime``.

    The folder now comes from ``datetime``. Without a date there is no month, so the
    file goes directly into the target folder.
    """
    dated = make_image(tmp_path / "in" / "a.jpg", original=TAKEN, color=1)
    undated = make_image(tmp_path / "in" / "b.jpg", color=2)
    audit = tmp_path / "audit.csv"
    assert "year_month" not in parse(audit, dated, undated)[0]

    out = tmp_path / "out"
    assert main(["organize", "move", str(audit), str(out), "--by-year-month"]) == 0
    assert sorted(p.parent.name for p in media_in(out)) == ["2024-01", "out"]


def test_unreadable_date_stops_the_move(tmp_path: Path) -> None:
    """Spreadsheets like to rewrite dates. Do not guess if 03/07 is March or July.

    Only the month folder needs the date, so without that option it does not matter.
    """
    src = make_image(tmp_path / "in" / "a.jpg")
    row = {"path": src, "best_name": "x.jpg", "datetime": "03/07/2016 09:56"}
    audit = write_csv(tmp_path / "audit.csv", [row])
    command = ["organize", "move", str(audit), str(tmp_path / "out")]

    assert main([*command, "--by-year-month"]) == 1
    assert src.exists()
    assert main(command) == 0


def test_month_folder_needs_the_date_column(tmp_path: Path) -> None:
    """The column was deleted from the CSV. Say so, instead of ignoring the option."""
    src = make_image(tmp_path / "in" / "a.jpg")
    audit = write_csv(tmp_path / "audit.csv", [{"path": src, "best_name": "x.jpg"}])
    assert main(["organize", "move", str(audit), str(tmp_path / "out"), "--by-year-month"]) == 1
    assert src.exists()


# --- Other disks -------------------------------------------------------------


def test_move_to_another_disk(tmp_path: Path, other_disk: None) -> None:
    """The target is a NAS or USB disk. Every file used to fail, with exit code 0.

    Files are now copied, with their modification time, before the source goes.
    """
    src = make_image(tmp_path / "in" / "a.jpg", original=TAKEN)
    content = src.read_bytes()
    os.utime(src, (1_500_000_000, 1_500_000_000))
    audit = tmp_path / "audit.csv"
    parse(audit, src)

    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 0
    (moved,) = media_in(tmp_path / "out")
    assert moved.read_bytes() == content
    assert moved.stat().st_mtime == 1_500_000_000
    assert not src.exists()


def test_copy_does_not_overwrite_either(tmp_path: Path, other_disk: None) -> None:
    """The copy used for other disks is as strict as a normal move."""
    src = make_image(tmp_path / "a.jpg", color=1)
    dest = make_image(tmp_path / "b.jpg", color=2)
    before = dest.read_bytes()

    with pytest.raises(FileExistsError):
        mover.safe_move(src, dest)
    assert src.exists()
    assert dest.read_bytes() == before


def test_damaged_copy_keeps_the_source(
    tmp_path: Path, other_disk: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The disk stores something else than was sent: keep the source, drop the copy."""

    def truncated(fin, fout, *_args) -> None:
        fout.write(fin.read(10))

    monkeypatch.setattr(mover.shutil, "copyfileobj", truncated)
    src = make_image(tmp_path / "in" / "a.jpg", original=TAKEN)
    audit = tmp_path / "audit.csv"
    parse(audit, src)

    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 1
    assert src.exists()
    assert media_in(tmp_path / "out") == []


def test_one_failure_does_not_stop_the_rest_but_is_reported(
    tmp_path: Path, two_photos: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """One file cannot be moved. The others still are, and the exit code is 1."""
    a, b = two_photos
    real_move = mover.safe_move

    def flaky(src: Path, dest: Path) -> None:
        if src.name == "a.jpg":
            raise PermissionError("read-only")
        real_move(src, dest)

    monkeypatch.setattr(mover, "safe_move", flaky)
    audit = tmp_path / "audit.csv"
    parse(audit, a, b)

    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 1
    assert a.exists()
    assert not b.exists()


def test_missing_source_is_an_error(tmp_path: Path) -> None:
    """A file in the CSV has disappeared since ``parse``. Used to exit 0."""
    audit = write_csv(tmp_path / "audit.csv", [{"path": tmp_path / "gone.jpg", "best_name": "x"}])
    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 1


def test_move_can_be_run_again(tmp_path: Path, two_photos: tuple[Path, Path]) -> None:
    """After an interruption the same command can be repeated to finish the job."""
    audit = tmp_path / "audit.csv"
    parse(audit, *two_photos)
    command = ["organize", "move", str(audit), str(tmp_path / "out")]

    assert main(command) == 0
    assert main(command) == 0
    assert len(media_in(tmp_path / "out")) == 2


# --- Human review ------------------------------------------------------------


def test_date_conflict_waits_for_a_human(tmp_path: Path) -> None:
    """EXIF and Takeout disagree by a year.

    The README promises a human picks the date, but ``move`` renamed the file
    anyway. It must stay put until the ``errors`` cell is cleared.
    """
    src = make_image(tmp_path / "in" / "a.jpg", original=TAKEN)
    make_sidecar(
        tmp_path / "in" / "a.jpg.supplemental-metadata.json", taken=datetime(2023, 1, 1, 10)
    )
    audit = tmp_path / "audit.csv"
    rows = parse(audit, src)
    assert rows[0]["errors"] == "date_conflict"

    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 0
    assert src.exists()

    rows[0]["errors"] = ""
    write_csv(audit, rows)
    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 0
    assert not src.exists()


def test_allow_errors_moves_conflicts(tmp_path: Path) -> None:
    """``--allow-errors`` accepts the suggested names for all conflicts at once."""
    src = make_image(tmp_path / "in" / "a.jpg")
    row = {"path": src, "best_name": "x.jpg", "errors": "date_conflict"}
    audit = write_csv(tmp_path / "audit.csv", [row])

    assert main(["organize", "move", str(audit), str(tmp_path / "out"), "--allow-errors"]) == 0
    assert (tmp_path / "out" / "x.jpg").exists()


# --- Undo --------------------------------------------------------------------


def test_undo_restores_names_and_folders(tmp_path: Path) -> None:
    """The original names existed only in the CSV. ``undo`` puts everything back.

    The folder is gone here, to check that it is created again.
    """
    src = make_image(tmp_path / "in" / "Album" / "IMG_1.jpg", original=TAKEN)
    content = src.read_bytes()
    audit = tmp_path / "audit.csv"
    parse(audit, src)
    assert main(["organize", "move", str(audit), str(tmp_path / "out"), "--by-year-month"]) == 0
    src.parent.rmdir()
    (log,) = (tmp_path / "out").glob("memory-lane-undo-*.jsonl")

    assert main(["organize", "undo", str(log)]) == 0
    assert src.read_bytes() == content
    assert media_in(tmp_path / "out") == []


def test_undo_does_not_overwrite(tmp_path: Path) -> None:
    """A new photo now has the old name (cameras reuse ``IMG_1.jpg``). Keep both."""
    src = make_image(tmp_path / "in" / "IMG_1.jpg", original=TAKEN, color=1)
    audit = tmp_path / "audit.csv"
    best_name = parse(audit, src)[0]["best_name"]
    main(["organize", "move", str(audit), str(tmp_path / "out")])
    new = make_image(src, color=2).read_bytes()
    (log,) = (tmp_path / "out").glob("memory-lane-undo-*.jsonl")

    main(["organize", "undo", str(log)])
    assert src.read_bytes() == new
    assert (tmp_path / "out" / best_name).exists()


def test_undo_survives_a_crash_while_writing_the_log(tmp_path: Path) -> None:
    """Power is lost halfway through a log line. The complete lines still work."""
    src = make_image(tmp_path / "in" / "a.jpg", original=TAKEN)
    audit = tmp_path / "audit.csv"
    parse(audit, src)
    main(["organize", "move", str(audit), str(tmp_path / "out")])
    (log,) = (tmp_path / "out").glob("memory-lane-undo-*.jsonl")
    with log.open("a") as f:
        f.write('{"src": "/half/a/li')

    assert main(["organize", "undo", str(log)]) == 0
    assert src.exists()
