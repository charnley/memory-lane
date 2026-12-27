"""Edge cases for finding the Takeout JSON that belongs to a photo.

A missed side-car means a missing date and a file named ``unknown_date``.
"""

from datetime import datetime
from pathlib import Path

import pytest
from helpers import make_image, make_sidecar

from memory_lane.formats.google_photos import find_takeout_metadata, origin

LONG = "a_really_long_screenshot_name_from_some_app_with_"  # 49 characters


@pytest.mark.parametrize(
    ("media", "sidecar"),
    [
        pytest.param(
            "foo(1).jpg", "foo.jpg.supplemental-metadata(1).json", id="counter moves to the end"
        ),
        pytest.param(
            "name_that_is_a_bit_long_01.jpg",
            "name_that_is_a_bit_long_01.jpg.supplemental-me.json",
            id="cut short",
        ),
        pytest.param(
            "name_that_is_a_bit_long_01(2).jpg",
            "name_that_is_a_bit_long_01.jpg.supplemental-me(2).json",
            id="cut short with counter",
        ),
        pytest.param("foo.jpg", "foo.jpg.json", id="older exports"),
        pytest.param(
            "foo-edited.jpg", "foo.jpg.supplemental-metadata.json", id="edited uses the original"
        ),
        pytest.param(
            "foo-edited(1).jpg",
            "foo.jpg.supplemental-metadata(1).json",
            id="edited with counter",
        ),
    ],
)
def test_sidecar_naming_variants(tmp_path: Path, media: str, sidecar: str) -> None:
    """The ways Google names side-cars. Only the plain form used to be found."""
    img = make_image(tmp_path / media)
    expected = make_sidecar(tmp_path / sidecar, taken=datetime(2020, 5, 5))
    assert find_takeout_metadata(img) == expected


def test_live_photo_video_uses_the_sidecar_of_the_picture(tmp_path: Path) -> None:
    """Real case: Google exports one JSON for ``IMG_1.HEIC`` + ``IMG_1.MP4``.

    The video was named ``unknown_date``. If it has its own JSON, that still wins.
    """
    video = tmp_path / "IMG_1.MP4"
    video.write_text("not a real video")
    shared = make_sidecar(tmp_path / "IMG_1.HEIC.supplemental-metadata.json")
    assert find_takeout_metadata(video) == shared

    own = make_sidecar(tmp_path / "IMG_1.MP4.supplemental-metadata.json")
    assert find_takeout_metadata(video) == own


def test_numbered_photo_does_not_use_another_photos_sidecar(tmp_path: Path) -> None:
    """``foo(1).jpg`` is a different photo from ``foo.jpg``. No date beats a wrong date."""
    img = make_image(tmp_path / "foo(1).jpg")
    make_sidecar(tmp_path / "foo.jpg.supplemental-metadata.json", taken=datetime(2020, 5, 5))
    assert find_takeout_metadata(img) is None


def test_very_long_names_are_checked_by_title(tmp_path: Path) -> None:
    """The name is so long that the JSON filename is only its first 46 characters.

    Two photos can share those, so the ``title`` inside decides who owns it.
    """
    mine = make_image(tmp_path / f"{LONG}1.jpg")
    other = make_image(tmp_path / f"{LONG}2.jpg")
    sidecar = make_sidecar(tmp_path / f"{LONG[:46]}.json", title=f"{LONG}1.jpg")

    assert find_takeout_metadata(mine) == sidecar
    assert find_takeout_metadata(other) is None


def test_numbered_variant_is_recognised() -> None:
    """``-edited(1)`` counted as an original, so ``--skip-warnings`` did not skip it."""
    assert origin("foo-edited(1).jpg") == "edited"
    assert origin("foo(1).jpg") == "original"
