# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: the commit of the machine part, the counters of the top
bar, the reload of the pages and files that cannot be read.

A test asserts what would be right; a test that FAILS is a finding. The tests named
``test_sound_...`` record what holds.
"""

from __future__ import annotations

import os
import re
from html import unescape
from types import SimpleNamespace

import pytest
from babregen import studyfacts, studyplan
from babregen.review.vocab import CODING_VOCABULARY
from conftest import git
from machine_file import write_machine
from ui_client import Client, running
from ui_longhelp import fixture_report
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

from babregen_slm.ui import config, routes
from babregen_slm.ui.jobs import Outcome
from babregen_slm.ui.project import Project
from babregen_slm.ui.routes import server_ready as SERVER_READY  # before a fixture

pytestmark = pytest.mark.regen


MACHINE = "commit of the machine part"


def committed_machine_part(sub) -> None:
    """A closed machine part, committed, with the study named in regen/ui.toml."""
    head = {"commit": git(sub, "rev-parse", "HEAD")}
    run_toml(sub / STUDY / "controls" / "calc-negative", accepted=False, base=head)
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=0)
    (sub / STUDY / "canary").mkdir()
    (sub / STUDY / "canary" / "run.toml").write_text(
        'unit = "core.calc"\nprotocol = "canary"\nstatus = "completed"\n'
    )
    run(sub, "core.calc-seed1-try1", accepted=True, base=head)
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1", accepted=True)
    name_the_study(sub)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "the machine part")


# --- R3-20: what the machine part is -----------------------------------------------------


def test_a_practice_coding_and_the_report_are_no_machine_part(sub):
    """R3-20. `study_changes` takes every file of the study directory outside ``gate/`` and
    ``coding/``. The tutorial puts two more things there after the commit of the machine
    part: the practice coding (``practice/coding``) and the report (``REPORT.md``,
    ``REPORT.html``, ``figures/``). Each makes the stage "commit of the machine part" the
    next one again, with the fixed message "record the controls, the mutation analysis
    and the runs of the study"."""
    committed_machine_part(sub)
    assert studyfacts.study_changes(sub, STUDY) == [] and upcoming(sub) == []
    practice = sub / STUDY / "practice" / "coding"
    practice.mkdir(parents=True)
    (practice / "coding.toml").write_text(f'vocabulary = "{CODING_VOCABULARY}"\n')
    (sub / STUDY / "REPORT.md").write_text("# report\n")
    taken = studyfacts.study_changes(sub, STUDY)
    assert upcoming(sub) == [], f"next: {upcoming(sub)}, files: {taken}"


def test_a_removed_file_of_the_machine_part_is_counted(sub):
    """R3-21. The step rescore says "Remove the directory in a terminal to rescore again".
    After the removal of a committed directory git has changes below the study, the stage
    says "nothing to commit", and no button commits the removal: `study_changes` counts
    files on disk only."""
    committed_machine_part(sub)
    import shutil

    shutil.rmtree(sub / STUDY / "rescore")
    dirty = git(sub, "status", "--porcelain", "--", STUDY)
    assert dirty.startswith(("D ", " D"))
    assert stages(sub)[MACHINE].holds != "nothing to commit"


# --- R3-22: the counter of the top bar ----------------------------------------------------


def test_the_counter_of_the_bar_and_the_row_of_the_study_count_the_same(sub):
    """R3-22 (known finding 7). "not committed" of the top bar counts the files that a job
    of the interface wrote and that are not clean (`routes._not_committed`). The row of
    the study counts by git. Files that a terminal wrote show in the row and not in the
    bar; the bar is shown on every page."""
    name_the_study(sub)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "name the study")
    run(sub, "core.calc-seed1-try1", accepted=True)  # written without a job
    with running(sub) as server:
        web = Client(server)
        web.login()
        page = web.get("/study").body
        other = web.get("/jobs").body
    counter = r"(?:not committed|waits for the commit of Reproduce): (\d+)"
    bar = int(re.search(counter, text_of(page.split("<main>")[0]))[1])
    row = int(
        re.search(r"not committed: (\d+) files", study_table(page)[MACHINE][0])[1]
    )
    assert re.search(f"{counter}", text_of(other.split("<main>")[0]))[1] == str(bar)
    assert bar == row, f"the bar says {bar}, the row of the study says {row}"


def test_the_counter_returns_to_zero_when_everything_is_committed(sub):
    """R3-23. A file that a job wrote, that was committed and later removed with a commit
    (the ``.gitignore`` of a gate at its commit, a ``rescore`` directory that was
    removed to rescore again) counts as not committed for ever: `_git.states` calls a path
    that is neither on disk nor in HEAD "untracked"."""
    with running(sub) as server:
        web = Client(server)
        web.login()
        path = sub / "regen" / "runs" / "gate" / ".gitignore"

        def work() -> Outcome:
            path.parent.mkdir(parents=True)
            path.write_text("sealed/\n")
            return Outcome("ok", "written", files=("regen/runs/gate/.gitignore",))

        server.app.store.run("setup", "Write a file", {}, work, writes=True)
        git(sub, "add", "-A")
        git(sub, "commit", "-q", "-m", "gate: seal")
        path.unlink()
        git(sub, "add", "-A")
        git(sub, "commit", "-q", "-m", "gate: rating")
        assert git(sub, "status", "--porcelain") == ""  # everything is committed
        page = web.get("/").body
    assert "not committed: 0" in text_of(page.split("<main>")[0])


# --- the commit itself -------------------------------------------------------------------


def test_a_file_that_appears_between_the_page_and_the_button_stops_the_commit(
    sub,
):
    """Sound: the page showed four files; a fifth appears, and one changes, before the
    button is pressed. Nothing is committed and the job says why."""
    name_the_study(sub)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "name the study")
    run(sub, "core.calc-seed1-try1", accepted=True)
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1", accepted=True)
    before = git(sub, "rev-parse", "HEAD")
    with running(sub) as server:
        web = Client(server)
        web.login()
        page = web.get("/study/commit").body
        digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page)[1]
        (sub / STUDY / "core.calc-seed1-try1" / "late.txt").write_text("late\n")
        new = web.post("/study/commit", {"digest": digest})
        said = web.get(new.headers["location"]).body
        (sub / STUDY / "core.calc-seed1-try1" / "late.txt").unlink()
        (sub / STUDY / "core.calc-seed1-try1" / "candidate.py").write_text("x = 2\n")
        changed = web.post("/study/commit", {"digest": digest})
        after = web.get(changed.headers["location"]).body
    assert git(sub, "rev-parse", "HEAD") == before
    for body in (said, after):
        assert "A file changed since the page was shown; reload the page." in body
        assert '<span class="badge failed">failed</span>' in body


def test_ignored_files_and_the_gate_stay_out_of_the_commit(sub):
    """Sound: a file that git ignores, the gate, the coding of the study and everything
    below ``sealed`` or ``proposals`` are not listed; a result of a repeated step is."""
    (sub / ".gitignore").write_text("*.log\n")
    git(sub, "add", ".gitignore")
    git(sub, "commit", "-q", "-m", "ignore")
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml")
    fixture_report(sub, f"{STUDY}/mutation/core.calc-r2.toml")
    for rel in ("gate/gate.toml", "coding/coding.toml", "x/sealed/a.toml", "run.log"):
        (sub / STUDY / rel).parent.mkdir(parents=True, exist_ok=True)
        (sub / STUDY / rel).write_text("x = 1\n")
    assert studyfacts.study_changes(sub, STUDY) == [
        f"{STUDY}/mutation/core.calc-r2.toml",
        f"{STUDY}/mutation/core.calc.toml",
    ]


# --- the reload ----------------------------------------------------------------------------


def test_the_setup_page_never_reloads_and_the_page_study_reloads_only_for_a_job(sub):
    """Sound: the setup page holds the form of the study directory, so it never reloads
    itself, and a reload would empty what is typed. The page Study holds no field to type
    in, and it reloads only while a job runs or a chain is on, not for a gate that is
    started and not sealed. R3-24 (reading only) is what
    it does hide: the list "The results of the study" is a ``<details>`` without
    ``open``, which every reload closes again."""
    from babregen import load_spec
    from babregen.review import gate

    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml")
    with pytest.raises(gate.Failed):  # a preparation that stops at its proposer
        gate.prepare(
            load_spec(sub),
            sub / STUDY / "gate",
            [sub / STUDY / "mutation" / "core.calc.toml"],
            ["/usr/bin/false"],
        )
    name_the_study(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        setup = web.get("/").body
        page = web.get("/study").body
    assert 'data-refresh="0"' in setup
    main = page.split("<main>", 1)[1].split("</main>")[0]
    assert 'data-refresh="0"' in page and 'data-refresh="10"' not in page
    assert not re.search(r"<(textarea|select)\b|<input type=\"text\"", main)
    # the panel of the coach beside it holds buttons and no field either
    assert not re.search(r"<(textarea|select)\b", page)
    assert "<details><summary>The results of the study (" in main


# --- R3-25: files that cannot be read ---------------------------------------------------------

ODD_RUNS = {
    "generator is a text": 'unit = "core.calc"\nprotocol = "regeneration"\n'
    'status = "completed"\naccepted = true\ngenerator = "qwen"\n',
    "generator is a list": 'unit = "core.calc"\nprotocol = "regeneration"\n'
    'status = "completed"\naccepted = true\ngenerator = [1]\n',
    "unit is a list": 'unit = ["core.calc"]\nprotocol = "regeneration"\n'
    'status = "completed"\naccepted = true\n',
    "status is a number": 'unit = "core.calc"\nprotocol = "regeneration"\nstatus = 3\n',
    "started is a date": 'unit = "core.calc"\nprotocol = "regeneration"\n'
    'status = "completed"\naccepted = true\nstarted = 2026-01-02T00:00:00Z\n',
    "empty": "",
    "not utf-8": b"\xff\xfe unit",
    "not toml": "unit = = 3\n",
}


@pytest.mark.parametrize("case", sorted(ODD_RUNS))
def test_one_odd_run_record_does_not_take_the_pages_down(sub, case):
    """R3-25. A ``run.toml`` in the place of the runs that is TOML but not of the shape of
    a run must show as a file that cannot be read and leave the rest of the page."""
    name_the_study(sub)
    run(sub, "core.calc-seed1-try1", accepted=True)
    odd = sub / STUDY / "core.calc-seed2-try1"
    odd.mkdir()
    content = ODD_RUNS[case]
    if isinstance(content, bytes):
        (odd / "run.toml").write_bytes(content)
    else:
        (odd / "run.toml").write_text(content)
    with running(sub) as server:
        web = Client(server)
        web.login()
        reply = web.get("/study")
        setup = web.get("/")
    assert reply.status == 200, f"{case}: {reply.status} {text_of(reply.body)[-300:]}"
    assert setup.status == 200, f"{case}: {setup.status} {text_of(setup.body)[-300:]}"
    assert "core.calc-seed1-try1" in reply.body  # the good run is still listed


ODD_REPORTS = {
    "unit is a list": {"unit": ["samplepkg.core.calc"]},
    "evaluations is a text": {"evaluations": "tests/test_regen_eval_calc.py"},
    "evaluations hold a number": {"evaluations": [3]},
    "module is a number": {"module": 3},
    "module is a directory": {"module": "src/samplepkg/core"},
    "planted is a text": {"planted": "four"},
    "base is a number": {"base": 7},
}


@pytest.mark.parametrize("case", sorted(ODD_REPORTS))
def test_one_odd_mutation_report_does_not_take_the_pages_down(sub, case):
    """R3-25, the same for a mutation report of the study."""
    import tomllib

    from babregen.review import dump

    name_the_study(sub)
    good = fixture_report(sub, f"{STUDY}/mutation/core.calc.toml")
    data = tomllib.loads(good.read_text()) | ODD_REPORTS[case]
    key, value = next(iter(ODD_REPORTS[case].items()))
    try:
        text = dump("mutation", data)
    except (TypeError, ValueError, KeyError, AttributeError):
        # the writer of the tool refuses the shape: write the line by hand
        line = f"{key} = {value!r}".replace("'", '"')
        text = re.sub(rf"(?m)^{key} = .*$", line, good.read_text(), count=1)
    good.write_text(text)
    assert tomllib.loads(good.read_text())[key] == value  # the file has the odd shape
    with running(sub) as server:
        web = Client(server)
        web.login()
        reply = web.get("/study")
        setup = web.get("/")
    assert reply.status == 200, f"{case}: {reply.status} {text_of(reply.body)[-300:]}"
    assert setup.status == 200, f"{case}: {setup.status} {text_of(setup.body)[-300:]}"


def test_a_file_without_the_right_to_read_is_listed_and_the_page_goes_on(sub):
    """Sound: a ``run.toml`` and a mutation report that the server may not read are listed
    under "Files that cannot be read"; the rest of the page is there."""
    if os.geteuid() == 0:
        pytest.skip("root reads every file")
    name_the_study(sub)
    run(sub, "core.calc-seed1-try1", accepted=True)
    run(sub, "core.calc-seed2-try1", 2, accepted=True)
    locked = sub / STUDY / "core.calc-seed2-try1" / "run.toml"
    locked.chmod(0)
    try:
        with running(sub) as server:
            web = Client(server)
            web.login()
            reply = web.get("/")
            study = web.get("/study")
    finally:
        locked.chmod(0o644)
    assert reply.status == 200 and study.status == 200
    assert "Files that cannot be read" in reply.body
    assert "core.calc-seed2-try1/run.toml" in reply.body
    assert "1 run: 1 accepted" in text_of(study.body)


def test_a_record_that_cannot_be_read_is_said_in_the_table_of_the_study(sub):
    """R3-26. A run record of the study that is not TOML is listed at the foot of the page
    under "Files that cannot be read". The table of the study counts without it and can
    say "Every stage is done. Write the report in a terminal", and ``babregen report``
    then refuses the whole study because of that file."""
    from babregen._tools import ConfigurationError

    committed_machine_part(sub)
    bad = sub / STUDY / "core.calc-seed2-try1"
    bad.mkdir()
    (bad / "run.toml").write_text("unit = = 3\n")
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "a damaged record")
    with pytest.raises(ConfigurationError, match="is not a TOML file"):
        report(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        page = web.get("/").body
        study = text_of(web.get("/study").body)
    assert "Files that cannot be read" in page  # sound: it is listed
    assert "Every stage is done" not in study, study


# --- the setup page --------------------------------------------------------------------------


def test_the_setup_page_has_no_route_that_chooses_directories():
    """A study is the only kind of work: there is nothing to choose below the project. The
    path is the one that the setup page posted to in the releases before 0.14."""
    assert routes.resolve("POST", "/pilots") is None
    assert routes.resolve("GET", "/pilots") is None


def test_a_run_does_not_start_against_a_server_that_is_not_ready(
    browser, sub, monkeypatch
):
    """A run against a server that was down was recorded as aborted and cost one of the
    tries of the study, and nothing asked the server first (walk of 2026-12-11)."""
    monkeypatch.setattr(routes, "server_ready", SERVER_READY)
    machine = config.MachineConfig(None, config.LocalOptions("http://127.0.0.1:9"))
    write_machine(Project.open(sub).state_dir, machine)
    made = studyplan.Generator("fake-model", "ab" * 32, 32768, "chatml", "off")
    studyplan.write_ui(
        sub,
        studyplan.UiConfig(
            protocol="why-add", study="study", plan=studyplan.StudyPlan(generator=made)
        ),
    )
    run_toml(sub / STUDY / "canary", protocol="canary")
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "protocol")
    fields = {"unit": "samplepkg.core.calc", "attempts": "1", "seed": "5"}
    page = browser.get(
        browser.post("/step/run", {**fields, "phase": "preview"}).headers["location"]
    ).body
    form = re.search(
        r'<form method="post" action="/step/run">(.*?)</form>', page, re.DOTALL
    ).group(1)
    posted = {
        name: unescape(value)
        for name, value in re.findall(r'name="([a-z0-9_]+)" value="([^"]*)"', form)
    }
    posted.pop("token")
    reply = browser.post("/step/run", posted)
    assert reply.status == 409, reply.body
    assert "The run was not started" in reply.body and "no try" in reply.body
    assert "did not answer" in reply.body
    records = list((sub / "regen" / "runs").glob("**/run.toml"))
    assert records == [sub / STUDY / "canary" / "run.toml"]  # the canary of the setup
    jobs = Project.open(sub).state_dir / "jobs"
    assert len(list(jobs.iterdir())) == 1  # the preview, and no job of a run


def test_every_page_holds_the_panel_of_the_coach_and_the_bar_has_no_entry_for_it(sub):
    """To ask about a step, a person left the step for the page of the coach (study of
    2026-12-11)."""
    with running(sub) as server:
        web = Client(server)
        web.login()
        for address in ("/", "/study", "/jobs"):
            page = web.get(address).body
            panel = page.split('<aside id="coach"', 1)[1].split("</aside>")[0]
            assert ">Explain this step</button>" in panel, address
            assert f'name="page" value="{address}"' in panel
            assert "/coach" not in page.split('<nav class="nav">')[1].split("</nav>")[0]
            assert page.index("</main>") < page.index('<aside id="coach"')


def test_a_chain_that_ends_while_the_lead_is_made_does_not_break_the_page():
    """The page reads the chain once: a chain thread that ends between two reads must not
    turn the page into an error."""
    ongoing = SimpleNamespace(
        part=0, key="pytest", title="run the tests", last="One, done.", ran=[]
    )

    class Vanishing(SimpleNamespace):
        reads = 0

        @property
        def chain(self):
            self.reads += 1
            return ongoing if self.reads == 1 else None

    app = Vanishing(store=SimpleNamespace(current=lambda: None))
    request = SimpleNamespace(app=app, token="t")
    st = SimpleNamespace(count="", part=0, change=None)
    page = routes.lead_html(request, st)  # type: ignore[arg-type]
    assert "Running: Prepare" in page and "step 1 of 2: run the tests" in page
    assert "Last step: One, done." in page
    assert "0 of 2 finished" in page and "now step 1: run the tests" in page


@pytest.mark.parametrize(
    ("kind", "listed", "asks"),
    [
        (
            "gate",
            "the honest proposals the questions the draw the planted proposals the seal",
            "once, for all survivors together, so this takes its time",
        ),
        (
            "coding",
            "the honest suggestions the questions the draw the planted suggestions the seal",
            "for every rejected run, so this takes its time",
        ),
    ],
)
def test_a_preparation_lists_what_it_makes_and_says_only_whether_it_is_sealed(
    kind, listed, asks
):
    """The long step of the gate and of the coding: the block names the things that the
    preparation makes, always the same ones, and says whether the seal is made. It marks
    none of them as made, counts none and shows no time: that would tell whether anything
    was drawn. A bar moves above the block and has no value, before the seal and after it
    alike."""
    parts = routes.parts
    index = {"gate": parts.GATE, "coding": parts.CODING}[kind]
    ongoing = SimpleNamespace(
        part=index, key="prepare", title=f"Prepare the {kind}", last="", ran=[]
    )
    app = SimpleNamespace(store=SimpleNamespace(current=lambda: None), chain=ongoing)
    request = SimpleNamespace(app=app, token="t")

    def raw(reviews):
        st = SimpleNamespace(
            count="", part=index, reviews=reviews, change=None,
            ui=SimpleNamespace(study_dir="study", plan=None),
        )  # fmt: skip
        return str(routes.lead_html(request, st))  # type: ignore[arg-type]

    def page(reviews):
        return text_of(raw(reviews))

    def block(said):
        return said.split("Inside this step:")[1]

    start = page(())
    assert " ".join(block(start).split()).startswith(listed)
    assert "The seal is not made yet." in start and asks in start
    assert "The bar moves while the step runs and measures nothing" in start
    begun = SimpleNamespace(kind=kind, path=f"study/{kind}", stage="started")
    assert block(page((begun,))) == block(start)
    sealed = SimpleNamespace(kind=kind, path=f"study/{kind}", stage="sealed")
    later = block(page((sealed,)))
    assert " ".join(later.split()).startswith(listed)
    assert "The seal is made, and the page is built now." in later
    for said in (block(start), later):
        assert not re.search(r"\d|finished|now stage|skipped", said), said
    # a part of one step has no bar of steps above the block
    assert f"Running: {kind.title()}" in start and "now step" not in start
    # the bar that moves is the same before and after the seal, and it carries no value
    for shown in (raw(()), raw((begun,)), raw((sealed,))):
        assert shown.count(routes.BUSY) == 1 and shown.index(routes.BUSY) < shown.index(
            "Inside this step:"
        )
    assert 'role="progressbar"' in routes.BUSY and "aria-value" not in routes.BUSY
    assert not re.search(r"\d", routes.BUSY)


def test_the_job_of_a_preparation_shows_no_end_and_no_duration(sub):
    """The preparation of a gate or a coding takes longer if something was drawn, so its page
    says when it started and not when it ended or how long it took. Every other job shows
    both."""
    with running(sub) as server:
        web = Client(server)
        web.login()
        pages = {}
        for kind in ("gate-prepare", "coding-prepare", "check"):
            job = server.app.store.run(kind, "A job", {}, lambda: Outcome("ok", "done"))
            pages[kind] = text_of(web.get(f"/jobs/{job.id}").body)
    for kind in ("gate-prepare", "coding-prepare"):
        assert " started " in pages[kind]
        assert " ended " not in pages[kind] and " elapsed " not in pages[kind]
    assert " ended " in pages["check"] and " elapsed " in pages["check"]


def test_the_part_change_says_what_it_is_for_and_lists_the_changes_of_the_plan(
    tmp_path,
):
    """One row for each change of the plan; a change that is not made has empty cells."""
    parts = routes.parts
    plan = SimpleNamespace(
        changes=(
            studyplan.Change("1-outside", ()),
            studyplan.Change("2-unit", ("pkg.calc",)),
            studyplan.Change("3-later", ("pkg.calc",)),
        )
    )
    st = SimpleNamespace(
        part=parts.CHANGE, ui=SimpleNamespace(study_dir="study", plan=plan)
    )
    app = SimpleNamespace(project=SimpleNamespace(root=tmp_path))
    base = tmp_path / "study" / "change"
    (base / "1-outside").mkdir(parents=True)
    (base / "1-outside" / "stale.json").write_text('{"stale": []}')
    (base / "2-unit" / "calc-seed7-try1").mkdir(parents=True)
    (base / "2-unit" / "stale.json").write_text('{"stale": [{"unit": "pkg.other"}]}')
    (base / "2-unit" / "calc-seed7-try1" / "run.toml").write_text(
        'unit = "pkg.other"\naccepted = true\n'
    )
    shown = text_of(routes._change_block(app, st))  # type: ignore[arg-type]
    assert "does babregen name exactly the units that must be rebuilt?" in shown
    assert "change its patch changes expected stale named stale rebuilt" in shown
    assert "1-outside - none none (as expected) -" in shown
    assert "2-unit - calc other (NOT as expected) other accepted" in shown
    assert shown.rstrip().endswith("3-later - calc")
    # no other part shows the table, but a part Change that runs does while the study
    # still stands at the report
    st.part = parts.REPORT
    assert routes._change_block(app, st) == ""  # type: ignore[arg-type]
    running = routes._change_block(app, st, parts.CHANGE)  # type: ignore[arg-type]
    assert "1-outside" in running


CHANGE_PATCH = """\
diff --git a/regen/note.md b/regen/note.md
--- a/regen/note.md
+++ b/regen/note.md
@@ -1 +1 @@
-an old line
+a <b>new</b> line
diff --git a/regen/more.md b/regen/more.md
new file mode 100644
--- /dev/null
+++ b/regen/more.md
@@ -0,0 +1 @@
+more
"""


def test_a_row_of_a_change_holds_the_diff_of_its_patch_and_marks_a_new_file(tmp_path):
    """The table said which files a change touches and not what it does to them (study of
    2026-12-23)."""
    (tmp_path / "regen").mkdir()
    (tmp_path / "regen" / "note.md").write_text("an old line\n")
    patches = tmp_path / "templates" / "study" / "changes"
    patches.mkdir(parents=True)
    (patches / "1-outside.patch").write_text(CHANGE_PATCH)
    git(tmp_path, "init", "-q")
    plan = SimpleNamespace(
        changes=(studyplan.Change("1-outside", ()), studyplan.Change("2-unit", ()))
    )
    st = SimpleNamespace(
        part=routes.parts.CHANGE, ui=SimpleNamespace(study_dir="study", plan=plan)
    )
    app = SimpleNamespace(project=SimpleNamespace(root=tmp_path))
    shown = routes._change_table(app, st)  # type: ignore[arg-type]
    first, second = shown.split("<tr><td>")[1:]
    assert "regen/more.md (new file), regen/note.md<details>" in first
    assert (
        "<summary>The diff of templates/study/changes/1-outside.patch</summary>"
        in first
    )
    assert '<span class="del">-an old line</span>' in first
    assert '<span class="add">+a &lt;b&gt;new&lt;/b&gt; line</span>' in first
    assert "<b>new" not in first
    # the header of a file begins with the same signs and is no added or removed line
    assert '">---' not in first and '">+++' not in first
    assert "<details>" not in second


def bar_of(page: str) -> str:
    return text_of(page.split("<main>")[0])


def test_the_bar_says_that_the_machine_part_waits_for_the_commit_of_reproduce(sub):
    """The files of Prepare, Calibrate and Run go into the commit of Reproduce, so the bar
    does not read as a warning while only they are not committed."""
    name_the_study(sub)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "name the study")
    run(sub, "core.calc-seed1-try1", accepted=True)
    with running(sub) as server:
        web = Client(server)
        web.login()
        page = web.get("/study").body
        other = web.get("/jobs").body
    row = int(
        re.search(r"not committed: (\d+) files", study_table(page)[MACHINE][0])[1]
    )
    for shown in (bar_of(page), bar_of(other)):
        assert f"waits for the commit of Reproduce: {row}" in shown
        assert "not committed:" not in shown


def test_the_bar_keeps_not_committed_when_a_file_of_another_part_is_changed(sub):
    name_the_study(sub)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "name the study")
    run(sub, "core.calc-seed1-try1", accepted=True)
    (sub / "notes.txt").write_text("a file that no part commits\n")
    with running(sub) as server:
        web = Client(server)
        web.login()
        shown = bar_of(web.get("/study").body)
    assert "not committed: " in shown and "waits for the commit" not in shown
