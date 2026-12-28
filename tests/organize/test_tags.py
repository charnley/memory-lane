"""The tags are used in CSV files that people keep, and must be explained everywhere."""

import logging
from pathlib import Path

import pytest
from helpers import make_image, parse

from memory_lane.cli import main
from memory_lane.organize.tags import ErrorTag, WarningTag

README = Path(__file__).parents[2] / "README.md"


@pytest.mark.parametrize("tag", [*WarningTag, *ErrorTag])
def test_every_tag_is_explained(tag: WarningTag | ErrorTag) -> None:
    """Adding a tag without describing it, also in the README, is a mistake."""
    assert tag.description
    assert f"| ``{tag}`` |" in README.read_text(encoding="utf-8")


def test_csv_has_plain_tag_names(tmp_path: Path) -> None:
    """The CSV must have ``no_date``, not ``WarningTag.NO_DATE``."""
    row = parse(tmp_path / "audit.csv", make_image(tmp_path / "a.jpg"))[0]
    assert row["warnings"] == "no_date,no_author,no_gps"


def test_parse_summarises_tags(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """With thousands of files nobody reads every line, so end with the totals."""
    files = [make_image(tmp_path / f"{i}.jpg", color=i) for i in range(3)]
    with caplog.at_level(logging.INFO):
        parse(tmp_path / "audit.csv", *files)
    summary = [record.getMessage().split() for record in caplog.records]
    assert ["3", "no_date", *WarningTag.NO_DATE.description.split()] in summary


def test_misspelled_skip_warning_is_refused(tmp_path: Path) -> None:
    """A typo used to skip nothing, so the files it should hold back were moved."""
    with pytest.raises(SystemExit):
        main(["organize", "move", "audit.csv", str(tmp_path), "--skip-warnings", "google_varient"])
