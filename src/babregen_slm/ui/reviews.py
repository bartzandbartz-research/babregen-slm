# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What the page of a gate or coding directory decides, apart from how it is drawn.

For a directory: who acts next and what they do, in plain words (`WHO`); which button the
stage allows (`allowed`); the fixed list of files and the fixed message of the commit of its
step (`commit_files`); whether an agent may run (`agent_allowed`). Everything is derived from
`babregen.review.gate.status` and `babregen.review.coding.status`, which read the files with
fixed names and git and nothing below ``sealed/`` or ``proposals/``; the lists of files below
those folders are the fixed names of the engine, never a listing of the folder.

The steps of a gate before its seal, the two proposals, the assignment and the seal, have no
button on the page of the directory: the step "Prepare the gate" of the page Study takes them in
one press, and the page of the directory says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import cast

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen._tools import ConfigurationError
from babregen.review import coding, gate, vocab
from babregen.review.formats import load
from babregen.spec import RegenSpec

from babregen_slm.ui.status import PREPARE_STEPS, ReviewDir

__all__ = [
    "CHANGED",
    "CLOCK_LIMITS",
    "COMMIT_STEPS",
    "PREPARE_TEXT",
    "PROPOSER_LOGS",
    "SEALED_FILES",
    "WHO",
    "Step",
    "agent_allowed",
    "candidate_paths",
    "candidates",
    "changed_after_commit",
    "changed_text",
    "check_refusal",
    "coding_machine_next",
    "commit_files",
    "next_stage",
    "rate_label",
    "run_names",
    "stage_words",
    "submit_files",
    "unit_label",
]

COMMIT_STEPS = (
    "commit-seal",
    "commit-rating",
    "commit-last",
    "commit-answers",
    "commit-final",
)
"""The next steps of a directory that are a commit by a button of its page."""

SEALED_FILES = ("key", "shown", "first", "second", "assignment")
"""The files with fixed names below ``sealed/``: the same as the engine's ``_SEALED_FILES``,
which a test pins. They are committed with the last rating and are never listed or shown."""

PROPOSER_LOGS = ("propose-first.log", "propose-second.log")
"""The logs that ``babregen gate prepare`` keeps below ``sealed/``, one for each call of the
proposer. They can hold a verdict and a reason, so no page shows them and no commit takes them
before the last rating. The last commit takes those that exist, because nothing is blind then
and a gate that is complete must leave no file behind."""

CLOCK_LIMITS = {"gate": 2, "coding": 120}
"""Seconds that the clock of the browser may differ from the clock of the server before the
page warns. The coding allows 120 seconds. The gate allows no difference between the clock of
the browser and the commit time; a difference cannot be measured to the second across a
request, so the warning starts above 2 seconds."""


@dataclass(frozen=True)
class Step:
    """Who acts at a next step of a directory and what they do.

    Attributes:
        who (str): ``person`` (in the browser), ``agent`` or ``git`` (a commit or a push, by a
            button).
        text (str): What happens, in plain words.
    """

    who: str
    text: str


PREPARE_TEXT = (
    "The gate is not sealed yet. The page Study has the button Prepare the gate: it takes "
    "the gate on where it stopped, lets the proposer write the two proposals, draws the "
    "assignment and seals. A step whose file exists is not repeated. The button prints "
    "counts only, so you may press it and still rate."
)
"""What the page of a gate says at a step that the preparation takes."""

WHO: dict[str, dict[str, Step]] = {
    "gate": {
        **{step: Step("person", PREPARE_TEXT) for step in PREPARE_STEPS},
        "commit-seal": Step(
            "git",
            "Commit seal.toml (with the files of the start that are not committed yet). The "
            "blind page can be built only after this commit. A push is needed only if the "
            "branch has an upstream; without one the blind page records pushed = false.",
        ),
        "push-seal": Step(
            "git",
            "Push the commit of seal.toml: the branch has an upstream, so the blind page "
            "is built only once the commit is on it. If you cannot push to that upstream, "
            "continue on a new branch without one, with the second button; the blind "
            "page then records pushed = false.",
        ),
        "page": Step("person", "Build the next page."),
        "intake": Step(
            "person",
            "Rate every mutant on the page and submit the answers there. The interface "
            "takes them in, commits and pushes.",
        ),
        "commit-rating": Step(
            "git", "Commit the rating that was taken in, with the page it was made on."
        ),
        "commit-last": Step(
            "git",
            "Commit the last rating with its page, verdicts.toml, the sealed files, the logs of "
            "the proposer and the removal of .gitignore.",
        ),
        "check": Step("person", "Run the check of the gate."),
        "none": Step(
            "person", "Nothing: the gate is complete. Run the check to see it."
        ),
    },
    "coding": {
        "page": Step("person", "Build the next page."),
        "intake": Step(
            "person",
            "Answer on the page and submit the answers there. The interface takes them "
            "in and commits.",
        ),
        "commit-answers": Step(
            "git",
            "Commit answers-own.toml with the manifest, the briefs and the first page. The "
            "agent runs only after this commit, so that the own answer comes first.",
        ),
        "propose": Step(
            "nobody",
            "No run has a proposal, so the coding is finished after the first stage: coding "
            "check verifies it and coding report reports the own answers. Nothing is left "
            "to do. If the study plans proposals, an agent writes one for each run from "
            "BRIEF.md, and the second stage follows. Its output is not shown here.",
        ),
        "check": Step(
            "agent",
            "Check the proposals. The agent that checks writes the second look from "
            "BRIEF-CHECK.md; the check of the coding verifies every quotation.",
        ),
        "commit-final": Step(
            "git", "Commit answers-final.toml with the final page and the proposals."
        ),
        "none": Step(
            "person", "Nothing: the coding is complete. Run the check to see it."
        ),
    },
}
"""Who acts at each next step of a gate and of a coding, in plain words."""


def next_stage(spec: RegenSpec, info: ReviewDir) -> str:
    """The stage whose page is the next one, as the engine says (`babregen.review.gate.next_stage`
    and `babregen.review.coding.next_stage`): the stages of a gate follow its seal, which
    has two or three.

    Returns:
        str: ``blind``, ``second``, ``third``, ``own`` or ``final``; ``""`` if none is next
        or the directory cannot be read.
    """
    where = spec.root / info.path
    try:
        if info.kind == "gate":
            return gate.next_stage(spec, where)
        return coding.next_stage(spec.root, where)
    except (ConfigurationError, gate.Failed):
        return ""


def unit_label(info: ReviewDir) -> str:
    """The unit names of a directory for a commit message, as ``a`` or ``a,b``."""
    names = [n.split(".", 1)[-1] if "." in n else n for n in info.units]
    return ",".join(names[:3]) or PurePosixPath(info.path).name


def commit_files(
    root: Path, info: ReviewDir, states_of: dict[str, str], names: tuple[str, ...] = ()
) -> tuple[list[str], str] | None:
    """The fixed list of files and the fixed message of the commit of the next step.

    The list is the one of the ADR (section 6, commit rule 4): the seal with the files of the
    start; a rating with its page; the last rating with its page, ``verdicts.toml``, the
    sealed files and the removal of ``.gitignore``; the own answers with the manifest, the
    briefs and the first page; the final answers with the final page and the proposals. At
    most one file of an evidence chain is in it. A file that is committed and unchanged is
    left out, because a commit of an unchanged path is refused; a tracked file that is gone is
    a removal and stays in. The files below ``sealed/`` and ``proposals/`` are the fixed names
    of the engine, never a listing of the folder.

    Args:
        root: The project root.
        info: The directory.
        states_of: The git state of every path that `candidate_paths` names
            (`babregen._git.states`).
        names: For a coding, the names of its runs, from its manifest.

    Returns:
        tuple[list[str], str] | None: The files and the message; ``None`` if the next step
        is no commit.
    """
    status = info.raw
    if status is None:
        return None
    wanted, message = candidates(info, names)
    step = status.next_step
    if step not in wanted or changed_after_commit(info, states_of, names):
        return None
    return _listed(root, info, wanted[step], states_of), message[step]


def _listed(
    root: Path,
    info: ReviewDir,
    wanted: list[str],
    states_of: dict[str, str],
    coming: tuple[str, ...] = (),
) -> list[str]:
    """The names of `wanted` that a commit takes: those that are present (or `coming`, a
    file that the intake is about to write) and not committed as they are, and a tracked file
    that is gone."""
    files = []
    for name in wanted:
        rel = f"{info.path}/{name}"
        state = states_of.get(rel, "untracked")
        present = (root / rel).exists() or name in coming
        if (present and state != "clean") or (not present and state == "modified"):
            files.append(rel)
    return files


def submit_files(
    root: Path,
    info: ReviewDir,
    stage: str,
    states_of: dict[str, str],
    names: tuple[str, ...] = (),
) -> tuple[list[str], str] | None:
    """The files and the message of the commit that follows the intake of the answers of
    `stage`, before the answers are taken in: what a submission of the page will commit.

    It is the list of `commit_files` for the step that follows the intake, with the file that
    the intake writes counted as present. After the intake `commit_files` gives the same
    list, which a test pins.

    Args:
        root: The project root.
        info: The directory.
        stage: The stage that is open, as `next_stage` says.
        states_of: The git state of every path that `candidate_paths` names.
        names: For a coding, the names of its runs, from its manifest.

    Returns:
        tuple[list[str], str] | None: The files and the message; ``None`` if the commit is
        refused (a committed file changed) or the stage has no commit.
    """
    status = info.raw
    if status is None:
        return None
    wanted, message = candidates(info, names)
    if info.kind == "gate":
        last = stage == "third" or (stage == "second" and status.drawn == 0)
        step = "commit-last" if last else "commit-rating"
        coming = (f"rating-{stage}.toml", *(("verdicts.toml",) if last else ()))
    else:
        step = "commit-answers" if stage == "own" else "commit-final"
        coming = (f"answers-{stage}.toml",)
    if changed_after_commit(info, states_of, names):
        return None
    return _listed(root, info, wanted[step], states_of, coming), message[step]


def rate_label(info: ReviewDir, stage: str) -> str:
    """The words of the one action of a stage that a person does: ``Rate the survivors
    (stage 2 of 3)`` for a gate, ``Code the rejected runs (own answers)`` for a coding.

    The number of the stages is told only when the status knows it: the seal says whether a
    third stage follows, and the status reads that after the blind rating, so the blind stage
    is named without a total.
    """
    if info.kind != "gate":
        return f"Code the rejected runs ({stage} answers)"
    return f"Rate the survivors ({stage_words(info, stage)})"


def stage_words(info: ReviewDir, stage: str) -> str:
    """``stage 2 of 3`` for the stage `stage` of a gate: the number of its stage, and the
    total if the status knows it."""
    number = vocab.GATE_STAGES.index(stage) + 1
    drawn = info.raw.drawn if info.raw is not None else None
    total = "" if drawn is None else f" of {3 if drawn else 2}"
    return f"stage {number}{total}"


_GATE_START = ("gate.toml", "BRIEF-first.md", "BRIEF-second.md")
_CODING_START = ("coding.toml", "BRIEF.md", "BRIEF-CHECK.md", "coding-own.html")
"""The files of the start of a gate and of a coding and the first page of a coding. The first
commit of the directory takes them. Every later commit names them again, because that first
commit may be one of a terminal, where `gate seal` and `coding intake` name one file only: a
file of them that is committed and unchanged is left out, and one that is not goes in."""

CHANGED = (
    "{names} changed after {it} committed. A file of a gate or a coding is committed "
    "once and never written again, so this is a problem and no step: nothing is committed "
    "here, and the check of the directory reports it. If the change was a slip, bring the "
    "committed file back in a terminal with: git restore {paths}"
)
"""What the page of a directory says in place of its next step when a committed file of the
directory differs now. ``{it}`` is "it was" or "they were"."""


def changed_after_commit(
    info: ReviewDir, states_of: dict[str, str], names: tuple[str, ...] = ()
) -> list[str]:
    """The files of the commit lists of a directory that are committed and differ now, or
    that are committed and gone, as paths below the project root.

    A rating, an answers file, a seal, a manifest, a brief, a page and a proposal are written
    once. One that differs from its committed version is never offered for a commit: a blind
    rating that was changed after the second page was seen would get a second commit by a
    button that says "commit the rating". ``.gitignore`` is the one file of the lists that
    changes by design, at the last commit of a gate.
    """
    return [
        path
        for path in candidate_paths(info, names)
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


def candidates(
    info: ReviewDir, run_names: tuple[str, ...] = ()
) -> tuple[dict[str, list[str]], dict[str, str]]:
    """The names below the directory that each commit step may take, and its message.

    The stage of a rating is not known here: both ratings that may be next are named, and
    `commit_files` keeps those that exist and are not committed.
    """
    label = unit_label(info)
    if info.kind == "gate":
        ratings = [f"rating-{s}.toml" for s in vocab.GATE_STAGES]
        pages = [f"gate-{s}.html" for s in vocab.GATE_STAGES]
        return (
            {
                "commit-seal": ["seal.toml", *_GATE_START, ".gitignore"],
                "commit-rating": [*ratings, *pages, *_GATE_START, ".gitignore"],
                "commit-last": [
                    *ratings, *pages, "verdicts.toml", ".gitignore", *_GATE_START,
                    *(f"sealed/{n}.toml" for n in SEALED_FILES),
                    *(f"sealed/{n}" for n in PROPOSER_LOGS),
                ],
            },
            {
                "commit-seal": f"gate({label}): seal",
                "commit-rating": f"gate({label}): rating",
                "commit-last": f"gate({label}): complete",
            },
        )  # fmt: skip
    proposals = [
        f"proposals/{name}{suffix}"
        for name in run_names
        for suffix in (".toml", ".check.toml")
    ]
    return (
        {
            "commit-answers": ["answers-own.toml", *_CODING_START],
            "commit-final": ["answers-final.toml", "coding-final.html", *proposals, *_CODING_START],
        },
        {"commit-answers": "coding: own answers", "commit-final": "coding: final answers"},
    )  # fmt: skip


def check_refusal(root: Path, info: ReviewDir) -> str:
    """Why ``coding check`` is not offered for this directory now, or ``""`` if it is.

    The check can quote a proposal in its problems, and the rater must not see a proposal before
    the own answers are committed: until ``answers-own.toml`` is committed and unchanged
    (``ReviewStatus.committed``), the check is refused for a coding that has a proposal file.
    That is an existence test of the files with fixed names, as ``status`` does, and reads
    nothing. A gate has no such rule.
    """
    if info.kind != "coding":
        return ""
    try:
        if _git.is_committed_clean(root, f"{info.path}/answers-own.toml"):
            return ""
    except ConfigurationError:
        pass
    names = run_names(root, info)
    base = root / info.path / "proposals"
    if any(
        (base / f"{n}{suffix}").exists()
        for n in names
        for suffix in (".toml", ".check.toml")
    ):
        return (
            "A proposal is present and the own answers are not committed yet. The check can "
            "quote a proposal, which you may not see before your own answer is committed: "
            "commit answers-own.toml first."
        )
    return ""


def _about_proposals(status: object) -> bool:
    """Whether the reason that ``coding.status`` gives is about the proposals (missing, or
    failing the check), which is what an agent is for, and not about the runs.

    The status gives the cases apart by its fields, not by its words: a missing proposal has
    the next step ``propose``; failing proposals have the next step ``check`` and
    ``proposals_pass`` false; a run that changed since the start also has the next step
    ``check`` but ``proposals_pass`` stays ``None``, because the proposals are not looked at.
    """
    step = getattr(status, "next_step", "")
    return step == "propose" or (
        step == "check" and getattr(status, "proposals_pass", None) is False
    )


def agent_allowed(info: ReviewDir, final_page_exists: bool) -> str:
    """Why no coding agent may run now, or ``""`` if one may.

    The rules of the ADR: a coding agent runs only after ``answers-own.toml`` is committed,
    so that the own answer comes first by construction, and not once the final page exists,
    because its hash depends on the proposals.
    """
    status = info.raw
    if info.kind != "coding" or status is None:
        return "Only a coding has agents."
    if status.stage == "other-version":
        return status.blocked or "This directory was started with another version."
    if status.stage not in ("proposals-pending", "ready") or not status.committed:
        return "The agent runs after answers-own.toml is committed."
    if final_page_exists:
        return "The final page exists; its hash depends on the proposals, so no agent runs now."
    if status.blocked and not _about_proposals(status):
        return (
            status.blocked
        )  # a run changed since the start, or the like: not the agent's business
    return ""


def coding_machine_next(root: Path, info: ReviewDir) -> bool:
    """Whether the next step of the coding `info` is a machine's: the build of a page that
    nothing blocks, an agent once the own answers are committed (`agent_allowed`), or the check
    of the proposals. The answers, their intake and their commits are the person's."""
    status = info.raw
    if (
        info.kind != "coding"
        or status is None
        or status.stage in ("other-version", "complete")
    ):
        return False
    if status.next_step == "page":
        return not status.blocked
    if status.next_step == "propose":
        return not agent_allowed(
            info, (root / info.path / "coding-final.html").exists()
        )
    return status.next_step == "check" and bool(status.committed)


def run_names(root: Path, info: ReviewDir) -> tuple[str, ...]:
    """The names of the runs of a coding, from its manifest (a file with a fixed name)."""
    try:
        runs = cast(
            list[dict[str, object]],
            load(root / info.path / "coding.toml", "coding")["run"],
        )
        return tuple(str(r["name"]) for r in runs)
    except Exception:  # noqa: BLE001 - no manifest, no list: the commit then names less
        return ()


def candidate_paths(info: ReviewDir, names: tuple[str, ...]) -> list[str]:
    """Every path that `commit_files` may ask about, below the project, for one git call."""
    wanted, _ = candidates(info, names)
    return sorted({f"{info.path}/{n}" for step in wanted.values() for n in step})
