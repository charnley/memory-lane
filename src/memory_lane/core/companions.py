"""Find files that belong together, wherever they came from.

This is about how files relate to each other. How a certain source, such as Google
Takeout, stores its metadata belongs in ``memory_lane.core.formats``.
"""

import datetime
from pathlib import Path
from typing import Iterator

from memory_lane.constants import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS
from memory_lane.core import videos

# Live Photos are about 3 seconds.
_MAX_LIVE_PHOTO_DURATION = datetime.timedelta(seconds=5)


def iter_companion_pictures(path: Path) -> Iterator[Path]:
    """Yield pictures that *path* may be the Live Photo video of.

    A Live Photo is a picture and a short video with the same name, like
    ``IMG_1.HEIC`` and ``IMG_1.MOV``. Cameras reuse names, so the caller should
    also check that the dates agree.
    """
    if path.suffix.lower() not in VIDEO_EXTENSIONS:
        return
    names = [path.stem + case for ext in IMAGE_EXTENSIONS for case in (ext.upper(), ext)]
    pictures = [path.with_name(name) for name in names if path.with_name(name).is_file()]
    if not pictures:
        return  # Reading the duration is slow, so do it last

    duration = videos.get_duration(path)
    if duration is not None and duration <= _MAX_LIVE_PHOTO_DURATION:
        yield from pictures
