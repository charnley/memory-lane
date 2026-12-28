"""Edge cases for ``resolve``: a human decides, and the CSV stays consistent."""

import os
from datetime import datetime
from pathlib import Path
from typing import Callable

import pytest
from helpers import make_image, make_sidecar, media_in, parse, read_csv, write_csv

from memory_lane.cli import main
from memory_lane.organize import resolver

CAMERA = datetime(2019, 3, 1, 12, 0, 0)
GOOGLE = datetime(2018, 7, 5, 8, 0, 0)


def _make_conflict(path: Path, color: int = 0) -> Path:
    make_image(path, original=CAMERA, color=color)
    make_sidecar(path.with_name(f"{path.name}.supplemental-metadata.json"), taken=GOOGLE)
    return path


@pytest.fixture
def audit(tmp_path: Path) -> Path:
    """Two conflicts, ``a.jpg`` and ``b.jpg``, and ``fine.jpg`` without one."""
    folder = tmp_path / "in"
    files = [_make_conflict(folder / "a.jpg", 1), _make_conflict(folder / "b.jpg", 2)]
    files.append(make_image(folder / "fine.jpg", original=CAMERA, color=3))
    path = tmp_path / "audit.csv"
    assert [row["errors"] for row in parse(path, *files)] == ["date_conflict"] * 2 + [""]
    return path


@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Type these answers. After the last one the input ends, like Ctrl-D."""

    def set_answers(*answers: str) -> None:
        remaining = iter(answers)

        def ask(_prompt: str) -> str:
            try:
                return next(remaining)
            except StopIteration:
                raise EOFError from None

        monkeypatch.setattr(resolver.resolve_interactively, "__defaults__", (ask,))

    return set_answers


def test_choice_updates_every_cell_that_depends_on_it(audit: Path) -> None:
    """Editing by hand meant changing several cells, and it was easy to miss one.

    The warnings must follow as well: this date is UTC, which the suggestion was not.
    """
    before = read_csv(audit)
    assert main(["organize", "resolve", str(audit), "--file", "a.jpg", "--use", "json_photo"]) == 0
    row, other, fine = read_csv(audit)

    assert row["datetime"].startswith("2018-07-05T08:00:00")
    assert row["best_name"] == f"2018-07-05-0800-00-{row['hash'][:5]}.jpg"
    assert row["warnings"].split(",") == ["utc_time", "no_author", "no_gps"]
    assert row["errors"] == ""
    assert [other, fine] == before[1:]


def test_parse_resolve_move(tmp_path: Path, audit: Path) -> None:
    """The whole workflow: afterwards every file is in the folder that was chosen."""
    out = tmp_path / "out"
    assert main(["organize", "resolve", str(audit), "--all", "--use", "json_photo"]) == 0
    assert main(["organize", "move", str(audit), str(out), "--by-year-month"]) == 0
    assert [p.parent.name for p in media_in(out)] == ["2018-07", "2018-07", "2019-03"]


def test_resolve_after_move(tmp_path: Path, audit: Path) -> None:
    """Moving first is fine too: conflicts wait, and the second ``move`` takes them."""
    command = ["organize", "move", str(audit), str(tmp_path / "out")]
    assert main(command) == 0
    assert len(media_in(tmp_path / "out")) == 1
    assert main(["organize", "resolve", str(audit), "--all", "--use", "embedded"]) == 0
    assert main(command) == 0
    assert len(media_in(tmp_path / "out")) == 3


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("1987-06-15", "1987-06-15-0000-00"),
        ("1987-06-15 14:30", "1987-06-15-1430-00"),
        ("1987-06-15T14:30:05", "1987-06-15-1430-05"),
    ],
)
def test_typed_date_is_recorded(audit: Path, text: str, name: str) -> None:
    """No source is right, as for a scanned photo. Later you can see it was your choice."""
    assert main(["organize", "resolve", str(audit), "--file", "a.jpg", "--date", text]) == 0
    row = read_csv(audit)[0]
    assert row["best_name"].startswith(name)
    assert "manual=1987-06-15" in row["date_sources"]
    assert "embedded=2019-03-01" in row["date_sources"]


def test_changing_your_mind(audit: Path) -> None:
    """A settled file can be set again, and no trace of the first answer is left."""
    main(["organize", "resolve", str(audit), "--file", "a.jpg", "--date", "1987-06-15"])
    assert main(["organize", "resolve", str(audit), "--file", "a.jpg", "--use", "embedded"]) == 0
    row = read_csv(audit)[0]
    assert row["best_name"].startswith("2019-03-01-1200-00")
    assert "manual" not in row["date_sources"]


@pytest.fixture
def unset_clock(tmp_path: Path) -> Path:
    """The CSV of one photo that says 1970, but was uploaded in 2014."""
    unset = datetime(1970, 2, 6, 14, 16, 34)
    img = make_image(tmp_path / "in" / "x.jpg", original=unset)
    make_sidecar(
        img.with_name("x.jpg.supplemental-metadata.json"),
        taken=unset,
        uploaded=datetime(2014, 7, 1, 16, 41, 50),
    )
    parse(tmp_path / "audit.csv", img)
    return tmp_path / "audit.csv"


def test_1970_waits_for_an_answer(
    tmp_path: Path, unset_clock: Path, answer: Callable[..., None], capsys
) -> None:
    """Real case: ``move`` took these to ``1970-02``, and ``resolve`` did not ask."""
    command = ["organize", "move", str(unset_clock), str(tmp_path / "out"), "--by-year-month"]
    assert main(command) == 0
    assert media_in(tmp_path / "out") == []

    answer("3")
    assert main(["organize", "resolve", str(unset_clock)]) == 0
    assert "upload time, UTC, suggested" in capsys.readouterr().out
    assert main(command) == 0
    assert [p.parent.name for p in media_in(tmp_path / "out")] == ["2014-07"]


def test_1970_can_be_right_but_not_for_all_at_once(unset_clock: Path) -> None:
    """A scanned photo can be from 1970, so it can be chosen for one file.

    ``--all --use embedded`` is meant for conflicts and must not accept it unseen.
    """
    assert main(["organize", "resolve", str(unset_clock), "--all", "--use", "embedded"]) == 1
    assert read_csv(unset_clock)[0]["errors"] == "suspicious_date"
    assert (
        main(["organize", "resolve", str(unset_clock), "--file", "x.jpg", "--use", "embedded"])
        == 0
    )
    row = read_csv(unset_clock)[0]
    assert row["best_name"].startswith("1970-02-06")
    assert row["errors"] == ""


def test_date_without_conflict_can_be_corrected(audit: Path) -> None:
    """All sources agree, but the camera was a year off. Nothing can detect that."""
    assert (
        main(["organize", "resolve", str(audit), "--file", "fine.jpg", "--date", "2014-07-01"])
        == 0
    )
    assert read_csv(audit)[2]["best_name"].startswith("2014-07-01")


@pytest.mark.parametrize("text", ["15-06-1987", "1987-02-30", "yesterday", ""])
def test_invalid_date_changes_nothing(audit: Path, text: str) -> None:
    """A typo must not end up as a wrong date."""
    before = audit.read_bytes()
    assert main(["organize", "resolve", str(audit), "--file", "a.jpg", "--date", text]) == 1
    assert audit.read_bytes() == before


def test_same_filename_in_two_folders(tmp_path: Path) -> None:
    """Takeout has the same filename in an album and a year folder. Do not guess."""
    files = [_make_conflict(tmp_path / d / "x.jpg", i) for i, d in enumerate(("Album", "2019"))]
    audit = tmp_path / "audit.csv"
    parse(audit, *files)

    assert main(["organize", "resolve", str(audit), "--file", "x.jpg", "--use", "embedded"]) == 1
    assert (
        main(["organize", "resolve", str(audit), "--file", "bum/x.jpg", "--use", "embedded"]) == 1
    )
    assert (
        main(["organize", "resolve", str(audit), "--file", "Album/x.jpg", "--use", "embedded"])
        == 0
    )
    assert [row["errors"] for row in read_csv(audit)] == ["", "date_conflict"]


def test_all_reports_files_without_that_source(audit: Path) -> None:
    """These files have no date in their name, so they stay conflicts, with exit code 1."""
    assert main(["organize", "resolve", str(audit), "--all", "--use", "filename"]) == 1
    assert [row["errors"] for row in read_csv(audit)] == ["date_conflict"] * 2 + [""]


def test_unset_clock_cannot_be_chosen(audit: Path) -> None:
    """1904 means that the clock was not set, so ``--use embedded`` must not use it."""
    rows = read_csv(audit)
    rows[0]["date_sources"] = "embedded=1904-01-01T00:00:00;json_photo=2018-07-05T08:00:00"
    write_csv(audit, rows)
    assert main(["organize", "resolve", str(audit), "--file", "a.jpg", "--use", "embedded"]) == 1


def test_unreadable_file_stays_blocked(tmp_path: Path) -> None:
    """A date does not repair a damaged photo, so it keeps ``parse_failed``."""
    broken = tmp_path / "broken.jpg"
    broken.write_bytes(b"not a jpeg")
    audit = tmp_path / "audit.csv"
    parse(audit, broken)
    assert (
        main(["organize", "resolve", str(audit), "--file", "broken.jpg", "--date", "2020-01-01"])
        == 1
    )
    assert read_csv(audit)[0]["errors"] == "parse_failed"


@pytest.mark.parametrize(
    "options",
    [
        ["--file", "a.jpg"],
        ["--all"],
        ["--all", "--date", "2020-01-01"],
        ["--use", "embedded"],
        ["--file", "a.jpg", "--all", "--use", "embedded"],
    ],
)
def test_incomplete_options_are_refused(audit: Path, options: list[str]) -> None:
    """``--all --date`` would give every photo the same date. The rest is unclear."""
    with pytest.raises(SystemExit):
        main(["organize", "resolve", str(audit), *options])


def test_questions(audit: Path, answer: Callable[..., None], capsys) -> None:
    """Choose a number for the first and type a date for the second, after two typos."""
    answer("2", "9", "nonsense", "1987-06-15")
    assert main(["organize", "resolve", str(audit)]) == 0
    first, second, _fine = read_csv(audit)
    assert first["best_name"].startswith("2018-07-05-0800-00")
    assert second["best_name"].startswith("1987-06-15")
    text = capsys.readouterr().out
    assert "[1/2]" in text and "[2/2]" in text
    assert "(suggested)" in text and "(UTC)" in text


@pytest.mark.parametrize("stop", [("q",), ()])
def test_answers_are_saved_when_you_stop(
    audit: Path, answer: Callable[..., None], stop: tuple[str, ...]
) -> None:
    """Quit, or close the input, halfway through a long list. Continue later."""
    answer("1", *stop)
    assert main(["organize", "resolve", str(audit)]) == 0
    assert [row["errors"] for row in read_csv(audit)] == ["", "date_conflict", ""]

    answer("1")
    assert main(["organize", "resolve", str(audit)]) == 0
    assert [row["errors"] for row in read_csv(audit)] == ["", "", ""]


def test_skip_and_open(
    audit: Path, answer: Callable[..., None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Look at the photo, then skip it. It stays a conflict and the next one is asked."""
    opened: list[str] = []
    monkeypatch.setattr(resolver, "open_file", lambda path: opened.append(path.name))
    answer("o", "s", "1")
    assert main(["organize", "resolve", str(audit)]) == 0
    assert opened == ["a.jpg"]
    assert [row["errors"] for row in read_csv(audit)] == ["date_conflict", "", ""]


def test_crash_while_saving_keeps_the_csv(audit: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The disk is full. The old CSV must survive, without leftovers next to it."""

    def fail(*_args: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr(os, "fsync", fail)
    before, files = audit.read_bytes(), sorted(audit.parent.iterdir())
    assert main(["organize", "resolve", str(audit), "--file", "a.jpg", "--use", "embedded"]) == 1
    assert audit.read_bytes() == before
    assert sorted(audit.parent.iterdir()) == files


def test_own_columns_and_names_are_kept(audit: Path) -> None:
    """Someone added a column with notes, and renamed another photo by hand."""
    rows = [{**row, "notes": 'by the lake, "north"'} for row in read_csv(audit)]
    rows[2]["best_name"] = "grandma.jpg"
    write_csv(audit, rows)
    main(["organize", "resolve", str(audit), "--file", "a.jpg", "--use", "embedded"])
    after = read_csv(audit)
    assert after[0]["notes"] == 'by the lake, "north"'
    assert after[2] == rows[2]


def test_parse_does_not_replace_decisions(tmp_path: Path, audit: Path) -> None:
    """Running ``parse`` again to the same CSV would throw all answers away."""
    main(["organize", "resolve", str(audit), "--all", "--use", "json_photo"])
    before = audit.read_bytes()
    command = ["organize", "parse", str(tmp_path / "in" / "a.jpg"), "-o", str(audit)]
    assert main(command) == 1
    assert audit.read_bytes() == before
    assert main([*command, "--force"]) == 0
    assert read_csv(audit)[0]["errors"] == "date_conflict"
