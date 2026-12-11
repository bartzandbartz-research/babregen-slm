# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: the mark "here" and the links of the study table.

The reader of the page "Study" is not meant to follow
"start the gate" and "start the coding". These tests say what each link does in each
state. A test asserts what would be right; a test that FAILS is a finding.
"""

from __future__ import annotations

import re

from conftest import git
from ui_client import Client, running
from ui_longhelp import finish, fixture_report, job_id
from ui_study_help import (
    STUDY,
    name_the_study,
    report,
    run,
    run_toml,
    stages,
    study_table,
    text_of,
    upcoming,
)

from babregen_slm.ui import status

MACHINE = "commit of the machine part"


def machine_part(sub, rejected_run: bool = False, survivors: int = 2) -> None:
    """A closed machine part as the tutorial leaves it: two controls, of which the negative
    one is rejected as expected, a report, a canary, two runs and their copies; committed.
    """
    head = git(sub, "rev-parse", "HEAD")
    base = {"commit": head}
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True, base=base)
    run_toml(sub / STUDY / "controls" / "calc-negative", accepted=False, base=base)
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=survivors)
    (sub / STUDY / "canary").mkdir(parents=True)
    (sub / STUDY / "canary" / "run.toml").write_text(
        'unit = "calc"\nprotocol = "canary"\nstatus = "completed"\n'
    )
    run(sub, "core.calc-seed1-try1", 1, accepted=True, base=base)
    run(sub, "core.calc-seed2-try1", 2, accepted=not rejected_run, base=base)
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1", accepted=True)
    run_toml(
        sub / STUDY / "rescore" / "core.calc-seed2-try1", accepted=not rejected_run
    )
    name_the_study(sub)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "chore(regen): the machine part")


def overview(web) -> str:
    reply = web.get("/overview")
    assert reply.status == 200, reply.body
    return reply.body


# --- the link "start the gate" (known finding 1) ---------------------------------------


def test_the_next_stage_after_the_commit_is_not_a_link_that_ends_in_a_terminal(
    sub,
):
    """R3-10 (known finding 1). After the commit of the machine part the mark "here" is on
    the gate, and its one link is "start the gate" (step gate-start). The step after it
    (the first proposal, assign, seal) has no button, and the tutorial says: do not follow
    the link. The table does not say that the gate is started and carried on by an
    operator in a terminal."""
    machine_part(sub)
    assert upcoming(sub) == ["gate"]
    gate = stages(sub)["gate"]
    assert (gate.holds, gate.action, gate.href) == ("not started: 2 survivors", "", "")
    # the stage carries the command of the operator and no link
    assert gate.command == (
        f"uv run babregen gate start {STUDY}/gate {STUDY}/mutation/core.calc.toml"
    )
    assert re.search("operator.*terminal", status.START_NOTE)


def test_what_start_the_gate_does_and_what_the_overview_says_then(sub):
    """R3-10, recorded (this test passes; it says what happens today). The link it writes ``<study>/gate`` (gate.toml, two briefs,
    .gitignore), offers a commit button for them, and from then on the overview reloads
    itself every ten seconds and the row of the gate links a page without a button."""
    machine_part(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        form = web.get("/step/gate-start").body
        assert f"{STUDY}/mutation/core.calc.toml" in form
        job = job_id(
            web.post(
                "/step/gate-start", {"reports": f"{STUDY}/mutation/core.calc.toml"}
            )
        )
        done = finish(web, job)
        result = web.get(f"/jobs/{job}").body
        page = overview(web)
        gate_page = web.get(study_table(page)["gate here"][1]).body
    assert done.exit_class == "ok"
    assert sorted(p.name for p in (sub / STUDY / "gate").iterdir()) == [
        ".gitignore",
        "BRIEF-first.md",
        "BRIEF-second.md",
        "gate.toml",
        "sealed",
    ]
    assert "<h2>Commit</h2>" in result  # the start can be committed apart from the seal
    assert study_table(page)["gate here"][0] == (
        "started, next: waiting for the operator: the first agent writes its proposal"
    )
    assert 'data-refresh="10"' in page
    assert report(sub).gate == "open"
    # the page of the gate: no form, one link to a step, which only reads
    assert "<form" not in gate_page.split("<main>", 1)[1].split("</main>")[0]
    assert re.findall(r'href="(/step/[a-z-]+)', gate_page) == ["/step/gate-check"]


def test_the_gate_can_be_started_while_the_runs_are_made(sub):
    """R3-11. "start the gate" is offered from the first report with a survivor on, before
    the canary and the runs. A gate that is started there keeps the overview reloading
    every ten seconds for the rest of the machine part (hours), because it waits for the
    operator, and the mark "here" stays on the runs."""
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=2)
    name_the_study(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        before = overview(web)
        offered = study_table(before)["gate"][1]
        assert 'data-refresh="0"' in before
        # what would be right: no start of the gate before the machine part is committed
        assert offered == "", "the gate is offered before the canary and the runs"


# --- the link "start the coding" (known finding 4) --------------------------------------


def test_only_controls_are_rejected_then_nothing_writes_the_coding_of_the_study(
    sub,
):
    """R3-12 (known finding 4). No run was rejected; the negative control was, as it must
    be. The stage says "none needed ... (1 rejected control can be coded for practice)"
    and offers "start the coding". The step writes ``<study>/coding``, the one place that
    ``babregen report`` reads as the coding of the study."""
    machine_part(sub, survivors=0)
    assert upcoming(sub) == []  # the page says: every stage is done
    coding = stages(sub)["coding"]
    assert (coding.holds, coding.action) == ("none needed: no run was rejected", "")
    assert report(sub).coding == "not done"
    with running(sub) as server:
        web = Client(server)
        web.login()
        refused = web.post(
            "/step/coding-start", {"runs": f"{STUDY}/controls/calc-negative"}
        )
    # a control is no run: the coding of the study does not take it
    assert refused.status == 400, refused.status
    assert not (sub / STUDY / "coding" / "coding.toml").exists()


def test_after_the_practice_the_overview_leads_into_it_as_a_stage_of_the_study(
    sub,
):
    """R3-12, what follows: with ``<study>/coding`` on disk the stage "coding" carries the
    mark "here", and the report calls the coding of the study "open"."""
    from babregen.review import coding as engine

    machine_part(sub, survivors=0)
    engine.start(
        sub, sub / STUDY / "coding", [sub / STUDY / "controls" / "calc-negative"]
    )
    assert report(sub).coding == "open"
    assert upcoming(sub) == ["coding"]  # recorded: this is what happens today


def test_the_coding_of_a_study_counts_and_lists_its_rejected_runs_only(sub):
    """R3-13. One run was rejected. The stage says "not started: 2 rejected runs or
    controls", and the form of the step lists the control beside the run. A reader who
    ticks what the stage counts puts a control among the coded runs of the study. The
    terminal path names the runs only (``$A/*-try*``)."""
    machine_part(sub, rejected_run=True, survivors=0)
    assert upcoming(sub) == ["coding"]
    assert [r["name"] for r in report(sub).runs if r["accepted"] is False] == [
        "core.calc-seed2-try1"
    ]
    with running(sub) as server:
        web = Client(server)
        web.login()
        form = web.get("/step/coding-start").body
    listed = re.findall(r'name="runs" value="([^"]+)"', form)
    assert stages(sub)["coding"].holds == "not started: 1 rejected run"
    assert listed == [f"{STUDY}/core.calc-seed2-try1"]


# --- which stage is next ------------------------------------------------------------------


def test_exactly_one_stage_is_marked_or_none(sub):
    """Sound: in every state that this file builds at most one stage carries the mark."""
    seen = []
    seen.append(upcoming(sub, 0))
    run_toml(sub / STUDY / "controls" / "calc-negative")
    seen.append(upcoming(sub, 3))
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=1)
    seen.append(upcoming(sub, 3))
    (sub / STUDY / "canary").mkdir()
    (sub / STUDY / "canary" / "run.toml").write_text(
        'unit = "calc"\nprotocol = "canary"\nstatus = "completed"\n'
    )
    seen.append(upcoming(sub, 3))
    run(sub, "core.calc-seed1-try1", accepted=False)
    seen.append(upcoming(sub, 3))
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1", accepted=False)
    seen.append(upcoming(sub, 3))
    seen.append(upcoming(sub, 0))
    assert seen == [
        ["controls"],
        ["mutation analysis"],
        ["canary"],
        ["runs"],
        ["runs"],
        [MACHINE],
        ["gate"],
    ]


def test_a_gate_outside_the_study_is_not_the_gate_of_the_study(sub):
    """Sound: a gate elsewhere below regen/runs/ does not close the stage of the study;
    the report reads ``<study>/gate`` and nothing else, and so does the stage."""
    from babregen import load_spec
    from babregen.review import gate

    machine_part(sub)
    gate.start(
        load_spec(sub),
        sub / "regen" / "runs" / "gate" / "elsewhere",
        [sub / STUDY / "mutation" / "core.calc.toml"],
    )
    assert report(sub).gate == "not done"
    assert stages(sub, 0)["gate"].holds == "not started: 2 survivors"


def test_nothing_rejected_and_no_survivor_ends_the_table_with_the_report(sub):
    """Sound: no survivor, nothing rejected, everything committed: no stage is marked and
    the page names the command of the report."""
    head = {"commit": git(sub, "rev-parse", "HEAD")}
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True, base=head)
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=0)
    (sub / STUDY / "canary").mkdir()
    (sub / STUDY / "canary" / "run.toml").write_text(
        'unit = "calc"\nprotocol = "canary"\nstatus = "completed"\n'
    )
    run(sub, "core.calc-seed1-try1", accepted=True, base=head)
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1", accepted=True)
    name_the_study(sub)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "the machine part")
    with running(sub) as server:
        web = Client(server)
        web.login()
        page = overview(web)
    table = study_table(page)
    assert table["gate"] == ("none needed: no mutant survived", "")
    assert table["coding"] == ("none needed: no run was rejected", "")
    assert (
        "Write the report on the page Study, or in a terminal: uv run babregen report"
        in (text_of(page))
    )
