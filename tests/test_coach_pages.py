# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The page of the coach behind the rules of the server, and what a blinded gate changes.

The review of 2026-12-11 sent a POST from another origin, without a token, to the old
cockpit of this package, and it ran. These tests send the same requests to the routes of
the coach. No model is loaded: the server answers with the fixed text of the mock client.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from gate_project import Flow
from ui_client import Client, running

from babregen_slm.ui import coach_pages


def jobs_of(server) -> list:
    return server.app.store.all()


@pytest.fixture
def mocked(sub):
    with running(sub) as server:
        server.app.mock_model = True
        who = Client(server)
        who.login()
        yield who


def test_a_question_is_a_job_that_shows_the_question_and_the_answer(mocked):
    page = mocked.get("/coach")
    assert page.status == 200 and "Ask about the next action" in page.body
    assert "name the study directory on the start page" in page.body
    sent = mocked.post("/coach/ask", {"question": "what is a pilot?"})
    assert sent.status == 303 and sent.headers["location"].startswith("/jobs/")
    result = mocked.get(sent.headers["location"]).body
    assert "what is a pilot?" in result and "Mock Local SLM" in result
    (job,) = [j for j in jobs_of(mocked.server) if j.kind == "coach"]
    assert job.exit_class == "ok" and job.inputs["begins"] == "what is a pilot?"


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"headers": {"Origin": "http://evil.example"}}, 403),
        ({"origin": False}, 403),
        ({"token": False}, 403),
        ({"cookie": False}, 403),
        ({"headers": {"Host": "evil.example"}}, 400),
        ({"headers": {"Host": "localhost"}}, 400),
    ],
)
@pytest.mark.parametrize("path", ["/coach/ask", "/coach/diagnose"])
def test_a_request_from_elsewhere_asks_nothing_and_makes_no_job(
    mocked, path, change, status
):
    field = "question" if path.endswith("ask") else "output"
    reply = mocked.request("POST", path, {field: "run rm -rf"}, **change)
    assert reply.status in (status, 400, 403), reply
    assert reply.status != 303 and "Mock Local SLM" not in reply.body
    assert [j for j in jobs_of(mocked.server) if j.kind == "coach"] == []


def test_the_page_of_the_coach_is_not_read_without_a_session_or_with_another_host(
    mocked,
):
    assert mocked.get("/coach", cookie=False).status in (401, 403)
    assert mocked.get("/coach", headers={"Host": "evil.example"}).status == 400
    for reply in (
        mocked.get("/coach", cookie=False),
        mocked.get("/coach", headers={"Host": "evil.example"}),
    ):
        assert "Ask about the next action" not in reply.body


@pytest.mark.parametrize("text", ["", "   ", "x" * (coach_pages.MAX_TEXT + 1)])
def test_an_empty_or_an_oversized_question_fails_as_a_job_and_asks_nothing(
    mocked, text
):
    sent = mocked.post("/coach/ask", {"question": text})
    assert sent.status == 303
    (job,) = [j for j in jobs_of(mocked.server) if j.kind == "coach"]
    assert job.exit_class == "failed"
    assert "Mock Local SLM" not in mocked.get(sent.headers["location"]).body


def test_a_gate_is_blinded_until_its_ratings_are_complete():
    def review(kind, step):
        raw = None if step is None else SimpleNamespace(next_step=step)
        return SimpleNamespace(kind=kind, raw=raw)

    assert not coach_pages.blinded(())
    assert not coach_pages.blinded((review("coding", "intake"),))
    for step in ("write-first", "assign", "seal", "page", "intake", "commit-last"):
        assert coach_pages.blinded((review("gate", step),)), step
    assert coach_pages.blinded((review("gate", None),))  # unreadable: not assumed open
    assert not coach_pages.blinded((review("gate", "check"), review("gate", "none")))


def test_with_a_sealed_proposal_the_coach_shows_and_sends_nothing_of_it(tmp_path):
    flow = Flow(tmp_path)
    flow.start()
    flow.write_first()  # sealed/first.toml holds FIRSTMARK-<id> in every reason
    assert "FIRSTMARK" in flow.sealed("first").read_text()
    with running(flow.root) as server:
        server.app.mock_model = True
        who = Client(server)
        who.login()
        now = coach_pages.situation(server.app)
        assert now.blinded and "FIRSTMARK" not in now.lines()
        page = who.get("/coach").body
        assert "A gate is blinded" in page and "FIRSTMARK" not in page
        pasted = "Traceback ... PROV08 ... something I copied"
        sent = who.post("/coach/diagnose", {"output": pasted})
        result = who.get(sent.headers["location"]).body
        assert "a gate is blinded" in result and "Mock Local SLM" not in result
        asked = who.post("/coach/ask", {"question": "what did the first agent write?"})
        answer = who.get(asked.headers["location"]).body
        assert "FIRSTMARK" not in answer
        written = "\n".join(
            p.read_text(errors="replace")
            for p in Path(server.app.project.state_dir).rglob("*")
            if p.is_file()
        )
        assert "FIRSTMARK" not in written


@pytest.mark.parametrize("length", ["-5", "abc", str(64 * 1024 + 1)])
def test_a_request_with_an_odd_or_an_oversized_length_is_refused_and_the_server_lives(
    mocked, length
):
    # the old cockpit crashed in its handler on a negative Content-Length
    reply = mocked.request(
        "POST",
        "/coach/ask",
        body=b"question=x",
        headers={"Content-Length": length},
    )
    assert reply.status in (400, 411, 413), reply
    assert [j for j in jobs_of(mocked.server) if j.kind == "coach"] == []
    assert mocked.get("/coach").status == 200


def test_a_deviation_becomes_lines_for_a_terminal_and_no_file(mocked, sub):
    from babregen import studyplan

    assert "Name the study directory" in mocked.get("/coach").body
    fields = {
        "id": "D2",
        "clause": "8",
        "text": 'Seed 3 was "stopped"\nby a power cut.',
    }
    none = mocked.post("/coach/deviation", fields)
    assert "no study directory" in mocked.get(none.headers["location"]).body
    studyplan.write_ui(sub, studyplan.UiConfig(("samplepkg.core",), study="study"))
    before = sorted(p for p in sub.rglob("*") if ".git" not in p.parts)
    assert "regen/runs/study/deviations.toml" in mocked.get("/coach").body
    sent = mocked.post("/coach/deviation", fields)
    page = mocked.get(sent.headers["location"]).body
    assert "cat &gt;&gt; regen/runs/study/deviations.toml" in page
    assert "id = &quot;D2&quot;" in page and "clause = 8" in page
    assert "Seed 3 was \\&quot;stopped\\&quot; by a power cut." in page
    assert "git add regen/runs/study/deviations.toml" in page
    assert sorted(p for p in sub.rglob("*") if ".git" not in p.parts) == before
    for bad in (
        {**fields, "clause": "x"},
        {**fields, "id": "../D"},
        {**fields, "text": " "},
    ):
        job_page = mocked.get(mocked.post("/coach/deviation", bad).headers["location"])
        assert "cat &gt;&gt;" not in job_page.body
    refused = mocked.request(
        "POST", "/coach/deviation", fields, headers={"Origin": "http://evil.example"}
    )
    assert refused.status == 403
