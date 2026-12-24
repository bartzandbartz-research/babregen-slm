# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The whole path of a study, in the terminal and in the browser.

One small study is run twice from one frozen protocol, with one script of the model:
as ``docs/tutorials/full-workflow-terminal.qmd`` types it and as
a reader of the interface `babregen-slm start` clicks it (`study_walk`). The first group of
tests compares what the two walks leave: the browser path must give the archive and the
report of the terminal path. It is also the one walk of a whole study in the browser, from
the frozen protocol to the committed archive with gate and coding. The second group takes
orders of ordinary clicks that the tutorial does not take and looks at what
``babregen report`` then says.

The tests come from the deep check of the browser path of 2026-12-05. Each one states what
is right where a fault was found there. Everything is a FIXTURE: the
proposals, the ratings and the answers are dummy data.

    uv run pytest tests/test_ui_whole_study.py -m slow
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import freeze_project
import pytest
from babregen import load_spec, studyplan
from babregen.review import gate, load, vocab
from conftest import git_available
from fake_server import FakeServer
from study_walk import (
    CONTROLS,
    MACHINE_MESSAGE_TERMINAL,
    MODEL,
    MODEL_SHA,
    STEM,
    UNIT,
    A,
    C,
    Clicks,
    G,
    Model,
    Walk,
    approve,
    babregen,
    browser_coding,
    browser_gate,
    coding_download,
    comparable,
    copy_frozen,
    files_that_no_command_writes,
    fixed_draws_in_children,
    form_values,
    free_port,
    freeze,
    history,
    improve_download,
    interface,
    lead_heading,
    lean_plan,
    plain_git,
    point_at_the_model,
    press_part,
    simple_model,
    study_lead,
    study_table,
    submit,
    text_of,
    tree,
    wait_chain,
    walk_browser,
    walk_terminal,
    whole_part,
)
from ui_review_helpers import address_of, wait_job

from babregen_slm.ui import steps

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof missing"),
    pytest.mark.skipif(not git_available(), reason="git is not installed"),
]

LOGS = {
    "canary.log",
    "controls/calc-negative.log",
    "controls/calc-positive.log",
    "controls/calc_minus.log",
    "controls/calc_sum.log",
    f"{STEM}-seed1-again-try1.log",
    f"{STEM}-seed1-try1.log",
    f"{STEM}-seed2-try1.log",
    f"{STEM}-seed3-try1.log",
    f"{STEM}-seed3-try2.log",
    f"mutation/{STEM}.log",
}
"""The files that only the terminal page writes: it redirects the output of each command
into the archive, and the interface keeps the log with the job, below the git directory.
The setup page names this difference (table "The two pages of the study")."""


@dataclass
class Done:
    """What a walk left, read before its repository was moved away."""

    root: Path
    said: dict[str, str]
    files: dict[str, bytes]
    commits: list[tuple[str, list[str]]]
    asked: int


@pytest.fixture(scope="module")
def frozen(tmp_path_factory) -> Path:
    """The frozen study, made once: every walk starts from a copy of it."""
    base = tmp_path_factory.mktemp("r5-frozen")
    freeze(base)
    return base


@pytest.fixture(scope="module")
def walks(frozen, tmp_path_factory) -> dict[str, Done]:
    """Both walks, one after the other at the same place and against a model on the same
    port, so that no path and no endpoint differs. ``machine-part`` is a copy of the
    repository of the browser walk after the commit of the machine part."""
    base = tmp_path_factory.mktemp("r5-walks")
    port, done = free_port(), {}
    with pytest.MonkeyPatch.context() as patch:
        (base / "config-home").mkdir()
        patch.setenv("XDG_CONFIG_HOME", str(base / "config-home"))
        for name in ("terminal", "browser"):
            root = copy_frozen(frozen, base / "work")
            with Model(port) as model:
                if name == "terminal":
                    walk = walk_terminal(root, model.url, base / "downloads-terminal")
                else:
                    walk = walk_browser(
                        root, model.url, base / "downloads-browser",
                        snapshot=base / "machine-part" / "outer",
                    )  # fmt: skip
                asked = len(model.requests)
            kept = base / name / "outer" / "demo"
            files, commits = tree(root), history(root)
            shutil.move(base / "work", base / name)
            done[name] = Done(kept, walk.said, files, commits, asked)
    done["machine-part"] = Done(base / "machine-part" / "outer" / "demo", {}, {}, [], 0)
    return done


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """The configuration directory of the user (the approvals), outside every repository."""
    place = tmp_path / "config-home"
    place.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(place))
    return place


@pytest.fixture
def study(frozen, tmp_path, home) -> Path:
    """A fresh copy of the frozen study."""
    return copy_frozen(frozen, tmp_path / "work")


@pytest.fixture
def machine_part(walks, tmp_path, home) -> Path:
    """A copy of the study of the browser walk, right after the commit of the machine part."""
    shutil.copytree(
        walks["machine-part"].root.parent, tmp_path / "work" / "outer", symlinks=True
    )
    root = tmp_path / "work" / "outer" / "demo"
    approve(root)
    return root


def jobs_since(web, asked: int) -> list[str]:
    """The kinds of the jobs that ran after the first `asked`, oldest first."""
    return [j.kind for j in reversed(web.server.app.store.all())][asked:]


@pytest.fixture
def coding_part(walks, tmp_path, home) -> Path:
    """A copy of the study of the browser walk, which has one rejected run, set back to the
    commit before its coding: the gate is complete, so the next part is Coding. The history
    holds no file of the coding.
    """
    shutil.copytree(
        walks["browser"].root.parent, tmp_path / "work" / "outer", symlinks=True
    )
    root = tmp_path / "work" / "outer" / "demo"
    first = plain_git(root, "log", "--format=%H", "--grep=^coding(.*): rating$")
    plain_git(root, "reset", "-q", "--hard", f"{first}~1")
    plain_git(root, "clean", "-fdq", A)  # the report that the walk wrote
    assert plain_git(root, "status", "--short") == ""
    approve(root)
    return root


def report_of(root: Path, where: Path) -> tuple[str, str]:
    """``babregen report $A``, written outside the archive: what it prints, and the report."""
    code, out = babregen(root, "report", A, "--out", str(where / "REPORT.md"))
    assert code == 0, out
    return out, (where / "REPORT.md").read_text(encoding="utf-8")


def section(report: str, name: str) -> str:
    """The section or the part of the report whose title is `name`, or begins with it
    after the mark of a research question (``RQ2: Mutation analysis and gate``), with the
    parts below it, without its links and anchors."""
    lines = report.splitlines()
    for i, line in enumerate(lines):
        found = re.fullmatch(r"(#{2,3}) (?:RQ[0-9]: )?(.*)", line)
        if found and (found[2] == name or found[2].startswith(f"{name} ")):
            level = len(found[1])
            rest = lines[i + 1 :]
            end = next(
                (k for k, x in enumerate(rest) if re.match(rf"#{{2,{level}}} ", x)),
                len(rest),
            )
            part = "\n".join(rest[:end]).strip()
            return re.sub(r"\[([^]]*)\]\([^)]*\)|<a [^>]*></a>", r"\1", part)
    raise AssertionError(f"the report has no section {name}")


# --- goal (i) c: one walk of a whole study in the browser ------------------------------------


def test_the_browser_path_walks_a_whole_study_to_the_committed_archive(walks):
    """Every part of the browser page is one press of the page Study, apart from what the
    page itself leaves to the person: the candidates of the controls, the approval of the
    agents, the rating, the answers of the coding and the last listing. The walk is
    `study_walk.walk_browser`."""
    said = walks["browser"].said
    jobs = said["jobs"]
    verdicts = (
        "score: Score a candidate: ok: accepted",
        "score: Score a candidate: result: rejected",
        "mutate: Mutation analysis: result: 2 of 4 mutants killed",
        "run: Canary: ok: completed",
    )
    for line in verdicts:
        assert line in jobs, line
    assert jobs.count("score: Score a candidate") == 4
    assert [said[f"presses of {p}"] for p in ("Prepare", "Calibrate", "Run", "Reproduce")] == [
        "1", "1", "2", "1",
    ]  # fmt: skip  # Run: one press ends at the aborted run, the next takes the second try
    assert "ok: runs rescored: 4, every run is reproduced" in jobs
    assert "write pytest.log: ok" in jobs and "write model-sha256.txt: ok" in jobs
    assert said["status after the machine part"] == ""
    assert (
        "gate-prepare: Prepare the gate: ok: the gate is sealed and its page is built"
        in jobs
    )
    assert said["gate intake"].startswith("ok: taken in: 1 rating, committed ")
    assert (
        "coding-prepare: Prepare the coding: ok: the coding is sealed and its page is built"
        in jobs
    )
    assert said["coding intake"].startswith("ok: taken in: 1 answer, committed ")
    assert said["coding check"] == "ok: reached complete: 0 problems"
    assert "every stage of the study is done" in said["study at the end"]
    assert "Report: runs" not in said["study at the end"]
    assert said["check --strict"].startswith("exit 0")
    assert said["git status --short"] == ""
    assert said["report"].endswith("report: 5 runs, 0 deviations, 3 recommendations\n")
    names = [message for message, _ in walks["browser"].commits]
    assert names == [
        "chore(regen): record the controls, the mutation analysis and the runs of the study",
        "gate(core.calc): rating",
        "coding(core.calc): rating",
    ]


def test_a_person_makes_ten_presses_from_the_freeze_to_the_pushed_report(
    walks,
):
    """Before the parts, the walk below made 41 requests that change something, for the
    controls, the runs, the reproduction, the gate and the coding alone, and each long
    step was a preview and a start. Now the parts and the one rating are the presses.
    The report is one more press (`test_the_report_is_one_press`), and the coding is two,
    as the gate: the press of the part and the one submission."""
    said = walks["browser"].said
    before_the_coding = int(said["posts before the coding"])
    # Prepare, Calibrate, Run twice (an aborted run ends the chain), Reproduce, Gate, and
    # the one submission of the rating
    assert before_the_coding == 7, said["seen"]
    assert int(said["posts of the coding"]) - before_the_coding == 2, said["seen"]
    assert before_the_coding + 2 + 1 == 10  # + the report


def test_an_aborted_run_is_called_aborted_on_its_result_page(walks):
    """The browser page says that the summary of a run is "accepted", "rejected" or
    "aborted" with the class of the abort, and that an aborted run is started again. The
    collector gives ``aborted: network`` (`results._run_outcome`), but ``run`` ends an
    aborted run with exit code 2, and for a code other than 0 and 1 the runner replaces
    the summary by the last line of the log (`jobs.Runner._end`): the state is "failed" and
    the summary is the path of the run directory on this machine."""
    jobs = walks["browser"].said["jobs"].splitlines()
    first = next(j for j in jobs if j.startswith("run: Run") and "seed 3" in j)
    assert walks["terminal"].said[f"run {STEM}-seed3-try1"] == "exit 2"
    assert first.endswith("aborted: network"), first


# --- goal (i) a: the same result -------------------------------------------------------------


def test_both_paths_leave_the_same_files(walks):
    """The tree below ``regen/runs/study``, file by file. Normalised (`comparable`): time
    stamps, the durations in seconds, the time that pytest prints, the number of samples of
    lsof, and every hash that follows from a time (the SHA-256 of a file that holds a time
    stamp, and the hash of a review page), each replaced by its name. Not normalised: paths
    (both walks ran at one place), the endpoint (one port), the base commit (the freeze has
    a fixed time), the draws of the gate and of the coding (a fixed source in both walks).
    """
    terminal, browser = walks["terminal"].files, walks["browser"].files
    assert set(terminal) - set(browser) == LOGS
    assert set(browser) - set(terminal) == set()
    left, right = comparable(terminal), comparable(browser)
    differ = [name for name in sorted(browser) if left[name] != right[name]]
    assert differ == []
    # how much of it needs no normalising at all
    same = [name for name in browser if terminal[name] == browser[name]]
    assert len(same) >= 90, len(same)


def test_both_paths_leave_the_same_history(walks):
    """Three commits after the freeze in both. The differences, both named by the pages:
    the messages and the logs (terminal only). The gate and the coding are one commit each
    with the same files."""
    terminal, browser = walks["terminal"].commits, walks["browser"].commits
    assert len(terminal) == len(browser) == 3
    assert [m for m, _ in terminal] == [
        MACHINE_MESSAGE_TERMINAL,
        "gate: rating",
        "coding: rating",
    ]

    def files(commits, index):
        return {
            line.split("\t")[1].removeprefix(f"demo/{A}/") for line in commits[index][1]
        }

    assert files(terminal, 0) - files(browser, 0) == LOGS
    assert files(browser, 0) <= files(terminal, 0)
    assert files(terminal, 1) == files(browser, 1)
    assert "gate/sealed/draw.toml" in files(browser, 1)
    assert files(terminal, 2) == files(browser, 2)
    assert "coding/sealed/draw.toml" in files(browser, 2)
    # at the end both hold the same tracked files below the study, apart from the logs
    listed = {
        name: set(plain_git(walks[name].root, "ls-files", A).splitlines())
        for name in ("terminal", "browser")
    }
    assert listed["terminal"] - listed["browser"] == {f"{A}/{log}" for log in LOGS}
    assert listed["browser"] <= listed["terminal"]


def test_babregen_report_and_the_two_reports_are_the_same_in_both_paths(walks):
    """``gate report``, ``coding report``, ``check --strict``, ``git status --short`` and
    ``babregen report`` print the same in both walks, and ``REPORT.md`` is the same file
    apart from the times of the first and the last run."""
    terminal, browser = walks["terminal"], walks["browser"]
    for name in ("gate report", "coding report", "check --strict", "git status --short", "report"):  # fmt: skip
        assert terminal.said[name] == browser.said[name], name
    assert terminal.asked == browser.asked > 0  # the model was asked the same
    one = comparable({"REPORT.md": (terminal.root / A / "REPORT.md").read_bytes()})
    two = comparable({"REPORT.md": (browser.root / A / "REPORT.md").read_bytes()})
    assert one == two


# --- orders of ordinary clicks that the tutorial does not take ---------------------------------


def test_a_repeated_step_of_a_study_is_refused(study, tmp_path):
    """Decision D3. The terminal overwrites a control and a mutation report and refuses a
    second canary. The interface kept a second result under ``-r2``, which ``babregen
    report`` read as well. Now a second press is refused with the name of the result and
    the command that removes it, and the study holds each result once."""
    with simple_model() as model, interface(study) as web:
        person = Clicks(web, study, Walk(study))
        point_at_the_model(web, model.url)
        files_that_no_command_writes(study)
        person.control(*CONTROLS[0])
        person.mutate()
        person.canary()
        name, candidate = CONTROLS[0]
        refused = {
            "control": web.post(
                "/step/score",
                {
                    "unit": UNIT,
                    "candidate": candidate,
                    "base": "HEAD",
                    "phase": "preview",
                },
            ),
            "mutation": web.post("/step/mutate", {"unit": UNIT, "phase": "preview"}),
            "canary": web.post(
                "/step/run", {"unit": UNIT, "canary": "on", "phase": "preview"}
            ),
        }
        stages = study_table(web.get("/study").body)
    for what, reply in refused.items():
        assert reply.status == 400, what
        said = text_of(reply.body)
        assert "A step of a study is taken once" in said and "rm -r " in said, what
    assert f"{A}/controls/{name} exists" in text_of(refused["control"].body)
    assert not list((study / A).glob("**/*-r2*"))
    assert (
        stages["mutation analysis"]["holds"] == "1 report for 1 of 1 unit, 2 survivors"
    )
    _, report = report_of(study, tmp_path)
    # one row of the unit in the table of the scores; each survivor has a row of its own
    rows = section(report, "Mutation analysis").count("| samplepkg.core.calc |")
    assert (
        rows - section(report, "Mutation analysis").count("| samplepkg.core.calc | M")
        == 1
    )
    assert "mutation reports" not in section(report, "Deviations")


def test_the_report_names_a_repeated_result_of_an_older_study(study, tmp_path):
    """Decision D7. A study that was made before the refusal can hold ``-r2`` results.
    The report reads the expectation of a repeated control from the name that it repeats
    and lists each repetition as a deviation."""
    with simple_model() as model, interface(study) as web:
        person = Clicks(web, study, Walk(study))
        point_at_the_model(web, model.url)
        files_that_no_command_writes(study)
        person.control(*CONTROLS[0])
        person.mutate()
        person.canary()
    name = CONTROLS[0][0]
    shutil.copytree(
        study / A / "controls" / name, study / A / "controls" / f"{name}-r2"
    )
    shutil.copyfile(
        study / A / "mutation" / f"{STEM}.toml",
        study / A / "mutation" / f"{STEM}-r2.toml",
    )
    shutil.copytree(study / A / "canary", study / A / "canary-r2")
    _, report = report_of(study, tmp_path)
    deviations = section(report, "Deviations")
    assert f"the control {name}-r2 repeats the control {name}" in deviations
    assert "samplepkg.core.calc has 2 mutation reports" in deviations
    assert "2 completed canaries" in deviations
    assert (
        f"| {name}-r2 | samplepkg.core.calc | no expectation in the name |"
        not in report
    )


def test_the_coding_of_a_study_codes_its_rejected_runs_and_no_control(
    machine_part, tmp_path
):
    """The study has one rejected run and two rejected controls. The row of the overview
    counts the run only, and the command of the preparation names the run and no control:
    a coded control would be a recommendation about the generator for a run of no unit.
    """
    root = machine_part
    with interface(root) as web:
        row = study_table(web.get("/study").body)["coding"]
        assert row["action"] == "prepare the coding"
        assert row["holds"] == "not started: 1 rejected run"
        assert row["href"] == "/step/coding-prepare"
    ctx = steps.Context(
        root, load_spec(root), study=A, plan=studyplan.load_ui(root).plan
    )
    argv = list(steps.STEPS["coding-prepare"].plan(ctx, {}).argv)
    start = argv.index("prepare")
    assert argv[start - 1 : start + 4] == [
        "coding", "prepare", C, f"{A}/{STEM}-seed2-try1", "--rater",
    ]  # fmt: skip


def test_a_run_after_the_reproduction_is_refused_or_can_be_rescored(study, tmp_path):
    """ "rescore after the last run" is a link from the first run on. After it the
    rows of the runs offer no link, but the form of ``run`` (a second tab, the back
    button, the address) still starts a run without a word. The study then holds a run
    that is not rescored: the overview says "1 of 2 runs rescored", marks the commit of
    the machine part as next and offers no way to rescore, the form of ``rescore`` refuses,
    and ``babregen report`` counts "1 not scored again" outside its deviations, with a
    recommendation whose command ``rescore`` refuses as well."""
    lean_plan(study)
    with simple_model() as model, interface(study) as web:
        person = Clicks(web, study, Walk(study))
        point_at_the_model(web, model.url)
        files_that_no_command_writes(study)
        person.control(*CONTROLS[0])
        person.mutate()
        person.canary()
        person.run(1)
        person.rescore()
        closed = study_table(web.get("/study").body)
        assert closed["runs"]["action"] == "" and closed["reproduction"]["action"] == ""
        late = web.post(
            "/step/run",
            {"unit": UNIT, "seed": "2", "attempts": "", "phase": "preview"},
        )
        refused = late.status != 303
        if not refused:
            person.run(2, link=False)
        stages = study_table(web.get("/study").body)
        again = web.post("/step/rescore", {"phase": "preview"})
    _, report = report_of(study, tmp_path)
    problems = []
    if not refused:
        problems.append("the form of local starts a run after the reproduction")
        if stages["reproduction"]["holds"] == "1 of 2 runs rescored":
            if not stages["reproduction"]["action"] and again.status == 400:
                problems.append(
                    "1 of 2 runs rescored, and no page offers the reproduction"
                )
            if stages["commit of the machine part"]["next"]:
                problems.append("the commit of the machine part is marked as next")
        listed = "not scored again" in section(report, "Deviations")
        if "1 not scored again" in report and not listed:
            problems.append("the report counts the run outside its deviations")
    assert problems == []


def test_the_gate_is_not_led_before_the_runs(study, tmp_path):
    """The gate is offered after the commit of the machine part, and its preparation is
    refused before: a gate that is committed between the runs gives them another base
    commit than the controls."""
    lean_plan(study)
    approve(study)
    with simple_model() as model, interface(study) as web:
        person = Clicks(web, study, Walk(study))
        point_at_the_model(web, model.url)
        files_that_no_command_writes(study)
        person.control(*CONTROLS[0])
        person.mutate()
        row = study_table(web.get("/study").body)["gate"]
        early = web.post("/step/gate-prepare", {"phase": "preview"})
        form = web.get("/step/gate-prepare")
        person.canary()
        person.run(1)
        person.rescore()
        before = study_table(web.get("/study").body)["gate"]
        person.commit_machine_part()
        shown = web.get("/study").body
        after = study_table(shown)["gate"]
    assert row["action"] == "" and not row["next"]
    assert row["holds"] == (
        "not started: 2 survivors. It starts after the commit of the machine part"
    )
    assert early.status == form.status == 409, text_of(early.body)[:900]
    assert "come after its machine part" in text_of(early.body)
    assert not (study / A / "gate").exists()
    assert before["action"] == ""  # rescored, not committed yet
    # committed: the gate is next, and its one button prepares it
    assert after["action"] == "prepare the gate" and after["next"]
    assert after["href"] == "/step/gate-prepare"
    # the page opens with the next action of the study, which is that press
    assert "<h2>Next: prepare the gate</h2>" in shown
    _, report = report_of(study, tmp_path)
    assert "the files name 2 base commits" not in section(report, "Deviations")


def test_after_a_commit_the_push_is_the_one_next_action(study, tmp_path):
    """The page of the commit of the machine part named the start of the gate as the next
    action, with its own highlighted control, and showed the push button far below. The
    push was overlooked. The result of the push named no next action. The page of the
    commit now reads "Next: push this commit" with the push button in the block and no
    other highlighted control, and the result of the push leads on with the study."""
    top = Path(plain_git(study, "rev-parse", "--show-toplevel"))
    bare = tmp_path / "upstream.git"
    plain_git(tmp_path, "init", "-q", "--bare", str(bare))
    plain_git(top, "remote", "add", "upstream", str(bare))
    branch = plain_git(top, "rev-parse", "--abbrev-ref", "HEAD")
    plain_git(top, "push", "-q", "-u", "upstream", branch)
    lean_plan(study)
    approve(study)
    with simple_model() as model, interface(study) as web:
        person = Clicks(web, study, Walk(study))
        point_at_the_model(web, model.url)
        files_that_no_command_writes(study)
        person.control(*CONTROLS[0])
        person.mutate()
        person.canary()
        person.run(1)
        person.rescore()
        done = person.commit_machine_part()
        page = web.get(f"/jobs/{done.id}").body
        head = re.search(r'name="head" value="([0-9a-f]{40})"', page).group(1)
        action = re.search(r'action="(/push/[^"]+)"', page).group(1)
        sent = wait_job(web, web.post(action, {"head": head}))
        pushed = web.get(f"/jobs/{sent.id}").body
        later = web.get(f"/jobs/{done.id}").body
    assert "<h2>Next: push this commit</h2>" in page
    assert page.count('action="/push/') == 1 and 'class="go"' not in page
    assert (
        "<h2>Push</h2>" not in page
        and "Next: prepare" not in page.split("<h2>Inputs")[0]
    )
    assert sent.exit_class == "ok"
    # the result of the push names the next part and leads back to the study
    assert "The study now: Next: Gate." in text_of(pushed)
    assert '<a class="go" href="/study">' in pushed
    assert "Back to the study. Next: Gate" in pushed
    # with the commit on the upstream, the page of the commit leads on with the study
    assert "<h2>Next: push this commit</h2>" not in later
    assert "holds every commit" in later


def test_no_commit_button_moves_the_base_between_two_runs(study, tmp_path):
    """Decision D4. The result page of a run of the study had a commit button under a
    note. Pressed between two runs, it gave them different base commits. The page now
    links the commit of the machine part, which is refused before the reproduction."""
    lean_plan(study)
    with simple_model() as model, interface(study) as web:
        person = Clicks(web, study, Walk(study))
        point_at_the_model(web, model.url)
        files_that_no_command_writes(study)
        person.control(*CONTROLS[0])
        person.mutate()
        person.canary()
        first = person.run(1)
        page = web.get(f"/jobs/{first.id}").body
        pressed = web.post(f"/commit/{first.id}", {"digest": "0" * 64})
        early = web.get("/study/commit")
        person.run(2)
        person.rescore()
        person.commit_machine_part()
    # no button and, before the reproduction, no link that would only refuse
    assert 'action="/commit/' not in page and 'href="/study/commit"' not in page
    assert "The page Study leads there" in text_of(page)
    assert "which is committed once, after the reproduction" in text_of(page)
    assert pressed.status == 409
    assert early.status == 400 and "after its reproduction" in text_of(early.body)
    _, report = report_of(study, tmp_path)
    assert "the files name 2 base commits" not in section(report, "Deviations")


def drawing_seed(drawn: str, honest: dict[str, str]) -> str:
    """A seed whose draw takes the item `drawn` of `honest` and no other."""
    for n in range(10_000):
        seed = f"{n:064x}"
        if list(gate.draw(seed, honest, vocab.PLANT_PROBABILITY)) == [drawn]:
            return seed
    raise AssertionError("no seed draws the item alone")


def test_a_study_with_a_drawn_mutant_names_it_after_the_submission_and_in_the_report(
    machine_part, tmp_path
):
    """The seed of the draw is forced so that the one question, of two
    survivors, is drawn. Before the submission no answer of the interface names the planted verdict or says that a mutant
    was drawn. The person follows the planted proposal: the result of the one submission
    names the mutant with its planted verdict, its honest verdict and the rating, and says
    that the rating stands and that the report names it. The study goes on through the
    coding to the report, which names the mutant."""
    root = machine_part
    survivors = [
        str(row["id"])
        for row in load(root / A / "mutation" / f"{STEM}.toml", "mutation")["mutant"]
        if not row["killed"]
    ]
    seed = drawing_seed("I1", {"I1": "gap"})
    planted = gate.draw(seed, {"I1": "gap"})["I1"]
    mutant = survivors[1]
    downloads = tmp_path / "downloads"
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as tmp:
        fixed_draws_in_children(Path(tmp), patch, seed)
        with interface(root) as web:
            walk = Walk(root)
            done = browser_gate(web, downloads, walk, {"I1": planted})
            for what, body in web.seen:
                if what != f"GET /jobs/{done.id}":
                    assert (
                        "planted verdict" not in body and " planted, " not in body
                    ), what
            result = web.get(f"/jobs/{done.id}").body
            said = text_of(result)
            assert "1 of the 1 question was planted" in said, said[:2000]
            row = re.search(
                rf"<tr><td>I1 [^<]*{mutant}[^<]*</td>(.*?)</tr>", result, re.DOTALL
            )
            assert row, said[:2000]
            assert re.findall(r"<td>([^<]*)</td>", row[1]) == [
                planted,
                "gap",
                planted,
                "yes",
            ]
            assert "Your rating is the planted verdict for 1 of them." in said
            assert "the report of the study names the survivors" in said
            assert "The gate is complete." in said
            assert "Next: Coding" in text_of(study_lead(web.get("/study").body))
            checked = wait_job(web, web.post("/step/gate-check", {"dir": G}))
            assert checked.exit_class == "ok", checked.summary
            browser_coding(web, root, downloads, walk)
            press_part(web, walk, "Report")
            end = text_of(study_lead(web.get("/study").body))
            assert "Done: the study is finished" in end, end
    assert [m for m, _ in history(root)[1:3]] == [
        "gate(core.calc): rating",
        "coding(core.calc): rating",
    ]
    report = (root / A / "REPORT.md").read_text(encoding="utf-8")
    assert mutant in section(report, "Deviations") or f"{mutant}" in report
    assert "planted" in report
    assert plain_git(root, "status", "--short") == ""


# --- the parts Gate, Coding and Report -------------------------------------------------------------------


def with_upstream(root: Path, tmp_path: Path) -> Path:
    """A bare repository as the upstream of the branch of the study."""
    bare = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    plain_git(root, "remote", "add", "origin", str(bare))
    plain_git(root, "push", "-q", "-u", "origin", "study")
    return bare


PART_SAYS = {
    "gate": (
        "Gate: lets the proposer write a proposal for every survivor",
        "makes the sealed draw and the planted proposals",
        "Next: rate the survivors",
    ),
    "coding": (
        "Coding: lets the proposer write a suggestion for every rejected run",
        "makes the sealed draw and the planted suggestions",
        "Next: code the rejected runs",
    ),
}


@pytest.mark.parametrize("kind", ["gate", "coding"])
def test_a_review_part_prepares_its_directory_and_stops_at_the_answers(
    kind, request, tmp_path
):
    """One press: the gate or the coding is prepared and sealed and its page is built, in
    one job. The chain stops BEFORE the answers, which are the person's, and commits
    nothing: the one submission does, and pushes, and the next part leads. That nothing
    sealed is shown on the way is tested in `test_ui_review_blindness`."""
    root = request.getfixturevalue("machine_part" if kind == "gate" else "coding_part")
    bare = with_upstream(root, tmp_path)
    where, (does, draws, then) = f"{A}/{kind}", PART_SAYS[kind]

    def pushed() -> bool:
        head = plain_git(root, "rev-parse", "HEAD")
        there = plain_git(bare.parent, "--git-dir", str(bare), "rev-parse", "study")
        return there == head

    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as tmp:
        fixed_draws_in_children(Path(tmp), patch)
        with interface(root) as web:
            page = web.get("/study").body
            said = text_of(study_lead(page))
            assert lead_heading(page) == f"Next: {kind.title()}"
            assert does in said and draws in said
            assert "with the sealed files on study and pushes to origin/study" in said
            asked = len(web.server.app.store.all())
            walk = Walk(root)
            press_part(web, walk, kind.title())
            assert jobs_since(web, asked) == [f"{kind}-prepare"]
            page = web.get("/study").body
            assert then in text_of(study_lead(page))
            assert "(stage" not in text_of(page)
            assert (
                "Submitting the answers on that page takes them in, commits"
                in text_of(page)
            )
            assert "pushes to origin/study" in text_of(page)
            # the part is not pressed twice: the answers are the person's
            assert 'action="/study/part"' not in page
            # the whole directory is committed with the rating; sealed/ is ignored until then
            assert plain_git(root, "status", "--short") == f"?? {where}/"
            assert (root / where / ".gitignore").read_text() == "sealed/\n"
            assert pushed()
            if kind == "coding":
                address = address_of(web, kind)
                served = web.get(f"{address}coding.html")
                answers = coding_download(served.body, tmp_path / "downloads")
                done = wait_job(
                    web, submit(web, f"{address}coding.html", served.body, answers)
                )
                assert done.exit_class == "ok", done.summary
                assert (
                    plain_git(root, "log", "-1", "--format=%s")
                    == "coding(core.calc): rating"
                )
                assert pushed() and plain_git(root, "status", "--short") == ""
                page = web.get("/study").body
                assert '<li class="done">Coding &#10003;</li>' in page
                assert lead_heading(page) == "Next: Report"


def test_the_report_is_one_press_that_writes_it_with_figures_commits_it_and_pushes(
    walks, tmp_path
):
    """The last part: one press writes the report with its figures, commits the files of the
    report in one commit with the message of the report button, and pushes."""
    shutil.copytree(walks["browser"].root.parent, tmp_path / "outer", symlinks=True)
    root = tmp_path / "outer" / "demo"
    (root / A / "REPORT.md").unlink(missing_ok=True)
    bare = with_upstream(root, tmp_path)
    before = plain_git(root, "rev-list", "--count", "HEAD")
    with interface(root) as web:
        said = text_of(study_lead(web.get("/study").body))
        assert "Report: writes the report with its figures" in said
        assert "commits the report files on study and pushes to origin/study" in said
        walk = Walk(root)
        press_part(web, walk, "Report")
        kinds = [j.kind for j in reversed(web.server.app.store.all())][-3:]
        assert kinds == ["report", "commit", "push"]
        assert plain_git(root, "rev-list", "--count", "HEAD") == str(int(before) + 1)
        assert (
            plain_git(root, "log", "-1", "--format=%s")
            == "docs(study): write the report of the study"
        )
        assert plain_git(root, "status", "--short") == ""
        committed = set(plain_git(root, "ls-files", A).splitlines())
        assert {f"{A}/REPORT.md", f"{A}/REPORT.html"} <= committed
        assert any(name.startswith(f"{A}/figures/") for name in committed)
        head = plain_git(root, "rev-parse", "HEAD")
        assert (
            plain_git(bare.parent, "--git-dir", str(bare), "rev-parse", "study") == head
        )
        page = web.get("/study").body
        assert page.count("&#10003;") == 7 or "Report &#10003;" in page


# --- the part Improve and the next study -------------------------------------------------------

I = f"{A}-improve"


@pytest.fixture(scope="module")
def reported(walks, tmp_path_factory) -> Path:
    """The study of the browser walk with its report committed, the templates of a study,
    and an upstream that holds everything: a finished study."""
    base = tmp_path_factory.mktemp("r5-reported")
    shutil.copytree(walks["browser"].root.parent, base / "outer", symlinks=True)
    root = base / "outer" / "demo"
    freeze_project.add_templates(root, commit=False)
    plain_git(root, "add", "templates")
    plain_git(root, "commit", "-q", "-m", "chore: the templates of a study")
    if not (root / A / "REPORT.md").is_file():
        assert babregen(root, "report", A)[0] == 0
    plain_git(root, "add", A)
    plain_git(root, "commit", "-q", "-m", "docs(study): write the report of the study")
    assert plain_git(root, "status", "--short") == ""
    with_upstream(root, base)
    return base


@pytest.fixture
def finished(reported, tmp_path, home) -> Path:
    """A copy of the finished study with an upstream of its own."""
    shutil.copytree(reported / "outer", tmp_path / "work" / "outer", symlinks=True)
    shutil.copytree(reported / "upstream.git", tmp_path / "work" / "upstream.git")
    root = tmp_path / "work" / "outer" / "demo"
    plain_git(root, "remote", "set-url", "origin", str(tmp_path / "work/upstream.git"))
    approve(root)
    return root


def improve_block(page: str) -> str:
    """The block of the page Study on the suggestions after a finished study."""
    return page.split('id="improve"', 1)[1].split("<h2>To finish", 1)[0]


def press_block(web, block: str) -> None:
    """Press the one form of `block` and wait for the chain."""
    action = re.search(r'<form method="post" action="([^"]+)"', block).group(1)
    reply = web.post(action, form_values(block))
    assert reply.status == 303, text_of(reply.body)[:600]
    wait_chain(web)


def suggest(web) -> None:
    """The press "Prepare the suggestions" of the finished study."""
    block = improve_block(web.get("/study").body)
    assert re.findall(r"<button[^>]*>(.*?)</button>", block) == [
        "Prepare the suggestions"
    ]
    press_block(web, block)


def decide(web, where: Path, *decisions: str):
    """The answers on the page of the suggestions, submitted from that page."""
    served_at = f"{address_of(web, 'improve')}improve.html"
    served = web.get(served_at)
    assert served.status == 200, served.body[:300]
    answers = improve_download(served.body, where, decisions)
    return wait_job(web, submit(web, served_at, served.body, answers))


def held(root: Path) -> dict[str, bytes]:
    """The files of the finished study."""
    return tree(root)


def test_the_suggestions_go_from_the_finished_study_to_commits_and_a_next_study(
    finished, tmp_path
):
    """The part Improve with a fake proposer: a press prepares, the person decides on the
    page, a press shows each accepted patch and commits it, and the page of the next study
    freezes a second study that names this one. No file of the finished study changes.
    """
    root, before = finished, held(finished)
    commits = int(plain_git(root, "rev-list", "--count", "HEAD"))
    loaded = ((MODEL, 32768),)
    with FakeServer({}, loaded=loaded) as model, interface(root) as web:
        point_at_the_model(web, model.url)
        page = web.get("/study").body
        assert "Improve: optional" in page and "Done: the study is finished" in text_of(
            page
        )
        said = text_of(improve_block(page))
        assert "lets the proposer suggest an evaluation for each gap" in said
        assert (
            "Start the next study" not in said
        )  # its press comes first or is left out
        suggest(web)
        page = web.get("/study").body
        assert "Decide on the suggestions" in study_lead(page), text_of(page)[:1500]
        assert "Optional" not in study_lead(page)
        assert plain_git(root, "status", "--short").strip().endswith("study-improve/")

        done = decide(web, tmp_path / "answers", "accept", "accept")
        assert done.exit_class == "ok", done.summary
        assert int(plain_git(root, "rev-list", "--count", "HEAD")) == commits + 1
        assert plain_git(root, "log", "-1", "--format=%s") == (
            "improve(core.calc): rating"
        )
        patches = sorted(p.name for p in (root / I / "patches").iterdir())
        assert len(patches) == 2 and plain_git(root, "status", "--short") == ""

        page = web.get("/study").body
        lead = page.split('<div class="lead', 1)[1].split("</form>", 1)[0]
        said = text_of(lead)
        assert "Next: apply and commit the accepted suggestions" in said
        assert "which makes 2 commits on study" in said, said
        for patch in patches:
            assert f"{I}/patches/{patch}" in said
        assert "a reader of 2 and 3 expects 5" in said  # the diff is on the page
        assert "It kills M003, M004." in said and "R5DECISION I1" in said
        press_block(web, lead)

        assert int(plain_git(root, "rev-list", "--count", "HEAD")) == commits + 3
        assert plain_git(root, "status", "--short") == ""
        assert plain_git(root, "rev-parse", "HEAD") == plain_git(
            root, "rev-parse", "@{upstream}"
        )
        page = web.get("/study").body
        said = text_of(improve_block(page))
        assert "Done: the study is finished" in text_of(page)
        assert "2 accepted suggestions applied" in said, said
        assert "PROV08" in said and UNIT in said  # babregen check and babregen stale
        assert 'href="/study/next"' in page
        assert held(root) == before

        page = web.get("/study/next").body
        said = text_of(page)
        assert "regen/runs/study-2" in said and "my-study-2-v1" in said
        assert "study-improve" in said and plain_git(root, "status", "--short") == ""
        # the unit of the applied suggestions and new seeds are marked
        choice = page.split('<section id="next-choice">', 1)[1].split("</section>")[0]
        assert re.findall(r'value="([^"]+)" checked', choice) == [UNIT, "new"]
        assert "an applied suggestion of regen/runs/study-improve touched" in (
            text_of(choice)
        )
        assert "Its seeds are 4 to 6 for each unit, 3 runs." in said
        assert 'name="digest"' in page, said[:2500]
        block = page[page.index('name="digest"') - 400 :]
        reply = web.post(
            "/freeze",
            {
                "digest": re.search(r'name="digest" value="([^"]+)"', block).group(1),
                "next": "on",
            },
        )
        done = wait_job(web, reply)
        assert done.exit_class == "ok", web.get(f"/jobs/{done.id}").body[:4000]
        page = web.get("/study").body
        assert "Prepare" in lead_heading(page)  # a new study, and no run was started
    assert held(root) == before
    assert not list((root / "regen/runs/study-2").glob("*-try*"))
    now = studyplan.load_ui(root)
    assert (now.protocol, now.study) == ("my-study-2", "study-2")
    assert now.plan is not None and now.plan.changes == ()
    assert (now.plan.units, now.plan.seeds) == ((UNIT,), (4, 5, 6))
    assert now.plan.follows == studyplan.Follows("study", "study-improve")
    assert plain_git(root, "tag", "--points-at", "HEAD") == "my-study-2-v1"
    assert plain_git(root, "status", "--short") == ""


def test_a_failed_commit_of_a_suggestion_is_told_and_the_next_press_goes_on(
    finished, tmp_path
):
    """The first commit is made and the second one is refused by a hook: the page keeps the
    part open and says what is left. After the cause is gone, one press applies the rest.
    """
    root = finished
    with interface(root) as web:
        suggest(web)
        decide(web, tmp_path / "answers", "accept", "accept")
        hook = Path(plain_git(root, "rev-parse", "--absolute-git-dir")) / "hooks"
        hook.mkdir(exist_ok=True)
        hook = hook / "pre-commit"
        hook.write_text(
            "#!/bin/sh\ngit log -1 --format=%b | grep -q '^Suggestion I' && exit 1\nexit 0\n"
        )
        hook.chmod(0o755)
        head = plain_git(root, "rev-parse", "HEAD")
        page = web.get("/study").body
        press_block(web, page.split('<div class="lead', 1)[1])
        assert plain_git(root, "rev-list", "--count", f"{head}..HEAD") == "1"
        page = web.get("/study").body
        said = text_of(page)
        assert "which makes 1 commit on study" in said, said[:3000]
        job = next(j for j in web.server.app.store.all() if j.kind == "improve-apply")
        result = text_of(web.get(f"/jobs/{job.id}").body)
        assert "1 of 2 accepted suggestions committed" in result
        assert "press again on the page Study" in result
        hook.unlink()
        press_block(web, page.split('<div class="lead', 1)[1])
        assert plain_git(root, "rev-list", "--count", f"{head}..HEAD") == "2"
        assert "2 accepted suggestions applied" in text_of(web.get("/study").body)


def test_files_that_are_not_committed_are_named_before_the_suggestions_are_applied(
    finished, tmp_path
):
    """``babregen improve apply`` needs a clean tree: the page names the files and offers
    no press until they are gone."""
    with interface(finished) as web:
        suggest(web)
        decide(web, tmp_path / "answers", "accept", "refuse")
        (finished / "notes.txt").write_text("mine\n")
        page = web.get("/study").body
        assert "notes.txt" in study_lead(page) and "<form" not in study_lead(page)
        (finished / "notes.txt").unlink()
        said = text_of(web.get("/study").body)
        assert "which makes 1 commit on study" in said


def test_without_an_accepted_suggestion_nothing_is_applied_and_the_study_can_go_on(
    finished, tmp_path
):
    """If the person refuses every suggestion the part is done at once. The plan of the
    next study then names this study and no suggestions."""
    loaded = ((MODEL, 32768),)
    with FakeServer({}, loaded=loaded) as model, interface(finished) as web:
        point_at_the_model(web, model.url)
        suggest(web)
        done = decide(web, tmp_path / "answers", "refuse", "refuse")
        said = text_of(web.get(f"/jobs/{done.id}").body)
        assert "No suggestion was accepted" in said and "refuse 2" in said
        page = web.get("/study").body
        assert "No suggestion was accepted, so nothing was applied." in page
        assert 'href="/study/next"' in page
        said = text_of(web.get("/study/next").body)
        assert "it follows regen/runs/study" in said and "study-improve" not in said
        assert "All units are marked, because no applied suggestion" in said


@pytest.mark.parametrize("lacks", ["proposer", "findings"])
def test_a_study_without_a_proposer_or_a_finding_ends_without_the_part(finished, lacks):
    """One plain sentence says what is missing, no press is offered, the study stays
    finished and the next study can start."""
    root = finished
    if lacks == "proposer":
        path = root / "regen" / "agents.toml"
        text = path.read_text(encoding="utf-8")
        path.write_text(text[: text.rindex("[[agent]]")], encoding="utf-8")
        expected = "no entry with the role improve-propose"
    else:
        verdicts = root / G / "verdicts.toml"
        verdicts.write_text(verdicts.read_text().replace('"gap"', '"output"'))
        report = root / A / "REPORT.md"
        report.write_text(report.read_text().replace("first candidates", "runs"))
        expected = "There is nothing to suggest for"
    plain_git(root, "commit", "-q", "-am", "test: the case")
    plain_git(root, "push", "-q")
    with interface(root) as web:
        page = web.get("/study").body
    said = text_of(improve_block(page))
    assert "Done: the study is finished" in text_of(page)
    assert expected in said and "<form" not in improve_block(page)
    assert 'href="/study/next"' in page


# --- the proposer and the python of a virtual environment ----------------------------------------


@pytest.mark.skipif(
    not Path(sys.executable).is_symlink() or sys.prefix == sys.base_prefix,
    reason="the tests do not run in a virtual environment whose python is a link",
)
def test_a_proposer_that_starts_with_the_python_of_an_environment_runs_in_it(
    coding_part, tmp_path
):
    """The first word of the command of a proposer is started by the path that a terminal
    would start it by, with its symbolic links kept. For ``.venv/bin/python script.py`` that
    is the interpreter of the environment, which can import what the environment holds. The
    approval stays bound to the resolved file."""
    root = coding_part
    mark = tmp_path / "prefix.txt"
    script = root / A / "which_python.py"
    script.write_text(
        "import runpy, sys\nfrom pathlib import Path\n"
        "Path(sys.argv[1]).write_text(sys.prefix + '\\n' + sys.base_prefix + '\\n')\n"
        "sys.argv[1:2] = []\n"
        f"runpy.run_path('{A}/propose_coding.py', run_name='__main__')\n"
    )
    (root / "regen" / "agents.toml").write_text(
        'format = 1\n\n[[agent]]\nrole = "coding-propose"\n'
        f'argv = ["{sys.executable}", "{A}/which_python.py", "{mark}", "{{pass}}", "{{dir}}"]\n'
        "timeout_s = 60\n"
    )
    plain_git(root, "add", "-A")
    plain_git(root, "commit", "-q", "-m", "the helper script of the study")
    assert approve(root) == 1
    with interface(root) as web:
        press_part(web, Walk(root), "Coding")
        ended = web.server.app.store.all()[0]
    assert (ended.kind, ended.exit_class) == ("coding-prepare", "ok"), ended.summary
    prefix, base_prefix = mark.read_text().split()
    assert (
        prefix == sys.prefix
    ), f"the job ran {prefix}, the terminal runs {sys.prefix} (base {base_prefix})"


def test_the_page_of_the_study_leads_through_the_machine_part(study):
    """Decision D8. A person who reads nothing but the page "Study" and presses every form
    as it opens reaches the gate: each control with its candidate, the mutation analysis
    with the limit of the plan, the canary, each run with its seed, the reproduction and
    the one commit. The headings are the path."""

    ui = studyplan.load_ui(study)
    plan = studyplan.StudyPlan(
        controls=(
            studyplan.Control("calc-positive", UNIT, "accepted"),
            studyplan.Control("calc-negative", UNIT, "rejected"),
        ),
        units=(UNIT,),
        seeds=(1, 2),
        mutate_timeout=10,
        generator=studyplan.Generator(MODEL, MODEL_SHA, 32768, "qwen4", "off"),
    )
    studyplan.write_ui(
        study, studyplan.UiConfig(protocol=ui.protocol, study=ui.study, plan=plan)
    )
    plain_git(study, "commit", "-q", "-m", "chore(regen): the plan", "regen/ui.toml")
    approve(study)
    with simple_model() as model, interface(study) as web:
        point_at_the_model(web, model.url)
        files_that_no_command_writes(study)
        walk = Walk(study)
        read = []
        for part in ("Calibrate", "Run", "Reproduce"):
            read.append(lead_heading(web.get("/study").body))
            assert whole_part(web, walk, part) == 1
        read.append(lead_heading(web.get("/study").body))
        with (
            pytest.MonkeyPatch.context() as patch,
            tempfile.TemporaryDirectory() as tmp,
        ):
            fixed_draws_in_children(Path(tmp), patch)
            press_part(web, walk, "Gate")
        last = web.get("/study").body
    assert read == ["Next: Calibrate", "Next: Run", "Next: Reproduce", "Next: Gate"]
    assert [j for j in walk.said if j.startswith("press ")] == [
        "press Next: Calibrate",
        "press Next: Run",
        "press Next: Reproduce",
        "press Next: Gate",
    ]
    # the press prepares the gate and builds its page: the rating is next
    assert "Next: rate the survivors" in text_of(last)
    assert "commit seal.toml" not in text_of(study_lead(last))
    assert "operate_gate" not in last and "Type this in a terminal" not in last
    assert "This step has no button" not in last
