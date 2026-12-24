# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Durable evaluations of the unit babregen_slm.ui.parts, the commands of the steps
(regen/units/ui.parts.toml).

Every step of every part carries the command that it runs. The tests read the table, and
they build the real argument list of each step that runs a subprocess and compare it with the
words of the table after the places are filled, so that the table cannot drift from the
interface. Nothing here starts a model, a study or the server.
"""

from __future__ import annotations

import subprocess
import sys
from types import SimpleNamespace

import pytest
from babregen import studyplan
from conftest import git, git_available
from ui_longhelp import UNIT, context, values

from babregen_slm.ui import agents, changes, commit, config, parts, routes, steps
from babregen_slm.ui.jobs import Job

pytestmark = pytest.mark.regen

GENERATOR = studyplan.Generator("m", "cd" * 32, 4096, "chatml", "off")
PLAN = studyplan.StudyPlan(generator=GENERATOR)
STUDY = "study"
STEM = "core.calc"
ENDPOINT = "http://127.0.0.1:1234"

DRIFT = {
    ("Prepare", "pytest"): "test_the_test_suite_runs_as_the_table_says",
    ("Calibrate", "controls"): "test_score_runs_as_the_table_says",
    ("Calibrate", "mutation"): "test_mutate_runs_as_the_table_says",
    ("Calibrate", "canary"): "test_local_runs_as_the_table_says",
    ("Run", "runs"): "test_local_runs_as_the_table_says",
    ("Reproduce", "rescore"): "test_the_steps_that_the_table_builds_run_as_it_says",
    (
        "Reproduce",
        "commit",
    ): "test_a_commit_and_a_push_run_the_git_commands_of_the_table",
    ("Reproduce", "push"): "test_a_commit_and_a_push_run_the_git_commands_of_the_table",
    ("Gate", "prepare"): "test_the_steps_that_the_table_builds_run_as_it_says",
    ("Coding", "prepare"): "test_the_steps_that_the_table_builds_run_as_it_says",
    ("Report", "report"): "test_the_steps_that_the_table_builds_run_as_it_says",
    ("Report", "commit"): "test_a_commit_and_a_push_run_the_git_commands_of_the_table",
    ("Report", "push"): "test_a_commit_and_a_push_run_the_git_commands_of_the_table",
    ("Change", "apply"): "test_the_steps_of_a_change_run_as_the_table_says",
    ("Change", "stale"): "test_the_steps_of_a_change_run_as_the_table_says",
    ("Change", "runs"): "test_the_steps_of_a_change_run_as_the_table_says",
    ("Change", "commit"): "test_a_commit_and_a_push_run_the_git_commands_of_the_table",
    ("Change", "push"): "test_a_commit_and_a_push_run_the_git_commands_of_the_table",
    ("Change", "report"): "test_the_steps_that_the_table_builds_run_as_it_says",
    (
        "Change",
        "report-commit",
    ): "test_a_commit_and_a_push_run_the_git_commands_of_the_table",
    (
        "Change",
        "report-push",
    ): "test_a_commit_and_a_push_run_the_git_commands_of_the_table",
    ("Improve", "prepare"): "test_the_steps_of_the_suggestions_run_as_the_table_says",
    ("Improve", "apply"): "test_the_steps_of_the_suggestions_run_as_the_table_says",
    ("Improve", "push"): "test_a_commit_and_a_push_run_the_git_commands_of_the_table",
}
"""The steps that run a subprocess, and the test that builds their real argument list."""

CALLS = {
    ("Prepare", "model"), ("Calibrate", "candidates"), ("Reproduce", "home"),
    ("Reproduce", "check"), ("Change", "home"),
}  # fmt: skip
"""The steps that no subprocess runs: the server does the work, and the table describes it."""


def real(argv, root) -> tuple[str, ...]:
    """The argument list of a plan without the prefix ``python -m babregen --root ROOT``."""
    assert tuple(argv[:5]) == (sys.executable, "-m", "babregen", "--root", str(root))
    return ("babregen", *argv[5:])


def planned(sub, plan=PLAN, **more):
    """A context in a study with the plan `plan`."""
    return context(sub, study=STUDY, plan=plan, protocol="why-add", **more)


@pytest.fixture
def facts(monkeypatch):
    """The study as it is before any result: nothing is closed, and the canary is done
    (a test sets ``canary`` to ``False`` for the canary itself)."""
    found = SimpleNamespace(
        begun=False, closed=False, verdicts=True, wrong=(), canary=True
    )
    monkeypatch.setattr(steps, "_facts", lambda c: found)
    return found


def test_the_table_has_a_row_with_a_command_for_every_step_of_every_part():
    rows = parts.table()
    expected = [(p.name, s.key) for p in parts.PARTS for s in p.steps]
    assert [(r["part"], r["step"]) for r in rows] == expected
    assert len(rows) == len(set(expected)) == 29
    for row in rows:
        assert set(row) == {"part", "step", "title", "kind", "command"}
        assert row["command"].strip() and row["title"].strip(), row
        assert row["kind"] in parts.KINDS
    for part in parts.PARTS:
        assert part.keys == [s.key for s in part.steps]
        assert part.title_of(part.keys[0]) == part.steps[0].title
        assert part.title_of("nope") == ""


def test_every_step_is_covered_by_the_table_or_by_a_description():
    every = {(p.name, s.key): s for p in parts.PARTS for s in p.steps}
    assert set(DRIFT) | CALLS == set(every)
    assert not (set(DRIFT) & CALLS)
    for key, step in every.items():
        if key in CALLS:
            assert step.kind == "call" and len(step.commands) == 1, key
            assert len(step.commands[0]) == 1 and "{" not in step.commands[0][0], key
        else:
            assert step.kind in ("run", "git"), key
            assert step.commands[0][0] in ("babregen", "git", "uv"), key
            assert DRIFT[key] in globals(), key


def test_fill_puts_the_words_of_a_list_in_place_and_leaves_out_what_is_open():
    words = (
        "babregen",
        "x",
        "{files}",
        "[--seed {seed}]",
        "{study}/out",
        "--",
        "{rest}",
    )
    assert parts.fill(words, files=["a", "b"], seed="7", study="s", rest=("c",)) == (
        "babregen", "x", "a", "b", "--seed", "7", "s/out", "--", "c",
    )  # fmt: skip
    assert parts.fill(words, files=[], seed="", study="s", rest=[]) == (
        "babregen", "x", "s/out", "--",
    )  # fmt: skip
    with pytest.raises(KeyError, match="study"):
        parts.fill(("{study}",))
    with pytest.raises(KeyError, match="nope"):
        parts.step("Report", "nope")


def test_a_step_without_a_command_or_with_an_unknown_kind_is_refused():
    with pytest.raises(ValueError, match="needs a kind"):
        parts.Step("x", "y", (), "run")
    with pytest.raises(ValueError, match="needs a kind"):
        parts.Step("x", "y", (("a",),), "shell")


def test_the_test_suite_runs_as_the_table_says(tmp_path, monkeypatch):
    template = parts.step("Prepare", "pytest").commands[0]
    monkeypatch.setattr(routes, "uses_uv", lambda root: True)
    assert tuple(routes.setup_test_command(tmp_path)) == template
    monkeypatch.setattr(routes, "uses_uv", lambda root: False)
    # without uv the first two words, ``uv run``, are the interpreter of the interface
    assert tuple(routes.setup_test_command(tmp_path)) == (
        sys.executable, "-m", *template[2:]
    )  # fmt: skip


def test_mutate_runs_as_the_table_says(sub, facts):
    step = steps.STEPS["mutate"]
    template = parts.step("Calibrate", "mutation").commands[0]
    # a plan names no limit, so a study without a plan is the one that may name them
    for ctx, given in (
        (planned(sub), {}),
        (planned(sub, None), {"max": "3", "timeout": "5"}),
    ):
        fields = dict(given)
        plan = step.plan(ctx, values(step, unit=UNIT, **given))
        assert real(plan.argv, sub) == parts.fill(
            template, unit=UNIT, study=STUDY, stem=STEM, **fields
        )
        assert plan.out == f"{STUDY}/mutation/{STEM}.toml"


def test_score_runs_as_the_table_says(sub, facts):
    step = steps.STEPS["score"]
    template = parts.step("Calibrate", "controls").commands[0]
    plan = step.plan(
        planned(sub),
        values(step, unit=UNIT, candidate="src/samplepkg/core/calc.py", base="HEAD"),
    )
    assert real(plan.argv, sub) == parts.fill(
        template, unit=UNIT, candidate="src/samplepkg/core/calc.py", base="HEAD",
        study=STUDY, control="calc",
    )  # fmt: skip
    assert plan.out == f"{STUDY}/controls/calc"


def test_local_runs_as_the_table_says(sub, facts):
    step = steps.STEPS["run"]
    machine = config.MachineConfig(None, config.LocalOptions(ENDPOINT))
    ctx = planned(sub, machine=machine)
    fields = {
        "unit": UNIT, "generator": GENERATOR.options(), "protocol": "why-add",
        "endpoint": ENDPOINT, "study": STUDY,
    }  # fmt: skip
    facts.canary = False
    canary = step.plan(ctx, values(step, unit=UNIT, canary=True, attempts="2"))
    facts.canary = True
    assert real(canary.argv, sub) == parts.fill(
        parts.step("Calibrate", "canary").commands[0], attempts="2", **fields
    )
    assert canary.out == f"{STUDY}/canary"
    run = step.plan(ctx, values(step, unit=UNIT, attempts="2", seed="7"))
    assert real(run.argv, sub) == parts.fill(
        parts.step("Run", "runs").commands[0], attempts="2", seed="7", stem=STEM, k=1,
        **fields,
    )  # fmt: skip
    assert run.out == f"{STUDY}/{STEM}-seed7-try1"


def test_the_steps_that_the_table_builds_run_as_it_says(sub, facts, monkeypatch):
    """``rescore``, ``gate prepare``, ``coding prepare`` and ``report`` take their words
    from the table. The Gate and the Coding are the same one step."""
    monkeypatch.setattr(steps, "_study_reports", lambda c: ["a.toml", "b.toml"])
    monkeypatch.setattr(steps, "rejected_runs", lambda c: [("r2", ""), ("r1", "")])
    monkeypatch.setattr(
        agents, "command_of",
        lambda root, role, found: (SimpleNamespace(timeout_s=1), ["prop", "{pass}"]),
    )  # fmt: skip
    ctx = planned(sub)
    rescore = steps.STEPS["rescore"].plan(ctx, {})
    assert real(rescore.argv, sub) == parts.fill(
        parts.step("Reproduce", "rescore").commands[0], study=STUDY
    )
    assert real(rescore.argv, sub) == (
        "babregen", "rescore", STUDY, "--out", f"{STUDY}/rescore"
    )  # fmt: skip
    monkeypatch.setattr(
        commit, "repository", lambda root: SimpleNamespace(person="Ada Lovelace")
    )
    gate = steps.STEPS["gate-prepare"].plan(ctx, {})
    assert real(gate.argv, sub) == (
        "babregen", "gate", "prepare", f"{STUDY}/gate", "a.toml", "b.toml",
        "--rater", "Ada Lovelace", "--", "prop", "{pass}",
    )  # fmt: skip
    assert real(gate.argv, sub) == parts.fill(
        parts.step("Gate", "prepare").commands[0], study=STUDY, rater="Ada Lovelace",
        reports=["a.toml", "b.toml"], proposer=["prop", "{pass}"],
    )  # fmt: skip
    coding = steps.STEPS["coding-prepare"].plan(ctx, {})
    assert real(coding.argv, sub) == (
        "babregen", "coding", "prepare", f"{STUDY}/coding", "r1", "r2",
        "--rater", "Ada Lovelace", "--", "prop", "{pass}",
    )  # fmt: skip
    assert real(coding.argv, sub) == parts.fill(
        parts.step("Coding", "prepare").commands[0], study=STUDY, rater="Ada Lovelace",
        runs=["r1", "r2"], proposer=["prop", "{pass}"],
    )  # fmt: skip
    keys = {p.name: p.keys for p in parts.PARTS}
    assert keys["Gate"] == keys["Coding"] == ["prepare"]
    report = steps.STEPS["report"].plan(ctx, {})
    assert real(report.argv, sub) == (
        "babregen", "report", STUDY, "--html", "--figures", f"{STUDY}/figures"
    )  # fmt: skip
    assert real(report.argv, sub) == parts.fill(
        parts.step("Report", "report").commands[0], study=STUDY
    )
    # the part Change writes the report again with the same step and the same words
    assert parts.step("Change", "report").commands == (
        parts.step("Report", "report").commands
    )


def test_the_steps_of_the_suggestions_run_as_the_table_says(sub, monkeypatch):
    """``improve prepare`` and ``improve apply`` take their words from the table, with the
    directory beside the study and the command of the role ``improve-propose``."""
    asked = []

    def command(root, role, found):
        asked.append((role, found))
        return SimpleNamespace(timeout_s=7), ["prop", "{pass}", "{dir}"]

    monkeypatch.setattr(agents, "command_of", command)
    monkeypatch.setattr(
        commit, "repository", lambda root: SimpleNamespace(person="Ada")
    )
    plan = studyplan.StudyPlan(units=(UNIT,), seeds=(5,), generator=GENERATOR)
    ctx = planned(sub, plan=plan)
    prepare, apply = steps.STEPS["improve-prepare"], steps.STEPS["improve-apply"]
    planned_ = prepare.plan(ctx, {})
    assert asked == [("improve-propose", {"model": GENERATOR.model})]
    assert planned_.timeout == 14
    assert real(planned_.argv, sub) == (
        "babregen", "improve", "prepare", f"{STUDY}-improve", STUDY, "--rater", "Ada",
        "--", "prop", "{pass}", "{dir}",
    )  # fmt: skip
    assert real(planned_.argv, sub) == parts.fill(
        parts.step("Improve", "prepare").commands[0], study=STUDY, rater="Ada",
        proposer=["prop", "{pass}", "{dir}"],
    )  # fmt: skip
    assert real(apply.plan(ctx, {}).argv, sub) == (
        "babregen", "improve", "apply", f"{STUDY}-improve"
    )  # fmt: skip


def test_the_steps_of_a_change_run_as_the_table_says(sub):
    """``stale`` and the regeneration of a unit take their words from the table."""
    change = studyplan.Change("2-unit", (UNIT,))
    plan = studyplan.StudyPlan(
        units=(UNIT,), seeds=(5, 6), attempts=2, generator=GENERATOR, changes=(change,)
    )
    machine = config.MachineConfig(None, config.LocalOptions(ENDPOINT))
    ctx = planned(sub, plan=plan, machine=machine)
    assert real(changes.stale_command(sub), sub) == parts.fill(
        parts.step("Change", "stale").commands[0]
    )
    assert real(changes.stale_command(sub), sub) == (
        "babregen", "stale", "--order", "--format", "json"
    )  # fmt: skip
    applied = parts.step("Change", "apply").commands
    assert parts.fill(applied[0], change="2-unit") == (
        "git", "apply", f"{changes.PATCHES}/2-unit.patch"
    )  # fmt: skip
    assert changes.apply_message("2-unit") == (
        f"study: the change 2-unit, from {changes.PATCHES}/2-unit.patch"
    )
    assert parts.fill(applied[2], change="2-unit", files=("a",))[5] == (
        changes.apply_message("2-unit")
    )
    run = changes.plan_regeneration(ctx, "2-unit", UNIT)
    assert real(run.argv, sub) == parts.fill(
        parts.step("Change", "runs").commands[0], unit=UNIT,
        generator=GENERATOR.options(), protocol="why-add", endpoint=ENDPOINT,
        attempts=2, seed=5, study=STUDY, change="2-unit", stem=STEM,
    )  # fmt: skip
    assert run.out == f"{STUDY}/change/2-unit/{STEM}"


@pytest.fixture
def clone(git_repo, tmp_path, monkeypatch):
    """The sample project with an identity and a bare upstream that it tracks."""
    empty = tmp_path / "empty.gitconfig"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    bare = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "checkout", "-q", "-B", "main"], cwd=git_repo, check=True)
    git(git_repo, "config", "user.name", "Rater")
    git(git_repo, "config", "user.email", "rater@example.org")
    git(git_repo, "remote", "add", "origin", str(bare))
    git(git_repo, "push", "-q", "-u", "origin", "main")
    return git_repo


@pytest.fixture
def seen(monkeypatch):
    """The git command lines that `babregen_slm.ui.commit` starts, as they are started."""
    lines: list[tuple[str, ...]] = []
    run = subprocess.run

    def spy(command, *args, **more):
        if command and command[0] == "git":
            lines.append(tuple(command))
        return run(command, *args, **more)

    monkeypatch.setattr(subprocess, "run", spy)
    return lines


def writing(lines):
    """The commands that change a repository: ``add``, ``commit`` and ``push``."""
    return [
        c for c in lines
        if next(w for w in c[1:] if w != "--literal-pathspecs") in ("add", "commit", "push")
    ]  # fmt: skip


@pytest.mark.skipif(not git_available(), reason="git is not installed")
def test_a_commit_and_a_push_run_the_git_commands_of_the_table(clone, seen):
    files = ["regen/one.toml", "regen/two.toml"]
    for name in files:
        (clone / name).write_text("x = 1\n")
    kinds = (
        ("Reproduce", "commit", routes.STUDY_MESSAGE),
        ("Report", "commit", "docs(study): write the report of the study"),
        ("Change", "commit", changes.message("2-unit")),
        ("Change", "report-commit", "docs(study): write the report of the study"),
    )
    for part, key, message in kinds:
        commands = parts.step(part, key).commands
        plan = commit.plan_files(clone, files, message)
        seen.clear()
        commit.run_plan(clone, plan, plan.digest)
        assert writing(seen) == [
            parts.fill(c, files=files, message=message, change="2-unit")
            for c in commands
        ]
        for name in files:  # something to commit next
            (clone / name).write_text(f"x = {len(message)}\n")
    # the fixed messages of the interface are the messages of the table
    report = Job("-", "report", "", {}, "", files=("a",), exit_class="ok")
    assert commit.message_for(report) == kinds[1][2]
    assert changes.message("2-unit") == (
        "study: change 2-unit, what was stale and the regenerated units"
    )
    pushes = (
        ("Reproduce", "push"), ("Report", "push"),
        ("Change", "push"), ("Change", "report-push"), ("Improve", "push"),
    )  # fmt: skip
    for part, key in pushes:
        seen.clear()
        plan = commit.plan_push(clone)
        commit.run_push(clone, plan.head)
        assert writing(seen) == [
            parts.fill(parts.step(part, key).commands[0], remote=plan.remote,
                       head=plan.head, ref=plan.ref)
        ]  # fmt: skip
        git(clone, "commit", "--allow-empty", "-q", "-m", "next")
