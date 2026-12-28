"""Content hashing for media files."""

import hashlib
from pathlib import Path

BUF_SIZE = 65536


def get_filename_hash(filename: Path) -> str:
    """Return the SHA-1 hex digest of a file's contents."""
    sha1 = hashlib.sha1()
    with open(filename, "rb") as f:
        while True:
            data = f.read(BUF_SIZE)
            if not data:
                break
            sha1.update(data)
    return sha1.hexdigest()
