# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The page Study in parts: the list, the one highlighted press that says what it does, and
the single steps in the closed details.

    uv run pytest tests/test_regen_eval_ui_parts.py
"""

# ruff: noqa: F401, F811 - the fixtures of ui_parts_help are imported to be found
from __future__ import annotations

import re
import shutil

import pytest
from conftest import git_available
from study_walk import (
    form_values,
    interface,
    text_of,
)
from ui_parts_help import (
    candidates_only,
    frozen,
    home,
    lead,
    outside_details,
    study,
)

pytestmark = [
    pytest.mark.regen,
    pytest.mark.slow,
    pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof missing"),
    pytest.mark.skipif(not git_available(), reason="git is not installed"),
]


def test_after_the_freeze_the_page_has_the_parts_and_one_press_that_says_what_it_does(
    study,
):
    candidates_only(study)
    with interface(study) as web:
        page = web.get("/study").body
        outside = outside_details(page)
        for word in ("mkdir", "uv run", "in a terminal"):
            assert word not in outside, word
        assert page.count('<div class="lead') == 1
        steps = outside.split('<ol class="steps parts">')[1].split("</ol>")[0]
        names = re.findall(r"<li[^>]*>(.*?)</li>", steps)
        assert [re.sub(r"<.*?>|&#10003;", "", n).strip() for n in names] == [
            "Prepare", "Calibrate", "Run", "Reproduce", "Gate",
            "Coding, only if a run was rejected", "Report", "Change: not needed",
            "Improve: optional",
        ]  # fmt: skip
        assert '<li class="here" aria-current="step">Prepare</li>' in steps
        block = lead(web)
        assert block.count("<button") == 1 and block.count("<form") == 1
        said = text_of(block)
        assert "Next: Prepare" in said
        assert "Prepare: runs the test suite with " in said
        assert " … and writes pytest.log" in said
        assert "hashes the model file" in said and "compares the hash" in said
        assert 'name="part" value="0"' in block
        # the single step stays reachable inside the details, and is not highlighted
        folded = page.split("<details><summary>Details</summary>")[1]
        assert "Run only this step" in folded
        assert "/study/setup" in folded.split("Run only this step")[1]
        assert 'class="go"' not in folded and '<div class="lead' not in folded
        assert '<div class="step' in folded


def test_the_press_names_the_step_it_saw(study):
    candidates_only(study)
    with interface(study) as web:
        block = lead(web)
        values = form_values(block)
        refused = web.post("/study/part", {**values, "seen": "0" * 16})
        assert refused.status == 409
        assert "moved on" in text_of(refused.body)
        assert web.server.app.chain is None


def test_the_single_steps_are_in_the_details_and_never_highlighted(study):
    candidates_only(study)
    with interface(study) as web:
        page = web.get("/study").body
        folded = page.split("<details><summary>Details</summary>")[1].split(
            "</details>"
        )[0]
        assert "/study/setup" in folded
        assert folded.count("Run only this step") == 1
        highlighted = re.findall(r'<div class="lead[^>]*>.*?</div>', page, re.DOTALL)
        assert len(highlighted) == 1 and "/study/setup" not in highlighted[0]
        assert 'class="go"' not in page
