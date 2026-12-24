# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The tables of the setup page and the page Study: what is done and what is next for every unit of the project.

A unit row has one cell per column of the table of the modules (record, check, deletion test, mutation,
gate, run, coding). The first step that is not done decides the line of the unit and says
what comes next; the steps after it show "waits". The table proposes mutation and gate
before regeneration and blocks only on a real precondition: a missing or faulty record
blocks every step, and a deletion test that finds gaps blocks the regeneration run alone.

The state of a gate or coding directory comes from `babregen.review.gate.status` and
`babregen.review.coding.status` and from nothing else: this module never opens a file
below ``sealed/`` and reads only the names that the two ``status``
functions read. The results of ``mutate`` and ``score`` are shown as they are found; whether
one is stale is judged by the step pages of a later stage.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen.checks import check_unit
from babregen.reports import deletion_test
from babregen.review import _engine, coding, gate
from babregen.spec import RegenSpec, SpecError
from babregen.studyfacts import (
    Results,
    StudyFacts,
    find_results,
    in_order,
    read_found,
    study_facts,
    verdict_of,
)
from babregen.studyplan import StudyPlan

from babregen_slm.ui import html, improve_engine
from babregen_slm.ui.project import (
    below_project,
    by_number,
    plain,
    project_modules,
    unit_stem,
)

__all__ = [
    "COLUMNS",
    "NOT_READ",
    "PAGE_MISSING",
    "REVIEWS",
    "STOP_CLASSES",
    "Cell",
    "Review",
    "ReviewDir",
    "Stage",
    "UnitRow",
    "place_of",
    "review_dirs",
    "review_id",
    "study_gaps",
    "study_rows",
    "study_stages",
]

COLUMNS = ("record", "check", "deletion", "mutation", "gate", "run", "coding")
"""The columns of the table of the modules, in the order of the steps."""

NOT_READ = "not read"
"""The stage of a gate or coding directory that an earlier babregen wrote: nothing of it is
read, it blinds nothing, and the study goes on without it."""

PAGE_MISSING = (
    "The page {kind}.html is missing. A press of {press} on the page Study "
    "writes it again; the proposer does not run again."
)
"""What the interface says of a sealed review without its page, in the place of the
sentence of babregen, which names a command of the terminal."""


@dataclass(frozen=True)
class Review:
    """What differs between the gate and the coding in the interface. Both are one step of
    the same procedure, so every page and every step is written once and reads this.

    Attributes:
        kind (str): ``gate``, ``coding`` or ``improve``: the name of the manifest, of the
            page and of the commands (`place_of` gives the directory).
        noun (str): What the review is called in a sentence.
        engine (ModuleType): The module of babregen with ``status``, ``page_problem``,
            ``intake`` and ``check``.
        result (str): The file that the intake writes beside ``rating.toml``.
        item (str): What is reviewed, in the singular.
        rate (str): The words of the one action of the person.
        intake (str): What the person does at the step ``intake``, in plain words.
        answers (str): What the person gives: ``rating`` or ``answers``.
        proposal (str): What the agent writes, in the word of the page of babregen.
        answer (str): What a proposal proposes: ``verdict`` or ``category``.
        asks (str): What one question of the page is about, one sentence.
        old (Callable[[Path], str]): The sentence of babregen for a directory that an
            earlier babregen wrote; ``""`` for any other.
    """

    kind: str
    noun: str
    engine: ModuleType
    result: str
    item: str
    rate: str
    intake: str
    answers: str
    proposal: str
    answer: str
    asks: str
    old: Callable[[Path], str]

    @property
    def press(self) -> str:
        """The label of the press that prepares the review."""
        return f"Prepare the {'suggestions' if self.kind == 'improve' else self.noun}"

    def next(self, step: str) -> str:
        """What a next step of a directory means, in plain words."""
        return {
            "prepare": self.press[:1].lower() + self.press[1:],
            "intake": self.intake,
            "commit": f"commit the {self.answers}, {self.result} and sealed/",
            "check": f"run {self.kind} check",
            "none": f"nothing: the {self.noun} is complete",
        }.get(step, step)


REVIEWS = {
    "gate": Review(
        "gate", "gate", gate, "verdicts.toml", "survivor", "Rate the survivors",
        "rate the page and submit the answers", "rating", "proposal", "verdict",
        "Survivors of one place for which the proposer proposes the same verdict are one "
        "question. One answer holds for all of them, and a survivor that you judge "
        "differently gets a verdict of its own.",
        _engine.old_gate,
    ),
    "coding": Review(
        "coding", "coding", coding, "categories.toml", "rejected run", "Code the rejected runs",
        "answer on the page and submit the answers", "answers", "suggestion", "category",
        "Runs of one unit that fail in the same way and have the same suggested category "
        "are one question.",
        lambda path: _engine.OLD_CODING if _engine.old_coding(path) else "",
    ),
    "improve": Review(
        "improve", "review of the suggestions", improve_engine, "decisions.toml",
        "finding", "Decide on the suggestions",
        "decide on each suggestion and submit the answers", "answers", "suggestion",
        "decision",
        "Each question shows one suggestion that passed the checks of babregen. You accept "
        "it, change it or refuse it, and give a reason.",
        lambda path: "",
    ),
}  # fmt: skip
"""The gate, the coding and the review of the suggestions, by the kind of their directory."""


def place_of(study: str, kind: str) -> str:
    """The directory of the review `kind` of the study directory `study`: the gate and the
    coding lie in the study, and the suggestions beside it, because the finished study is
    only read."""
    return f"{study}-improve" if kind == "improve" else f"{study}/{kind}"


@dataclass(frozen=True)
class Cell:
    """One cell of a unit row.

    Attributes:
        text (str): What it shows.
        kind (str): ``ok``, ``result``, ``failed`` or ``""`` for a plain state.
        step (str): The step page that opens from the cell; ``""`` if there is none.
    """

    text: str
    kind: str = ""
    step: str = ""


@dataclass(frozen=True)
class UnitRow:
    """One module of the project.

    Attributes:
        module (str): The dotted module name, which is also the name of its unit.
        record (str): The path of the unit record below the project root, or ``""``.
        cells (tuple[Cell, ...]): One cell per column of `COLUMNS`.
        next (str): What comes next, in plain words; ``""`` if nothing does.
        blocked (str): Why the next step cannot be taken, or why a result is stale; else ``""``.
        where (tuple[str, int | None]): A file and line that the reason is about, for an
            editor link; ``("", None)`` if none.
        go (tuple[str, ...]): The step pages that the next step may be started from; the
            table shows each as a link.
        review (str): The address of the gate or coding directory that the next step is
            in; ``""`` if it is in none.
        label (str): What the reason is: ``blocked``, ``finished`` or ``to do``.
    """

    module: str
    record: str = ""
    cells: tuple[Cell, ...] = ()
    next: str = ""
    blocked: str = ""
    where: tuple[str, int | None] = ("", None)
    go: tuple[str, ...] = ()
    review: str = ""
    label: str = "blocked"

    @property
    def has_record(self) -> bool:
        return bool(self.record)


def review_id(kind: str, path: str) -> str:
    """The address of a review directory: its kind, ``-`` and ten hex digits of the hash of
    its path below the project."""
    return f"{kind}-{hashlib.sha256(path.encode('utf-8')).hexdigest()[:10]}"


@dataclass(frozen=True)
class ReviewDir:
    """A review directory of the project, as the ``status`` of its engine reports it.

    Attributes:
        kind (str): ``gate``, ``coding`` or ``improve``.
        path (str): The directory below the project root.
        units (tuple[str, ...]): The units the directory is about, as its manifest names them.
        stage (str): The stage reached; ``unreadable`` if the status could not be made,
            `NOT_READ` for a directory of an earlier babregen.
        next (str): The next step in plain words.
        blocked (str): Why it cannot be taken; ``""`` if nothing blocks it.
        facts (tuple[str, ...]): Counts that the pages show too.
        raw (ReviewStatus | None): The status itself, for the page of the directory; ``None``
            if it could not be made.
        patches (tuple[str, ...]): For suggestions, the files below ``patches/`` that the
            intake wrote, named from the directory.
    """

    kind: str
    path: str
    units: tuple[str, ...]
    stage: str
    next: str
    blocked: str = ""
    facts: tuple[str, ...] = ()
    raw: gate.ReviewStatus | None = None
    patches: tuple[str, ...] = ()

    @property
    def id(self) -> str:
        """The address of the directory: its kind and a hash of its path. A request names a
        directory by this and never by a path."""
        return review_id(self.kind, self.path)

    @property
    def label(self) -> str:
        """What `blocked` is: ``to do`` if the next step is the commit that the reason asks
        for, or the preparation, else ``blocked``."""
        step = self.raw.next_step if self.raw is not None else ""
        return "to do" if step in ("commit", "prepare") else "blocked"


def study_rows(found: Results, study: str) -> list[list[str]]:
    """What the study directory `study` holds, one row for each result, from `found`.

    A row is the part of the study (``control``, ``mutation``, ``canary``, ``run`` or
    ``rescore``), the name of the directory or file, the unit and the result. The parts
    are the places that ``babregen report`` reads; a run record elsewhere in the
    directory is left out, as the report leaves it out.

    The rows of one part are in the order of their names, in which digits count as
    numbers (`babregen_slm.ui.project.by_number`) and a repeated result (``-r2``) comes
    after the one that it repeats. The runs are in the order in which they started, so
    the tenth row of the runs is the tenth run.
    """
    parts = {
        study: "run",
        f"{study}/controls": "control",
        f"{study}/rescore": "rescore",
    }
    rows: list[list[str]] = []
    started: dict[str, str] = {}
    for rel, data in found.mutations:
        if rel.startswith(f"{study}/mutation/"):
            killed, planted = data.get("killed"), data.get("planted")
            rows.append(
                [
                    "mutation",
                    Path(rel).name,
                    str(data.get("unit", "")),
                    f"{killed} of {planted} killed",
                ]
            )
    for rel, data in found.runs:
        part = parts.get(Path(rel).parent.as_posix())
        if part is None or (part == "run" and data.get("protocol") == "score"):
            continue
        result = verdict_of(data)
        if part == "run" and data.get("protocol") == "canary":
            part = "canary"
        elif part == "run":
            seed = data.get("generator", {}).get("seed", "")
            result = f"seed {seed}: {result}"
            started[Path(rel).name] = str(data.get("started", ""))
        rows.append([part, Path(rel).name, str(data.get("unit", "")), result])
    order = ("control", "mutation", "canary", "run", "rescore")

    def place(row: list[str]) -> tuple:
        stem, k = in_order(row[1])
        when = started.get(row[1], "") if row[0] == "run" else ""
        return order.index(row[0]), when, by_number(stem), k

    return sorted(rows, key=place)


@dataclass(frozen=True)
class Stage:
    """One stage of a study, as the page Study shows it.

    Attributes:
        name (str): The stage, such as ``controls``.
        holds (str): What the study directory holds of it, in plain words.
        action (str): The text of the link that takes the stage on; ``""`` if there is
            nothing to do in the interface.
        href (str): The address of that link.
        next (bool): Whether this is the stage to go on with.
    """

    name: str
    holds: str
    action: str = ""
    href: str = ""
    next: bool = False


def _counted(rows: list[list[str]], *words: str) -> str:
    """``3 accepted, 1 rejected``: how many results of `rows` end in each of `words`."""
    counts = [(sum(1 for r in rows if r[3].endswith(w)), w) for w in words]
    other = len(rows) - sum(n for n, _ in counts)
    said = [f"{n} {w}" for n, w in counts if n] + ([f"{other} other"] if other else [])
    return ", ".join(said)


STOP_CLASSES = ("internal", "egress", "model_mismatch")
"""The abort classes that are no reason for a second try but for a stop: the driver, the
network isolation or the loaded model is not what the protocol says."""


def study_stages(
    found: Results,
    study: str,
    reviews: tuple[ReviewDir, ...] = (),
    changed: int = 0,
    plan: StudyPlan | None = None,
    root: Path | None = None,
) -> tuple[Stage, ...]:
    """The stages of the study directory `study` in the order of a study, with what each
    holds and the link that takes it on; one stage is marked as the next.

    The order is that of the tutorial: the controls, the mutation analysis, the canary,
    the runs, the reproduction, the commit of all of them (the machine part), then the gate
    and the coding, which commit by themselves on the page of their directory.

    With a `plan` each stage is counted against it ("2 of 7"), and a stage is the next one
    until the plan is met. Without one the interface does not know how many results the
    protocol asks for: a stage is left with its first result, and the reproduction is
    offered from the first run on, to be taken after the last one. A control against its
    expectation keeps the mark on the controls and offers no link: no run starts before
    it is understood. The reproduction is open until every run with a verdict has its
    rescored copy. From its first copy on, the controls, the mutation analysis and the
    runs offer no link. The gate and the coding are offered after the commit of the
    machine part, because their commits would move the base of a later run.

    Args:
        found: What lies below ``regen/runs/``.
        study: The study directory below the project root.
        reviews: The gate and coding directories with their status.
        changed: How many files of the machine part are not committed (`study_changes`).
        plan: The plan of the study, if ``regen/ui.toml`` holds one.
        root: The project root, to name a run directory that holds no record.
    """
    rows = study_rows(found, study)
    part = {
        name: [r for r in rows if r[0] == name]
        for name in ("control", "mutation", "canary", "run", "rescore")
    }
    facts = study_facts(found, study, root, plan)
    survivors = sum(facts.mutated.values())
    per_unit = Counter(r[2] for r in part["mutation"])
    repeated = ", ".join(
        f"{unit} has {n} reports" for unit, n in sorted(per_unit.items()) if n > 1
    )
    review = {r.kind: r for r in reviews if r.path == f"{study}/{r.kind}"}
    runs, kept, needed = len(part["run"]), len(facts.kept), len(facts.verdicts)
    recorded = facts.closed and not changed
    open_ = not facts.begun  # the machine part takes new results

    def reviewed(kind: str, needed: int, what: tuple[str, str], none: str) -> Stage:
        got = review.get(kind)
        if got is not None and got.stage == NOT_READ:
            return Stage(
                kind, f"{NOT_READ}: {got.blocked.removeprefix(f'{got.path}: ')}"
            )
        if got is not None:
            done = got.stage == "complete"
            said = got.stage if done else f"{got.stage}, next: {got.next}"
            rated = _rated(got) if kind == "gate" else None
            if done and rated is not None and rated < needed:
                said += (
                    f" for {rated} of the {needed} survivors of the study: a report "
                    "with survivors was left out, which babregen report lists as a "
                    "deviation"
                )
            return Stage(
                kind, said, "" if done else f"open the {kind}", f"/review/{got.id}/",
            )  # fmt: skip
        if not needed:
            return Stage(kind, none)
        holds = f"not started: {html.counted(needed, *what)}"
        if not recorded:
            return Stage(
                kind, f"{holds}. It starts after the commit of the machine part"
            )
        return Stage(kind, holds, f"prepare the {kind}", f"/step/{kind}-prepare")

    scored = len(part["control"])
    if not scored:
        controls = "none scored"
    else:
        of = f" of {len(plan.controls)}" if plan and plan.controls else ""
        controls = (
            f"{scored}{of} scored: {_counted(part['control'], 'accepted', 'rejected')}"
        )
        if facts.wrong:
            controls += ". Stop: " + "; ".join(facts.wrong)
        elif plan and plan.controls:
            controls += ", each as the plan expects"
    more_controls = (
        scored < len(plan.controls) if plan and plan.controls else not scored
    )
    units_done = len(per_unit)
    if part["mutation"]:
        of = (
            f" for {units_done} of {html.counted(len(plan.units), 'unit')}"
            if plan and plan.units
            else ""
        )
        mutation = (
            f"{html.counted(len(part['mutation']), 'report')}{of}, {html.counted(survivors, 'survivor')}"
            + (f" ({repeated})" if repeated else "")
        )
    else:
        mutation = "no report"
    more_units = units_done < len(plan.units) if plan and plan.units else not units_done
    planned = plan.planned if plan and plan.runs else 0
    completed = len(facts.done) + len(facts.repeated)
    if runs:
        of = f"{completed} of {planned} runs completed, " if planned else ""
        said = f"{of}{html.counted(runs, 'run')}: {_counted(part['run'], 'accepted', 'rejected', 'aborted')}"
    else:
        said = f"none of {planned}" if planned else "none"
    if facts.empty:
        said += (
            f". {html.counted(len(facts.empty), 'directory', 'directories')} without a record, "
            f"which is no result: {', '.join(facts.empty)}"
        )
    if len(facts.bases) > 1:
        said += f". The results name {len(facts.bases)} base commits"
    if len(facts.protocols) > 1:
        said += (
            f". The runs name {len(facts.protocols)} protocol records: "
            + ", ".join(facts.protocols)
        )
    more_runs = completed < planned if planned else True
    if not needed:
        reproduction = "not rescored"
    else:
        reproduction = (
            f"{kept} of {html.counted(needed, 'run')} rescored"
            if kept
            else "not rescored"
        )
        if facts.differ:
            reproduction += f". Not reproduced: {', '.join(facts.differ)}"
    rescore = ""
    if needed and not facts.closed:
        rescore = (
            "rescore the runs that have no copy"
            if kept
            else "rescore after the last run"
        )
    stopped = bool(facts.wrong)
    # "none needed" is a fact only after the work that shows it: every unit of the plan has
    # its mutation report, and every planned run has ended
    units = plan.units if plan and plan.units else ()
    analysed = sum(1 for u in units if u in facts.mutated)
    analysed_all = analysed == len(units) if units else bool(part["mutation"])
    ended_all = completed >= planned if planned else bool(runs)
    if analysed_all:
        gate_none = "none needed: no mutant survived"
    elif analysed:
        gate_none = (
            f"not known yet: {analysed} of {html.counted(len(units), 'unit')} have a mutation "
            "report"
        )
    else:
        gate_none = "not known yet: the mutation analysis has not run"
    if ended_all:
        coding_none = "none needed: no run was rejected"
    elif completed:
        coding_none = f"not known yet: {completed} of {planned} runs have ended"
    else:
        coding_none = "not known yet: no run has ended"
    stages = [
        Stage(
            "controls", controls,
            "score a control" if open_ and not stopped and (more_controls or not plan) else "",
            "/step/score",
        ),
        Stage(
            "mutation analysis", mutation,
            "mutate a unit" if open_ and (more_units or not plan) else "", "/step/mutate",
        ),
        Stage(
            "canary",
            ", ".join(r[3] for r in part["canary"]) or "not run",
            "" if facts.canary or not open_ else "run the canary", "/step/run?canary=on",
        ),
        Stage(
            "runs", said,
            "start a run" if open_ and not stopped and more_runs else "", "/step/run",
        ),
        Stage("reproduction", reproduction, rescore, "/step/rescore"),
        Stage(
            "commit of the machine part",
            f"not committed: {html.counted(changed, 'file')}" if changed else "nothing to commit",
            "commit the machine part" if changed and facts.closed else "", "/study/commit",
        ),
        reviewed("gate", survivors, ("survivor", ""), gate_none),
        reviewed("coding", len(facts.rejected), ("rejected run", ""), coding_none),
    ]  # fmt: skip
    if facts.begun:
        # the reproduction has begun: what is left of the machine part is its end
        waiting = (
            False,
            False,
            False,
            False,
            not facts.closed,
            bool(changed) and facts.closed,
        )
    else:
        waiting = (
            more_controls or stopped,
            more_units,
            not facts.canary,
            more_runs,
            bool(planned) and bool(needed),  # with a plan, after the last planned run
            False,
        )
    waiting += (bool(stages[6].action), bool(stages[7].action))
    first = next((i for i, w in enumerate(waiting) if w), None)
    return tuple(
        Stage(s.name, s.holds, s.action, s.href, i == first)
        for i, s in enumerate(stages)
    )


def study_gaps(
    found: Results, study: str, facts: StudyFacts, plan: StudyPlan | None = None
) -> list[str]:
    """What a study lacks that no stage can still bring, in plain words.

    The table of the stages can have no next stage while the study is not whole: a record
    that cannot be read, runs without a completed canary, a control against its
    expectation, and, with a plan, a control, a unit or a run that the plan names and the
    study does not hold. ``babregen report`` refuses the first and lists the others as
    deviations, so the page Study does not call such a study done.
    """
    gaps = [
        f"{name} cannot be read, and babregen report refuses the study until it is "
        "corrected or removed"
        for name, _reason in found.unreadable
        if name.startswith(f"{study}/")
    ]
    if facts.tries and not facts.canary:
        gaps.append("the runs have no completed canary")
    gaps += [f"the control {said}" for said in facts.wrong]
    if plan is not None:
        gaps += [
            f"the control {c.name} of the plan is not scored"
            for c in plan.controls
            if c.name not in facts.controls
        ]
        gaps += [
            f"the unit {unit} of the plan has no mutation report"
            for unit in plan.units
            if unit not in facts.mutated
        ]
        completed = len(facts.done) + len(facts.repeated)
        if completed < plan.planned:
            gaps.append(f"{completed} of {plan.planned} runs of the plan are completed")
    return gaps


def _names_of(found: Results, root: Path, path: Path, table: str) -> tuple[str, ...]:
    entries = (read_found(found, root, path) or {}).get(table, [])
    if not isinstance(entries, list):
        return ()
    return tuple(
        sorted({str(e["unit"]) for e in entries if isinstance(e, dict) and "unit" in e})
    )


def review_dirs(spec: RegenSpec, found: Results | None = None) -> tuple[ReviewDir, ...]:
    """Every gate, coding and suggestions directory below ``regen/runs/`` with its status.

    The stage, the next step and the reason come from the ``status`` function of each
    engine. A directory whose status cannot be made shows as ``unreadable`` with
    the reason, and a directory of an earlier babregen as `NOT_READ` with the sentence of
    babregen. A sealed directory without its page gets the reason `PAGE_MISSING`.
    """
    found = found or find_results(spec.root)
    out = []
    runs = spec.root / "regen" / "runs"
    suggested = sorted(
        p.parent.relative_to(spec.root).as_posix() for p in runs.glob("*/improve.toml")
    )
    for review, paths, table in (
        (REVIEWS["gate"], found.gates, "report"),
        (REVIEWS["coding"], found.codings, "run"),
        (REVIEWS["improve"], suggested, "intent"),
    ):
        kind = review.kind
        for rel in paths:
            units = _names_of(found, spec.root, spec.root / rel / f"{kind}.toml", table)
            try:
                s = review.engine.status(spec, spec.root / rel)
            except Exception as exc:  # noqa: BLE001 - shown, not fatal
                stage = NOT_READ if review.old(spec.root / rel) else "unreadable"
                out.append(
                    ReviewDir(kind, rel, units, stage, "", plain(exc, spec.root))
                )
                continue
            if s.stage == "sealed" and s.next_step == "prepare":
                s = replace(
                    s, blocked=PAGE_MISSING.format(kind=kind, press=review.press)
                )
            count = s.survivors if kind == "gate" else s.runs
            noun = "survivor" if kind == "gate" else "run"
            if kind == "improve" and s.stage != "started":
                manifest = spec.root / rel / "improve.toml"
                listed = (read_found(found, spec.root, manifest) or {}).get("item", [])
                count, noun = len(listed), "suggestion"
            facts = () if count is None else (html.counted(count, noun),)
            sealed = spec.root / rel / "seal.toml"
            asked = None
            if kind == "gate" and sealed.is_file():
                asked = (read_found(found, spec.root, sealed) or {}).get("items")
            if facts and type(asked) is int:  # as the preparation says it
                facts = (f"{facts[0]} in {html.counted(asked, 'question')}",)
            out.append(
                ReviewDir(
                    kind, rel, units, s.stage, review.next(s.next_step),
                    s.blocked or "", facts, s,
                    tuple(
                        f"patches/{p.name}"
                        for p in sorted((spec.root / rel / "patches").glob("*.patch"))
                    ),
                )
            )  # fmt: skip
    return tuple(out)


def _rated(review: ReviewDir) -> int | None:
    """How many survivors a gate holds, from its status or its facts; ``None`` if neither
    says it."""
    if review.raw is not None and review.raw.survivors is not None:
        return int(review.raw.survivors)
    for fact in review.facts:
        found = re.match(r"([0-9]+) survivors?\b", fact)
        if found:
            return int(found[1])
    return None


_NO_RUN = ("rescore", "controls", "practice")
"""The directories below which a run record is no run of its unit for the row of the unit:
a rescored copy repeats a run, a control scores a prepared candidate, and a practice
coding is no result."""


def _about(names: tuple[str, ...], spec: RegenSpec, module: str) -> bool:
    return module in names or unit_stem(spec, module) in names


def _row(
    spec: RegenSpec,
    module: str,
    found: Results,
    reviews: tuple[ReviewDir, ...],
    study: str,
):
    waits = Cell("waits")
    unit = spec.units.get(module)
    if unit is None:
        record = Cell("none", "result", "unit")
        return UnitRow(
            module, "", (record, *(waits,) * 6), f"write the unit record of {module}",
            go=("unit",),
        )  # fmt: skip
    rel = unit.source.resolve().relative_to(spec.root.resolve()).as_posix()
    try:
        findings = check_unit(spec, unit)
    except (OSError, KeyError, TypeError, ValueError, SpecError) as exc:
        # a record or a run file that the check cannot read: say so, and go on with the rest
        cells = (Cell("ok"), Cell("cannot run", "failed", "check"), *(waits,) * 5)
        why = f"check could not run for {module}: {type(exc).__name__}: {exc}"
        return UnitRow(
            module, rel, cells, "fix the file the check cannot read", why, go=("check",)
        )
    errors = [f for f in findings if f.level == "error"]
    if errors:
        first = errors[0]
        reason = (
            f"check finds {len(errors)} errors in {first.path}. The first is at line "
            f"{first.line}: {first.id} {first.message}. Fix it in VS Code, then run check."
            if first.line is not None
            else f"check finds {len(errors)} errors in {first.path}: {first.id} "
            f"{first.message}. Fix it in VS Code, then run check."
        )
        cells = (
            Cell("ok"),
            Cell(f"{len(errors)} errors", "failed", "check"),
            *(waits,) * 5,
        )
        return UnitRow(
            module, rel, cells, "fix the record", reason, (first.path, first.line)
        )
    checked = Cell(
        "ok" if not findings else f"{len(findings)} warnings",
        "ok" if not findings else "result",
        "check",
    )
    gaps = deletion_test(spec, module)
    deleted = (
        Cell("regenerable", "ok", "deletion-test")
        if gaps.regenerable
        else Cell(f"{len(gaps.gaps)} gaps", "result", "deletion-test")
    )
    stem = unit_stem(spec, module)
    reports = [(p, d) for p, d in found.mutations if d.get("unit") == module]
    survivors, stale_report, damaged = None, "", ""
    if reports:
        path, data = reports[-1]
        counts = (data.get("planted"), data.get("killed"))
        planted, killed = 0, 0
        if (
            type(counts[0]) is int
            and type(counts[1]) is int
            and 0 <= counts[1] <= counts[0]
        ):
            planted, killed = int(counts[0]), int(counts[1])
        else:
            damaged = (
                f"{path}: planted and killed are not numbers that a report can hold"
            )
        survivors = planted - killed
        try:
            stale_report = "" if damaged else _stale_report(spec, path, data)
        except (OSError, TypeError, ValueError) as exc:
            damaged = f"{path}: {type(exc).__name__}: {exc}"
        text = f"{killed} of {planted}"
        mutated = (
            Cell("unreadable report", "failed", "mutate")
            if damaged
            else (
                Cell(f"stale: {text}", "result", "mutate")
                if stale_report
                else Cell(text, "ok" if not survivors else "result")
            )
        )
    else:
        mutated = Cell("not run", "", "mutate")
    mine = [
        r
        for r in reviews
        if r.kind == "gate" and r.stage != NOT_READ and _about(r.units, spec, module)
    ]
    # a complete gate that rated another number of survivors was made for another report
    rated = _rated(mine[-1]) if mine else None
    other_gate = (
        f"the gate {mine[-1].path} is complete for {rated} survivors, and the newest "
        f"report of {stem} has {survivors}"
        if mine and mine[-1].stage == "complete" and survivors
        and rated is not None and rated != survivors
        else ""
    )  # fmt: skip
    gated = (
        Cell(mine[-1].stage, "ok" if mine[-1].stage == "complete" else "result")
        if mine and not other_gate
        else Cell("of another report", "result") if other_gate
        else Cell("none needed", "ok") if survivors == 0 else Cell("none")
    )  # fmt: skip
    runs = sorted(
        (
            d
            for p, d in found.runs
            if d.get("unit") in (stem, module)
            and d.get("protocol") != "canary"  # a canary judges no module
            and not set(Path(p).parts) & set(_NO_RUN)
        ),
        key=lambda d: str(d.get("started", "")),
    )
    rejected = [d for d in runs if d.get("accepted") is False]
    stale_run = [f for f in findings if f.id in ("PROV08", "PROV09")]
    if runs:
        accepted = runs[-1].get("accepted")
        word = (
            "accepted"
            if accepted is True
            else (
                "rejected"
                if accepted is False
                else str(runs[-1].get("status", "found"))
            )
        )
        ran = (
            Cell(f"stale: {word}", "result", "score")
            if stale_run
            else Cell(word, "ok" if accepted is True else "result")
        )
    else:
        ran = Cell("not run", "", "score")
    coded = [
        r
        for r in reviews
        if r.kind == "coding"
        and r.stage != NOT_READ
        and _about(r.units, spec, module)
        and "practice" not in Path(r.path).parts
    ]
    coding_cell = (
        Cell(coded[-1].stage, "ok" if coded[-1].stage == "complete" else "result")
        if coded
        else Cell("none needed", "ok") if runs and not rejected else Cell("waits" if not runs else "none")
    )  # fmt: skip
    cells = (Cell("ok"), checked, deleted, mutated, gated, ran, coding_cell)

    def row(next_step: str, blocked: str = "", *go: str) -> UnitRow:
        return UnitRow(module, rel, cells, next_step, blocked, ("", None), go)

    if not reports:
        return row(f"run the mutation analysis of {stem}", "", "mutate")
    if damaged:
        return row(f"run the mutation analysis of {stem} again", damaged, "mutate")
    if stale_report:
        return row(f"run the mutation analysis of {stem} again", stale_report, "mutate")
    if survivors and (not mine or other_gate):
        # a gate is made in a study, once: the step has no other place to write to
        if not study:
            return row(
                'name the study directory in the form "The protocol and the study '
                f'directory" of this page: the gate for the {survivors} survivors of '
                f"{stem} is made in a study",
                other_gate,
            )
        if not any(r.path == f"{study}/gate" for r in reviews):
            return row(
                f"prepare the gate for the {survivors} survivors of {stem}",
                other_gate,
                "gate-prepare",
            )
        if other_gate:
            return row("", other_gate)
    if mine and mine[-1].stage != "complete":
        last = mine[-1]
        return UnitRow(
            module, rel, cells, f"gate: {last.next}", last.blocked,
            review=last.id, label=last.label,
        )  # fmt: skip
    if not runs:
        return row(f"judge a candidate or regenerate {stem}", "", "score", "run")
    if stale_run:
        return row(
            f"judge or regenerate {stem} again", stale_run[0].message, "score", "run"
        )
    if ran.text == "aborted":
        return row(
            f"start the aborted run of {stem} again, with the same seed: the machine "
            "failed, not the model",
            "",
            "run",
        )
    if rejected and not coded:
        # a coding is made in a study, once, as a gate is
        if not study:
            return row(
                'name the study directory in the form "The protocol and the study '
                f'directory" of this page: the coding of the rejected runs of {stem} is '
                "made in a study"
            )
        if not any(r.path == f"{study}/coding" for r in reviews):
            return row(
                f"prepare the coding of the rejected runs of {stem}",
                "",
                "coding-prepare",
            )
        return row("")
    if coded and coded[-1].stage != "complete":
        return UnitRow(
            module, rel, cells, f"coding: {coded[-1].next}", coded[-1].blocked,
            review=coded[-1].id, label=coded[-1].label,
        )  # fmt: skip
    return UnitRow(module, rel, cells)


_OBJECT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
"""A full object name: the only form of ``base`` that a mutation report may name."""


def _stale_report(spec: RegenSpec, path: str, data: dict) -> str:
    """Why a mutation report no longer describes its module, or ``""`` if it still does.

    A report is stale when it was made from a tree with uncommitted changes, when the
    module no longer has the recorded hash, or when the module or its evaluations differ
    from the recorded commit. The reason is worded for the person.

    A report is a file of the project, so nothing in it is trusted: the module and the
    evaluations must be plain paths below the project, and ``base`` a full object name that
    git resolves to a commit (it reaches git behind ``--end-of-options``, the paths behind
    ``--`` as literal paths). Anything else is reported as a stale report with that reason.
    """
    module = data.get("module", "")
    evaluations = data.get("evaluations", [])
    day = Path(path).name[:10]
    when = f" of {day}" if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day) else ""
    named = [module, *(evaluations if isinstance(evaluations, list) else [None])]
    if not all(below_project(x) for x in named):
        return (
            f"The mutation report{when} names a module or an evaluation that is not a "
            "path below the project, so it cannot be compared. Run mutate again."
        )
    name = Path(module).name
    if data.get("dirty"):
        return (
            f"The mutation report{when} was made from a tree with uncommitted changes. "
            "Commit first, then run mutate again."
        )
    target = spec.root / module
    recorded = data.get("module_sha256")
    if target.is_file() and recorded != hashlib.sha256(target.read_bytes()).hexdigest():
        return (
            f"The mutation report{when} was made from another {name}. Run mutate again."
        )
    base = data.get("base", "")
    if base:
        if not isinstance(base, str) or not _OBJECT.fullmatch(base):
            return (
                f"The mutation report{when} names a base that is not a commit id, so it "
                "cannot be compared. Run mutate again."
            )
        found = _git.run(
            spec.root, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}"
        )
        if found.returncode != 0:
            return (
                f"The mutation report{when} was made from the commit {base[:12]}, which "
                "this repository does not have. Run mutate again."
            )
        changed = _git.run(
            spec.root, "--literal-pathspecs", "diff", "--quiet", found.stdout.strip(),
            "--", module, *evaluations,
        )  # fmt: skip
        if changed.returncode == 1:
            return (
                f"The module or its evaluations changed since the commit {base[:12]} that "
                f"the mutation report{when} was made from. Run mutate again."
            )
    return ""


def project_rows(
    spec: RegenSpec, reviews: tuple[ReviewDir, ...] = (), found: Results | None = None,
    study: str = "",
) -> tuple[UnitRow, ...]:  # fmt: skip
    """The status of every module of the project, one row each, in path order. `study` is
    the study directory below the project root, in which a gate is made; ``""``: none.
    """
    found = found or find_results(spec.root)
    return tuple(
        _row(spec, module, found, reviews, study) for module in project_modules(spec)
    )
