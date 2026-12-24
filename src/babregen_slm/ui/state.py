# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The state of the study, made once per request.

The page Study, the lead of a job page, the coach and the chain of a part all need the same
facts: the next action, the stages with their counts, the results, the gate and coding
directories and the part that the next action belongs to. `study_state` makes them in one
pass and returns one immutable `StudyState`; a request keeps it (`of_request`), so no page
decides the next action twice.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import cast

from babregen import studyfacts, studyplan
from babregen._tools import ConfigurationError
from babregen.spec import RegenSpec

from babregen_slm.ui import changes, commit, config, guide, html, parts, status
from babregen_slm.ui.improve import ImproveState, improve_state
from babregen_slm.ui.jobs import Job
from babregen_slm.ui.project import Project, load
from babregen_slm.ui.web import Request

__all__ = [
    "StudyState",
    "of_request",
    "review_dir",
    "study_state",
]


@dataclass(frozen=True)
class StudyState:
    """What the study is at one moment.

    Attributes:
        spec (RegenSpec): The records of the project.
        ui (studyplan.UiConfig): The tracked file of the interface.
        action (guide.Action): The next action of the study.
        changed (int): How many files of the machine part are not committed.
        stages (tuple[status.Stage, ...]): The stages with what the study holds of each.
        reviews (tuple[status.ReviewDir, ...]): The gate, coding and suggestions directories.
        rows (tuple[tuple[str, ...], ...]): The results of the study, one row each.
        part (int): The index in `parts.PARTS` of the part that the action belongs to; ``-1``
            before the first part.
        step (str): The key of the step of that part that the action is; ``""`` if none.
        pushing (bool): Whether the commit of the machine part waits for its push.
        words (dict[str, str]): The counts and names that the sentence of the part holds.
        finished (bool): Whether the report is written, committed and pushed and, if the
            plan names changes after the runs, every change is made and the report is
            written again, committed and pushed. The suggestions after the study do not
            change it before they are sealed. From then on the study is finished again once
            the accepted ones are committed and pushed.
        improve (ImproveState | None): Where the suggestions after the study are;
            ``None`` before the study is finished.
        change (changes.ChangeState | None): Where the changes after the runs are, once the
            part Change is current; ``None`` before that and without planned changes.
    """

    spec: RegenSpec
    ui: studyplan.UiConfig
    action: guide.Action
    changed: int
    stages: tuple[status.Stage, ...]
    reviews: tuple[status.ReviewDir, ...]
    rows: tuple[tuple[str, ...], ...]
    part: int
    step: str
    pushing: bool
    words: dict[str, str] = field(default_factory=dict)
    finished: bool = False
    change: changes.ChangeState | None = None
    improve: ImproveState | None = None

    @property
    def closed(self) -> bool:
        """Whether no press of a part is open: the study is finished, and its suggestions
        are not prepared by a press."""
        return self.finished and not (self.improve is not None and self.improve.step)

    @property
    def count(self) -> str:
        """``17 of 41`` for the stage that is next, ``""`` if the stage holds none."""
        here = next((s for s in self.stages if s.next), None)
        found = re.search(r"[0-9]+ of [0-9]+", here.holds) if here else None
        return found.group(0) if found else ""


def unpushed(root: Path) -> int:
    """How many commits the upstream lacks; ``0`` without an upstream or if git cannot say."""
    try:
        return commit.plan_push(root).count
    except ConfigurationError:
        return 0


def review_dir(
    reviews: tuple[status.ReviewDir, ...], study: str, name: str
) -> status.ReviewDir | None:
    """The directory of the review `name` (``gate``, ``coding`` or ``improve``) of the study
    among `reviews`; ``None`` if it is not started."""
    where = status.place_of(study, name)
    return next((r for r in reviews if r.path == where), None)


def _words(
    root: Path,
    ui: studyplan.UiConfig,
    changed: int,
    change: changes.ChangeState | None = None,
) -> dict[str, str]:
    plan = ui.plan
    where = commit.repository(root)
    more = (
        {
            "change": change.name,
            "position": str(change.position),
            "total": str(change.total),
            "seed": str(changes.seed_of(plan)) if plan else "",
            "study": ui.study_dir,
        }
        if change is not None
        else {}
    )
    return {
        **more,
        "controls": html.counted(len(plan.controls) if plan else 0, "control"),
        "units": html.counted(len(plan.units) if plan else 0, "unit"),
        "runs": html.counted(plan.planned if plan else 0, "run"),
        "files": html.counted(changed, "file"),
        "branch": where.branch or "the branch",
        "upstream": where.upstream or "",
    }


def _report_step(project: Project, study: str, reported: bool, waiting: int) -> str:
    """The step of the report that is open: ``report``, ``commit``, ``push``; ``""`` if
    the report is written, committed and pushed."""
    if not reported:
        return "report"
    try:
        if changes.report_changes(project.root, study, project.prefix):
            return "commit"
    except ConfigurationError:
        return "commit"
    return "push" if waiting or unpushed(project.root) else ""


def _report_published(root: Path, study: str) -> bool:
    """Whether the upstream holds the newest commit of the report, or the branch has no
    upstream to hold it: the commits that are not pushed are then not the report's."""
    if not commit.repository(root).upstream:
        return True
    last = commit.git_text(root, "rev-list", "-1", "HEAD", "--", f"{study}/REPORT.md")
    if not last:
        return False
    held = commit.run_git(root, "merge-base", "--is-ancestor", last, "@{u}")
    return held.returncode == 0


def _change_state(
    project: Project,
    spec: RegenSpec,
    ui: studyplan.UiConfig,
    done: bool,
    step: str,
    running: bool,
) -> changes.ChangeState | None:
    """Where the changes after the runs are, if the part Change is current: the plan
    names changes, and the report is published or a change has its ``stale.json``.

    Args:
        project: The project.
        spec: Its records.
        ui: The tracked file of the interface.
        done: Whether the guide says that every stage of the study is done.
        step: The step of the part Report that is open then.
        running: Whether a job runs. A step of a change that runs leaves the study in
            the part Change, once a change is stored.
    """
    try:
        found = changes.change_state(project.root, spec, ui, project.prefix)
    except ConfigurationError:
        return None
    if found is None:
        return None
    if not done:
        return found if found.begun and running else None
    if found.begun or not step:
        return found
    if step == "push" and _report_published(project.root, ui.study_dir):
        return found  # what waits for a push is a change that a person committed
    return None


def _in_improve(running: Job | None) -> bool:
    """Whether the job that runs is a step of the part Improve."""
    return running is not None and running.inputs.get("part") == parts.IMPROVE + 1


def study_state(project: Project, running: Job | None = None) -> StudyState | None:
    """The state of the study of `project`; ``None`` if the records do not load or the
    project names no study. `running` is the job that runs, if one does."""
    root = project.root
    loaded = load(root)
    if loaded.spec is None:
        return None
    try:
        ui = studyplan.load_ui(root)
    except ConfigurationError:
        return None
    if not ui.study:
        return None
    study = ui.study_dir
    found = studyfacts.find_results(root, study)
    reviews = status.review_dirs(loaded.spec, found)
    try:
        machine = config.load_machine(project.state_dir)
    except ConfigurationError:
        machine = config.MachineConfig()
    try:
        changed = len(changes.machine_changes(root, study, project.prefix))
    except ConfigurationError:
        changed = 0
    stages = status.study_stages(found, study, reviews, changed, ui.plan, root)
    action = guide.next_action(
        root, loaded.spec, ui, machine, found, reviews, changed, running, stages,
    )  # fmt: skip
    upcoming = next((s.name for s in stages if s.next), "")
    reported = (root / study / "REPORT.md").is_file()
    waiting = unpushed(root) if upcoming in ("gate", "coding", "") else 0
    pushing = bool(waiting) and not reviews and not reported
    part = parts.part_of(action.state, upcoming, pushing)
    step = parts.step_of(action.state, guide.missing_setup(root, study, ui.plan))
    if pushing:
        step = "push"
    elif part == parts.REPORT and action.state == "done":
        step = _report_step(project, study, reported, waiting)
    change = None
    if reported:
        change = _change_state(
            project, loaded.spec, ui,
            part == parts.REPORT and action.state == "done", step,
            action.state == "running",
        )  # fmt: skip
    if change is not None:
        part = parts.CHANGE
        stages = tuple(replace(s, next=False) for s in stages)
        if action.state == "running":
            step = ""  # the job that runs is the action; no step waits for a press
        else:
            step, action = change.step, change.action
            if change.step in ("edit", "stop"):
                step = ""
    finished = (
        not change.step and action.state != "running"
        if change is not None
        else part == parts.REPORT and action.state == "done" and not step
    )
    suggested = None
    sealed = review_dir(reviews, study, "improve")
    if _in_improve(running):
        part, step, finished = parts.IMPROVE, "", False
    elif action.state != "running" and (
        finished or (reported and sealed is not None and sealed.stage != "started")
    ):
        suggested = improve_state(root, ui, reviews, lambda: unpushed(root))
        finished = not suggested.open
        if suggested.action is not None:
            part, step, action = parts.IMPROVE, suggested.step, suggested.action
            stages = tuple(replace(s, next=False) for s in stages)
    words = _words(root, ui, changed, change) if part >= 0 else {}
    if suggested is not None:
        words["commits"] = html.counted(len(suggested.waiting), "commit")
    return StudyState(
        loaded.spec, ui, action, changed, stages, reviews,
        tuple(tuple(row) for row in status.study_rows(found, study)),
        part, step, pushing, words, finished, change, suggested,
    )  # fmt: skip


def of_request(request: Request) -> StudyState | None:
    """The state of the study for this request, made on the first call."""
    if "study" not in request.memo:
        request.memo["study"] = study_state(
            request.app.project, request.app.store.current()
        )
    # the memo holds what any page made; this key holds only the state of the study
    return cast("StudyState | None", request.memo["study"])
