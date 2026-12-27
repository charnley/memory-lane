"""Every tag that can appear in the ``warnings`` and ``errors`` columns of the audit CSV.

This is the only place where tags and their meaning are defined. The CLI help
and the summary printed by ``parse`` are generated from it.
"""

from enum import Enum


class _Tag(str, Enum):
    """A CSV tag that also carries an explanation."""

    description: str

    def __new__(cls, value: str, description: str) -> "_Tag":
        tag = str.__new__(cls, value)
        tag._value_ = value
        tag.description = description
        return tag

    def __str__(self) -> str:
        return str(self.value)


class WarningTag(_Tag):
    """Something is missing or uncertain. The file is still moved."""

    NO_DATE = "no_date", "no date found, so the file is named unknown_date"
    UPLOAD_DATE = "upload_date", "only the upload time is known, not when it was taken"
    UTC_TIME = "utc_time", "time is UTC, so it can be hours off from local time"
    SUSPICIOUS_DATE = "suspicious_date", "the camera clock was probably not set"
    NO_AUTHOR = "no_author", "no camera model found"
    NO_GPS = "no_gps", "no coordinates found"
    GOOGLE_VARIANT = "google_variant", "edited copy or effect made by Google Photos"


class ErrorTag(_Tag):
    """A human has to look at it. The file is not moved until the tag is cleared."""

    DATE_CONFLICT = "date_conflict", "date sources disagree by more than a day"
    PARSE_FAILED = "parse_failed", "the file could not be read"
