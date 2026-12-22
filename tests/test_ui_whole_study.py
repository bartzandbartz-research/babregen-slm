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

import pytest
from babregen import studyplan
from babregen.review import gate, load, vocab
from conftest import git_available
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
    free_port,
    freeze,
    history,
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
    walk_browser,
    walk_terminal,
    whole_part,
)
from ui_review_helpers import address_of, give, press, wait_job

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
    holds no file of the coding, which the check of a coding needs ("committed once").
    """
    shutil.copytree(
        walks["browser"].root.parent, tmp_path / "work" / "outer", symlinks=True
    )
    root = tmp_path / "work" / "outer" / "demo"
    first = plain_git(root, "log", "--format=%H", "--grep=^coding: own answers$")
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
    parts below it. The layout is that of babregen 0.29.0."""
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
            return "\n".join(rest[:end]).strip()
    raise AssertionError(f"the report has no section {name}")


# --- goal (i) c: one walk of a whole study in the browser ------------------------------------


def test_the_browser_path_walks_a_whole_study_to_the_committed_archive(walks):
    """Every part of the browser page is one press of the page Study, apart from what the
    page itself leaves to the person: the candidates of the controls, the approval of the
    agents, the rating, the two submissions of the coding and the last listing. The walk is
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
    assert said["gate intake"].startswith("ok: taken in: 2 ratings, committed ")
    for role in ("coding-propose", "coding-check"):
        assert f"agent: Run the {role} agent: ok: the {role} agent ended" in jobs
    for page in ("own", "final"):
        assert f"review-page: Build a page of {C}: ok: built coding-{page}.html" in jobs
    assert "coding-check: Check every quotation: ok: 0 problems" in jobs
    assert said["coding intake final"].startswith("ok: taken in: final, committed ")
    assert said["coding intake own"].startswith("ok: taken in: own, committed ")
    assert said["coding check"] == "ok: 0 problems"
    assert "every stage of the study is done" in said["study at the end"]
    assert "Report: runs" not in said["study at the end"]
    assert said["check --strict"].startswith("exit 0")
    assert said["git status --short"] == ""
    assert said["report"].endswith("report: 5 runs, 0 deviations, 3 recommendations\n")
    names = [message for message, _ in walks["browser"].commits]
    assert names == [
        "chore(regen): record the controls, the mutation analysis and the runs of the study",
        "gate(core.calc): rating",
        "coding: own answers",
        "coding: final answers",
    ]


def test_a_person_makes_at_most_ten_presses_from_the_freeze_to_the_pushed_report(
    walks,
):
    """Before the parts, the walk below made 41 requests that change something, for the
    controls, the runs, the reproduction, the gate and the coding alone, and each long
    step was a preview and a start. Now the parts and the one rating are the presses.
    The report is one more press (`test_the_report_is_one_press`), and the coding is four
    more: a study with one rejected run has two presses of the part Coding and two
    submissions, so that no person makes more than 12 presses from the freeze to the
    pushed report."""
    said = walks["browser"].said
    before_the_coding = int(said["posts before the coding"])
    # Prepare, Calibrate, Run twice (an aborted run ends the chain), Reproduce, Gate, and
    # the one submission of the rating
    assert before_the_coding == 7, said["seen"]
    # Coding: the press that starts it and builds the own page, the submission of the own
    # answers, the press that runs the agents and builds the final page, the submission
    assert int(said["posts of the coding"]) - before_the_coding == 4, said["seen"]
    assert before_the_coding + 4 + 1 == 12  # + the report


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
    a fixed time), the draws of the gate (a fixed source in both walks)."""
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
    """Four commits after the freeze in both. The differences, both named by the pages:
    the messages and the logs (terminal only). The gate is one commit with the same files.
    """
    terminal, browser = walks["terminal"].commits, walks["browser"].commits
    assert len(terminal) == len(browser) == 4
    assert [m for m, _ in terminal] == [
        MACHINE_MESSAGE_TERMINAL,
        "gate: rating",
        "coding: own answers",
        "coding: final answers",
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
    assert files(terminal, 3) == files(browser, 3)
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


def test_the_coding_started_by_the_link_of_the_page_study_codes_no_control(
    machine_part, tmp_path
):
    """The form of the coding of a study listed the rejected run and the two rejected
    controls in one list, "Rejected runs". A person who ticked what was offered coded the
    controls, and ``babregen report`` wrote a recommendation of priority high about the
    generator "for 2 rejected runs of an unknown unit". The form now lists the runs only,
    and the row of the overview counts the runs only."""
    root = machine_part
    with interface(root) as web:
        row = study_table(web.get("/study").body)["coding"]
        assert row["action"] == "start the coding"
        assert row["holds"] == "not started: 1 rejected run"
        form = web.get(str(row["href"])).body
        offered = re.findall(r'name="runs" value="([^"]+)"', form)
        assert offered and not [name for name in offered if "/controls/" in name]
        assert "A control is no run" in text_of(form)
        control = f"{A}/controls/calc-negative"
        assert web.post("/step/coding-start", {"runs": [control]}).status == 400
        started = wait_job(web, web.post("/step/coding-start", {"runs": offered}))
        assert started.summary == "1 run opened"


def test_the_report_names_a_coded_control_of_an_older_study(machine_part, tmp_path):
    """Decision D7. A coding that holds a control, made before the form listed the runs
    only or in a terminal, is named by the report as a deviation."""
    root = machine_part
    place = root / A / "coding"
    place.mkdir()
    (place / "answers-final.toml").write_text(
        '[[run]]\nname = "calc-negative"\ncategory = "specification"\n'
        'confidence = "high"\nreason = "a control"\n'
    )
    _, report = report_of(root, tmp_path)
    deviations = section(report, "Deviations")
    assert (
        "the coding holds 1 entries that are no run of the study (calc-negative)"
        in deviations
    )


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
    """A seed whose draw takes the mutant `drawn` of `honest` and no other."""
    for n in range(10_000):
        seed = f"{n:064x}"
        if list(gate.draw(seed, honest, vocab.PLANT_PROBABILITY)) == [drawn]:
            return seed
    raise AssertionError("no seed draws the mutant alone")


def test_a_study_with_a_drawn_mutant_names_it_after_the_submission_and_in_the_report(
    machine_part, tmp_path
):
    """The seed of the draw is forced so that one of the two survivors is drawn. Before the
    submission no answer of the interface names the planted verdict or says that a mutant
    was drawn. The person follows the planted proposal: the result of the one submission
    names the mutant with its planted verdict, its honest verdict and the rating, and says
    that the rating stands and that the report names it. The study goes on through the
    coding to the report, which names the mutant."""
    root = machine_part
    survivors = [
        f"{UNIT}:{row['id']}"
        for row in load(root / A / "mutation" / f"{STEM}.toml", "mutation")["mutant"]
        if not row["killed"]
    ]
    drawn = survivors[1]
    seed = drawing_seed(drawn, dict.fromkeys(survivors, "gap"))
    planted = gate.draw(seed, dict.fromkeys(survivors, "gap"))[drawn]
    mutant = drawn.rsplit(":", 1)[1]
    downloads = tmp_path / "downloads"
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as tmp:
        fixed_draws_in_children(Path(tmp), patch, seed)
        with interface(root) as web:
            walk = Walk(root)
            done = browser_gate(web, downloads, walk, {mutant: planted})
            for what, body in web.seen:
                if what != f"GET /jobs/{done.id}":
                    assert (
                        "planted verdict" not in body and " planted, " not in body
                    ), what
            result = web.get(f"/jobs/{done.id}").body
            said = text_of(result)
            assert "1 of the 2 proposals was planted" in said, said[:2000]
            row = re.search(rf"<tr><td>[^<]*{mutant}</td>(.*?)</tr>", result, re.DOTALL)
            assert row, said[:2000]
            assert re.findall(r"<td>([^<]*)</td>", row[1]) == [
                planted,
                "gap",
                planted,
                "yes",
            ]
            assert "Your rating is the planted verdict for 1 of them." in said
            assert "the report of the study names the mutant" in said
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
        "coding: own answers",
    ]
    report = (root / A / "REPORT.md").read_text(encoding="utf-8")
    assert mutant in section(report, "Deviations") or f"{mutant}" in report
    assert "planted" in report
    assert plain_git(root, "status", "--short") == ""


# --- the parts Gate and Report -------------------------------------------------------------------


def with_upstream(root: Path, tmp_path: Path) -> Path:
    """A bare repository as the upstream of the branch of the study."""
    bare = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    plain_git(root, "remote", "add", "origin", str(bare))
    plain_git(root, "push", "-q", "-u", "origin", "study")
    return bare


def test_the_gate_part_prepares_the_gate_and_stops_at_the_rating(
    machine_part, tmp_path
):
    """One press: the gate is prepared and sealed and its page is built, in one job. The
    chain stops BEFORE the rating, which is the person's, and commits nothing: the one
    submission does. That nothing sealed is shown on the way is tested in
    `test_ui_review_blindness`."""
    root = machine_part
    bare = with_upstream(root, tmp_path)
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as tmp:
        fixed_draws_in_children(Path(tmp), patch)
        with interface(root) as web:
            said = text_of(study_lead(web.get("/study").body))
            assert "Gate: lets the proposer write a proposal for every survivor" in said
            assert "makes the sealed draw and the planted proposals" in said
            assert (
                "commits it with the sealed files on study and pushes to origin/study"
                in said
            )
            asked = len(web.server.app.store.all())
            walk = Walk(root)
            press_part(web, walk, "Gate")
            kinds = [j.kind for j in reversed(web.server.app.store.all())][asked:]
            assert kinds == ["gate-prepare"]
            page = web.get("/study").body
            assert "Next: rate the survivors" in text_of(study_lead(page))
            assert "(stage" not in text_of(page)
            assert (
                "Submitting the answers on that page takes them in, commits"
                in text_of(page)
            )
            assert "pushes to origin/study" in text_of(page)
            # the whole gate is committed with the rating; sealed/ is ignored until then
            assert plain_git(root, "status", "--short") == f"?? {G}/"
            assert (root / G / ".gitignore").read_text() == "sealed/\n"
            head = plain_git(root, "rev-parse", "HEAD")
            assert (
                plain_git(bare.parent, "--git-dir", str(bare), "rev-parse", "study")
                == head
            )


def test_the_coding_part_starts_the_coding_stops_at_the_own_answers_and_goes_on_after_their_commit(
    coding_part, tmp_path
):
    """The study has one rejected run. The first press starts the coding and builds the page
    of the own answers, commits nothing and stops where the answers are the person's. The
    press is not offered, and a forced one is refused, until the submission has committed
    and pushed the own answers. The second press runs the proposing agent, the checking agent
    and the check, builds the page of the final answers and commits nothing; the submission of
    that page commits and pushes."""
    root = coding_part
    bare = with_upstream(root, tmp_path)
    downloads = tmp_path / "downloads"

    def pushed() -> bool:
        head = plain_git(root, "rev-parse", "HEAD")
        return (
            plain_git(bare.parent, "--git-dir", str(bare), "rev-parse", "study") == head
        )

    with interface(root) as web:
        page = web.get("/study").body
        said = text_of(study_lead(page))
        assert lead_heading(page) == "Next: Coding"
        assert (
            "Coding: starts the coding of the rejected runs and builds the page of your own answers"
            in said
        )
        assert (
            "commits them on study as 'coding: own answers' or 'coding: final answers' "
            "and pushes to origin/study." in said
        )  # fmt: skip
        assert '<li class="here" aria-current="step">Coding</li>' in page
        commits = plain_git(root, "rev-list", "--count", "HEAD")
        asked = len(web.server.app.store.all())
        press_part(web, Walk(root), "Coding")
        assert jobs_since(web, asked) == ["coding-start", "review-page"]
        assert plain_git(root, "rev-list", "--count", "HEAD") == commits
        assert plain_git(root, "status", "--short") == f"?? {C}/"
        assert not list((root / C / "proposals").glob("*"))  # nothing is proposed yet
        page = web.get("/study").body
        said = text_of(study_lead(page))
        assert "Next: code the rejected runs (own answers)" in said
        assert "Submitting the answers on that page takes them in, commits" in text_of(
            page
        )
        assert "pushes to origin/study" in text_of(page)
        assert 'action="/study/part"' not in page
        sent = {"part": "5", "seen": "0" * 16}
        assert web.post("/study/part", sent).status == 409
        address = address_of(web, "coding")
        assert web.post(f"{address}agent", {"role": "coding-propose"}).status == 409
        served_at = f"{address}coding-own.html"
        served = web.get(served_at)
        answers = coding_download(root, "own", served.body, downloads)
        done = wait_job(web, submit(web, served_at, served.body, answers))
        assert done.exit_class == "ok", done.summary
        assert plain_git(root, "log", "-1", "--format=%s") == "coding: own answers"
        assert pushed()
        commits = plain_git(root, "rev-list", "--count", "HEAD")
        # the second press
        page = web.get("/study").body
        assert lead_heading(page) == "Continue: Coding"
        asked = len(web.server.app.store.all())
        press_part(web, Walk(root), "Coding")
        assert jobs_since(web, asked) == [
            "agent",
            "agent",
            "coding-check",
            "review-page",
        ]
        assert plain_git(root, "rev-list", "--count", "HEAD") == commits
        page = web.get("/study").body
        assert "Next: code the rejected runs (final answers)" in text_of(
            study_lead(page)
        )
        served_at = f"{address}coding-final.html"
        served = web.get(served_at)
        answers = coding_download(root, "final", served.body, downloads)
        done = wait_job(web, submit(web, served_at, served.body, answers))
        assert done.exit_class == "ok", done.summary
        assert plain_git(root, "log", "-1", "--format=%s") == "coding: final answers"
        assert pushed()
        assert plain_git(root, "status", "--short") == ""
        page = web.get("/study").body
        assert '<li class="done">Coding &#10003;</li>' in page
        assert lead_heading(page) == "Next: Report"


def test_the_coding_part_runs_no_agent_before_the_own_answers_are_committed(
    coding_part, tmp_path
):
    """The own answers are taken in by the upload of the directory page, which commits
    nothing. Until the commit of ``answers-own.toml`` the part offers no press, a forced press
    is refused, and no agent has run: the own answer comes first by construction."""
    root = coding_part
    with interface(root) as web:
        asked = len(web.server.app.store.all())  # the copy holds the jobs of the walk
        press_part(web, Walk(root), "Coding")
        address = address_of(web, "coding")
        served = web.get(f"{address}coding-own.html")
        answers = coding_download(root, "own", served.body, tmp_path / "downloads")
        assert wait_job(web, give(web, address, answers)).exit_class == "ok"
        page = web.get("/study").body
        assert 'action="/study/part"' not in page
        assert web.post("/study/part", {"part": "5", "seen": "0" * 16}).status == 409
        assert "agent" not in jobs_since(web, asked)
        assert not list((root / C / "proposals").glob("*"))
        assert wait_job(web, press(web, address, "commit")).exit_class == "ok"
        assert lead_heading(web.get("/study").body) == "Continue: Coding"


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


# --- the agent button and the python of a virtual environment ----------------------------------


@pytest.mark.skipif(
    not Path(sys.executable).is_symlink() or sys.prefix == sys.base_prefix,
    reason="the tests do not run in a virtual environment whose python is a link",
)
def test_an_agent_command_that_starts_with_the_python_of_an_environment_runs_in_it(
    machine_part, tmp_path
):
    """The first word of an agent command is started by the path that a terminal would
    start it by, with its symbolic links kept. For ``.venv/bin/python script.py`` that is the
    interpreter of the environment, which can import what the environment holds. The
    approval stays bound to the resolved file."""
    root = machine_part
    script = root / A / "which_python.py"
    script.write_text(
        "import sys\nfrom pathlib import Path\n"
        "Path(sys.argv[1]).write_text(sys.prefix + '\\n' + sys.base_prefix + '\\n')\n"
    )
    # a helper script of a study is committed, as at the freeze of the tutorial: a file
    # of the study directory that is not committed keeps `coding start` from starting
    plain_git(root, "add", f"{A}/which_python.py")
    plain_git(root, "commit", "-q", "-m", "the helper script of the study")
    mark = tmp_path / "prefix.txt"
    (root / "regen" / "agents.toml").write_text(
        'format = 1\n\n[[agent]]\nrole = "coding-propose"\n'
        f'argv = ["{sys.executable}", "{A}/which_python.py", "{mark}", "{{brief}}"]\n'
        "timeout_s = 60\n"
    )
    assert approve(root) == 1
    code, out = babregen(root, "coding", "start", C, f"{A}/{STEM}-seed2-try1")
    assert code == 0, out
    with interface(root) as web:
        address = address_of(web, "coding")
        assert wait_job(web, press(web, address, "page")).exit_class == "ok"
        page = web.get(f"{address}coding-own.html").body
        own = coding_download(root, "own", page, tmp_path / "downloads")
        assert wait_job(web, give(web, address, own)).exit_class == "ok"
        assert wait_job(web, press(web, address, "commit")).exit_class == "ok"
        assert "Run the proposing agent" in web.get(address).body
        ended = wait_job(web, web.post(f"{address}agent", {"role": "coding-propose"}))
    assert ended.exit_class == "ok", ended.summary
    prefix, base_prefix = mark.read_text().split()
    assert (
        prefix == sys.prefix
    ), f"the button ran {prefix}, the terminal runs {sys.prefix} (base {base_prefix})"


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
