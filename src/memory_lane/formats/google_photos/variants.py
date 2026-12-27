"""Detect Google Photos export variants (edited, effects, motion, ...)."""

import re
from pathlib import Path

_VARIANT_SUFFIX_RE = re.compile(r"(?i)-(?:edited|effects|motion|animation)$")


def origin(filename: str) -> str:
    """Return whether a file looks like an original or a Google Photos variant.

    Takeout frequently exports both the original file and a modified copy
    (``foo-edited.jpg``, ``foo-EFFECTS.jpg``, ``foo-MOTION.gif``, ...). The
    returned value makes it easy to spot those rows in the audit CSV.
    """
    stem = Path(filename).stem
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
