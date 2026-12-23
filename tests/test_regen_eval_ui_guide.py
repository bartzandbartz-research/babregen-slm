# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Evaluations of `babregen_slm.ui.guide`: the one next action of a study.

One test per state of a study. Each builds the state from fixture files and says what the
action is, who takes it, and where its link or its command leads.
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
from urllib.parse import parse_qs, urlsplit

import pytest
from babregen import load_spec, studyfacts, studyplan
from babregen._tools import ConfigurationError
from conftest import git
from ui_longhelp import fixture_report
from ui_study_help import STUDY, UNIT, run, run_toml

from babregen_slm.ui import agents, config, guide, status
from babregen_slm.ui.jobs import Job

pytestmark = pytest.mark.regen

PLAN = studyplan.StudyPlan(
    controls=(
        studyplan.Control("calc-positive", UNIT, "accepted"),
        studyplan.Control("calc-negative", UNIT, "rejected"),
    ),
    units=(UNIT,),
    seeds=(1, 2),
    mutate_timeout=10,
    attempts=3,
    tries=3,
    generator=studyplan.Generator("m", "0" * 64, 4096, "chatml", "off"),
)
SET = config.MachineConfig()


def act(sub, plan=PLAN, machine=SET, running=None, changed=None) -> guide.Action:
    ui = studyplan.UiConfig(protocol="why-add", study="study", plan=plan)
    spec = load_spec(sub)
    found = studyfacts.find_results(sub, STUDY)
    reviews = status.review_dirs(spec, found)
    if changed is None:
        changed = len(studyfacts.study_changes(sub, STUDY))
    return guide.next_action(sub, spec, ui, machine, found, reviews, changed, running)


def query(action: guide.Action) -> tuple[str, dict[str, str]]:
    parts = urlsplit(action.href)
    return parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}


def candidates(sub) -> None:
    place = sub / STUDY / "controls" / "candidates"
    place.mkdir(parents=True)
    for name in ("calc-positive", "calc-negative"):
        (place / f"{name}.py").write_text("def add(a, b):\n    return a + b\n")


def controls(sub, negative: bool = False) -> None:
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    candidates(sub)
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True, base=base)
    run_toml(sub / STUDY / "controls" / "calc-negative", accepted=negative, base=base)


def mutated(sub) -> None:
    controls(sub)
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=2)


def canary(sub) -> None:
    mutated(sub)
    (sub / STUDY / "canary").mkdir(parents=True)
    (sub / STUDY / "canary" / "run.toml").write_text(
        'unit = "calc"\nprotocol = "canary"\nstatus = "completed"\n'
    )


def runs(sub, second: bool = True) -> None:
    canary(sub)
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run(sub, "core.calc-seed1-try1", 1, accepted=True, base=base)
    run(sub, "core.calc-seed2-try1", 2, accepted=second, base=base)


def rescored(sub, second: bool = True) -> None:
    runs(sub, second)
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1", accepted=True)
    run_toml(sub / STUDY / "rescore" / "core.calc-seed2-try1", accepted=second)


def committed(sub, second: bool = True) -> None:
    rescored(sub, second)
    studyplan.write_ui(sub, studyplan.UiConfig(study="study"))
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "chore(regen): the machine part")


def test_there_is_exactly_one_action_and_its_words_are_known(sub):
    action = act(sub)
    assert action.who in guide.WHO
    assert action.title and action.text


WITH_SETUP = dataclasses.replace(PLAN, setup=studyplan.SETUP_FILES)


def setup_files(sub, *names: str) -> None:
    (sub / STUDY / "setup").mkdir(parents=True, exist_ok=True)
    for name in names:
        # a log of the test suite counts only if it ends with passed tests only
        text = "2 passed in 0.01s\n" if name == "pytest.log" else "x\n"
        (sub / STUDY / "setup" / name).write_text(text)


def test_the_files_of_the_setup_come_before_the_first_control(sub):
    action = act(sub, plan=WITH_SETUP)
    assert action.state == "setup" and action.who == "browser"
    assert (
        action.href == "/study/setup" and action.label == "write the files of the setup"
    )
    assert action.title == "write the 2 files of the setup"
    assert f"{STUDY}/setup/model-sha256.txt, {STUDY}/setup/pytest.log" in action.text
    assert not action.command  # no listing for a terminal: the buttons write the files
    setup_files(sub, "pytest.log")
    one = act(sub, plan=WITH_SETUP)
    assert one.title == "write the setup file model-sha256.txt"
    setup_files(sub, "model-sha256.txt")
    # the files are there: the hash of the setup is compared with the plan, then the candidates
    assert act(sub, plan=WITH_SETUP).state in ("setup-hash", "candidate")
    assert act(sub).state in (
        "setup-hash",
        "candidate",
    )  # a plan without the key asks for no file


def test_a_study_that_has_begun_is_not_asked_for_its_setup_files(sub):
    canary(sub)
    assert act(sub, plan=WITH_SETUP).state == "runs"


def test_no_candidate_of_a_control_is_written_in_a_terminal(sub):
    action = act(sub)
    assert action.state == "candidate" and action.who == "terminal"
    assert action.title == "write the 2 candidates of controls that are missing"
    for name in ("calc-positive", "calc-negative"):
        assert f"{STUDY}/controls/candidates/{name}.py" in action.text
    assert guide.CANDIDATE_NOTE in action.text
    assert not action.href


def test_one_missing_candidate_is_named_with_its_control(sub):
    place = sub / STUDY / "controls" / "candidates"
    place.mkdir(parents=True)
    (place / "calc-positive.py").write_text("def add(a, b):\n    return a + b\n")
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True, base=base)
    action = act(sub)
    assert action.state == "candidate"
    assert action.title == "write the candidate of the control calc-negative (2 of 2)"
    assert f"{STUDY}/controls/candidates/calc-negative.py" in action.text
    assert "calc-positive.py" not in action.text


SOURCED = dataclasses.replace(
    PLAN,
    controls=(
        studyplan.Control("calc-positive", UNIT, "accepted", "module"),
        studyplan.Control("calc-negative", UNIT, "rejected", "docstring"),
    ),
)
MODULE = "src/samplepkg/core/calc.py"
DOCSTRING = (
    "import ast, sys; d = ast.get_docstring(ast.parse(open(sys.argv[1]).read())); "
    "open(sys.argv[2], 'w').write(chr(34) * 3 + d + chr(34) * 3 + chr(10))"
)


def documented(sub) -> None:
    """The module of the unit with a docstring, committed."""
    (sub / MODULE).write_text(
        '"""Sums.\n\n    The sum of two numbers.\n"""\n\n\ndef add(a, b):\n    return a + b\n'
    )
    git(sub, "commit", "-q", "-am", "docs: say what the module is")


def test_a_candidate_with_a_source_is_made_in_the_browser(sub):
    action = act(sub, plan=SOURCED)
    assert action.state == "candidate" and action.who == "browser"
    assert action.title == "make the 2 candidates of controls that are missing"
    assert action.href == guide.CANDIDATES_HREF == "/study/candidates"
    assert f"the module of {UNIT} as HEAD holds it" in action.text
    assert f"the docstring of {UNIT} alone" in action.text
    assert guide.MADE_NOTE in action.text


def test_a_candidate_without_a_source_stays_an_action_for_a_terminal(sub):
    mixed = dataclasses.replace(PLAN, controls=(SOURCED.controls[0], PLAN.controls[1]))
    first = act(sub, plan=mixed)
    assert first.who == "browser"
    assert first.title == "make the candidate of the control calc-positive"
    guide.write_candidates(sub, load_spec(sub), STUDY, [mixed.controls[0]])
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True, base=base)
    second = act(sub, plan=mixed)
    assert second.who == "terminal" and not second.href
    assert second.title == "write the candidate of the control calc-negative (2 of 2)"


def test_a_made_candidate_is_the_file_that_the_listing_of_a_terminal_writes(sub):
    """The module as ``git show`` prints it at HEAD, and its docstring as the listing of
    the tutorial cuts it out; a change of the working tree is not part of either."""
    documented(sub)
    committed = (sub / MODULE).read_bytes()
    (sub / MODULE).write_text("def add(a, b):\n    return 0\n")
    made = guide.write_candidates(sub, load_spec(sub), STUDY, list(SOURCED.controls))
    place = f"{STUDY}/controls/candidates"
    assert made == [f"{place}/calc-positive.py", f"{place}/calc-negative.py"]
    assert (sub / made[0]).read_bytes() == committed
    by_hand = sub / "by-hand.py"
    subprocess.run(
        [sys.executable, "-c", DOCSTRING, str(sub / made[0]), str(by_hand)], check=True
    )
    assert (sub / made[1]).read_bytes() == by_hand.read_bytes()
    assert (sub / made[1]).read_text().startswith('"""Sums.')


def test_no_candidate_is_replaced_and_none_is_written_if_one_cannot_be_made(sub):
    spec = load_spec(sub)
    (sub / MODULE).write_text("def add(a, b):\n    return a + b\n")
    git(sub, "commit", "-q", "-am", "refactor: no docstring")
    with pytest.raises(ConfigurationError, match="has no docstring"):
        guide.write_candidates(sub, spec, STUDY, list(SOURCED.controls))
    assert not (sub / STUDY / "controls" / "candidates").exists()
    guide.write_candidates(sub, spec, STUDY, [SOURCED.controls[0]])
    with pytest.raises(ConfigurationError, match="exists and is not replaced"):
        guide.write_candidates(sub, spec, STUDY, [SOURCED.controls[0]])
    with pytest.raises(ConfigurationError, match="names no source"):
        guide.candidate_text(sub, spec, PLAN.controls[0])


def test_a_control_may_be_a_tracked_file_of_the_project(sub):
    (sub / "candidates").mkdir()
    (sub / "candidates" / "calc-positive.py").write_text(
        "def add(a, b):\n    return 0\n"
    )
    git(sub, "add", "candidates")
    action = act(sub)
    assert action.state == "controls"
    assert query(action)[1]["candidate"] == "candidates/calc-positive.py"


def test_the_next_control_is_named_with_its_count_and_its_expectation(sub):
    candidates(sub)
    first = act(sub)
    assert first.title == "score the control calc-positive (1 of 2)"
    assert first.who == "browser" and "Expected: accepted" in first.text
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True, base=base)
    second = act(sub)
    assert second.title == "score the control calc-negative (2 of 2)"
    assert "Expected: rejected" in second.text
    assert query(second) == (
        "/step/score",
        {
            "unit": UNIT,
            "candidate": f"{STUDY}/controls/candidates/calc-negative.py",
            "base": "HEAD",
        },
    )


def test_a_control_against_its_expectation_stops_the_study(sub):
    controls(sub, negative=True)
    action = act(sub)
    assert action.state == "control-wrong" and action.lead == "Stop"
    assert action.who == "nobody" and not action.href and not action.command
    assert "calc-negative is accepted, expected was rejected" in action.title
    assert "No run starts" in action.text


def test_the_mutation_analysis_names_the_unit_and_the_limit_of_the_plan(sub):
    controls(sub)
    action = act(sub)
    assert action.title == f"run the mutation analysis of {UNIT} (1 of 1)"
    assert "10 seconds" in action.text
    assert query(action) == ("/step/mutate", {"unit": UNIT})


def test_the_canary_comes_before_the_first_run(sub):
    mutated(sub)
    action = act(sub)
    assert action.state == "canary" and action.title == "run the canary"
    path, values = query(action)
    assert path == "/step/run" and values["canary"] == "on"


def test_a_plan_without_a_generator_stops_before_the_canary_and_not_before_the_controls(
    sub,
):
    """The study of 2026-12-11 stopped after the mutation analysis and sent the person
    to a settings page for values that the plan names. Now the plan is the only source:
    a plan without the table says which table is missing and the command that writes it.
    """
    bare = dataclasses.replace(PLAN, generator=None)
    assert act(sub, plan=bare).state == "candidate"
    mutated(sub)
    action = act(sub, plan=bare)
    assert (
        action.state == "generator"
        and action.lead == "Stop"
        and action.who == "terminal"
    )
    assert action.title == "write the table [plan.generator] of regen/ui.toml"
    assert "regen/ui.toml has no table [plan.generator]" in action.text
    assert (
        "babregen plan FILE" in action.text and action.command == "babregen plan FILE"
    )
    assert not action.href
    # a table that leaves a value open names the keys that are open
    half = dataclasses.replace(PLAN, generator=studyplan.Generator("m", "0" * 64, 4096))
    action = act(sub, plan=half)
    assert action.state == "generator" and action.title.startswith("complete the table")
    assert "leaves template, reasoning open" in action.text


def test_the_next_run_is_named_with_its_unit_and_its_seed(sub):
    canary(sub)
    first = act(sub)
    assert first.title == f"start run 1 of 2: {UNIT}, seed 1"
    assert query(first) == ("/step/run", {"unit": UNIT, "seed": "1"})
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run(sub, "core.calc-seed1-try1", 1, accepted=True, base=base)
    second = act(sub)
    assert second.title == f"start run 2 of 2: {UNIT}, seed 2"
    assert query(second)[1]["seed"] == "2"


GENERATOR = {
    "model": "m",
    "model_sha256": "0" * 64,
    "context_length": 4096,
    "endpoint": "http://127.0.0.1:1234/v1/completions",
    "reasoning": "off: empty think block prefilled",
    "template": "chatml",
    "temperature": 0.7,
    "top_p": 0.8,
    "top_k": 20,
}


def recorded_canary(sub, name="canary", **change) -> None:
    """A canary as ``babregen run`` records it, with the table of its generator."""
    mutated(sub) if name == "canary" else None
    where = sub / STUDY / name
    where.mkdir(parents=True)
    table = "".join(f"{k} = {v!r}\n" for k, v in (GENERATOR | change).items())
    (where / "run.toml").write_text(
        'unit = "calc"\nprotocol = "canary"\nstatus = "completed"\n\n[generator]\n'
        + table.replace("'", '"')
    )


def test_the_first_run_shows_what_the_canary_recorded(sub):
    """The values were typed and no page showed what a run really passes to the model
    server: the canary records it, and nobody was shown its record before run 1 (study
    of 2026-12-11)."""
    recorded_canary(sub)
    first = act(sub)
    assert first.state == "runs" and first.title.startswith("start run 1 of 2")
    for said in (
        "The canary recorded",
        "model m",
        "context length 4096",
        "template chatml",
        "reasoning off",
        "temperature 0.7",
        "top-p 0.8",
        "top-k 20",
        "The interface compared the model, the hash, the context length, the template",
        "found no difference",
        "A sampling value that the plan names (temperature, top-p, top-k) is compared",
        "A sampling value that the plan leaves open is the default of babregen run",
    ):
        assert said in first.text, (said, first.text)
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run(sub, "core.calc-seed1-try1", 1, accepted=True, base=base)
    assert "The canary recorded" not in act(sub).text


def test_a_plan_that_differs_from_the_canary_asks_for_a_new_canary(sub):
    recorded_canary(sub, template="qwen4", context_length=8192)
    action = act(sub)
    assert action.state == "canary-differs" and action.lead == "Next"
    assert "template: the canary has qwen4, the plan has chatml" in action.text
    assert "context length: the canary has 8192, the plan has 4096" in action.text
    path, values = query(action)
    assert path == "/step/run" and values["canary"] == "on"
    # the newest completed canary is the one that counts
    recorded_canary(sub, "canary-r2")
    assert act(sub).state == "runs"


def test_a_plan_that_changes_after_a_run_stops_the_study(sub):
    recorded_canary(
        sub, reasoning="on: think block opened, the answer follows </think>"
    )
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run(sub, "core.calc-seed1-try1", 1, accepted=True, base=base)
    action = act(sub)
    assert action.state == "canary-differs" and action.lead == "Stop"
    assert not action.href
    assert "reasoning: the canary has on, the plan has off" in action.text
    assert "deviation" in action.text


@pytest.mark.parametrize("why", status.STOP_CLASSES)
def test_a_stop_class_stops_the_runs_and_offers_no_second_try(sub, why):
    """The page offered "start run 1 of 2 again" after any aborted try, and the form of
    the step then refused it: after a wrong model, an egress or an internal error there
    was no way on that the page named (study walk of 2026-12-11)."""
    canary(sub)
    run(sub, "core.calc-seed1-try1", 1, status="aborted", abort_class=why)
    action = act(sub)
    assert action.state == "stopped" and action.lead == "Stop"
    assert action.who == "nobody" and not action.href and not action.also
    assert f"run 1 of 2 was aborted with the class {why}" in action.title
    assert "core.calc-seed1-try1" in action.text
    assert "deviation" in action.text


def test_a_stop_class_stops_the_repetition_as_well(sub):
    plan = studyplan.StudyPlan(
        PLAN.controls, PLAN.units, PLAN.seeds, 10, 3, 3, repetitions=((UNIT, 1),),
        generator=PLAN.generator,
    )  # fmt: skip
    runs(sub)
    run(
        sub,
        "core.calc-seed1-again-try1",
        1,
        status="aborted",
        abort_class="model_mismatch",
    )
    action = act(sub, plan)
    assert action.state == "stopped" and not action.href


def test_the_tries_of_the_plan_end_the_second_tries(sub):
    canary(sub)
    for k in (1, 2, 3):
        run(sub, f"core.calc-seed1-try{k}", 1, status="aborted", abort_class="network")
    action = act(sub)
    assert action.state == "stopped" and action.lead == "Stop" and not action.href
    assert "3 tries" in action.title


def test_an_aborted_run_is_taken_again_with_the_same_unit_and_seed(sub):
    canary(sub)
    run(sub, "core.calc-seed1-try1", 1, status="aborted", abort_class="network")
    action = act(sub)
    assert action.state == "aborted"
    assert action.title == f"start run 1 of 2 again: {UNIT}, seed 1, as try 2"
    assert "aborted (network)" in action.text and "not the model" in action.text
    assert query(action) == ("/step/run", {"unit": UNIT, "seed": "1"})


def test_a_repetition_of_the_plan_is_the_run_after_the_last_planned_run(sub):
    """Clause (8) of the protocol of the tutorial repeats seed 1 of one unit. The plan
    could not name it, so the page said "10 of 10" and led on to the reproduction."""
    plan = dataclasses.replace(PLAN, repetitions=((UNIT, 1),))
    canary(sub)
    assert act(sub, plan).title == f"start run 1 of 3: {UNIT}, seed 1"
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run(sub, "core.calc-seed1-try1", 1, accepted=True, base=base)
    run(sub, "core.calc-seed2-try1", 2, accepted=True, base=base)
    action = act(sub, plan)
    assert action.state == "repetition"
    assert action.title == f"start run 3 of 3: the repetition of {UNIT}, seed 1"
    assert query(action) == ("/step/run", {"unit": UNIT, "seed": "1", "again": "on"})
    assert action.text == guide.REPEATS and action.also == ()
    # an aborted try of the repetition is taken again, and counts as no result
    run(sub, "core.calc-seed1-again-try1", 1, status="aborted", abort_class="network")
    aborted = act(sub, plan)
    assert aborted.title.endswith(f"the repetition of {UNIT}, seed 1, as try 2")
    assert "aborted" in aborted.text
    run(sub, "core.calc-seed1-again-try2", 1, accepted=True, base=base)
    done = act(sub, plan)
    assert done.state == "reproduction"
    # the plan led to its repetition: the second link of the reproduction is not needed
    assert done.also == ()
    # without a repetition in the plan the page offers the link, as before
    assert act(sub).also == (guide.REPETITION,)


def test_a_repetition_alone_is_no_first_run_of_its_unit_and_seed(sub):
    plan = dataclasses.replace(PLAN, repetitions=((UNIT, 1),))
    canary(sub)
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run(sub, "core.calc-seed1-again-try1", 1, accepted=True, base=base)
    assert act(sub, plan).title == f"start run 1 of 3: {UNIT}, seed 1"


def test_a_running_step_is_the_action_and_nothing_else_is_offered(sub):
    canary(sub)
    job = Job("20261206-000000-aaaaaa", "run", "run: calc, seed 1", {}, "now")
    action = act(sub, running=job)
    assert (action.state, action.lead, action.who) == ("running", "Running", "wait")
    assert action.title == "run: calc, seed 1"
    assert action.href == f"/jobs/{job.id}"


def test_after_the_last_run_the_candidates_are_scored_again(sub):
    runs(sub)
    action = act(sub)
    assert action.state == "reproduction"
    assert action.title == "score every final candidate again"
    assert action.href == "/step/rescore"


def test_a_partial_reproduction_goes_on_where_it_stopped(sub):
    runs(sub)
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1", accepted=True)
    action = act(sub)
    assert action.state == "reproduction"
    assert action.title == "score the 1 run again that have no copy yet"


def test_the_machine_part_is_committed_once_after_the_check(sub):
    rescored(sub)
    action = act(sub)
    assert action.state == "commit" and action.href == "/study/commit"
    assert action.title.startswith("commit the machine part, ")
    assert action.also == (("check the records first", "/step/check"),)


def proposer(
    sub, tmp_path, monkeypatch, approved: bool = True, role: str = "gate-propose"
) -> None:
    """``regen/agents.toml`` with the proposer of `role`, approved in a terminal."""
    home = tmp_path / "config-home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    (sub / "regen" / "agents.toml").write_text(
        f'format = 1\n\n[[agent]]\nrole = "{role}"\n'
        f'argv = ["{sys.executable}", "propose.py", "{{pass}}", "{{dir}}", "--model", "{{model}}"]\n'
        "timeout_s = 60\n",
        encoding="utf-8",
    )
    if approved:
        assert (
            agents.approve(
                sub, ask=lambda q: "y", out=lambda t: None, is_terminal=lambda: True
            )
            == 1
        )


def test_survivors_are_prepared_by_one_press_of_a_button(sub, tmp_path, monkeypatch):
    committed(sub)
    proposer(sub, tmp_path, monkeypatch)
    action = act(sub)
    assert (action.state, action.lead, action.who) == (
        "gate-prepare",
        "Next",
        "browser",
    )
    assert action.title == "prepare the gate" and action.href == "/step/gate-prepare"
    assert not action.command and "counts only" in action.text


def test_the_gate_without_its_proposer_stops_and_names_the_file_and_the_role(sub):
    committed(sub)
    action = act(sub)
    assert (action.state, action.lead) == ("gate-agent", "Stop")
    assert "regen/agents.toml does not exist for the role gate-propose" in action.text
    assert not action.href and not action.command
    (sub / "regen" / "agents.toml").write_text("format = 1\n", encoding="utf-8")
    assert "regen/agents.toml has no entry for the role gate-propose" in act(sub).text


def test_an_unapproved_proposer_stops_with_the_command_that_approves_it(
    sub, tmp_path, monkeypatch
):
    committed(sub)
    proposer(sub, tmp_path, monkeypatch, approved=False)
    action = act(sub)
    assert (action.state, action.lead, action.who) == ("gate-agent", "Stop", "terminal")
    assert not action.command and agents.RESTART_SENTENCE in action.text
    assert (
        "The command for gate-propose in regen/agents.toml is not approved"
        in action.text
    )
    assert not action.href


def test_rejected_runs_are_prepared_for_the_coding_by_one_press_as_the_survivors_are(
    sub, tmp_path, monkeypatch
):
    committed(sub, second=False)
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=0)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "chore(regen): no survivor")
    action = act(sub)
    assert (action.state, action.lead) == ("coding-agent", "Stop")
    assert "regen/agents.toml does not exist for the role coding-propose" in action.text
    proposer(sub, tmp_path, monkeypatch, role="coding-propose")
    action = act(sub)
    assert (action.state, action.lead, action.who) == (
        "coding-prepare",
        "Next",
        "browser",
    )
    assert (action.title, action.href) == ("prepare the coding", "/step/coding-prepare")
    assert "a suggestion for every rejected run" in action.text
    assert "1 rejected run of the study get a coding" in action.text


def test_a_study_without_survivors_and_rejections_ends_with_the_report(sub):
    committed(sub)
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=0)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "chore(regen): no survivor")
    action = act(sub)
    # the report is a button of the page: no line for a terminal
    assert (action.state, action.lead, action.who) == ("done", "Done", "browser")
    assert (action.href, action.command) == ("/step/report", "")
    assert action.label == "write the report"
    (sub / STUDY / "REPORT.md").write_text("# report\n")
    assert f"{STUDY}/REPORT.md is written" in act(sub).text


def test_a_record_that_cannot_be_read_stops_before_any_step(sub):
    canary(sub)
    (sub / STUDY / "core.calc-seed1-try1").mkdir()
    (sub / STUDY / "core.calc-seed1-try1" / "run.toml").write_text("unit = [\n")
    action = act(sub)
    assert action.state == "unreadable" and action.lead == "Stop"
    assert "cannot be read" in action.text and not action.href


def test_without_a_plan_the_action_says_that_it_cannot_count(sub):
    action = act(sub, plan=None)
    assert action.state == "controls" and action.title == "score a control"
    assert guide.NO_PLAN in action.text
    assert action.href == "/step/score?base=HEAD"
    canary(sub)
    # a run needs the generator of the plan, and no plan has none
    assert act(sub, plan=None).state == "generator"


def test_the_home_directory_is_replaced_before_the_machine_part_is_committed(
    sub, monkeypatch
):
    rescored(sub)
    monkeypatch.setattr(guide, "home_directory", lambda: "/Users/somebody")
    log = sub / STUDY / "core.calc-seed1-try1" / "unit_tests.txt"
    log.write_text("rootdir: /Users/somebody/study\n")
    before = log.read_bytes()
    action = act(sub)
    # a button of the page replaces it: no line for a terminal
    assert (action.state, action.lead, action.who) == ("home", "Next", "browser")
    assert action.title == "replace the home directory in 1 file"
    assert (action.href, action.command) == ("/study/home", "")
    assert "core.calc-seed1-try1/unit_tests.txt" in action.text
    assert log.read_bytes() == before  # the page names the file and changes nothing
    # a file that a hash binds cannot be rewritten: the study stops and says so
    bound = sub / STUDY / "core.calc-seed1-try1" / "run.toml"
    bound.write_text(bound.read_text() + '# "/Users/somebody"\n')
    action = act(sub)
    assert (action.state, action.lead) == ("home", "Stop")
    assert action.command == "" and "core.calc-seed1-try1/run.toml" in action.text
    # without the path the commit is next again
    bound.write_text(bound.read_text().replace('# "/Users/somebody"\n', ""))
    log.write_text("rootdir: /Users/USER/study\n")
    assert act(sub).state == "commit"


def test_a_setup_hash_that_differs_from_the_hash_of_the_plan_stops_the_study(sub):
    """The hash that the setup computed was compared by eye with the protocol record.
    Now the interface compares it with the plan and stops with both values and both
    sources, and says nothing if they are equal."""
    mutated(sub)
    setup = sub / STUDY / "setup"
    setup.mkdir(parents=True)
    other = "ab" * 32
    (setup / "model-sha256.txt").write_text(f"{other}  model.gguf\n")
    action = act(sub)
    assert (action.state, action.lead, action.who) == ("setup-hash", "Stop", "terminal")
    assert action.title == "the hash of the setup differs from the plan"
    assert other in action.text and "0" * 64 in action.text
    assert f"{STUDY}/setup/model-sha256.txt" in action.text
    assert "[plan.generator] of regen/ui.toml" in action.text
    # an equal hash, in either case, is no difference, and no hash yet is none either
    (setup / "model-sha256.txt").write_text(f"{'0' * 64}  model.gguf\n")
    assert act(sub).state == "canary"
    (setup / "model-sha256.txt").unlink()
    assert act(sub).state == "canary"
    # a file that holds no hash cannot be equal
    (setup / "model-sha256.txt").write_text("no hash here\n")
    assert act(sub).state == "setup-hash"


def test_a_deviation_that_names_the_stopped_run_lets_the_runs_end_there(sub):
    """After a stop class the page said "Stop" and named no way on, although the runs
    that were completed can be reproduced and reported (owner decision of 2026-12-11:
    the runs end only once a deviation names the run)."""
    from babregen.commands import add_deviation

    canary(sub)
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run(sub, "core.calc-seed1-try1", 1, accepted=True, base=base)
    run(sub, "core.calc-seed2-try1", 2, status="aborted", abort_class="egress")
    action = act(sub)
    assert action.state == "stopped" and not action.href
    assert "Once a deviation names core.calc-seed2-try1" in action.text
    add_deviation.append(sub / STUDY, 8, "Seed 1 was slow.")  # names another thing
    assert not act(sub).href
    add_deviation.append(sub / STUDY, 8, "core.calc-seed2-try1 reached the network.")
    action = act(sub)
    assert (action.state, action.lead, action.who) == ("stopped", "Stop", "browser")
    assert action.label == "end the runs here: score the completed runs again"
    assert query(action)[0] == "/step/rescore"
    assert "The deviation D2 names core.calc-seed2-try1" in action.text


def test_replace_home_changes_only_the_home_path_and_follows_no_link(
    tmp_path, monkeypatch
):
    """A line ending stays as it is, a file is replaced in one step, and a symbolic link is
    neither followed nor rewritten: the result names it."""
    monkeypatch.setattr(guide, "home_directory", lambda: "/Users/somebody")
    study = tmp_path / "study"
    study.mkdir()
    crlf = study / "a.log"
    crlf.write_bytes(b"root: /Users/somebody/x\r\nsecond\r\nlone\rend\n")
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"/Users/somebody/elsewhere\r\n")
    (study / "link.log").symlink_to(outside)
    changed, skipped = guide.replace_home(tmp_path, "study", ("a.log", "link.log"))
    assert crlf.read_bytes() == b"root: /Users/USER/x\r\nsecond\r\nlone\rend\n"
    assert outside.read_bytes() == b"/Users/somebody/elsewhere\r\n"
    assert (study / "link.log").is_symlink()
    assert (changed, skipped) == (("a.log",), ("link.log",))
    assert sorted(p.name for p in study.iterdir()) == ["a.log", "link.log"]
