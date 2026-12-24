# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One state of the study for one request: the page, the lead of a job page and the coach
tell the same, and a job page never offers a step of a chain.

    uv run pytest tests/test_regen_eval_ui_state.py
"""

# ruff: noqa: F401, F811 - the fixtures of ui_parts_help are imported to be found
from __future__ import annotations

import shutil
import time

import pytest
from conftest import git_available
from study_walk import (
    files_that_no_command_writes,
    interface,
    point_at_the_model,
    simple_model,
    text_of,
)
from ui_parts_help import (
    candidates_only,
    count_calls,
    frozen,
    home,
    press,
    study,
    wait_chain,
)

from babregen_slm.ui import guide

pytestmark = [
    pytest.mark.regen,
    pytest.mark.slow,
    pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof missing"),
    pytest.mark.skipif(not git_available(), reason="git is not installed"),
]


def test_a_request_decides_the_next_action_once(study, monkeypatch):
    """The page, the lead of a job page and the coach each decided the next action: three
    answers to one question, made again for every request."""
    from babregen_slm.ui.jobs import Outcome

    candidates_only(study)
    calls = count_calls(monkeypatch, guide, "next_action")
    with interface(study) as web:
        assert web.get("/study").status == 200
        assert len(calls) == 1
        store = web.server.app.store
        job = store.finish(
            store.create("setup", "write pytest.log", {}), Outcome("ok", "a")
        )
        calls.clear()
        assert web.get(f"/jobs/{job.id}").status == 200
        assert len(calls) == 1


def test_a_job_page_inside_a_chain_never_offers_a_step_of_the_chain(study):
    files_that_no_command_writes(study)
    with simple_model() as model, interface(study) as web:
        point_at_the_model(web, model.url)
        press(web)
        app = web.server.app
        end = time.monotonic() + 60
        while not web.server.app.store.all() and time.monotonic() < end:
            time.sleep(0.05)
        job = app.store.all()[-1]
        page = web.get(f"/jobs/{job.id}").body
        assert "Part 2 of 9: Calibrate" in text_of(page)
        assert page.count('<div class="lead') <= 1
        assert "/study/part" not in page
        wait_chain(web)
        ended = web.get(f"/jobs/{job.id}").body
        # the page of a job says what the study does now and holds no press of a part
        assert "The study now: Next: Run." in text_of(ended)
        assert "/study/part" not in ended and '<div class="lead' not in ended
