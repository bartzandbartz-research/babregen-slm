# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A step of the interface plans and writes what the command of the terminal does.

Fast tests from the deep check of the browser path (2026-12-05, review R2): the command
line of a long step is read by the parser of `babregen` and compared with the line of the
terminal tutorial, a short step that writes is compared with the file that its command
writes, and the form of a run in a study refuses what the protocol record forbids.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest
from babregen import load_spec, studyplan
from babregen.cli import build_parser, main
from coding_project import RUN_NAME
from conftest import GOOD_CALC, git
from ui_longhelp import MODULE, UNIT, context, fixture_report, run_toml, values
from ui_review_helpers import sub_coding

from babregen_slm.ui import steps

STUDY = "regen/runs/study"
SHA = "cd" * 32


def plan_of_the_study():
    """The plan that the browser tutorial asks for: the table of the generator."""
    made = studyplan.Generator("m", SHA, 32768, "qwen4", "off")
    return studyplan.StudyPlan(generator=made)


def study(sub, **more):
    more.setdefault("plan", plan_of_the_study())
    return context(sub, protocol="why-add", study=STUDY, **more)


def parsed(words) -> dict:
    return vars(build_parser().parse_args(list(words)))


def differences(ui: dict, terminal: dict) -> dict:
    skip = ("root", "func", "unit", "handler")
    return {
        k: (ui.get(k), terminal.get(k))
        for k in sorted(set(ui) | set(terminal))
        if k not in skip and ui.get(k) != terminal.get(k)
    }


# -- parity of the command lines of the long steps -----------------------------------


def test_mutate_with_the_typed_limit_is_the_command_of_the_tutorial(sub):
    step = steps.STEPS["mutate"]
    plan = step.plan(study(sub), values(step, unit=UNIT, timeout="10"))
    out = f"{STUDY}/mutation/core.calc.toml"
    terminal = parsed(["mutate", "core.calc", "--timeout", "10", "--out", out])
    assert differences(parsed(plan.argv[3:]), terminal) == {}


def test_score_differs_from_the_tutorial_in_the_word_for_the_base_only(sub):
    git(sub, "tag", "my-study-v1")
    step = steps.STEPS["score"]
    plan = step.plan(study(sub), values(step, unit=UNIT, candidate=MODULE, base="HEAD"))
    terminal = parsed(
        ["score", "core.calc", MODULE, "--base", "my-study-v1"]
        + ["--out", f"{STUDY}/controls/calc"]
    )
    assert differences(parsed(plan.argv[3:]), terminal) == {
        "base": ("HEAD", "my-study-v1")
    }


# -- the form of a run and the protocol record -----------------------------------------


def test_no_try_follows_an_abort_class_that_is_a_stop(sub):
    """Finding R2-3. The abort classes internal, egress and model_mismatch are a stop, so
    the form plans no second try after one of them."""
    step = steps.STEPS["run"]
    run_toml(
        sub / STUDY / "core.calc-seed1-try1",
        protocol="why-add",
        status="aborted",
        abort_class="model_mismatch",
    )
    with pytest.raises(ValueError):
        step.plan(study(sub), values(step, unit=UNIT, seed="1"))


def test_no_fourth_try_is_planned(sub):
    """Finding R2-3. Clause (8): an aborted run is repeated at most three times."""
    step = steps.STEPS["run"]
    for k in (1, 2, 3):
        run_toml(
            sub / STUDY / f"core.calc-seed2-try{k}",
            protocol="why-add",
            status="aborted",
            abort_class="network",
        )
    with pytest.raises(ValueError):
        step.plan(study(sub), values(step, unit=UNIT, seed="2"))


def control(sub, name: str, accepted: bool) -> None:
    run_toml(sub / STUDY / "controls" / name, accepted=accepted)


# -- what a stopped command leaves ------------------------------------------------------


def test_a_stopped_control_keeps_the_name_of_the_control(sub):
    """Finding R2-8. A score that is cancelled leaves ``controls/calc-positive/`` without
    a record. That is no result, so the control is scored under its own name again and
    not as ``calc-positive-r2``."""
    place = sub / STUDY / "controls" / "candidates"
    place.mkdir(parents=True)
    (place / "calc-positive.py").write_text(GOOD_CALC)
    left = sub / STUDY / "controls" / "calc-positive"
    left.mkdir()
    (left / "bundle.md").write_text("bundle\n")  # what score writes before it judges
    step = steps.STEPS["score"]
    name = f"{STUDY}/controls/candidates/calc-positive.py"
    plan = step.plan(study(sub), values(step, unit=UNIT, candidate=name, base="HEAD"))
    assert plan.out == f"{STUDY}/controls/calc-positive", plan.out


# -- the short steps that write ------------------------------------------------------------


def test_new_decision_writes_what_the_command_writes(sub, tmp_path, capsys):
    step = steps.STEPS["add-decision"]
    given = values(
        step,
        id="my-study",
        title="A study",
        driver="A reader repeats the study.",
        decision="(1) Freeze: the tag.\n(2) Units: one.",
        approved_by="R2",
        date="2026-12-05",
        status="active",
        evidence="file:regen/decisions/why-add.toml",
        assumes="model SHA-256 " + SHA,
    )
    done = step.run(context(sub), given, "write")
    written = (sub / done.files[0]).read_text(encoding="utf-8")
    (sub / done.files[0]).unlink()
    code = main(
        ["--root", str(sub), "add", "decision", "my-study", "--title", "A study"]
        + ["--driver", "A reader repeats the study."]
        + ["--decision", "(1) Freeze: the tag.\n(2) Units: one."]
        + ["--approved-by", "R2", "--date", "2026-12-05", "--status", "active"]
        + ["--evidence", "file:regen/decisions/why-add.toml"]
        + ["--assumes", "model SHA-256 " + SHA]
    )
    capsys.readouterr()
    assert code == 0
    assert (sub / done.files[0]).read_text(encoding="utf-8") == written


def test_new_decision_with_cite_changes_what_the_command_changes(sub, capsys):
    step = steps.STEPS["add-decision"]
    arch = sub / "regen/architecture.toml"
    before = arch.read_bytes()
    given = values(
        step, id="my-study", title="A study", driver="d", decision="x",
        approved_by="R2", date="2026-12-05", status="active", cite="on",
    )  # fmt: skip
    preview = step.run(context(sub), given, "preview")
    assert "also changes regen/architecture.toml" in preview.message
    assert arch.read_bytes() == before
    done = step.run(context(sub), given, "write")
    assert done.files == ("regen/decisions/my-study.toml", "regen/architecture.toml")
    assert "it is cited" in done.message
    by_form = arch.read_bytes()
    assert by_form != before
    (sub / done.files[0]).unlink()
    arch.write_bytes(before)
    code = main(
        ["--root", str(sub), "add", "decision", "my-study", "--title", "A study"]
        + ["--driver", "d", "--decision", "x", "--approved-by", "R2"]
        + ["--date", "2026-12-05", "--status", "active", "--cite"]
    )
    capsys.readouterr()
    assert code == 0 and arch.read_bytes() == by_form


def test_add_intent_and_add_consumer_write_what_the_commands_write(sub, capsys):
    unit_file = sub / "regen" / "units" / "core.calc.toml"
    before = unit_file.read_text(encoding="utf-8")
    intent, consumer = steps.STEPS["add-intent"], steps.STEPS["add-consumer"]
    given = values(
        intent,
        unit=UNIT,
        scope="add",
        invariant="add is commutative",
        reason="callers swap the operands",
        id="CALC-9",
        evaluations="test_add",
        decisions=["why-add"],
    )
    intent.run(context(sub), given, "write")
    consumer.run(
        context(sub),
        values(consumer, unit=UNIT, ref="pytest.ini", kind="doc", note="names add"),
        "write",
    )
    by_interface = unit_file.read_text(encoding="utf-8")
    unit_file.write_text(before, encoding="utf-8")
    assert (
        main(
            ["--root", str(sub), "add", "intent", "core.calc", "--scope", "add"]
            + ["--invariant", "add is commutative"]
            + ["--reason", "callers swap the operands", "--id", "CALC-9"]
            + ["--evaluation", "test_add", "--decision", "why-add"]
        )
        == 0
    )
    assert (
        main(
            ["--root", str(sub), "add", "consumer", "core.calc", "pytest.ini"]
            + ["--kind", "doc", "--note", "names add"]
        )
        == 0
    )
    capsys.readouterr()
    assert unit_file.read_text(encoding="utf-8") == by_interface


# -- the order of the study ----------------------------------------------------------------


def test_no_run_is_planned_before_the_canary_and_after_a_failed_control(sub):
    """Finding R2-17. Clause (7): one canary precedes the first run, and with a control
    against its expectation no run starts."""
    step = steps.STEPS["run"]
    control(sub, "calc-positive", False)  # the positive control was rejected
    with pytest.raises(ValueError):
        step.plan(study(sub), values(step, unit=UNIT, seed="1"))


def test_no_repetition_is_planned_for_a_seed_without_a_completed_run(sub):
    """Finding R2-18. "Repeat a completed run of this seed" needs such a run."""
    step = steps.STEPS["run"]
    with pytest.raises(ValueError):
        step.plan(study(sub), values(step, unit=UNIT, seed="4", again=True))


# -- the two starts write what their commands write -----------------------------------------


def _files(root) -> dict:
    found = {}
    for here, _dirs, names in os.walk(root):
        for name in names:
            path = Path(here) / name
            found[path.relative_to(root).as_posix()] = path.read_bytes()
    return found


def test_gate_start_writes_what_the_command_writes(sub, tmp_path, monkeypatch):
    report = f"{STUDY}/mutation/core.calc.toml"
    fixture_report(sub, report, survivors=2)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "reports")
    shutil.copytree(sub.parent, tmp_path / "copy", symlinks=True)
    twin = tmp_path / "copy" / "demo"
    steps.STEPS["gate-start"].run(
        context(sub, study=STUDY), {"reports": [report]}, "run"
    )
    monkeypatch.chdir(twin)
    assert main(["gate", "start", f"{STUDY}/gate", report]) == 0
    assert _files(sub / STUDY / "gate") == _files(twin / STUDY / "gate")


def test_coding_start_writes_what_the_command_writes(tmp_path, monkeypatch):
    (tmp_path / "a").mkdir()
    root = sub_coding(tmp_path / "a").root
    shutil.copytree(root.parent, tmp_path / "copy", symlinks=True)
    twin = tmp_path / "copy" / root.name
    ctx = steps.Context(root, load_spec(root), study=STUDY)
    steps.STEPS["coding-start"].run(ctx, {"runs": [f"{STUDY}/{RUN_NAME}"]}, "run")
    monkeypatch.chdir(twin)
    assert main(["coding", "start", f"{STUDY}/coding", f"{STUDY}/{RUN_NAME}"]) == 0
    assert _files(root / STUDY / "coding") == _files(twin / STUDY / "coding")


# -- the other result of the deletion test ---------------------------------------------------


def test_the_deletion_test_of_a_unit_with_a_gap_says_not_regenerable(browser, sub):
    """Finding R7. A file that imports the unit and is no consumer of its record is a gap:
    the page says "not regenerable" and shows the table of the gaps."""
    (sub / "scripts").mkdir()
    (sub / "scripts" / "use_it.py").write_text("from samplepkg.core import calc\n")
    reply = browser.post("/step/deletion-test", {"unit": UNIT})
    assert reply.status == 303, reply.body
    page = browser.get(reply.headers["location"]).body
    assert "not regenerable: 1 gaps" in page
    assert "<h2>Gaps</h2>" in page and "scripts/use_it.py" in page
    assert 'class="badge result"' in page
