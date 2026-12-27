"""Edge cases for ``author``: telling apart cameras of the same model."""

from pathlib import Path

import pytest
from helpers import make_image
from PIL import ExifTags

from memory_lane.image_funcs import get_device_fingerprint

SERIAL = ExifTags.Base.BodySerialNumber
OWNER = ExifTags.Base.CameraOwnerName


def _author(folder: Path, extra: dict[ExifTags.Base, str], model: str = "EOS R5") -> str | None:
    return get_device_fingerprint(make_image(folder / "x.jpg", model=model, extra=extra))


@pytest.mark.parametrize("tag", [SERIAL, OWNER])
def test_same_model_different_camera(tmp_path: Path, tag: ExifTags.Base) -> None:
    """Two friends own the same camera model. They used to be one author."""
    assert _author(tmp_path, {tag: "111"}) != _author(tmp_path, {tag: "222"})


def test_owner_name_does_not_split_a_camera_with_a_serial(tmp_path: Path) -> None:
    """The owner enters their name halfway through the trip. It is still one camera."""
    before = _author(tmp_path, {SERIAL: "111"})
    assert _author(tmp_path, {SERIAL: "111", OWNER: "Jimmy"}) == before


def test_software_update_does_not_split_a_phone(tmp_path: Path) -> None:
    """A phone is updated during the trip. It is still one phone."""
    old = _author(tmp_path, {ExifTags.Base.Software: "17.1"}, model="iPhone 15")
    assert _author(tmp_path, {ExifTags.Base.Software: "17.2"}, model="iPhone 15") == old


def test_placeholder_serial_is_ignored(tmp_path: Path) -> None:
    """Some cameras write a serial of only zeros. The owner name is more useful."""
    first = _author(tmp_path, {SERIAL: "0000", OWNER: "Jimmy"})
    assert first != _author(tmp_path, {SERIAL: "0000", OWNER: "Anna"})
