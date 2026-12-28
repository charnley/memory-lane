"""Edge cases for choosing the date, which decides the filename."""

from datetime import datetime
from pathlib import Path
from typing import Callable

import pytest
from helpers import make_image, make_sidecar, parse, read_csv

from memory_lane.cli import main
from memory_lane.core import videos as video_funcs
from memory_lane.core.metadata import (
    _parse_filename_datetime,
    get_capture_datetime,
    get_datetime_sources,
    has_date_conflict,
)
from memory_lane.organize.inspect import inspect_media
from memory_lane.organize.tags import WarningTag, get_date_warnings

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
    from memory_lane.core.metadata import _group_dates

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


def test_utc_time_gets_a_warning(tmp_path: Path) -> None:
    """Two photos taken at the same moment, in Denmark in summer (UTC+2).

    One has EXIF, which is local time. The other only has Takeout JSON, which is
    UTC, so their names are two hours apart. That is not corrected, but flagged.
    """
    with_exif = make_image(tmp_path / "a.jpg", original=datetime(2023, 7, 1, 23, 30))
    json_only = make_image(tmp_path / "b.jpg")
    for img in (with_exif, json_only):
        make_sidecar(
            tmp_path / f"{img.name}.supplemental-metadata.json",
            taken=datetime(2023, 7, 1, 21, 30),
        )

    rows = parse(tmp_path / "audit.csv", with_exif, json_only)
    assert "utc_time" not in rows[0]["warnings"].split(",")
    assert "utc_time" in rows[1]["warnings"].split(",")


@pytest.mark.parametrize(
    ("source", "suffix", "expected"),
    [
        ("embedded", ".mp4", [WarningTag.UTC_TIME]),
        ("embedded", ".JPG", []),
        ("filename", ".mp4", []),
        (None, ".jpg", [WarningTag.NO_DATE]),
    ],
)
def test_date_warnings_depend_on_source_and_type(
    source: str | None, suffix: str, expected: list[WarningTag]
) -> None:
    """The same source means different things: videos embed UTC, photos local time."""
    assert get_date_warnings(source, TAKEN, suffix) == expected


def test_upload_date_gets_a_warning(tmp_path: Path) -> None:
    """Only the upload time is known, so the photo is named after the wrong event.

    This used to happen silently. A photo that does have its own date is not flagged.
    """
    only_upload = make_image(tmp_path / "a.jpg")
    has_exif = make_image(tmp_path / "b.jpg", original=TAKEN)
    for img in (only_upload, has_exif):
        make_sidecar(tmp_path / f"{img.name}.supplemental-metadata.json", uploaded=LATER)

    rows = parse(tmp_path / "audit.csv", only_upload, has_exif)
    assert "upload_date" in rows[0]["warnings"].split(",")
    assert "upload_date" not in rows[1]["warnings"].split(",")


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Photo 24-08-2024, 16 17 35 (1).jpg", datetime(2024, 8, 24, 16, 17, 35)),
        ("20240824-14.57 - Pxl_20240824_125705135.jpg", datetime(2024, 8, 24, 14, 57)),
        ("WhatsApp Image 2024-08-24 at 16.17.35.jpeg", datetime(2024, 8, 24, 16, 17, 35)),
        ("WhatsApp Image 2024-08-24 at 10.17.35 PM.jpeg", datetime(2024, 8, 24)),
        ("IMG-20240824-WA0012.jpg", datetime(2024, 8, 24)),
        ("Photo 08-24-2024, 16 17 35.jpg", datetime(2024, 8, 24, 16, 17, 35)),
        ("party 24-08-2024.jpg", datetime(2024, 8, 24)),
        ("Photo 31-02-2024.jpg", None),
        ("1000013391.jpg", None),
    ],
)
def test_dates_in_filenames(tmp_path: Path, name: str, expected: datetime | None) -> None:
    """Names from a shared party album and from WhatsApp.

    The Pixel name has two times. The first is local, the second UTC. For an evening
    time with PM only the date is used, instead of being 12 hours off.
    """
    assert _parse_filename_datetime(tmp_path / name) == expected


@pytest.mark.parametrize(
    ("options", "expected"),
    [([], "2024-03-08-1617-35"), (["--month-first"], "2024-08-03-1617-35")],
)
def test_ambiguous_date_is_european_unless_told_otherwise(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, options: list[str], expected: str
) -> None:
    """``08-03-2024`` can be 8 March or 3 August, and nothing in the name tells which.

    ``08-24-2024`` can only be American. If there is one of those, the others in the
    folder probably are too, so suggest the option.
    """
    files = [
        make_image(tmp_path / "Photo 08-03-2024, 16 17 35.jpg", color=1),
        make_image(tmp_path / "Photo 08-24-2024, 16 17 35.jpg", color=2),
    ]
    audit = tmp_path / "audit.csv"
    assert main(["organize", "parse", *map(str, files), "-o", str(audit), *options]) == 0
    ambiguous, american = read_csv(audit)
    assert ambiguous["best_name"].startswith(expected)
    assert american["best_name"].startswith("2024-08-24-1617-35")
    assert ("use --month-first" in caplog.text) == (not options)


@pytest.mark.parametrize(
    ("name", "model", "resaved"),
    [
        ("20240825-21.16 - 35Dfbe63-16D6-410A-Bb7a-4A10260c4251.jpeg", None, True),
        ("IMG-20240824-WA0012.jpg", None, True),
        ("35Dfbe63-16D6-410A-Bb7a-4A10260c4251.jpeg", "iPhone 13", False),
        ("scan.jpg", None, False),
    ],
)
def test_resaved_photo_gets_a_warning(
    tmp_path: Path, name: str, model: str | None, resaved: bool
) -> None:
    """Real case: a photo in daylight that says 21:16, the time an app saved it.

    We cannot know the real time, so use the date, warn, and do not block it. An
    original can have such a name too, but then it still has its camera model.
    """
    saved = datetime(2024, 8, 25, 21, 16, 9)
    img = make_image(tmp_path / name, original=saved, model=model)
    (row,) = parse(tmp_path / "audit.csv", img)
    assert ("maybe_resaved" in row["warnings"].split(",")) == resaved
    assert row["best_name"].startswith("2024-08-25-2116-09")
    assert row["errors"] == ""


@pytest.fixture
def make_video(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    """Create a fake video, with a side-car if *taken* is given."""

    def make(name: str, *, embedded: datetime | None, taken: datetime | None = None) -> Path:
        monkeypatch.setattr(video_funcs, "get_capture_datetime", lambda _path: embedded)
        path = tmp_path / name
        path.write_text("not a real video")
        if taken is not None:
            make_sidecar(tmp_path / f"{name}.supplemental-metadata.json", taken=taken)
        return path

    return make


def test_video_uses_local_time_from_filename(
    tmp_path: Path, make_video: Callable[..., Path]
) -> None:
    """Real case from Vietnam (UTC+7), named 09:47 while the filename says 16:47.

    The other sources are UTC and confirm the filename, so it is the best one.
    """
    video = make_video(
        "VID_20141124_164718.mp4",
        embedded=datetime(2014, 11, 24, 9, 47, 20),
        taken=datetime(2014, 11, 24, 9, 47, 18),
    )
    row = parse(tmp_path / "audit.csv", video)[0]
    assert row["best_name"].startswith("2014-11-24-1647-18")
    assert "utc_time" not in row["warnings"]


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("PXL_20201010_120000123.mp4", id="Pixel phones use UTC in the filename"),
        pytest.param("2020-10-10.mp4", id="only a date"),
        pytest.param("VID_20201011_110000.mp4", id="23 hours off is no timezone"),
    ],
)
def test_filename_is_not_always_local_time(
    tmp_path: Path, make_video: Callable[..., Path], name: str
) -> None:
    """These filenames do not tell the local time, so the UTC warning must stay."""
    moment = datetime(2020, 10, 10, 12, 0, 0)
    row = parse(tmp_path / "audit.csv", make_video(name, embedded=moment, taken=moment))[0]
    assert row["best_name"].startswith("2020-10-10-1200-00")
    assert "utc_time" in row["warnings"]


def test_video_date_66_years_off_is_corrected(
    tmp_path: Path, make_video: Callable[..., Path]
) -> None:
    """Real case: a video from 2012 that says 1946.

    MP4 counts from 1904, but the phone wrote a time counted from 1970. This was
    reported as a conflict for a human to solve.
    """
    video = make_video(
        "VID_20120323_165044.mp4",
        embedded=datetime(1946, 3, 23, 15, 51, 15),
        taken=datetime(2012, 3, 23, 15, 50, 44),
    )
    row = parse(tmp_path / "audit.csv", video)[0]
    assert "embedded=2012-03-23T15:51:15" in row["date_sources"]
    assert row["errors"] == ""


def test_old_video_date_is_not_corrected_without_proof(
    tmp_path: Path, make_video: Callable[..., Path]
) -> None:
    """Nothing confirms that 1946 should be 2012, so do not guess. Warn instead."""
    video = make_video("clip.mp4", embedded=datetime(1946, 3, 23, 15, 51, 15))
    row = parse(tmp_path / "audit.csv", video)[0]
    assert row["datetime"].startswith("1946")
    assert row["errors"] == "suspicious_date"


def test_samsung_filename_has_a_date(tmp_path: Path, make_video: Callable[..., Path]) -> None:
    """Real case: Samsung names files ``20160703_095609``, without ``VID_`` in front.

    The video itself says October. That is a true conflict and must stay one, but
    the filename now helps to suggest the right month.
    """
    video = make_video(
        "20160703_095609.mp4",
        embedded=datetime(2016, 10, 2, 4, 35, 18),
        taken=datetime(2016, 7, 3, 14, 56, 38),
    )
    row = parse(tmp_path / "audit.csv", video)[0]
    assert row["best_name"].startswith("2016-07-03-0956-09")
    assert row["errors"] == "date_conflict"


def test_photo_from_1970_is_suspicious(tmp_path: Path) -> None:
    """Real case: the camera clock was not set, and every source agrees on 1970.

    A scanned photo with another old date is fine.
    """
    unset = make_image(tmp_path / "a.jpg", original=datetime(1970, 2, 6, 14, 16, 34))
    scan = make_image(tmp_path / "b.jpg", original=datetime(1965, 7, 1, 12, 0, 0))
    rows = parse(tmp_path / "audit.csv", unset, scan)
    assert rows[0]["errors"] == "suspicious_date"
    assert rows[1]["errors"] == ""


def test_upload_date_is_suggested_instead_of_1970(tmp_path: Path) -> None:
    """Real case: a Nexus 5, from 2013, says 1970. The photo was uploaded in 2014.

    It used to be moved to ``1970-02``. The upload date is much closer, but still a
    guess, so a human has to confirm it. A second sign of 2014 makes it a conflict.
    """
    uploaded = datetime(2014, 7, 1, 16, 41, 50)
    unset = datetime(1970, 2, 6, 14, 16, 34)
    img = make_image(tmp_path / "IMG_19700206_141633.jpg", original=unset)
    make_sidecar(
        tmp_path / f"{img.name}.supplemental-metadata.json", taken=unset, uploaded=uploaded
    )
    other = make_image(tmp_path / "IMG_20140701_120000.jpg", original=unset)

    first, second = parse(tmp_path / "audit.csv", img, other)
    assert first["best_name"].startswith("2014-07-01-1641-50")
    assert "upload_date" in first["warnings"]
    assert first["errors"] == "suspicious_date"
    assert second["best_name"].startswith("2014-07-01-1200-00")
    assert second["errors"] == "date_conflict"
