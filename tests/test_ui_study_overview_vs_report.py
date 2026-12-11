# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: the overview and ``babregen report`` on the same study.

Each test builds a study with odd content and reads it twice: with `babregen_slm.ui.status`
(the table "Study ..." of the overview) and with `babregen.study.read_study`. A test
asserts what would be right. A test that FAILS is a finding; the name of the finding is in
its docstring. A test that passes records a part that is sound.
"""

from __future__ import annotations

from babregen import studyfacts
from conftest import git
from ui_client import Client, running
from ui_longhelp import fixture_report
from ui_study_help import (
    STUDY,
    UNIT,
    cells,
    name_the_study,
    report,
    rows,
    run,
    run_toml,
    stages,
    study_table,
    text_of,
    unit_row,
    upcoming,
)

from babregen_slm.ui import status

MACHINE = "commit of the machine part"


def closed(sub, *names):
    """Rescored copies of the runs `names`, with the verdict of each run."""
    import tomllib

    for name in names:
        was = tomllib.loads((sub / STUDY / name / "run.toml").read_text())
        run_toml(sub / STUDY / "rescore" / name, accepted=was["accepted"])


# --- R3-1: a repeated mutation report -------------------------------------------------


def test_a_repeated_report_is_counted_once_in_the_stage_and_in_the_gate(sub):
    """R3-1 (known finding 3). `mutate` was run twice for one unit: the stage "mutation
    analysis" and the stage "gate" sum the survivors of both reports, the row of the unit
    on the same page counts those of the newest."""
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=2)
    fixture_report(sub, f"{STUDY}/mutation/core.calc-r2.toml", survivors=2)
    now = stages(sub)
    row = unit_row(sub)
    assert "start the gate for the 2 survivors" in row.next  # the newest report
    # the report sums as well: both sources count the same two mutants twice
    assert len([s for m in report(sub).mutation for s in m["survivors"]]) == 4
    assert now["mutation analysis"].holds.startswith("2 reports, 2 survivors")
    assert now["gate"].holds.startswith("not started: 2 survivors")


# --- R3-2: the controls ----------------------------------------------------------------


def test_a_control_with_the_wrong_verdict_stops_the_study_on_the_overview(sub):
    """R3-2. The positive control is rejected. The report lists it as a deviation; the
    tutorial says that no run starts then. The overview counts "1 accepted, 2 rejected"
    and marks the next stage."""
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=False)
    run_toml(sub / STUDY / "controls" / "calc-negative", accepted=False)
    run_toml(sub / STUDY / "controls" / "other", accepted=True)
    assert report(sub).deviations == (
        "the control calc-positive is rejected, expected was accepted",
    )
    now = stages(sub)
    assert now["controls"].holds == (
        "3 scored: 1 accepted, 2 rejected. "
        "Stop: calc-positive is rejected, expected was accepted"
    )
    assert upcoming(sub) == ["controls"] and now["controls"].action == ""
    assert now["runs"].action == ""  # no run starts before this is understood


def test_a_repeated_control_keeps_its_expected_verdict_in_the_report(sub):
    """R3-3. A control that is scored twice in the browser gets the name
    ``calc-positive-r2`` (`results.free_path`). ``babregen report`` reads the expected
    verdict from the end of the name, so the second control has none, and a wrong verdict
    of it is no deviation. The first control stays in the study with its verdict."""
    from babregen_slm.ui import results

    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True)
    again = results.free_path(sub / STUDY / "controls", "calc-positive", "")
    assert again.name == "calc-positive-r2"  # the name that the step score gives
    run_toml(again, accepted=False)
    read = report(sub)
    expected = {c["name"]: c["expected"] for c in read.controls}
    assert expected == {"calc-positive": True, "calc-positive-r2": True}
    assert any("calc-positive-r2 is rejected" in d for d in read.deviations)


# --- R3-4: a cancelled run --------------------------------------------------------------


def test_a_run_directory_without_a_record_is_named_before_it_is_committed(sub):
    """R3-4 (known finding 8). A run that was cancelled in the browser leaves a directory
    without ``run.toml`` (SIGTERM, `jobs.cancel`; Ctrl-C in a terminal writes an aborted
    record). The overview and the report do not count it, both say nothing about it,
    and the commit of the machine part takes its files."""
    name_the_study(sub)
    git(sub, "add", "regen/ui.toml")
    git(sub, "commit", "-q", "-m", "name the study")
    run(sub, "core.calc-seed1-try2", accepted=True)
    left = sub / STUDY / "core.calc-seed1-try1"
    left.mkdir()
    (left / "bundle.md").write_text("the bundle\n")
    (left / "sessions.jsonl").write_text("{}\n")
    assert [r[1] for r in rows(sub)] == ["core.calc-seed1-try2"]
    assert [r["name"] for r in report(sub).runs] == ["core.calc-seed1-try2"]
    assert not [d for d in report(sub).deviations if "try1" in d]
    taken = studyfacts.study_changes(sub, STUDY)
    assert not [name for name in taken if "core.calc-seed1-try1" in name]
    with running(sub) as server:
        web = Client(server)
        web.login()
        page = text_of(web.get("/overview").body)
    # what would be right: the page names the directory that holds no record
    assert "core.calc-seed1-try1" in page


# --- R3-5, R3-6, R3-7: the reproduction -------------------------------------------------


def test_runs_that_are_not_rescored_keep_the_reproduction_open(sub):
    """R3-5. ``rescore`` was started before the last run (the link is offered from the
    first run on), or it was cancelled. The stage says "1 of 3 runs rescored", offers no
    link, and the next stage is the commit. The report says "not done" for two runs. The
    stage "runs" offers no link either, and the step rescore refuses the directory."""
    for seed in (1, 2, 3):
        run(sub, f"core.calc-seed{seed}-try1", seed, accepted=True)
    closed(sub, "core.calc-seed1-try1")
    open_runs = [r["name"] for r in report(sub).runs if r["reproduction"] == "not done"]
    assert open_runs == ["core.calc-seed2-try1", "core.calc-seed3-try1"]
    now = stages(sub, changed=5)
    assert now["reproduction"].holds == "1 of 3 runs rescored"
    assert now["runs"].action == ""
    assert now["reproduction"].action == "rescore the runs that have no copy"
    assert upcoming(sub, changed=5) == ["reproduction"]


def test_a_rescored_run_that_differs_is_said_on_the_overview(sub):
    """R3-6. The rescored copy of a run has another verdict. The report lists the
    deviation and recommends not to use the verdicts. The stage "reproduction" says
    "1 of 1 run rescored" and the commit is next."""
    run(sub, "core.calc-seed1-try1", accepted=True)
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1", accepted=False)
    assert report(sub).runs[0]["reproduction"] == "differs"
    assert "the run core.calc-seed1-try1 is not reproduced by its rescored copy" in (
        report(sub).deviations
    )
    now = stages(sub, changed=2)
    assert now["reproduction"].holds == (
        "1 of 1 run rescored. Not reproduced: core.calc-seed1-try1"
    )


def test_the_reproduction_counts_the_runs_that_can_be_rescored(sub):
    """R3-7. An aborted run has no verdict and is never rescored. With one completed and
    one aborted run, both sources agree that everything is reproduced, but the stage says
    "1 of 2 runs rescored". A score run in the place of the runs is rescored too and
    counted above the line only."""
    run(sub, "core.calc-seed1-try1", status="aborted")
    run(sub, "core.calc-seed1-try2", accepted=True)
    closed(sub, "core.calc-seed1-try2")
    assert [r["reproduction"] for r in report(sub).runs] == ["-", "reproduced"]
    assert stages(sub, 0)["reproduction"].holds == "1 of 1 run rescored"


def test_a_score_run_in_the_place_of_the_runs_is_not_a_rescored_run(sub):
    """R3-7, second half: ``rescore`` scores every ``*/run.toml`` of the study again,
    also a candidate that was scored by hand there. The overview leaves that run out of
    the runs and counts its copy as rescored: "2 of 1 run rescored"."""
    run(sub, "core.calc-seed1-try1", accepted=True)
    run_toml(sub / STUDY / "by-hand", accepted=True)  # protocol = "score"
    closed(sub, "core.calc-seed1-try1", "by-hand")
    assert [r["name"] for r in report(sub).runs] == ["core.calc-seed1-try1"]
    assert stages(sub, 0)["reproduction"].holds == "1 of 1 run rescored"


# --- R3-8: what the report calls a deviation ---------------------------------------------


def test_the_overview_says_that_the_results_name_two_base_commits(sub):
    """R3-8 (known finding 5, seen from the overview). The reader pressed the commit
    button of a result page between two runs. Each run names the commit it started from.
    The report lists "the files name 2 base commits". The overview has every record in
    its hands and says "nothing to commit"."""
    first = git(sub, "rev-parse", "HEAD")
    run(sub, "core.calc-seed1-try1", accepted=True, base={"commit": first})
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "chore(regen): record the local run")
    second = git(sub, "rev-parse", "HEAD")
    run(sub, "core.calc-seed2-try1", 2, accepted=True, base={"commit": second})
    closed(sub, "core.calc-seed1-try1", "core.calc-seed2-try1")
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "chore(regen): record the rest")
    assert [d for d in report(sub).deviations if "2 base commits" in d]
    name_the_study(sub)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "name the study")
    with running(sub) as server:
        web = Client(server)
        web.login()
        page = web.get("/overview").body
    assert study_table(page)[MACHINE][0] == "nothing to commit"
    # what would be right: the page says that the results name two base commits
    assert "2 base commits" in text_of(page)


def test_a_closed_study_without_canary_controls_and_reports_is_not_done(sub):
    """R3-9. After ``rescore`` the marks of the controls, the mutation analysis and the
    canary are switched off. A study that has runs and their copies but no canary says
    "Every stage is done. Write the report"; the report says "the runs have no canary".
    """
    run(sub, "core.calc-seed1-try1", accepted=True)
    closed(sub, "core.calc-seed1-try1")
    assert "the runs have no canary" in report(sub).deviations
    now = stages(sub, changed=0)
    # the reproduction has begun, so no stage brings the canary any more
    assert now["canary"].holds == "not run" and now["canary"].action == ""
    assert now["controls"].holds == "none scored" and now["controls"].action == ""
    assert now["mutation analysis"].holds == "no report"
    found = studyfacts.find_results(sub, STUDY)
    facts = studyfacts.study_facts(found, STUDY, sub)
    assert status.study_gaps(found, STUDY, facts) == [
        "the runs have no completed canary"
    ]
    name_the_study(sub)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "the study")
    with running(sub) as server:
        web = Client(server)
        web.login()
        page = text_of(web.get("/overview").body)
    assert "Every stage is done" not in page
    assert "The study is not whole" in page and "no completed canary" in page


# --- what holds ---------------------------------------------------------------------------


def test_the_rows_of_the_study_are_the_runs_controls_and_canaries_of_the_report(
    sub,
):
    """Sound: two canaries, an aborted run, a repeated run ("again"), a rejected run, a
    rejected control, a score run in the place of the runs, a run outside the study and a
    directory without a record: the rows of the overview and the report name the same
    runs, controls and canaries with the same verdicts."""
    run_toml(sub / STUDY / "controls" / "calc-negative")
    for name, state in (("canary", "aborted"), ("canary-r2", "completed")):
        (sub / STUDY / name).mkdir(parents=True)
        (sub / STUDY / name / "run.toml").write_text(
            f'unit = "calc"\nprotocol = "canary"\nstatus = "{state}"\n'
        )
    run(sub, "core.calc-seed1-try1", status="aborted")
    run(sub, "core.calc-seed1-try2", accepted=True)
    run(sub, "core.calc-seed1-again-try1", accepted=True)
    run(sub, "core.calc-seed2-try1", 2, accepted=False)
    run_toml(sub / STUDY / "by-hand")
    run_toml(sub / "regen" / "runs" / "elsewhere", protocol="regeneration")
    (sub / STUDY / "core.calc-seed3-try1").mkdir()
    read = report(sub)
    table = rows(sub)

    def named(part):
        return sorted(r[1] for r in table if r[0] == part)

    assert named("run") == sorted(r["name"] for r in read.runs)
    assert named("control") == sorted(c["name"] for c in read.controls)
    assert named("canary") == sorted(c["name"] for c in read.canaries)
    verdicts = {r[1]: r[3].split(": ")[1] for r in table if r[0] == "run"}
    for r in read.runs:
        said = (
            r["status"]
            if r["status"] != "completed"
            else "accepted" if r["accepted"] else "rejected"
        )
        assert verdicts[r["name"]] == said
    assert stages(sub, 0)["canary"].holds == "aborted, completed"
    assert stages(sub, 0)["runs"].holds == "4 runs: 2 accepted, 1 rejected, 1 aborted"


def test_a_stale_report_of_the_study_is_shown_in_the_row_of_its_unit(sub):
    """Sound, with a limit (see R3-13): the row of the unit marks a report of the study
    as stale when the module changed since."""
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=0)
    assert cells(unit_row(sub))["mutation"].text == "4 of 4"
    module = sub / "src" / "samplepkg" / "core" / "calc.py"
    module.write_text(module.read_text() + "\n# changed\n")
    row = unit_row(sub)
    assert cells(row)["mutation"].text == "stale: 4 of 4"
    assert "was made from another calc.py" in row.blocked
    assert row.module == UNIT


def test_the_overview_says_which_protocol_record_the_runs_name(sub):
    """R3-8, second half. The protocol record of ``regen/ui.toml`` was changed between two
    runs (the form of the start page takes any decision record at any time). The report
    lists "the runs name 2 protocol records". The section of the study names no protocol
    record at all, neither the one of the next run nor those of the runs it holds."""
    run(sub, "core.calc-seed1-try1", accepted=True, protocol_record="why-add")
    run(sub, "core.calc-seed2-try1", 2, accepted=True, protocol_record="other")
    assert [d for d in report(sub).deviations if "2 protocol records" in d]
    name_the_study(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        page = web.get("/overview").body
    study = text_of(page.split("<h2>Study ", 1)[1].split("<h2>", 1)[0])
    assert "why-add" in study and "other" in study, study[:400]
