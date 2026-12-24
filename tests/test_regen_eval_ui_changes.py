# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Durable evaluations of the unit babregen_slm.ui.changes (regen/units/ui.changes.toml).

A study whose plan names changes after the runs is built from fixture files, with every
stage done and no report. The tests then make a change as a person does, press the part
Change and look at what the study directory and git hold. The part Report follows the last
change. No model is called: the one step that needs a model, the regeneration, is compared
with the table of the parts and placed as fixture files.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time

import pytest
from babregen import studyplan
from conftest import git, git_available
from test_ui_study_stage_links import machine_part
from ui_client import Client, running
from ui_longhelp import context
from ui_study_help import STUDY, UNIT, run_toml, text_of

from babregen_slm.ui import changes, config, parts, state
from babregen_slm.ui.project import Project

pytestmark = [
    pytest.mark.regen,
    pytest.mark.skipif(not git_available(), reason="git is not installed"),
]

GENERATOR = studyplan.Generator("m", "cd" * 32, 4096, "chatml", "off")
OUTSIDE = studyplan.Change("1-outside")
OF_UNIT = studyplan.Change("2-unit", (UNIT,))
STEM = "core.calc"
ENDPOINT = "http://127.0.0.1:1234"


def closed(sub, *planned: studyplan.Change, seeds: tuple[int, ...] = (7, 8)) -> None:
    """The study of `sub` with every stage done and no report, and `planned` as the changes
    of its plan. The plan lies in the last commit of the study directory, as after a
    freeze."""
    machine_part(sub, survivors=0)
    plan = studyplan.StudyPlan(
        units=(UNIT,), seeds=seeds, generator=GENERATOR, changes=planned
    )
    studyplan.write_ui(sub, studyplan.UiConfig(study="study", plan=plan))
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "--amend", "--no-edit")


def reported(sub, *planned: studyplan.Change) -> None:
    """The study of `closed` with a report committed: a finished study if the plan names
    no change, and a study of the old order otherwise, whose report came before its
    changes."""
    closed(sub, *planned)
    (sub / STUDY / "figures").mkdir()
    (sub / STUDY / "REPORT.md").write_text("# report\n")
    (sub / STUDY / "REPORT.html").write_text("<p>report</p>\n")
    (sub / STUDY / "figures" / "grid.svg").write_text("<svg></svg>\n")
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "docs(study): write the report of the study")


def now(sub) -> state.StudyState:
    found = state.study_state(Project.open(sub))
    assert found is not None
    return found


def edit(sub, text: str = "a change of the records\n") -> None:
    """The change that a person makes and commits: one tracked file outside the study."""
    (sub / "regen" / "note.md").write_text(text)
    git(sub, "add", "regen/note.md")
    git(sub, "commit", "-q", "-m", f"change: {text.strip()}")


def stale_json(sub, name: str, *units: str) -> None:
    """The file that the step stale leaves, naming `units`."""
    folder = sub / STUDY / changes.CHANGES / name
    folder.mkdir(parents=True, exist_ok=True)
    document = {
        "format": 1,
        "stale": [{"unit": u, "run": "x/run.toml", "changes": []} for u in units],
        "current": [],
        "no_run": [],
    }
    (folder / changes.STALE_FILE).write_text(json.dumps(document, indent=2) + "\n")


def commit_all(sub, message: str = "study: change") -> None:
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", message)


def press(web: Client, body: str) -> None:
    """Press the one button of the part and wait for the end of its chain."""
    form = body.split('action="/study/part"', 1)[1].split("</form>", 1)[0]
    fields = dict(re.findall(r'name="([a-z]+)" value="([^"]*)"', form))
    reply = web.post("/study/part", fields)
    assert reply.status in (302, 303), reply.body
    end = time.monotonic() + 60
    while web.server.app.chain is not None:
        assert time.monotonic() < end, "the chain did not end"
        time.sleep(0.02)


def test_without_planned_changes_the_study_is_finished_after_the_report(sub):
    reported(sub)
    found = now(sub)
    assert found.finished and found.change is None and found.part == parts.REPORT
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    assert "Done: the study is finished" in text_of(body)
    assert "Change: not needed" in body


def test_without_planned_changes_the_report_follows_the_coding(sub):
    closed(sub)
    found = now(sub)
    assert (found.part, found.step, found.change) == (parts.REPORT, "report", None)
    assert not found.finished
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    assert "Next: Report" in text_of(body)
    assert "Change: not needed" in body


def test_the_part_change_stands_before_the_part_report():
    names = [part.name for part in parts.PARTS]
    assert names.index("Coding") < names.index("Change") < names.index("Report")
    assert names[-1] == "Improve"
    assert "report" not in " ".join(parts.PARTS[parts.CHANGE].keys)


def test_a_planned_change_is_the_persons_until_a_commit_follows_the_study(sub):
    closed(sub, OUTSIDE, OF_UNIT)
    assert not (
        sub / STUDY / "REPORT.md"
    ).exists()  # the changes come before the report
    found = now(sub)
    assert not found.finished and found.part == parts.CHANGE and found.step == ""
    assert found.change is not None
    assert (found.change.step, found.change.name) == ("edit", "1-outside")
    assert (found.change.position, found.change.total) == (1, 2)
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    shown = text_of(body.split("<main>")[1])
    assert "make the change 1-outside and commit it (1 of 2)" in shown
    assert "expects that babregen stale then names no unit" in shown
    assert 'action="/study/part"' not in body
    assert "Done: the study is finished" not in shown
    assert not (sub / STUDY / changes.CHANGES).exists()


def test_a_file_that_is_not_committed_keeps_the_change_with_the_person(sub):
    closed(sub, OUTSIDE)
    (sub / "regen" / "note.md").write_text("not committed\n")
    found = now(sub).change
    assert found is not None and found.step == "edit"
    assert found.action.title == "commit the change 1-outside (1 of 1)"
    assert "regen/note.md" in found.action.text
    edit(sub)
    (sub / "regen" / "note.md").write_text("changed again\n")
    assert now(sub).change.step == "edit"  # a commit followed, and a file waits again
    git(sub, "checkout", "-q", "--", "regen/note.md")
    assert now(sub).change.step == "stale"


def test_the_press_stores_what_stale_names_and_commits_the_folder_of_the_change(sub):
    closed(sub, OUTSIDE, OF_UNIT)
    edit(sub)
    asked = subprocess.run(
        changes.stale_command(sub), cwd=sub, capture_output=True, check=True
    ).stdout
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
        said = text_of(body.split('<div class="lead', 1)[1].split("</form>", 1)[0])
        assert "Next: Change" in said
        assert f"{STUDY}/change/1-outside/stale.json" in said
        assert "once with seed 7" in said and "change 1-outside (1 of 2)" in said
        assert "does not push because main has no upstream" in said
        press(web, body)
        jobs = [(j.kind, j.exit_class) for j in reversed(server.app.store.all())]
        after = text_of(web.get("/study").body.split("<main>")[1])
    assert jobs == [("change-stale", "ok"), ("commit", "ok")]
    place = sub / STUDY / changes.CHANGES / "1-outside" / changes.STALE_FILE
    assert place.read_bytes() == asked
    assert json.loads(asked)["stale"] == []
    assert git(sub, "status", "--porcelain") == ""
    assert git(sub, "log", "-1", "--format=%s") == changes.message("1-outside")
    assert git(sub, "show", "--name-only", "--format=", "HEAD").split() == [
        f"demo/{STUDY}/change/1-outside/stale.json"
    ]
    assert "make the change 2-unit and commit it (2 of 2)" in after
    assert "Change stopped at" in after
    # the table of the changes fills as the changes are made
    assert "1-outside - none none (as expected) -" in after


def test_a_unit_that_stale_named_is_regenerated_before_the_commit(sub):
    closed(sub, OF_UNIT)
    edit(sub)
    stale_json(sub, "2-unit", UNIT)
    found = now(sub).change
    assert (found.step, found.unit, found.name) == ("runs", UNIT, "2-unit")
    assert "once with seed 7" in found.action.text
    run_toml(
        sub / STUDY / changes.CHANGES / "2-unit" / STEM,
        unit=UNIT, protocol="regeneration", accepted=False,
    )  # fmt: skip
    found = now(sub).change
    assert found.step == "commit"  # a rejected candidate is a result of the change
    assert set(found.files) >= {
        f"{STUDY}/change/2-unit/stale.json",
        f"{STUDY}/change/2-unit/{STEM}/run.toml",
    }
    assert all(name.startswith(f"{STUDY}/change/2-unit/") for name in found.files)


def test_an_aborted_regeneration_stops_the_part_until_a_deviation_names_it(sub):
    closed(sub, OF_UNIT)
    edit(sub)
    stale_json(sub, "2-unit", UNIT)
    run_toml(
        sub / STUDY / changes.CHANGES / "2-unit" / STEM,
        unit=UNIT, protocol="regeneration", status="aborted", abort_class="network",
    )  # fmt: skip
    found = now(sub)
    assert found.change.step == "stop" and found.step == ""
    assert found.action.lead == "Stop" and "(network)" in found.action.text
    (sub / STUDY / "deviations.toml").write_text(
        '[[deviation]]\nid = "D1"\nclause = 14\n'
        f'text = "change/2-unit/{STEM} was aborted, the server was down"\n'
    )
    git(sub, "add", f"{STUDY}/deviations.toml")
    git(sub, "commit", "-q", "-m", "study: a deviation")
    assert now(sub).change.step in ("commit", "home")


def test_a_run_directory_without_a_record_is_no_result_of_a_change(sub):
    closed(sub, OF_UNIT)
    edit(sub)
    stale_json(sub, "2-unit", UNIT)
    left = sub / STUDY / changes.CHANGES / "2-unit" / STEM
    left.mkdir()
    (left / "bundle.md").write_text("x\n")
    found = now(sub).change
    assert found.step == "stop" and "holds files but no run.toml" in found.action.text


def test_the_regeneration_runs_as_the_table_says(sub):
    plan = studyplan.StudyPlan(
        units=(UNIT,), seeds=(7, 8), attempts=3, generator=GENERATOR, changes=(OF_UNIT,)
    )
    machine = config.MachineConfig(None, config.LocalOptions(ENDPOINT))
    ctx = context(sub, study=STUDY, plan=plan, protocol="why-add", machine=machine)
    made = changes.plan_regeneration(ctx, "2-unit", UNIT)
    assert tuple(made.argv[:5]) == (
        sys.executable,
        "-m",
        "babregen",
        "--root",
        str(sub),
    )
    assert ("babregen", *made.argv[5:]) == parts.fill(
        parts.step("Change", "runs").commands[0],
        unit=UNIT, generator=GENERATOR.options(), protocol="why-add", endpoint=ENDPOINT,
        attempts=3, seed=7, study=STUDY, change="2-unit", stem=STEM,
    )  # fmt: skip
    assert made.argv[-2:] == ("--out", f"{STUDY}/change/2-unit/{STEM}")
    assert made.out == f"{STUDY}/change/2-unit/{STEM}"
    assert changes.stale_command(sub)[5:] == ["stale", "--order", "--format", "json"]
    (sub / made.out).mkdir(parents=True)
    (sub / made.out / "run.toml").write_text("x = 1\n")
    with pytest.raises(ValueError, match="regenerated once"):
        changes.plan_regeneration(ctx, "2-unit", UNIT)


def test_the_files_of_a_change_are_no_files_of_the_machine_part(sub):
    closed(sub, OUTSIDE)
    edit(sub)
    stale_json(sub, "1-outside")
    assert changes.machine_changes(sub, STUDY) == []
    found = now(sub)
    assert found.changed == 0 and found.part == parts.CHANGE
    assert found.change.step == "commit"
    assert not any(s.next for s in found.stages)


def test_after_the_last_change_the_report_is_written_once(sub):
    closed(sub, OUTSIDE)
    edit(sub)
    stale_json(sub, "1-outside")
    commit_all(sub, changes.message("1-outside"))
    found = now(sub)
    assert (found.part, found.step, found.finished) == (parts.REPORT, "report", False)
    assert found.change is None and found.action.state == "done"
    assert found.action.href == "/step/report"
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    said = text_of(body.split('<div class="lead', 1)[1])
    assert "Next: Report" in said and "Change &#10003;" in body
    assert "after the last change of the plan" in said
    (sub / STUDY / "REPORT.md").write_text("# report\n\nRQ5: 1 of 1\n")
    assert now(sub).step == "commit"
    commit_all(sub, "docs(study): write the report of the study")
    found = now(sub)
    assert found.finished and found.step == "" and found.part == parts.REPORT
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    assert "Done: the study is finished" in text_of(body)
    assert "Change &#10003;" in body and "Report &#10003;" in body
    # the finished study keeps the table of its changes
    assert "The changes: what was expected" in body
    assert "1-outside" in body.split("The changes: what was expected", 1)[1]


def test_the_changes_of_a_plan_are_made_before_the_report_is_offered(sub):
    """With a planned change open, no press writes the report."""
    closed(sub, OUTSIDE)
    edit(sub)
    found = now(sub)
    assert (found.part, found.step) == (parts.CHANGE, "stale")
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
        assert "Next: Change" in text_of(body)
        press(web, body)
        jobs = [j.kind for j in reversed(server.app.store.all())]
        ended = server.app.ended
    # the press of the part Change ends with the last change and writes no report
    assert jobs == ["change-stale", "commit"]
    assert ended is not None and ended.part == parts.CHANGE and not ended.failed
    assert not (sub / STUDY / "REPORT.md").exists()
    assert (now(sub).part, now(sub).step) == (parts.REPORT, "report")


def test_with_an_upstream_the_commit_of_a_change_is_pushed(sub, tmp_path):
    closed(sub, OUTSIDE, OF_UNIT)
    bare = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    git(sub, "remote", "add", "origin", str(bare))
    git(sub, "push", "-q", "-u", "origin", "main")
    assert now(sub).change.step == "edit"
    edit(sub)
    assert (
        now(sub).change.step == "stale"
    )  # the commit of the person follows the last commit of the study
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
        assert "pushes to origin/main" in text_of(body)
        press(web, body)
        jobs = [(j.kind, j.exit_class) for j in reversed(server.app.store.all())]
    assert jobs == [("change-stale", "ok"), ("commit", "ok"), ("push", "ok")]
    assert git(sub, "rev-parse", "HEAD") == git(sub, "rev-parse", "origin/main")
    assert now(sub).change.step == "edit"


def test_the_commit_of_the_last_change_is_pushed_before_the_report(sub, tmp_path):
    closed(sub, OUTSIDE)
    bare = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    git(sub, "remote", "add", "origin", str(bare))
    git(sub, "push", "-q", "-u", "origin", "main")
    edit(sub)
    stale_json(sub, "1-outside")
    commit_all(sub, changes.message("1-outside"))
    found = now(sub)
    assert (found.part, found.step) == (parts.CHANGE, "push")
    assert (found.change.name, found.change.position) == ("1-outside", 1)
    with running(sub) as server:
        web = Client(server)
        web.login()
        press(web, web.get("/study").body)
        jobs = [(j.kind, j.exit_class) for j in reversed(server.app.store.all())]
    assert jobs == [("push", "ok")]
    assert git(sub, "rev-parse", "HEAD") == git(sub, "rev-parse", "origin/main")
    assert (now(sub).part, now(sub).step) == (parts.REPORT, "report")


WRITE_A_RUN = """
import sys
from pathlib import Path
out = Path(sys.argv[1])
out.mkdir(parents=True)
(out / "run.toml").write_text(
    'unit = "samplepkg.core.calc"\\nprotocol = "regeneration"\\n'
    'status = "completed"\\naccepted = true\\n'
)
"""


def test_the_press_regenerates_the_named_unit_and_commits_its_run(sub, monkeypatch):
    """The chain from a stored ``stale.json`` on. The model is not called: a script stands
    in the place of ``babregen run`` and writes the record that a completed run leaves.
    """
    from babregen_slm.ui import results, routes, steps

    closed(sub, OF_UNIT)
    edit(sub)
    stale_json(sub, "2-unit", UNIT)
    asked = []

    def regeneration(c, change, unit):
        asked.append((change, unit))
        out = f"{c.study}/change/{change}/{STEM}"
        return steps.Plan(
            (sys.executable, "-c", WRITE_A_RUN, out),
            out,
            lambda: results.collect_local(c.root, set(), out),
        )

    monkeypatch.setattr(changes, "plan_regeneration", regeneration)
    monkeypatch.setattr(routes, "server_ready", lambda context: ())
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
        said = text_of(body.split('<div class="lead', 1)[1].split("</form>", 1)[0])
        assert "Continue: Change" in said and "goes on with the change 2-unit" in said
        press(web, body)
        jobs = [(j.kind, j.exit_class) for j in reversed(server.app.store.all())]
        ended = server.app.ended
        assert asked == [("2-unit", UNIT)]
        assert jobs == [("run", "ok"), ("commit", "ok")]
        assert (sub / STUDY / "change" / "2-unit" / STEM / "run.toml").is_file()
        assert git(sub, "status", "--porcelain") == ""
        assert git(sub, "log", "-1", "--format=%s") == changes.message("2-unit")
        # the last change is made: the part Change is complete and wrote no report
        assert ended is not None and ended.part == parts.CHANGE and not ended.failed
        assert not (sub / STUDY / "REPORT.md").exists()
        assert (now(sub).part, now(sub).step) == (parts.REPORT, "report")
        # the press of the part Report writes the one report of the study and commits it
        body = web.get("/study").body
        assert "Next: Report" in text_of(body)
        press(web, body)
        jobs = [(j.kind, j.exit_class) for j in reversed(server.app.store.all())]
        ended = server.app.ended
    assert jobs[2:] == [("report", "ok"), ("commit", "ok")]
    assert git(sub, "log", "-1", "--format=%s") == (
        "docs(study): write the report of the study"
    )
    assert git(sub, "rev-list", "--count", "HEAD", "--", f"{STUDY}/REPORT.md") == "1"
    report = (sub / STUDY / "REPORT.md").read_text()
    assert "RQ5" in report and "2-unit" in report
    found = now(sub)
    assert found.finished and found.part == parts.REPORT
    assert ended is not None and ended.part == parts.REPORT and not ended.failed


def test_a_report_that_is_older_than_the_changes_is_written_again(sub):
    """A study of the old order: its report was committed before its changes. The page says
    so, and the new report takes the place of the old one. Its commit takes the files that
    differ: a chart that did not change and a chart that the new report no longer draws
    made the commit of a report fail on a real study."""
    reported(sub, OUTSIDE)
    (sub / STUDY / "figures" / "runs.svg").write_text("<svg>old</svg>\n")
    commit_all(sub, "docs(study): write the report of the study")
    assert now(sub).part == parts.CHANGE  # a change is open, whatever the report says
    edit(sub)
    stale_json(sub, "1-outside")
    commit_all(sub, changes.message("1-outside"))
    assert changes.report_outdated(sub, STUDY)
    found = now(sub)
    assert (found.part, found.step, found.finished) == (parts.REPORT, "report", False)
    assert found.action.state == "report-outdated"
    assert found.action.title == "the report is older than the changes"
    assert found.action.href == "/step/report"
    (sub / STUDY / "REPORT.md").write_text("# report\n\nRQ5: 1 of 1\n")
    (sub / STUDY / "figures" / "runs.svg").unlink()
    found = now(sub)
    assert found.step == "commit"
    assert set(changes.report_changes(sub, STUDY)) == {
        f"{STUDY}/REPORT.md",
        f"{STUDY}/figures/runs.svg",
    }
    with running(sub) as server:
        web = Client(server)
        web.login()
        press(web, web.get("/study").body)
        jobs = [(j.kind, j.exit_class) for j in reversed(server.app.store.all())]
    assert jobs == [("commit", "ok")]
    assert git(sub, "status", "--porcelain") == ""
    assert sorted(git(sub, "show", "--name-only", "--format=", "HEAD").split()) == [
        f"demo/{STUDY}/REPORT.md",
        f"demo/{STUDY}/figures/runs.svg",
    ]
    assert not changes.report_outdated(sub, STUDY)
    assert now(sub).finished


def test_while_a_step_of_a_change_runs_the_part_is_change_and_offers_no_press(sub):
    from babregen_slm.ui.jobs import Job

    closed(sub, OF_UNIT)
    edit(sub)
    stale_json(sub, "2-unit", UNIT)
    inputs = {"part": parts.CHANGE + 1, "step": "runs", "change": "2-unit"}
    job = Job("j1", "run", "Change 2-unit: regenerate", inputs, "")
    found = state.study_state(Project.open(sub), job)
    assert found is not None and found.part == parts.CHANGE
    assert (found.step, found.action.state, found.finished) == ("", "running", False)
    # the job that writes the report is a step of the part Report
    job = Job("j2", "report", "Write the report", {"part": parts.REPORT + 1}, "")
    found = state.study_state(Project.open(sub), job)
    assert found is not None and found.part == parts.REPORT and found.change is None


PATCH = """\
diff --git a/regen/note.md b/regen/note.md
new file mode 100644
--- /dev/null
+++ b/regen/note.md
@@ -0,0 +1 @@
+a change of the records
"""

STALE_PATCH = """\
diff --git a/regen/note.md b/regen/note.md
--- a/regen/note.md
+++ b/regen/note.md
@@ -1 +1 @@
-a line that the file does not hold
+a change of the records
"""


def patch(sub, name: str = "1-outside", text: str = PATCH) -> str:
    rel = f"{changes.PATCHES}/{name}.patch"
    (sub / changes.PATCHES).mkdir(parents=True, exist_ok=True)
    (sub / rel).write_text(text)
    return rel


def freeze_study(sub, *, tag=True):
    decisions = sub / "regen/decisions"
    (decisions / "regen-protocol.toml").write_bytes(
        (decisions / "why-add.toml").read_bytes()
    )
    commit_all(sub, "freeze the protocol and patches")
    if tag:
        git(sub, "tag", "study-v1")


@pytest.mark.parametrize("case", ["changed", "added", "untagged"])
def test_a_patch_must_match_the_tagged_freeze(sub, case):
    if case != "added":
        patch(sub)
    freeze_study(sub, tag=case != "untagged")
    if case != "untagged":
        patch(sub, text=PATCH.replace("a change", "a later change"))
        commit_all(sub, "revise patches after freeze")
    closed(sub, OUTSIDE)
    head = git(sub, "rev-parse", "HEAD")
    found = now(sub).change
    assert found is not None and found.step == "edit"
    assert "freeze" in found.action.text
    result = changes.apply_work(sub, STUDY, OUTSIDE)[1]()
    assert result.exit_class == "failed" and "freeze" in result.message
    assert git(sub, "rev-parse", "HEAD") == head
    assert git(sub, "status", "--porcelain") == ""


@pytest.mark.parametrize("case", ["reject", "message", "edit"])
def test_patch_rollback_depends_on_whether_git_committed(sub, case):
    patch(sub)
    freeze_study(sub)
    closed(sub, OUTSIDE)
    hooks = sub.parent / ".git/hooks"
    git(sub, "config", "core.hooksPath", str(hooks))
    hook = hooks / ("commit-msg" if case == "message" else "pre-commit")
    body = {
        "reject": "exit 1",
        "message": 'echo extra >> "$1"',
        "edit": "echo edited > demo/regen/note.md\nexit 1",
    }[case]
    hook.write_text(f"#!/bin/sh\n{body}\n")
    hook.chmod(0o755)
    head = git(sub, "rev-parse", "HEAD")
    result = changes.apply_work(sub, STUDY, OUTSIDE)[1]()
    assert result.exit_class == "failed"
    note = sub / "regen/note.md"
    if case == "message":
        assert "message was changed" in result.message
        assert git(sub, "rev-parse", "HEAD^") == head
        assert note.read_text() == "a change of the records\n"
    else:
        assert git(sub, "rev-parse", "HEAD") == head
        if case == "edit":
            assert "rollback failed" in result.message
            assert note.read_text() == "edited\n"
            return
        assert not note.exists()
    assert git(sub, "status", "--porcelain") == ""


def test_a_change_with_a_patch_is_made_by_the_press(sub):
    rel = patch(sub)
    freeze_study(sub)
    closed(sub, OUTSIDE, OF_UNIT)
    found = now(sub)
    assert found.step == "apply" and found.change is not None
    assert found.change.files == ("regen/note.md",)
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
        said = text_of(body.split('<div class="lead', 1)[1].split("</form>", 1)[0])
        assert "Next: Change" in said and rel in said
        # the diff of the patch stands in the row, and the file that it creates is new
        assert f"<summary>The diff of {rel}</summary>" in body
        assert '<span class="add">+a change of the records</span>' in body
        assert "regen/note.md (new file)" in body
        press(web, body)
        jobs = [(j.kind, j.exit_class) for j in reversed(server.app.store.all())]
        later = web.get("/study").body.split("<main>")[1]
        after = text_of(later)
    # the diff stays after the change is made, and its file is no longer new
    assert f"<summary>The diff of {rel}</summary>" in later
    assert "(new file)" not in later
    assert jobs == [("change-apply", "ok"), ("change-stale", "ok"), ("commit", "ok")]
    assert (sub / "regen" / "note.md").read_text() == "a change of the records\n"
    assert git(sub, "status", "--porcelain") == ""
    subjects = git(sub, "log", "-2", "--format=%s").splitlines()
    assert subjects == [
        changes.message("1-outside"),
        changes.apply_message("1-outside"),
    ]
    assert git(sub, "show", "--name-only", "--format=", "HEAD~1").split() == [
        "demo/regen/note.md"
    ]
    assert (sub / STUDY / changes.CHANGES / "1-outside" / changes.STALE_FILE).is_file()
    assert "make the change 2-unit and commit it (2 of 2)" in after  # it has no patch


def test_the_press_goes_on_with_every_change_that_has_a_patch(sub):
    patch(sub)
    patch(sub, "3-other", PATCH.replace("note.md", "other.md"))
    freeze_study(sub)
    closed(sub, OUTSIDE, studyplan.Change("3-other"))
    with running(sub) as server:
        web = Client(server)
        web.login()
        press(web, web.get("/study").body)
        kinds = [j.kind for j in reversed(server.app.store.all())]
    assert kinds[:6] == [
        "change-apply", "change-stale", "commit",
        "change-apply", "change-stale", "commit",
    ]  # fmt: skip
    assert (sub / "regen" / "other.md").is_file()
    for name in ("1-outside", "3-other"):
        assert (sub / STUDY / changes.CHANGES / name / changes.STALE_FILE).is_file()


@pytest.mark.parametrize(
    ("text", "track", "edited", "word"),
    [
        (PATCH, False, False, "is not committed"),
        (PATCH, True, True, "differs from its committed state"),
        (STALE_PATCH, True, False, "does not apply"),
        (PATCH.replace("regen/note.md", f"{STUDY}/x.md"), True, False, "study directory"),
        (PATCH.replace("regen/note.md", "templates/x.md"), True, False, "templates"),
        (PATCH.replace("regen/note.md", "../x.md"), True, False, "below the project"),
        ("no patch\n", True, False, "cannot be read as a patch"),
    ],
)  # fmt: skip
def test_a_patch_that_is_refused_leaves_the_change_with_the_person(
    sub, text, track, edited, word
):
    if track:
        rel = patch(sub, text=text)
    freeze_study(sub)
    closed(sub, OUTSIDE)
    if not track:
        rel = patch(sub, text=text)
    if edited:
        (sub / rel).write_text(PATCH.replace("a change", "another change"))
    problem = changes.patch_problem(sub, STUDY, "1-outside")
    assert word in problem
    if track and not edited:  # a file that waits for a commit is named first otherwise
        found = now(sub).change
        assert found is not None and found.step == "edit"
        assert word in found.action.text
        assert "The change 1-outside is yours" in found.action.text
    head = git(sub, "rev-parse", "HEAD")
    done = changes.apply_work(sub, STUDY, OUTSIDE)[1]()
    assert done.exit_class == "failed"
    assert git(sub, "rev-parse", "HEAD") == head
    assert not (sub / "regen" / "note.md").exists()


def test_a_plan_without_patches_is_as_before(sub):
    closed(sub, OUTSIDE)
    assert changes.patch_of(sub, "1-outside") == ""
    assert now(sub).change.step == "edit"
    assert "from its patch" not in now(sub).change.action.text
