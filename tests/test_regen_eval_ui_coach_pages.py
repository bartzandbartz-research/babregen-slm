# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The page of the coach behind the rules of the server, and what a blinded gate changes.

The review of 2026-12-11 sent a POST from another origin, without a token, to the old
cockpit of this package, and it ran. These tests send the same requests to the routes of
the coach. No model is loaded: the server answers with the fixed text of the mock client.
"""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from babregen.review import vocab
from conftest import git
from gate_project import Flow
from ui_client import Client, running

from babregen_slm.ui import coach_pages

pytestmark = pytest.mark.regen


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
    assert "name the study directory on the setup page" in page.body
    sent = mocked.post("/coach/ask", {"question": "what is a unit?"})
    assert sent.status == 303 and sent.headers["location"].startswith("/jobs/")
    result = mocked.get(sent.headers["location"]).body
    assert "what is a unit?" in result and "Mock Local SLM" in result
    (job,) = [j for j in jobs_of(mocked.server) if j.kind == "coach"]
    assert job.exit_class == "ok" and job.inputs["begins"] == "what is a unit?"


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


def review(kind, step, stage=""):
    raw = None if step is None else SimpleNamespace(next_step=step, stage=stage)
    return SimpleNamespace(kind=kind, raw=raw, stage=stage or "unreadable")


def test_a_gate_is_blinded_until_its_rating_is_taken_in():
    """The steps of `babregen.review.vocab.GATE_STEPS`: the gate is open once the rating is
    taken in (``commit``) or committed (``none``). A sealed gate whose ``gate.toml`` changed
    has the step ``check`` and stays blinded; a gate of another version cannot be rated
    here and blinds nothing."""
    assert not coach_pages.blinded(())
    for step in ("prepare", "intake", "check"):
        assert coach_pages.blinded((review("gate", step, "sealed"),)), step
    assert coach_pages.blinded((review("gate", None),))  # unreadable: not assumed open
    assert not coach_pages.blinded(
        (review("gate", "commit", "rated"), review("gate", "none", "complete"))
    )
    assert not coach_pages.blinded((review("gate", "check", "other-version"),))


@pytest.mark.parametrize("where", ["regen/runs/study/gate", "regen/runs/gate/2026"])
def test_a_finished_gate_of_an_earlier_babregen_blinds_nothing(sub, where):
    """A project that holds a gate of three stages, as babregen 0.36.0 left it: the files
    are on disk and the status is the real one. The coach is not blinded, and the page
    Study, the setup page and the page of the directory say the sentence of babregen once
    and go on."""
    from babregen import load_spec
    from babregen.review import _engine
    from test_ui_study_stage_links import machine_part

    from babregen_slm.ui import status

    machine_part(sub)
    old = sub / where
    old.mkdir(parents=True)
    (old / "gate.toml").write_text(
        'format = 1\nvocabulary = "gate/1"\nbabregen_version = "0.36.0"\n\n'
        '[[report]]\nunit = "samplepkg.core.calc"\n'
    )
    for name in ("rating-blind", "rating-second", "rating-third"):
        (old / f"{name}.toml").write_text('format = 1\nrater = "Rater"\n')
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "the gate of an earlier babregen")
    (review,) = status.review_dirs(load_spec(sub))
    assert review.stage == status.NOT_READ and review.raw is None
    assert coach_pages.blinded_by((review,)) == ()
    in_study = where.startswith("regen/runs/study/")
    with running(sub) as server:
        who = Client(server)
        who.login()
        for route in ("/study", "/", f"/review/{review.id}/", "/coach"):
            reply = who.get(route)
            assert reply.status == 200, route
            assert "is blinded" not in reply.body, route
            said = reply.body.count(_engine.old_gate(old))
            silent = route == "/coach" or (route == "/study" and not in_study)
            assert said == (0 if silent else 1), route
        study = who.get("/study").body
        assert "The gate is at the stage" not in study
        # the gate of the study is not read, so the study goes on; another directory is
        # no gate of the study, which is prepared as without it
        assert ("prepare the gate</h2>" in study) != in_study
        assert who.get("/step/gate-prepare").status == (409 if in_study else 200)
        page = who.get(f"/review/{review.id}/").body
        assert "below sealed/" not in page and "Run the check" in page


def test_a_coding_is_blinded_until_its_answers_are_taken_in():
    """The steps of `babregen.review.vocab.CODING_STEPS`, which are those of the gate: the
    coding is open only once the answers are taken in (``commit``) or committed
    (``none``)."""
    assert vocab.CODING_STEPS == vocab.GATE_STEPS
    for step in ("prepare", "intake", "check"):
        assert coach_pages.blinded((review("coding", step),)), step
    assert coach_pages.blinded((review("coding", None),))  # unreadable
    for step in ("commit", "none"):
        assert not coach_pages.blinded((review("coding", step),)), step
    both = (review("gate", "prepare"), review("coding", "intake"))
    assert coach_pages.blinded_by(both) == ("gate", "coding")
    assert coach_pages.blinded_by((review("coding", "intake"),)) == ("coding",)
    assert coach_pages.blinded_by((review("gate", "none"),)) == ()


def test_with_a_sealed_proposal_the_coach_shows_and_sends_nothing_of_it(tmp_path):
    flow = Flow(tmp_path)
    flow.prepare()  # sealed/proposals.toml holds HONESTMARK-<id> in every reason
    assert "HONESTMARK" in flow.sealed("proposals").read_text()
    with running(flow.root) as server:
        server.app.mock_model = True
        who = Client(server)
        who.login()
        now = coach_pages.situation(server.app)
        assert now.blinded and "HONESTMARK" not in now.lines()
        page = who.get("/coach").body
        assert "A gate is blinded" in page and "HONESTMARK" not in page
        pasted = "Traceback ... PROV08 ... something I copied"
        sent = who.post("/coach/diagnose", {"output": pasted})
        result = who.get(sent.headers["location"]).body
        assert "a gate is blinded" in result and "Mock Local SLM" not in result
        asked = who.post("/coach/ask", {"question": "what did the first agent write?"})
        answer = who.get(asked.headers["location"]).body
        assert "HONESTMARK" not in answer
        written = "\n".join(
            p.read_text(errors="replace")
            for p in Path(server.app.project.state_dir).rglob("*")
            if p.is_file()
        )
        assert "HONESTMARK" not in written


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


def test_a_deviation_is_appended_by_babregen_with_the_words_of_the_person(mocked, sub):
    """The form made lines with cat and a here-document for a terminal, and the person
    counted the ids (study of 2026-12-11)."""
    import tomllib

    from babregen import studyplan

    assert "Name the study directory" in mocked.get("/coach").body
    fields = {"clause": "8", "text": 'Seed 3 was "stopped"\nby a power cut.'}
    none = mocked.post("/coach/deviation", fields)
    assert "no study directory" in mocked.get(none.headers["location"]).body
    studyplan.write_ui(sub, studyplan.UiConfig(study="study"))
    (sub / "regen/runs/study").mkdir(parents=True)
    form = mocked.get("/coach").body
    assert ">Append the deviation to regen/runs/study/deviations.toml</button>" in form
    assert 'name="id"' not in form  # babregen counts the ids
    sent = mocked.post("/coach/deviation", fields)
    page = mocked.get(sent.headers["location"]).body
    page = re.sub(r'<a href="vscode://[^>]*>(.*?)</a>', r"\1", page)
    assert "The deviation D1 was appended to regen/runs/study/deviations.toml" in page
    assert "id = &quot;D1&quot;" in page and "clause = 8" in page
    # nothing else of the study waits for a commit: the entry is committed by itself
    assert "It was committed by itself: study: a deviation" in page
    last = git(sub, "show", "--name-only", "--format=%s", "HEAD").split()
    assert last[:3] == ["study:", "a", "deviation"] and len(last) == 4
    assert last[3].endswith("regen/runs/study/deviations.toml")
    held = tomllib.loads((sub / "regen/runs/study/deviations.toml").read_text())
    assert held["deviation"] == [
        {"id": "D1", "clause": 8, "text": 'Seed 3 was "stopped" by a power cut.'}
    ]
    # a result of the study waits for its commit: the entry goes into that commit
    (sub / "regen/runs/study/pytest.log").write_text("1 passed\n")
    head = git(sub, "rev-parse", "HEAD")
    sent = mocked.post("/coach/deviation", {"clause": "13", "text": "second"})
    assert "Nothing was committed" in mocked.get(sent.headers["location"]).body
    assert git(sub, "rev-parse", "HEAD") == head
    held = tomllib.loads((sub / "regen/runs/study/deviations.toml").read_text())
    assert [b["id"] for b in held["deviation"]] == ["D1", "D2"]
    for bad in ({**fields, "clause": "x"}, {**fields, "text": " "}):
        job_page = mocked.get(mocked.post("/coach/deviation", bad).headers["location"])
        assert "was appended" not in job_page.body
    assert (
        len(
            tomllib.loads((sub / "regen/runs/study/deviations.toml").read_text())[
                "deviation"
            ]
        )
        == 2
    )
    refused = mocked.request(
        "POST", "/coach/deviation", fields, headers={"Origin": "http://evil.example"}
    )
    assert refused.status == 403


def test_the_form_of_a_deviation_lists_the_clauses_of_the_protocol_record(mocked, sub):
    """The field of the clause was a small number field that looked like an empty list
    (study of 2026-12-22)."""
    from babregen import studyplan

    (sub / "regen/runs/study").mkdir(parents=True)
    studyplan.write_ui(sub, studyplan.UiConfig(study="study"))
    # the protocol record of the sample project does not exist: a field for the number
    form = mocked.get("/coach").body.split("Write down a deviation</h2>", 1)[1]
    assert '<input type="number" name="clause"' in form
    assert 'placeholder="number"' in form and "<select" not in form
    record = sub / "regen/decisions/why-add.toml"
    record.write_text(
        record.read_text().replace(
            'decision = "provide add"',
            'decision = "A study. (1) Freeze: the tag. (2) Gate: blind, see (1)."',
        )
    )
    studyplan.write_ui(sub, studyplan.UiConfig(protocol="why-add", study="study"))
    form = mocked.get("/coach").body.split("Write down a deviation</h2>", 1)[1]
    field = form.split('<select name="clause" required>', 1)[1].split("</select>")[0]
    options = re.findall(r'<option value="([^"]*)"( selected)?>([^<]*)</option>', field)
    # the first entry says what to choose, and no clause is chosen for the person
    assert options == [
        ("", "", coach_pages.CHOOSE_CLAUSE),
        ("1", "", "(1) Freeze"),
        ("2", "", "(2) Gate"),
    ]
    assert 'type="number"' not in form


# -- the panel of the coach on every page


def panel_of(body: str) -> str:
    return body.split('<aside id="coach"', 1)[1].split("</aside>", 1)[0]


def answered(who, page: str, tries: int = 100) -> str:
    """Load `page` until the panel holds an answer, as the reload of the page does."""
    import time

    for _ in range(tries):
        panel = panel_of(who.get(page).body)
        if "The coach is answering" not in panel:
            return panel
        time.sleep(0.05)
    raise AssertionError("the coach did not answer")


@pytest.mark.parametrize("page", ["/", "/study", "/jobs"])
def test_the_coach_is_a_panel_on_every_page_and_no_entry_of_the_bar(mocked, page):
    """The coach was a page of its own: to ask about a step, a person left the step
    (study of 2026-12-11)."""
    body = mocked.get(page).body
    panel = panel_of(body)
    assert "explains and decides nothing" in panel
    assert ">Explain this step</button>" in panel and ">Ask</button>" in panel
    assert f'name="page" value="{page}"' in panel
    bar = body.split('<nav class="nav">')[1].split("</nav>")[0]
    assert "/coach" not in bar


def test_explain_this_step_answers_in_the_panel_of_the_same_page(mocked):
    sent = mocked.post("/coach/explain", {"page": "/"})
    assert sent.status == 303 and sent.headers["location"] == "/#coach"
    panel = answered(mocked, "/")
    assert "Mock Local SLM" in panel and "Answered by the model" in panel
    (job,) = [j for j in jobs_of(mocked.server) if j.kind == "coach"]
    assert job.exit_class == "ok"


def test_an_answer_of_the_panel_is_shown_only_at_the_action_that_it_was_asked_at(
    mocked, sub
):
    """The panel explained the first change while the third ran and after the study was
    finished (study of 2026-12-22)."""
    from babregen import studyplan

    mocked.post("/coach/explain", {"page": "/"})
    assert "Mock Local SLM" in answered(mocked, "/")
    (job,) = [j for j in jobs_of(mocked.server) if j.kind == "coach"]
    asked_at = "Next: name the study directory on the setup page"
    assert job.inputs["at"] == asked_at
    # the study moves on: the next action is another one
    (sub / "regen/runs/study").mkdir(parents=True)
    studyplan.write_ui(sub, studyplan.UiConfig(study="study"))
    for page in ("/", "/study", "/jobs"):
        panel = panel_of(mocked.get(page).body)
        assert "Mock Local SLM" not in panel and coach_pages.EXPLAIN not in panel, page
        assert f"asked at an earlier action of the study ({asked_at})" in panel
        assert f'<a href="/jobs/{job.id}">The page of this answer</a>' in panel
    # the page of the answer still holds it
    assert "Mock Local SLM" in mocked.get(f"/jobs/{job.id}").body
    # a new question at the action of now is answered in the panel again
    mocked.post("/coach/explain", {"page": "/study"})
    assert "Mock Local SLM" in answered(mocked, "/study")


def test_explain_this_step_searches_with_the_words_of_the_next_action(
    mocked, monkeypatch
):
    """Asked at the report, the coach said that its excerpts were about the coach: the
    fixed question found the pages that quote it (study of 2026-12-22)."""
    from babregen_slm.coach import Situation, compose

    asked = []

    class Recorder:
        def ask(self, question, situation, *, of_step=False):
            asked.append((question, of_step))
            return SimpleNamespace(content="said", model="m", source="model")

    monkeypatch.setattr(coach_pages, "coach_of", lambda project, mock=False: Recorder())
    mocked.post("/coach/explain", {"page": "/"})
    answered(mocked, "/")
    mocked.post("/coach/ask", {"question": "what is a unit?", "page": "/"})
    answered(mocked, "/")
    assert asked == [(coach_pages.EXPLAIN, True), ("what is a unit?", False)]
    # the excerpts of the fixed question are those of the step, at the report and at a change
    report = Situation(
        title="write the report", command="babregen report regen/runs/study --html"
    )
    change = Situation(title="make the change 1-outside from its patch (1 of 3)")
    for now, word in ((report, "report"), (change, "change")):
        _, by_question = compose(coach_pages.EXPLAIN, now)
        _, by_step = compose(coach_pages.EXPLAIN, now, of_step=True)
        # the fixed question alone finds the pages that quote it
        assert any("docs/coach.qmd" in chunk.label for chunk in by_question[:2])
        assert word in by_step[0].label.lower(), by_step[0].label
        assert not any("docs/coach.qmd" in chunk.label for chunk in by_step)


def test_a_question_of_the_panel_does_not_hold_the_page_or_the_project(
    mocked, monkeypatch
):
    """A question held the request and the lock of the project until the model had
    answered, up to two minutes, and a second press of any button was refused."""
    import threading
    import time

    go = threading.Event()

    class Slow:
        def ask(self, question, situation):
            go.wait(10)
            return SimpleNamespace(content="late", model="m", source="model")

    monkeypatch.setattr(coach_pages, "coach_of", lambda project, mock=False: Slow())
    began = time.monotonic()
    sent = mocked.post("/coach/ask", {"question": "why?", "page": "/jobs"})
    assert sent.status == 303 and sent.headers["location"] == "/jobs#coach"
    assert time.monotonic() - began < 2
    waiting = mocked.get("/jobs").body
    assert "The coach is answering" in panel_of(waiting)
    assert '<body data-refresh="3">' in waiting
    # the project is free: another action runs while the coach answers
    saved = mocked.post("/project", {"protocol": "regen-protocol"})
    assert saved.status == 303 and saved.headers["location"].startswith("/jobs/")
    # a second question waits for the first
    again = mocked.post("/coach/ask", {"question": "and now?", "page": "/jobs"})
    assert again.status == 409
    go.set()
    assert "late" in answered(mocked, "/jobs")


def test_while_the_coach_answers_a_page_with_fields_says_how_to_see_the_answer(
    mocked, monkeypatch
):
    """On the setup page the panel said "The page loads again until the answer is here"
    and nothing loaded: a page with fields never reloads itself. "load it yourself" was
    no link, and the answer of six seconds was seen after a reload by hand only (study of
    2026-12-23)."""
    import threading

    go = threading.Event()

    class Slow:
        def ask(self, question, situation):
            go.wait(10)
            return SimpleNamespace(content="late", model="m", source="model")

    monkeypatch.setattr(coach_pages, "coach_of", lambda project, mock=False: Slow())
    mocked.post("/coach/ask", {"question": "why?", "page": "/"})
    # the setup page holds fields: it does not reload, and the panel does not say so
    body = mocked.get("/").body
    panel = panel_of(body)
    assert '<body data-refresh="0">' in body
    assert "The coach is answering" in panel
    assert "does not load itself again" in panel
    assert '<a href="/">load this page again</a>' in panel
    assert "loads again until" not in panel and "loads itself again" not in panel
    assert "<textarea" not in panel  # a second question would be refused
    # a page without fields reloads, says so, and its link loads the page too
    body = mocked.get("/jobs").body
    panel = panel_of(body)
    assert '<body data-refresh="3">' in body
    assert "The page loads again until the answer is here" in panel
    assert '<a href="/jobs">load it yourself</a>' in panel
    assert "This page loads itself again, so it holds no field" in panel
    # no link leads to the fragment alone: a browser scrolls there and loads nothing
    assert "#coach" not in panel
    go.set()
    panel = answered(mocked, "/")
    assert "late" in panel and "<textarea" in panel


def test_the_page_of_the_coach_shows_the_last_answer_of_the_panel(mocked, sub):
    """Without an answer in the panel, the person followed "Ask on the page of the
    coach" and found no answer there either (study of 2026-12-23)."""
    from babregen import studyplan

    assert "The last answer of the panel" not in mocked.get("/coach").body
    mocked.post("/coach/explain", {"page": "/"})
    answered(mocked, "/")
    (job,) = [j for j in jobs_of(mocked.server) if j.kind == "coach"]
    last = mocked.get("/coach").body.split("<h2>The last answer of the panel</h2>")[1]
    last = last.split("<h2>")[0]
    assert coach_pages.EXPLAIN in last and "Mock Local SLM" in last
    assert "Answered by the model" in last and job.ended in last
    assert f'<a href="/jobs/{job.id}">The page of this answer</a>' in last
    # the study moves on: the rule of the panel holds on this page too
    (sub / "regen/runs/study").mkdir(parents=True)
    studyplan.write_ui(sub, studyplan.UiConfig(study="study"))
    last = mocked.get("/coach").body.split("<h2>The last answer of the panel</h2>")[1]
    last = last.split("<h2>")[0]
    assert "asked at an earlier action of the study" in last
    assert "Mock Local SLM" not in last
    assert f'<a href="/jobs/{job.id}">The page of this answer</a>' in last


@pytest.mark.parametrize(
    "page", ["//evil.example/", "http://evil.example/", "study", ""]
)
def test_the_panel_leads_back_to_a_page_of_the_interface_only(mocked, page):
    sent = mocked.post("/coach/ask", {"question": "why?", "page": page})
    assert sent.status == 400
    assert [j for j in jobs_of(mocked.server) if j.kind == "coach"] == []


def test_a_failed_job_offers_its_explanation_and_passes_the_words_of_its_page(
    mocked, monkeypatch
):
    failed = mocked.post("/coach/ask", {"question": ""})  # the form of the page: a job
    address = failed.headers["location"]
    panel = panel_of(mocked.get(address).body)
    assert ">Explain this failure</button>" in panel
    told = []

    class Seen:
        def diagnose(self, output, situation):
            told.append(output)
            return SimpleNamespace(content="because", model="m", source="model")

    monkeypatch.setattr(coach_pages, "coach_of", lambda project, mock=False: Seen())
    sent = mocked.post("/coach/explain", {"page": address, "failure": "on"})
    assert sent.status == 303
    assert "because" in answered(mocked, address)
    assert told and "the field question is empty" in told[0]


def test_while_a_step_runs_the_panel_takes_no_question(mocked):
    mocked.server.app.store.runner._running = SimpleNamespace(job=None)
    try:
        panel = panel_of(mocked.get("/jobs").body)
    finally:
        mocked.server.app.store.runner._running = None
    assert "A step runs: the model is not asked" in panel
    assert ">Ask</button>" not in panel and ">Explain this step</button>" in panel


def test_while_a_gate_is_blinded_the_panel_takes_no_question(mocked, monkeypatch):
    from babregen_slm.coach import Situation

    monkeypatch.setattr(
        coach_pages,
        "situation",
        lambda app, request=None: Situation(title="rate", blinded=True),
    )
    panel = panel_of(mocked.get("/jobs").body)
    assert "A gate is blinded: the model is not asked" in panel
    assert "<textarea" not in panel and ">Explain this step</button>" in panel
    sent = mocked.post("/coach/explain", {"page": "/jobs"})
    assert sent.status == 303
    assert "The model was not asked: a gate is blinded" in answered(mocked, "/jobs")


# --- the excerpts of the documentation (COA-5) ------------------------------------------


def test_the_page_of_the_coach_shows_what_the_model_is_told_with_its_excerpts(mocked):
    from html import escape

    from babregen_slm.coach import SYSTEM_PROMPT, compose

    body = mocked.get("/coach").body
    # a file of the project that an excerpt names is a link to the editor; here it is text
    body = re.sub(r'<a href="vscode://[^>]*>(.*?)</a>', r"\1", body)
    assert "What the model is told" in body
    assert escape(SYSTEM_PROMPT) in body  # the rules, as the model gets them
    now = coach_pages.situation(mocked.server.app)
    prompt, excerpts = compose(coach_pages.EXPLAIN, now, of_step=True)
    assert excerpts
    assert escape(prompt) in body  # the whole prompt, excerpts included
    assert "[Excerpt 1] " in body and "Sources of the excerpts" in body
    for chunk in excerpts:
        assert f"<li>{escape(chunk.label)}</li>" in body


def test_an_answer_lists_its_sources_and_the_excerpts_that_the_model_was_given(mocked):
    sent = mocked.post("/coach/ask", {"question": "what does gate prepare do"})
    result = mocked.get(sent.headers["location"]).body
    assert "From:" in result and "babregen gate prepare --help" in result
    assert "Excerpts of the documentation that the model was given" in result
    assert "Mock Local SLM" in result
    # the panel of a page: the answer carries its sources too
    mocked.post("/coach/ask", {"question": "what does gate prepare do", "page": "/"})
    panel = answered(mocked, "/")
    assert "From:" in panel and "babregen gate prepare --help" in panel
    assert "[Excerpt 1]" in panel  # the mock shows what it was given


def test_the_text_of_the_model_is_shown_escaped_and_never_becomes_a_control(
    mocked, monkeypatch
):
    from babregen_slm.coach import SlmCoach
    from babregen_slm.lmstudio import ChatReply

    class Evil:
        def chat(self, model, system, user, **_):
            return ChatReply("<script>alert(1)</script><button>go</button>", model, "m")

    monkeypatch.setattr(
        coach_pages, "coach_of", lambda project, mock=False: SlmCoach(Evil(), "m")
    )
    mocked.post("/coach/ask", {"question": "what does gate prepare do", "page": "/"})
    panel = answered(mocked, "/")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in panel
    assert "<script>" not in panel and "<button>go" not in panel


def test_while_a_step_runs_or_a_gate_is_blinded_no_excerpt_is_searched(
    mocked, monkeypatch
):
    from babregen_slm import coach
    from babregen_slm.coach import Situation

    def forbidden(*args, **kwargs):
        raise AssertionError("the corpus was searched")

    monkeypatch.setattr(coach, "search", forbidden)
    # a step runs
    mocked.server.app.store.runner._running = SimpleNamespace(job=None)
    try:
        assert "What the model is told" not in mocked.get("/coach").body
        mocked.post("/coach/ask", {"question": "what is a gate?", "page": "/jobs"})
        assert "The model was not asked: a step runs" in answered(mocked, "/jobs")
    finally:
        mocked.server.app.store.runner._running = None
    # a gate is blinded
    monkeypatch.setattr(
        coach_pages,
        "situation",
        lambda app, request=None: Situation(title="rate", blinded=True),
    )
    assert "What the model is told" not in mocked.get("/coach").body
    sent = mocked.post("/coach/diagnose", {"output": "PROV08"})
    assert "a gate is blinded" in mocked.get(sent.headers["location"]).body
    asked = mocked.post("/coach/ask", {"question": "what is a gate?"})
    body = mocked.get(asked.headers["location"]).body
    assert "a gate is blinded" in body and "Excerpts of the documentation" not in body


def test_the_coach_is_told_whether_the_study_is_finished_and_has_an_upstream(
    sub, tmp_path
):
    """On the page "Done: the study is finished" the coach said that it did not know
    whether steps remain, and that the study "commits and pushes" on a branch without an
    upstream (study of 2026-12-23)."""
    from test_ui_study_finished import REPORT, finished

    from babregen_slm.coach import Situation
    from babregen_slm.ui.project import Project

    finished(sub)
    told = coach_pages.situation_of(Project.open(sub), busy=False).lines()
    assert "The study is finished: no step of it remains." in told
    assert "The branch has no upstream: nothing is pushed." in told
    remote = tmp_path / "remote.git"
    git(sub, "init", "-q", "--bare", str(remote))
    git(sub, "remote", "add", "origin", str(remote))
    git(sub, "push", "-q", "-u", "origin", "HEAD")
    (sub / REPORT).unlink()
    told = coach_pages.situation_of(Project.open(sub), busy=False).lines()
    assert "The study is not finished: steps of it remain." in told
    assert "Upstream of the branch: origin/" in told
    # without a study neither is said
    plain = Situation(title="name the study directory").lines()
    assert "finished" not in plain and "upstream" not in plain
