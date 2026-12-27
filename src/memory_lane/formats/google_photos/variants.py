"""Detect Google Photos export variants (edited, effects, motion, ...)."""

import re
from pathlib import Path

_VARIANT_SUFFIX_RE = re.compile(r"(?i)-(?:edited|effects|motion|animation)$")

_COUNTER_RE = re.compile(r"^(.+)(\(\d+\))$")


def split_counter(filename: str) -> tuple[str, str]:
    """Split off Google's duplicate counter: ``foo(1).jpg`` -> ``("foo.jpg", "(1)")``."""
    path = Path(filename)
    match = _COUNTER_RE.match(path.stem)
    if match is None:
        return filename, ""
    return match.group(1) + path.suffix, match.group(2)


def original_name(filename: str) -> str:
    """Name of the file a variant was made from: ``foo-edited(1).jpg`` -> ``foo(1).jpg``."""
    base, counter = split_counter(filename)
    path = Path(base)
    return _VARIANT_SUFFIX_RE.sub("", path.stem) + counter + path.suffix


def origin(filename: str) -> str:
    """Return whether a file looks like an original or a Google Photos variant.

    Takeout frequently exports both the original file and a modified copy
    (``foo-edited.jpg``, ``foo-EFFECTS.jpg``, ``foo-MOTION.gif``, ...). The
    returned value makes it easy to spot those rows in the audit CSV.
    """
    stem = Path(split_counter(filename)[0]).stem
    while True:
        new_stem = _VARIANT_SUFFIX_RE.sub("", stem)
        if new_stem == stem:
            return "original"
        lowered = stem.lower()
        if "-edited" in lowered:
            return "edited"
        if "-effects" in lowered:
            return "effects"
        if "-motion" in lowered:
            return "motion"
        if "-animation" in lowered:
            return "animation"
        stem = new_stem
    return "unknown"
