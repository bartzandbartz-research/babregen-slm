# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The page "Study" (``GET /study``): one next action, the stages, the results."""

from __future__ import annotations

import dataclasses
import re

from babregen import studyplan
from conftest import git
from ui_client import Client, running
from ui_longhelp import fixture_report
from ui_study_help import PILOTS, STUDY, UNIT, run_toml, text_of

from babregen_slm.ui import guide, routes

PLAN = studyplan.StudyPlan(
    controls=(
        studyplan.Control("calc-positive", UNIT, "accepted"),
        studyplan.Control("calc-negative", UNIT, "rejected"),
    ),
    units=(UNIT,),
    seeds=(1, 2),
    mutate_timeout=10,
)


def named(sub, plan=PLAN) -> None:
    studyplan.write_ui(
        sub, studyplan.UiConfig(PILOTS, protocol="why-add", study="study", plan=plan)
    )


def candidates(sub) -> None:
    place = sub / STUDY / "controls" / "candidates"
    place.mkdir(parents=True)
    for name in ("calc-positive", "calc-negative"):
        (place / f"{name}.py").write_text("def add(a, b):\n    return a + b\n")


def page(sub, address: str = "/study"):
    with running(sub) as server:
        web = Client(server)
        web.login()
        return web.get(address)


def lead(body: str) -> str:
    """The block of the next action as text."""
    block = body.split('<div class="lead', 1)[1].split("</div>", 1)[0]
    return text_of("<" + block).strip()


def test_the_bar_links_the_page_of_the_study(sub):
    reply = page(sub, "/overview")
    assert '<a href="/study">Study</a>' in reply.body


def test_the_bar_starts_with_the_study_and_marks_the_page_that_is_open(sub):
    """Six links looked alike, the first was "Start", and nothing said which page was
    open (walk of the study of 2026-12-11)."""
    named(sub)
    bar = page(sub, "/study").body.split('<nav class="nav">')[1].split("</nav>")[0]
    assert bar.startswith('<a href="/study" aria-current="page">Study</a>')
    assert bar.count("aria-current") == 1
    other = page(sub, "/settings").body.split('<nav class="nav">')[1].split("</nav>")[0]
    assert '<a href="/settings" aria-current="page">Settings</a>' in other
    assert '<a href="/study">Study</a>' in other


def test_the_launch_lands_on_the_study_if_the_project_names_one(sub):
    with running(sub) as server:
        assert Client(server).login().headers["location"] == "/"
    named(sub)
    with running(sub) as server:
        assert Client(server).login().headers["location"] == "/study"


def test_the_stages_stand_above_the_action_as_a_line_of_steps(sub):
    """The stages stood in a table below the block, and nothing on the page of a job said
    how far the study was."""
    from study_walk import press_the_block, wait_job

    named(sub)
    candidates(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        first = web.get("/study").body
        done = wait_job(web, press_the_block(web, first))
        result = web.get(f"/jobs/{done.id}").body
    for body in (first, result):
        steps_ = body.split('<ol class="steps">')[1].split("</ol>")[0]
        assert body.index('<ol class="steps">') < body.index('<div class="lead')
        assert '<li class="here" aria-current="step">controls' in steps_
        assert steps_.count("<li") >= 6 and "runs" in steps_
    assert "1 of 2" in result.split('<ol class="steps">')[1].split("</ol>")[0]


def test_the_results_of_the_study_fold_away_below_the_action(sub):
    named(sub)
    candidates(sub)
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True, base=base)
    body = page(sub).body
    assert "<details><summary>The results of the study (1)</summary>" in body


def test_without_a_study_directory_the_page_says_where_to_name_one(sub):
    reply = page(sub)
    assert reply.status == 200
    assert routes.NO_STUDY in text_of(reply.body)
    assert 'class="lead' not in reply.body


def test_the_page_has_one_next_action_with_one_control(sub):
    named(sub)
    candidates(sub)
    reply = page(sub)
    assert reply.status == 200
    assert reply.body.count("Next:") == 1
    said = lead(reply.body)
    assert said.startswith("Next: score the control calc-positive (1 of 2)")
    assert guide.WHO["browser"] in said and "Expected: accepted" in said
    # a long step starts from the block with one press: the command line and one button
    block = reply.body.split('<div class="lead', 1)[1].split("</div>", 1)[0]
    assert block.count("<form") == 1 and block.count("<button") == 1
    assert '<form method="post" action="/step/score">' in block
    assert 'name="phase" value="start"' in block
    assert re.search(r'name="argv_sha256" value="[0-9a-f]{64}"', block)
    assert ">Score the control calc-positive (1 of 2)</button>" in block
    shown = block.split('<pre class="log">')[1].split("</pre>")[0]
    assert " score " in shown and "calc-positive.py" in shown
    assert 'class="go"' not in block
    go = re.search(r'<a href="(/step/score\?[^"]+)"([^>]*)>', block)
    assert go and "target=" not in go.group(2)  # the form opens in the same tab


def test_one_press_of_the_block_starts_the_step_and_its_result_leads_on(sub):
    """A step of the study cost four presses and four pages: the form, its preview, the
    start and the way back. The preview page showed "Back to the study" above "Start",
    which led in a loop (walk of the study of 2026-12-11)."""
    from study_walk import press_the_block, wait_job

    named(sub)
    candidates(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        done = wait_job(web, press_the_block(web, web.get("/study").body))
        result = web.get(f"/jobs/{done.id}").body
    assert done.kind == "score" and done.exit_class in ("ok", "result"), done.summary
    said = lead(result)
    assert said.startswith("Next: score the control calc-negative (2 of 2)")
    block = result.split('<div class="lead', 1)[1].split("</div>", 1)[0]
    assert ">Score the control calc-negative (2 of 2)</button>" in block
    assert result.index('<div class="lead') < result.index("<h2>Inputs</h2>")


def test_a_preview_has_one_control_and_no_way_back_above_it(sub):
    from ui_longhelp import job_id

    named(sub)
    candidates(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        fields = {
            "unit": UNIT,
            "candidate": f"{STUDY}/controls/candidates/calc-positive.py",
            "base": "HEAD",
            "phase": "preview",
        }
        body = web.get(f"/jobs/{job_id(web.post('/step/score', fields))}").body
    assert '<div class="lead' not in body and 'class="go"' not in body
    assert ">Start</button>" in body


def test_the_link_of_the_action_opens_the_form_with_its_values(sub):
    named(sub)
    candidates(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
        href = re.search(r'<a href="(/step/score\?[^"]+)"', body).group(1)
        form = web.get(href.replace("&amp;", "&"))
    assert form.status == 200
    chosen = re.findall(r'<option value="([^"]+)" selected', form.body)
    assert UNIT in chosen
    assert f"{STUDY}/controls/candidates/calc-positive.py" in chosen


def test_a_terminal_action_shows_its_command_and_no_button(sub):
    named(sub)
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    candidates(sub)
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True, base=base)
    run_toml(sub / STUDY / "controls" / "calc-negative", accepted=True, base=base)
    reply = page(sub)
    said = lead(reply.body)
    assert said.startswith("Stop: the control calc-negative is accepted")
    assert 'class="lead stop"' in reply.body and 'class="go"' not in reply.body
    assert "Next:" not in reply.body


def test_the_stages_show_what_the_study_holds_against_the_plan(sub):
    named(sub)
    candidates(sub)
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True, base=base)
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=2)
    body = page(sub).body
    table = body.split("<h2>The stages of the study</h2>", 1)[1].split("</table>")[0]
    assert "1 of 2" in text_of(table)
    assert table.count(">here<") == 1 and "<a " not in table
    assert "The results of the study (2)" in body


def test_a_study_without_a_plan_says_that_the_page_cannot_count(sub):
    named(sub, plan=None)
    body = text_of(page(sub).body)
    assert body.count(guide.NO_PLAN) >= 1
    assert "Next: score a control" in body


def test_the_overview_links_the_page_of_the_study(sub):
    named(sub)
    body = page(sub, "/overview").body
    assert '<a href="/study">The page Study</a>' in body


def test_the_result_of_a_step_of_the_study_leads_back_at_its_top(sub):
    """The link back stands above the inputs and the log, and names what is next now."""
    from ui_longhelp import finish, job_id

    named(sub)
    candidates(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        job = job_id(web.post("/step/check", {}))
        finish(web, job)
        body = web.get(f"/jobs/{job}").body
    top = body.split("<h2>Inputs</h2>", 1)[0]
    assert "Next: score the control calc-positive (1 of 2)" in lead(top)
    assert ">Score the control calc-positive (1 of 2)</button>" in top
    assert body.count('href="/study"') == 2  # the bar and the list "Next"


def test_a_step_outside_a_study_has_no_way_back_to_one(sub):
    from ui_longhelp import finish, job_id

    with running(sub) as server:
        web = Client(server)
        web.login()
        job = job_id(web.post("/step/check", {}))
        finish(web, job)
        body = web.get(f"/jobs/{job}").body
    assert "Back to the study" not in body


def test_the_candidates_with_a_source_are_shown_and_then_written(sub):
    plan = studyplan.StudyPlan(
        controls=(
            studyplan.Control("calc-positive", UNIT, "accepted", "module"),
            studyplan.Control("calc-negative", UNIT, "rejected", "docstring"),
        ),
        units=(UNIT,),
        seeds=(1, 2),
    )
    module = sub / "src" / "samplepkg" / "core" / "calc.py"
    module.write_text('"""Sums."""\n\n\ndef add(a, b):\n    return a + b\n')
    named(sub, plan)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "docs: say what the module is")
    place = sub / STUDY / "controls" / "candidates"
    with running(sub) as server:
        web = Client(server)
        web.login()
        block = lead(web.get("/study").body)
        assert "Next: make the 2 candidates of controls that are missing" in block
        assert "You act, in the browser." in block
        shown = web.get(guide.CANDIDATES_HREF)
        assert shown.status == 200 and not place.exists()
        text = text_of(shown.body)
        assert f"{STUDY}/controls/candidates/calc-negative.py" in text
        assert "Write the 2 files" in shown.body and "def add(a, b):" in text
        assert "This page shows each file before it is written." in text
        assert guide.KEPT_NOTE in text and "The next page" not in text
        assert ", 5 lines. Expected: accepted." in text
        assert ", 1 line. Expected: rejected." in text
        done = web.post(guide.CANDIDATES_HREF, {})
        assert done.status == 303 and done.headers["location"] == "/study"
        assert (place / "calc-positive.py").read_bytes() == module.read_bytes()
        assert (place / "calc-negative.py").read_text() == '"""Sums."""\n'
        after = lead(web.get("/study").body)
        assert "Next: score the control calc-positive (1 of 2)" in after
        assert "No candidate" in web.get(guide.CANDIDATES_HREF).body
        assert web.post(guide.CANDIDATES_HREF, {}).status == 404


def test_the_page_of_the_candidates_needs_a_plan(sub):
    named(sub, None)
    reply = page(sub, guide.CANDIDATES_HREF)
    assert reply.status == 400 and "has no plan" in reply.body


def test_the_setup_files_of_the_plan_are_asked_for_with_their_commands(sub):
    named(sub, dataclasses.replace(PLAN, setup=studyplan.SETUP_FILES))
    body = page(sub).body
    block = lead(body)
    assert "Next: write the 2 files of the setup" in block
    assert "You act, in the browser." in block
    assert f"mkdir -p {STUDY}/setup" in block and "uv run pytest -q" in block
    block_html = body.split('<div class="lead', 1)[1].split("</div>")[0]
    assert (
        '<a class="go" href="/study/setup">write the files of the setup</a>'
        in block_html
    )


def test_the_job_of_a_run_is_named_with_its_place_in_the_plan(sub):
    """The bar and the page of the job said "Regenerate with a local model" for every one
    of 41 runs."""
    from ui_longhelp import context, values

    from babregen_slm.ui import routes, steps

    step = steps.STEPS["local"]
    ctx = context(sub, study=STUDY, plan=PLAN)
    assert (
        routes.job_title(step, ctx, values(step, unit=UNIT, seed="2"))
        == f"Run 2 of 2: {UNIT}, seed 2"
    )
    assert routes.job_title(step, ctx, values(step, unit=UNIT, canary=True)) == "Canary"
    assert routes.job_title(step, context(sub), values(step, unit=UNIT)) == step.title


def test_a_button_replaces_the_home_directory_in_the_logs_that_the_page_names(
    sub, monkeypatch
):
    """Two lines with grep, xargs and sed were typed in a terminal."""
    named(sub)
    monkeypatch.setattr(guide, "home_directory", lambda: "/Users/somebody")
    run = sub / STUDY / "core.calc-seed1-try1"
    run.mkdir(parents=True)
    log = run / "unit_tests.txt"
    log.write_text("rootdir: /Users/somebody/study\n")
    with running(sub) as server:
        web = Client(server)
        web.login()
        page = web.get("/study/home").body
        assert f"{STUDY}/core.calc-seed1-try1/unit_tests.txt" in page
        assert ">Replace the home directory in this 1 file</button>" in page
        digest = re.search(r'name="files_sha256" value="([0-9a-f]{64})"', page)[1]
        # another file appeared since the page was shown: nothing is changed
        late = run / "evaluations.txt"
        late.write_text("/Users/somebody/x\n")
        refused = web.post("/study/home", {"files_sha256": digest})
        assert refused.status == 409 and log.read_text().startswith(
            "rootdir: /Users/somebody"
        )
        late.unlink()
        done = web.post("/study/home", {"files_sha256": digest})
        assert done.status == 303
        assert log.read_text() == "rootdir: /Users/USER/study\n"
        # a file that a hash binds is never rewritten
        bound = run / "run.toml"
        bound.write_text('note = "/Users/somebody"\n')
        page = web.get("/study/home").body
        assert "<button" not in page.split("<main>")[1].split("</main>")[0]
        assert web.post("/study/home", {"files_sha256": digest}).status == 409
        assert "/Users/somebody" in bound.read_text()


# -- the chain of runs (owner decision of 2026-12-11: allowed, off by default)


def a_job(kind="local", exit_class="ok"):
    from babregen_slm.ui.jobs import Job

    return Job("x", kind, "t", {}, "now", ended="then", exit_class=exit_class)


def test_the_chain_is_off_by_default_and_starts_the_next_run_only_after_a_completed_one(
    sub, monkeypatch
):
    """41 runs were 41 presses with a wait of minutes between them."""
    named(sub)
    started = []
    monkeypatch.setattr(routes, "start_next", lambda app: started.append(1) or a_job())
    with running(sub) as server:
        app = server.app
        assert app.chain is False
        routes.chain_after(app, a_job())
        assert started == []  # off: nothing follows a run by itself
        app.chain = True
        routes.chain_after(app, a_job("mutate"))  # no run of the study: the chain waits
        assert started == [] and app.chain
        routes.chain_after(app, a_job(exit_class="result"))  # completed, rejected
        assert started == [1] and app.chain
        # a run that did not complete ends the chain, and nothing is tried again
        routes.chain_after(app, a_job(exit_class="failed"))
        assert started == [1] and not app.chain
        assert "did not complete" in app.chain_note
        # what cannot start ends the chain with its reason
        app.chain = True
        monkeypatch.setattr(
            routes, "start_next", lambda app: "The next action is no run."
        )
        routes.chain_after(app, a_job())
        assert not app.chain and "The next action is no run." in app.chain_note


def test_the_runner_tells_when_a_long_job_has_ended(sub):
    import sys
    import time

    from babregen_slm.ui.jobs import Outcome

    with running(sub) as server:
        seen = []
        server.app.store.runner.after = seen.append
        job = server.app.store.runner.start(
            "local",
            "t",
            {},
            [sys.executable, "-c", "pass"],
            sub,
            lambda code: Outcome(),
        )
        for _ in range(200):
            if seen:
                break
            time.sleep(0.02)
        assert [j.id for j in seen] == [job.id] and seen[0].ended


def test_the_page_offers_the_chain_only_before_a_run_and_one_press_turns_it_off(
    sub, monkeypatch
):
    named(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        assert "/study/chain" not in web.get("/study").body  # a candidate is next
        run_action = guide.Action(
            "runs",
            "start run 3 of 41: u, seed 3",
            "browser",
            "",
            "start",
            "/step/local?unit=u&seed=3",
        )
        monkeypatch.setattr(routes, "_guide", lambda app, spec, ui: (run_action, (), 0))
        page = web.get("/study").body
        assert ">Run the remaining runs one after the other</button>" in page
        # the button is in sight: a folded line below the block was not found by the
        # person who pressed four runs one by one (study of 2026-12-12)
        chain = page.split("<h2>All remaining runs with one press</h2>")[1]
        assert "<details" not in chain.split("</form>")[0]
        assert "never starts a second try" in page
        monkeypatch.setattr(
            routes, "start_next", lambda app: "The model server is not ready."
        )
        refused = web.post("/study/chain", {"chain": "on"})
        assert refused.status == 409 and not server.app.chain
        assert "The model server is not ready." in refused.body
        server.app.chain = True
        page = web.get("/study").body
        assert ">Stop the chain after the run that runs now</button>" in page
        assert web.post("/study/chain", {"chain": "off"}).status == 303
        assert not server.app.chain


# -- the files of the setup are written by buttons


def test_the_files_of_the_setup_are_written_by_buttons_and_never_replaced(
    sub, tmp_path, monkeypatch
):
    """The pytest log and the hash of the model file were typed lines with a variable
    MODEL_FILE that the person had to set (study walk of 2026-12-11)."""
    import hashlib
    import sys

    from babregen_slm.ui import config

    named(sub, dataclasses.replace(PLAN, setup=studyplan.SETUP_FILES))
    model = tmp_path / "m" / "q.gguf"
    model.parent.mkdir()
    model.write_bytes(b"weights")
    digest = hashlib.sha256(b"weights").hexdigest()
    monkeypatch.setattr(routes, "model_files", lambda: (model,))
    monkeypatch.setattr(
        routes,
        "setup_test_command",
        lambda: [sys.executable, "-c", "print('2 passed')"],
    )
    place = sub / STUDY / "setup"
    with running(sub) as server:
        web = Client(server)
        web.login()
        assert 'href="/study/setup"' in web.get("/study").body
        shown = web.get("/study/setup").body
        assert ">Run the tests and write pytest.log</button>" in shown
        assert ">Hash the model file and write model-sha256.txt</button>" in shown
        assert "mkdir -p" in shown  # the lines for a terminal stay as the other way
        # a path that the page did not list is not read
        assert (
            web.post(
                "/study/setup", {"name": "model-sha256.txt", "file": "/etc/passwd"}
            ).status
            == 400
        )
        # the hash must be the hash of the settings
        refused = web.get(
            web.post(
                "/study/setup", {"name": "model-sha256.txt", "file": str(model)}
            ).headers["location"]
        ).body
        assert (
            "differs from the setting" in refused
            and not (place / "model-sha256.txt").exists()
        )
        # a plan that names the hash is compared first: in a study the files of the
        # setup come before the settings
        generator = studyplan.Generator("q", "0" * 64, 32768, "qwen4", "off")
        with_hash = dataclasses.replace(
            PLAN, setup=studyplan.SETUP_FILES, generator=generator
        )
        named(sub, with_hash)
        refused = web.get(
            web.post(
                "/study/setup", {"name": "model-sha256.txt", "file": str(model)}
            ).headers["location"]
        ).body
        assert "differs from the hash that the plan of the study names" in refused
        assert not (place / "model-sha256.txt").exists()
        named(sub, dataclasses.replace(PLAN, setup=studyplan.SETUP_FILES))
        state = server.app.project.state_dir
        machine = config.load_machine(state)
        local = dataclasses.replace(machine.local, model_sha256=digest)
        config.write_machine(state, dataclasses.replace(machine, local=local))
        web.post("/study/setup", {"name": "model-sha256.txt", "file": str(model)})
        assert (place / "model-sha256.txt").read_text() == f"{digest}  q.gguf\n"
        web.post("/study/setup", {"name": "pytest.log"})
        assert (place / "pytest.log").read_text() == "2 passed\n"
        # a file that is there is never written again
        (place / "pytest.log").write_text("kept\n")
        assert web.post("/study/setup", {"name": "pytest.log"}).status == 409
        assert (place / "pytest.log").read_text() == "kept\n"
        assert web.post("/study/setup", {"name": "notes.txt"}).status == 409


def test_the_list_of_what_the_interface_did_is_called_history(sub):
    """ "Jobs" is a word of the code: the page lists what was done, with its result."""
    body = page(sub, "/jobs").body
    assert '<a href="/jobs" aria-current="page">History</a>' in body
    assert "<h1>History</h1>" in body and ">Jobs<" not in body


def test_the_line_of_steps_begins_with_the_setup_and_ends_with_the_report():
    """The line began at the controls and ended at the coding, so the files of the
    setup and the report, which the block asks for, had no place in it."""
    from babregen_slm.ui import status

    stages = (status.Stage("controls", "0 of 2", next=True), status.Stage("runs", ""))

    def line(state, reported=False):
        action = guide.Action(state, "t", "browser")
        return routes.steps_html(stages, action, reported)

    assert line("setup").startswith(
        '<ol class="steps"><li class="here" aria-current="step">setup</li><li>controls'
    )
    assert line("setup").count('class="here"') == 1
    going = line("controls")
    assert going.startswith('<ol class="steps"><li class="done">setup &#10003;</li>')
    assert '<li class="here" aria-current="step">controls 0 of 2</li>' in going
    assert going.endswith("<li>report</li></ol>")
    ended = (status.Stage("controls", "2 of 2"), status.Stage("runs", ""))
    last = routes.steps_html(ended, guide.Action("done", "t", "browser"), False)
    assert last.endswith('<li class="here" aria-current="step">report</li></ol>')
    written = routes.steps_html(ended, guide.Action("done", "t", "browser"), True)
    assert written.endswith('<li class="done">report &#10003;</li></ol>')
    assert 'class="here"' not in written


def test_the_result_of_the_settings_holds_the_next_action_of_the_study(sub):
    """After "Use these values" the page said "settings saved" and named no way on: the
    person had to know that the study goes on with the canary (study of 2026-12-12)."""
    named(sub)
    candidates(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        saved = web.post("/settings", {"model": "m"})
        body = web.get(saved.headers["location"]).body
    main = body.split("</main>")[0]
    assert '<ol class="steps">' in main and '<div class="lead' in main
    assert "Next: score the control calc-positive (1 of 2)" in text_of(main)
    # one link back to the study, the one that names the next action
    assert main.split("<h2>Next</h2>")[1].count('href="/study"') == 1
    assert "Back to the study. Next: score the control" in text_of(main)


def test_a_started_chain_leads_to_the_page_study_and_the_pages_reload_while_it_is_on(
    sub, monkeypatch
):
    """The press led to the page of the first run of the chain. That page stood still
    when its run had ended, while the next runs ran, and nothing said to open the page
    Study (study of 2026-12-12)."""
    from babregen_slm.ui.jobs import Outcome

    named(sub)
    monkeypatch.setattr(routes, "start_next", lambda app: a_job())
    with running(sub) as server:
        web = Client(server)
        web.login()
        started = web.post("/study/chain", {"chain": "on"})
        assert started.status == 303 and started.headers["location"] == "/study"
        study = web.get("/study")
        assert '<body data-refresh="5">' in study.body  # also between two runs
        assert "This page reloads itself and counts the runs" in study.body
        done = server.app.store.finish(
            server.app.store.create("local", "Run 6 of 41", {}),
            Outcome("ok", "a"),
        )
        ended = web.get(f"/jobs/{done.id}").body
        assert '<body data-refresh="5">' in ended
        assert (
            '<a class="go" href="/study">Watch the runs on the page Study</a>' in ended
        )
        server.app.chain = False
        assert '<body data-refresh="0">' in web.get(f"/jobs/{done.id}").body


# -- the report button and the note of the chain (study of 2026-12-12)


def _done_action():
    return guide.Action(
        "done",
        "every stage of the study is done",
        "browser",
        "Write the report.",
        "write the report",
        "/step/report",
        lead="Done",
    )


def test_the_button_of_the_last_action_says_what_it_does(sub, monkeypatch):
    """The button read "Every stage of the study is done", the title of the block."""
    named(sub)
    (sub / STUDY).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(routes, "_guide", lambda app, spec, ui: (_done_action(), (), 0))
    body = page(sub).body
    assert ">Write the report</button>" in body
    assert ">Every stage of the study is done</button>" not in body
    assert "Done: every stage of the study is done" in body  # the sentence stays


def _ended(server, text, at, failed=False):
    server.app.chain = False
    server.app.chain_note = text
    server.app.chain_at = at
    server.app.chain_failed = failed


def test_the_note_of_a_finished_chain_is_no_error_and_goes_when_the_study_moves_on(
    sub, monkeypatch
):
    """A red note stayed on every page until the server restarted."""
    named(sub)
    monkeypatch.setattr(routes, "_guide", lambda app, spec, ui: (_done_action(), (), 0))
    with running(sub) as server:
        web = Client(server)
        web.login()
        now = "done"
        note = "The chain of runs ended after Run 2 of 2. Next: score again."
        _ended(server, note, now)
        shown = web.get("/study").body
        assert note in shown and f'<p class="error">{note}' not in shown
        _ended(server, note, "rescore")  # the study is past the note
        assert note not in web.get("/study").body
        _ended(server, "The chain of runs ended: Run 2 did not complete.", "x", True)
        assert (
            '<p class="error">The chain of runs ended: Run 2' in web.get("/study").body
        )


def test_a_chain_that_ends_on_no_run_records_the_state_it_stopped_at(sub, monkeypatch):
    named(sub)
    with running(sub) as server:
        app = server.app
        app.chain = True
        monkeypatch.setattr(
            routes, "_guide", lambda app, spec, ui: (_done_action(), (), 0)
        )
        routes.chain_after(app, a_job())
        assert not app.chain and not app.chain_failed and app.chain_at == "done"
        assert "chain of runs ended" in app.chain_note
        app.chain = True
        monkeypatch.setattr(routes, "start_next", lambda app: "Missing: x")
        routes.chain_after(app, a_job())
        assert app.chain_failed
