# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The route table and the pages.

`ROUTES` is the one list of what the server answers: a method, a pattern for the whole
path and a function. No address is mapped to the disk; a path that matches no pattern is
unknown, however it is written. The server (`babregen_slm.ui.server`) checks the host, the
session, the origin and the token before it asks `resolve`; a function here gets a
`Request` and returns a `Response`, and a POST that changes something runs through
`JobStore.run` and answers with a redirect to the page of its job. A new page is one entry of
`ROUTES` (the pages of the two human steps are the entries of `babregen_slm.ui.review_pages`), built
with `babregen_slm.ui.html` and, if it changes anything, a job made by `babregen_slm.ui.web.start`.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
import tomllib
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode

from babregen import studyfacts, studyplan
from babregen._tools import ConfigurationError
from babregen.mutation import generate_mutants
from babregen.spec import SpecError, resolve_unit

from babregen_slm.lmstudio import file_sha256
from babregen_slm.lmstudio import model_files as _model_files
from babregen_slm.preflight import generator_gap, ready
from babregen_slm.ui import (
    chain,
    changes,
    coach_pages,
    commit,
    config,
    detected,
    freeze,
    freeze_pages,
    guide,
    html,
    improve,
    improve_engine,
    parts,
    pi_pages,
    progress,
    review_pages,
    reviews,
    state,
    status,
    steps,
)
from babregen_slm.ui.jobs import JOB_ID, Busy, Job, Outcome, Runner
from babregen_slm.ui.project import below_project, load, plain
from babregen_slm.ui.web import (
    IGNORED_NOTE,
    App,
    Handler,
    Request,
    Response,
    Route,
    busy,
    file_states,
    problem,
    redirect,
    render,
    shown_states,
    start,
    state_badge,
    unreadable,
)

__all__ = [
    "NOT_ENDED",
    "NO_STUDY",
    "ROUTES",
    "STOPPED",
    "lead_html",
    "resolve",
    "setup_test_command",
    "unit_rows",
]


# --- setup page -------------------------------------------------------------------

DEFAULT_STUDY = freeze.STUDY
"""The study directory that the form of the setup page offers if ``regen/ui.toml`` names
none."""

HASH_JOB = "model-sha256.txt"
"""A running job of the setup whose title names this file computes the hash of a model."""

CHOOSES = (
    "These two are the only values a person chooses on this page. Every other value is "
    "found by the interface and shown in the table above."
)


def _found_table(rows: tuple[detected.Finding, ...]) -> html.Html:
    """The table "What the interface found": four columns, one row for each value."""
    cells: list[list[object]] = []
    for row in rows:
        value = "<br>".join(html.esc(line) for line in row.value.split("\n"))
        if row.detail:
            value += (
                f"<details><summary>{html.esc(row.detail_title)}</summary>"
                f'<pre class="log">{html.esc(row.detail)}</pre></details>'
            )
        kind = {
            "ok": "ok",
            "missing": "interrupted",
            "differs": "result",
            detected.BY_THE_FREEZE: "running",
        }[row.state]
        state = str(html.badge(row.state, kind))
        if row.why:
            state += f" {html.esc(row.why)}"
        if row.link:
            state += f" {html.link(row.link[1], row.link[0])}"
        cells.append([row.name, html.Html(value), row.source, html.Html(state)])
    return html.table(["what", "value", "comes from", "state"], cells)


def _study_form(request: Request, spec, ui: studyplan.UiConfig) -> html.Html:
    """The form of the two keys of ``regen/ui.toml`` that belong to a study: the protocol
    record and the study directory. The study directory is prefilled with
    `DEFAULT_STUDY` if the file names none."""
    known = sorted(spec.decisions)
    options = [(name, name) for name in known]
    if ui.protocol not in known:
        options.insert(0, (ui.protocol, f"{ui.protocol} (no such decision record yet)"))
    if ui.study and (request.app.project.root / ui.study_dir).is_dir():
        state = f"{ui.study_dir} exists."
    elif ui.study:
        state = (
            f"{ui.study_dir} does not exist yet. The first step of the study makes it."
        )
    else:
        state = "No study directory is named."
    fields = (
        '<label class="text">Protocol record'
        f"{html.select('protocol', options, ui.protocol)}"
        '<span class="note">The decision record that fixes the generator, its options, '
        "the seeds and the rule for aborted runs. The step local names it in every run. "
        f"Write one with {html.link('/step/add-decision', 'add-decision')}.</span></label>"
        '<label class="text">Study directory'
        f'<input type="text" name="study" value="{html.esc(ui.study or DEFAULT_STUDY)}" '
        f'placeholder="{DEFAULT_STUDY}">'
        '<span class="note">A name below regen/runs/, such as study. With it the steps '
        "score, mutate, local and rescore and the preparation of the gate and of the "
        "coding write into this directory, in the places that babregen report reads. "
        "Empty: no study. The steps score, mutate and local "
        "then choose a dated name below regen/runs/, and rescore, the gate, the coding "
        f"and the report are not offered: they need a study. {html.esc(state)}</span></label>"
    )
    return html.form("/project", request.token, fields, "Save")


def _tools_html() -> str:
    """The steps that belong to no unit, as links."""
    tools = " &middot; ".join(
        html.link(f"/step/{name}", steps.STEPS[name].title, new_tab=True)
        for name in (
            "check",
            "compact",
            "measures",
            "stale",
            "why",
            "trace",
            "add-decision",
            "add-evidence",
            "suggest",
            "schema",
            "help",
            "example",
        )
    )
    return f"<h2>Steps without a unit</h2><p>{tools}</p>"


def _modules_html(app: App, spec, ui: studyplan.UiConfig) -> str:
    """What lies below the form: the files that cannot be read, the review directories,
    and the table of the modules in a closed ``details``."""
    found = studyfacts.find_results(app.project.root, ui.study_dir)
    reviews = status.review_dirs(spec, found)
    heads = ["unit", *status.COLUMNS]
    rows = [
        r
        for row in status.project_rows(spec, reviews, found, ui.study_dir)
        for r in unit_rows(app.project.root, row, bool(ui.study))
    ]
    blocks = [_tools_html()]
    if found.unreadable:
        blocks.append(
            "<h2>Files that cannot be read</h2>"
            '<p class="note">These files below regen/runs/ are left out of the tables.</p>'
            + html.table(["file", "reason"], [list(f) for f in found.unreadable])
        )
    blocks.append("<h2>Review directories</h2>")
    blocks.append(
        str(_review_rows(reviews))
        if reviews
        else "<p>There is none below regen/runs/.</p>"
    )
    blocks.append(
        "<details><summary>The modules of the project</summary>"
        + html.table(heads, rows)
        + "</details>"
    )
    return "".join(blocks)


def setup_page(request: Request) -> Response:
    """``GET /``: what the interface found, the one next action of the study, the two
    values that a person chooses, and the modules of the project.

    The page reads and writes nothing. A value that cannot be read is a row with the state
    ``missing``; the model server that is down is such a row too. The hash of a model file
    is never computed here.
    """
    app = request.app
    root = app.project.root
    loaded = load(root)
    ui, problem = detected.read_ui(root)
    running = app.store.current()
    computing = (
        running
        if running is not None and running.kind == "setup" and HASH_JOB in running.title
        else None
    )
    offered = freeze_pages.offer(app)
    rows = detected.findings(app, loaded, model_files(), computing, offered)
    note = (
        '<p class="note">The interface read these values from the project, from git and '
        "from the model server, and changed nothing. Confirm them. The last column says "
        "where a value that is not ok is put right.</p>"
    )
    blocks = [
        note,
        freeze_pages.approval_notice(root),
        "<h2>What the interface found</h2>",
        str(_found_table(rows)),
    ]
    spec = loaded.spec
    if spec is None:
        blocks.append(unreadable(request, loaded))
        return render(request, "Setup", "".join(blocks))
    if problem:
        blocks.append(
            f'<p class="error">{html.esc(problem)}</p>'
            "<p>Correct the file in VS Code and reload this page.</p>"
        )
        return render(request, "Setup", "".join(blocks))
    form = str(_study_form(request, spec, ui))
    freezing, is_lead = freeze_pages.block(request, offered, model_files())
    freezing = freeze_pages.last_press(app) + freezing
    # until the freeze is done, the freeze below writes the record and the study directory:
    # a second place that chooses them would name another record
    chooser = (
        ""
        if offered.pending or _frozen_at(root, ui)
        else f'<h2>The protocol and the study directory</h2><p class="note">{CHOOSES}</p>'
        + form
    )
    if is_lead:
        blocks.append(freezing)
        blocks.append(chooser)
    elif ui.study:
        st = state.of_request(request)
        if st is not None:
            blocks.append(lead_html(request, st))
        blocks.append(freezing)
        blocks.append(chooser)
    elif chooser:
        blocks.append(
            '<div class="lead"><h2>Next: choose the protocol record and the study '
            f'directory</h2><p class="note">{CHOOSES}</p>'
            "<p>A study is the controls, the mutation analysis, the canary, the runs and "
            "their reproduction under one protocol record. Both values are kept in "
            "regen/ui.toml, which is committed.</p>" + form + "</div>"
        )
        blocks.append(freezing)
    else:
        blocks.append(freezing)
    blocks.append(_modules_html(app, spec, ui))
    return render(request, "Setup", "".join(blocks))


def _frozen_at(root: Path, ui: studyplan.UiConfig) -> tuple[str, ...]:
    """The tags that fix the protocol record of `ui`: the study is frozen if there are any.
    The freeze commits and tags regen/ui.toml with the record."""
    return freeze.record_tags(root, ui.protocol)[0] if ui.protocol else ()


def post_freeze_hash(request: Request) -> Response:
    """``POST /freeze/hash``: hash the chosen model file for the freeze."""
    return freeze_pages.hash_press(request, model_files(), file_sha256)


def post_project(request: Request) -> Response:
    """``POST /project``: a job that writes the protocol and the study directory to
    ``regen/ui.toml``."""
    app = request.app
    root = app.project.root
    loaded = load(root)
    if loaded.spec is None:
        return problem(request, 400, "Study", loaded.problem)
    current = studyplan.load_ui(root)
    if tags := _frozen_at(root, current):
        return problem(
            request, 409, "Study",
            f"The study is frozen at the tag {', '.join(tags)}: the protocol record and "
            "the study directory are part of it. A change is a deviation; write it down.",
        )  # fmt: skip
    protocol, study = request.one("protocol").strip(), request.one("study").strip()
    if protocol not in loaded.spec.decisions and protocol != current.protocol:
        return problem(request, 400, "Study", "Protocol record: choose from the list.")
    try:
        wanted = replace(current, protocol=protocol, study=study)
    except ValueError as exc:
        return problem(request, 400, "Study", f"Study directory: {exc}")

    def work() -> Outcome:
        same = studyplan.ui_unchanged(root, wanted)
        path = studyplan.write_ui(root, wanted)
        relative = path.relative_to(root).as_posix()
        said = f"the study directory is {wanted.study_dir}" if study else "no study"
        return Outcome(
            "ok",
            f"protocol {protocol}, {said}",
            message=(UNCHANGED if same else WRITTEN).format(file=relative),
            files=(relative,),
            next=({"text": "Back to the setup page", "href": "/"},),
        )

    inputs = {"protocol": protocol, **({"study": study} if study else {})}
    return start(
        request,
        "project",
        "Set the protocol and the study directory",
        inputs,
        work,
        True,
    )


WRITTEN = "{file} was written."
UNCHANGED = "{file} says this already. It was not written, so the file stays as it is."
"""What a job of the setup page says of ``regen/ui.toml``. A save that changes nothing
does not write the file, which may be written by hand and is frozen with a study."""


# --- the modules of the project ---------------------------------------------------


def _step_address(step: str, unit: str) -> str:
    """The address of a step page with the unit of the row chosen in its form."""
    key = "module" if step == "unit" else "unit"
    return f"/step/{step}" + ("" if step == "check" else f"?{key}={quote(unit)}")


def _cell(unit: str, cell: status.Cell) -> html.Html:
    if not cell.step:
        return html.badge(cell.text, cell.kind)
    return html.link(
        _step_address(cell.step, unit), cell.text, new_tab=True, kind=cell.kind
    )


def unit_rows(
    root: Path, row: status.UnitRow, study: bool = False
) -> list[list[object]]:
    first = (
        html.editor_link(root / row.record, text=row.module)
        if row.record
        else row.module
    )
    cells: list[object] = [first, *(_cell(row.module, c) for c in row.cells)]
    out: list[list[object]] = [cells]
    # with a study its table orders these steps: a line here would propose another order
    ordered = study and set(row.go) & set(STUDY_STEPS)
    if row.next and not ordered:
        why = html.esc(row.blocked)
        if row.where[0]:
            why = f"{why} {html.editor_link(root / row.where[0], row.where[1], 'open')}"
        go = "".join(
            f" {html.link(_step_address(name, row.module), name, new_tab=True, kind='')}"
            for name in row.go
        )
        if row.review:
            opens = f"open the {row.review.split('-')[0]}"
            go += f" {html.link(f'/review/{row.review}/', opens, new_tab=True)}"
        text = f"next: {html.esc(row.next)}{go}" + (
            f"<br>{row.label}: {why}" if row.blocked else ""
        )
        if row.review:
            # the page of the directory has the button or the link
            text += (
                f"<br>This step is taken on the page of the {row.review.split('-')[0]}."
            )
        out.append([html.Html(""), html.Wide(text)])
    elif row.blocked:
        # the table of the study orders the step, and the reason is still said
        out.append([html.Html(""), html.Wide(f"{row.label}: {html.esc(row.blocked)}")])
    return out


def _review_rows(reviews: tuple[status.ReviewDir, ...]) -> html.Html:
    rows: list[list[object]] = []
    for r in reviews:
        text = html.esc(r.next) + (
            f"<br>{r.label}: {html.esc(r.blocked)}" if r.blocked else ""
        )
        facts = ", ".join(r.facts)
        opened = html.link(f"/review/{r.id}/", r.path, new_tab=True)
        rows.append([opened, r.kind, html.badge(r.stage), html.Html(text), facts])
    return html.table(["directory", "kind", "stage", "next", "facts"], rows)


def _long_plan(app: App, spec, ui: studyplan.UiConfig, href: str):
    """What the long step that `href` (``/step/<name>?<values>``) names would run now: the
    step, its context, its values and its plan, with the same refusals as its form; or the
    reason, as text, that it cannot run."""
    name, _, query = href.removeprefix("/step/").partition("?")
    step = steps.STEPS.get(name)
    if step is None or step.plan is None:
        return "This is no long step."
    try:
        machine = config.load_machine(app.project.state_dir)
        context = steps.Context(
            app.project.root, spec, machine, ui.protocol, ui.study_dir, ui.plan,
        )  # fmt: skip
        chosen = {**steps.plan_defaults(step, context), **dict(parse_qsl(query))}
        values = steps.read_values(step, context, {k: [v] for k, v in chosen.items()})
        if step.blockers and (missing := step.blockers(context)):
            return "Missing: " + "; ".join(missing)
        if step.refuses and (reason := step.refuses(context, values)):
            return reason
        return step, context, values, step.plan(context, values)
    except (ConfigurationError, SpecError, ValueError) as exc:
        return str(exc)


def _start_form(request: Request, action: guide.Action, spec, ui) -> str:
    """The form that starts the long step of `action` with one press: the command line as
    the step plans it now, and a button that sends its digest. Empty if the action is no
    long step or cannot be planned: the page then links the form of the step, which says
    why."""
    if not action.href.startswith("/step/"):
        return ""
    got = _long_plan(request.app, spec, ui, action.href)
    if isinstance(got, str):
        return ""
    step, _context, values, plan = got
    hidden = "".join(
        f'<input type="hidden" name="{html.esc(k)}" value="{html.esc(x)}">'
        for k, x in steps.hidden_fields(
            {**values, "phase": "start", "argv_sha256": plan.digest}
        )
    )
    said = action.label if action.lead in ("Stop", "Done") else action.title
    label = said[:1].upper() + said[1:]
    return (
        "<details open><summary>The command line that the button starts</summary>"
        f'<pre class="log">{html.esc(shlex.join(plan.argv))}</pre></details>'
        + str(html.form(f"/step/{step.name}", request.token, hidden, label))
        + f'<p class="note">{html.link(action.href, "Open the form of the step")} '
        "shows the same values.</p>"
    )


# --- the parts of a study --------------------------------------------------------------

LONG_STEPS = (
    "score", "mutate", "run", "rescore", "report", "gate-prepare", "coding-prepare",
    "improve-prepare", "improve-apply",
)  # fmt: skip
"""The steps of the guide that run as one long job."""

MACHINE_FILE = re.compile(r"-try[0-9]+$|^canary(-r[0-9]+)?$")
"""The run directories and canaries below the study directory."""

MACHINE_PLACES = ("setup", "controls", "mutation", "rescore")
"""The directories below the study directory that the steps of the machine part fill."""

NOT_ANNOUNCED = (
    "{name} stopped before the commit: {n} of the files are not results of the "
    "machine part ({listed}), and the page of the commit lists every file."
)


CHANGE_KINDS = {
    "apply": "change-apply",
    "stale": "change-stale",
    "runs": "change-run",
    "home": "change-home",
    "commit": "change-commit",
    "push": "push",
    "report": "long",
    "report-commit": "report-commit",
    "report-push": "push",
}
"""What the chain does at each step of the part Change. A change that waits for the person,
and a stop, have no step: the page shows their action."""


IMPROVE_KINDS = {"prepare": "long", "apply": "long", "push": "push"}
"""What the chain does at each step of the part Improve."""

IMPROVE_PRESS = {
    "prepare": "Prepare the suggestions",
    "apply": "Apply and commit the accepted suggestions",
    "push": "Push the commits",
}
"""The label of the press at each step of the part Improve."""


def _kind(st: state.StudyState) -> str:
    """What the chain does at the state `st`: the key of the executor, ``""`` if the next
    action is the person's."""
    if st.part < 0 or st.closed:
        return ""
    if st.part == parts.IMPROVE:
        return IMPROVE_KINDS.get(st.step, "")
    if st.part == parts.CHANGE:
        return CHANGE_KINDS.get(st.step, "")
    last = parts.REPORT
    if st.pushing or (st.part == last and st.step == "push"):
        return "push"
    if st.part == last and st.step == "commit":
        return "report-commit"
    action = st.action
    if action.lead == "Stop" or action.who != "browser":
        return ""
    if action.href in (guide.SETUP_HREF, guide.CANDIDATES_HREF, "/study/home"):
        return action.href.rsplit("/", 1)[1]
    if action.href == "/study/commit":
        return "commit"
    if action.href.partition("?")[0].removeprefix("/step/") in LONG_STEPS:
        return "long"
    return ""


def _in_chain(st: state.StudyState, key: str) -> dict[str, int | str]:
    """The inputs that tell a job that it is a step of a part, and of which change of the
    part Change."""
    found: dict[str, int | str] = {"part": st.part + 1, "step": key}
    if st.part == parts.CHANGE and st.change is not None and st.change.name:
        found["change"] = st.change.name
    return found


def _place(index: int, key: str, change: str = "") -> str:
    """Where the step `key` stands in the part `index`, to follow "Part 2 of 8": ``, step 3
    of 4``, and nothing for a part of one step or a key that the part does not have.

    The part Change takes its first steps once for each change and its last steps once,
    for the report. A count over all its steps would stand still from change to change, so
    the place names the change, `change` as ``2 of 3``, and counts inside it.
    """
    keys = parts.PARTS[index].keys
    if key not in keys or len(keys) < 2:
        return ""
    at = keys.index(key)
    if index != parts.CHANGE:
        return f", step {at + 1} of {len(keys)}"
    cut = keys.index("report")
    if at >= cut:
        return (
            f", the report after the changes, step {at - cut + 1} of {len(keys) - cut}"
        )
    return (f", change {change}" if change else "") + f", step {at + 1} of {cut}"


def _wait_for(app: App, job: Job) -> Job:
    """The job when it has ended and the project is free."""
    while app.store.runner.running() is not None:
        time.sleep(0.05)
    return app.store.get(job.id) or job


def _long_step(app: App, st: state.StudyState) -> chain.Step | chain.Halt:
    name = parts.PARTS[st.part].name
    got = _long_plan(app, st.spec, st.ui, st.action.href)
    if isinstance(got, str):
        return chain.Halt(f"{name} could not start {st.action.title}: {got}", True)
    step, context, values, plan = got
    if step.name == "run" and (against := server_ready(context)):
        return chain.Halt(f"{NOT_STARTED} {' '.join(against)}", True)
    title = job_title(step, context, values)
    inputs = {k: v for k, v in values.items() if v not in ("", False)}
    if plan.out:
        inputs["out"] = plan.out

    def run() -> Job:
        job = app.store.runner.start(
            step.name, title, {**inputs, "phase": "start", **_in_chain(st, st.step)},
            list(plan.argv), context.root, plan.collect(),
            timeout=plan.timeout, results=plan.results,
        )  # fmt: skip
        return _wait_for(app, job)

    return chain.Step(st.step, title, run, ("ok", "result"))


def _inprocess(
    app: App,
    st: state.StudyState,
    key: str,
    kind: str,
    title: str,
    inputs,
    work,
    pass_job: bool = False,
    argv: tuple[str, ...] | list[str] = (),
) -> chain.Step:
    """A step that runs in the thread of the chain, as a job of its own. With `pass_job`
    the work gets the record of the job, to find the directory of the job. `argv` is the
    command that the work runs, if it runs one."""

    def run() -> Job:
        return app.store.run(
            kind, title, {**inputs, **_in_chain(st, key)}, work, writes=True,
            pass_job=pass_job, argv=argv,
        )  # fmt: skip

    return chain.Step(key, title, run)


def _setup_step(app: App, st: state.StudyState) -> chain.Step | chain.Halt:
    root, ui = app.project.root, st.ui
    missing = guide.missing_setup(root, ui.study_dir, ui.plan)
    name = "pytest.log" if "pytest.log" in missing else missing[0]
    if name not in studyplan.SETUP_FILES:
        return chain.Halt(
            f"Prepare stopped: no button writes {name}, because only the protocol says "
            "what such a file holds."
        )
    chosen = None
    if name == "model-sha256.txt":
        files = model_files()
        if len(files) != 1:
            return chain.Halt(
                "Prepare stopped: the model file to hash is yours to choose, because "
                f"{len(files)} model files are listed on this machine, and the page of "
                "the setup files takes the choice.",
                False,
                "setup",
            )
        chosen = files[0]
    inputs, work, command = _setup_work(
        root, app.store.directory, app.store.runner, ui, name, chosen
    )
    return _inprocess(
        app, st, "model" if chosen else "pytest", "setup", f"write {name}", inputs, work,
        pass_job=True, argv=command,
    )  # fmt: skip


def _candidates_step(app: App, st: state.StudyState) -> chain.Step:
    def work() -> Outcome:
        spec, study, made = _made_candidates(app)
        written = guide.write_candidates(app.project.root, spec, study, made)
        return Outcome("ok", f"{len(written)} candidates written", files=tuple(written))

    return _inprocess(
        app, st, "candidates", "candidates", "Write the candidates", {}, work
    )


def _home_step(app: App, st: state.StudyState) -> chain.Step | chain.Halt:
    study = st.ui.study_dir
    free, bound = guide.home_leaks(app.project.root, study)
    if bound or not free:
        return chain.Halt(
            "Reproduce stopped: a file that a hash binds holds your home directory."
        )
    inputs, work = _home_work(app, study, free)
    return _inprocess(
        app, st, "home", "home", "replace the home directory in the logs", inputs, work
    )


def _unexpected(study: str, files: list[str]) -> list[str]:
    """The files of the machine part that no step of a part writes: a file beside the
    setup, the controls, the mutation reports, the rescored copies and the run
    directories."""
    odd = []
    for name in files:
        top = Path(name).relative_to(study).parts[0]
        if top not in MACHINE_PLACES and not MACHINE_FILE.search(top):
            odd.append(name)
    return odd


def _commit_step(app: App, st: state.StudyState) -> chain.Step | chain.Halt:
    study, files = _study_plan(app)
    odd = _unexpected(study, files)
    if odd:
        said = NOT_ANNOUNCED.format(
            name="Reproduce", n=len(odd), listed=", ".join(odd[:5])
        )
        return chain.Halt(said, True, "commit")
    root = app.project.root
    digest = commit.plan_files(root, files, STUDY_MESSAGE).digest
    inputs = {"study": study, "files": str(len(files))}

    def run() -> Job:
        checked = app.store.run(
            "check", "Check the records strictly", _in_chain(st, "check"),
            lambda: steps.STEPS["check"].run(
                steps.Context(root, st.spec, config.MachineConfig(), st.ui.protocol),
                {"strict": True}, "run",
            ),
        )  # fmt: skip
        if checked.exit_class != "ok":
            return checked
        return app.store.run(
            "commit", "Commit the machine part of the study",
            {**inputs, **_in_chain(st, "commit")},
            lambda: commit.run_files(root, files, STUDY_MESSAGE, digest), writes=True,
        )  # fmt: skip

    return chain.Step("commit", "commit the machine part", run)


REPORT_COMMIT = "Commit the report"
"""The title of the job of a part that commits the report of the study."""


def _report_commit_step(app: App, st: state.StudyState) -> chain.Step:
    root, study = app.project.root, st.ui.study_dir
    # the files that differ from HEAD: a report that is written again leaves a chart that
    # did not change as it is and removes the file of a chart that it no longer draws
    files = tuple(changes.report_changes(root, study, app.project.prefix))
    made = Job("-", "report", "", {}, "", files=files, exit_class="ok")
    digest = commit.plan_commit(root, made).digest
    key = st.step if st.part == parts.CHANGE else "commit"
    return _inprocess(
        app, st, key, "commit", REPORT_COMMIT, {"study": study},
        lambda: commit.run_commit(root, made, digest),
    )  # fmt: skip


def _change_apply_step(app: App, st: state.StudyState) -> chain.Step | chain.Halt:
    """The change that is open is made from its patch: the patch is applied and the files
    that it names are committed."""
    now, plan = st.change, st.ui.plan
    assert now is not None and plan is not None
    change = next(c for c in plan.changes if c.name == now.name)
    inputs, work = changes.apply_work(
        app.project.root, st.ui.study_dir, change, app.project.prefix
    )
    return _inprocess(
        app, st, "apply", "change-apply",
        f"Make the change {change.name} from its patch", inputs, work,
    )  # fmt: skip


def _change_stale_step(app: App, st: state.StudyState) -> chain.Step | chain.Halt:
    """``babregen stale`` after the change that is open, stored as its ``stale.json``."""
    now, plan = st.change, st.ui.plan
    assert now is not None and plan is not None
    change = next(c for c in plan.changes if c.name == now.name)
    root = app.project.root
    inputs, work = changes.stale_work(root, st.ui.study_dir, change)
    return _inprocess(
        app, st, "stale", "change-stale",
        f"Ask babregen stale after the change {change.name}", inputs, work,
        argv=changes.stale_command(root),
    )  # fmt: skip


def _change_run_step(app: App, st: state.StudyState) -> chain.Step | chain.Halt:
    """The regeneration of the next unit that ``babregen stale`` named, as one long job. A
    rejected candidate is a result, and the part goes on with it."""
    now, planned = st.change, st.ui.plan
    assert now is not None and planned is not None
    root = app.project.root
    context = steps.Context(
        root, st.spec, config.load_machine(app.project.state_dir), st.ui.protocol,
        st.ui.study_dir, st.ui.plan,
    )  # fmt: skip
    try:
        plan = changes.plan_regeneration(context, now.name, now.unit)
    except ValueError as exc:
        return chain.Halt(f"Change could not start {st.action.title}: {exc}", True)
    if against := server_ready(context):
        return chain.Halt(f"{NOT_STARTED} {' '.join(against)}", True)
    title = f"Change {now.name}: regenerate {now.unit}"
    inputs = {
        "unit": now.unit, "seed": str(changes.seed_of(planned)),
        "change": now.name, "out": plan.out, "phase": "start",
    }  # fmt: skip

    def run() -> Job:
        job = app.store.runner.start(
            "run", title, {**inputs, **_in_chain(st, "runs")}, list(plan.argv), root,
            plan.collect(), timeout=plan.timeout, results=plan.results,
        )  # fmt: skip
        return _wait_for(app, job)

    return chain.Step("runs", title, run, ("ok", "result"))


def _change_home_step(app: App, st: state.StudyState) -> chain.Step:
    """The home directory is replaced in the files of the open change that no hash binds."""
    now = st.change
    assert now is not None
    root, study, free = app.project.root, st.ui.study_dir, now.files

    def work() -> Outcome:
        changed, skipped = guide.replace_home(root, study, free)
        return Outcome(
            "failed" if skipped else "ok",
            f"home directory replaced in {html.counted(len(changed), 'file')}",
            message=f"{guide.REPLACED} stands in the place of the home directory. The "
            "commit of the change takes the files."
            + (
                f" A symbolic link is never rewritten: {', '.join(skipped)}."
                if skipped
                else ""
            ),
        )

    return _inprocess(
        app, st, "home", "home",
        f"Replace the home directory in the files of the change {now.name}",
        {"files": len(free)}, work,
    )  # fmt: skip


def _change_commit_step(app: App, st: state.StudyState) -> chain.Step:
    """The commit of the folder of the open change: its ``stale.json`` and the run
    directories of the regenerated units, and nothing else."""
    now = st.change
    assert now is not None
    root, files = app.project.root, list(now.files)
    plan = commit.plan_files(root, files, changes.message(now.name))
    return _inprocess(
        app, st, "commit", "commit", f"Commit the folder of the change {now.name}",
        {"study": st.ui.study_dir, "files": str(len(files))},
        lambda: commit.run_plan(root, plan, plan.digest),
    )  # fmt: skip


def _push_step(app: App, st: state.StudyState) -> chain.Step | chain.Halt:
    root = app.project.root
    try:
        plan = commit.plan_push(root)
    except ConfigurationError as exc:
        return chain.Halt(f"The push cannot start: {exc}", True)
    key = st.step if st.part == parts.CHANGE else "push"
    return _inprocess(
        app, st, key, "push", f"Push to {plan.upstream}", {},
        lambda: commit.run_push(root, plan.head),
    )  # fmt: skip


STOPPED_AT = "{part} stopped at: "
"""How the sentence of a chain begins that stops because the next action is the person's."""


def stopped_at(st: state.StudyState) -> str:
    """The sentence of a chain that stops because the next action is the person's."""
    return f"{STOPPED_AT.format(part=parts.PARTS[st.part].name)}{st.action.title}."


def advance(app: App, st: state.StudyState) -> chain.Step | chain.Halt:
    """The next step of the chain of the part of `st`, or why the chain ends here: the
    next action is the person's, or the step cannot start. This is the one table of how a
    state of the guide is taken by the server."""
    kind = _kind(st)
    if not kind:
        return chain.Halt(stopped_at(st), False, st.action.state)
    try:
        return {
            "push": _push_step,
            "report-commit": _report_commit_step,
            "change-apply": _change_apply_step,
            "change-stale": _change_stale_step,
            "change-run": _change_run_step,
            "change-home": _change_home_step,
            "change-commit": _change_commit_step,
            "setup": _setup_step,
            "candidates": _candidates_step,
            "home": _home_step,
            "commit": _commit_step,
            "long": _long_step,
        }[kind](app, st)
    except ConfigurationError as exc:
        return chain.Halt(str(exc), True, st.action.state)


def _seen(st: state.StudyState) -> str:
    """What the page showed of the next step, so that a press names the step it saw."""
    said = f"{st.part}|{st.action.state}|{st.step}|{st.pushing}"
    return hashlib.sha256(said.encode("utf-8")).hexdigest()[:16]


def post_part(request: Request) -> Response:
    """``POST /study/part``: start the chain of the part that the page showed, if the study
    is still where the page saw it."""
    st = state.of_request(request)
    if st is not None and st.closed:
        return problem(request, 409, "The part", FINISHED_REFUSAL)
    if st is None or not _kind(st):
        return problem(
            request,
            409,
            "The part",
            "The next step of the study is not one that a press takes.",
        )
    if request.one("part") != str(st.part) or request.one("seen") != _seen(st):
        return problem(
            request, 409, "The part",
            "The study moved on since the page was shown. Open the page Study again.",
        )  # fmt: skip
    why = chain.press(request.app, st.part, advance)
    if why:
        return problem(request, 409, parts.PARTS[st.part].name, why)
    return redirect("/study")


def post_chain(request: Request) -> Response:
    """``POST /study/chain``: end the chain that runs after the step that runs now."""
    chain.stop_after(request.app)
    return redirect("/study")


NO_BUTTON = "This step has no button. You type it in a terminal."
"""What the block of an action says first if only a terminal takes it."""


def _terminal_html(command: str, root: str, after: str = "") -> str:
    """The numbered steps of an action that only a terminal takes: where to type, the
    lines to paste, which begin in the project root, the way back to this page, and
    `after`, what the terminal shows at its end and what follows in the browser."""
    lines = f"cd {shlex.quote(root)}\n{command}" if root else command
    return (
        f"<p><strong>{html.esc(NO_BUTTON)}</strong></p><ol>"
        "<li>Open a second terminal. Leave the terminal of this server as it is.</li>"
        "<li>Paste these lines there and press the return key:"
        f'<pre class="log">{html.esc(lines)}</pre></li>'
        "<li>Wait until the prompt of the terminal is back. Then "
        f"{html.link('/study', 'load the page Study again')}: it shows the next "
        "action.</li></ol>"
        + (
            f"<p><strong>After the terminal:</strong> {html.esc(after)}</p>"
            if after
            else ""
        )
    )


def brief(text: str, sentences: int = 2) -> str:
    """The first `sentences` sentences of `text`."""
    found = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text.strip())
    return " ".join(found[:sentences])


def _action_html(
    action: guide.Action,
    start: str = "",
    root: str = "",
    *,
    lead: bool = True,
) -> str:
    """The block of one action: its heading, who acts, the words, and one control.
    `start` is the form of `_start_form`, in the place of the link. An action with a
    command and no control is taken in a terminal, and the block then says so in numbered
    steps that begin in `root`. As the lead of a page the text is two sentences and the
    block is highlighted; with `lead` false it is the block of "Run only this step" in the
    details, with the whole text and no highlight."""
    look = {"Stop": " stop", "Done": " done"}.get(action.lead, "") if lead else ""
    blocks = [
        (
            f'<div class="{"lead" if lead else "step"}{look}"><h2>{html.esc(action.lead)}: '
            f"{html.esc(action.title)}</h2>"
        ),
        f'<p class="note">{html.esc(guide.WHO[action.who])}</p>',
    ]
    typed = bool(action.command) and not start and not action.href
    if typed:
        blocks.append(_terminal_html(action.command, root, action.after))
    if action.text:
        blocks.append(f"<p>{html.esc(brief(action.text) if lead else action.text)}</p>")
    if action.command and not typed:
        blocks.append(f'<pre class="log">{html.esc(action.command)}</pre>')
    if start:
        blocks.append(start)
    elif action.href:
        go = html.link(action.href, action.label, new_tab=action.new_tab)
        if lead:
            go = str(go).replace("<a ", '<a class="go" ', 1)
        blocks.append(f"<p>{go}</p>")
    for text, href in action.also:
        blocks.append(f"<p>{html.link(href, text)}</p>")
    return "".join(blocks) + "</div>"


def _parts_html(st: state.StudyState) -> str:
    """The parts as a short list: done, here (with its count) and to come. The part Change
    is not needed if the plan names no change after the runs, and the part Improve is
    optional until its suggestions are made."""
    items = []
    planned = bool(st.ui.plan and st.ui.plan.changes)
    for i, part in enumerate(parts.PARTS):
        stage = next((s for s in st.stages if s.name == part.name.lower()), None)
        if i == parts.CHANGE and not planned:
            items.append(f'<li class="done">{part.name}: not needed</li>')
        elif i == parts.IMPROVE and not (st.improve is not None and st.improve.begun):
            here = st.part == i and not st.finished  # its first step runs
            items.append(
                f'<li class="here" aria-current="step">{part.name}</li>'
                if here
                else f"<li>{part.name}: optional</li>"
            )
        elif i < st.part or st.finished:
            skipped = stage is not None and stage.holds.startswith("none needed")
            text = f"{part.name}: not needed" if skipped else f"{part.name} &#10003;"
            items.append(f'<li class="done">{text}</li>')
        elif i == st.part:
            count = f": {st.count}" if st.count else ""
            if st.change is not None and st.change.name:
                count = f": {st.change.position} of {st.change.total}"
            items.append(
                f'<li class="here" aria-current="step">{html.esc(part.name)}{count}</li>'
            )
        else:
            extra = ", only if a run was rejected" if part.name == "Coding" else ""
            items.append(f"<li>{html.esc(part.name)}{extra}</li>")
    return f'<ol class="steps parts">{"".join(items)}</ol>'


def _running_lead(request: Request, st: state.StudyState, running: chain.Chain) -> str:
    """The lead while the chain `running` runs: the step and its place, and the one control
    that ends the chain after it. The caller read the chain once; a chain that ends meanwhile
    is no reason for an error."""
    part = parts.PARTS[running.part]
    if running.part == parts.CHANGE and (said := _change_now(st, running)):
        place = f", {said}"
    else:
        place = _place(running.part, running.key) + (
            f": {running.title}" if running.title else ""
        )
    now = request.app.store.current()
    opened = (
        f"<p>{html.link(f'/jobs/{now.id}', 'The log of the running step')}</p>"
        if now is not None
        else ""
    )
    shown = _progress(request, st, running, now)
    last = (
        f"<p>Last step: {html.esc(running.last)}</p>"
        if running.last and part.name not in ("Run", "Reproduce")
        else ""
    )
    return (
        f'<div class="lead"><h2>Running: {html.esc(part.name)}</h2>'
        f"<p>Part {running.part + 1} of {len(parts.PARTS)}{html.esc(place)}.</p>"
        f"{_change_block(request.app, st, running.part)}"
        f"{shown}{last}<p>Nothing needs to be pressed: this page updates itself. "
        "<em>Stop after this step</em> lets the running step end, keeps its result, and "
        f"the same part goes on later from there.</p>{opened}"
        + str(html.form("/study/chain", request.token, "", "Stop after this step"))
        + "</div>"
    )


def _progress(
    request: Request, st: state.StudyState, running: chain.Chain, now: Job | None
) -> str:
    """The progress block of the part that runs: the runs of the plan with their verdicts
    for the parts Run and Reproduce, the changes of the plan for the part Change, the
    steps of another part that has several, and nothing for a part of one step.
    """
    if running.part == parts.CHANGE:
        return _changes_progress(st, running)
    if st.part != running.part:
        return ""
    name = parts.PARTS[running.part].name
    title = running.title.split(": ", 1)[-1]
    if name not in ("Run", "Reproduce"):
        part = parts.PARTS[running.part]
        if running.key not in part.keys:
            return ""
        if len(part.keys) < 2:
            return _preparing(st, running)
        before = part.keys[: part.keys.index(running.key)]
        steps_done = [progress.Item(part.title_of(key), "done") for key in before]
        return progress.progress_html(
            steps_done, len(part.keys), title, None, what="step"
        )
    directory = request.app.project.root / st.ui.study_dir
    total = st.ui.plan.planned if st.ui.plan else 0
    since = None
    if now is not None:
        try:
            began = datetime.fromisoformat(now.started)
            since = max((datetime.now(UTC) - began).total_seconds(), 0.0)
        except (TypeError, ValueError):
            since = None
    if name == "Run":
        items = progress.items_of(st.rows, "run", directory)
        return progress.progress_html(items, total, title, since)
    items = progress.items_of(st.rows, "rescore", directory / "rescore")
    return progress.progress_html(items, total, title, None)


CHANGE_DOES = {
    "apply": "applying its patch",
    "stale": "asking babregen stale",
    "runs": "regenerating {unit}",
    "home": "replacing the home directory in its files",
    "commit": "committing its folder",
    "push": "pushing the last commit",
    "report": "writing the report again",
    "report-commit": "committing the report",
    "report-push": "pushing the report",
}
"""What each step of the part Change does, to follow the change that it belongs to."""


def _change_at(st: state.StudyState, running: chain.Chain) -> tuple[list[str], int]:
    """The changes of the plan and how many of them are made, for the part Change that
    runs. A change is made once a later change or the report after them runs."""
    planned = [c.name for c in st.ui.plan.changes] if st.ui.plan else []
    keys = parts.PARTS[parts.CHANGE].keys
    if running.key in keys[keys.index("report") :]:
        return planned, len(planned)
    # without a state of the changes none is stored yet: the first one is open
    name = st.change.name if st.change is not None else ""
    return planned, planned.index(name) if name in planned else 0


def _change_now(st: state.StudyState, running: chain.Chain) -> str:
    """What runs in the part Change, counted in changes: ``change 2 of 4: regenerating
    pkg.unit``; ``""`` for a key that is no step of the part."""
    planned, made = _change_at(st, running)
    if not planned or running.key not in CHANGE_DOES:
        return ""
    # the title of the step that regenerates ends with the unit
    does = CHANGE_DOES[running.key].format(unit=running.title.rsplit(" ", 1)[-1])
    if made == len(planned):
        return f"after the {html.counted(made, 'change')}: {does}"
    return f"change {made + 1} of {len(planned)}: {does}"


def _changes_progress(st: state.StudyState, running: chain.Chain) -> str:
    """The bar of the part Change: one segment for each change of the plan. It counts what
    the sentence of `_change_now` counts."""
    planned, made = _change_at(st, running)
    if not planned or running.key not in CHANGE_DOES:
        return ""
    items = [progress.Item(f"change {n}", "done") for n in planned[:made]]
    now = planned[made] if made < len(planned) else ""
    return progress.progress_html(
        items, len(planned), now, what="change", bar_only=True
    )


PREPARING = {
    "gate": (
        "the honest proposals",
        "the questions",
        "the draw",
        "the planted proposals",
        "the seal",
    ),
    "coding": (
        "the honest suggestions",
        "the questions",
        "the draw",
        "the planted suggestions",
        "the seal",
    ),
}
"""What the preparation of a gate and of a coding makes, in its order."""

PREPARING_NOTE = (
    "The proposer asks the model {asks}, so this takes its time. Which of them is made is "
    "not shown before the seal: that would tell whether {drawn} was drawn. The bar moves "
    "while the step runs and measures nothing, for the same reason."
)
"""Why the progress inside a preparation names the seal alone."""

_PREPARING_WORDS = {
    "gate": ("once, for all survivors together", "a question"),
    "coding": ("for every rejected run", "a question"),
}

BUSY = '<p class="busy" role="progressbar" aria-label="the step runs"><span></span></p>'
"""A bar that moves while a step runs and has no value: it says that the step is alive and
not how far it is."""


def _preparing(st: state.StudyState, running: chain.Chain) -> str:
    """The progress inside the preparation of the gate or the coding, the one long step of
    its part: what is made, and whether the seal is. It is told from the status of the
    directory, which reads nothing below ``sealed/`` and does not say whether anything was
    drawn. A bar without a value moves above it, so that the page shows that the step is
    alive.
    """
    kind = parts.PARTS[running.part].name.lower()
    if kind not in PREPARING:
        return ""
    mine = state.review_dir(st.reviews, st.ui.study_dir, kind)
    asks, drawn = _PREPARING_WORDS[kind]
    made = (
        "The seal is made, and the page is built now."
        if mine is not None and mine.stage == "sealed"
        else f"The seal is not made yet. {PREPARING_NOTE.format(asks=asks, drawn=drawn)}"
    )
    listed = "".join(f"<li>{html.esc(name)}</li>" for name in PREPARING[kind])
    return f"{BUSY}<p>Inside this step:</p><ol>{listed}</ol><p>{html.esc(made)}</p>"


def _ended_html(app: App, st: state.StudyState) -> str:
    """One line on how the last chain of the current part ended, and what it did last."""
    ended = app.ended
    if ended is None:
        return ""
    if not ended.failed and ended.at and ended.at != st.action.state:
        # the chain stopped at an action of the person, and that action is done
        return ""
    said = ""
    if ended.sentence and ended.part == st.part:
        style = "error" if ended.failed else "note"
        sentence = ended.sentence
        began = STOPPED_AT.format(part=parts.PARTS[st.part].name)
        if not ended.failed and sentence.startswith(began):
            # the stop at an action of the person: the action is named as it is now
            sentence = stopped_at(st)
        said = f'<p class="{style}">{html.esc(sentence)}</p>'
        if ended.at == "commit":
            said += (
                f"<p>{html.link('/study/commit', 'Open the page of the commit')}</p>"
            )
    if ended.last and not ended.sentence:
        # the part is complete: the part matters, not its last step
        name = parts.PARTS[ended.part].name
        said += f'<p class="note">Last part: {html.esc(name)}, finished.</p>'
    elif ended.last:
        said += f'<p class="note">Last step: {html.esc(ended.last)}</p>'
    return said


def _tests_note(app: App, st: state.StudyState) -> str:
    """The sentence of the page Study while the log of the test suite is what stops the
    setup: the log on disk does not pass, or the last run of the tests did not. ``""`` at
    any other step."""
    if st.part != 0 or st.step != "pytest":
        return ""
    root, ui = app.project.root, st.ui
    if guide.stale_log(root, ui.study_dir, ui.plan):
        return STALE_SENTENCE.format(study=ui.study_dir)
    last = next(
        (
            j
            for j in app.store.all()
            if j.kind == "setup" and j.title == "write pytest.log"
        ),
        None,
    )
    if (
        last is not None
        and last.exit_class == "failed"
        and last.summary == TESTS_FAILED
    ):
        return (
            "The test suite does not pass, so no run may start. The press runs the "
            "tests again."
        )
    return ""


def _press_words(request: Request, st: state.StudyState, began: bool) -> str:
    """What the press of the current part does: the whole text of the part before it has
    begun, and from the step that is open, or from an aborted run, on, what it does next.
    """
    root = request.app.project.root
    fields: dict[str, object] = {**st.words, "tests": _tests_words(root)}
    key = ""
    # a change that the press makes from its patch is said as such from the first press on
    if began or (st.part == parts.CHANGE and st.step == "apply"):
        key = "aborted" if st.action.state == "aborted" else st.step
    return parts.sentence(st.part, key, **fields)


_CREATED = re.compile(r"^diff --git .+ b/(.+)\nnew file mode ", re.MULTILINE)
"""The path of a file that a patch of git creates."""


def _diff_html(text: str) -> str:
    """The lines of a patch, escaped. An added and a removed line of a hunk have the class
    ``add`` or ``del``; the header of a file, which begins with the same signs, has none.
    """
    hunk, out = False, []
    for line in text.splitlines():
        if line.startswith("diff --git "):
            hunk = False
        elif line.startswith("@@"):
            hunk = True
        kind = {"+": "add", "-": "del"}.get(line[:1]) if hunk else None
        said = html.esc(line)
        out.append(f'<span class="{kind}">{said}</span>' if kind else said)
    return '<pre class="log diff">' + "\n".join(out) + "</pre>"


def _patch_cell(root: Path, name: str) -> str:
    """What the patch of the change `name` does: the files that it changes, a file that it
    creates and that is not there yet marked as new, and its diff, folded; ``-`` for a
    change without a patch."""
    rel = changes.patch_of(root, name)
    if not rel:
        return "-"
    try:
        text = (root / rel).read_text(encoding="utf-8")
    except (OSError, ValueError):
        return "not readable"
    try:
        files = changes.patch_files(root, name)
    except ConfigurationError:
        files = []
    created = set(_CREATED.findall(text))
    listed = ", ".join(
        html.esc(f)
        + (" (new file)" if f in created and not (root / f).is_file() else "")
        for f in files
    )
    return (
        f"{listed or '-'}<details><summary>The diff of {html.esc(rel)}</summary>"
        f"{_diff_html(text)}</details>"
    )


CHANGE_PURPOSE = (
    "This part answers one question: when the knowledge of the project changes, does "
    "babregen name exactly the units that must be rebuilt? Each change of the plan is "
    "made from its patch and committed. Then babregen stale names the units whose bundle "
    "is no longer the one of their newest run, and the model rebuilds each named unit "
    "once, so the model server must be running. One press makes all the changes one "
    "after the other, and the table fills as they are made."
)
"""What the part Change is for, above its table."""


def _change_table(app: App, st: state.StudyState, part: int | None = None) -> str:
    """One row for each change of the plan: what its patch changes with its diff, the units
    that the plan expects to be stale, the units that babregen stale named, and the verdict
    of each regeneration. The last two cells of a change that is not made yet are empty.

    The table stands where `part`, the part of `st` if not given, is the part Change. A
    part that runs is given: during the first step of its first change the study still
    stands at the report.
    """
    shown = st.part if part is None else part
    if shown != parts.CHANGE or not st.ui.plan or not st.ui.plan.changes:
        return ""
    root, base = app.project.root, app.project.root / st.ui.study_dir / "change"
    short = lambda names: ", ".join(n.rsplit(".", 1)[-1] for n in names) or "none"
    rows = []
    for change in st.ui.plan.changes:
        found = rebuilt = ""
        named: list[str] = []
        stale = base / change.name / "stale.json"
        if stale.is_file():
            try:
                named = changes.named_units(stale)
                same = sorted(named) == sorted(change.stale)
                found = (
                    f"{short(named)} ({'as expected' if same else 'NOT as expected'})"
                )
            except ConfigurationError:
                found = "not readable"
            runs = []
            for record in sorted((base / change.name).glob("*/run.toml")):
                try:
                    data = tomllib.loads(record.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                unit = str(data.get("unit", "")).rsplit(".", 1)[-1]
                runs.append(f"{unit} {studyfacts.verdict_of(data)}")
            rebuilt = ", ".join(runs) or ("-" if not named else "")
        rows.append(
            f"<tr><td>{html.esc(change.name)}</td>"
            f"<td>{_patch_cell(root, change.name)}</td>"
            f"<td>{html.esc(short(change.stale))}</td><td>{html.esc(found)}</td>"
            f"<td>{html.esc(rebuilt)}</td></tr>"
        )
    return (
        "<table><tr><th>change</th><th>its patch changes</th><th>expected stale</th>"
        f"<th>named stale</th><th>rebuilt</th></tr>{''.join(rows)}</table>"
    )


def _change_block(app: App, st: state.StudyState, part: int | None = None) -> str:
    """The purpose of the part Change above its table, `_change_table`; ``""`` without
    one."""
    table = _change_table(app, st, part)
    return f"<p>{html.esc(CHANGE_PURPOSE)}</p>{table}" if table else ""


def _press_lead(request: Request, st: state.StudyState) -> str:
    """The lead that offers the press of the current part."""
    part = parts.PARTS[st.part]
    if st.part == parts.IMPROVE:
        return _improve_lead(request, st)
    index = part.keys.index(st.step) if st.step in part.keys else 0
    m = re.match(r"[0-9]+", st.count)
    began = index >= part.fresh or bool(m and int(m.group(0)) > 0)
    label = f"Continue: {part.name}" if began else part.name
    title = label if began else f"Next: {label}"
    note = _ended_html(request.app, st)
    said = _press_words(request, st, began)
    tests = _tests_note(request.app, st)
    if tests:
        note += f'<p class="error">{html.esc(tests)}</p>'
        label = "Run the tests again"
    fields = (
        f'<input type="hidden" name="part" value="{st.part}">'
        f'<input type="hidden" name="seen" value="{_seen(st)}">'
    )
    return (
        f'<div class="lead"><h2>{html.esc(title)}</h2>{note}'
        f"<p>{html.esc(said)}</p>"
        + _change_block(request.app, st)
        + str(html.form("/study/part", request.token, fields, label))
        + "</div>"
    )


def _improve_form(request: Request, st: state.StudyState) -> str:
    """The press of the part Improve at its open step, with what it does above it."""
    key = st.step if st.step != "prepare" else ""
    said = parts.sentence(st.part, key, **st.words)
    fields = (
        f'<input type="hidden" name="part" value="{st.part}">'
        f'<input type="hidden" name="seen" value="{_seen(st)}">'
    )
    form = html.form("/study/part", request.token, fields, IMPROVE_PRESS[st.step])
    return f"{_ended_html(request.app, st)}<p>{html.esc(said)}</p>{form}"


def _improve_lead(request: Request, st: state.StudyState) -> str:
    """The lead of the part Improve once it has begun: before the press that applies, every
    accepted suggestion with its patch as a diff."""
    assert st.improve is not None
    waiting = st.improve.waiting if st.step == "apply" else ()
    root = request.app.project.root
    shown = "".join(_suggestion_html(root, row) for row in waiting)
    title = IMPROVE_PRESS[st.step]
    return (
        f'<div class="lead"><h2>Next: {html.esc(title[:1].lower() + title[1:])}</h2>'
        f"{shown}{_improve_form(request, st)}</div>"
    )


def _suggestion_html(root: Path, row: improve_engine.Accepted) -> str:
    """One accepted suggestion: what it is, the reason of the person, and its patch."""
    what = (
        f"{row.item}: the evaluation {row.function} for {row.unit} {row.intent}"
        if row.kind == "evaluation"
        else f"{row.item}: a sentence of {row.unit} for {row.intent}"
    )
    kills = f"It kills {', '.join(row.kills)}. " if row.kills else ""
    try:
        diff = _diff_html((root / row.patch).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        diff = '<p class="error">The patch cannot be read.</p>'
    return (
        f"<h3>{html.esc(what)}</h3>"
        f"<p>{html.esc(kills)}Your reason: {html.esc(row.reason)}</p>"
        f"<details open><summary>{html.esc(row.patch)}</summary>{diff}</details>"
    )


def _improve_block(request: Request, st: state.StudyState) -> str:
    """What the page of a finished study says of the suggestions: the press that prepares
    them, why there is none, or the commits of the accepted ones with what ``babregen
    check`` and ``babregen stale`` said after them. Then the way to the next study."""
    now = st.improve
    if now is None:
        return ""
    if now.step == "prepare":
        body = _improve_form(request, st)
    elif now.action is not None:
        body = f"<p>{html.esc(now.action.text)}</p>"
    elif now.note:
        body = f"<p>{html.esc(now.note)}</p>"
    else:
        body = _applied_html(request.app, st, now)
    following = (
        "<h2>Optional: the next study</h2>"
        "<p>A new study shows what the changes since this one do. It gets a directory, a "
        "protocol record and a plan of its own, and its report compares the two. The page "
        "shows everything before it is written, and it starts no run. The files of this "
        f"study do not change.</p><p>{html.link(freeze.NEXT_HREF, 'Start the next study')}</p>"
        if now.action is None
        else ""
    )
    return (
        f'<div class="about optional" id="improve"><h2>{"" if now.begun else "Optional: "}'
        f"The suggestions after the study</h2>{body}</div>"
        + (f'<div class="about optional">{following}</div>' if following else "")
    )


def _applied_html(app: App, st: state.StudyState, now: improve.ImproveState) -> str:
    """The commits of the accepted suggestions, and the tables of the last press that
    applied them, while the interface keeps its result."""
    if not now.accepted:
        return "<p>No suggestion was accepted, so nothing was applied.</p>"
    commits = html.table(
        ["suggestion", "commit", "subject"], [list(row) for row in now.commits]
    )
    said = f"<p>{html.counted(len(now.commits), 'accepted suggestion')} applied:</p>{commits}"
    where = status.place_of(st.ui.study_dir, "improve")
    job = next(
        (
            j
            for j in app.store.all()
            if j.kind == "improve-apply"
            and j.exit_class == "ok"
            and j.inputs.get("out") == where
        ),
        None,
    )
    result = app.store.result(job.id) if job is not None else None
    if job is None or not result:
        steps_ = " and ".join(
            str(html.link(f"/step/{name}", f"babregen {name}"))
            for name in ("check", "stale")
        )
        return f"{said}<p>What the commits changed: {steps_}.</p>"
    said += f"<p>{html.esc(result.get('message', ''))}</p>"
    for table in result.get("tables", [])[1:]:  # the first one is the commits
        rows = [[_result_cell(c, app.project.root) for c in r] for r in table["rows"]]
        said += (
            f"<details><summary>{html.esc(table['title'])} ({len(rows)})</summary>"
            f"{html.table(table['headers'], rows)}</details>"
        )
    return said + f"<p>{html.link(f'/jobs/{job.id}', 'The log of the press')}</p>"


def _rating_action(app: App, st: state.StudyState) -> guide.Action:
    """The action of the study; at the rating of a gate or the answering of a coding its text
    says what the submission of the page does, with the real file names, branch and
    upstream."""
    kinds = {parts.GATE: "gate", parts.CODING: "coding", parts.IMPROVE: "improve"}
    if st.part not in kinds:
        return st.action
    kind = kinds[st.part]
    mine = state.review_dir(st.reviews, st.ui.study_dir, kind)
    step = mine.raw.next_step if mine is not None and mine.raw is not None else ""
    if step == "intake" and mine is not None:
        page = reviews.open_page(mine)
        said = review_pages.submit_sentence(app, mine)
        if said:
            return replace(
                st.action,
                text=f"The page is built and waits for the answers. {said}",
                href=f"/review/{mine.id}/{page}.html",
                new_tab=True,
                also=(("the page of the directory", f"/review/{mine.id}/"),),
            )
    return st.action


REPORT_PAGE = "/study/report.html"
"""The address at which the interface serves the HTML report of the study."""


def report_page(request: Request) -> Response:
    """``GET /study/report.html``: the file ``REPORT.html`` of the study directory, byte for
    byte, with a policy of its own (`review_pages.report_policy`).

    No path comes from the request: the file is the one of the configured study. It is served
    only if it is a regular file below the project, and a file that is committed and
    unchanged against HEAD: a report that somebody changed after its commit is not the report
    of the study. A refusal says why.
    """
    root = request.app.project.root
    try:
        study = studyplan.load_ui(root).study_dir
    except ConfigurationError:
        study = ""
    rel = f"{study}/REPORT.html"
    if not study or not below_project(rel):
        return problem(request, 404, "Report", "No study directory is named.")
    path = root / rel
    if path.is_symlink() or not path.is_file():
        if path.is_symlink() or path.exists():
            return problem(request, 409, "Report", f"{rel} is not a regular file.")
        return problem(
            request, 404, "Report", f"There is no REPORT.html in {study} yet."
        )
    try:
        held = file_states(request.app, [rel])[rel]
    except ConfigurationError as exc:
        return problem(request, 409, "Report", plain(exc, root))
    if held != "clean":
        why = "changed since its commit" if held == "modified" else "not committed"
        return problem(
            request, 409, "Report",
            f"{rel} is {why}. The page is served only from a file that is committed and "
            "unchanged: commit the report, or write it again with the part Report.",
        )  # fmt: skip
    data = path.read_bytes()
    return Response(
        200, data, "text/html; charset=utf-8", policy=review_pages.report_policy(data)
    )


def _report_open(study: str) -> str:
    """The link that opens the HTML report of `study` in a tab of its own, with the name of
    the file."""
    return (
        f"{html.link(REPORT_PAGE, 'Open the report in the browser', new_tab=True)} "
        f"(<code>{html.esc(study)}/REPORT.html</code>, in a tab of its own)"
    )


def _report_line(app: App, study: str) -> str:
    """One line that leads to the report of the study, for the page Study and for the page
    of a job that wrote or committed the report; ``""`` until `report_page` serves the
    file, which is when it is committed and unchanged."""
    rel = f"{study}/REPORT.html"
    if not study or not below_project(rel) or not (app.project.root / rel).is_file():
        return ""
    try:
        if file_states(app, [rel])[rel] != "clean":
            return ""
    except ConfigurationError:
        return ""
    return (
        f'<p class="report"><strong>The report of the study is committed.</strong> '
        f"{_report_open(study)}.</p>"
    )


def study_next_page(request: Request) -> Response:
    """``GET /study/next``: what the freeze of the study after the finished one would write,
    with its one press. Nothing is written before the press."""
    return render(request, freeze_pages.NEXT_TITLE, freeze_pages.next_block(request))


FINISHED_REFUSAL = (
    "The study is finished: its report is written and committed, and no part is left to "
    "press. Nothing was written."
)
"""What a press of a part says on a study that is finished."""


def _finished_lead(request: Request, st: state.StudyState) -> str:
    """The block "Done: the study is finished": the report, the commit that holds it, the
    way to open it, and no control that runs a part again. A branch without an upstream
    gets one quiet sentence that the study is not published."""
    root, study = request.app.project.root, st.ui.study_dir
    held = commit.run_git(
        root, "--literal-pathspecs", "log", "-1", "--format=%h %s", "--",
        f"{study}/REPORT.md",
    )  # fmt: skip
    made = held.stdout.strip() if held.returncode == 0 else ""
    where = f", committed in {html.esc(made)}" if made else ""
    opened = (
        [html.editor_link(root / study / "REPORT.md", text=f"{study}/REPORT.md")]
        if (root / study / "REPORT.md").is_file()
        else []
    )
    if (root / study / "figures").is_dir():
        opened.append(
            html.editor_link(root / study / "figures", text=f"{study}/figures")
        )
    links = "".join(f"<li>{link}</li>" for link in opened)
    page = (root / study / "REPORT.html").is_file()
    main = f"<p>{_report_open(study)}.</p>" if page else ""
    way = "These open in the editor:" if page else "It opens in the editor:"
    branch = st.words.get("branch", "the branch")
    quiet = (
        ""
        if st.words.get("upstream")
        else f'<p class="note">The branch {html.esc(branch)} has no upstream, so the study '
        "is not published. Nothing waits for that. To publish it, run "
        f"<code>git push -u REMOTE {html.esc(branch)}</code> in a terminal.</p>"
    )
    plan = st.ui.plan
    model = plan.generator.model if plan and plan.generator else ""
    unload = (
        f"<li>Free the memory of the model if you like, in a terminal: "
        f"<code>lms unload {html.esc(model)}</code>.</li>"
        if model
        else ""
    )
    closing = (
        "<h2>To finish</h2><ol>"
        "<li>Nothing is left to press: every part is complete and committed.</li>"
        "<li>Stop the interface with the button below, or with Ctrl-C in the terminal "
        "that started it.</li>"
        f"{unload}"
        f"<li>The study stays in <code>{html.esc(str(root))}</code>. To look at it "
        "again, start the interface in that directory. To remove the study, delete "
        "the directory.</li></ol>"
        + str(html.form("/stop", request.token, "", "Stop the interface"))
    )
    return (
        '<div class="lead done"><h2>Done: the study is finished</h2>'
        f'<p class="note">{html.esc(guide.WHO["nobody"])}</p>'
        f"<p>The report of the study is <code>{html.esc(study)}/REPORT.md</code>"
        f"{where}.</p>{main}<p>{way}</p><ul>{links}</ul>{quiet}</div>"
        f"{_finished_changes(request.app, st)}{_improve_block(request, st)}{closing}"
    )


def _finished_changes(app: App, st: state.StudyState) -> str:
    """The filled table of the changes of a finished study, folded; ``""`` if the plan
    names no change."""
    table = _change_table(app, st)
    return (
        "<details><summary>The changes: what was expected, what babregen stale named, "
        f"what was rebuilt</summary>{table}</details>"
        if table
        else ""
    )


STOPPED = (
    "The interface is stopped. This tab can be closed. Nothing of the study is lost: "
    "start the interface again in the project directory to go on."
)
"""What the page says after the press of "Stop the interface"."""


def post_stop(request: Request) -> Response:
    """``POST /stop``: answer with one sentence, then end the server as Ctrl-C does.

    The signal goes to this process a moment after the answer is sent, so the handler of
    `babregen_slm.ui.serve` stops a long job and removes the server file as for any stop.
    A step that runs is refused: it is stopped with its own control first."""
    if request.app.store.current() is not None or request.app.chain is not None:
        return render(
            request,
            "A step runs",
            '<p class="error">A step runs. Stop it on the page Study first, then stop '
            "the interface.</p>",
        )
    threading.Timer(0.5, os.kill, (os.getpid(), signal.SIGTERM)).start()
    body = f"<p>{html.esc(STOPPED)}</p>{_unload_html(request.app)}"
    return render(request, "Stopped", body, bare=True)


def _unload_html(app: App) -> str:
    """The sentence of the page "Stopped" about the model of the plan, which stays loaded
    in the model server after the interface stops; ``""`` if the plan names no model."""
    try:
        plan = studyplan.load_ui(app.project.root).plan
    except (ConfigurationError, OSError, ValueError):
        return ""
    model = plan.generator.model if plan and plan.generator else ""
    if not model:
        return ""
    return (
        "<p>The model stays loaded in the model server. To free its memory, run in a "
        f"terminal: <code>lms unload {html.esc(model)}</code></p>"
    )


def lead_html(request: Request, st: state.StudyState) -> str:
    """The one highlighted block of a page: the running chain with its stop control, the
    press of the current part, or, where the next action is the person's, that action.
    """
    app = request.app
    if (running := app.chain) is not None:
        return _running_lead(request, st, running)
    if st.finished:
        return _finished_lead(request, st)
    if _kind(st):
        return _press_lead(request, st)
    return (
        _ended_html(app, st)
        + _change_block(app, st)
        + _action_html(
            _rating_action(app, st),
            _start_form(request, st.action, st.spec, st.ui),
            str(app.project.root),
        )
    )


NO_STUDY = (
    "No study directory is named. Name one on the setup page: the steps then write where "
    "babregen report reads, and this page says what to do next."
)
"""What the page "Study" says in a project that names no study directory."""


def study_page(request: Request) -> Response:
    """``GET /study``: the parts of the study and the one control of the part that is
    current, and below them, folded, the stages, the results and the single steps."""
    app = request.app
    loaded = load(app.project.root)
    if loaded.spec is None:
        return render(request, "Study", unreadable(request, loaded))
    ui = studyplan.load_ui(app.project.root)
    if not ui.study:
        wanted = guide.freeze_action(app.project.root)
        body = (
            _action_html(wanted)
            if wanted is not None
            else f"<p>{html.esc(NO_STUDY)}</p><p>{html.link('/', 'Open the setup page')}</p>"
        )
        return render(request, "Study", body)
    st = state.of_request(request)
    if st is None:
        return problem(request, 409, "Study", "The records of the project do not load.")
    action = st.action
    here = next((s.name for s in st.stages if s.next), "")
    lines = [
        [
            html.Html(
                html.esc(s.name)
                + (" " + html.badge("here", "running") if s.name == here else "")
            ),
            s.holds,
            _stage_way(s),
        ]
        for s in st.stages
    ]
    plan = (
        "" if ui.plan is not None else f'<p class="note">{html.esc(guide.NO_PLAN)}</p>'
    )
    held = (
        f"<details><summary>The results of the study ({len(st.rows)})</summary>"
        + html.table(["part", "name", "unit", "result"], [list(r) for r in st.rows])
        + "</details>"
        if st.rows
        else ""
    )
    lead = lead_html(request, st)
    # a step that only the press of its part takes, as the steps of the part Change before
    # the report, has no control of its own and so no block
    single = (
        "<h2>Run only this step</h2>"
        + _action_html(
            action,
            _start_form(request, action, st.spec, ui),
            str(app.project.root),
            lead=False,
        )
        if _kind(st) and (action.href or action.command)
        else ""
    )
    body = (
        f'<p class="note">Study {html.esc(ui.study_dir)}, protocol record '
        f"{html.esc(ui.protocol)}.</p>"
        + freeze_pages.approval_notice(app.project.root)
        + _parts_html(st)
        # the finished study names its report in its own block
        + ("" if st.finished else _report_line(app, ui.study_dir))
        + lead
        + "<details><summary>Details</summary>"
        + single
        + plan
        + "<h2>The stages of the study</h2>"
        + html.table(["stage", "the study holds", "go on"], lines)
        + held
        + f"<p>{html.link('/', 'The setup page')} has the modules of the project and the "
        "single steps for work outside the study.</p>" + "</details>"
    )
    # while a chain runs, the page reloads between two steps as well
    refresh = 5 if action.state == "running" or app.chain is not None else 0
    return render(request, "Study", body, refresh=refresh)


def _study_now(app: App, st: state.StudyState) -> str:
    """What the study does now, in the words of the heading of the page Study: the part
    that runs with its step, that the study is finished, the part whose press is next,
    or the action that is next."""
    if (running := app.chain) is not None:
        name = parts.PARTS[running.part].name
        return f"Running: {name}" + (f", {running.title}" if running.title else "")
    if st.finished:
        return "Done: the study is finished"
    # the press of the study is the part, so the words name the part, not the step
    if st.part >= 0 and _kind(st):
        return f"Next: {parts.PARTS[st.part].name}"
    return f"{st.action.lead}: {st.action.title}"


def _study_line(request: Request, job: Job, go: bool = False) -> str:
    """The one line of a job page about the study: which step of which part the job was,
    what the study does now, and the link back, which with `go` is the highlighted
    control of the page. The page of a job holds no control of the study: the page Study
    has the one press and the one stop."""
    st = state.of_request(request)
    now = f" The study now: {html.esc(_study_now(request.app, st))}." if st else ""
    said = f"{_in_part_html(job, st)}{now}".strip()
    back = str(html.link("/study", "Back to the study"))
    if go:
        back = back.replace("<a ", '<a class="go" ', 1)
        return f'<p class="note">{said}</p><p>{back}</p>'
    return f'<p class="note">{said} {back}.</p>'


def _back_to_study(request: Request, job: Job) -> dict | None:
    """The link of a result page back to the study, with the action that is next now."""
    if job.kind not in (
        *STUDY_STEPS,
        "improve-prepare",
        "improve-apply",
        "improve-check",
        "check",
        "coding-check",
        "commit",
        "report",
        "home",
        "push",
        "setup",
        "freeze",
        "freeze-branch",
        *REVIEW_JOBS,
    ):
        return None
    st = state.of_request(request)
    if st is None:
        return None
    return {
        "text": f"Back to the study. {_study_now(request.app, st)}",
        "href": "/study",
    }


PREPARE_JOBS = ("gate-prepare", "coding-prepare")
"""The jobs that prepare a gate or a coding. What they print and how long they take is
shown with care: both can tell of the draw."""

REVIEW_JOBS = ("review-intake", "review-commit", "review-submit")
"""The jobs of a gate or a coding after which the study may go on with another action."""

STUDY_STEPS = (
    "score",
    "mutate",
    "run",
    "rescore",
    "gate-prepare",
    "coding-prepare",
)
"""The steps that write into the study directory, in the order of a study."""


def _stage_way(stage: status.Stage) -> object:
    """The way on of a stage: its link. No link of the table is highlighted: the one control
    of the page is the press of the part."""
    if not stage.action:
        return ""
    return html.link(stage.href, stage.action, new_tab=True)


# --- the commit of the machine part of a study -------------------------------------

STUDY_MESSAGE = (
    "chore(regen): record the controls, the mutation analysis and the runs of the study"
)
"""The fixed message of the commit of the machine part of a study."""

STUDY_NOTE = (
    "This is the one commit of the machine part: the controls, the mutation reports, the "
    "canary, the runs and the rescored runs. Press it after the last run and after "
    "rescore. A run that starts after this commit names another base commit, which "
    "babregen report lists as a deviation. The gate and the coding are not part of it: "
    "they commit by themselves."
)


def _study_plan(app: App) -> tuple[str, list[str]]:
    """The study directory and its files that the commit of the machine part would take."""
    ui = studyplan.load_ui(app.project.root)
    study = ui.study_dir
    if not study:
        return "", []
    root = app.project.root
    facts = studyfacts.study_facts(
        studyfacts.find_results(root, study), study, root, ui.plan
    )
    if not facts.closed:
        raise ConfigurationError(NOT_REPRODUCED)
    return study, changes.machine_changes(root, study, app.project.prefix)


NOT_REPRODUCED = (
    "The machine part of a study is committed once, after its reproduction: every run "
    "with a verdict has its rescored copy then. A commit before that moves HEAD, and a "
    "result that follows names another base commit, which babregen report lists as a "
    "deviation. Go on with the next action of the page Study."
)
"""Why the commit of the machine part is refused before the reproduction is complete."""


def _home_digest(files: tuple[str, ...]) -> str:
    return hashlib.sha256("\0".join(files).encode("utf-8")).hexdigest()


def study_home_page(request: Request) -> Response:
    """``GET /study/home``: the logs of the study that hold the path of the home
    directory, with the button that replaces it in them."""
    app = request.app
    study = studyplan.load_ui(app.project.root).study_dir
    if not study:
        return problem(request, 409, "The home directory in the logs", NO_STUDY)
    free, bound = guide.home_leaks(app.project.root, study)
    back = f"<p>{html.link('/study', 'Back to the study')}</p>"
    if bound:
        body = (
            '<p class="error">These files hold the path of your home directory and are '
            "bound by a hash, so no line of them may change: "
            f"{html.esc(', '.join(f'{study}/{n}' for n in bound))}. Nothing is "
            "replaced. The page Study says how to go on.</p>" + back
        )
        return render(request, "The home directory in the logs", body)
    if not free:
        body = f"<p>No file below {html.esc(study)} holds the path of your home directory.</p>"
        return render(request, "The home directory in the logs", body + back)
    count = "this 1 file" if len(free) == 1 else f"these {len(free)} files"
    body = (
        f"<p>These files below {html.esc(study)} hold the path of your home directory, "
        f"{html.esc(guide.home_directory())}. They are logs and outputs of pytest, and "
        "no hash binds them. The button writes "
        f"{html.esc(guide.REPLACED)} in its place, in these files and in no other. "
        "Nothing is committed.</p>"
        + str(html.table(["file"], [[f"{study}/{name}"] for name in free]))
        + str(
            html.form(
                "/study/home",
                request.token,
                f'<input type="hidden" name="files_sha256" value="{_home_digest(free)}">',
                f"Replace the home directory in {count}",
            )
        )
        + back
    )
    return render(request, "The home directory in the logs", body)


def post_study_home(request: Request) -> Response:
    """``POST /study/home``: replace the home directory in the files that the page
    showed. If the list has changed since, or a bound file holds the path, nothing is
    changed."""
    app = request.app
    study = studyplan.load_ui(app.project.root).study_dir
    free, bound = guide.home_leaks(app.project.root, study) if study else ((), ())
    if bound or not free or _home_digest(free) != request.one("files_sha256"):
        return problem(
            request,
            409,
            "The home directory in the logs",
            "The files differ from the list that the page showed, or a file that a hash "
            "binds holds the path, so nothing was changed. Open the page Study again.",
        )

    inputs, work = _home_work(app, study, free)
    return start(
        request,
        "home",
        "replace the home directory in the logs",
        inputs,
        work,
        writes=True,
    )


def _home_work(app: App, study: str, free: tuple[str, ...]):
    """The inputs and the work of the job that replaces the home directory in `free`."""

    def work() -> Outcome:
        changed, skipped = guide.replace_home(app.project.root, study, free)
        links = ", ".join(f"{study}/{name}" for name in skipped)
        return Outcome(
            "failed" if skipped else "ok",
            f"home directory replaced in {html.counted(len(changed), 'file')}"
            + (f"; {len(skipped)} symbolic links were not followed" if skipped else ""),
            message=f"{guide.REPLACED} stands in the place of the home directory. "
            "Nothing was committed: the commit of the machine part takes the files."
            + (
                f" A symbolic link is never followed or rewritten, so {links} still "
                "holds the home directory: replace the link by the file or remove it."
                if skipped
                else ""
            ),
            tables=(
                {
                    "title": "Changed files",
                    "headers": ["file"],
                    "rows": [[f"{study}/{name}"] for name in changed],
                },
            ),
            next=({"text": "Back to the study", "href": "/study"},),
        )

    return {"files": len(free)}, work


# --- the files of the setup ------------------------------------------------------------

SETUP_TIMEOUT = 1800
"""Seconds that the test suite of the project may take for the log of the setup."""

LOG_TAIL = 30
"""The lines of the end of a log that the result of a failed test suite shows."""

SETUP_TITLE = "The files of the setup"


STALE_SENTENCE = (
    "The log {study}/setup/pytest.log on disk does not end with passed tests only, so "
    "it counts as not there. The press writes it again."
)
"""What the pages say of a log of the test suite that is there and does not pass."""

TESTS_FAILED = "the test suite does not pass"
"""The summary of the job that ran the test suite and got no log that passes."""

TEST_FLAGS = ["-q", "-p", "no:cacheprovider"]
"""The arguments of pytest for the log of the setup, as the tutorial gives them."""


def uses_uv(root: Path) -> bool:
    """Whether the tests run with uv: the project has a ``uv.lock`` or a
    ``pyproject.toml``, and uv is on the path."""
    has_project = any((root / name).is_file() for name in ("uv.lock", "pyproject.toml"))
    return has_project and shutil.which("uv") is not None


def setup_test_command(root: Path) -> list[str]:
    """The command whose output is the log of the setup: the test suite of the project in
    the environment of the project, as the tutorial runs it (``uv run pytest``), or with
    the Python that runs the interface if there is no uv or no project file. The Python of
    the interface does not hold the package of the project, so its tests could not even be
    collected."""
    if uses_uv(root):
        return ["uv", "run", "pytest", *TEST_FLAGS]
    return [sys.executable, "-m", "pytest", *TEST_FLAGS]


def _tests_words(root: Path) -> str:
    """The command of the test suite in a few words, for the sentence of the part Prepare:
    ``uv run pytest …``."""
    return shlex.join(setup_test_command(root)[:3]) + " …"


def _tests_where(root: Path) -> str:
    """One sentence that names how the tests run."""
    if uses_uv(root):
        return (
            "They run with uv in the environment of the project, as the tutorial does, "
            "in the project root."
        )
    return (
        "They run with the Python that runs this interface, because uv or a file of the "
        "project (uv.lock or pyproject.toml) was not found. The package of the project "
        "must be installed for that Python."
    )


def _setup_buttons(
    request: Request, study: str, missing: tuple[str, ...], stale: bool = False
) -> str:
    root = request.app.project.root
    blocks = []
    if "pytest.log" in missing:
        blocks.append(
            "<h2>pytest.log</h2><p>The button runs the test suite of the project and "
            f"writes its log to {html.esc(study)}/setup/pytest.log if the tests pass. "
            "The log must end with a line that counts only passed tests: a log of a "
            "suite that fails is not written, and the result shows its end. "
            f"{html.esc(_tests_where(root))}</p>"
            + (
                f'<p class="error">{html.esc(STALE_SENTENCE.format(study=study))}</p>'
                if stale
                else ""
            )
            + f'<pre class="log">{html.esc(shlex.join(setup_test_command(root)))}</pre>'
            + str(
                html.form(
                    guide.SETUP_HREF,
                    request.token,
                    '<input type="hidden" name="name" value="pytest.log">',
                    "Run the tests and write pytest.log",
                )
            )
        )
    if "model-sha256.txt" in missing:
        files = model_files()
        if files:
            options = "".join(
                f'<label><input type="radio" name="file" value="{html.esc(p)}"'
                f"{' checked' if len(files) == 1 else ''}> "
                f"{html.esc(p.parent.name)}/{html.esc(p.name)}</label><br>"
                for p in files
            )
            chooser = str(
                html.form(
                    guide.SETUP_HREF,
                    request.token,
                    '<input type="hidden" name="name" value="model-sha256.txt">'
                    + options,
                    "Hash the model file and write model-sha256.txt",
                )
            )
        else:
            chooser = (
                "<p>LM Studio holds no model file on this machine, so the page has "
                "nothing to hash.</p>"
            )
        blocks.append(
            "<h2>model-sha256.txt</h2><p>The button reads the chosen model file, which "
            "takes a while for a file of many gigabytes, and writes its SHA-256 and "
            f"its name to {html.esc(study)}/setup/model-sha256.txt. It writes nothing "
            "if the hash differs from the hash that the plan of the study names.</p>"
            + chooser
        )
    if blocks:  # the first button is the one highlighted control of the page
        blocks[0] = f'<div class="lead">{blocks[0]}</div>'
    return "".join(blocks)


def study_setup_page(request: Request) -> Response:
    """``GET /study/setup``: the files of the setup that are missing, each with the
    button that writes it."""
    app = request.app
    ui = studyplan.load_ui(app.project.root)
    if not ui.study:
        return problem(request, 409, SETUP_TITLE, NO_STUDY)
    missing = guide.missing_setup(app.project.root, ui.study_dir, ui.plan)
    back = f"<p>{html.link('/study', 'Back to the study')}</p>"
    if not missing:
        return render(
            request,
            SETUP_TITLE,
            "<p>Every file of the setup that the plan names is there.</p>" + back,
        )
    other = [n for n in missing if n not in studyplan.SETUP_FILES]
    body = (
        "<p>A file that is there is never written again. Nothing is committed: the "
        "commit of the machine part takes the files.</p>"
        + _setup_buttons(
            request,
            ui.study_dir,
            missing,
            guide.stale_log(app.project.root, ui.study_dir, ui.plan),
        )
        + (
            f"<p>No button writes {html.esc(', '.join(other))}: only the protocol says "
            "what such a file holds.</p>"
            if other
            else ""
        )
        + back
    )
    return render(request, SETUP_TITLE, body)


def post_study_setup(request: Request) -> Response:
    """``POST /study/setup``: write one file of the setup that is missing. The model
    file is one that `model_files` lists, never a path of the request."""
    app = request.app
    root = app.project.root
    ui = studyplan.load_ui(root)
    name = request.one("name")
    missing = guide.missing_setup(root, ui.study_dir, ui.plan) if ui.study else ()
    if name not in missing or name not in studyplan.SETUP_FILES:
        return problem(
            request,
            409,
            SETUP_TITLE,
            "The file is there, or the plan does not name it, or no button writes it. "
            "Nothing was written.",
        )
    chosen = None
    if name == "model-sha256.txt":
        chosen = next((p for p in model_files() if str(p) == request.one("file")), None)
        if chosen is None:
            return problem(
                request, 400, SETUP_TITLE,
                "Choose one of the model files that the page lists.",
            )  # fmt: skip
    inputs, work, command = _setup_work(
        root, app.store.directory, app.store.runner, ui, name, chosen
    )
    return start(
        request,
        "setup",
        f"write {name}",
        inputs,
        work,
        True,
        pass_job=True,
        argv=command,
    )


def _setup_work(
    root: Path, jobs: Path, runner: Runner, ui, name: str, model: Path | None
):
    """The inputs, the work and the command of the job that writes the file `name` of the
    setup: the hash of the model file `model` (no command), or the log of the test suite
    (the argument list of `setup_test_command`, run through `runner` so that a stop of the
    server ends it). The work gets the record of its job, whose
    directory below `jobs` holds the log until it is known to pass."""
    target = root / ui.study_dir / "setup" / name
    rel = f"{ui.study_dir}/setup/{name}"
    back = ({"text": "Back to the study", "href": "/study"},)
    retry = ({"text": "Back to the files of the setup", "href": guide.SETUP_HREF},)
    if model is not None:

        def hash_it(job: Job) -> Outcome:
            planned = (
                ui.plan.generator.model_sha256 if ui.plan and ui.plan.generator else ""
            )
            return freeze.write_model_hash(
                file_sha256(model), model, target, rel, planned, back, retry
            )

        return {"file": model.name}, hash_it, []

    command = setup_test_command(root)

    def run(job: Job) -> Outcome:
        scratch = jobs / job.id / name
        try:
            with scratch.open("wb") as stream:
                code = runner.run_child(command, root, stream, SETUP_TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return Outcome(
                "failed", "the test suite did not end",
                message=f"{exc}. Nothing was written.", next=retry,
            )  # fmt: skip
        log = scratch.read_text(encoding="utf-8", errors="replace")
        if code != 0 or not guide.passed_only(log):
            end = "\n".join(log.strip().splitlines()[-LOG_TAIL:]) or "no output"
            return Outcome(
                "failed", TESTS_FAILED,
                message=f"The test suite ended with the code {code}, and the "
                "log must end with a line that counts only passed tests. Nothing was "
                f"written to {rel}, so the setup is not done and no run may start. "
                "The whole log is in the directory of this job.",
                texts=({"title": "End of the log", "text": end[-4000:]},),
                next=retry,
            )  # fmt: skip
        if target.is_file() and not guide.stale_log(root, ui.study_dir, ui.plan):
            return Outcome(
                "failed", f"{rel} is there",
                message="A log that passes is never replaced. Nothing was written.",
                next=back,
            )  # fmt: skip
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(scratch, target)
        last = log.strip().splitlines()[-1]
        return Outcome(
            "ok",
            f"{rel} written",
            message=f"The test suite ended with the code {code}. The last "
            f"line of the log is: {last}. Nothing was committed.",
            next=back,
        )

    return {}, run, command


def study_commit_page(request: Request) -> Response:
    """``GET /study/commit``: the files of the machine part of the study that are not
    committed, with their hashes, and the button that commits them in one commit."""
    app = request.app
    root = app.project.root
    try:
        study, files = _study_plan(app)
    except ConfigurationError as exc:
        return problem(request, 400, "Commit the machine part of the study", str(exc))
    if not study:
        return problem(
            request,
            400,
            "Commit the machine part of the study",
            "No study directory is named on the setup page.",
        )
    if not files:
        body = (
            f"<p>Every file of the machine part of {html.esc(study)} is committed as it "
            f"is.</p><p>{html.link('/study', 'Back to the study')}</p>"
        )
        return render(request, "Commit the machine part of the study", body)
    try:
        plan = commit.plan_files(root, files, STUDY_MESSAGE)
    except ConfigurationError as exc:
        return problem(request, 400, "Commit the machine part of the study", str(exc))
    body = (
        f'<p class="note">{html.esc(STUDY_NOTE)}</p>'
        f"<p>{html.counted(len(files), 'file')} of {html.esc(study)} {'is' if len(files) == 1 else 'are'} new or changed.</p>"
        + commit.commit_block(request, plan, "/study/commit", root)
    )
    return render(request, "Commit the machine part of the study", body)


def post_study_commit(request: Request) -> Response:
    """``POST /study/commit``: commit the files that the page showed; a job of its own."""
    app = request.app
    root = app.project.root
    try:
        study, files = _study_plan(app)
    except ConfigurationError as exc:
        return problem(request, 400, "Commit the machine part of the study", str(exc))
    if not files:
        return problem(
            request,
            404,
            "Commit the machine part of the study",
            "There is nothing to commit.",
        )
    return commit.commit_job(
        request,
        "Commit the machine part of the study",
        {"study": study, "files": str(len(files))},
        lambda digest: commit.run_files(root, files, STUDY_MESSAGE, digest),
    )


CANDIDATES = "The candidates of the controls"
"""The title of the page that makes the candidates of the controls with a source."""


def _made_candidates(app: App):
    """The spec, the study directory and the controls whose candidate the interface makes."""
    root = app.project.root
    loaded = load(root)
    if loaded.spec is None:
        raise ConfigurationError("The records of the project cannot be read.")
    ui = studyplan.load_ui(root)
    study = ui.study_dir
    if not study or ui.plan is None:
        raise ConfigurationError(
            "The setup page names no study directory, or regen/ui.toml has no plan."
        )
    facts = studyfacts.study_facts(
        studyfacts.find_results(root, study), study, root, ui.plan
    )
    missing = guide.missing_candidates(root, study, ui.plan, facts.controls)
    return loaded.spec, study, [c for c in missing if c.source]


def study_candidates_page(request: Request) -> Response:
    """``GET /study/candidates``: each candidate that the plan names a source for and
    that is not there, with its text, and the button that writes the files."""
    app = request.app
    root = app.project.root
    try:
        spec, study, made = _made_candidates(app)
        texts = [(c, guide.candidate_text(root, spec, c)) for c in made]
    except ConfigurationError as exc:
        return problem(request, 400, CANDIDATES, str(exc))
    back = f"<p>{html.link('/study', 'Back to the study')}</p>"
    if not texts:
        return render(
            request,
            CANDIDATES,
            "<p>No candidate that the plan names a source for is missing.</p>" + back,
        )
    note = (
        "This page shows each file before it is written. Nothing is written before "
        f"the button is pressed. {guide.KEPT_NOTE}"
    )
    blocks = [f'<p class="note">{html.esc(note)}</p>']
    for control, text in texts:
        count = len(text.splitlines())
        blocks.append(
            f"<h2>{html.esc(guide.candidate_file(study, control))}</h2>"
            f"<p>{html.esc(guide.source_words(control))}, {count} "
            f"{'line' if count == 1 else 'lines'}. "
            f"Expected: {html.esc(control.expected)}.</p>"
            f'<pre class="log">{html.esc(text)}</pre>'
        )
    label = "Write the file" if len(texts) == 1 else f"Write the {len(texts)} files"
    blocks.append(str(html.form(guide.CANDIDATES_HREF, request.token, "", label)))
    return render(request, CANDIDATES, "".join(blocks) + back)


def post_study_candidates(request: Request) -> Response:
    """``POST /study/candidates``: write the files that the page showed, then the study."""
    app = request.app
    try:
        spec, study, made = _made_candidates(app)
        if not made:
            return problem(request, 404, CANDIDATES, "No candidate is missing.")
        guide.write_candidates(app.project.root, spec, study, made)
    except ConfigurationError as exc:
        return problem(request, 400, CANDIDATES, str(exc))
    return redirect("/study")


# --- jobs ------------------------------------------------------------------------


def _job_row(job: Job) -> list[object]:
    return [
        html.link(
            f"/jobs/{job.id}" + ("?stay=1" if freeze_pages.leads_back(job) else ""),
            job.id,
        ),
        job.kind,
        job.title,
        job.started,
        html.badge(job.exit_class, job.exit_class),
        len(job.files),
    ]


def jobs_page(request: Request) -> Response:
    """``GET /jobs``: every job, newest first."""
    jobs = request.app.store.all()
    if jobs:
        body = html.table(
            ["job", "kind", "title", "started", "state", "files"],
            [_job_row(job) for job in jobs],
        )
    else:
        body = html.Html("<p>No action has run yet.</p>")
    return render(request, "History", body)


def _result_cell(value: object, root: Path) -> object:
    if isinstance(value, dict) and "path" in value:
        return html.editor_link(
            root / str(value["path"]), value.get("line"), str(value["path"])
        )
    return value


PUSH_FIRST = (
    "The commit is made, and the upstream does not hold it yet. The button sends it, with "
    "every other commit that the upstream lacks."
)
"""What the page of a commit says above its push button while the upstream lacks it."""


COMMIT_JOBS = ("commit", "review-commit", "review-submit", "freeze")
"""The jobs that make a commit and then lead to its push."""


def _committed(job: Job) -> bool:
    """Whether `job` made a commit: a commit job that ended ``ok``, or a submission that
    committed and then failed to push (it lists the files of its commit)."""
    if job.kind not in COMMIT_JOBS:
        return False
    return job.exit_class == "ok" or (
        job.kind == "review-submit" and job.exit_class == "failed" and bool(job.files)
    )


PUSH_AGAIN = (
    "The commit is made, and the push did not go through, so the upstream does not hold "
    "the commit yet. The button tries the push again."
)
"""What the page of a submission whose push failed says above its button."""


def _push_lead(request: Request, job: Job, again: bool = False) -> str:
    """The block "Next: push this commit" for the page of a commit that the upstream lacks,
    with the push button in it, so that one control of the page is the next one; ``""`` if
    nothing is to push. With `again` the page is that of a push that failed, and the
    block offers the push once more.

    A branch without an upstream has no such block: nothing waits for a push there, and
    `_publish_option` offers the publication quietly. The push of a freeze is always that
    quiet block, because the study goes on before the tag and the branch are on a remote.
    """
    if job.kind == "freeze" or not _committed(job):
        return ""
    root = request.app.project.root
    try:
        if commit.plan_push(root).count == 0:
            return ""
    except ConfigurationError:
        return ""  # no upstream: the study goes on without a push
    again = again or (job.kind == "review-submit" and job.exit_class == "failed")
    return (
        '<div class="lead"><h2>Next: push this commit</h2>'
        f'<p class="note">{html.esc(guide.WHO["browser"])}</p>'
        f"<p>{html.esc(PUSH_AGAIN if again else PUSH_FIRST)}</p>"
        + commit.push_block(
            request, f"/push/{job.id}", "Push again" if again else "Push"
        )
        + "</div>"
    )


def _publish_option(request: Request, job: Job) -> str:
    """The quiet block "Optional: publish the branch" of the result of a freeze or of a
    rating that committed on a branch without an upstream, and again on the page of a push
    of such a commit that failed; ``""`` where there is nothing to offer. It is never a
    lead: the highlighted control of the page is the link back to the study. The page of a commit button
    has its push block in the section "Push" and needs none."""
    if job.kind == "push" and job.exit_class == "failed":
        origin = request.app.store.get(str(job.inputs.get("job", "")))
        return "" if origin is None else _publication_of(request, origin)
    if job.kind in ("freeze", "review-submit"):
        return _publication_of(request, job)
    return ""


def _publication_of(request: Request, committed: Job) -> str:
    """The block of `_publish_option` for the commit job `committed`."""
    if not _committed(committed):
        return ""
    if committed.kind == "freeze":
        return freeze_pages.push_option(request, committed)
    return commit.publish_option(request, f"/push/{committed.id}")


def _push_again(request: Request, job: Job) -> str:
    """The block of the page of a push that failed: the push once more, as its one
    control, for the commit that the push belonged to; ``""`` if that commit is not known.
    """
    origin = request.app.store.get(str(job.inputs.get("job", "")))
    if origin is None or not _committed(origin):
        return ""
    return _push_lead(request, origin, again=True)


def _commit_section(request: Request, job: Job, states: dict[str, str]) -> str:
    root = request.app.project.root
    if job.kind in ("commit", "review-commit") and job.exit_class == "ok":
        return "<h2>Push</h2>" + commit.push_block(request, f"/push/{job.id}")
    if job.kind == "review-submit":
        return ""  # its page leads to the push itself, or there is none to make
    if not job.files or commit.message_for(job) is None:
        return ""
    if all(states[f] == "clean" for f in job.files):
        return "<h2>Commit</h2><p>The files are committed as they are.</p>"
    if _of_study(root, job):
        try:
            _study_plan(request.app)
            way = (
                f"<p>{html.link('/study/commit', 'The commit of the machine part')} "
                "takes this result with the others.</p>"
            )
        except ConfigurationError:
            way = (
                "<p>The commit of the machine part takes this result with the others, "
                "after the reproduction. The page Study leads there.</p>"
            )
        return f'<h2>Commit</h2><p class="note">{html.esc(STUDY_RESULT)}</p>{way}'
    try:
        plan = commit.plan_commit(root, job)
    except ConfigurationError as exc:
        return f'<h2>Commit</h2><p class="error">{html.esc(exc)}</p>'
    return "<h2>Commit</h2>" + commit.commit_block(
        request, plan, f"/commit/{job.id}", root
    )


STUDY_RESULT = (
    "This result belongs to the machine part of the study, which is committed once, "
    "after the reproduction. A commit of this result alone would move HEAD, and a "
    "result that follows would name another base commit, which babregen report lists "
    "as a deviation."
)
"""What the page of a result of the study says in the place of a commit button."""


def _of_study(root: Path, job: Job) -> bool:
    """Whether `job` wrote a result of the machine part of the study (decision D4)."""
    study = studyplan.load_ui(root).study_dir
    return (
        bool(study)
        and job.kind in ("mutate", "score", "run", "rescore")
        and any(name.startswith(study + "/") for name in job.files)
    )


def _git_cell(state: str) -> html.Html:
    """The cell "git" of a file of a job: the state, and for a file that git ignores the
    note that no commit is meant for it."""
    badge = state_badge(state)
    if state == "ignored":
        return html.Html(f"{badge} {html.esc(IGNORED_NOTE)}")
    return badge


def _elapsed(job: Job) -> str:
    """How long the job has run, or ran, as ``1 min 12 s``."""
    form = "%Y-%m-%dT%H:%M:%SZ"
    start = datetime.strptime(job.started, form).replace(tzinfo=UTC)
    end = (
        datetime.strptime(job.ended, form).replace(tzinfo=UTC)
        if job.ended
        else datetime.now(UTC)
    )
    seconds = max(0, int((end - start).total_seconds()))
    return f"{seconds // 60} min {seconds % 60} s" if seconds >= 60 else f"{seconds} s"


def _mutants_planned(root: Path, job: Job) -> int | None:
    """How many mutants the mutation analysis of `job` plants: the mutants of the module
    of its unit as the file is now, at most the limit of the job. ``None`` if the records,
    the unit or the module cannot be read; the page then gives the count without a total.
    """
    spec = load(root).spec
    try:
        if spec is None:
            return None
        unit = resolve_unit(spec, str(job.inputs.get("unit", "")))
        source = (root / unit.path).read_text(encoding="utf-8")
        planned = len(generate_mutants(source))
        limit = int(str(job.inputs.get("max") or planned))
    except (SpecError, OSError, ValueError, SyntaxError):
        return None
    return min(planned, limit)


def _process_section(request: Request, job: Job) -> str:
    """The command line, the progress, the end of the log and the cancel button of a long job."""
    if not job.argv:
        return ""
    runner = request.app.store.runner
    blocks = [
        f'<h2>Command</h2><pre class="log">{html.esc(shlex.join(job.argv))}</pre>'
    ]
    if not (request.app.store.directory / job.id / "stdout.log").exists():
        return blocks[0]  # a job of the server itself: it kept no log of the process
    if job.kind == "mutate":
        done = sum(
            1
            for x in runner.tail(job.id, 100000, 1 << 20).splitlines()
            if re.match(r"M[0-9]+ ", x)
        )
        total = _mutants_planned(request.app.project.root, job)
        if total is not None and total >= done:
            blocks.append(f"<p>{done} of {html.counted(total, 'mutant')} done.</p>")
        else:
            blocks.append(f"<p>{html.counted(done, 'mutant')} done.</p>")
    shown = runner.tail(job.id)
    if job.kind in (*PREPARE_JOBS, "improve-prepare"):
        # babregen ends with a command of the terminal; the result says what to press
        lines = shown.splitlines(keepends=True)
        shown = "".join(x for x in lines if not x.startswith("next: "))
    blocks.append(f'<h2>Log</h2><pre class="log">{html.esc(shown)}</pre>')
    if job.running:
        blocks.append(html.form(f"/jobs/{job.id}/cancel", request.token, "", "Cancel"))
    return "".join(blocks)


NOT_ENDED = (
    "This command did not end with a result. What it had written stays where it is, "
    "and nothing of it is taken back. To go on, start the step again: its form opens "
    "with the same values."
)
"""What the page of a long job says that was cancelled, interrupted or failed."""


def _again(job: Job) -> dict[str, str] | None:
    """The link that starts the step of a long job again, for a job that was cancelled,
    interrupted or failed: the form of the step, filled with the values of the job."""
    if job.exit_class not in ("cancelled", "interrupted", "failed"):
        return None
    step = steps.STEPS.get(job.kind)
    if step is None or step.plan is None:
        return None
    names = {f.name for f in step.fields}
    given = {
        k: "on" if v is True else str(v)
        for k, v in job.inputs.items()
        if k in names and isinstance(v, str | int) and v is not False
    }
    address = f"/step/{job.kind}" + ("?" + urlencode(given) if given else "")
    return {"text": f"Start this step again: {step.title}", "href": address}


def _result_lead(result: dict | None) -> str:
    """The block "Next" of a result whose way on is one link with words of its own, such
    as the built page of a gate: the link is the highlighted control of the page."""
    for item in (result or {}).get("next", []):
        if isinstance(item, dict) and item.get("lead"):
            go = str(
                html.link(
                    str(item.get("href", "")),
                    item.get("text", ""),
                    new_tab=bool(item.get("new_tab")),
                )
            )
            return (
                f'<div class="lead"><h2>Next: {html.esc(_lower(item.get("text", "")))}'
                f'</h2><p class="note">{html.esc(guide.WHO["browser"])}</p>'
                f"<p>{html.esc(item['lead'])}</p>"
                f"<p>{go.replace('<a ', '<a class="go" ', 1)}</p></div>"
            )
    return ""


def _lower(text: object) -> str:
    """`text` with a small first letter, to follow "Next: "."""
    said = str(text)
    return said[:1].lower() + said[1:]


def _in_part_html(job: Job, st: state.StudyState | None) -> str:
    """The words of a job that a part took: which part and which step it is; ``""`` for a
    job that no part took. A step of a change names the change and its place in the plan
    of `st`."""
    n = job.inputs.get("part")
    if not isinstance(n, int) or not 1 <= n <= len(parts.PARTS):
        return ""
    part = parts.PARTS[n - 1]
    step = str(job.inputs.get("step", ""))
    name = job.inputs.get("change")
    planned = [c.name for c in st.ui.plan.changes] if st and st.ui.plan else []
    change = (
        f"{name} ({planned.index(name) + 1} of {len(planned)})"
        if name in planned
        else ""
    )
    title = f": {part.title_of(step)}" if part.title_of(step) else ""
    return html.esc(
        f"Part {n} of {len(parts.PARTS)}: {part.name}"
        f"{_place(n - 1, step, change)}{title}."
    )


def job_page(request: Request) -> Response:
    """``GET /jobs/<id>``: the progress or the result of one job, and its commit button."""
    app = request.app
    root = app.project.root
    job = app.store.get(request.groups[0])
    if job is None:
        return problem(request, 404, "Not found", "There is no such job.")
    if freeze_pages.leads_back(job) and "stay" not in request.query:
        return redirect("/")  # the setup page says what the press did
    facts = [
        ("job", job.id),
        ("kind", job.kind),
        ("started", job.started),
        ("ended", job.ended or "still running"),
        ("elapsed", _elapsed(job)),
        ("state", html.badge(job.exit_class, job.exit_class)),
        ("summary", job.summary),
    ]
    if job.kind in PREPARE_JOBS:
        # how long the preparation took grows with the number of drawn items
        facts = [fact for fact in facts if fact[0] not in ("ended", "elapsed")]
        if job.running:
            facts.insert(3, ("ended", "still running"))
    blocks = [
        '<dl class="facts">'
        + "".join(f"<dt>{html.esc(k)}</dt><dd>{html.cell(v)}</dd>" for k, v in facts)
        + "</dl>"
    ]
    back = None if job.running else _back_to_study(request, job)
    push = "" if job.running or not back else _push_lead(request, job)
    if not push and job.kind == "push" and job.exit_class == "failed":
        push = _push_again(request, job)
    lead = "" if job.running else _result_lead(app.store.result(job.id))
    approval = freeze_pages.approval_lead(request, job)
    if job.inputs.get("phase") != "preview" and ("part" in job.inputs or back):
        # a preview has one control, its Start button: a link back above it led in a loop.
        # The link back is the highlighted control of a result that has none of its own:
        # no push that waits, no approval, no page of a gate to open.
        own = bool(push or approval or lead)
        blocks.append(_study_line(request, job, go=bool(back) and not own))
    if not job.running and (job.kind == "report" or job.title == REPORT_COMMIT):
        st = state.of_request(request)
        blocks.append(_report_line(app, st.ui.study_dir if st else ""))
    if push:
        # a push that waits for an upstream is the one highlighted control of the page
        blocks.append(push)
    elif approval:
        # the approval of the agents is typed on the terminal: it is the lead, and it has
        # no control
        blocks.append(approval)
    if not job.running:
        blocks.append(_publish_option(request, job))
    if job.kind == "push" and not job.running:
        blocks.append(freeze_pages.approval_notice(root))
    blocks.append(lead)
    shown = [
        (k, ", ".join(v) if isinstance(v, list) else str(v))
        for k, v in job.inputs.items()
    ]
    if shown:
        blocks.append(
            "<h2>Inputs</h2>"
            + html.table(["name", "value"], [[k, v[:200]] for k, v in shown])
        )
    blocks.append(_process_section(request, job))
    result = app.store.result(job.id) if not job.running else None
    if result:
        if result.get("message"):
            blocks.append(f"<p>{html.esc(result['message'])}</p>")
        for table in result.get("tables", []):
            rows = [
                [_result_cell(c, root) for c in row] for row in table.get("rows", [])
            ]
            blocks.append(f"<h2>{html.esc(table.get('title', ''))}</h2>")
            blocks.append(html.table(table.get("headers", []), rows))
        for block in result.get("texts", []):
            blocks.append(f"<h2>{html.esc(block.get('title', ''))}</h2>")
            blocks.append(f'<pre class="log">{html.esc(block.get("text", ""))}</pre>')
        follow = result.get("form") or {}
        name = str(follow.get("action", "")).removeprefix("/step/")
        if name in steps.STEPS and follow.get("action", "").startswith("/step/"):
            hidden = "".join(
                f'<input type="hidden" name="{html.esc(k)}" value="{html.esc(x)}">'
                for k, x in steps.hidden_fields(follow.get("fields", {}))
            )
            blocks.append(
                html.form(
                    follow["action"],
                    request.token,
                    hidden,
                    str(follow.get("button", "Go")),
                )
            )
    states = shown_states(app, job.files)  # one or two git calls for the page
    if job.files:
        rows = [
            [html.editor_link(root / n, text=n), _git_cell(states[n])]
            for n in job.files
        ]
        blocks.append("<h2>Files written</h2>" + html.table(["file", "git"], rows))
    if not job.running and not push:
        blocks.append(_commit_section(request, job, states))
    if not job.running:
        after = [i for i in (result or {}).get("next", []) if isinstance(i, dict)]
        again = _again(job)
        if again:
            blocks.append(f"<p>{html.esc(NOT_ENDED)}</p>")
            after.insert(0, again)
        if back:
            # the link that names the next action takes the place of a bare one
            after = [i for i in after if i.get("href") != back["href"]]
            after.insert(0, back)
        if not any(i.get("href") == "/study" for i in after):
            after.append({"text": "Back to the study", "href": "/study"})
        links = "".join(
            "<li>"
            + str(
                html.link(
                    str(i.get("href", "")),
                    i.get("text", ""),
                    new_tab=bool(i.get("new_tab")),
                )
            )
            + "</li>"
            for i in after
        )
        blocks.append(f"<h2>Next</h2><ul>{links}</ul>")
    # the page of an ended job reloads while the chain is on: its line names the step
    # that runs now
    reloads = 3 if job.running else 5 if app.chain is not None and back else 0
    return render(request, job.title, "".join(blocks), refresh=reloads)


# --- the model files of the setup ------------------------------------------------


def model_files() -> tuple[Path, ...]:
    """The model files of the model server on this machine, for the hash of one of them."""
    return _model_files()


# --- steps, commit and push -----------------------------------------------------


def _step(request: Request) -> tuple[steps.Step, steps.Context] | Response:
    step = steps.STEPS.get(request.groups[0])
    if step is None:
        return problem(request, 404, "Not found", "There is no such step.")
    root = request.app.project.root
    spec = load(root).spec
    if spec is None and step.needs_spec:
        return problem(
            request, 400, step.title, "The records do not load; see the setup page."
        )
    ui = studyplan.load_ui(root)
    try:
        machine = config.load_machine(request.app.project.state_dir)
    except ConfigurationError as exc:
        if step.name == "run":  # the one step that reads the endpoint of this machine
            project = request.app.project
            return problem(
                request, 400, step.title,
                f"{plain(exc, project.root, project.state_dir)} Correct the file in a "
                "terminal, or remove it: the defaults are then used.",
            )  # fmt: skip
        machine = config.MachineConfig()
    return step, steps.Context(root, spec, machine, ui.protocol, ui.study_dir, ui.plan)


def step_page(request: Request) -> Response:
    """``GET /step/<name>``: the form of a step; a query may preselect a listed unit."""
    found = _step(request)
    if isinstance(found, Response):
        return found
    step, context = found
    chosen = {k: v[0] for k, v in request.query.items() if v}
    chosen = {**steps.plan_defaults(step, context), **chosen}
    if step.refuses and (reason := step.refuses(context, chosen)):
        return problem(request, 409, step.title, reason)
    return render(
        request,
        step.title,
        steps.form_html(step, context, request.token, chosen),
    )


def server_ready(context: steps.Context) -> tuple[str, ...]:
    """What the model server says against the plan, before a run starts; empty if the
    run may start. The model and the context length are those of ``[plan.generator]``,
    the address is the endpoint of this machine. See `babregen_slm.preflight.ready`."""
    if gap := generator_gap(context.plan):
        return (gap,)
    made = context.generator
    assert made is not None  # `generator_gap` found it
    return ready(
        made.model,
        int(made.context_length or 0),
        context.machine.local.endpoint or config.DEFAULT_ENDPOINT,
    )


def job_title(step: steps.Step, context: steps.Context, values: dict) -> str:
    """The title of the job of a long step. A run of a study is named with its place in
    the plan, "Run 12 of 41: unit, seed 3", so that the bar and the page of the job say
    which run it is."""
    if step.name != "run" or not context.study:
        return step.title
    if values.get("canary"):
        return "Canary"
    unit, seed, plan = (
        str(values.get("unit", "")),
        str(values.get("seed", "")),
        context.plan,
    )
    said = f"{unit}, seed {seed}"
    if plan is None:
        return f"Run: {said}"
    total = plan.planned
    if values.get("again"):
        places = [(u, str(s)) for u, s in plan.repetitions]
        if (unit, seed) in places:
            at = len(plan.runs) + places.index((unit, seed)) + 1
            return f"Run {at} of {total}: the repetition of {said}"
        return f"Run: the repetition of {said}"
    places = [(u, str(s)) for u, s in plan.runs]
    if (unit, seed) in places:
        return f"Run {places.index((unit, seed)) + 1} of {total}: {said}"
    return f"Run: {said}"


NOT_STARTED = (
    "The run was not started. No run directory was made, so no try of the study is "
    "used."
)


def _long(
    request: Request,
    step: steps.Step,
    context: steps.Context,
    values: dict,
    inputs: dict,
):
    """The two requests of a long step: the preview of its command line, then the start."""
    make = step.plan
    assert make is not None  # only a long step comes here
    missing = step.blockers(context) if step.blockers else []
    if missing:
        return problem(request, 400, step.title, "Missing: " + "; ".join(missing))
    try:
        plan = make(context, values)
    except (ConfigurationError, SpecError, ValueError) as exc:
        return problem(request, 400, step.title, str(exc))
    if inputs["phase"] == "preview":
        work = lambda: steps.preview(step, plan, values)
        return start(request, step.name, step.title, inputs, work)
    if request.one("argv_sha256") != plan.digest:
        return problem(
            request,
            400,
            step.title,
            "The command line differs from the one that the page showed, so nothing "
            "was started. Load the page Study again, or preview the step again: the "
            "page then shows the command line as it is now.",
        )
    if step.name == "run":  # the one step that asks the model server
        against = server_ready(context)
        if against:
            return problem(
                request,
                409,
                step.title,
                f"{NOT_STARTED} {' '.join(against)} Then start the run again.",
            )
    if plan.out:
        inputs = {**inputs, "out": plan.out}
    try:
        job = request.app.store.runner.start(
            step.name,
            job_title(step, context, values),
            inputs,
            list(plan.argv),
            context.root,
            plan.collect(),
            timeout=plan.timeout,
            results=plan.results,
        )
    except Busy as exc:
        return busy(request, exc)
    return redirect(f"/jobs/{job.id}")


def post_step(request: Request) -> Response:
    """``POST /step/<name>``: run the step as a job, show the preview of a writer or of a
    long step, or start a long step."""
    found = _step(request)
    if isinstance(found, Response):
        return found
    step, context = found
    phases = ("preview", "write") if step.writes else ("preview", "start")
    phase = request.one("phase") if (step.writes or step.plan) else "run"
    if phase not in (*phases, "run") or (phase == "run" and (step.writes or step.plan)):
        return problem(request, 400, step.title, "Unknown phase.")
    try:
        values = steps.read_values(step, context, dict(request.form))
    except ValueError as exc:
        return problem(request, 400, step.title, str(exc))
    inputs = {
        **{k: v for k, v in values.items() if v not in ("", False)},
        "phase": phase,
    }
    if step.refuses and (reason := step.refuses(context, values)):
        return problem(request, 409, step.title, reason)
    if step.plan:
        return _long(request, step, context, values, inputs)
    writes = (step.writes and phase == "write") or bool(
        values.get("save") or values.get("write")
    )
    work = lambda: step.run(context, values, phase)
    return start(request, step.name, step.title, inputs, work, writes)


def post_cancel(request: Request) -> Response:
    """``POST /jobs/<id>/cancel``: stop the running long job."""
    if not request.app.store.runner.cancel(request.groups[0]):
        return busy(request, Busy("This job is not running."))
    return redirect(f"/jobs/{request.groups[0]}")


def post_commit(request: Request) -> Response:
    """``POST /commit/<job-id>``: commit the files of the job; a job of its own."""
    root = request.app.project.root
    job = request.app.store.get(request.groups[0])
    if job is None or commit.message_for(job) is None:
        return problem(
            request, 404, "Not found", "There is nothing to commit for this job."
        )
    if _of_study(root, job):
        return problem(request, 409, f"Commit the files of {job.id}", STUDY_RESULT)
    return commit.commit_job(
        request,
        f"Commit the files of {job.id}",
        {"job": job.id},
        lambda digest: commit.run_commit(root, job, digest),
    )


def post_push(request: Request) -> Response:
    """``POST /push/<job-id>``: push the branch to its upstream; a job of its own."""
    job = request.app.store.get(request.groups[0])
    if job is None or not _committed(job):
        return problem(
            request, 404, "Not found", "There is no commit job with this id."
        )
    if job.kind == "freeze":
        return freeze_pages.push_press(request, job)
    return commit.push_job(request, f"Push after {job.id}", {"job": job.id})


# --- static ----------------------------------------------------------------------


def style_sheet(request: Request) -> Response:
    """``GET /static/style.css``: the style sheet of the review pages plus the rules of
    the interface."""
    return Response(200, html.stylesheet().encode("utf-8"), "text/css; charset=utf-8")


def script(request: Request) -> Response:
    """``GET /static/ui.js``: the script of the interface."""
    return Response(200, html.SCRIPT.encode("utf-8"), "text/javascript; charset=utf-8")


def _route(method: str, pattern: str, handler: Handler) -> Route:
    return Route(method, re.compile(pattern), handler)


ROUTES: tuple[Route, ...] = (
    _route("GET", r"/", setup_page),
    _route("GET", r"/jobs", jobs_page),
    _route("GET", rf"/jobs/({JOB_ID.pattern})", job_page),
    _route("POST", r"/project", post_project),
    _route("POST", r"/freeze/hash", post_freeze_hash),
    _route("GET", r"/study", study_page),
    _route("POST", r"/study/part", post_part),
    _route("POST", r"/study/chain", post_chain),
    _route("POST", r"/stop", post_stop),
    _route("GET", r"/study/next", study_next_page),
    _route("GET", r"/study/report\.html", report_page),
    _route("GET", r"/study/setup", study_setup_page),
    _route("POST", r"/study/setup", post_study_setup),
    _route("GET", r"/study/home", study_home_page),
    _route("POST", r"/study/home", post_study_home),
    _route("GET", r"/study/commit", study_commit_page),
    _route("POST", r"/study/commit", post_study_commit),
    _route("GET", r"/study/candidates", study_candidates_page),
    _route("POST", r"/study/candidates", post_study_candidates),
    _route("GET", r"/step/([a-z-]+)", step_page),
    _route("POST", r"/step/([a-z-]+)", post_step),
    _route("POST", rf"/jobs/({JOB_ID.pattern})/cancel", post_cancel),
    _route("POST", rf"/commit/({JOB_ID.pattern})", post_commit),
    _route("POST", rf"/push/({JOB_ID.pattern})", post_push),
    _route("GET", r"/static/style\.css", style_sheet),
    _route("GET", r"/static/ui\.js", script),
    *freeze_pages.ROUTES,
    *review_pages.ROUTES,
    *coach_pages.ROUTES,
    *pi_pages.ROUTES,
)
"""The fixed table of the interface. Nothing else is answered."""


def resolve(method: str, path: str) -> tuple[Route, tuple[str, ...]] | list[str] | None:
    """Find the route for a request.

    Args:
        method: The HTTP method.
        path: The path as sent, without the query. It is matched as it is, never
            decoded and never joined to a directory.

    Returns:
        The route and the captured groups; a list of the methods that this path allows
        if it exists for another method; ``None`` if no route has this path.

    """
    allowed = []
    for route in ROUTES:
        match = route.pattern.fullmatch(path)
        if match is None:
            continue
        if route.method == method:
            return route, match.groups()
        allowed.append(route.method)
    return allowed or None
