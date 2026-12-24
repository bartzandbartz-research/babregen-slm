# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What the page of a gate or coding directory decides, apart from how it is drawn.

For a directory: who acts next and what they do, in plain words (`who`); the fixed list of
files and the fixed message of the one commit (`commit_files`); which committed file changed.
Everything is derived from `babregen.review.gate.status` and `babregen.review.coding.status`,
which read the files with fixed names and git and nothing below ``sealed/``; the list of
files below that folder is the fixed names of the engine, never a listing of the folder.

A gate and a coding are one step of the same procedure, so every function here is written
once and takes what differs from `babregen_slm.ui.status.REVIEWS`. The preparation has no
button on the page of the directory: the step "Prepare the gate" or "Prepare the coding" of
the page Study takes it in one press, and the page of the directory says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from babregen_slm.ui.status import REVIEWS, ReviewDir

__all__ = [
    "CHANGED",
    "CLOCK_LIMIT",
    "SEALED_FILES",
    "Step",
    "candidate_paths",
    "candidates",
    "changed_after_commit",
    "changed_text",
    "commit_files",
    "open_page",
    "prepare_text",
    "submit_files",
    "unit_label",
    "who",
]

SEALED_FILES = ("proposals.toml", "planted.toml", "draw.toml", "propose.log")
"""The files with fixed names below ``sealed/``: the engine's ``_FILES``, which a test pins,
and the log of the proposer. They can hold an answer and a reason, so no page shows them.
The one commit of a gate or a coding takes them with the rating, because the draw is open
then."""

CLOCK_LIMIT = 120
"""Seconds that the clock of the browser may differ from the clock of the server before the
page warns: the difference that the engine allows between the times of an answer and the
seal."""


@dataclass(frozen=True)
class Step:
    """Who acts at a next step of a directory and what they do.

    Attributes:
        who (str): ``person`` (in the browser) or ``git`` (a commit, by a button).
        text (str): What happens, in plain words.
    """

    who: str
    text: str


def prepare_text(kind: str) -> str:
    """What the page of a review says at a step that the preparation takes."""
    review = REVIEWS[kind]
    if kind == "improve":
        return (
            f"The {review.noun} is not ready to be answered. The page Study has the button "
            f"{review.press}: it lets the proposer write a suggestion for the findings of "
            "the study, lets babregen check each one, seals and builds the page."
        )
    return (
        f"The {kind} is not ready to be answered. The page Study has the button Prepare "
        f"the {kind}: it lets the proposer write a {review.proposal} for every "
        f"{review.item}, makes the sealed draw, seals and builds the page. {review.asks} "
        "What is made already is not made again. The button prints counts only, so you may press it "
        "and still answer."
    )


def who(kind: str, step: str) -> Step:
    """Who acts at the next step `step` of a gate or a coding, in plain words."""
    review = REVIEWS[kind]
    steps = {
        "prepare": Step("person", prepare_text(kind)),
        "intake": Step(
            "person",
            f"{review.intake.capitalize()}. The interface takes them in, commits and "
            "pushes.",
        ),
        "commit": Step(
            "git",
            f"Commit the {review.answers} with the page, {review.result}, the seal and "
            "the sealed files.",
        ),
        "check": Step("person", f"Run the check of the {review.noun}."),
        "none": Step(
            "person",
            f"Nothing: the {review.noun} is complete. Run the check to see it.",
        ),
    }
    return steps.get(step, Step("person", step))


def open_page(info: ReviewDir) -> str:
    """The page of the directory that is open for answers, as the name of its file without
    ``.html``: the kind of a directory that is sealed, not answered and not blocked (its
    page is there and its manifest is the sealed one); ``""`` if none is open."""
    raw = info.raw
    return info.kind if raw and raw.stage == "sealed" and not raw.blocked else ""


def unit_label(info: ReviewDir) -> str:
    """The unit names of a directory for a commit message, as ``a`` or ``a,b``. A coding
    names units; a gate and the suggestions name modules, whose package is left out."""
    cut = 0 if info.kind == "coding" else 1
    names = [n.split(".", cut)[-1] for n in info.units]
    return ",".join(names[:3]) or PurePosixPath(info.path).name


def commit_files(
    root: Path, info: ReviewDir, states_of: dict[str, str]
) -> tuple[list[str], str] | None:
    """The fixed list of files and the fixed message of the one commit of a directory.

    The list: the rating with its page, the result file (``verdicts.toml`` or
    ``categories.toml``), the seal, the manifest, the brief and the sealed files. A file
    that is committed and unchanged is left out, because a commit of an unchanged path is
    refused; a tracked file that is gone is a removal and stays in. The files below
    ``sealed/`` are the fixed names of the engine, never a listing of the folder.

    Args:
        root: The project root.
        info: The directory.
        states_of: The git state of every path that `candidate_paths` names
            (`babregen._git.states`).

    Returns:
        tuple[list[str], str] | None: The files and the message; ``None`` if the next step
        is no commit.
    """
    status = info.raw
    if (
        status is None
        or status.next_step != "commit"
        or changed_after_commit(info, states_of)
    ):
        return None
    wanted, message = candidates(info)
    return _listed(root, info, wanted, states_of), message


def _listed(
    root: Path,
    info: ReviewDir,
    wanted: list[str],
    states_of: dict[str, str],
    coming: tuple[str, ...] = (),
    going: tuple[str, ...] = (),
) -> list[str]:
    """The names of `wanted` that a commit takes: those that are present (or `coming`, a
    file that the intake is about to write) and not committed as they are, and a tracked file
    that is gone (or `going`, a file that the intake is about to remove)."""
    files = []
    for name in wanted:
        rel = f"{info.path}/{name}"
        state = states_of.get(rel, "untracked")
        if name in going:
            taken = state != "untracked"
        elif (root / rel).exists() or name in coming:
            taken = state != "clean"
        else:
            taken = state == "modified"
        if taken:
            files.append(rel)
    return files


def submit_files(
    root: Path, info: ReviewDir, states_of: dict[str, str]
) -> tuple[list[str], str] | None:
    """The files and the message of the commit that follows the intake of the answers,
    before the answers are taken in: what a submission of the page will commit.

    It is the list of `commit_files`, with the files that the intake writes counted as
    present and ``.gitignore``, which the intake removes, counted as gone. After the intake
    `commit_files` gives the same list, which a test pins.

    Returns:
        tuple[list[str], str] | None: The files and the message; ``None`` if the commit is
        refused (a committed file changed).
    """
    if info.raw is None or changed_after_commit(info, states_of):
        return None
    wanted, message = candidates(info)
    coming = ("rating.toml", REVIEWS[info.kind].result)
    return _listed(root, info, wanted, states_of, coming, (".gitignore",)), message


CHANGED = (
    "{names} changed after {it} committed. A file of a gate or a coding is committed "
    "once and never written again, so this is a problem and no step: nothing is committed "
    "here, and the check of the directory reports it. If the change was a slip, bring the "
    "committed file back in a terminal with: git restore {paths}"
)
"""What the page of a directory says in place of its next step when a committed file of the
directory differs now. ``{it}`` is "it was" or "they were"."""


def changed_after_commit(info: ReviewDir, states_of: dict[str, str]) -> list[str]:
    """The files of the commit list of a directory that are committed and differ now, or
    that are committed and gone, as paths below the project root.

    A rating, a result file, a seal, a manifest, a brief, a page and a sealed file are
    written once. One that differs from its committed version is never offered for a
    commit. ``.gitignore`` is the one file of the list that changes by design, at the
    intake.
    """
    return [
        path
        for path in candidate_paths(info)
        if not path.endswith("/.gitignore") and states_of.get(path) == "modified"
    ]


def changed_text(paths: list[str]) -> str:
    """`CHANGED` for these paths; ``""`` for none."""
    if not paths:
        return ""
    return CHANGED.format(
        names=", ".join(PurePosixPath(p).name for p in paths),
        it="it was" if len(paths) == 1 else "they were",
        paths=" ".join(paths),
    )


def candidates(info: ReviewDir) -> tuple[list[str], str]:
    """The names below the directory that its one commit may take, and its message.

    Beside the rating and the result file these are the seal, the page, the manifest and
    the brief, and the sealed files, and the patches of accepted suggestions. A commit may be one of a terminal, which names one
    file only, so every commit names them all: a file that is committed and unchanged is
    left out. ``.gitignore`` is gone after the intake and counts only if it was committed.
    """
    kind = info.kind
    files = [
        "rating.toml", REVIEWS[kind].result, "seal.toml", f"{kind}.html", f"{kind}.toml",
        "BRIEF.md", ".gitignore", *(f"sealed/{name}" for name in SEALED_FILES),
        *info.patches,
    ]  # fmt: skip
    return files, f"{kind}({unit_label(info)}): rating"


def candidate_paths(info: ReviewDir) -> list[str]:
    """Every path that `commit_files` may ask about, below the project, for one git call."""
    return sorted(f"{info.path}/{name}" for name in candidates(info)[0])
