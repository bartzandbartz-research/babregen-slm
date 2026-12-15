# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The page ``docs/tutorial-spanregen.qmd`` names presses, links and commands. Each name
that it quotes is one that the package has, so that the page does not drift from the pages
of the interface."""

from pathlib import Path

import pytest

from babregen_slm.cli import build_parser
from babregen_slm.start import EXAMPLES_URL

ROOT = Path(__file__).parent.parent
UI = ROOT / "src" / "babregen_slm" / "ui"
PAGE = (ROOT / "docs" / "tutorial-spanregen.qmd").read_text(encoding="utf-8")
FLAT = " ".join(PAGE.split())


def _source(module: str) -> str:
    return (UI / module).read_text(encoding="utf-8")


def test_the_page_names_the_three_presses_of_the_freeze_as_the_block_does():
    block = _source("freeze_pages.py")
    for press in ("Create the branch study", "Hash the model file", "Freeze the study"):
        assert f'"Next: {press}"' in FLAT and f'"{press}"' in block, press
    assert "git switch -c study" in FLAT and 'BRANCH = "study"' in _source("freeze.py")


def test_the_page_names_every_part_of_the_study_by_its_name():
    names = ("Prepare", "Calibrate", "Run", "Reproduce", "Gate", "Coding", "Report")
    for name in names:
        assert name in FLAT and f'"{name}"' in _source("parts.py"), name


@pytest.mark.parametrize(
    "words, module",
    [
        ("Submit the answers", "review_pages.py"),
        ("Stop after this step", "routes.py"),
        ("Check again", "detected.py"),
        ("Explain this failure", "coach_pages.py"),
        ("Write down a deviation", "coach_pages.py"),
        ("Rate the survivors (", "reviews.py"),
        ("Code the rejected runs (", "reviews.py"),
        ("waits for the commit of Reproduce", "web.py"),
    ],
)
def test_a_label_that_the_page_quotes_is_in_the_source_of_the_interface(words, module):
    assert words in FLAT and words in _source(module), words


def test_the_commands_of_the_page_are_ones_that_exist():
    assert EXAMPLES_URL in PAGE
    assert build_parser().parse_args(["start", "--port", "8770"]).port == 8770
    assert "babregen-slm start --root" not in FLAT


def test_the_page_is_in_the_navigation_and_linked_from_the_other_pages():
    assert "docs/tutorial-spanregen.qmd" in (ROOT / "_quarto.yml").read_text()
    for name in ("docs/tutorial.qmd", "docs/getting-started.qmd"):
        assert "tutorial-spanregen.qmd" in (ROOT / name).read_text(encoding="utf-8")
