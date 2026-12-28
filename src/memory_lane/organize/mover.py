"""Move files according to an audit CSV, without ever losing one.

Guarantees:

- The whole plan is checked before the first file is touched.
- An existing file is never overwritten.
- A source is only removed once its content is safely at the destination.
- Every move is written to an undo log *before* it happens.
"""

import datetime
import filecmp
import json
import logging
import os
import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePath
from typing import Iterable, Mapping, Optional

from memory_lane.core.hashing import get_filename_hash

UNDO_LOG_PREFIX = "memory-lane-undo-"


@dataclass
class MovePlan:
    """What a ``move`` would do."""

    moves: list[tuple[Path, Path]] = field(default_factory=list)
    # Reasons the plan as a whole is unsafe. Nothing may be moved if there are any.
    problems: list[str] = field(default_factory=list)
    already_done: int = 0
    filtered: int = 0
    # (file, the file with the same content)
    duplicates: list[tuple[Path, Path]] = field(default_factory=list)
    # (file, its errors)
    needs_review: list[tuple[Path, str]] = field(default_factory=list)
    missing: list[Path] = field(default_factory=list)


def _tags(value: object) -> set[str]:
    return {tag.strip() for tag in str(value or "").split(",") if tag.strip()}


def _is_plain_filename(name: str) -> bool:
    return name not in ("", ".", "..") and "\0" not in name and PurePath(name).name == name


def _dest_key(dest: Path) -> str:
    """Compare names case-insensitively, as macOS, Windows and exFAT disks do."""
    return str(dest).casefold()


def build_plan(
    rows: Iterable[Mapping[str, Optional[str]]],
    target: Path,
    *,
    by_year_month: bool = False,
    skip_warnings: Iterable[str] = (),
    allow_errors: bool = False,
) -> MovePlan:
    """Decide what to move, and find everything that makes the plan unsafe."""
    plan = MovePlan()
    skip_tags = set(skip_warnings)
    claimed: dict[str, Path] = {}
    seen_sources: dict[Path, Path] = {}

    by_size: defaultdict[int, list[Path]] = defaultdict(list)

    # Of files with the same content, prefer to move one that has a date.
    for row in sorted(rows, key=lambda row: not row.get("datetime")):
        src = Path(str(row["path"] or ""))
        name = row["best_name"] or ""

        if skip_tags & _tags(row.get("warnings")):
            logging.debug("Skipping %s because of its warnings", src)
            plan.filtered += 1
            continue
        errors = _tags(row.get("errors"))
        if errors and not allow_errors:
            plan.needs_review.append((src, ", ".join(sorted(errors))))
            continue

        if not _is_plain_filename(name):
            plan.problems.append(f"best_name {name!r} for {src} is not a plain filename")
            continue
        folder = target
        if by_year_month and row.get("datetime"):
            try:
                date = datetime.datetime.fromisoformat(str(row["datetime"]))
            except ValueError:
                plan.problems.append(f"datetime {row['datetime']!r} for {src} is not a date")
                continue
            folder = target / date.strftime("%Y-%m")
        dest = folder / name

        if not src.is_file():
            if dest.is_file():
                logging.debug("Already moved: %s -> %s", src, dest)
                plan.already_done += 1
                by_size[dest.stat().st_size].append(dest)
            else:
                plan.missing.append(src)
            continue
        if src.is_symlink():
            plan.problems.append(f"{src} is a symbolic link; list the real file instead")
            continue
        if src.resolve() == dest.resolve():
            logging.debug("Skipping already-correct name: %s", src)
            plan.already_done += 1
            by_size[src.stat().st_size].append(src)
            continue

        real_src = src.resolve()
        if real_src in seen_sources:
            if seen_sources[real_src] != dest:
                plan.problems.append(
                    f"{src} is listed twice: as {seen_sources[real_src]} and as {dest}"
                )
            continue
        seen_sources[real_src] = dest

        # The same content under another name, such as x.jpg and x.jpeg
        size = src.stat().st_size
        same = next((p for p in by_size[size] if filecmp.cmp(src, p, shallow=False)), None)
        if same is not None:
            plan.duplicates.append((src, same))
            continue

        # Whoever has the destination: a file on disk, or an earlier row.
        owner = dest if os.path.lexists(dest) else claimed.get(_dest_key(dest))
        if owner is not None:
            if owner.is_file() and filecmp.cmp(src, owner, shallow=False):
                plan.duplicates.append((src, owner))
            else:
                plan.problems.append(f"{src} and {owner} are different but both map to {dest}")
            continue

        claimed[_dest_key(dest)] = src
        by_size[size].append(src)
        plan.moves.append((src, dest))

    return plan


def _copy_verified(src: Path, dest: Path) -> None:
    """Copy *src* to a new file *dest* and read it back to check the content."""
    with open(src, "rb") as fin, open(dest, "xb") as fout:  # "x" fails if dest exists
        try:
            shutil.copyfileobj(fin, fout, 1024 * 1024)
            fout.flush()
            os.fsync(fout.fileno())
        except BaseException:
            dest.unlink()
            raise
    try:
        if get_filename_hash(src) != get_filename_hash(dest):
            raise OSError(f"Copy of {src} does not match the original")
        try:
            shutil.copystat(src, dest)
        except OSError as exc:  # Some network and FAT disks refuse permissions
            logging.warning("Could not copy timestamps/permissions to %s: %s", dest, exc)
    except BaseException:
        dest.unlink()
        raise


def safe_move(src: Path, dest: Path) -> None:
    """Move *src* to *dest*, also across disks. Raises FileExistsError if *dest* exists."""
    try:
        # Unlike rename(), link() refuses to replace an existing file.
        os.link(src, dest)
    except FileExistsError:
        raise
    except OSError:
        # Another disk, or a filesystem without hard links.
        _copy_verified(src, dest)

    try:
        src.unlink()
    except OSError:
        dest.unlink()  # Could not finish the move, so go back to how it was.
        raise


def execute_plan(plan: MovePlan, target: Path) -> tuple[int, int, Optional[Path]]:
    """Carry out a plan. Returns (moved, failed, undo log path)."""
    if plan.problems:
        raise ValueError("Refusing to execute a plan with problems")
    if not plan.moves:
        return 0, 0, None

    target.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    log_path = target / f"{UNDO_LOG_PREFIX}{stamp}.jsonl"
    moved = failed = 0

    with open(log_path, "x", encoding="utf-8") as log:
        for src, dest in plan.moves:
            entry = {"src": str(src.absolute()), "dest": str(dest.absolute())}
            log.write(json.dumps(entry) + "\n")
            log.flush()
            os.fsync(log.fileno())
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                safe_move(src, dest)
                logging.info("Moved %s -> %s", src, dest)
                moved += 1
            except OSError as exc:
                logging.error("Failed to move %s: %s", src, exc)
                failed += 1
    return moved, failed, log_path


def undo(log_path: Path) -> tuple[int, int]:
    """Move files back to where an undo log says they came from. Returns (restored, failed)."""
    entries = []
    for number, line in enumerate(log_path.read_text(encoding="utf-8").splitlines(), start=1):
        try:
            entry = json.loads(line)
            entries.append((Path(entry["src"]), Path(entry["dest"])))
        except (ValueError, KeyError, TypeError):
            # A crash can cut the last line short; that move never started.
            logging.warning("Ignoring unreadable line %d in %s", number, log_path)

    restored = failed = 0
    for src, dest in reversed(entries):
        if os.path.lexists(src):
            # Never moved, already restored, or something new is there now.
            logging.warning("Not restoring, a file is already there: %s", src)
            continue
        try:
            src.parent.mkdir(parents=True, exist_ok=True)
            safe_move(dest, src)
            logging.info("Restored %s -> %s", dest, src)
            restored += 1
        except OSError as exc:
            logging.error("Failed to restore %s: %s", src, exc)
            failed += 1
    return restored, failed
