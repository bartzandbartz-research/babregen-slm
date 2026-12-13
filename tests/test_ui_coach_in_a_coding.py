# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The coach and pi in the phases of a coding: they step back until its final answers are
taken in. Everything is a FIXTURE in a temporary project; the answers are dummy answers
written from the data of the page, never a human coding."""

from __future__ import annotations

import pytest
from coding_project import RUN_NAME
from test_regen_eval_ui_reviews_coding import (
    RUNS,
    login,
    ok,
    project,
    proposal,
    start_in_browser,
)
from ui_client import running
from ui_review_walk import export_coding, give, press, wait_job

pytestmark = pytest.mark.regen


def test_the_coach_and_pi_step_back_during_a_coding_until_its_final_answers_are_taken_in(
    tmp_path, monkeypatch
):
    """Seen to fail with ``review.kind == "gate"`` alone: the coach answered and pi was
    offered at every stage of the coding."""
    import fake_pi

    from babregen_slm import pi
    from babregen_slm.coach import SlmCoach
    from babregen_slm.lmstudio import LmStudioClient
    from babregen_slm.ui import coach_pages, pi_pages

    exe = fake_pi.install(tmp_path / "bin", log=True)
    monkeypatch.setattr(pi, "find", lambda: str(exe))
    monkeypatch.setattr(
        coach_pages,
        "local_model",
        lambda p: ("fake-model", "http://127.0.0.1:1234", None),
    )
    made = project(tmp_path, second=False)
    with running(made.root) as server:
        web = login(server)
        app = server.app

        def stepped_back(stage: str) -> None:
            now = coach_pages.situation(app)
            assert now.blinded and now.blinded_by == ("coding",), stage
            assert "a coding is blinded" in now.step_back().lower(), stage
            assert "a coding is blinded" in pi_pages.why_not(app, now).lower(), stage
            reply = SlmCoach(LmStudioClient("http://127.0.0.1:1", mock=True), "m").ask(
                "what now?", now
            )
            assert reply.source == "fallback" and "a coding is blinded" in reply.content
            page = web.get("/coach").body
            assert 'action="/coach/propose"' not in page and "blinded" in page, stage
            if pi.sandbox() != "none":
                asked = web.post("/coach/propose", {"request": "add a file"})
                assert asked.status == 409 and "blinded" in asked.body, stage

        address = start_in_browser(web, made, RUNS[:1])
        stepped_back("started")  # the first page is not built yet
        ok(wait_job(web, press(web, address, "page")))
        stepped_back("own page")
        ok(
            wait_job(
                web,
                give(
                    web,
                    address,
                    export_coding(made.where, "own", tmp_path / "own.toml"),
                ),
            )
        )
        stepped_back("own answers taken in, not committed")
        ok(wait_job(web, press(web, address, "commit")))
        stepped_back("own answers committed, no final page")
        proposal(made, RUN_NAME)
        ok(wait_job(web, press(web, address, "page")))
        stepped_back("final page built")
        final = export_coding(made.where, "final", tmp_path / "final.toml")
        ok(wait_job(web, give(web, address, final)))
        # the final answers are taken in: the coding is no longer blinded
        now = coach_pages.situation(app)
        assert not now.blinded and pi_pages.why_not(app, now) == ""
        ok(wait_job(web, press(web, address, "commit")))
        now = coach_pages.situation(app)
        assert not now.blinded and pi_pages.why_not(app, now) == ""
        if pi.sandbox() != "none":
            assert 'action="/coach/propose"' in web.get("/coach").body
