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
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen import studyfacts, studyplan
from babregen._tools import ConfigurationError
from babregen.spec import RegenSpec

from babregen_slm.ui import commit, config, guide, html, parts, results, status
from babregen_slm.ui.jobs import Job
from babregen_slm.ui.project import Project, load
from babregen_slm.ui.web import Request

__all__ = [
    "StudyState",
    "of_request",
    "report_files",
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
        reviews (tuple[status.ReviewDir, ...]): The gate and coding directories.
        rows (tuple[tuple[str, ...], ...]): The results of the study, one row each.
        part (int): The index in `parts.PARTS` of the part that the action belongs to; ``-1``
            before the first part.
        step (str): The key of the step of that part that the action is; ``""`` if none.
        pushing (bool): Whether the commit of the machine part waits for its push.
        words (dict[str, str]): The counts and names that the sentence of the part holds.
        finished (bool): Whether the report is written, committed and pushed.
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
    """The review directory ``<study>/<name>`` (``gate`` or ``coding``) among `reviews`;
    ``None`` if it is not started."""
    return next((r for r in reviews if r.path == f"{study}/{name}"), None)


def _words(root: Path, ui: studyplan.UiConfig, changed: int) -> dict[str, str]:
    plan = ui.plan
    where = commit.repository(root)
    return {
        "controls": html.counted(len(plan.controls) if plan else 0, "control"),
        "units": html.counted(len(plan.units) if plan else 0, "unit"),
        "runs": html.counted(plan.planned if plan else 0, "run"),
        "files": html.counted(changed, "file"),
        "branch": where.branch or "the branch",
        "upstream": where.upstream or "",
    }


def report_files(root: Path, study: str) -> tuple[str, ...]:
    """The files that the report writes and that exist: the pages and the figures."""
    return results.collect_report(root, study)(0).files


def _report_step(project: Project, study: str, reported: bool, waiting: int) -> str:
    """The step of the report that is open: ``report``, ``commit``, ``push``; ``""`` if
    the report is written, committed and pushed."""
    if not reported:
        return "report"
    names = report_files(project.root, study)
    found = _git.states(project.root, names, project.prefix)
    if any(found.get(n) != "clean" for n in names):
        return "commit"
    return "push" if waiting or unpushed(project.root) else ""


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
    changed = guide.changed_files(root, study, project.prefix)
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
    gate = review_dir(reviews, study, "gate")
    if part == parts.GATE and gate is not None and gate.raw is not None:
        step = parts.GATE_STEPS.get(gate.raw.next_step, step)
    coded = review_dir(reviews, study, "coding")
    if part == parts.CODING and coded is not None and coded.raw is not None:
        step = parts.coding_step(coded.raw.stage, coded.raw.next_step)
    if pushing:
        step = "push"
    elif part == parts.REPORT and action.state == "done":
        step = _report_step(project, study, reported, waiting)
    return StudyState(
        loaded.spec, ui, action, changed, stages, reviews,
        tuple(tuple(row) for row in status.study_rows(found, study)),
        part, step, pushing, _words(root, ui, changed) if part >= 0 else {},
        part == parts.REPORT and action.state == "done" and not step,
    )  # fmt: skip


def of_request(request: Request) -> StudyState | None:
    """The state of the study for this request, made on the first call."""
    if "study" not in request.memo:
        request.memo["study"] = study_state(
            request.app.project, request.app.store.current()
        )
    # the memo holds what any page made; this key holds only the state of the study
    return cast("StudyState | None", request.memo["study"])
