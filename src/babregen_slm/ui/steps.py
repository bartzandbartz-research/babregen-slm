# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One entry per command of the interface: its form, and what it runs.

A `Step` lists its fields, each chosen from a list that the server made or checked against
a limit, and a function that runs the command's value-returning function and returns an
`Outcome` of tables, text and the files written; no terminal text is captured. The four
writers run twice: ``phase=preview`` shows what would be written and writes nothing; the
follow-up form of the preview posts the same fields with ``phase=write``. The interface
does what the command does and edits no source file or record by hand.
"""

from __future__ import annotations

import hashlib
import re
import shlex
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen import studyfacts
from babregen.checks import CHECKS, Finding, exit_code, run_checks, summary_line
from babregen.compact import compaction_report, compaction_summary
from babregen.context import build_context
from babregen.events import EVENTS_FILE, read_events
from babregen.explain import EXAMPLES, example_text, explain_text
from babregen.graph import (
    changed_nodes,
    recorded_nodes,
    regeneration_order,
    stale_units,
    unit_nodes,
)
from babregen.measures import measures_table
from babregen.reports import deletion_test
from babregen.schema import schema_text
from babregen.spec import (
    CONSUMER_KINDS,
    DECISION_STATUSES,
    FIELDS,
    PACES,
    RegenSpec,
    load_spec,
    resolve_unit,
)
from babregen.studyplan import DEFAULT_PROTOCOL, Generator, StudyPlan
from babregen.write import (
    add_consumer,
    add_evidence,
    add_intent,
    add_suggestion,
    new_decision,
    scaffold_unit,
    write_unit,
)

from babregen_slm.lmstudio import LmStudioClient
from babregen_slm.preflight import generator_gap, setup_hash_gap
from babregen_slm.suggest import MAX_COUNT, SYSTEM_PROMPT, request_text, suggest_intent
from babregen_slm.ui import agents, commit, html, improve_engine, parts, results, status
from babregen_slm.ui.config import DEFAULT_ENDPOINT, MachineConfig
from babregen_slm.ui.jobs import Outcome
from babregen_slm.ui.project import (
    by_number,
    plain,
    project_modules,
    read_toml,
    unit_stem,
)

__all__ = [
    "ABOUT",
    "STEPS",
    "Context",
    "Field",
    "Plan",
    "Step",
    "about",
    "form_html",
    "hidden_fields",
    "plan_defaults",
    "preview",
    "read_values",
    "rejected_runs",
]

MAX_TEXT = 20000
"""The longest text of a field, in characters."""

Values = dict[str, Any]


@dataclass(frozen=True)
class Context:
    """What a step may look at.

    Attributes:
        root (Path): The project root.
        spec (RegenSpec | None): The loaded records; ``None`` if they do not load.
        machine (MachineConfig): The settings of this machine: the port and the endpoint
            of the model server. The generator of a run is not here, it is in the plan.
        protocol (str): The default protocol of ``run``, from ``regen/ui.toml``.
        study (str): The study directory below the project root, from ``regen/ui.toml``;
            ``""`` if the project has none. With a study, the long steps and the two
            starts write into the places that ``babregen report`` reads.
        plan (StudyPlan | None): The plan of the study, from the table ``[plan]`` of
            ``regen/ui.toml``; ``None`` if the file has none.
    """

    root: Path
    spec: RegenSpec | None
    machine: MachineConfig = field(default_factory=MachineConfig)
    protocol: str = DEFAULT_PROTOCOL
    study: str = ""
    plan: StudyPlan | None = None

    @property
    def generator(self) -> Generator | None:
        """The generator that the plan names, or ``None`` without a plan or a table."""
        return self.plan.generator if self.plan is not None else None

    @property
    def records(self) -> RegenSpec:
        """The loaded records, for a step that needs them."""
        if self.spec is None:
            raise ValueError("the records of this project do not load")
        return self.spec


@dataclass(frozen=True)
class Plan:
    """What a long step would run.

    Attributes:
        argv (tuple[str, ...]): The program and its arguments: no shell is involved.
        out (str): The path below the project root that the command is told to write, or
            ``""`` for a command that chooses its own (``run``).
        collect (Callable): Makes the collector of the result from the run, see
            `babregen_slm.ui.jobs.Runner.start`.
        timeout (float | None): Seconds after which the job is stopped; ``None`` for none.
        results (bool): Whether exit code 1 is a result of the command, as it is for the
            commands of babregen that judge. ``False``: every code but 0 fails the job.
    """

    argv: tuple[str, ...]
    out: str
    collect: Callable[[], Callable[[int], Outcome]]
    timeout: float | None = None
    results: bool = True

    @property
    def digest(self) -> str:
        """A hash of the command line. The preview carries it into the follow-up form, and
        the start refuses a command line that hashes differently from the one shown."""
        return hashlib.sha256("\0".join(self.argv).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Field:
    """One field of a form.

    Attributes:
        name (str): The form field and the key in the job inputs.
        label (str): The label.
        kind (str): ``select`` (one of the options), ``pick`` (any of them), ``text``,
            ``area`` (several lines), ``int`` (a whole number; `options` holds the bounds
            as ``lo:hi``) or ``check``.
        options (str): For ``select`` and ``pick`` the key in `LISTS`.
        required (bool): Whether an empty value is refused.
        help (str): A hint under the label.
    """

    name: str
    label: str
    kind: str = "text"
    options: str = ""
    required: bool = True
    help: str = ""


@dataclass(frozen=True)
class Step:
    """A command in the interface.

    Attributes:
        name (str): The address ``/step/<name>``.
        title (str): The heading.
        fields (tuple[Field, ...]): The form.
        run (Callable): ``run(context, values, phase)`` returns the `Outcome`; `phase` is
            ``run`` for a step that only reads, ``preview`` or ``write`` for a writer.
        writes (bool): Whether the step is a writer with a preview.
        needs_spec (bool): Whether the records must load.
        plan (Callable | None): For a long step, ``plan(context, values)`` returns the
            `Plan`; the step is previewed (the command line is shown) and then started as a
            subprocess, and `run` is not used.
        blockers (Callable | None): For a step that cannot run yet, what is missing.
        refuses (Callable | None): ``refuses(context, values)`` gives the reason that the
            step must not run for these values, or ``""``; it is asked at the form and before
            the job is made.
    """

    name: str
    title: str
    fields: tuple[Field, ...]
    run: Callable[[Context, Values, str], Outcome]
    writes: bool = False
    needs_spec: bool = True
    plan: Callable[[Context, Values], Plan] | None = None
    blockers: Callable[[Context], list[str]] | None = None
    refuses: Callable[[Context, Values], str] | None = None


def _pairs(values) -> list[tuple[str, str]]:
    return [(v, v) for v in values]


LISTS: dict[str, Callable[[Context], list[tuple[str, str]]]] = {
    "units": lambda c: _pairs(sorted(c.records.units)),
    "decisions": lambda c: _pairs(sorted(c.records.decisions)),
    "unrecorded": lambda c: _pairs(
        m for m in project_modules(c.records) if m not in c.records.units
    ),
    "schemas": lambda c: _pairs(sorted(FIELDS)),
    "examples": lambda c: _pairs(sorted(EXAMPLES)),
    "checks": lambda c: [(i, f"{i}: {text}") for i, _level, text in CHECKS],
    "candidates": lambda c: _pairs(_candidates(c)),
    "gate_dirs": lambda c: _dirs(c, "gate"),
    "coding_dirs": lambda c: _dirs(c, "coding"),
    "improve_dirs": lambda c: _dirs(c, "improve"),
    "bases": lambda c: _bases(c.root),
    "event_runs": lambda c: _pairs(_event_runs(c)),
    "paces": lambda c: _pairs(PACES),
    "kinds": lambda c: _pairs(CONSUMER_KINDS),
    "statuses": lambda c: _pairs(DECISION_STATUSES),
    "open_suggestions": lambda c: [
        (s.id, f"{s.id} ({s.unit}): {s.invariant[:90]}")
        for _, s in sorted(c.records.suggestions.items())
        if s.status == "suggested"
    ],
}
"""The lists that the server makes from the project, by name."""


ABOUT: dict[str, str] = {
    "check": "Compares the records below regen/ with the source tree and lists every "
    "finding. Nothing is written.",
    "deletion-test": "Shows what breaks if the module of the unit is deleted, and which "
    "knowledge its record does not hold yet. Nothing is written.",
    "context": "Builds the bundle that a generator gets for the unit: its record, its "
    "decisions and its evaluations.",
    "compact": "Lists what the records carry that nothing needs any more. Nothing is "
    "written.",
    "why": "Lists the nodes behind the bundle of the unit: every part of the bundle, the "
    "bundle and the module, each with its hash. The nodes are compared with those that "
    "the newest run of the unit recorded. Nothing is written.",
    "stale": "Lists the units whose records, contracts or module changed since their "
    "newest run, with the nodes that differ, in the order in which to regenerate them. "
    "Nothing is written.",
    "trace": "Shows the steps of one run as a tree, each with its seconds: the attempts, "
    "the sessions with the model, the calls of pytest and the slowest evaluations. The "
    "steps are read from events.jsonl of the run directory, which babregen writes from "
    "0.25.0 on. Nothing is written.",
    "measures": "Shows the pace, the intent coverage and the size of the specification "
    "of every unit. Nothing is written.",
    "schema": "Prints the JSON Schema of a kind of record, for an editor.",
    "help": "Explains one check: its condition, a wrong and a right fragment, and the "
    "usual fix.",
    "example": "Prints one complete, valid, commented record of a kind.",
    "mutate": "Plants small faults (mutants) in the module of the unit and runs its "
    "evaluations against each one. A mutant that no evaluation notices survives.",
    "score": "Judges a module that exists as a candidate for the unit: the evaluations, "
    "the unit tests and the dependents run against it. A control of a study is scored "
    "this way.",
    "run": "The local model writes the module of the unit anew from its bundle, and the "
    "result is judged as score judges a candidate. The canary sends only one short "
    "prompt: it shows that the model server answers as the plan says, before a long "
    "run starts.",
    "rescore": "Judges the final module of every run of the study again and compares each "
    "verdict with the recorded one. This is the reproduction of the study.",
    "report": "Reads the study directory and writes what it holds: the numbers, the "
    "deviations and what follows, as REPORT.md and as one page REPORT.html in the study "
    "directory. The report states the four research questions of a study, and a section "
    "that answers one names it. For the first question it drafts every unit record anew "
    "from the code of the base commit and compares the draft with the record. The section "
    '"Integrity of the archive" recomputes the hashes of the archived files and compares '
    'them with the records. The section "Deviations" compares the runs with the plan. '
    "A report that is there is replaced.",
    "gate-prepare": "Takes the gate of the study to its page in one command: the proposer of "
    "regen/agents.toml writes a proposal for every survivor, babregen forms the questions "
    "(the survivors of one place for which the proposer proposes the same verdict), draws "
    "each question with probability 1 in 10, the proposer writes planted proposals for each "
    "drawn one, and babregen seals the gate and builds its page. What is made already is not made "
    "again. The command prints counts only, and the output of the proposer is kept below "
    "gate/sealed/, where nobody reads it before the answers are submitted.",
    "coding-prepare": "Takes the coding of the study to its page in one command: the "
    "proposer of regen/agents.toml writes a suggestion for every rejected run, babregen "
    "forms the items (the runs of one unit that fail in the same way and have the same "
    "suggested category), draws each item with probability 1 in 10, the proposer writes "
    "planted suggestions for each drawn one, and babregen seals the coding and builds its "
    "page. What is made already is not made again. The command prints counts only, and "
    "the output of the proposer is kept below coding/sealed/, where nobody reads it "
    "before the answers are submitted.",
    "improve-prepare": "Takes the suggestions after the study to their page in one command: "
    "babregen collects the gaps of the gate and the evaluations that first candidates fail, "
    "the proposer of regen/agents.toml suggests an evaluation or a sentence for them, and "
    "babregen checks each suggestion before it is shown. An evaluation must pass with the "
    "module, fail with the mutant that it names, and is run against the accepted rebuilds. "
    "Then babregen seals the suggestions and builds the page on which you decide. The files "
    "of the study are only read.",
    "improve-apply": "Applies the patch of each accepted suggestion and commits it alone. The "
    "project must hold no change that is not committed. After the last commit babregen "
    "check and babregen stale say what the commits changed. A press after a failure goes "
    "on with the suggestions that are left.",
    "gate-check": "Verifies what the gate directory holds as far as it has come. "
    "Nothing is written.",
    "coding-check": "Verifies what the coding directory holds as far as it has come. "
    "Nothing is written.",
    "improve-check": "Verifies what the directory of the suggestions holds as far as it has "
    "come. Nothing is written.",
    "unit": "Drafts the record of a module that has none yet.",
    "add-intent": "Appends one intent item to the record of a unit: a scope, an invariant, "
    "a reason and the evaluations that hold it.",
    "add-consumer": "Appends one consumer to the record of a unit: who breaks when the "
    "unit changes.",
    "add-decision": "Writes a decision record below regen/decisions/. The protocol of a "
    "study is such a record.",
    "suggest": "Asks the model of the plan, on this machine, for intent items of one unit. "
    "The model is sent the source of the module and the invariants that the unit has. Each "
    "suggestion becomes a suggestion record below regen/suggestions/, which is no part of "
    "the regeneration bundle and changes no verdict. A suggestion is no intent item: you "
    "accept one at a time in the step Add an intent item, where you can change its words, "
    "or you reject it in the record.",
    "add-evidence": "Writes an evidence record below regen/evidence/: one observation about "
    "an intent item of a unit, something that a running system or a user showed. An "
    "observation is no part of the regeneration bundle and changes no verdict. A person "
    "promotes or dismisses it later. From babregen 0.32.0 on the commands are babregen "
    "observe promote and babregen observe dismiss.",
}
"""What each step does, in one or two sentences, for the head of its form."""


def _where(c: Context, step: str) -> list[str]:
    """Where a step writes and what its lists hold, with a study directory and without."""
    s = c.study
    if step == "mutate":
        place = f"{s}/mutation/<unit>.toml" if s else "regen/runs/mutate/"
        return [f"The report goes to {place}."]
    if step == "score":
        if not s:
            return ["The run directory goes below regen/runs/."]
        return [
            (
                f"The control goes to {s}/controls/<name of the candidate file>. A name that "
                "ends in -positive or -negative states the verdict that the control is "
                "expected to give."
            ),
            (
                f"The list of candidates also holds the Python files of {s}/controls/"
                "candidates/, tracked or not."
            ),
        ]
    if step == "run":
        made, lines = c.generator, []
        if made is not None and made.model:
            lines.append(
                f"Generator, from the plan: {made.model}, template {made.template}, "
                f"reasoning {made.reasoning}, context length {made.context_length}. "
                f"Protocol: {c.protocol}."
            )
        if s:
            lines.append(
                f"A run goes to {s}/<unit>-seed<seed>-try<k> and needs a seed. The canary "
                f"goes to {s}/canary. A completed run is not repeated. After an aborted "
                "run the same unit and seed give -try2."
            )
        else:
            lines.append("The run directory goes below regen/runs/.")
        return lines
    if step == "rescore" and s:
        return [
            (
                f"It reads the runs directly below {s} and keeps the rescored runs below "
                f"{s}/rescore. Press it after the last run. A run that has its copy is "
                "not scored again, so a rescoring that was stopped goes on where it stopped."
            )
        ]
    if step in ("gate-prepare", "coding-prepare"):
        kind = step.partition("-")[0]
        source = (
            f"the reports of {s}/mutation that have survivors"
            if kind == "gate"
            else "the rejected runs of the study"
        )
        return [
            (
                f"The {kind} goes to {s}/{kind}, from {source}. The proposer is the entry "
                f"{kind}-propose of regen/agents.toml, approved in a terminal. A {kind} "
                "that was started and has no page is taken on where it stopped."
            )
        ]
    if step == "improve-prepare" and s:
        return [
            (
                f"The suggestions go to {status.place_of(s, 'improve')}, beside the study. The "
                f"proposer is the entry {agents.IMPROVE_ROLE} of regen/agents.toml, approved "
                "in a terminal."
            )
        ]
    return []


def about(step: Step, c: Context) -> list[str]:
    """What `step` does and where it writes for this project, as the lines that its form
    shows first."""
    return [ABOUT[step.name], *_where(c, step.name)] if step.name in ABOUT else []


def read_values(step: Step, context: Context, form: Mapping[str, list[str]]) -> Values:
    """The validated values of a form.

    Raises:
        ValueError: If a value is not one of the listed options, a required one is empty,
            or a text is longer than `MAX_TEXT` or holds a control character.
    """
    values: Values = {}
    for f in step.fields:
        got = form.get(f.name, [])
        if f.kind == "check":
            values[f.name] = got[:1] == ["on"]
            continue
        listed = LISTS[f.options](context) if f.kind in ("select", "pick") else []
        options = {v for v, _ in listed}
        if f.kind == "pick":
            if not set(got) <= options:
                raise ValueError(f"{f.label}: choose from the list")
            values[f.name] = sorted(got)
            continue
        text = (got[0] if got else "").replace("\r\n", "\n").strip()
        if len(text) > MAX_TEXT or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", text):
            raise ValueError(
                f"{f.label}: the text is too long or has a control character"
            )
        if f.required and not text:
            raise ValueError(f"{f.label}: fill this in")
        if f.kind == "int" and text:
            lo, hi = (int(x) for x in f.options.split(":"))
            if not (text.isascii() and text.isdigit() and lo <= int(text) <= hi):
                raise ValueError(f"{f.label}: a whole number from {lo} to {hi}")
            text = str(int(text))
        if f.kind == "select" and text and text not in options:
            raise ValueError(f"{f.label}: choose from the list")
        values[f.name] = text
    return values


def form_html(
    step: Step, context: Context, token: str, chosen: Mapping[str, str]
) -> html.Html:
    """The form of a step, below what the step does and where it writes; `chosen` fills a
    field that a link of the setup page or the page Study names: a listed option, a number or a check box.
    """
    e = html.esc
    rows = []
    for f in step.fields:
        name, picked = f.name, chosen.get(f.name, "")
        hint = f'<span class="note">{e(f.help)}</span>' if f.help else ""
        options = LISTS[f.options](context) if f.kind in ("select", "pick") else []
        if f.kind == "int":
            lo, hi = f.options.split(":")
            given = (
                picked.isascii()
                and picked.isdigit()
                and int(lo) <= int(picked) <= int(hi)
            )
            value = f' value="{int(picked)}"' if given else ""
            field = f'<input type="number" name="{name}" min="{lo}" max="{hi}"{value}>'
            rows.append(f'<label class="text">{e(f.label)}{field}{hint}</label>')
        elif f.kind == "check":
            on = " checked" if picked == "on" else ""
            rows.append(
                f'<label><input type="checkbox" name="{name}"{on}> {e(f.label)}</label>'
                f"{hint}<br>"
            )
        elif f.kind == "pick":
            boxes = (
                "".join(
                    f'<label><input type="checkbox" name="{name}" value="{e(v)}"> {e(t)}</label> '
                    for v, t in options
                )
                or '<span class="note">The list is empty.</span>'
            )
            rows.append(
                f"<fieldset><legend>{e(f.label)}</legend>{boxes}{hint}</fieldset>"
            )
        elif f.kind == "select":
            field = html.select(name, options, picked)
            rows.append(f'<label class="text">{e(f.label)}{field}{hint}</label>')
        else:
            field = (
                f'<textarea name="{name}" rows="4"></textarea>'
                if f.kind == "area"
                else f'<input type="text" name="{name}">'
            )
            rows.append(f'<label class="text">{e(f.label)}{field}{hint}</label>')
    said = "".join(f"<p>{e(line)}</p>" for line in about(step, context))
    head = f'<div class="about">{said}</div>' if said else ""
    missing = step.blockers(context) if step.blockers else []
    if missing:
        items = "".join(f"<li>{e(m)}</li>" for m in missing)
        where = (
            f"<p>Choose it on the {html.link('/', 'setup page')}.</p>"
            if any("setup page" in m for m in missing)
            else ""
        )
        return html.Html(
            f'{head}<p class="error">This step cannot start yet. Missing:</p>'
            f"<ul>{items}</ul>{where}"
        )
    previews = step.writes or step.plan is not None
    phase = '<input type="hidden" name="phase" value="preview">' if previews else ""
    button = "Preview" if previews else "Run"
    note = (
        '<p class="note">The preview shows what would be written or run. Nothing '
        "happens before you confirm it there.</p>"
        if previews
        else ""
    )
    return html.Html(
        head
        + html.form(f"/step/{step.name}", token, "".join(rows) + phase, button)
        + note
    )


# --- results as data: tables, text, files -----------------------------------------------


def _blocks(markdown: str) -> tuple[list[dict], str]:
    tables: list[dict] = []
    other: list[str] = []
    title = ""
    current: dict[str, Any] | None = None
    for line in markdown.splitlines():
        if line.startswith("|"):
            cells = [c.strip().strip("`") for c in line.strip().strip("|").split("|")]
            if current is None:
                current = {"title": title, "headers": cells, "rows": []}
                tables.append(current)
            elif not set(line) <= set("|-: "):
                current["rows"].append(cells)
            continue
        current = None
        if line.startswith("#"):
            title = line.lstrip("# ").strip()
        elif line.strip():
            other.append(line.strip())
    return tables, "\n".join(other)


def _findings(findings: list[Finding], title: str = "Findings") -> dict:
    rows = [
        [
            {"path": f.path, "line": f.line} if f.path else "",
            f.level,
            f.id,
            f.message,
            f.suggestion or "",
        ]
        for f in findings
    ]
    return {
        "title": title,
        "headers": ["file", "level", "id", "message", "similar"],
        "rows": rows,
    }


def _save(root: Path, rel_dir: str, stem: str, suffix: str, text: str) -> str:
    """Create a new file below `rel_dir`, with ``-r2``, ``-r3`` for a name that is taken."""
    directory = root / rel_dir
    directory.mkdir(parents=True, exist_ok=True)
    path = results.free_path(directory, stem, suffix)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return path.relative_to(root).as_posix()


# --- the steps that only read ------------------------------------------------------------


def _check(c: Context, v: Values, phase: str) -> Outcome:
    findings = run_checks(c.records)
    code = exit_code(findings, bool(v["strict"]))
    summary = summary_line(c.records, findings)
    return Outcome("result" if code else "ok", summary, tables=(_findings(findings),))


def _deletion(c: Context, v: Values, phase: str) -> Outcome:
    done = deletion_test(c.records, str(v["unit"]))
    tables, text = _blocks(done.markdown)
    if done.gaps:
        tables.append(_findings(list(done.gaps), "Gaps"))
    summary = (
        "regenerable" if done.regenerable else f"not regenerable: {len(done.gaps)} gaps"
    )
    return Outcome(
        "ok" if done.regenerable else "result",
        summary,
        message=text,
        tables=tuple(tables),
    )


def _context(c: Context, v: Values, phase: str) -> Outcome:
    unit = str(v["unit"])
    bundle = build_context(c.records, unit)
    digest = hashlib.sha256(bundle.encode("utf-8")).hexdigest()
    files = (
        (_save(c.root, "regen/runs/context", f"{unit}-{digest[:12]}", ".md", bundle),)
        if v["save"]
        else ()
    )
    message = f"sha256 {digest}, {len(bundle.encode('utf-8'))} bytes."
    texts = ({"title": "Bundle", "text": bundle},)
    return Outcome("ok", f"bundle of {unit}", message=message, texts=texts, files=files)


def _compact(c: Context, v: Values, phase: str) -> Outcome:
    findings = compaction_report(c.records)
    return Outcome("ok", compaction_summary(findings), tables=(_findings(findings),))


def _measures(c: Context, v: Values, phase: str) -> Outcome:
    return Outcome(
        "ok",
        "measures of every unit",
        tables=tuple(_blocks(measures_table(c.records))[0]),
    )


def _why(c: Context, v: Values, phase: str) -> Outcome:
    unit = resolve_unit(c.records, str(v["unit"])).name
    current = unit_nodes(c.records, unit)
    newest = recorded_nodes(c.records).get(unit)
    state = dict(changed_nodes(newest[1], current)) if newest else {}
    rows = [
        [node, digest[:12], state.get(node, "same") if newest else ""]
        for node, digest in current.items()
    ]
    rows += [[node, "", what] for node, what in state.items() if what == "removed"]
    differ = len(state)
    if newest is None:
        message = (
            "No run of this unit has recorded node hashes, so nothing is compared."
        )
        summary = f"{len(current)} nodes of {unit}"
    else:
        message = f"Compared with {newest[0]}."
        summary = f"{len(current)} nodes of {unit}, {differ} differ from the newest run"
    table = {"title": "Nodes", "headers": ["node", "sha256", "state"], "rows": rows}
    return Outcome(
        "result" if differ else "ok", summary, message=message, tables=(table,)
    )


def _event_runs(c: Context) -> list[str]:
    """The run directories below regen/runs that hold an event file, newest name first,
    with digits as numbers."""
    runs = c.root / "regen" / "runs"
    found = [p.parent.relative_to(c.root).as_posix() for p in runs.rglob(EVENTS_FILE)]
    return sorted(found, key=by_number, reverse=True)


_SLOWEST = 10


def _trace(c: Context, v: Values, phase: str) -> Outcome:
    chosen = str(v["run"])
    events = read_events(c.root / chosen)
    known = {e.id for e in events}
    level: dict[int, int] = {}
    rows = []
    for found in events:  # sorted by id, so a parent comes before its children
        level[found.id] = level[found.parent] + 1 if found.parent in known else 0
        if found.name in ("evaluation", "dependent"):
            continue
        shown = ", ".join(f"{key}={value}" for key, value in found.attributes.items())
        rows.append(
            [
                "\u00b7 " * level[found.id] + found.name,
                f"{found.seconds:.3f}",
                found.status,
                shown if len(shown) <= 120 else shown[:117] + "...",
            ]
        )
    tests = sorted(
        (e for e in events if e.name == "evaluation"),
        key=lambda e: e.seconds,
        reverse=True,
    )
    slow = [
        [
            str(e.attributes.get("id", "")),
            f"{e.seconds:.3f}",
            str(e.attributes.get("outcome", "")),
        ]
        for e in tests[:_SLOWEST]
    ]
    total = events[0].seconds if events else 0.0
    sessions = sum(e.seconds for e in events if e.name == "session")
    summary = (
        f"{len(events)} events of {chosen}: {total:.1f} s in all, "
        f"{sessions:.1f} s in sessions with the model, {len(tests)} test outcomes"
    )
    tables = [
        {
            "title": "Steps",
            "headers": ["step", "seconds", "status", "attributes"],
            "rows": rows,
        }
    ]
    if slow:
        tables.append(
            {
                "title": "Slowest tests",
                "headers": ["test", "seconds", "outcome"],
                "rows": slow,
            }
        )
    failed = any(e.status != "ok" for e in events)
    return Outcome("result" if failed else "ok", summary, tables=tuple(tables))


def _stale(c: Context, v: Values, phase: str) -> Outcome:
    recorded = recorded_nodes(c.records)
    stale = {
        s.unit: s
        for s in stale_units(
            c.records, {n: nodes for n, (_, nodes) in recorded.items()}
        )
    }
    rows = [
        [name, recorded[name][0], f"{state}: {node}"]
        for name in regeneration_order(c.records, list(stale))
        for node, state in stale[name].changes
    ]
    without = len(c.records.units) - len(recorded)
    summary = (
        f"stale: {len(stale)}, current: {len(recorded) - len(stale)}, "
        f"no run with node hashes: {without}"
    )
    table = {
        "title": "Stale units",
        "headers": ["unit", "newest run", "change"],
        "rows": rows,
    }
    return Outcome(
        "result" if stale else "ok", summary, tables=(table,) if rows else ()
    )


def _schema(c: Context, v: Values, phase: str) -> Outcome:
    kind, text = str(v["kind"]), schema_text(str(v["kind"]))
    files: tuple[str, ...] = ()
    if v["write"]:
        if (c.root / "regen" / "schemas" / f"{kind}.json").exists():
            raise ValueError(
                f"regen/schemas/{kind}.json exists; the interface never overwrites a file"
            )
        files = (_save(c.root, "regen/schemas", kind, ".json", text),)
    texts = ({"title": f"Schema of {kind}", "text": text},)
    return Outcome("ok", f"schema of {kind}", texts=texts, files=files)


def _explain(c: Context, v: Values, phase: str) -> Outcome:
    ident = str(v["id"])
    return Outcome("ok", ident, texts=({"title": ident, "text": explain_text(ident)},))


def _example(c: Context, v: Values, phase: str) -> Outcome:
    kind = str(v["kind"])
    texts = ({"title": f"Example {kind}", "text": example_text(kind)},)
    return Outcome("ok", f"example {kind}", texts=texts)


# --- the long steps: a command line that a subprocess runs -----------------------------


def _tracked(root: Path) -> list[str]:
    """The tracked Python files of the project, as the candidates of ``score``."""
    done = _git.run(root, "ls-files", "-z", "--", "*.py")
    names = [n for n in done.stdout.split("\0") if n] if done.returncode == 0 else []
    return sorted(names)[:2000]


def _candidates(c: Context) -> list[str]:
    """The candidates of ``score``: for a study the Python files of its directory
    ``controls/candidates/`` first, tracked or not, then the tracked Python files."""
    place = f"{c.study}/controls/candidates"
    first = (
        sorted(
            f"{place}/{p.name}"
            for p in (c.root / place).iterdir()
            if p.suffix == ".py" and p.is_file() and not p.is_symlink()
        )
        if c.study and (c.root / place).is_dir()
        else []
    )
    return first + [name for name in _tracked(c.root) if name not in first]


def _bases(root: Path) -> list[tuple[str, str]]:
    """``HEAD`` and the last ten commits, the revisions that ``score`` may judge against."""
    found = [("HEAD", "HEAD (the current commit)")]
    done = _git.run(root, "log", "-n", "10", "--format=%H %s")
    for line in done.stdout.splitlines() if done.returncode == 0 else []:
        sha, _, subject = line.partition(" ")
        found.append((sha, f"{sha[:12]} {subject}"))
    return found


def _command(c: Context, *words: str) -> list[str]:
    return [sys.executable, "-m", "babregen", "--root", str(c.root), *words]


def _from_data(c: Context, part: str, key: str, **fields: object) -> list[str]:
    """The command of the step `key` of the part `part`, from the table of
    `babregen_slm.ui.parts`, with its places filled: the interface runs the words that the
    table shows."""
    words = parts.fill(parts.step(part, key).commands[0], **fields)
    return _command(c, *words[1:])


def _stem(c: Context, unit: str) -> str:
    return unit_stem(c.records, resolve_unit(c.records, unit).name)


def _today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


PLAN = "the plan of the study (the table [plan] of regen/ui.toml)"
"""How a refusal names the plan."""


def _facts(c: Context) -> studyfacts.StudyFacts:
    return studyfacts.study_facts(
        studyfacts.find_results(c.root, c.study), c.study, c.root, c.plan
    )


def _closed(c: Context, facts: studyfacts.StudyFacts, what: str) -> None:
    """Refuse a new result of the machine part once the reproduction has begun."""
    if facts.begun:
        raise ValueError(
            f"{c.study}/rescore holds rescored runs: the reproduction of this study has "
            f"begun, and it comes after the last result. {what} that is added now would "
            "not be part of what was reproduced. If the protocol allows it, remove "
            f"{c.study}/rescore in a terminal first and rescore again afterwards."
        )


def _once(c: Context, rel: str, what: str) -> None:
    """Refuse a step of a study whose result `rel` exists (decision D3)."""
    raise ValueError(
        f"{rel} exists: {what}. A step of a study is taken once, and a second result "
        "beside the first is a deviation that babregen report lists. To take the step "
        f"again, remove the result in a terminal (rm -r {shlex.quote(rel)}) and say so "
        "in the protocol record."
    )


def _planned(label: str, given: object, planned: int | None) -> str:
    """The value of a field that the plan fixes: the planned one for an empty field, and a
    refusal for another one."""
    if planned is None:
        return str(given or "")
    if given and str(given) != str(planned):
        raise ValueError(
            f"{label}: {PLAN} names {planned}, and the form says {given}. A study is "
            "run with the values of its protocol."
        )
    return str(planned)


def plan_defaults(step: Step, c: Context) -> dict[str, str]:
    """The values that the plan of the study fixes for the form of `step`."""
    if c.plan is None or not c.study:
        return {}
    fixed = {
        "mutate": {"timeout": c.plan.mutate_timeout},
        "run": {"attempts": c.plan.attempts},
    }.get(step.name, {})
    return {key: str(value) for key, value in fixed.items() if value is not None}


def _plan_mutate(c: Context, v: Values) -> Plan:
    """``mutate`` writes its report to ``regen/runs/mutate/<date>-<unit>-<commit12>[-r<k>].toml``,
    in a study to ``<study>/mutation/<unit>[-r<k>].toml``."""
    unit = str(v["unit"])
    if c.study:
        path = c.root / c.study / "mutation" / f"{_stem(c, unit)}.toml"
        rel = path.relative_to(c.root).as_posix()
        if path.exists():
            _once(c, rel, "the mutation report of this unit")
        _closed(c, _facts(c), "A mutation report")
        if c.plan is not None:
            if c.plan.units and resolve_unit(c.records, unit).name not in c.plan.units:
                raise ValueError(
                    f"Unit: {PLAN} names the units {', '.join(c.plan.units)}"
                )
            v = {
                **v,
                "timeout": _planned(
                    "Seconds per evaluation run", v["timeout"], c.plan.mutate_timeout
                ),
            }
            if v["max"]:
                raise ValueError(
                    f"Maximum number of mutants: {PLAN} names no limit, so every "
                    "mutant is planted"
                )
    else:
        stem = f"{_today()}-{_stem(c, unit)}-{_git.commit_of(c.root)[:12]}"
        path = results.free_path(c.root / "regen" / "runs" / "mutate", stem, ".toml")
    out = path.relative_to(c.root).as_posix()
    argv = _command(c, "mutate", unit, "--out", out)
    for key in ("max", "timeout"):
        argv += [f"--{key}", v[key]] if v[key] else []
    return Plan(tuple(argv), out, lambda: results.collect_mutate(c.root, out))


def _plan_score(c: Context, v: Values) -> Plan:
    """``score`` writes a new run directory ``regen/runs/<date>-<unit>-score-<candidate>[-r<k>]/``,
    in a study the control ``<study>/controls/<candidate>[-r<k>]/``."""
    unit, candidate = str(v["unit"]), str(v["candidate"])
    if c.study:
        name = Path(candidate).stem
        path = c.root / c.study / "controls" / name
        rel = path.relative_to(c.root).as_posix()
        if (path / "run.toml").exists():
            _once(c, rel, f"the control {name} is scored")
        _closed(c, _facts(c), "A control")
        if c.plan is not None and c.plan.controls:
            planned = c.plan.control(name)
            if planned is None:
                names = ", ".join(x.name for x in c.plan.controls)
                raise ValueError(f"Candidate: {PLAN} names the controls {names}")
            if resolve_unit(c.records, unit).name != planned.unit:
                raise ValueError(
                    f"Unit: {PLAN} scores the control {name} for {planned.unit}"
                )
    else:
        stem = f"{_today()}-{_stem(c, unit)}-score-{Path(candidate).stem}"
        path = results.free_path(c.root / "regen" / "runs", stem, "")
    out = path.relative_to(c.root).as_posix()
    shown = f"./{candidate}" if candidate.startswith("-") else candidate
    argv = _command(c, "score", unit, shown, "--base", str(v["base"]), "--out", out)
    return Plan(tuple(argv), out, lambda: results.collect_score(c.root, out))


def _local_missing(c: Context) -> list[str]:
    """What ``run`` still needs: the generator of the plan and the protocol record."""
    gaps = (generator_gap(c.plan), setup_hash_gap(c.root, c.study, c.plan))
    missing = [gap for gap in gaps if gap]
    if c.spec is not None and c.protocol not in c.spec.decisions:
        missing.append(
            f"the decision record {c.protocol!r} that fixes the protocol: write it with "
            "the step new-decision, or choose another record on the setup page"
        )
    return missing


def _study_run(c: Context, v: Values) -> str:
    """The run directory of ``run`` in a study: ``<study>/canary[-r<k>]`` for a canary,
    else ``<study>/<unit>-seed<seed>-try<k>`` with the first k that is free, which is the
    next try after an aborted run. A completed run is refused, unless the form asks for the
    repetition that the protocol names: its directory is ``<unit>-seed<seed>-again-try<k>``.
    """
    base = c.root / c.study
    facts = _facts(c)
    _closed(c, facts, "A canary" if v["canary"] else "A run")
    if v["canary"]:
        if facts.canary:
            _once(c, f"{c.study}/canary", "the canary of this study is completed")
        return results.free_path(base, "canary", "").relative_to(c.root).as_posix()
    if not v["seed"]:
        raise ValueError("Seed: a run of a study names its seed")
    _run_order(c, v, facts)
    tail = studyfacts.AGAIN if v.get("again") else "-try"
    stem, k = f"{_stem(c, str(v['unit']))}-seed{v['seed']}{tail}", 1
    while (base / f"{stem}{k}").exists():
        record = base / f"{stem}{k}" / "run.toml"
        if not record.is_file():
            if not any((base / f"{stem}{k}").iterdir()):
                break  # an empty directory is no try: its name is used
            raise ValueError(
                f"{c.study}/{stem}{k} holds files but no run.toml: a command that was "
                "killed left it. It is no result of the study. Remove it in a terminal "
                f"(rm -r {shlex.quote(f'{c.study}/{stem}{k}')}); the run then takes "
                "this name."
            )
        done = read_toml(record)
        if done.get("abort_class") in status.STOP_CLASSES:
            raise ValueError(
                f"{c.study}/{stem}{k} was aborted with the class "
                f"{done['abort_class']}. This class is no reason for a second try but "
                "for a stop: the driver, the network isolation or the loaded model is "
                "not what the protocol says. Find the cause first; a run after it "
                "belongs to a decision that the protocol record names."
            )
        if done.get("status") == "completed":
            raise ValueError(
                f"{c.study}/{stem}{k} is a completed run of this unit with this seed. A "
                "completed run is not repeated, whatever its verdict: babregen report "
                "lists a second one as a deviation that the protocol must name. "
                + (
                    "This repetition is completed as well."
                    if v.get("again")
                    else "Choose another seed, or tick the repetition if the protocol "
                    "record names it."
                )
            )
        k += 1
    if c.plan is not None and c.plan.tries is not None and k > c.plan.tries:
        raise ValueError(
            f"{PLAN} allows {c.plan.tries} tries of one unit and seed, and "
            f"{c.study}/{stem}{k - 1} is the last of them"
        )
    return (base / f"{stem}{k}").relative_to(c.root).as_posix()


def _run_order(c: Context, v: Values, facts: studyfacts.StudyFacts) -> None:
    """Refuse a run of a study that is out of the order of the protocol."""
    if facts.wrong:
        raise ValueError(
            "A control is against its expectation: " + "; ".join(facts.wrong) + ". No "
            "run starts before this is understood: the judge or the machine is not what "
            "the protocol assumes."
        )
    if not facts.canary:
        raise ValueError(
            f"{c.study} holds no completed canary. The canary shows that the model "
            "server answers as the plan says, and it runs before the first run."
        )
    if c.plan is None:
        return
    missing = [x.name for x in c.plan.controls if x.name not in facts.controls]
    if missing:
        raise ValueError(
            f"{PLAN} names controls that are not scored yet: {', '.join(missing)}. "
            "The controls come before the runs."
        )
    unit = resolve_unit(c.records, str(v["unit"])).name
    if c.plan.units and unit not in c.plan.units:
        raise ValueError(f"Unit: {PLAN} names the units {', '.join(c.plan.units)}")
    if c.plan.seeds and int(v["seed"]) not in c.plan.seeds:
        seeds = ", ".join(str(x) for x in c.plan.seeds)
        raise ValueError(f"Seed: {PLAN} names the seeds {seeds}")
    if (
        v.get("again")
        and c.plan.repetitions
        and (unit, int(v["seed"])) not in c.plan.repetitions
    ):
        named = "; ".join(f"{u}, seed {s}" for u, s in c.plan.repetitions)
        raise ValueError(
            f"Repeat a completed run of this seed: {PLAN} names the repetitions "
            f"{named}, and no other completed run is repeated"
        )


def _plan_local(c: Context, v: Values) -> Plan:
    """``run`` chooses its own run directory, and the new one is found after the job; in
    a study the interface names the directory, see `_study_run`."""
    if gap := generator_gap(c.plan):
        raise ValueError(gap)
    made = c.generator
    assert made is not None  # `generator_gap` found it
    if c.study and c.plan is not None and not v["canary"]:
        v = {**v, "attempts": _planned("Attempts", v["attempts"], c.plan.attempts)}
    # The options of the generator are those of the plan, built by babregen: the model,
    # its hash, the context length, the template, the reasoning mode and, if the plan
    # names them, the time limit of a scoring call and the sampling.
    argv = _command(
        c, "run", str(v["unit"]), *made.options(),
        "--protocol", c.protocol,
        "--endpoint", c.machine.local.endpoint or DEFAULT_ENDPOINT,
    )  # fmt: skip
    for key in ("attempts", "seed"):
        argv += [f"--{key}", v[key]] if v[key] else []
    argv += ["--canary"] if v["canary"] else []
    out = _study_run(c, v) if c.study else ""
    argv += ["--out", out] if out else []
    before = results.run_dirs(c.root)
    return Plan(tuple(argv), out, lambda: results.collect_local(c.root, before, out))


def _study_missing(c: Context) -> list[str]:
    """What a step of a study still needs: the study directory."""
    if c.study:
        return []
    return ["the study directory, which is named on the setup page"]


def _plan_rescore(c: Context, v: Values) -> Plan:
    """``rescore`` scores the runs directly below the study directory again and keeps the
    rescored runs below ``<study>/rescore/``, where ``babregen report`` reads them."""
    out = f"{c.study}/rescore"
    facts = _facts(c)
    if facts.closed:
        raise ValueError(
            f"{out} holds a rescored copy of every run of this study that has a "
            "verdict, and a rescored run is never overwritten. Remove the directory in "
            "a terminal to rescore again."
        )
    if not facts.verdicts:
        raise ValueError(
            f"{c.study} holds no completed run with a final candidate, so there is "
            "nothing to score again"
        )
    argv = _from_data(c, "Reproduce", "rescore", study=c.study)
    return Plan(tuple(argv), out, lambda: results.collect_rescore(c.root, c.study, out))


def _study_reports(c: Context) -> list[str]:
    """The mutation reports of the study that hold survivors, one for each unit, in the
    order of the units: the reports that a gate of the study is made from."""
    facts = _facts(c)
    return [
        facts.reports[unit]
        for unit, alive in sorted(facts.mutated.items())
        if alive and unit in facts.reports
    ]


def _plan_prepare(kind: str) -> Callable[[Context, Values], Plan]:
    """The plan of ``gate prepare`` and of ``coding prepare``, which take the gate or the
    coding of the study, ``<study>/<kind>``, to its page. The proposer is the approved
    command of the role ``<kind>-propose`` with ``{model}`` replaced and ``{pass}`` and
    ``{dir}`` as they are: babregen fills them. The command line is fixed: no text of a
    person or a model reaches it but the name of the person from git, which starts the
    field of the name on the page. Its time limit is two calls of the proposer, one for
    each pass."""

    def plan(c: Context, v: Values) -> Plan:
        if kind == "gate":
            sources = {"reports": _study_reports(c)}
            if not sources["reports"]:
                raise ValueError(f"{c.study}/mutation holds no report with survivors")
        else:
            sources = {"runs": [rel for rel, _ in rejected_runs(c)]}
            if not sources["runs"]:
                raise ValueError(f"no run of {c.study} was rejected")
        made = c.generator
        agent, proposer = agents.command_of(
            c.root, f"{kind}-propose", {"model": made.model if made is not None else ""}
        )
        out = f"{c.study}/{kind}"
        argv = _from_data(
            c, kind.title(), "prepare", study=c.study, proposer=proposer,
            rater=commit.repository(c.root).person, **sources,
        )  # fmt: skip
        return Plan(
            tuple(argv), out,
            lambda: results.collect_prepare(
                kind, status.REVIEWS[kind].rate, out,
                f"/review/{status.review_id(kind, out)}/{kind}.html",
            ),
            timeout=2 * agent.timeout_s, results=False,
        )  # fmt: skip

    return plan


def _plan_suggest(c: Context, v: Values) -> Plan:
    """The plan of ``improve prepare`` for the study: the directory ``<study>-improve`` and
    the approved command of the role ``improve-propose``. Its time limit is two calls of
    the proposer: one for its pass, one for the checks of what it suggests."""
    made, review = c.generator, status.REVIEWS["improve"]
    agent, proposer = agents.command_of(
        c.root, agents.IMPROVE_ROLE, {"model": made.model if made is not None else ""}
    )
    out = status.place_of(c.study, "improve")
    argv = _from_data(
        c, "Improve", "prepare", study=c.study, proposer=proposer,
        rater=commit.repository(c.root).person,
    )  # fmt: skip
    return Plan(
        tuple(argv), out,
        lambda: results.collect_prepare(
            review.noun, review.rate, out,
            f"/review/{status.review_id(review.kind, out)}/{review.kind}.html",
        ),
        timeout=2 * agent.timeout_s, results=False,
    )  # fmt: skip


def _plan_apply(c: Context, v: Values) -> Plan:
    """The plan of ``improve apply`` for the suggestions of the study."""
    argv = _from_data(c, "Improve", "apply", study=c.study)
    where = status.place_of(c.study, "improve")
    return Plan(tuple(argv), where, lambda: _collect_apply(c), results=False)


def _collect_apply(c: Context) -> Callable[[int], Outcome]:
    """The collector of ``babregen improve apply``: the commits, what ``babregen check``
    finds now and which units ``babregen stale`` names, as tables. The records are loaded
    again, because the commits changed them."""
    root, where = c.root, status.place_of(c.study, "improve")

    def collect(code: int) -> Outcome:
        rows, made = improve_engine.accepted(root, where), improve_engine.applied(
            root, where
        )
        table = {
            "title": "The commits",
            "headers": ["suggestion", "commit", "subject"],
            "rows": [list(one) for one in made],
        }
        done = (
            f"{len(made)} of {html.counted(len(rows), 'accepted suggestion')} committed"
        )
        if code != 0:
            return Outcome(
                summary=done,
                message=f"{done}. What is committed stays. The end of the log says what "
                "stopped the rest. Put that right and press again on the page Study: the "
                "press goes on with the suggestions that are left. The study is finished "
                "without them, so you can also leave them.",
                tables=(table,) if made else (),
            )
        now = replace(c, spec=load_spec(root))
        checked, stale = _check(now, {"strict": False}, "run"), _stale(now, {}, "run")
        tables = [table]
        tables += [t for t in (*checked.tables, *stale.tables) if t["rows"]]
        return Outcome(
            summary=done,
            message=f"{done}, one commit for each. babregen check: {checked.summary}. "
            f"babregen stale: {stale.summary}. A stale unit was rebuilt before the "
            "suggestions, so only new runs show what they change: the next study makes "
            "them.",
            tables=tuple(tables),
        )

    return collect


def _suggest_refusal(c: Context, v: Values) -> str:
    """Why the suggestions of the study cannot be prepared: they are answered already, or
    the study has no report yet."""
    where = status.place_of(c.study, "improve")
    if (c.root / where / "rating.toml").exists():
        return f"{where} holds your answers already, and suggestions are answered once."
    if c.study and not (c.root / c.study / "REPORT.md").is_file():
        return (
            "The suggestions are made from what the finished study found, and "
            f"{c.study} has no report yet."
        )
    return ""


def _apply_refusal(c: Context, v: Values) -> str:
    """Why no suggestion can be applied: none waits for its commit."""
    if not c.study:
        return ""  # the form names what is missing
    where = status.place_of(c.study, "improve")
    done = {item for item, _, _ in improve_engine.applied(c.root, where)}
    if all(row.item in done for row in improve_engine.accepted(c.root, where)):
        return f"{where} holds no accepted suggestion that waits for its commit."
    return ""


def _plan_report(c: Context, v: Values) -> Plan:
    """``report`` reads the study directory and writes ``REPORT.md`` and ``REPORT.html``
    into it, in the place of a report that is there, and the charts as SVG and PDF into
    its directory ``figures``."""
    argv = _from_data(c, "Report", "report", study=c.study)
    return Plan(
        tuple(argv),
        f"{c.study}/REPORT.md",
        lambda: results.collect_report(c.root, c.study),
    )


def rejected_runs(c: Context) -> list[tuple[str, str]]:
    """The completed runs of the study that were rejected, for ``coding prepare``. A
    control is no run: the coding of a study, which babregen report reads, holds none.
    They are in the order of their names, with digits as numbers.
    """
    found = [
        (rel, f"{rel}: {data.get('unit')}")
        for rel, data in studyfacts.find_results(c.root).runs
        if data.get("accepted") is False
        and data.get("status") == "completed"
        and (not c.study or Path(rel).parent.as_posix() == c.study)
    ]
    return sorted(found, key=lambda run: by_number(run[0]))


def _after_machine_part(c: Context, v: Values) -> str:
    """Why a gate or a coding of a study cannot start yet: its commits would move the
    base commit of a later result of the machine part."""
    if not c.study:
        return ""
    waits, _ = studyfacts.reviews_wait(c.root, c.study, c.plan)
    if waits == "runs":
        return (
            "The gate and the coding of a study come after its machine part. They "
            "commit by themselves, and a commit before the last run gives the runs "
            "another base commit than the controls, which babregen report lists as a "
            "deviation. First end the runs and rescore them."
        )
    if waits == "commit":
        return (
            "The machine part of the study is not committed yet. Commit it first "
            '(the row "commit of the machine part" of the page Study): the gate and the '
            "coding commit by themselves, after it."
        )
    return ""


def _prepare_refusal(kind: str) -> Callable[[Context, Values], str]:
    """Why the gate or the coding of the study cannot be prepared: it is answered already,
    an earlier babregen wrote its directory, or the machine part is not ended."""

    def refusal(c: Context, v: Values) -> str:
        where, review = f"{c.study}/{kind}", status.REVIEWS[kind]
        if c.study and (c.root / where / "rating.toml").exists():
            return (
                f"The study has its {kind} already: {where} holds its rating, and a "
                f"study has one {kind}, which is answered once."
            )
        if c.study and (old := review.old(c.root / where)):
            return f"{where}: {old}"
        return _after_machine_part(c, v)

    return refusal


def _dirs(c: Context, kind: str) -> list[tuple[str, str]]:
    return [(i.path, i.path) for i in status.review_dirs(c.records) if i.kind == kind]


def _review_check(kind: str) -> Callable[[Context, Values, str], Outcome]:
    """``gate check`` and ``coding check``: what the directory holds, as far as it has come."""

    def check(c: Context, v: Values, phase: str) -> Outcome:
        done = status.REVIEWS[kind].engine.check(c.records, c.root / str(v["dir"]))
        tables = [
            {
                "title": title,
                "headers": [title.lower().removesuffix("s")],
                "rows": [[plain(line, c.root)] for line in lines],
            }
            for title, lines in (("Problems", done.problems), ("Notes", done.notes))
            if lines
        ]
        summary = f"reached {done.reached}: {len(done.problems)} problems"
        return Outcome(
            "result" if done.problems else "ok", summary, tables=tuple(tables)
        )

    return check


def _never(c: Context, v: Values, phase: str) -> Outcome:
    raise ValueError("a long step runs as a subprocess")


def hidden_fields(fields: Mapping[str, Any]) -> list[tuple[str, str]]:
    """The values of a step as the pairs of a form post, so that `read_values` reads back
    what it was given: a check box that is on is ``on`` and one that is off is absent, a list
    is one pair per item, anything else is its text."""
    pairs: list[tuple[str, str]] = []
    for name, value in fields.items():
        if value is True:
            pairs.append((name, "on"))
        elif isinstance(value, list):
            pairs += [(name, str(item)) for item in value]
        elif value is not False:
            pairs.append((name, str(value)))
    return pairs


def preview(step: Step, plan: Plan, values: Values) -> Outcome:
    """What a long step would run, before the click: the command line and where it writes."""
    out = f" It writes {plan.out}." if plan.out else " It writes a new run directory."
    message = (
        "Nothing has run yet. Start runs exactly this command line, without a shell, in "
        f"its own process group, and Cancel stops it.{out}"
    )
    fields = {
        "action": f"/step/{step.name}",
        "button": "Start",
        "fields": {**values, "phase": "start", "argv_sha256": plan.digest},
    }
    return Outcome(
        "ok", "preview: " + step.title, message=message,
        texts=({"title": "Command line", "text": shlex.join(plan.argv)},), form=fields,
    )  # fmt: skip


# --- the writers: first a preview, then the write ------------------------------------------


def _lines(value: object) -> list[str]:
    return [line.strip() for line in str(value).splitlines() if line.strip()]


def _day(text: object) -> date | None:
    return date.fromisoformat(str(text)) if text else None


def _writer(step: str, button: str):

    def build(make):
        def run(c: Context, v: Values, phase: str) -> Outcome:
            path, text, then, found, *more = make(c.records, v, phase != "write")
            rel = path.resolve().relative_to(c.root.resolve()).as_posix()
            also = tuple(more[0]) if more else ()
            if phase != "write":
                form = {
                    "action": f"/step/{step}",
                    "fields": {**v, "phase": "write"},
                    "button": button,
                }
                message = (
                    f"This is what would be written to {rel}. Nothing is written yet."
                    + "".join(f" The write also changes {name}." for name in also)
                )
                return Outcome(
                    "ok",
                    f"preview: {rel}",
                    message=message,
                    texts=({"title": rel, "text": text},),
                    form=form,
                )
            tables = (_findings(list(found)),) if found else ()
            return Outcome(
                "ok",
                f"wrote {rel}",
                message=f"next: {then}",
                tables=tables,
                files=(rel, *also),
            )

        return run

    return build


@_writer("unit", "Write the record")
def _new_unit(spec: RegenSpec, v: Values, dry: bool):
    if dry:
        path, text = scaffold_unit(spec, str(v["module"]), str(v["pace"]))
        return path, text, "", ()
    done = write_unit(spec, str(v["module"]), str(v["pace"]))
    return done.path, done.text, done.next, done.findings


@_writer("add-intent", "Append the item")
def _add_intent(spec: RegenSpec, v: Values, dry: bool):
    accepted = str(v["suggestion"]) or None

    def prose(name: str) -> str | None:
        # with a suggestion, an empty field takes the suggested text
        return str(v[name]) or None if accepted else str(v[name])

    done = add_intent(
        spec, str(v["unit"]), scope=prose("scope"), invariant=prose("invariant"),
        reason=prose("reason"), item_id=str(v["id"]) or None,
        evaluations=_lines(v["evaluations"]), decisions=list(v["decisions"]),
        suggestion=accepted, dry_run=dry,
    )  # fmt: skip
    also = (f"regen/suggestions/{accepted}.toml",) if accepted else ()
    return done.path, done.text, done.next, done.findings, also


def _suggest(c: Context, v: Values, phase: str) -> Outcome:
    """Ask the model of the plan for intent items of a unit; babregen writes each as a
    suggestion record. The first request shows what would be sent and sends nothing."""
    unit = resolve_unit(c.records, str(v["unit"]))
    count = int(str(v["count"]))
    model = c.generator.model if c.generator else ""
    if not model:
        raise ValueError(
            "the plan names no model: the table [plan.generator] of regen/ui.toml names "
            "the model that suggests"
        )
    source = (c.root / unit.path).read_text(encoding="utf-8")
    have = [item.invariant for item in unit.intent]
    if phase != "write":
        return Outcome(
            "ok",
            f"preview: suggestions for {unit.name}",
            message=f"This is what the model {model} on this machine would be sent. "
            "Nothing is sent and nothing is written yet.",
            texts=(
                {"title": "What the model is told first", "text": SYSTEM_PROMPT},
                {
                    "title": "Request",
                    "text": request_text(unit.name, source, have, count),
                },
            ),
            form={
                "action": "/step/suggest",
                "fields": {**v, "phase": "write"},
                "button": "Ask the model",
            },
        )
    client = LmStudioClient(c.machine.local.endpoint or DEFAULT_ENDPOINT)
    got = suggest_intent(client, model, unit.name, source, have, count)
    files, texts = [], []
    for draft in got.drafts:
        done = add_suggestion(
            load_spec(c.root), unit.name, origin=got.origin, scope=draft.scope,
            invariant=draft.invariant, reason=draft.reason,
        )  # fmt: skip
        rel = done.path.resolve().relative_to(c.root.resolve()).as_posix()
        files.append(rel)
        texts.append({"title": rel, "text": done.text})
    left = f" {got.dropped} elements of the reply were left out." if got.dropped else ""
    return Outcome(
        "ok",
        f"wrote {len(files)} suggestion records for {unit.name}",
        message="next: read each suggestion. Accept one in the step Add an intent item, "
        "where you can change its words, or reject it in the record (append "
        'status = "rejected").' + left,
        texts=tuple(texts),
        files=tuple(files),
    )


@_writer("add-consumer", "Append the consumer")
def _add_consumer(spec: RegenSpec, v: Values, dry: bool):
    done = add_consumer(
        spec, str(v["unit"]), str(v["ref"]), kind=str(v["kind"]) or None,
        note=str(v["note"]), dry_run=dry,
    )  # fmt: skip
    return done.path, done.text, done.next, done.findings


@_writer("add-evidence", "Write the record")
def _add_evidence(spec: RegenSpec, v: Values, dry: bool):
    done = add_evidence(
        spec, str(v["unit"]), str(v["intent"]).strip(), origin=str(v["origin"]),
        statement=str(v["statement"]), observed_on=_day(v["date"]),
        review_after=_day(v["review_after"]), dry_run=dry,
    )  # fmt: skip
    return done.path, done.text, done.next, done.findings


@_writer("add-decision", "Write the record")
def _new_decision(spec: RegenSpec, v: Values, dry: bool):
    options, reasons = _lines(v["alt_option"]), _lines(v["alt_reason"])
    if len(options) != len(reasons):
        raise ValueError(
            f"{len(options)} rejected options but {len(reasons)} reasons: one reason on each line"
        )
    done = new_decision(
        spec, str(v["id"]), title=str(v["title"]), driver=str(v["driver"]),
        decision=str(v["decision"]), approved_by=str(v["approved_by"]),
        decided_on=_day(v["date"]), status=str(v["status"]), review_after=_day(v["review_after"]),
        evidence=_lines(v["evidence"]), assumes=_lines(v["assumes"]),
        alternatives=list(zip(options, reasons, strict=True)), cite=bool(v["cite"]),
        dry_run=dry,
    )  # fmt: skip
    cited = ("regen/architecture.toml",) if v["cite"] else ()
    return done.path, done.text, done.next, done.findings, cited


# --- the table -----------------------------------------------------------------------------


def _fields(*specs: str) -> tuple[Field, ...]:
    out = []
    for spec in specs:
        name, label, *rest = spec.split("|")
        rest += [""] * (4 - len(rest))
        out.append(
            Field(name, label, rest[0] or "text", rest[1], rest[2] != "*", rest[3])
        )
    return tuple(out)


_UNIT = "unit|Unit|select|units"
# fmt: off
STEPS: dict[str, Step] = {
    s.name: s
    for s in (
        Step("check", "Check", _fields("strict|Fail on warnings as well|check||*"), _check),
        Step("deletion-test", "Deletion test", _fields(_UNIT), _deletion),
        Step("context", "Context", _fields(_UNIT, "save|Save it below regen/runs/context/|check||*"), _context),
        Step("compact", "Compaction", (), _compact),
        *(Step(f"{kind}-prepare", f"Prepare the {kind}", (), _never, plan=_plan_prepare(kind), blockers=_study_missing, refuses=_prepare_refusal(kind)) for kind in ("gate", "coding")),
        Step("improve-prepare", "Prepare the suggestions", (), _never, plan=_plan_suggest, blockers=_study_missing, refuses=_suggest_refusal),
        Step("improve-apply", "Apply and commit the accepted suggestions", (), _never, plan=_plan_apply, blockers=_study_missing, refuses=_apply_refusal),
        *(Step(f"{kind}-check", f"Check a {review.noun}", _fields(f"dir|{kind.title()} directory|select|{kind}_dirs"), _review_check(kind)) for kind, review in status.REVIEWS.items()),
        Step("measures", "Measures", (), _measures),
        Step("why", "Nodes of a bundle", _fields(_UNIT), _why),
        Step("stale", "Stale units", (), _stale),
        Step("trace", "Timeline of a run", _fields("run|Run|select|event_runs||A run directory below regen/runs that holds events.jsonl."), _trace),
        Step("schema", "Schema", _fields("kind|Kind|select|schemas", "write|Write it to regen/schemas/ (never overwrites)|check||*"), _schema, needs_spec=False),
        Step("help", "Explain", _fields("id|Check|select|checks"), _explain, needs_spec=False),
        Step("example", "Example", _fields("kind|Kind|select|examples"), _example, needs_spec=False),
        Step("mutate", "Mutation analysis", _fields(_UNIT, "max|Maximum number of mutants|int|1:1000|*|Empty: every mutant.", "timeout|Seconds per evaluation run|int|1:3600|*|Empty: the default of mutate. A slower mutant counts as killed."), _never, plan=_plan_mutate),
        Step("score", "Score a candidate", _fields(_UNIT, "candidate|Candidate|select|candidates||A Python file that is judged in place of the module of the unit: a tracked file, or in a study a file of its controls.", "base|Base revision|select|bases||The commit whose records and evaluations judge the candidate. A study uses HEAD."), _never, plan=_plan_score),
        Step("run", "Regenerate with a local model", _fields(_UNIT, "attempts|Attempts|int|1:10|*|The first try and its repairs. Empty: the default of local.", "seed|Seed|int|0:1000000|*|The seed of the first session. A run of a study needs one.", "canary|Run the canary only|check||*| It judges no module and takes seconds. Run it once before the runs.", "again|Repeat a completed run of this seed|check||*| Only if the protocol record names the repetition. In a study the directory is <unit>-seed<seed>-again-try<k>."), _never, plan=_plan_local, blockers=_local_missing),
        Step("rescore", "Score the runs of the study again", (), _never, plan=_plan_rescore, blockers=_study_missing),
        Step("report", "Write the report of the study", (), _never, plan=_plan_report, blockers=_study_missing),
        Step("unit", "New unit", _fields("module|Module|select|unrecorded", "pace|Pace|select|paces"), _new_unit, writes=True),
        Step("suggest", "Suggest intent items", _fields(_UNIT, f"count|How many suggestions|int|1:{MAX_COUNT}"), _suggest, writes=True),
        Step("add-intent", "Add an intent item", _fields(_UNIT, "suggestion|Suggestion to accept|select|open_suggestions|*|A suggestion record of this unit. Its text fills every field below that you leave empty, and the record is marked as accepted.", "scope|Scope|text||*", "invariant|Invariant|area||*", "reason|Reason|area||*", "id|Id|text||*", "evaluations|Evaluations (one test name per line)|area||*", "decisions|Decisions|pick|decisions|*"), _add_intent, writes=True),
        Step("add-consumer", "Add a consumer", _fields(_UNIT, "ref|Reference (a repository path, or text for external)", "kind|Kind|select|kinds|*", "note|Note|text||*"), _add_consumer, writes=True),
        Step("add-evidence", "Add an observation", _fields(_UNIT, "intent|Intent item (its id, for example C-1)", "origin|Where the observation comes from|area", "statement|What was observed|area", "date|Date (YYYY-MM-DD, empty: today)|text||*", "review_after|Review after (YYYY-MM-DD)|text||*"), _add_evidence, writes=True),
        Step("add-decision", "New decision", _fields("id|Id (the file name without .toml)", "title|Title", "driver|Driver|area", "decision|Decision|area", "approved_by|Approved by", "date|Date (YYYY-MM-DD, empty: today)|text||*", "status|Status|select|statuses", "review_after|Review after (YYYY-MM-DD)|text||*", "evidence|Evidence (one reference per line)|area||*", "assumes|Assumes (one per line)|area||*", "alt_option|Rejected options (one per line)|area||*", "alt_reason|Reasons (one per line, same order)|area||*", "cite|Cite the record in the list decisions of regen/architecture.toml|check||*| For a record of the whole package, such as the protocol of a study. A record of one unit is cited from an intent item."), _new_decision, writes=True),
    )
}
"""The steps of the interface by name."""
