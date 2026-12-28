"""Edge cases for the names of files without a date: readable, and safe in a shell."""

import re
import shlex
from pathlib import Path

import pytest
from helpers import make_image, media_in, parse

from memory_lane.cli import main
from memory_lane.core.naming import format_best_name

HASH = "42255abcdef"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("group_9 jimmy.png", "nodate_group_9_jimmy-42255.png"),
        ("games_timed.PNG", "nodate_games_timed-42255.png"),
        ("Anna & Bo - (final) [2].jpg", "nodate_Anna_Bo-final_2-42255.jpg"),
        ("it's $HOME; rm *.jpg", "nodate_it_s_HOME_rm-42255.jpg"),
        ("-rf.jpg", "nodate_rf-42255.jpg"),
        ("Rødgrød på Ærø.jpg", "nodate_Rødgrød_på_Ærø-42255.jpg"),
        ("Cafe\u0301.jpg", "nodate_Café-42255.jpg"),
        ("a\nb\tc.jpg", "nodate_a_b_c-42255.jpg"),
        ("???.jpg", "nodate_unnamed-42255.jpg"),
        ("🎉.jpg", "nodate_unnamed-42255.jpg"),
    ],
)
def test_name_without_date(name: str, expected: str) -> None:
    """These were all called ``unknown_date``, which threw away the only information.

    Letters of any language are safe. An accent stored separately, as macOS does, is
    kept as well.
    """
    assert format_best_name(None, HASH, name) == expected


@pytest.mark.parametrize("character", [chr(i) for i in range(1, 128) if chr(i) != "/"])
def test_no_character_needs_escaping(character: str) -> None:
    """Try every ASCII character. ``shlex.quote`` adds quotes if something is unsafe."""
    name = format_best_name(None, HASH, f"a{character}b.jpg")
    assert shlex.quote(name) == name


def test_very_long_name_fits(tmp_path: Path) -> None:
    """Names can be 255 bytes, and these letters take 3 bytes each."""
    name = format_best_name(None, HASH, "写" * 80 + ".jpg")
    assert len(name.encode()) < 255
    (tmp_path / name).touch()


@pytest.mark.parametrize("name", ["group_9 jimmy.png", "very long name " * 8 + ".png"])
def test_parsing_again_keeps_the_name(tmp_path: Path, name: str) -> None:
    """Without care it would become ``nodate_nodate_games-42255-42255.png``."""
    img = make_image(tmp_path / "in" / name)
    first = parse(tmp_path / "1.csv", img)[0]["best_name"]
    renamed = img.rename(img.with_name(first))
    assert parse(tmp_path / "2.csv", renamed)[0]["best_name"] == first


def test_same_name_in_two_folders(tmp_path: Path) -> None:
    """Every phone has an ``image.png``. The hash keeps them apart."""
    files = [make_image(tmp_path / d / "image.png", color=i) for i, d in enumerate("ab")]
    audit = tmp_path / "audit.csv"
    parse(audit, *files)
    assert main(["organize", "move", str(audit), str(tmp_path / "out")]) == 0
    names = [p.name for p in media_in(tmp_path / "out")]
    assert len(names) == 2
    assert all(re.fullmatch(r"nodate_image-[0-9a-f]{5}\.png", name) for name in names)
