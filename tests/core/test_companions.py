"""Edge cases for Live Photos: a picture and a short video with the same name."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

import pytest
from helpers import make_image, make_sidecar, parse

from memory_lane.core import videos as video_funcs
from memory_lane.organize.inspect import inspect_media

LOCAL = datetime(2022, 12, 17, 10, 14, 13)
UTC = datetime(2022, 12, 17, 9, 14, 13)
UNSET = datetime(1904, 1, 1)


@pytest.fixture
def make_video(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    """Create a fake ``IMG_1.MP4`` with the given length and embedded date."""

    def make(*, seconds: float | None = 2.2, embedded: datetime | None = UNSET) -> Path:
        duration = None if seconds is None else timedelta(seconds=seconds)
        monkeypatch.setattr(video_funcs, "get_duration", lambda _path: duration)
        monkeypatch.setattr(video_funcs, "get_capture_datetime", lambda _path: embedded)
        path = tmp_path / "IMG_1.MP4"
        path.write_text("not a real video")
        return path

    return make


@pytest.mark.parametrize("embedded", [UNSET, None, UTC])
@pytest.mark.parametrize("picture_name", ["IMG_1.HEIC", "IMG_1.jpg"])
def test_video_follows_its_picture(
    tmp_path: Path, make_video: Callable[..., Path], picture_name: str, embedded: datetime | None
) -> None:
    """Real case: the clock in the video is not set, and it has no JSON.

    It gets the local time and author of the picture. No Google files are needed,
    so this also works for photos straight from a phone.
    """
    picture = make_image(tmp_path / picture_name, original=LOCAL, model="iPhone 13")
    photo, video = parse(tmp_path / "audit.csv", picture, make_video(embedded=embedded))

    assert video["datetime"] == photo["datetime"]
    assert video["author"] == photo["author"] != ""
    assert "companion=2022-12-17T10:14:13" in video["date_sources"]
    assert "utc_time" not in video["warnings"]
    assert video["errors"] == ""


def test_picture_without_exif_shares_its_json(
    tmp_path: Path, make_video: Callable[..., Path]
) -> None:
    """The picture only has a UTC time from its JSON. The video must still say so."""
    picture = make_image(tmp_path / "IMG_1.jpg")
    make_sidecar(tmp_path / "IMG_1.jpg.supplemental-metadata.json", taken=UTC, geo=(55.5, 12.5))
    photo, video = parse(tmp_path / "audit.csv", picture, make_video())

    assert video["datetime"] == photo["datetime"]
    assert "utc_time" in video["warnings"]
    assert video["gps_latitude"] == "55.5"


def test_picture_with_only_an_upload_date(tmp_path: Path, make_video: Callable[..., Path]) -> None:
    """The upload time does not become more reliable by passing it on to the video."""
    make_image(tmp_path / "IMG_1.jpg")
    make_sidecar(tmp_path / "IMG_1.jpg.supplemental-metadata.json", uploaded=UTC)
    (video,) = parse(tmp_path / "audit.csv", make_video())
    assert "upload_date" in video["warnings"]


@pytest.mark.parametrize(
    ("seconds", "embedded"),
    [
        pytest.param(30, UNSET, id="too long for a Live Photo"),
        pytest.param(None, UNSET, id="unknown length"),
        pytest.param(2, datetime(2021, 6, 1, 12, 0, 0), id="taken at another time"),
    ],
)
def test_same_name_is_not_enough(
    tmp_path: Path,
    make_video: Callable[..., Path],
    seconds: float | None,
    embedded: datetime,
) -> None:
    """Cameras start over at ``IMG_1``, so an unrelated video can have the same name."""
    make_image(tmp_path / "IMG_1.jpg", original=LOCAL, model="iPhone 13")
    (row,) = parse(tmp_path / "audit.csv", make_video(seconds=seconds, embedded=embedded))
    assert "companion" not in row["date_sources"]
    assert row["author"] == ""
    assert not row["datetime"].startswith("2022")


def test_picture_in_another_folder_is_not_a_companion(
    tmp_path: Path, make_video: Callable[..., Path]
) -> None:
    """Two people on the same trip both have an ``IMG_1``."""
    make_image(tmp_path / "Anna" / "IMG_1.jpg", original=LOCAL)
    (row,) = parse(tmp_path / "audit.csv", make_video())
    assert "no_date" in row["warnings"]


def test_damaged_picture_does_not_affect_the_video(
    tmp_path: Path, make_video: Callable[..., Path]
) -> None:
    """The picture cannot be read. The video can, so it must not be ``parse_failed``."""
    (tmp_path / "IMG_1.jpg").write_bytes(b"not a jpeg")
    (row,) = parse(tmp_path / "audit.csv", make_video(embedded=UTC))
    assert row["errors"] == ""
    assert row["datetime"].startswith("2022-12-17T09:14:13")


def test_inspect_shows_the_companion(tmp_path: Path, make_video: Callable[..., Path]) -> None:
    """``inspect`` must explain where the date of the video came from."""
    make_image(tmp_path / "IMG_1.jpg", original=LOCAL)
    result = inspect_media(make_video())
    assert result["sources"]["companion"] == result["selected"] == LOCAL.isoformat()
