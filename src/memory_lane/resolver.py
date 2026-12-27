"""Settle conflicting and suspicious dates in an audit CSV.

Only the CSV is changed, never a photo. All cells that depend on the date are updated
together, so that they cannot contradict each other.
"""

import csv
import datetime
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Optional

from memory_lane import format_best_name
from memory_lane.file_funcs import (
    get_date_warnings,
    has_suspicious_date,
    is_epoch_sentinel,
    is_utc,
    select_capture_source,
)
from memory_lane.tags import ErrorTag, WarningTag

Row = dict[str, str]

SOURCES = ("embedded", "json_photo", "json_creation", "filename", "companion")
# A date typed by the user. It is kept in date_sources, to show that it was a choice.
MANUAL = "manual"

_REQUIRED_COLUMNS = {
    "path",
    "hash",
    "datetime",
    "year_month",
    "date_sources",
    "best_name",
    "warnings",
    "errors",
}
_DATE_FORMATS = ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S")
_DATE_WARNINGS = {
    WarningTag.NO_DATE.value,
    WarningTag.UPLOAD_DATE.value,
    WarningTag.UTC_TIME.value,
    ErrorTag.SUSPICIOUS_DATE.value,  # Was a warning in older CSV files
}
# Errors that are solved by choosing a date.
_DATE_ERRORS = {ErrorTag.DATE_CONFLICT.value, ErrorTag.SUSPICIOUS_DATE.value}


class ResolveError(ValueError):
    """The request cannot be carried out. The message is meant for the user."""


def parse_date(text: str) -> datetime.datetime:
    """Parse a date typed by the user, with or without a time."""
    for fmt in _DATE_FORMATS:
        try:
            return datetime.datetime.strptime(text.strip().replace("T", " "), fmt)
        except ValueError:
            continue
    raise ResolveError(f"{text!r} is not a date like 1987-06-15 or '1987-06-15 14:30:00'")


def _split_tags(value: str) -> list[str]:
    return [tag.strip() for tag in value.split(",") if tag.strip()]


def _read_sources(row: Row) -> dict[str, datetime.datetime]:
    sources = {}
    for item in row["date_sources"].split(";"):
        name, _, value = item.partition("=")
        try:
            sources[name.strip()] = datetime.datetime.fromisoformat(value.strip())
        except ValueError:  # Empty, or damaged by hand editing
            continue
    return sources


def get_choices(row: Row) -> dict[str, datetime.datetime]:
    """Return the dates to choose from. "Clock not set" dates are never a choice."""
    return {
        name: date
        for name, date in _read_sources(row).items()
        if name in SOURCES and not is_epoch_sentinel(date)
    }


def needs_date(row: Row) -> bool:
    return not _DATE_ERRORS.isdisjoint(_split_tags(row["errors"]))


class Audit:
    """An audit CSV that can be edited. Columns added by the user are kept."""

    def __init__(self, path: Path) -> None:
        self.path = path
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f, restval="")
            self.columns = list(reader.fieldnames or [])
            self.rows: list[Row] = list(reader)
        missing = _REQUIRED_COLUMNS - set(self.columns)
        if missing:
            raise ResolveError(f"CSV is missing required columns: {', '.join(sorted(missing))}")
        if any(None in row for row in self.rows):
            raise ResolveError("CSV has rows with more cells than there are columns")

    def conflicts(self) -> list[Row]:
        """Return the rows for which a human has to choose the date."""
        return [row for row in self.rows if needs_date(row)]

    def find(self, name: str) -> list[Row]:
        """Return the rows of one file, given its path or the last part of it."""
        wanted = Path(name).parts
        rows = [r for r in self.rows if wanted and Path(r["path"]).parts[-len(wanted) :] == wanted]
        paths = sorted({row["path"] for row in rows})
        if not paths:
            raise ResolveError(f"{name} is not in {self.path}")
        if len(paths) > 1:
            listing = "\n  ".join(paths)
            raise ResolveError(
                f"{name} matches several files, give more of the path:\n  {listing}"
            )
        return rows

    def save(self) -> None:
        """Replace the CSV in one step, so that a crash cannot leave half a file."""
        path = self.path.resolve()  # Keep a symbolic link as it is
        fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}-")
        try:
            with open(fd, "w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=self.columns, lineterminator="\n")
                writer.writeheader()
                writer.writerows(self.rows)
                f.flush()
                os.fsync(f.fileno())
            shutil.copymode(path, temp_name)
            os.replace(temp_name, path)
        except BaseException:
            os.unlink(temp_name)
            raise


def _set_date(row: Row, source: str, date: datetime.datetime) -> None:
    if ErrorTag.PARSE_FAILED.value in _split_tags(row["errors"]) or not row["hash"]:
        raise ResolveError(f"{row['path']} could not be read, so it cannot get a new name")

    suffix = Path(row["path"]).suffix.lower()
    sources = _read_sources(row)
    sources.pop(MANUAL, None)
    date_warnings: list[WarningTag] = []
    if source == MANUAL:
        sources[MANUAL] = date
    else:
        date_warnings = get_date_warnings(source, date, suffix)

    other_warnings = [tag for tag in _split_tags(row["warnings"]) if tag not in _DATE_WARNINGS]
    errors = [tag for tag in _split_tags(row["errors"]) if tag not in _DATE_ERRORS]
    row["datetime"] = date.isoformat(timespec="microseconds")
    row["year_month"] = date.strftime("%Y-%m")
    row["date_sources"] = ";".join(f"{name}={d.isoformat()}" for name, d in sources.items())
    row["best_name"] = format_best_name(date, row["hash"], suffix)
    row["warnings"] = ",".join([*(tag.value for tag in date_warnings), *other_warnings])
    row["errors"] = ",".join(errors)


def use_source(row: Row, source: str, *, allow_suspicious: bool = True) -> None:
    """Settle a row with one of the dates that were found.

    A date in 1970 can be right for a scanned photo, but someone has to look at it.
    Use ``allow_suspicious=False`` when settling many files at once.
    """
    choices = get_choices(row)
    if source not in choices:
        available = ", ".join(choices) or "none"
        raise ResolveError(f"{row['path']} has no usable {source} date (available: {available})")
    suffix = Path(row["path"]).suffix.lower()
    if not allow_suspicious and has_suspicious_date({"": choices[source]}, suffix):
        raise ResolveError(f"{row['path']} has a suspicious {source} date: {choices[source]}")
    _set_date(row, source, choices[source])


def use_date(row: Row, date: datetime.datetime) -> None:
    """Settle a row with a date typed by the user."""
    _set_date(row, MANUAL, date)


def open_file(path: Path) -> None:
    """Show a photo or video in the default program of the desktop."""
    if not path.is_file():
        print(f"  File not found: {path}")
        return
    if sys.platform == "win32":
        os.startfile(path)
        return
    command = "open" if sys.platform == "darwin" else "xdg-open"
    try:
        subprocess.Popen(
            [command, str(path.absolute())],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        print(f"  Could not open the file: {exc}")


def _print_choices(row: Row, choices: dict[str, datetime.datetime]) -> None:
    suffix = Path(row["path"]).suffix.lower()
    suggested = select_capture_source(choices, suffix)
    for number, (name, date) in enumerate(choices.items(), start=1):
        notes = []
        if name == "json_creation":
            notes.append("upload time")
        if is_utc(name, suffix):
            notes.append("UTC")
        if name == suggested:
            notes.append("suggested")
        note = f"  ({', '.join(notes)})" if notes else ""
        print(f"  {number}) {name:<14} {date}{note}")


def _ask_one(row: Row, ask: Callable[[str], str]) -> Optional[bool]:
    """Ask about one row. Returns True if settled, False if skipped, None to quit."""
    choices = get_choices(row)
    names = list(choices)
    _print_choices(row, choices)
    prompt = f"Choose 1-{len(names)}, type" if names else "Type"
    while True:
        try:
            answer = ask(f"{prompt} a date, [o]pen, [s]kip or [q]uit: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None
        if answer.lower() in ("q", "quit"):
            return None
        if answer.lower() in ("s", "skip"):
            return False
        if answer.lower() in ("o", "open"):
            open_file(Path(row["path"]))
            continue
        try:
            if answer in [str(number) for number in range(1, len(names) + 1)]:
                use_source(row, names[int(answer) - 1])
            else:
                use_date(row, parse_date(answer))
        except ResolveError as exc:
            print(f"  {exc}")
            continue
        return True


def resolve_interactively(audit: Audit, ask: Callable[[str], str] = input) -> int:
    """Go through all conflicts, saving after every answer. Returns how many were settled."""
    settled = 0
    conflicts = audit.conflicts()
    for number, row in enumerate(conflicts, start=1):
        print(f"\n[{number}/{len(conflicts)}] {row['path']}")
        for tag in ErrorTag:
            if tag.value in _split_tags(row["errors"]):
                print(f"  {tag}: {tag.description}")
        result = _ask_one(row, ask)
        if result is None:
            break
        if result:
            audit.save()
            settled += 1
            print(f"  -> {row['best_name']}")
    return settled
