# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: the row of a unit on the overview (`status._row`).

The first step that is not done decides the line of the unit. These tests walk the order
of the decisions and look for a state in which the row names no step although one is open,
or a step that contradicts the table of the study on the same page. A test asserts what
would be right; a test that FAILS is a finding.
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
    run,
    run_toml,
    stages,
    text_of,
    unit_row,
)

from babregen_slm.ui import status

RUNS = "regen/runs"


def canary(where) -> None:
    where.mkdir(parents=True)
    (where / "run.toml").write_text(
        'unit = "core.calc"\nprotocol = "canary"\nstatus = "completed"\n'
        'started = "2026-01-02T00:00:00Z"\n'
    )


def test_a_canary_is_no_run_of_the_unit(sub):
    """R3-15. Without a study directory the row is the only guide. After the mutation
    analysis and the canary the cell "run" says "completed" and the row names no next
    step: the canary, which judges no module, counts as the run of the unit."""
    fixture_report(sub, survivors=0)
    assert unit_row(sub, "").next == "judge a candidate or regenerate core.calc"
    canary(sub / RUNS / "2026-01-02-canary-model")
    row = unit_row(sub, "")
    assert cells(row)["run"].text == "not run", cells(row)["run"]
    assert row.next == "judge a candidate or regenerate core.calc"


def test_an_aborted_run_is_to_be_repeated(sub):
    """R3-16. The last run of the unit was aborted: the machine failed, the tutorial says
    to start the same unit and seed again. The cell says "aborted" and the row names no
    next step."""
    fixture_report(sub, survivors=0)
    run_toml(
        sub / RUNS / "2026-01-02-core.calc-model-seed1",
        protocol="regeneration", status="aborted", started="2026-01-02T00:00:00Z",
    )  # fmt: skip
    row = unit_row(sub, "")
    assert cells(row)["run"].text == "aborted"
    assert row.next != "", "an aborted run is the last word of the row"


def test_a_copy_of_a_run_does_not_hide_the_rejected_run_of_the_unit(sub):
    """R3-17. The row takes the newest ``run.toml`` of the unit anywhere below regen/runs/:
    a control, a rescored copy and a candidate scored by hand count like a run. After
    ``rescore`` the newest record is the copy of the last run in the order of the names.
    The row then says "run: accepted, coding: none needed" while the table of the study
    on the same page says that a rejected run waits for the coding."""
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=0)
    run(sub, "core.calc-seed1-try1", 1, accepted=False, started="2026-01-02T10:00:00Z")
    run(sub, "core.calc-seed2-try1", 2, accepted=True, started="2026-01-02T11:00:00Z")
    for seed, verdict in ((1, False), (2, True)):
        run_toml(
            sub / STUDY / "rescore" / f"core.calc-seed{seed}-try1",
            accepted=verdict, started=f"2026-01-02T12:00:0{seed}Z",
        )  # fmt: skip
    assert stages(sub, 0)["coding"].holds.startswith("not started: 1 rejected run")
    row = unit_row(sub)
    assert (cells(row)["run"].text, cells(row)["coding"].text) != (
        "accepted",
        "none needed",
    ), "the row of the unit contradicts the stage coding of the study"


def test_the_reason_of_a_stale_report_is_shown_with_a_study_too(sub):
    """R3-18. With a study directory the overview drops the line "next: ..." of a unit
    whose step is one of the study (`routes._unit_rows`), and with it the reason. A report
    of the study that is stale (the module changed, or ``dirty = true``, which the report
    lists as a deviation) shows as the badge "stale: 2 of 4" and nothing says why."""
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=2, dirty=True)
    row = unit_row(sub)
    assert "uncommitted changes" in row.blocked  # the status knows the reason
    with running(sub) as server:
        web = Client(server)
        web.login()
        bare = text_of(web.get("/").body)
        name_the_study(sub)
        named = text_of(web.get("/").body)
    assert "stale: 2 of 4" in named
    assert "uncommitted changes" not in bare  # without a study the report is not found
    assert "uncommitted changes" in named


def test_a_gate_of_an_older_report_does_not_answer_for_new_survivors(sub):
    """R3-19. The row takes the last gate that names the unit, whatever report it was
    started for. A complete gate of an earlier report (the archive of an earlier study)
    and a new report with survivors: the cell says "complete" and the row goes on to the
    run. The same holds for a complete coding of an earlier rejected run."""
    fixture_report(sub, survivors=3)
    old = status.ReviewDir(
        "gate", "regen/runs/2025-old/gate", (UNIT,), "complete", "nothing",
        facts=("2 survivors",),
    )  # fmt: skip
    row = unit_row(sub, "", reviews=(old,))
    assert cells(row)["mutation"].text == "1 of 4"
    assert cells(row)["gate"].text == "of another report"
    assert "the gate for the 3 survivors of core.calc is made in a study" in row.next
    assert "complete for 2 survivors" in row.blocked
    row = unit_row(sub, reviews=(old,))  # with a study that has no gate
    assert row.next == "prepare the gate for the 3 survivors of core.calc"
    assert "complete for 2 survivors" in row.blocked


def test_runs_without_a_time_keep_the_order_of_their_names(sub):
    """Sound, with a limit: two runs with the same or no ``started`` are ordered by their
    path (`os.walk` with sorted names, a stable sort), so the row does not change between
    two loads of the page."""
    fixture_report(sub, survivors=0)
    run_toml(sub / RUNS / "a-first", protocol="regeneration", accepted=False)
    run_toml(sub / RUNS / "b-second", protocol="regeneration", accepted=True)
    seen = {cells(unit_row(sub, ""))["run"].text for _ in range(5)}
    assert seen == {"accepted"}


def test_the_report_of_the_study_wins_over_one_outside(sub):
    """Sound: with a study the row shows the newest report of the study, also when a
    report outside it has a later date in its name."""
    fixture_report(
        sub, "regen/runs/mutate/2099-01-01-core.calc-abcdef123456.toml", survivors=1
    )
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=3)
    fixture_report(sub, f"{STUDY}/mutation/core.calc-r2.toml", survivors=2)
    assert cells(unit_row(sub))["mutation"].text == "2 of 4"
    assert cells(unit_row(sub, ""))["mutation"].text == "3 of 4"


def test_the_row_links_the_coding_of_the_study_and_not_the_practice(sub):
    """R3-19, second half. With a coding of the study and a practice coding below
    ``<study>/practice/coding`` (the place that the tutorial gives it), the row of the unit
    takes the last coding directory in the order of the paths, which is the practice."""
    from babregen.review import coding

    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=0)
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run(
        sub, "core.calc-seed1-try1", accepted=False,
        started="2026-01-02T10:00:00Z", base=base,
    )  # fmt: skip
    run_toml(
        sub / STUDY / "controls" / "calc-negative",
        started="2026-01-01T10:00:00Z", base=base,
    )  # fmt: skip
    coding.start(sub, sub / STUDY / "coding", [sub / STUDY / "core.calc-seed1-try1"])
    coding.start(
        sub,
        sub / STUDY / "practice" / "coding",
        [sub / STUDY / "controls" / "calc-negative"],
    )
    row = unit_row(sub)
    assert row.next.startswith("coding: ")
    assert row.review == status.review_id(
        "coding", f"{STUDY}/coding"
    ), "the row of the unit opens the practice coding"


def test_a_complete_gate_that_left_out_a_report_is_not_the_end_of_the_gate(sub):
    """R3-28. The gate of the study was made in a terminal for one of two reports with
    survivors. When that gate is
    complete, the stage says "complete" and offers nothing; a second gate is refused in
    the study. The report lists the survivors of the other report as a deviation. The
    stage does not compare the survivors of the gate with those of the study."""
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=2)
    other = fixture_report(sub, f"{STUDY}/mutation/other.toml", survivors=1)
    other.write_text(other.read_text().replace(UNIT, "samplepkg.core.other"))
    found = studyfacts.find_results(sub, STUDY)
    done = status.ReviewDir(
        "gate", f"{STUDY}/gate", (UNIT,), "complete", "nothing", facts=("2 survivors",)
    )
    gate = {s.name: s for s in status.study_stages(found, STUDY, (done,), 0)}["gate"]
    assert "3 survivors" in stages(sub, 0)["mutation analysis"].holds
    assert gate.holds != "complete", "3 mutants survived, the gate rated 2"
