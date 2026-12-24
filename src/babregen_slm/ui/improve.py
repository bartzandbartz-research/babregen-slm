# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The suggestions after a study: where the part Improve is.

A finished study names gaps of the evaluations and evaluations that first candidates fail.
``babregen improve prepare`` lets a proposer suggest an evaluation or a sentence of the
records for them, a person decides on a page, and ``babregen improve apply`` commits each
accepted suggestion alone. The directory is ``<study>-improve``, beside the study, whose files
are only read.

The part is optional. It is offered once the study is finished, and it is open from the moment
at which the suggestions are sealed until the accepted ones are committed and pushed. A study
that found nothing to suggest for, and a project without a proposer, get one sentence that
says so, and stay finished.

`improve_state` reads the directory, the report and git and says which step is open and whose
it is. It writes nothing, and it does not read the study with `babregen.study.read_study`,
which drafts every unit record anew and takes seconds.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen import studyplan
from babregen._tools import ConfigurationError

from babregen_slm.ui import agents, guide, html, reviews, status
from babregen_slm.ui.improve_engine import Accepted, accepted, applied
from babregen_slm.ui.project import read_toml

__all__ = [
    "PROPOSER",
    "ImproveState",
    "findings",
    "follows",
    "improve_state",
    "open_files",
]

PROPOSER = "templates/study/propose_improve.py"
"""The script of a project that proposes, which the freeze copies into the study."""

_FAILS = re.compile(
    r"`([^`\n]+)`(?:\]\([^)\n]*\))? fails in [0-9]+ of [0-9]+ first candidates"
)
"""How the report of a study names an evaluation that first candidates fail."""


@dataclass(frozen=True)
class ImproveState:
    """Where the suggestions after the study are.

    Attributes:
        step (str): The step of the part Improve that a press takes now (``prepare``,
            ``apply`` or ``push``); ``""`` if none.
        action (guide.Action | None): The action that is open; ``None`` if none is.
        begun (bool): Whether the suggestions are sealed: from then on the part is the
            current one until it is done.
        note (str): Why the part is not offered; ``""`` if it is.
        accepted (tuple[Accepted, ...]): The accepted suggestions, in the order in which
            they are applied.
        commits (tuple[tuple[str, str, str], ...]): The commits that applied them, each as
            the suggestion, the short hash and the subject.
    """

    step: str = ""
    action: guide.Action | None = None
    begun: bool = False
    note: str = ""
    accepted: tuple[Accepted, ...] = ()
    commits: tuple[tuple[str, str, str], ...] = ()

    @property
    def open(self) -> bool:
        """Whether the part has begun and waits for a press or for the person."""
        return self.begun and self.action is not None

    @property
    def waiting(self) -> tuple[Accepted, ...]:
        """The accepted suggestions that no commit applied yet."""
        done = {item for item, _, _ in self.commits}
        return tuple(row for row in self.accepted if row.item not in done)


# --- what the files say ----------------------------------------------------------------


def _toml(path: Path) -> dict:
    try:
        return read_toml(path) if path.is_file() else {}
    except (OSError, ValueError):
        return {}


def findings(root: Path, study: str) -> tuple[int, int]:
    """What the study gives to suggest for: how many survivors have the verdict ``gap``, and
    how many evaluations the committed report names as failing in first candidates."""
    rows = _toml(root / study / "gate" / "verdicts.toml").get("verdict", [])
    gaps = sum(1 for row in rows if row.get("verdict") == "gap")
    try:
        report = (root / study / "REPORT.md").read_text(encoding="utf-8")
    except (OSError, ValueError):
        report = ""
    return gaps, len(set(_FAILS.findall(report)))


def open_files(root: Path) -> list[str]:
    """The files of the project that git lists as new, changed or removed: ``babregen
    improve apply`` starts only from a tree without one."""
    try:
        listed = _git.status_entries(root, ["."])
    except ConfigurationError:
        return []
    inside = _git.prefix(root)
    return sorted({path.removeprefix(inside) for _, path in listed})


def follows(ui: studyplan.UiConfig, state: ImproveState) -> studyplan.Follows:
    """What the plan of the next study says of this one: the name of the finished study,
    and the directory of the suggestions if one of them was applied."""
    where = status.place_of(ui.study_dir, "improve")
    return studyplan.Follows(
        Path(ui.study_dir).name, Path(where).name if state.commits else ""
    )


# --- the step that is open -------------------------------------------------------------


def _missing_proposer(root: Path, model: str) -> str:
    """What the project lacks for the suggestions, as one sentence; ``""`` if the command of
    the role can run. A command that only waits for its approval is not missing."""
    if not any(agent.role == agents.IMPROVE_ROLE for agent in agents.load_agents(root)):
        return (
            "This project names no proposer for the suggestions: regen/agents.toml has no "
            f"entry with the role {agents.IMPROVE_ROLE}"
            + (
                "."
                if (root / PROPOSER).is_file()
                else f", and there is no script {PROPOSER}."
            )
            + " Nothing waits for it. To get suggestions, add both and start the interface "
            "again."
        )
    return ""


def _prepare_action(
    root: Path, ui: studyplan.UiConfig, gaps: int, failing: int
) -> guide.Action:
    """The preparation of the suggestions, or the Stop that says why its command cannot
    run, such as an approval that is missing."""
    made = ui.plan.generator if ui.plan is not None else None
    title = "prepare the suggestions"
    try:
        agents.command_of(
            root, agents.IMPROVE_ROLE, {"model": made.model if made is not None else ""}
        )
    except ConfigurationError as exc:
        return guide.Action("improve-agent", title, "terminal", str(exc), lead="Stop")
    found = " and ".join(
        said
        for said in (
            html.counted(gaps, "gap") if gaps else "",
            (
                f"{html.counted(failing, 'evaluation')} that first candidates fail"
                if failing
                else ""
            ),
        )
        if said
    )
    return guide.Action(
        "improve-prepare",
        title,
        "browser",
        f"The study found {found}. One press lets the proposer of regen/agents.toml suggest "
        "an evaluation or a sentence for them. Babregen checks each suggestion and builds "
        "the page on which you decide. Nothing outside the directory of the suggestions is "
        "written.",
        title,
        "/step/improve-prepare",
    )


def _review_action(mine: status.ReviewDir) -> guide.Action:
    """The answers on the page of the suggestions, or the step that the page of their
    directory has."""
    review = status.REVIEWS["improve"]
    if reviews.open_page(mine):
        return guide.Action(
            "improve",
            review.rate[:1].lower() + review.rate[1:],
            "browser",
            "The page is built and waits for the answers.",
            review.rate,
            f"/review/{mine.id}/",
        )
    return guide.Action(
        "improve",
        mine.next or f"look at the {review.noun}",
        "browser",
        mine.blocked or f"The {review.noun} is at the stage {mine.stage}.",
        "open the page of the directory",
        f"/review/{mine.id}/",
        lead="Next" if mine.raw is not None else "Stop",
    )


def _apply_action(root: Path, waiting: int) -> guide.Action:
    """The press that applies the accepted suggestions, or the files that must be committed
    before it."""
    title = "apply and commit the accepted suggestions"
    if dirty := open_files(root):
        more = f" and {len(dirty) - 5} more" if len(dirty) > 5 else ""
        return guide.Action(
            "improve-dirty",
            "commit or restore the files that are not committed",
            "terminal",
            f"Each accepted suggestion becomes one commit, so the project must hold no "
            f"other change. These files are not committed: {', '.join(dirty[:5])}{more}. "
            "Commit them or bring them back, then load this page again.",
            command="git status",
            lead="Stop",
        )
    return guide.Action(
        "improve-apply",
        title,
        "browser",
        f"The press makes {html.counted(waiting, 'commit')}, one for each accepted "
        "suggestion.",
        title,
        "/step/improve-apply",
    )


def improve_state(
    root: Path,
    ui: studyplan.UiConfig,
    reviewed: tuple[status.ReviewDir, ...],
    unpushed: Callable[[], int],
) -> ImproveState:
    """Where the suggestions of the finished study of `ui` are.

    Args:
        root: The project root.
        ui: The tracked file of the interface.
        reviewed: The review directories of the project.
        unpushed: How many commits the upstream lacks; asked only if it matters.
    """
    study = ui.study_dir
    where = status.place_of(study, "improve")
    mine = next((r for r in reviewed if r.path == where), None)
    if mine is None or mine.stage == "started":
        gaps, failing = findings(root, study)
        if not gaps and not failing:
            return ImproveState(
                note="There is nothing to suggest for: no survivor has the verdict gap, "
                "and the report names no evaluation that first candidates fail."
            )
        try:
            missing = _missing_proposer(root, study)
        except ConfigurationError as exc:
            missing = f"The proposer of the suggestions cannot be read: {exc}"
        if missing:
            return ImproveState(note=missing)
        action = _prepare_action(root, ui, gaps, failing)
        return ImproveState("" if action.lead == "Stop" else "prepare", action)
    step = mine.raw.next_step if mine.raw is not None else ""
    if step == "prepare":  # sealed, and its page is missing
        action = _prepare_action(root, ui, *findings(root, study))
        return ImproveState("" if action.lead == "Stop" else "prepare", action, True)
    if step != "none":
        return ImproveState("", _review_action(mine), True)
    rows, made = accepted(root, where), applied(root, where)
    state = ImproveState("", None, True, "", rows, made)
    if waiting := len(state.waiting):
        action = _apply_action(root, waiting)
        step = "" if action.lead == "Stop" else "apply"
        return ImproveState(step, action, True, "", rows, made)
    if unpushed():
        action = guide.Action(
            "improve-push",
            "push the commits",
            "browser",
            "The commits of the suggestions are not pushed yet.",
        )
        return ImproveState("push", action, True, "", rows, made)
    return state
