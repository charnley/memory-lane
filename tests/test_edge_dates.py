"""Edge cases for choosing the date, which decides the filename."""

from datetime import datetime
from pathlib import Path

import pytest
from helpers import make_image, make_sidecar, parse

from memory_lane.file_funcs import get_capture_datetime, get_datetime_sources, has_date_conflict
from memory_lane.inspect import inspect_media

TAKEN = datetime(2020, 5, 5, 10, 0, 0)
LATER = datetime(2024, 1, 1, 12, 0, 0)


def test_edited_photo_keeps_the_date_it_was_taken(tmp_path: Path) -> None:
    """Taken in 2020, edited in 2024.

    Editors update EXIF ``DateTime``. That was the only field ``parse`` read, so
    the photo was named 2024. ``DateTimeOriginal`` must win.
    """
    img = make_image(tmp_path / "a.jpg", original=TAKEN, modified=LATER)
    assert get_capture_datetime(img) == TAKEN


def test_photo_with_only_date_time_original(tmp_path: Path) -> None:
    """Some cameras only write ``DateTimeOriginal``. These photos had no date at all."""
    assert get_capture_datetime(make_image(tmp_path / "a.jpg", original=TAKEN)) == TAKEN


@pytest.mark.parametrize("bad", ["0000:00:00 00:00:00", "    :  :     :  :  ", "garbage"])
def test_invalid_exif_date_does_not_lose_the_photo(tmp_path: Path, bad: str) -> None:
    """The camera clock was never set.

    The date could not be read, and the photo was left out of the CSV. It must
    be there, and use the next best date.
    """
    alone = make_image(tmp_path / "alone.jpg", modified=bad)
    fallback = make_image(tmp_path / "fallback.jpg", original=bad, modified=TAKEN)

    rows = parse(tmp_path / "audit.csv", alone, fallback)
    assert "no_date" in rows[0]["warnings"]
    assert rows[0]["errors"] == ""
    assert rows[1]["best_name"].startswith("2020-05-05-1000-00")


def test_upload_date_does_not_outvote_the_camera(tmp_path: Path) -> None:
    """A photo from 2020 is uploaded in 2024 and both Takeout dates say 2024.

    They used to count as two votes against one. ``creationTime`` is the upload
    time, so it gets no vote. The remaining disagreement is still flagged.
    """
    img = make_image(tmp_path / "a.jpg", original=TAKEN)
    make_sidecar(tmp_path / "a.jpg.supplemental-metadata.json", taken=LATER, uploaded=LATER)

    assert get_capture_datetime(img) == TAKEN
    assert has_date_conflict(get_datetime_sources(img))


def test_late_upload_is_not_a_conflict(tmp_path: Path) -> None:
    """Uploading years later is normal, and must not send the photo to manual review."""
    img = make_image(tmp_path / "a.jpg", original=TAKEN)
    make_sidecar(tmp_path / "a.jpg.supplemental-metadata.json", taken=TAKEN, uploaded=LATER)

    assert parse(tmp_path / "audit.csv", img)[0]["errors"] == ""


def test_unset_clock_is_not_a_conflict() -> None:
    """1904 and 1970 mean "no date", so they cannot disagree with a real one."""
    assert not has_date_conflict({"embedded": datetime(1904, 1, 1), "json_photo": TAKEN})


def test_dates_agree_regardless_of_order() -> None:
    """25 hours apart, on consecutive dates.

    Whether these agreed depended on which came first, because of how Python
    rounds negative time differences.
    """
    from memory_lane.file_funcs import _group_dates

    early, late = datetime(2020, 5, 5, 10, 0), datetime(2020, 5, 6, 11, 0)
    assert len(_group_dates({"a": early, "b": late})) == 1
    assert len(_group_dates({"a": late, "b": early})) == 1


def test_inspect_agrees_with_parse(tmp_path: Path) -> None:
    """``inspect`` had its own EXIF code, so it could show another date than ``parse``."""
    img = make_image(tmp_path / "a.jpg", original=TAKEN, modified=LATER)

    result = inspect_media(img)
    assert result["selected"] == TAKEN.isoformat()
    assert result["sources"]["embedded"] == {
        "DateTimeOriginal": "2020:05:05 10:00:00",
        "DateTime": "2024:01:01 12:00:00",
    }
    assert parse(tmp_path / "audit.csv", img)[0]["datetime"].startswith("2020-05-05T10:00:00")


@pytest.mark.xfail(strict=True, reason="Needs a decision on which timezone names should use")
def test_same_moment_gets_same_time_from_exif_and_takeout(tmp_path: Path) -> None:
    """Two photos taken at the same moment, in Denmark in summer (UTC+2).

    One has EXIF, which is local time. The other only has Takeout JSON, which is
    UTC. They get names two hours apart, so they sort wrongly, and close to
    midnight they even land on different days.
    """
    with_exif = make_image(tmp_path / "a.jpg", original=datetime(2023, 7, 1, 23, 30))
    json_only = make_image(tmp_path / "b.jpg")
    make_sidecar(tmp_path / "b.jpg.supplemental-metadata.json", taken=datetime(2023, 7, 1, 21, 30))
    assert get_capture_datetime(with_exif) == get_capture_datetime(json_only)
