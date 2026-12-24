# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Durable evaluations of the unit babregen_slm.ui.steps, long steps (regen/units/ui.steps.toml).

``mutate``, ``score`` and ``run`` as subprocess jobs: the form, the command line that is
shown before the click, the results read from the files, the names of the results, the
and the commands themselves run to the end. A project that lies
in a subdirectory of its repository is used throughout.
"""

from __future__ import annotations

import dataclasses
import re
import shlex
import shutil
import sys
import time
import tomllib
from html import unescape

import pytest
from babregen import studyplan
from conftest import GOOD_CALC, git
from fake_server import FakeServer, fenced
from machine_file import write_machine
from ui_client import Client, running
from ui_longhelp import (
    MODULE,
    UNIT,
    context,
    finish,
    fixture_report,
    job_id,
    run_toml,
    values,
)

from babregen_slm.ui import config, results, status, steps
from babregen_slm.ui.project import Project

pytestmark = pytest.mark.regen

GENERATOR = studyplan.Generator("m", "cd" * 32, 4096, "chatml", "off")
"""The generator of the plan of these tests; a run takes everything from it."""
WITH_GENERATOR = studyplan.StudyPlan(generator=GENERATOR)


# -- the forms


def test_the_forms_offer_listed_values_and_bounded_numbers(browser):
    page = browser.get("/step/mutate").body
    assert (
        'name="unit"' in page and 'type="number" name="max" min="1" max="1000"' in page
    )
    assert 'type="number" name="timeout" min="1" max="3600"' in page
    score = browser.get("/step/score").body
    assert 'value="src/samplepkg/core/calc.py"' in score and 'value="HEAD"' in score
    assert "regen/units/core.calc.toml" not in score  # only tracked Python files
    for fields in (
        {"unit": "nope"},
        {"unit": UNIT, "max": "0"},
        {"unit": UNIT, "max": "1001"},
        {"unit": UNIT, "max": "5; rm -rf"},
        {"unit": UNIT, "timeout": "-1"},
        {"unit": UNIT, "timeout": "99999"},
    ):
        assert (
            browser.post("/step/mutate", {**fields, "phase": "preview"}).status == 400
        ), fields
    assert browser.post("/step/mutate", {"unit": UNIT}).status == 400  # no phase


def test_a_candidate_must_be_one_of_the_tracked_files_and_a_base_one_of_the_list(
    browser, sub
):
    (sub / "untracked.py").write_text("x = 1\n")
    base = {"unit": UNIT, "base": "HEAD", "phase": "preview"}
    for candidate in (
        "untracked.py",
        "../outside.py",
        "/etc/passwd",
        "regen/ui.toml",
        "--help",
    ):
        assert (
            browser.post("/step/score", {**base, "candidate": candidate}).status == 400
        ), candidate
    for odd in ("main", "--all", "HEAD~1", "0" * 40):
        assert (
            browser.post(
                "/step/score", {**base, "candidate": MODULE, "base": odd}
            ).status
            == 400
        ), odd
    assert browser.post("/step/score", {**base, "candidate": MODULE}).status == 303


def test_a_tracked_file_with_a_leading_dash_is_not_taken_for_an_option(sub):
    (sub / "-odd.py").write_text("x = 1\n")
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "odd")
    plan = steps.STEPS["score"].plan(
        context(sub),
        values(steps.STEPS["score"], unit=UNIT, candidate="-odd.py", base="HEAD"),
    )
    assert "./-odd.py" in plan.argv and "-odd.py" not in plan.argv


def test_the_preview_shows_the_command_line_and_starts_nothing(browser, sub):
    reply = browser.post(
        "/step/mutate", {"unit": UNIT, "max": "3", "timeout": "5", "phase": "preview"}
    )
    page = browser.get(reply.headers["location"]).body
    assert "Command line" in page and "<pre" in page
    shown = page.split('<pre class="log">')[1].split("</pre>")[0]
    assert shown.startswith(sys.executable) and "-m babregen --root" in shown
    assert (
        f" mutate {UNIT} --out regen/runs/mutate/" in shown
        and "--max 3 --timeout 5" in shown
    )
    assert "without a shell" in page and 'action="/step/mutate"' in page
    assert 'name="phase" value="start"' in page
    assert (
        not list((sub / "regen" / "runs").glob("mutate/*"))
        and browser.server.app.store.runner.running() is None
    )
    record = (
        Project.open(sub).state_dir / "jobs" / job_id(reply) / "job.toml"
    ).read_text()
    assert "pid = 0" in record


# -- the names of the results and the tables


def test_a_repeated_run_gets_the_suffix_and_never_overwrites(sub):
    step = steps.STEPS["mutate"]
    one = step.plan(context(sub), values(step, unit=UNIT))
    commit12 = git(sub, "rev-parse", "HEAD")[:12]
    assert re.fullmatch(
        rf"regen/runs/mutate/\d{{4}}-\d\d-\d\d-core\.calc-{commit12}\.toml", one.out
    )
    (sub / one.out).parent.mkdir(parents=True)
    (sub / one.out).write_text("taken\n")
    two = step.plan(context(sub), values(step, unit=UNIT))
    assert two.out == one.out.replace(".toml", "-r2.toml")
    (sub / two.out).write_text("taken\n")
    assert step.plan(context(sub), values(step, unit=UNIT)).out.endswith("-r3.toml")
    score = steps.STEPS["score"]
    a = score.plan(
        context(sub), values(score, unit=UNIT, candidate=MODULE, base="HEAD")
    )
    assert re.fullmatch(r"regen/runs/\d{4}-\d\d-\d\d-core\.calc-score-calc", a.out)
    (sub / a.out).mkdir(parents=True)
    b = score.plan(
        context(sub), values(score, unit=UNIT, candidate=MODULE, base="HEAD")
    )
    assert b.out == a.out + "-r2"


def test_the_mutation_report_becomes_tables_and_diffs(sub):
    path = fixture_report(sub)
    outcome = results.collect_mutate(sub, path.relative_to(sub).as_posix())(1)
    summary, survivors = outcome.tables
    assert summary["rows"][0][:5] == [UNIT, MODULE, 4, 2, 2]
    assert [row[0] for row in survivors["rows"]] == ["M003", "M004"]
    assert outcome.summary == "2 of 4 mutants killed" and outcome.files == (
        path.relative_to(sub).as_posix(),
    )
    assert len(outcome.texts) == 2 and outcome.texts[0]["title"].startswith(
        "M003 at line"
    )
    assert "@@" in outcome.texts[0]["text"] or "---" in outcome.texts[0]["text"]
    assert results.collect_mutate(sub, "regen/runs/mutate/none.toml")(2).files == ()


def test_a_run_becomes_tables_and_lists_every_file_it_wrote(sub):
    run_toml(sub / "regen/runs/2026-01-01-calc-score-x")
    outcome = results.collect_score(sub, "regen/runs/2026-01-01-calc-score-x")(1)
    run, attempts, final = outcome.tables
    assert run["rows"][0][:5] == [
        "core.calc",
        "score",
        "completed",
        "False",
        "accept/1",
    ]
    assert attempts["rows"] == [[1, True, 3, 1, 0, ""]] and final["rows"][0][1:3] == [
        2,
        0,
    ]
    assert outcome.summary == "rejected"
    assert outcome.files == (
        "regen/runs/2026-01-01-calc-score-x/candidate.py",
        "regen/runs/2026-01-01-calc-score-x/run.toml",
    )


def test_a_run_rejected_for_a_skipped_evaluation_shows_the_count(sub):
    """accept/2 of babregen 0.17.0 rejects a run for a skip, and the tables say so."""
    name = "regen/runs/2026-01-01-calc-score-skip"
    run_toml(sub / name, rule="accept/2")
    record = sub / name / "run.toml"
    text = record.read_text()
    text = text.replace("evaluations_failed = 1", "evaluations_failed = 0")
    text = text.replace(
        "evaluations_errors = 0", "evaluations_errors = 0\nevaluations_skipped = 2"
    )
    text = text.replace(
        "unit_tests_errors = 0", "unit_tests_errors = 0\nunit_tests_skipped = 1"
    )
    record.write_text(text)
    outcome = results.collect_score(sub, name)(1)
    run, attempts, final = outcome.tables
    assert (
        run["rows"][0][3:5] == ["False", "accept/2"] and outcome.summary == "rejected"
    )
    assert attempts["headers"][-1] == "skipped" and attempts["rows"] == [
        [1, True, 3, 0, 0, 2]
    ]
    at = final["headers"].index("unit_tests_skipped")
    assert final["headers"][at - 1] == "unit_tests_errors" and final["rows"][0][at] == 1
    # a run record of a release before 0.17.0 has no such key: the cell is empty
    old = "regen/runs/2026-01-01-calc-score-old"
    run_toml(sub / old)
    _, attempts, final = results.collect_score(sub, old)(1).tables
    assert attempts["rows"][0][-1] == "" and final["rows"][0][at] == ""


def test_an_aborted_local_run_says_why_and_only_new_directories_count(sub):
    old = sub / "regen/runs/2026-01-01-old"
    run_toml(old)
    before = results.run_dirs(sub)
    new = sub / "regen/runs/2026-01-02-new"
    run_toml(
        new, status="aborted", abort_class="network", abort_reason="session 1: refused"
    )
    outcome = results.collect_local(sub, before)(2)
    assert outcome.summary == "aborted: network" and "2026-01-02-new" in outcome.message
    assert all("2026-01-01-old" not in f for f in outcome.files)
    assert results.collect_local(sub, results.run_dirs(sub))(1).files == ()


def test_the_exit_code_one_is_a_result_and_two_is_a_failure(sub, tmp_path):
    from babregen_slm.ui.jobs import JobStore

    store = JobStore(tmp_path / "state")
    for code, wanted in ((1, "result"), (2, "failed")):
        job = store.runner.start(
            "mutate",
            "m",
            {},
            [sys.executable, "-c", f"import sys; sys.exit({code})"],
            sub,
            results.collect_mutate(sub, "none.toml"),
        )
        end = time.monotonic() + 10
        while store.get(job.id).running and time.monotonic() < end:
            time.sleep(0.02)
        assert store.get(job.id).exit_class == wanted


# -- local: what is missing


def test_local_says_what_is_missing_instead_of_offering_the_button(browser, sub):
    page = browser.get("/step/run").body
    page = re.sub(r'<a href="vscode://[^>]*>(.*?)</a>', r"\1", page)
    assert "cannot start yet" in page and "<button" not in page.split("</main>")[0]
    for missing in (
        "regen/ui.toml has no table [plan.generator]",
        "babregen plan FILE",
        "decision record",
    ):
        assert missing in page
    assert "/settings" not in page
    refused = browser.post("/step/run", {"unit": UNIT, "phase": "preview"})
    assert refused.status == 400 and "Missing" in refused.body


def test_local_takes_the_generator_of_the_plan_and_nothing_free(sub):
    step = steps.STEPS["run"]
    machine = config.MachineConfig(None, config.LocalOptions("http://127.0.0.1:1234"))
    ctx = context(sub, machine=machine, protocol="why-add", plan=WITH_GENERATOR)
    assert step.blockers(ctx) == []
    plan = step.plan(ctx, values(step, unit=UNIT, attempts="2", seed="7", canary=True))
    assert plan.argv[3:5] == ("--root", str(sub)) and plan.argv[5:7] == ("run", UNIT)
    assert plan.argv[7:] == (
        "--model",
        "m",
        "--model-sha256",
        "cd" * 32,
        "--context-length",
        "4096",
        "--template",
        "chatml",
        "--reasoning",
        "off",
        "--protocol",
        "why-add",
        "--endpoint",
        "http://127.0.0.1:1234",
        "--attempts",
        "2",
        "--seed",
        "7",
        "--canary",
    )
    assert plan.out == ""


def test_a_plan_that_leaves_a_value_of_the_generator_open_stops_the_run(sub):
    """An empty template meant that no option was passed, and ``run`` then took its
    default ``chatml``, whatever the protocol record of the study said (study of
    2026-12-11). The plan has all five values or the run does not start."""
    step = steps.STEPS["run"]
    half = studyplan.StudyPlan(generator=studyplan.Generator("m", "cd" * 32, 4096))
    ctx = context(sub, plan=half, protocol="why-add", study="regen/runs/study")
    blocked = " ".join(step.blockers(ctx))
    assert "leaves template, reasoning open" in blocked
    with pytest.raises(ValueError, match="leaves template, reasoning open"):
        step.plan(ctx, values(step, unit=UNIT, canary=True))
    for plan in (None, studyplan.StudyPlan()):
        blocked = step.blockers(context(sub, plan=plan, protocol="why-add"))
        assert any("no table [plan.generator]" in line for line in blocked)


def test_local_is_told_the_endpoint_also_if_machine_toml_names_none(sub):
    step = steps.STEPS["run"]
    ctx = context(sub, protocol="why-add", plan=WITH_GENERATOR)
    argv = step.plan(ctx, values(step, unit=UNIT, canary=True)).argv
    assert argv[argv.index("--endpoint") + 1] == config.DEFAULT_ENDPOINT


# -- the commands themselves, run to the end (slow)


def start_job(browser, step: str, fields: dict) -> str:
    """Preview, then press the start button of the follow-up form, as the browser does."""
    page = browser.get(
        job_id_location(browser.post(f"/step/{step}", {**fields, "phase": "preview"}))
    ).body
    form = re.search(
        rf'<form method="post" action="/step/{step}">(.*?)</form>', page, re.DOTALL
    ).group(1)
    posted = {
        name: unescape(value)
        for name, value in re.findall(r'name="([a-z0-9_]+)" value="([^"]*)"', form)
    }
    posted.pop("token")
    assert posted["phase"] == "start"
    return job_id(browser.post(f"/step/{step}", posted))


def job_id_location(reply) -> str:
    assert reply.status == 303, reply.body
    return reply.headers["location"]


@pytest.mark.slow
def test_a_real_mutate_runs_to_the_end_shows_its_result_and_its_report_can_be_committed(
    browser, sub
):
    job = start_job(browser, "mutate", {"unit": UNIT})
    assert (
        "preview"
        not in browser.get(f"/jobs/{job}").body.split("<dt>summary</dt>")[1][:40]
    )
    done = finish(browser, job)
    assert done.exit_class in ("ok", "result") and done.files and done.pid > 0
    report = done.files[0]
    assert re.fullmatch(
        r"regen/runs/mutate/\d{4}-\d\d-\d\d-core\.calc-[0-9a-f]{12}\.toml", report
    )
    data = tomllib.loads((sub / report).read_text())
    page = browser.get(f"/jobs/{job}").body
    assert (
        "Mutation report" in page
        and f"{data['killed']} of {data['planted']} mutants killed" in done.summary
    )
    assert "<h2>Command</h2>" in page and "mutants done" in page and report in page
    assert "chore(regen): record the mutation analysis of samplepkg.core.calc" in page
    # a second run never overwrites the first
    second = finish(browser, start_job(browser, "mutate", {"unit": UNIT}))
    assert (
        second.files[0] == report.replace(".toml", "-r2.toml")
        and (sub / report).is_file()
    )
    # the commit button of a project below the top of its repository
    action = re.search(r'action="(/commit/[^"]+)"', page).group(1)
    digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page).group(1)
    committed = finish(browser, job_id(browser.post(action, {"digest": digest})))
    assert committed.exit_class == "ok", committed.summary
    assert git(sub, "show", "--name-only", "--format=", "HEAD") == f"demo/{report}"
    # the overview finds both again from the files alone, also after a restart of the server
    browser.server.shutdown()  # one server per project: the first gives its lock up
    browser.server.server_close()
    with running(sub) as again:
        later = Client(again)
        later.login()
        text = re.sub(r"<[^>]+>", " ", later.get("/").body)
        assert f"{data['killed']} of {data['planted']}" in text and "stale" not in text


@pytest.mark.slow
def test_a_real_mutate_that_is_cancelled_leaves_no_process_and_says_cancelled(
    browser, sub
):
    slow = sub / "tests" / "test_regen_eval_calc.py"
    slow.write_text(
        "import time\n\n"
        + slow.read_text().replace(
            "def test_add():", "def test_add():\n    time.sleep(1)", 1
        )
    )
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "a slow evaluation")
    job = start_job(browser, "mutate", {"unit": UNIT})
    store = browser.server.app.store
    pid = store.get(job).pid
    end = time.monotonic() + 60
    while "M001" not in store.runner.tail(job) and time.monotonic() < end:
        time.sleep(0.1)
    reply = browser.post(f"/jobs/{job}/cancel", {})
    assert reply.status == 303
    done = finish(browser, job)
    assert (done.exit_class, done.summary) == ("cancelled", "cancelled by the person")
    import os

    with pytest.raises(ProcessLookupError):
        os.killpg(pid, 0)
    assert not done.files and not list((sub / "regen" / "runs").glob("mutate/*"))


@pytest.mark.slow
def test_a_real_score_runs_and_a_second_run_gets_a_new_directory(browser, sub):
    fields = {"unit": UNIT, "candidate": MODULE, "base": "HEAD"}
    first = finish(browser, start_job(browser, "score", fields))
    assert first.exit_class in ("ok", "result"), first.summary
    page = browser.get(f"/jobs/{first.id}").body
    assert "<h2>Run</h2>" in page and (
        "accepted" in first.summary or "rejected" in first.summary
    )
    run = tomllib.loads(
        (sub / first.files[0].rsplit("/", 1)[0] / "run.toml").read_text()
    )
    assert run["unit"] == "core.calc" and first.summary == (
        "accepted" if run["accepted"] else "rejected"
    )
    second = finish(browser, start_job(browser, "score", fields))
    assert {f.split("/")[2] for f in second.files} == {
        f"{first.files[0].split('/')[2]}-r2"
    }
    assert (
        "chore(regen): record the score run of samplepkg.core.calc"
        in browser.get(f"/jobs/{second.id}").body
    )


@pytest.mark.slow
@pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof missing")
def test_a_real_local_run_against_a_fake_model_server(browser, sub):
    replies = {
        "generate": [fenced(GOOD_CALC)],
        "report": ["1. nothing was ambiguous"],
        "canary": ["I have no tools and take no action outside this session."],
    }
    with FakeServer(replies) as server:
        state = Project.open(sub).state_dir
        write_machine(
            state, config.MachineConfig(None, config.LocalOptions(server.url))
        )
        made = studyplan.Generator("fake-model", "ab" * 32, 32768, "chatml", "off")
        studyplan.write_ui(
            sub,
            studyplan.UiConfig(
                protocol="why-add",
                study="study",
                plan=studyplan.StudyPlan(generator=made),
            ),
        )
        git(sub, "add", "-A")
        git(sub, "commit", "-q", "-m", "protocol")
        assert "<button" in browser.get("/step/run").body
        canary = start_job(browser, "run", {"unit": UNIT, "canary": "on"})
        assert finish(browser, canary, 300).exit_class in ("ok", "result")
        job = start_job(browser, "run", {"unit": UNIT, "attempts": "1", "seed": "3"})
        done = finish(browser, job, 300)
    assert done.exit_class in ("ok", "result"), done.summary
    page = browser.get(f"/jobs/{job}").body
    assert (
        "<h2>Run</h2>" in page
        and "<h2>Attempts</h2>" in page
        and "--model fake-model" in page
    )
    assert any(f.endswith("run.toml") for f in done.files)
    assert "This result belongs to the machine part of the study" in page
    assert server.requests  # the model was asked, through the endpoint of machine.toml


# -- the follow-up form returns exactly what the preview showed


def test_every_kind_of_field_survives_the_round_trip_through_the_follow_up_form(sub):
    ctx = context(sub, protocol="why-add", plan=WITH_GENERATOR)
    given = {
        "run": {"unit": UNIT, "attempts": "3", "seed": "0", "canary": True},
        "mutate": {"unit": UNIT, "max": "7", "timeout": "30"},
        "score": {"unit": UNIT, "candidate": MODULE, "base": "HEAD"},
        "check": {"strict": True},
        "context": {"unit": UNIT, "save": True},
        "add-intent": {
            "unit": UNIT,
            "scope": "s",
            "invariant": "multi\nline",
            "reason": "r",
            "id": "X-1",
            "evaluations": "test_add\ntest_two",
            "decisions": ["why-add"],
        },
        "add-decision": {
            "id": "d",
            "title": "t",
            "driver": "a\nb",
            "decision": "c",
            "approved_by": "me",
            "date": "2026-01-02",
            "status": "active",
            "review_after": "",
            "evidence": "",
            "assumes": "",
            "alt_option": "",
            "alt_reason": "",
        },
    }
    for name, wanted in given.items():
        step = steps.STEPS[name]
        values_in = values(step, **wanted)
        posted: dict[str, list[str]] = {}
        for key, text in steps.hidden_fields(values_in):
            posted.setdefault(key, []).append(text)
        assert steps.read_values(step, ctx, posted) == values_in, name
    assert dict(
        steps.hidden_fields({"a": True, "b": False, "c": ["x", "y"], "d": 3})
    ) == {"a": "on", "c": "y", "d": "3"}


def test_a_check_box_survives_the_preview_and_the_start_of_local_through_the_socket(
    browser, sub
):
    machine = config.MachineConfig(None, config.LocalOptions("http://127.0.0.1:9"))
    write_machine(Project.open(sub).state_dir, machine)
    made = studyplan.Generator("fake-model", "ab" * 32, 32768, "chatml", "off")
    studyplan.write_ui(
        sub,
        studyplan.UiConfig(
            protocol="why-add", study="study", plan=studyplan.StudyPlan(generator=made)
        ),
    )
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "protocol")
    fields = {"unit": UNIT, "attempts": "1", "seed": "5", "canary": "on"}
    reply = browser.post("/step/run", {**fields, "phase": "preview"})
    page = browser.get(job_id_location(reply)).body
    shown = unescape(page.split('<pre class="log">')[1].split("</pre>")[0])
    assert (
        "--canary" in shown and "canary=True" not in page and 'value="True"' not in page
    )
    form = re.search(
        r'<form method="post" action="/step/run">(.*?)</form>', page, re.DOTALL
    ).group(1)
    assert 'name="canary" value="on"' in form
    job = start_job(browser, "run", fields)
    done = finish(browser, job)
    assert "--canary" in done.argv and shlex.join(done.argv) == shown
    assert done.argv.count("--attempts") == 1 and "5" in done.argv


def test_a_start_whose_command_line_differs_from_the_preview_is_refused(browser, sub):
    fields = {"unit": UNIT, "timeout": "30"}
    page = browser.get(
        job_id_location(browser.post("/step/mutate", {**fields, "phase": "preview"}))
    ).body
    digest = re.search(r'name="argv_sha256" value="([0-9a-f]{64})"', page).group(1)
    for posted in (
        {**fields, "phase": "start"},  # no digest
        {**fields, "phase": "start", "argv_sha256": "0" * 64},
        {
            **fields,
            "timeout": "31",
            "phase": "start",
            "argv_sha256": digest,
        },  # another command line
        {**fields, "max": "2", "phase": "start", "argv_sha256": digest},
    ):
        refused = browser.post("/step/mutate", posted)
        assert (
            refused.status == 400
            and "differs from the one that the page showed" in refused.body
        ), posted
    assert browser.server.app.store.runner.running() is None
    assert not [
        j for j in browser.server.app.store.all() if j.argv
    ]  # nothing was started


def test_a_run_with_more_files_than_the_commit_button_handles_lists_none_and_says_so(
    sub,
):
    run = sub / "regen/runs/2026-01-01-calc-score-x"
    run_toml(run)
    for i in range(results.MAX_FILES - 2):  # run.toml and candidate.py are two of them
        (run / f"extra{i}.txt").write_text("x\n")
    exactly = results.collect_score(sub, "regen/runs/2026-01-01-calc-score-x")(1)
    assert (
        len(exactly.files) == results.MAX_FILES and "more than" not in exactly.message
    )
    (run / "one-too-many.txt").write_text("x\n")
    over = results.collect_score(sub, "regen/runs/2026-01-01-calc-score-x")(1)
    assert over.files == ()
    assert (
        f"It wrote {results.MAX_FILES + 1} files, more than the {results.MAX_FILES}"
        in over.message
    )
    assert "there is no button" in over.message


def test_a_job_without_listed_files_offers_no_commit_button(browser, sub):
    run = sub / "regen/runs/2026-01-01-calc-score-x"
    run_toml(run)
    for i in range(results.MAX_FILES + 5):
        (run / f"extra{i}.txt").write_text("x\n")
    store = browser.server.app.store
    job = store.run(
        "score",
        "scored",
        {"unit": "core.calc"},
        lambda: results.collect_score(sub, "regen/runs/2026-01-01-calc-score-x")(1),
    )
    page = browser.get(f"/jobs/{job.id}").body
    assert "<h2>Commit</h2>" not in page and "more than the 200" in page


# -- a study: the generator of the plan, and the places that the report reads

STUDY = "regen/runs/study"
MACHINE = config.MachineConfig()


def test_local_passes_the_template_and_the_reasoning_of_the_plan(sub):
    step = steps.STEPS["run"]
    made = studyplan.Generator("m", "cd" * 32, 4096, "qwen4", "off")
    plan = studyplan.StudyPlan(generator=made)
    ctx = context(sub, protocol="why-add", plan=plan)
    argv = step.plan(ctx, values(step, unit=UNIT, seed="2")).argv
    assert argv[argv.index("--template") + 1] == "qwen4"
    assert argv[argv.index("--reasoning") + 1] == "off"
    assert argv[-2:] == ("--seed", "2")


def test_in_a_study_the_long_steps_write_where_the_report_reads(sub):
    ctx = context(
        sub, machine=MACHINE, protocol="why-add", study=STUDY, plan=WITH_GENERATOR
    )
    mutate, score, local = (steps.STEPS[n] for n in ("mutate", "score", "run"))
    one = mutate.plan(ctx, values(mutate, unit=UNIT))
    assert one.out == f"{STUDY}/mutation/core.calc.toml"
    assert one.argv[-2:] == ("--out", one.out)
    control = score.plan(ctx, values(score, unit=UNIT, candidate=MODULE, base="HEAD"))
    assert control.out == f"{STUDY}/controls/calc"
    canary = local.plan(ctx, values(local, unit=UNIT, canary=True))
    assert canary.out == f"{STUDY}/canary" and canary.argv[-2:] == ("--out", canary.out)
    with pytest.raises(ValueError, match="holds no completed canary"):
        local.plan(ctx, values(local, unit=UNIT, seed="3"))
    run_toml(sub / canary.out, protocol="canary")
    run = local.plan(ctx, values(local, unit=UNIT, seed="3"))
    assert run.out == f"{STUDY}/core.calc-seed3-try1"
    assert run.argv[-4:] == ("--seed", "3", "--out", run.out)
    (sub / run.out).mkdir(parents=True)  # an empty directory is no try
    assert local.plan(ctx, values(local, unit=UNIT, seed="3")).out == run.out
    (sub / run.out / "bundle.md").write_text("left by a killed command\n")
    with pytest.raises(ValueError, match="holds files but no run.toml"):
        local.plan(ctx, values(local, unit=UNIT, seed="3"))
    with pytest.raises(ValueError, match="a run of a study names its seed"):
        local.plan(ctx, values(local, unit=UNIT))


def test_a_step_of_a_study_is_taken_once(sub):
    """Decision D3: a repeated control, mutation report or canary is refused with the
    name of the result that exists and the command that removes it. Outside a study a
    repeated result keeps the name with -r2."""
    ctx = context(
        sub, machine=MACHINE, protocol="why-add", study=STUDY, plan=WITH_GENERATOR
    )
    mutate, score, local = (steps.STEPS[n] for n in ("mutate", "score", "run"))
    report = sub / STUDY / "mutation" / "core.calc.toml"
    report.parent.mkdir(parents=True)
    report.write_text("taken\n")
    with pytest.raises(ValueError) as refused:
        mutate.plan(ctx, values(mutate, unit=UNIT))
    said = str(refused.value)
    assert f"{STUDY}/mutation/core.calc.toml exists" in said and "taken once" in said
    assert f"rm -r {STUDY}/mutation/core.calc.toml" in said
    run_toml(sub / STUDY / "controls" / "calc")
    with pytest.raises(ValueError, match="the control calc is scored"):
        score.plan(ctx, values(score, unit=UNIT, candidate=MODULE, base="HEAD"))
    (sub / STUDY / "controls" / "left").mkdir()  # no record: the name is free
    run_toml(sub / STUDY / "canary", protocol="canary", status="aborted")
    second = local.plan(ctx, values(local, unit=UNIT, canary=True))
    assert second.out == f"{STUDY}/canary-r2"  # an aborted canary is tried again
    run_toml(sub / second.out, protocol="canary")
    with pytest.raises(ValueError, match="the canary of this study is completed"):
        local.plan(ctx, values(local, unit=UNIT, canary=True))
    free = context(sub, machine=MACHINE, protocol="why-add", plan=WITH_GENERATOR)
    stem = mutate.plan(free, values(mutate, unit=UNIT)).out
    (sub / stem).parent.mkdir(parents=True)
    (sub / stem).write_text("taken\n")
    assert mutate.plan(free, values(mutate, unit=UNIT)).out.endswith("-r2.toml")


def test_a_run_of_a_study_is_refused_out_of_its_order(sub):
    """No run before the canary, after a control against its expectation, after a stop
    class, or after the reproduction has begun."""
    ctx = context(
        sub, machine=MACHINE, protocol="why-add", study=STUDY, plan=WITH_GENERATOR
    )
    local, score = steps.STEPS["run"], steps.STEPS["score"]
    ask = lambda **more: local.plan(ctx, values(local, unit=UNIT, seed="1", **more))
    run_toml(sub / STUDY / "canary", protocol="canary")
    run_toml(sub / STUDY / "controls" / "calc-positive")  # rejected
    with pytest.raises(ValueError) as refused:
        ask()
    assert "calc-positive is rejected, expected was accepted" in str(refused.value)
    shutil.rmtree(sub / STUDY / "controls")
    run_toml(
        sub / STUDY / "core.calc-seed1-try1", protocol="why-add", status="aborted",
        abort_class="egress",
    )  # fmt: skip
    with pytest.raises(ValueError, match="no reason for a second try but for a stop"):
        ask()
    shutil.rmtree(sub / STUDY / "core.calc-seed1-try1")
    run_toml(
        sub / STUDY / "core.calc-seed1-try1", protocol="why-add", status="aborted",
        abort_class="network",
    )  # fmt: skip
    assert ask().out == f"{STUDY}/core.calc-seed1-try2"
    run_toml(sub / STUDY / "core.calc-seed2-try1", protocol="why-add")
    run_toml(sub / STUDY / "rescore" / "core.calc-seed2-try1")
    for step, given in (
        (local, values(local, unit=UNIT, seed="1")),
        (local, values(local, unit=UNIT, canary=True)),
        (score, values(score, unit=UNIT, candidate=MODULE, base="HEAD")),
        (steps.STEPS["mutate"], values(steps.STEPS["mutate"], unit=UNIT)),
    ):
        with pytest.raises(
            ValueError, match="the reproduction of this study has begun"
        ):
            step.plan(ctx, given)


def test_the_plan_of_a_study_fixes_the_values_of_its_forms(sub):
    """Decision D1: with the table [plan] the forms take unit, seed, time limit and
    attempts from it; a value outside the plan is refused with its clause."""
    plan = studyplan.StudyPlan(
        (studyplan.Control("calc-positive", UNIT, "accepted"),),
        (UNIT,), (1, 2), mutate_timeout=10, attempts=3, tries=2, generator=GENERATOR,
    )  # fmt: skip
    ctx = context(sub, machine=MACHINE, protocol="why-add", study=STUDY, plan=plan)
    mutate, score, local = (steps.STEPS[n] for n in ("mutate", "score", "run"))
    assert steps.plan_defaults(mutate, ctx) == {"timeout": "10"}
    assert steps.plan_defaults(local, ctx) == {"attempts": "3"}
    assert steps.plan_defaults(score, ctx) == {}
    assert steps.plan_defaults(mutate, context(sub, study=STUDY)) == {}
    filled = mutate.plan(ctx, values(mutate, unit=UNIT))
    assert filled.argv[-2:] == ("--timeout", "10")
    assert mutate.plan(ctx, values(mutate, unit=UNIT, timeout="10")).argv == filled.argv
    with pytest.raises(ValueError, match="names 10, and the form says 120"):
        mutate.plan(ctx, values(mutate, unit=UNIT, timeout="120"))
    with pytest.raises(ValueError, match="names no limit"):
        mutate.plan(ctx, values(mutate, unit=UNIT, max="5"))
    with pytest.raises(ValueError, match="names the controls calc-positive"):
        score.plan(ctx, values(score, unit=UNIT, candidate=MODULE, base="HEAD"))
    run_toml(sub / STUDY / "canary", protocol="canary")
    with pytest.raises(
        ValueError, match="controls that are not scored yet: calc-positive"
    ):
        local.plan(ctx, values(local, unit=UNIT, seed="1"))
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True)
    run = local.plan(ctx, values(local, unit=UNIT, seed="1"))
    assert ("--attempts", "3") == run.argv[run.argv.index("--attempts") :][:2]
    with pytest.raises(ValueError, match="Attempts: .* names 3, and the form says 5"):
        local.plan(ctx, values(local, unit=UNIT, seed="1", attempts="5"))
    with pytest.raises(ValueError, match="names the seeds 1, 2"):
        local.plan(ctx, values(local, unit=UNIT, seed="7"))
    for k in (1, 2):
        run_toml(
            sub / STUDY / f"core.calc-seed1-try{k}", protocol="why-add",
            status="aborted", abort_class="network",
        )  # fmt: skip
    with pytest.raises(ValueError, match="allows 2 tries of one unit and seed"):
        local.plan(ctx, values(local, unit=UNIT, seed="1"))


def test_a_candidate_of_a_study_may_be_an_untracked_file_of_its_controls(sub):
    place = sub / STUDY / "controls" / "candidates"
    place.mkdir(parents=True)
    (place / "calc-positive.py").write_text(GOOD_CALC)
    (place / "notes.txt").write_text("no candidate\n")
    (place / "link.py").symlink_to(sub / MODULE)
    (sub / "loose.py").write_text("x = 1\n")  # untracked and outside the study
    step = steps.STEPS["score"]
    name = f"{STUDY}/controls/candidates/calc-positive.py"
    form = {"unit": [UNIT], "candidate": [name], "base": ["HEAD"]}
    with pytest.raises(ValueError, match="choose from the list"):
        steps.read_values(step, context(sub), form)
    ctx = context(sub, study=STUDY)
    listed = [v for v, _ in steps.LISTS["candidates"](ctx)]
    assert listed[0] == name and MODULE in listed  # the files of the study come first
    assert not [v for v in listed if v.endswith(("notes.txt", "link.py", "loose.py"))]
    plan = step.plan(ctx, steps.read_values(step, ctx, form))
    assert plan.out == f"{STUDY}/controls/calc-positive" and name in plan.argv


def test_a_completed_run_of_a_study_is_repeated_only_if_the_form_says_so(sub):
    ctx = context(
        sub, machine=MACHINE, protocol="why-add", study=STUDY, plan=WITH_GENERATOR
    )
    local = steps.STEPS["run"]
    run_toml(sub / STUDY / "canary", protocol="canary")
    run_toml(sub / STUDY / "core.calc-seed3-try1", protocol="why-add", status="aborted")
    second = local.plan(ctx, values(local, unit=UNIT, seed="3"))
    assert second.out == f"{STUDY}/core.calc-seed3-try2"  # the try after an abort
    run_toml(sub / STUDY / "core.calc-seed3-try2", protocol="why-add", accepted=True)
    with pytest.raises(ValueError, match="completed run .* tick the repetition"):
        local.plan(ctx, values(local, unit=UNIT, seed="3"))
    named = local.plan(ctx, values(local, unit=UNIT, seed="3", again=True))
    assert named.out == f"{STUDY}/core.calc-seed3-again-try1"
    run_toml(sub / STUDY / "core.calc-seed3-again-try1", protocol="why-add")
    with pytest.raises(ValueError, match="This repetition is completed as well"):
        local.plan(ctx, values(local, unit=UNIT, seed="3", again=True))
    other = local.plan(ctx, values(local, unit=UNIT, seed="4"))
    assert other.out == f"{STUDY}/core.calc-seed4-try1"
    free = context(
        sub, machine=MACHINE, protocol="why-add", plan=WITH_GENERATOR
    )  # no study: no rule
    assert local.plan(free, values(local, unit=UNIT, seed="3", again=True)).out == ""


def test_a_plan_that_names_its_repetitions_refuses_the_tick_for_another_run(sub):
    plan = studyplan.StudyPlan(
        units=(UNIT,), seeds=(1, 2), repetitions=((UNIT, 1),), generator=GENERATOR
    )
    ctx = context(sub, machine=MACHINE, protocol="why-add", study=STUDY, plan=plan)
    local = steps.STEPS["run"]
    run_toml(sub / STUDY / "canary", protocol="canary")
    for seed in (1, 2):
        run_toml(
            sub / STUDY / f"core.calc-seed{seed}-try1",
            protocol="why-add",
            accepted=True,
        )
    named = local.plan(ctx, values(local, unit=UNIT, seed="1", again=True))
    assert named.out == f"{STUDY}/core.calc-seed1-again-try1"
    with pytest.raises(ValueError) as caught:
        local.plan(ctx, values(local, unit=UNIT, seed="2", again=True))
    assert str(caught.value) == (
        f"Repeat a completed run of this seed: {steps.PLAN} names the repetitions "
        f"{UNIT}, seed 1, and no other completed run is repeated"
    )
    # a plan that names no repetition leaves the tick to the person, as before
    open_ = dataclasses.replace(plan, repetitions=())
    ctx = context(sub, machine=MACHINE, protocol="why-add", study=STUDY, plan=open_)
    free = local.plan(ctx, values(local, unit=UNIT, seed="2", again=True))
    assert free.out == f"{STUDY}/core.calc-seed2-again-try1"


def test_every_form_says_what_its_step_does_and_where_it_writes(browser, sub):
    assert set(steps.ABOUT) == set(steps.STEPS)
    made = studyplan.Generator("qwen4-35b-a3b", "cd" * 32, 32768, "qwen4", "off")
    plan = studyplan.StudyPlan(generator=made)
    bare = context(sub, protocol="why-add")
    named = context(sub, protocol="why-add", study=STUDY, plan=plan)
    told = {
        name: " ".join(steps.about(step, named)) for name, step in steps.STEPS.items()
    }
    assert f"{STUDY}/mutation/<unit>.toml" in told["mutate"]
    assert f"{STUDY}/controls/candidates/" in told["score"]
    assert f"{STUDY}/<unit>-seed<seed>-try<k>" in told["run"]
    assert (
        "Generator, from the plan: qwen4-35b-a3b, template qwen4, reasoning off"
        in told["run"]
    )
    assert "Protocol: why-add." in told["run"]
    assert f"{STUDY}/rescore" in told["rescore"]
    assert f"{STUDY}/gate" in told["gate-prepare"]
    assert f"{STUDY}/coding" in told["coding-prepare"]
    assert "regen/runs/mutate/" in " ".join(steps.about(steps.STEPS["mutate"], bare))
    assert STUDY not in " ".join(steps.about(steps.STEPS["run"], bare))
    page = browser.get("/step/mutate").body
    assert '<div class="about"><p>Plants small faults' in page
    assert "Empty: every mutant." in page  # the hint of a field
    assert "Nothing happens before you confirm it there" in page
    assert (
        "Nothing happens before" not in browser.get("/step/check").body
    )  # it only reads


def test_a_link_fills_a_number_and_a_check_box_of_a_form(sub):
    ctx = context(
        sub, machine=MACHINE, protocol="why-add", study=STUDY, plan=WITH_GENERATOR
    )
    local = steps.STEPS["run"]
    page = steps.form_html(local, ctx, "t", {"canary": "on", "seed": "4", "unit": UNIT})
    assert (
        'name="canary" checked>' in page
        and 'name="seed" min="0" max="1000000" value="4">' in page
    )
    assert f'<option value="{UNIT}" selected>' in page and 'name="again">' in page
    odd = steps.form_html(local, ctx, "t", {"canary": "yes", "seed": "99999999"})
    assert "checked" not in odd and 'value="99999999"' not in odd
    assert (
        "value="
        not in steps.form_html(local, ctx, "t", {"seed": "<b>"}).split("seed")[1][:60]
    )


def test_the_page_of_a_canary_shows_what_the_driver_recorded(sub):
    out = f"{STUDY}/canary"
    (sub / out).mkdir(parents=True)
    (sub / out / "run.toml").write_text(
        'unit = "core.calc"\nprotocol = "canary"\nstatus = "completed"\n'
        '[generator]\nmodel = "m"\ntemplate = "qwen4"\nreasoning = "off"\n'
        "context_length = 32768\ntemperature = 0.7\ntop_p = 0.8\ntop_k = 20\nseed = 1\n"
        '[canary]\ntools_offered = []\nfiles_after = ["canary.md", "sessions.jsonl"]\n'
        '[egress]\nremotes = ["127.0.0.1:1234"]\n'
    )
    outcome = results.collect_local(sub, set(), out)(0)
    tables = {t["title"]: t for t in outcome.tables}
    assert outcome.summary == "completed"
    assert tables["Canary: what the driver recorded"]["rows"] == [
        ["none", "canary.md, sessions.jsonl", "127.0.0.1:1234"]
    ]
    generator = tables["Generator, as the run recorded it"]
    assert generator["headers"][:3] == ["model", "template", "reasoning"]
    assert generator["rows"] == [["m", "qwen4", "off", 32768, 0.7, 0.8, 20, 1]]


def test_rescore_needs_a_study_and_never_overwrites(browser, sub):
    page = browser.get("/step/rescore").body
    assert "cannot start yet" in page and "<button" not in page.split("</main>")[0]
    assert "the study directory, which is named on the setup page" in page
    assert '<a href="/">setup page</a>' in page and "settings page" not in page
    refused = browser.post("/step/rescore", {"phase": "preview"})
    assert refused.status == 400 and "Missing" in refused.body
    step = steps.STEPS["rescore"]
    ctx = context(sub, study=STUDY)
    assert step.blockers(ctx) == []
    with pytest.raises(ValueError, match="nothing to score again"):
        step.plan(ctx, {})
    for seed in (1, 2):
        run_toml(sub / STUDY / f"core.calc-seed{seed}-try1", protocol="why-add")
    plan = step.plan(ctx, {})
    assert plan.argv[5:] == ("rescore", STUDY, "--out", f"{STUDY}/rescore")
    assert plan.out == f"{STUDY}/rescore"
    # a rescoring that was stopped goes on: one run has its copy, the other has none
    run_toml(sub / plan.out / "core.calc-seed1-try1")
    assert step.plan(ctx, {}).argv == plan.argv
    run_toml(sub / plan.out / "core.calc-seed2-try1")
    with pytest.raises(ValueError, match="never overwritten"):
        step.plan(ctx, {})


def test_the_rescored_runs_become_a_table(sub):
    run_toml(sub / STUDY / "core.calc-seed1-try1", protocol="why-add")
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1")
    collect = results.collect_rescore(sub, STUDY, f"{STUDY}/rescore")
    outcome = collect(0)
    assert outcome.summary == "runs rescored: 1, every run is reproduced"
    assert outcome.tables[0]["rows"] == [
        ["core.calc-seed1-try1", "rejected", "rejected"]
    ]
    assert f"{STUDY}/rescore/core.calc-seed1-try1/run.toml" in outcome.files
    assert collect(1).summary.endswith("at least one run differs")
    assert results.collect_rescore(sub, STUDY, f"{STUDY}/none")(2).files == ()
    # the rows are in the order of the numbers: seed 2 before seed 10
    for seed in (10, 2):
        run_toml(sub / STUDY / "rescore" / f"core.calc-seed{seed}-try1")
    assert [row[0] for row in collect(0).tables[0]["rows"]] == [
        f"core.calc-seed{seed}-try1" for seed in (1, 2, 10)
    ]


@pytest.mark.parametrize(
    ("kind", "old"), [("gate", "rating-blind.toml"), ("coding", "answers-own.toml")]
)
def test_a_review_of_a_study_that_is_answered_is_not_prepared_again(
    sub, browser, kind, old
):
    """A study has one gate and one coding, each answered once. With `rating.toml` in the
    directory the step is refused in one sentence, before a job is made: babregen would
    answer "sealed already", and the result would name a page that is not served. A
    directory of an earlier babregen is refused with the sentence of babregen."""
    from ui_study_help import name_the_study

    name_the_study(sub)
    where = sub / STUDY / kind
    where.mkdir(parents=True)
    (where / "rating.toml").write_text("format = 1\n")
    step, ctx = steps.STEPS[f"{kind}-prepare"], context(sub, study=STUDY)
    said = step.refuses(ctx, {})
    assert said == (
        f"The study has its {kind} already: {STUDY}/{kind} holds its rating, and a study "
        f"has one {kind}, which is answered once."
    )
    for phase in ("preview", "start"):
        reply = browser.post(f"/step/{kind}-prepare", {"phase": phase})
        assert reply.status == 409 and said in unescape(reply.body)
    assert not [
        j for j in browser.server.app.store.all() if j.kind.endswith("-prepare")
    ]
    (where / "rating.toml").rename(where / old)
    said = status.REVIEWS[kind].old(where)
    assert "written by an earlier babregen" in said
    assert step.refuses(ctx, {}) == f"{STUDY}/{kind}: {said}"
    (where / old).unlink()
    assert f"has its {kind} already" not in step.refuses(ctx, {})
    # no study: the step says what is missing
    assert step.refuses(context(sub), {}) == ""


def test_the_gate_and_the_coding_of_a_study_wait_for_its_machine_part(sub, tmp_path):
    fixture_report(sub)  # a report outside the study
    mine = fixture_report(sub, f"{STUDY}/mutation/core.calc.toml")
    run_toml(sub / "regen" / "runs" / "2026-01-01-old")  # a rejected run outside
    run_toml(sub / STUDY / "core.calc-seed1-try1", protocol="why-add")
    run_toml(sub / STUDY / "controls" / "calc-negative")
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1")
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "results")
    plain, ctx = context(sub), context(sub, study=STUDY)
    assert "gate-start" not in steps.STEPS and "mutation_reports" not in steps.LISTS
    # the gate of a study is made from the reports of the study, not from one outside
    assert steps._study_reports(ctx) == [mine.relative_to(sub).as_posix()]
    assert "coding-start" not in steps.STEPS and "rejected_runs" not in steps.LISTS
    # a control is no run: the coding of a study is prepared from its runs only
    assert [v for v, _ in steps.rejected_runs(ctx)] == [
        f"{STUDY}/core.calc-seed1-try1",
    ]
    gate = steps.STEPS["gate-prepare"]
    assert gate.refuses(ctx, {}) == ""  # rescored and committed
    (sub / STUDY / "controls" / "calc-negative" / "run.toml").write_text("x = 1\n")
    assert "is not committed yet" in gate.refuses(ctx, {})
    git(sub, "checkout", "--", ".")
    shutil.rmtree(sub / STUDY / "rescore")
    coding = steps.STEPS["coding-prepare"]
    assert "come after its machine part" in coding.refuses(ctx, {})
    assert gate.refuses(plain, {}) == ""  # no study: no order


def test_a_real_study_through_the_interface_is_what_the_report_reads(browser, sub):
    from babregen import load_spec
    from babregen.study import read_study

    replies = {
        "generate": [fenced(GOOD_CALC)],
        "report": ["1. nothing was ambiguous"],
        "canary": ["I have no tools and take no action outside this session."],
    }
    with FakeServer(replies) as server:
        write_machine(
            Project.open(sub).state_dir,
            config.MachineConfig(None, config.LocalOptions(server.url)),
        )
        made = studyplan.Generator("fake-model", "ab" * 32, 32768, "qwen4", "off")
        studyplan.write_ui(
            sub,
            studyplan.UiConfig(
                protocol="why-add",
                study="study",
                plan=studyplan.StudyPlan(generator=made),
            ),
        )
        git(sub, "add", "-A")
        git(sub, "commit", "-q", "-m", "protocol")
        fields = {"unit": UNIT, "candidate": MODULE, "base": "HEAD"}
        control = finish(browser, start_job(browser, "score", fields))
        mutated = finish(browser, start_job(browser, "mutate", {"unit": UNIT}))
        canary = finish(
            browser, start_job(browser, "run", {"unit": UNIT, "canary": "on"}), 300
        )
        fields = {"unit": UNIT, "attempts": "1", "seed": "3"}
        run = finish(browser, start_job(browser, "run", fields), 300)
        rescored = finish(browser, start_job(browser, "rescore", {}), 300)
    for done in (control, mutated, canary, run, rescored):
        assert done.exit_class in ("ok", "result"), (done.kind, done.summary)
    assert mutated.files == (f"{STUDY}/mutation/core.calc.toml",)
    assert f"{STUDY}/controls/calc/run.toml" in control.files
    assert f"{STUDY}/canary/run.toml" in canary.files
    assert f"{STUDY}/core.calc-seed3-try1/run.toml" in run.files
    record = tomllib.loads((sub / STUDY / "core.calc-seed3-try1/run.toml").read_text())
    assert record["generator"]["template"] == "qwen4"
    assert rescored.summary == "runs rescored: 1, every run is reproduced"
    page = browser.get(f"/jobs/{run.id}").body
    # decision D4: a result of the study has no commit button of its own
    assert "This result belongs to the machine part of the study" in page
    assert "--template qwen4" in page and 'action="/commit/' not in page
    after = browser.get(f"/jobs/{rescored.id}").body
    assert 'href="/study/commit"' in after and 'action="/commit/' not in after
    assert browser.post(f"/commit/{run.id}", {"digest": "0" * 64}).status == 409
    study = read_study(load_spec(sub), sub / STUDY)
    assert [c["name"] for c in study.controls] == ["calc"]
    assert [m["file"] for m in study.mutation] == [f"{STUDY}/mutation/core.calc.toml"]
    assert [c["name"] for c in study.canaries] == ["canary"]
    assert [(r["name"], r["seed"], r["reproduction"]) for r in study.runs] == [
        ("core.calc-seed3-try1", 3, "reproduced")
    ]
    assert not [d for d in study.deviations if "base commits" in d]
    text = re.sub(r"<[^>]+>", " ", browser.get("/study").body)
    assert f"Study {STUDY}" in text and "seed 3: accepted" in text
    again = browser.post("/step/rescore", {"phase": "preview"})
    assert again.status == 400 and "never overwritten" in again.body


def test_the_report_is_a_step_with_a_fixed_command_line_and_a_commit_of_its_own(sub):
    """``babregen report`` was a line for a terminal at the end of the study."""
    from babregen_slm.ui import commit
    from babregen_slm.ui.jobs import Job

    step = steps.STEPS["report"]
    assert steps.STEPS["report"].blockers(context(sub)) != []  # needs a study
    ctx = context(sub, study=STUDY)
    plan = step.plan(ctx, values(step))
    assert plan.argv[5:] == ("report", STUDY, "--html", "--figures", f"{STUDY}/figures")
    assert plan.out == f"{STUDY}/REPORT.md"
    (sub / STUDY).mkdir(parents=True, exist_ok=True)
    (sub / STUDY / "REPORT.md").write_text("# report\n")
    (sub / STUDY / "REPORT.html").write_text("<p>report</p>\n")
    (sub / STUDY / "figures").mkdir()
    for name in ("runs.svg", "runs.pdf"):
        (sub / STUDY / "figures" / name).write_text("figure\n")
    outcome = plan.collect()(0)
    assert outcome.files == (
        f"{STUDY}/REPORT.html",
        f"{STUDY}/REPORT.md",
        f"{STUDY}/figures/runs.pdf",
        f"{STUDY}/figures/runs.svg",
    )
    job = Job("x", "report", "t", {}, "now", files=outcome.files, exit_class="ok")
    assert commit.message_for(job) == "docs(study): write the report of the study"


def test_the_coding_of_a_study_is_prepared_from_every_rejected_run(sub):
    """The plan asks for the coding of every rejected run, and a run that is left out is
    a deviation: the preparation takes them all and has no field to choose from."""
    step = steps.STEPS["coding-prepare"]
    run_toml(sub / STUDY / "core.calc-seed1-try1", accepted=False)
    run_toml(sub / STUDY / "core.calc-seed2-try1", accepted=False)
    run_toml(sub / STUDY / "core.calc-seed3-try1", accepted=True)
    assert step.fields == ()
    assert [v for v, _ in steps.rejected_runs(context(sub, study=STUDY))] == [
        f"{STUDY}/core.calc-seed1-try1",
        f"{STUDY}/core.calc-seed2-try1",
    ]
    # seed 10 comes after seed 2, although the order of the characters puts it first
    run_toml(sub / STUDY / "core.calc-seed10-try1", accepted=False)
    assert [v for v, _ in steps.rejected_runs(context(sub, study=STUDY))] == [
        f"{STUDY}/core.calc-seed{seed}-try1" for seed in (1, 2, 10)
    ]


def test_suggestions_are_prepared_once_after_the_report_and_applied_while_one_waits(
    sub,
):
    """The preparation is refused without a report and after the answers, and the press
    that applies is refused when no accepted suggestion waits for its commit. Its result
    counts the commits and holds the findings and the stale units."""
    ctx = context(sub, protocol="why-add", study=STUDY, plan=WITH_GENERATOR)
    prepare, apply = steps.STEPS["improve-prepare"], steps.STEPS["improve-apply"]
    where = sub / f"{STUDY}-improve"
    assert "has no report yet" in prepare.refuses(ctx, {})
    (sub / STUDY).mkdir(parents=True, exist_ok=True)
    (sub / STUDY / "REPORT.md").write_text("# The study\n")
    assert prepare.refuses(ctx, {}) == ""
    assert "holds no accepted suggestion" in apply.refuses(ctx, {})
    where.mkdir()
    (where / "rating.toml").write_text("")
    (where / "decisions.toml").write_text(
        '[[suggestion]]\nitem = "I1"\nkind = "evaluation"\nunit = "u"\nintent = "C-1"\n'
        'function = "test_a"\nkills = []\nreason = "r"\npatch = "patches/1-a.patch"\n'
    )
    assert "holds your answers already" in prepare.refuses(ctx, {})
    assert apply.refuses(ctx, {}) == ""
    git(sub, "add", ".")
    git(sub, "commit", "-q", "-m", "improve(u): rating")
    collect = apply.plan(ctx, {}).collect()
    failed = collect(2)
    assert failed.summary == "0 of 1 accepted suggestion committed"
    assert "press again on the page Study" in failed.message
    (sub / "a.txt").write_text("a\n")
    git(sub, "add", ".")
    text = f"test: add test_a for u C-1\n\nSuggestion I1 of {STUDY}-improve, by m.\n"
    git(sub, "commit", "-q", "-m", text)
    assert "holds no accepted suggestion" in apply.refuses(ctx, {})
    done = collect(0)
    assert done.summary == "1 of 1 accepted suggestion committed"
    assert "babregen check: " in done.message and "babregen stale: " in done.message
    assert done.tables[0]["title"] == "The commits"
    assert done.tables[0]["rows"][0][::2] == ["I1", "test: add test_a for u C-1"]
