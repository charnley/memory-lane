"""Tests for ``memory-lane completion {bash,zsh}``."""

import shutil
import subprocess
from typing import Any

import pytest

from memory_lane.cli import main


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_completion_includes_commands_and_choices(shell: str, capsys: Any) -> None:
    assert main(["completion", shell]) == 0
    script = capsys.readouterr().out

    for expected in (
        "organize",
        "completion",
        "parse",
        "resolve",
        "move",
        "undo",
        "inspect",
        "--by-year-month",
        "--skip-warnings",
        "google_variant",
        "embedded_local",
        "DEBUG",
    ):
        assert expected in script


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_completion_script_has_valid_shell_syntax(shell: str, capsys: Any) -> None:
    binary = shutil.which(shell)
    if binary is None:
        pytest.skip(f"{shell} is not installed")

    assert main(["completion", shell]) == 0
    script = capsys.readouterr().out

    result = subprocess.run(
        [binary, "-n"],
        input=script,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("words", "cword", "expected"),
    [
        (["memory-lane", ""], 1, {"organize", "completion"}),
        (["memory-lane", "organize", ""], 2, {"parse", "resolve", "move", "undo", "inspect"}),
        (
            ["memory-lane", "organize", "move", "audit.csv", "--skip-warnings", ""],
            5,
            {
                "no_date",
                "upload_date",
                "utc_time",
                "maybe_resaved",
                "no_author",
                "no_gps",
                "google_variant",
            },
        ),
        (
            ["memory-lane", "organize", "move", "--by-"],
            3,
            {"--by-year-month"},
        ),
        (
            ["memory-lane", "completion", ""],
            2,
            {"bash", "zsh"},
        ),
    ],
)
def test_bash_completion_runtime_replies(
    words: list[str], cword: int, expected: set[str], capsys: Any
) -> None:
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not installed")

    assert main(["completion", "bash"]) == 0
    script = capsys.readouterr().out

    quoted_words = " ".join(f'"{w}"' for w in words)
    driver = (
        f"{script}\n"
        f"COMP_WORDS=({quoted_words})\n"
        f"COMP_CWORD={cword}\n"
        "_memory_lane_completions\n"
        'printf "%s\\n" "${COMPREPLY[@]}"\n'
    )
    result = subprocess.run(
        [bash],
        input=driver,
        text=True,
        capture_output=True,
        check=True,
    )
    replies = {line for line in result.stdout.splitlines() if line}
    assert replies == expected
