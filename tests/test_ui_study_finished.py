# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A finished study, a file that git ignores and a job that ran no program.

The faults come from the real study of 2026-12-14. The branch had no upstream, the coding was
not needed, the report was committed at HEAD and the tree was clean. The page Study still
offered the press of the part Report, and the person pressed it twice.
"""

from __future__ import annotations

import re
import time
from types import SimpleNamespace

import pytest
from conftest import git
from test_ui_study_stage_links import machine_part
from ui_client import Client, running
from ui_study_help import STUDY, text_of

from babregen_slm.ui.jobs import Outcome

pytestmark = pytest.mark.regen

REPORT = f"{STUDY}/REPORT.md"


def finished(sub) -> str:
    """The study of `sub` after its report is written and committed at HEAD; the commit."""
    machine_part(sub, survivors=0)
    (sub / STUDY / "figures").mkdir()
    (sub / STUDY / "REPORT.md").write_text("# report\n")
    (sub / STUDY / "REPORT.html").write_text("<p>report</p>\n")
    (sub / STUDY / "figures" / "runs.svg").write_text("<svg></svg>\n")
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "docs(study): write the report of the study")
    return git(sub, "rev-parse", "--short", "HEAD")


def filled(body: str) -> list[str]:
    """The controls that look like the one button of a page: a link of the class go and
    a button inside a block of the class lead."""
    found = re.findall(r'<a class="go" href="([^"]+)"', body)
    for block in body.split('<div class="lead')[1:]:
        found += re.findall(r"<button[^>]*>(.*?)</button>", block.split("</div>")[0])
    return found


def main(body: str) -> str:
    return text_of(body.split("<main>")[1])


@pytest.mark.parametrize("address", ["/study", "/"])
def test_a_finished_study_says_done_and_offers_no_press(sub, address):
    made = finished(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get(address).body
    shown = main(body)
    assert "Done: the study is finished" in shown
    assert "Next: Report" not in shown
    assert filled(body) == []
    assert 'action="/study/part"' not in body
    assert REPORT in shown and made in shown
    assert "Report &#10003;" in body or address == "/"


def test_the_finished_study_links_the_report_and_the_figures(sub):
    finished(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    lead = body.split('<div class="lead done', 1)[1].split("</div>", 1)[0]
    assert "REPORT.md" in lead and "REPORT.html" in lead and "figures" in lead
    assert 'href="/study/report.html" target="_blank"' in lead
    assert '/REPORT.md">' in lead and '/figures">' in lead  # links of the editor


def test_without_an_upstream_the_finished_study_says_quietly_that_it_is_not_published(
    sub,
):
    finished(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    lead = body.split('<div class="lead done', 1)[1].split("</div>", 1)[0]
    assert "not published" in text_of(lead)
    assert "<button" not in lead and 'class="go"' not in body


def test_a_second_press_of_the_report_on_a_finished_study_is_refused(sub):
    finished(sub)
    before = (sub / STUDY / "REPORT.md").read_bytes()
    with running(sub) as server:
        web = Client(server)
        web.login()
        reply = web.post("/study/part", {"part": "6", "seen": "0" * 16})
        assert reply.status == 409
        assert "The study is finished" in text_of(reply.body)
        assert "Nothing was written" in text_of(reply.body)
        assert server.app.store.all() == []
    assert (sub / STUDY / "REPORT.md").read_bytes() == before
    assert git(sub, "status", "--porcelain") == ""


def test_a_file_that_git_ignores_is_shown_as_ignored_and_not_as_untracked(sub):
    (sub / ".gitignore").write_text("*.keep\n")
    git(sub, "add", ".gitignore")
    git(sub, "commit", "-q", "-m", "ignore")
    with running(sub) as server:
        web = Client(server)
        web.login()
        (sub / "a.keep").write_text("x\n")
        (sub / "b.txt").write_text("x\n")

        def work() -> Outcome:
            return Outcome("ok", "written", files=("a.keep", "b.txt"))

        job = server.app.store.run("setup", "write files", {}, work, writes=True)
        body = web.get(f"/jobs/{job.id}").body
    table = body.split("<h2>Files written</h2>")[1].split("</table>")[0]
    rows = {
        text_of(a).strip(): b
        for a, b in re.findall(
            r"<tr><td>(.*?)</td><td>(.*?)</td></tr>", table, re.DOTALL
        )
    }
    assert 'class="badge ">ignored</span>' in rows["a.keep"]
    assert "not meant for a commit" in text_of(rows["a.keep"])
    assert 'class="badge result">untracked</span>' in rows["b.txt"]


def test_a_job_that_started_no_program_shows_no_empty_command(sub):
    """Point 5 of the study of 2026-12-14: a job of the interface itself has ``argv = []``.
    Its page shows no empty command block, so nothing is changed there."""
    with running(sub) as server:
        web = Client(server)
        web.login()
        job = server.app.store.run("pi", "ask", {}, lambda: Outcome("ok", "done"))
        body = web.get(f"/jobs/{job.id}").body
    assert job.argv == ()
    assert "<h2>Command</h2>" not in body and "<pre" not in body.split("<main>")[1]


def test_a_finished_study_says_how_to_end_and_one_button_stops_the_interface(
    sub, monkeypatch
):
    from babregen_slm.ui import routes

    finished(sub)
    sent = []
    monkeypatch.setattr(routes.os, "kill", lambda pid, number: sent.append(number))
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
        assert "To finish" in body and "Ctrl-C in the terminal" in body
        assert 'action="/stop"' in body and "Stop the interface</button>" in body
        token = re.search(r'name="token" value="([^"]+)"', body)
        assert token
        # a step that runs is not cut off by the button
        server.app.chain = object()
        busy = web.post("/stop", {"token": token[1]})
        server.app.chain = None
        assert "A step runs" in busy.body and not sent
        assert '<nav class="nav">' in busy.body  # the server still answers
        reply = web.post("/stop", {"token": token[1]})
        assert reply.status == 200 and routes.STOPPED in text_of(reply.body)
        # the model outlives the interface, and the page says how to free its memory
        named = re.search(r"<code>lms unload [^<]+</code>", body)
        assert (named[0] in reply.body) if named else ("lms unload" not in reply.body)
        # nothing answers after this page: no coach, no link of the bar, no counter
        assert '<aside id="coach"' not in reply.body and "<nav" not in reply.body
        assert "<form" not in reply.body and "not committed" not in reply.body
        for _ in range(100):
            if sent:
                break
            time.sleep(0.05)
    assert sent == [routes.signal.SIGTERM]


def test_the_page_of_a_job_holds_one_line_about_the_study_and_no_block_of_it(sub):
    """The page of a job carried the whole block of the study, with the table of the part
    Change and the stop button, between its facts and its inputs (study of 2026-12-22).
    """
    from babregen_slm.ui import routes

    finished(sub)
    part = routes.parts.PARTS[routes.parts.REPRODUCE]
    with running(sub) as server:
        web = Client(server)
        web.login()
        job = server.app.store.run(
            "home", "Replace", {"part": 4, "step": "home"}, lambda: Outcome("ok", "ok")
        )
        ended = web.get(f"/jobs/{job.id}").body
        # a part runs: the line says so, and the page loads itself again to stay true
        server.app.chain = SimpleNamespace(
            part=routes.parts.CHANGE, title="Change 3-shared: regenerate x"
        )
        during = web.get(f"/jobs/{job.id}").body
        server.app.chain = None
    place = f"step {part.keys.index('home') + 1} of {len(part.keys)}"
    line = f"Part 4 of 9: Reproduce, {place}: {part.title_of('home')}."
    assert f"{line} The study now: Done: the study is finished." in main(ended)
    said = "The study now: Running: Change, Change 3-shared: regenerate x."
    assert f"{line} {said}" in main(during)
    assert '<body data-refresh="5">' in during and '<body data-refresh="0">' in ended
    for body in (ended, during):
        inside = body.split("<main>")[1].split("</main>")[0]
        # the link back is the one highlighted control of the page
        assert inside.count('<a class="go" href="/study">Back to the study</a>') == 1
        assert filled(body) == ["/study"]
        # the controls and the tables of the study are on the page Study alone
        assert 'class="lead' not in inside and 'class="steps parts"' not in inside
        assert 'action="/stop"' not in inside and 'action="/study/chain"' not in inside
        assert 'action="/study/part"' not in inside
        assert routes.CHANGE_PURPOSE not in inside and "To finish" not in inside


def test_a_job_of_a_change_names_the_change_and_counts_inside_it(tmp_path):
    """ "Part 8 of 9, step 3 of 9" stood for the second change and for the third (study of
    2026-12-22): the count ran over all the steps of the part and did not move. The part
    Change is the seventh part since the report follows the changes."""
    from babregen import studyplan

    from babregen_slm.ui import routes

    parts = routes.parts
    place = routes._place
    keys = parts.PARTS[parts.CALIBRATE].keys
    assert place(parts.CALIBRATE, keys[2]) == f", step 3 of {len(keys)}"
    alone = next(i for i, part in enumerate(parts.PARTS) if len(part.keys) == 1)
    assert place(alone, parts.PARTS[alone].keys[0]) == ""
    assert place(parts.CALIBRATE, "no-such-step") == ""
    # the six steps of a change are counted inside the change
    assert parts.PARTS[parts.CHANGE].keys == [
        "apply", "stale", "runs", "home", "commit", "push",
    ]  # fmt: skip
    assert place(parts.CHANGE, "apply", "1 of 3") == ", change 1 of 3, step 1 of 6"
    assert place(parts.CHANGE, "runs", "2 of 3") == ", change 2 of 3, step 3 of 6"
    assert place(parts.CHANGE, "runs", "3 of 3") == ", change 3 of 3, step 3 of 6"
    assert place(parts.CHANGE, "push", "3 of 3") == ", change 3 of 3, step 6 of 6"
    assert place(parts.CHANGE, "report") == ""  # the report is no step of the part
    assert place(parts.REPORT, "report") == ", step 1 of 3"
    # the page of a job of a change
    plan = SimpleNamespace(
        changes=tuple(studyplan.Change(n, ()) for n in ("1-outside", "2-unit", "3"))
    )
    st = SimpleNamespace(ui=SimpleNamespace(plan=plan))
    job = SimpleNamespace(
        inputs={"part": parts.CHANGE + 1, "step": "runs", "change": "2-unit"}
    )
    assert routes._in_part_html(job, st) == (  # type: ignore[arg-type]
        "Part 7 of 9: Change, change 2-unit (2 of 3), step 3 of 6: "
        "regenerate every unit that it names."
    )


def test_the_running_part_change_counts_changes_and_nothing_else(tmp_path):
    """Three counts stood on the page, "change 2 of 4", "step 3 of 6" and "1 of 5
    finished", and the bar mixed changes and rebuilds (study of 2026-12-23)."""
    from babregen import studyplan

    from babregen_slm.ui import routes

    parts = routes.parts
    plan = SimpleNamespace(
        changes=tuple(studyplan.Change(n, ()) for n in ("1-outside", "2-unit", "3"))
    )
    ongoing = SimpleNamespace(
        part=parts.CHANGE,
        key="runs",
        title="Change 2-unit: regenerate pkg.calc",
        last="",
    )
    app = SimpleNamespace(
        store=SimpleNamespace(current=lambda: None),
        chain=ongoing,
        project=SimpleNamespace(root=tmp_path),
    )
    st = SimpleNamespace(
        part=parts.CHANGE,
        change=SimpleNamespace(name="2-unit", position=2, total=3),
        ui=SimpleNamespace(study_dir="study", plan=plan),
    )
    request = SimpleNamespace(app=app, token="t")

    def shown() -> tuple[str, str]:
        html = routes.lead_html(request, st)  # type: ignore[arg-type]
        return html, text_of(html)

    html, lead = shown()
    assert "Part 7 of 9, change 2 of 3: regenerating pkg.calc." in lead
    assert 'aria-label="1 of 3 finished"' in html
    assert html.count('<span class="seg now"') == 2  # the running change and the legend
    assert "step 3" not in lead and "finished change" not in lead
    assert "Finished, the newest first" not in lead
    # without a state of the changes the first change is the open one
    ongoing.key, ongoing.title = "apply", "Make the change 1-outside from its patch"
    st.change = None
    html, lead = shown()
    assert "change 1 of 3: applying its patch." in lead and "1-outside" in html
    # the part ends with the push of the last change, and the report is no step of it
    ongoing.key, ongoing.title = "push", "Push to origin/main"
    st.change = SimpleNamespace(name="3", position=3, total=3)
    html, lead = shown()
    assert "Part 7 of 9, change 3 of 3: pushing the last commit." in lead
    assert 'aria-label="2 of 3 finished"' in html
    assert "report" not in routes.CHANGE_DOES and "report" not in routes.CHANGE_KINDS


def test_the_report_is_linked_from_the_page_study_and_from_its_jobs(sub):
    """After the part Report the page Study went on to the part Change and showed no way
    to the report (study of 2026-12-22)."""
    finished(sub)
    link = '<a href="/study/report.html" target="_blank" rel="noopener">Open the report'
    with running(sub) as server:
        web = Client(server)
        web.login()
        store = server.app.store
        wrote = store.run("report", "Write the report", {}, lambda: Outcome("ok", "ok"))
        other = store.run("home", "Replace", {}, lambda: Outcome("ok", "ok"))
        assert link in web.get(f"/jobs/{wrote.id}").body
        assert link not in web.get(f"/jobs/{other.id}").body
        # a study that is not finished and holds the committed page of the report
        (sub / STUDY / "REPORT.md").unlink()
        git(sub, "add", "-A")
        git(sub, "commit", "-q", "-m", "the report is to be written again")
        body = web.get("/study").body
        assert "Next: Report" in body and "the study is finished" not in body
        assert body.count(link) == 1
        assert body.index('class="steps parts"') < body.index(link)
        assert body.index(link) < body.index('<div class="lead"')
        assert web.get("/study/report.html").status == 200
        # a page that is changed since its commit is not served, so it is not linked
        (sub / STUDY / "REPORT.html").write_text("<p>changed</p>\n")
        assert link not in web.get("/study").body
        assert link not in web.get(f"/jobs/{wrote.id}").body
        assert web.get("/study/report.html").status == 409


def test_a_stop_at_an_action_of_the_person_names_the_action_as_it_is_now():
    """ "Gate stopped at: rate the survivors (stage 1)" stood on the page while the gate
    was at a later stage (study of 2026-12-22)."""
    from babregen_slm.ui import chain, routes

    parts = routes.parts
    now = SimpleNamespace(state="gate-rate", title="rate the survivors (stage 2)")
    st = SimpleNamespace(part=parts.GATE, action=now)
    old = "Gate stopped at: rate the survivors (stage 1)."
    app = SimpleNamespace(ended=chain.Ended(parts.GATE, old, False, "gate-rate", "x."))
    said = text_of(routes._ended_html(app, st))  # type: ignore[arg-type]
    assert "Gate stopped at: rate the survivors (stage 2)." in said
    assert "(stage 1)" not in said
    # the sentence of the chain itself is the same one
    assert routes.stopped_at(st) == "Gate stopped at: rate the survivors (stage 2)."  # type: ignore[arg-type]
    # any other stop keeps its own words
    for sentence, failed in (
        ("Gate stopped before the commit: no.", True),
        ("Gate stopped, as you asked.", False),
    ):
        app.ended = chain.Ended(parts.GATE, sentence, failed, "gate-rate", "x.")
        assert sentence in text_of(routes._ended_html(app, st))  # type: ignore[arg-type]


def test_a_mutation_analysis_counts_its_mutants_against_those_of_the_module(sub):
    """ "13 mutants done" said no total (study of 2026-12-22)."""
    from babregen.mutation import generate_mutants

    from babregen_slm.ui import routes

    source = (sub / "src/samplepkg/core/calc.py").read_text()
    planned = len(generate_mutants(source))
    assert planned > 1

    def job(**inputs):
        return SimpleNamespace(inputs=inputs)

    count = routes._mutants_planned
    assert count(sub, job(unit="core.calc")) == planned  # type: ignore[arg-type]
    assert count(sub, job(unit="core.calc", max="1")) == 1  # type: ignore[arg-type]
    # what cannot be known is not said: the page then counts without a total
    assert count(sub, job(unit="no.such")) is None  # type: ignore[arg-type]
    assert count(sub, job()) is None  # type: ignore[arg-type]


def test_the_page_stopped_names_the_command_that_unloads_the_model_of_the_plan(sub):
    """The model stays loaded in the model server after the interface stops, and the page
    "Stopped" said nothing about it (study of 2026-12-22)."""
    from babregen import studyplan

    from babregen_slm.ui import routes

    app = SimpleNamespace(project=SimpleNamespace(root=sub))
    # a project whose plan names no model gets no sentence
    assert routes._unload_html(app) == ""  # type: ignore[arg-type]
    generator = studyplan.Generator("plan-model", "ab" * 32, 8192, "qwen4", "off")
    plan = studyplan.StudyPlan(
        units=("samplepkg.core.calc",), seeds=(1,), generator=generator
    )
    studyplan.write_ui(sub, studyplan.UiConfig(study="study", plan=plan))
    said = routes._unload_html(app)  # type: ignore[arg-type]
    assert "<code>lms unload plan-model</code>" in said and "stays loaded" in said


def test_the_page_of_a_finished_study_keeps_the_table_of_the_changes(sub):
    """The page "Done" did not show what the part Change had found (study of
    2026-12-23)."""
    from test_regen_eval_ui_changes import (
        OUTSIDE,
        commit_all,
        edit,
        reported,
        stale_json,
    )

    reported(sub, OUTSIDE)
    edit(sub)
    stale_json(sub, "1-outside")
    commit_all(sub, "study: change 1-outside")
    (sub / STUDY / "REPORT.md").write_text("# report\n\nwith the change\n")
    commit_all(sub, "docs(study): write the report of the study")
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    assert "Done: the study is finished" in text_of(body)
    fold = body.split("<summary>The changes: what was expected", 1)[1]
    fold = fold.split("</details>")[0]
    assert "1-outside" in fold and "none (as expected)" in fold


def test_the_details_offer_one_step_only_where_it_has_a_control_of_its_own(sub):
    """Before the part Change the details showed the heading "Run only this step" and no
    button under it (study of 2026-12-23): only the press of the part takes that step.
    """
    from test_regen_eval_ui_changes import (
        OUTSIDE,
        commit_all,
        edit,
        reported,
        stale_json,
    )

    def details() -> str:
        with running(sub) as server:
            web = Client(server)
            web.login()
            body = web.get("/study").body
        return body.split("<details><summary>Details</summary>")[1]

    reported(sub, OUTSIDE)
    edit(sub)
    assert "Run only this step" not in details()  # babregen stale has no form
    stale_json(sub, "1-outside")
    commit_all(sub, "study: change 1-outside")
    # a report that is older than the changes is written again, with its own form
    assert 'action="/step/report"' in details().split("Run only this step")[1]
