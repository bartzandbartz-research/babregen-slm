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
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode

from babregen import studyfacts, studyplan
from babregen._tools import ConfigurationError
from babregen.spec import SpecError

from babregen_slm.lmstudio import LmStudioClient, LmStudioError, file_sha256
from babregen_slm.lmstudio import model_files as _model_files
from babregen_slm.preflight import ready
from babregen_slm.ui import (
    coach_pages,
    commit,
    config,
    guide,
    html,
    review_pages,
    sections,
    status,
    steps,
)
from babregen_slm.ui.jobs import HIDDEN_LOG_KINDS, JOB_ID, Busy, Job, Outcome
from babregen_slm.ui.project import below_project, load, packages, plain
from babregen_slm.ui.web import (
    App,
    Handler,
    Request,
    Response,
    Route,
    bar,
    busy,
    file_states,
    problem,
    redirect,
    render,
    start,
    state_badge,
    unreadable,
)

__all__ = ["NOT_ENDED", "NO_STUDY", "ROUTES", "resolve", "unit_rows"]


# --- start page and pilots -------------------------------------------------------


def start_page(request: Request) -> Response:
    """``GET /``: the project and its package directories as check boxes."""
    app = request.app
    loaded = load(app.project.root)
    chosen = studyplan.load_ui(app.project.root).pilots
    root = app.project.root
    if loaded.spec is None:
        return render(request, "Start", unreadable(request, loaded))
    spec = loaded.spec
    found = packages(spec)
    rows = []
    for package in found:
        box = html.Html(
            f'<input type="checkbox" name="pilot" value="{html.esc(package.name)}"'
            f"{' checked' if package.name in chosen else ''}>"
        )
        modules = ", ".join(m.rsplit(".", 1)[-1] for m in package.modules) or "none"
        rows.append(
            [
                box,
                package.name,
                package.path,
                f"{len(package.modules)} modules: {modules}",
                f"{len(package.recorded)} unit records",
            ]
        )
    if found:
        fields = html.table(["", "package", "directory", "modules", "records"], rows)
        choice = html.form("/pilots", request.token, fields, "Save and continue")
    else:
        choice = html.Html(
            "<p>The directory of the package "
            f"<code>{html.esc(spec.architecture.package)}</code> was not found below "
            f"<code>{html.esc(spec.architecture.source_dir)}</code>.</p>"
        )
    body = (
        f"<p>Project <strong>{html.esc(app.project.name)}</strong> "
        f"(regen/architecture.toml found, package "
        f'"{html.esc(spec.architecture.package)}"; '
        f"{html.editor_link(root / 'regen' / 'architecture.toml', text='open')})</p>"
        "<h2>Where is babregen applied?</h2>"
        '<p class="note">A pilot is a package directory whose modules become units. '
        "Tick the directories; nothing is chosen for you.</p>"
        f"{choice}"
        f"{_study_form(request, spec, studyplan.load_ui(root))}"
    )
    return render(request, "Start", body)


def _study_form(request: Request, spec, ui: studyplan.UiConfig) -> str:
    """The form of the two keys of ``regen/ui.toml`` that belong to a study: the protocol
    record and the study directory."""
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
        f"Write one with {html.link('/step/new-decision', 'new-decision')}.</span></label>"
        '<label class="text">Study directory'
        f'<input type="text" name="study" value="{html.esc(ui.study)}" placeholder="study">'
        '<span class="note">A name below regen/runs/, such as study. With it the steps '
        "score, mutate, local, rescore and the starts of the gate and of the coding write "
        "into this directory, in the places that babregen report reads. Empty: no study, "
        f"and each step chooses a dated name. {html.esc(state)}</span></label>"
    )
    return (
        "<h2>The protocol and the study directory</h2>"
        '<p class="note">A study is the controls, the mutation analysis, the canary, the '
        "runs and their reproduction under one protocol record. Both values are kept in "
        "regen/ui.toml, which is committed.</p>"
        + html.form("/project", request.token, fields, "Save")
    )


def post_project(request: Request) -> Response:
    """``POST /project``: a job that writes the protocol and the study directory to
    ``regen/ui.toml``; the pilots are kept."""
    app = request.app
    root = app.project.root
    loaded = load(root)
    if loaded.spec is None:
        return problem(request, 400, "Study", loaded.problem)
    current = studyplan.load_ui(root)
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
            next=({"text": "Open the overview", "href": "/overview"},),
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
"""What a job of the start page says of ``regen/ui.toml``. A save that changes nothing
does not write the file, which may be written by hand and is frozen with a study."""


def _pilots_job(app: App, pilots: tuple[str, ...]) -> Callable[[], Outcome]:
    def work() -> Outcome:
        current = studyplan.load_ui(app.project.root)
        wanted = replace(current, pilots=pilots)
        same = studyplan.ui_unchanged(app.project.root, wanted)
        path = studyplan.write_ui(app.project.root, wanted)
        relative = path.relative_to(app.project.root).as_posix()
        study = (
            ""
            if wanted.study
            else ' No study directory is named yet: the form "Study" of the start '
            "page has a button of its own."
        )
        return Outcome(
            "ok",
            f"{len(pilots)} pilots chosen",
            message=(UNCHANGED if same else WRITTEN).format(file=relative) + study,
            files=(relative,),
            next=({"text": "Open the overview", "href": "/overview"},),
        )

    return work


def post_pilots(request: Request) -> Response:
    """``POST /pilots``: a job that writes ``regen/ui.toml``."""
    app = request.app
    loaded = load(app.project.root)
    if loaded.spec is None:
        return problem(request, 400, "Pilots", loaded.problem)
    listed = {package.name for package in packages(loaded.spec)}
    posted = tuple(dict.fromkeys(request.form.get("pilot", [])))
    if not posted:
        return problem(request, 400, "Pilots", "Choose at least one package directory.")
    unknown = [name for name in posted if name not in listed]
    if unknown:
        return problem(
            request, 400, "Pilots", "These are not package directories of the list."
        )
    ordered = tuple(name for name in sorted(listed) if name in posted)
    return start(
        request,
        "pilots",
        "Choose the pilots",
        {"pilots": list(ordered)},
        _pilots_job(app, ordered),
        True,
    )


# --- overview --------------------------------------------------------------------


OVERVIEW_REFRESH = 10
"""Seconds after which the overview reloads itself while a gate waits for the operator."""


def _step_address(step: str, unit: str) -> str:
    """The address of a step page with the unit of the row chosen in its form."""
    key = "module" if step == "new-unit" else "unit"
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
        if row.hint:
            said = f" <code>{html.esc(row.command)}</code>" if row.command else ""
            text += f"<br>{html.esc(row.hint)}{said}"
        elif row.review:
            # no step of the operator: the page of the directory has the button or the link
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


def _start_form(request: Request, action: guide.Action, spec, ui) -> str:
    """The form that starts the long step of `action` with one press: the command line as
    the step plans it now, and a button that sends its digest. Empty if the action is no
    long step or cannot be planned: the page then links the form of the step, which says
    why."""
    if not action.href.startswith("/step/"):
        return ""
    name, _, query = action.href.removeprefix("/step/").partition("?")
    step = steps.STEPS.get(name)
    if step is None or step.plan is None:
        return ""
    app = request.app
    try:
        machine = config.load_machine(app.project.state_dir)
        context = steps.Context(
            app.project.root, spec, ui.pilots, machine, ui.protocol, ui.study_dir,
            ui.plan,
        )  # fmt: skip
        chosen = {**steps.plan_defaults(step, context), **dict(parse_qsl(query))}
        values = steps.read_values(step, context, {k: [v] for k, v in chosen.items()})
        if step.blockers and step.blockers(context):
            return ""
        if step.refuses and step.refuses(context, values):
            return ""
        plan = step.plan(context, values)
    except (ConfigurationError, SpecError, ValueError):
        return ""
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
        + str(html.form(f"/step/{name}", request.token, hidden, label))
        + f'<p class="note">{html.link(action.href, "Open the form of the step")} '
        "shows the same values.</p>"
    )


# --- the chain of runs -----------------------------------------------------------------

CHAIN_STATES = ("runs", "repetition")
"""The states of the guide whose action is the first try of a run of the plan."""

CHAIN_RULE = (
    "Each run starts when the run before it has completed. The chain ends at the first "
    "run that does not complete, at anything the page would stop for, and when the "
    "server stops. It never starts a second try."
)


def _is_run(action: guide.Action) -> bool:
    return action.state in CHAIN_STATES and action.href.startswith("/step/local")


class NoRun(str):
    """The reason that nothing was started when the study has moved past its runs.

    Attributes:
        state (str): The state of the study that is next.
    """

    state: str = ""


def start_next(app: App) -> Job | str:
    """Start the run that the page Study names as the next action, as its button does:
    the same plan, the same refusals and the same question to the model server.

    Returns:
        Job | str: The job of the run, or the reason that nothing was started.
    """
    try:
        loaded = load(app.project.root)
        ui = studyplan.load_ui(app.project.root)
        if loaded.spec is None or not ui.study:
            return "The records do not load, or the project names no study."
        action, _stages, _n = _guide(app, loaded.spec, ui)
        if not _is_run(action):
            reason = NoRun(
                f"The next action is no run of the plan: {action.lead}: {action.title}."
            )
            reason.state = action.state
            return reason
        step = steps.STEPS["local"]
        machine = config.load_machine(app.project.state_dir)
        context = steps.Context(
            app.project.root, loaded.spec, ui.pilots, machine, ui.protocol,
            ui.study_dir, ui.plan,
        )  # fmt: skip
        query = action.href.partition("?")[2]
        chosen = {**steps.plan_defaults(step, context), **dict(parse_qsl(query))}
        values = steps.read_values(step, context, {k: [v] for k, v in chosen.items()})
        missing = step.blockers(context) if step.blockers else []
        if missing:
            return "Missing: " + "; ".join(missing)
        if step.refuses and (reason := step.refuses(context, values)):
            return reason
        assert step.plan is not None
        plan = step.plan(context, values)
        against = server_ready(machine.local)
        if against:
            return f"{NOT_STARTED} {' '.join(against)}"
        inputs = {k: v for k, v in values.items() if v not in ("", False)}
        return app.store.runner.start(
            step.name,
            job_title(step, context, values),
            {**inputs, "phase": "start", "out": plan.out, "chain": True},
            list(plan.argv),
            context.root,
            plan.collect(),
        )
    except (ConfigurationError, SpecError, ValueError, Busy) as exc:
        return str(exc)


def chain_after(app: App, job: Job) -> None:
    """What follows a long job while the chain is on: after a run of the study that has
    completed, the next run; after a run that has not, nothing, and the chain is off.
    A job of another kind leaves the chain as it is."""
    if not app.chain or job.kind != "local":
        return
    if job.exit_class not in ("ok", "result"):
        app.chain = False
        app.chain_failed = True
        app.chain_note = (
            f"The chain of runs ended: {job.title} did not complete "
            f"({job.exit_class}). No run was started after it."
        )
        return
    started = start_next(app)
    if isinstance(started, str):
        app.chain = False
        app.chain_failed = not isinstance(started, NoRun)
        app.chain_at = started.state if isinstance(started, NoRun) else ""
        app.chain_note = f"The chain of runs ended after {job.title}. {started}"


def _chain_html(request: Request, action: guide.Action) -> str:
    """The control of the chain on the page Study: the button that turns it on before a
    run, the button that turns it off while it is on, and why it ended by itself."""
    app = request.app
    note = ""
    if app.chain_note and app.chain_failed:
        note = f'<p class="error">{html.esc(app.chain_note)}</p>'
    elif app.chain_note and app.chain_at == action.state:
        note = (
            f'<p class="note">{html.esc(app.chain_note)}</p>'  # true while it is next
        )
    if app.chain:
        watch = (
            "<p>This page reloads itself and counts the runs. Press nothing while "
            "they run.</p>"
            if request.path == "/study"
            else '<p><a class="go" href="/study">Watch the runs on the page Study</a>'
            "</p><p>That page counts the runs. This page shows one step, and the "
            "block above names the run that runs now.</p>"
        )
        return (
            f"<p>The runs follow one another. {html.esc(CHAIN_RULE)}</p>{watch}"
            + str(
                html.form(
                    "/study/chain",
                    request.token,
                    '<input type="hidden" name="chain" value="off">',
                    "Stop the chain after the run that runs now",
                )
            )
        )
    if not _is_run(action):
        return note
    return (
        note
        + "<h2>All remaining runs with one press</h2>"
        + str(
            html.form(
                "/study/chain",
                request.token,
                '<input type="hidden" name="chain" value="on">',
                "Run the remaining runs one after the other",
            )
        )
        + f'<p class="note">{html.esc(CHAIN_RULE)} The button starts the run that the '
        "block above names, and every run after it.</p>"
    )


def post_chain(request: Request) -> Response:
    """``POST /study/chain``: turn the chain of runs on, which starts the next run now,
    or off, which lets the run that runs end and starts none after it."""
    app = request.app
    if request.one("chain") != "on":
        app.chain = False
        app.chain_note = ""
        return redirect("/study")
    app.chain_note = ""
    app.chain_failed = False
    started = start_next(app)
    if isinstance(started, str):
        app.chain = False
        return problem(request, 409, "The chain of runs", started)
    app.chain = True
    return redirect("/study")  # the page that counts the runs and reloads itself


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


def _action_html(action: guide.Action, start: str = "", root: str = "") -> str:
    """The block of the one next action: its heading, who acts, the words, and one
    control. `start` is the form of `_start_form`, in the place of the link. An action
    with a command and no control is taken in a terminal, and the block then says so
    in numbered steps that begin in `root`."""
    look = {"Stop": " stop", "Done": " done"}.get(action.lead, "")
    parts = [
        (
            f'<div class="lead{look}"><h2>{html.esc(action.lead)}: '
            f"{html.esc(action.title)}</h2>"
        ),
        f'<p class="note">{html.esc(guide.WHO[action.who])}</p>',
    ]
    typed = bool(action.command) and not start and not action.href
    if typed:
        parts.append(_terminal_html(action.command, root, action.after))
    if action.text:
        parts.append(f"<p>{html.esc(action.text)}</p>")
    if action.command and not typed:
        parts.append(f'<pre class="log">{html.esc(action.command)}</pre>')
    if start:
        parts.append(start)
    elif action.href:
        go = html.link(action.href, action.label)
        parts.append(f"<p>{str(go).replace('<a ', '<a class="go" ', 1)}</p>")
    for text, href in action.also:
        parts.append(f"<p>{html.link(href, text)}</p>")
    return "".join(parts) + "</div>"


def _guide(app: App, spec, ui: studyplan.UiConfig) -> tuple[guide.Action, tuple, int]:
    """The next action of the study with the stages that it was decided from."""
    root, study = app.project.root, ui.study_dir
    found = studyfacts.find_results(root, study)
    reviews = status.review_dirs(spec, found)
    try:
        machine = config.load_machine(app.project.state_dir)
    except ConfigurationError:
        machine = config.MachineConfig()
    action, changed, _ = guide.decide(
        root, spec, ui, machine, found, reviews, app.project.prefix, app.store.current()
    )
    stages = status.study_stages(found, study, reviews, changed, ui.plan, root)
    return action, stages, len(status.study_rows(found, study))


def landing(app: App) -> str:
    """Where the interface opens: the page Study if the project names a study, which
    says what to do next, and the start page otherwise."""
    try:
        return "/study" if studyplan.load_ui(app.project.root).study else "/"
    except ConfigurationError:
        return "/"


def steps_html(
    stages: tuple[status.Stage, ...],
    action: guide.Action | None = None,
    reported: bool = False,
) -> str:
    """The study as one line of steps: done, here, to come. The line begins with the
    files of the setup and ends with the report, which are no stages of the study
    directory but steps that the block of `action` asks for. The stage that is next
    shows its count, as "3 of 7". `reported` says that the report is written."""
    state = action.state if action is not None else ""
    at = next((i for i, s in enumerate(stages) if s.next), len(stages))
    here = '<li class="here" aria-current="step">{}</li>'
    done = '<li class="done">{} &#10003;</li>'
    items = []
    if action is not None:
        items.append((here if state == "setup" else done).format("setup"))
        if state == "setup":
            at = -1  # the files of the setup come before every stage
    for i, stage in enumerate(stages):
        if i < at:
            items.append(f'<li class="done">{html.esc(stage.name)} &#10003;</li>')
        elif i == at:
            count = re.search(r"[0-9]+ of [0-9]+", stage.holds)
            said = f" {count.group(0)}" if count else ""
            items.append(
                f'<li class="here" aria-current="step">{html.esc(stage.name)}'
                f"{html.esc(said)}</li>"
            )
        else:
            items.append(f"<li>{html.esc(stage.name)}</li>")
    if action is not None:
        if state not in ("done", "gaps"):
            items.append("<li>report</li>")
        else:
            items.append((done if reported else here).format("report"))
    return f'<ol class="steps">{"".join(items)}</ol>'


def _reported(app: App, ui: studyplan.UiConfig) -> bool:
    """Whether the report of the study is written."""
    return (app.project.root / ui.study_dir / "REPORT.md").is_file()


NO_STUDY = (
    "No study directory is named. Name one on the start page: the steps then write where "
    "babregen report reads, and this page says what to do next."
)
"""What the page "Study" says in a project that names no study directory."""


def study_page(request: Request) -> Response:
    """``GET /study``: the one next action of the study, then its stages and results."""
    app = request.app
    loaded = load(app.project.root)
    if loaded.spec is None:
        return render(request, "Study", unreadable(request, loaded))
    ui = studyplan.load_ui(app.project.root)
    if not ui.study:
        body = (
            f"<p>{html.esc(NO_STUDY)}</p><p>{html.link('/', 'Open the start page')}</p>"
        )
        return render(request, "Study", body)
    action, stages, results = _guide(app, loaded.spec, ui)
    here = next((s.name for s in stages if s.next), "")
    lines = [
        [
            html.Html(
                html.esc(s.name)
                + (" " + html.badge("here", "running") if s.name == here else "")
            ),
            s.holds,
        ]
        for s in stages
    ]
    plan = (
        "" if ui.plan is not None else f'<p class="note">{html.esc(guide.NO_PLAN)}</p>'
    )
    found = studyfacts.find_results(app.project.root, ui.study_dir)
    rows = status.study_rows(found, ui.study_dir)
    held = (
        f"<details><summary>The results of the study ({results})</summary>"
        + html.table(["part", "name", "unit", "result"], rows)
        + "</details>"
        if rows
        else ""
    )
    body = (
        f'<p class="note">Study {html.esc(ui.study_dir)}, protocol record '
        f"{html.esc(ui.protocol)}.</p>"
        + steps_html(stages, action, _reported(app, ui))
        + _action_html(
            action,
            _start_form(request, action, loaded.spec, ui),
            str(app.project.root),
        )
        + _chain_html(request, action)
        + plan
        + "<h2>The stages of the study</h2>"
        + html.table(["stage", "the study holds"], lines)
        + held
        + f"<p>{html.link('/overview', 'The overview')} has every unit and the single "
        "steps for work outside the study.</p>"
    )
    # with the chain on, the page reloads between two runs as well
    reloads = action.state == "running" or app.chain
    return render(request, "Study", body, refresh=5 if reloads else 0)


def _next_of_study(request: Request) -> str:
    """The block of the next action of the study, for the page of a result: the study
    goes on from there with one press."""
    app = request.app
    loaded = load(app.project.root)
    ui = studyplan.load_ui(app.project.root)
    action, stages, _n = _guide(app, loaded.spec, ui)
    return (
        steps_html(stages, action, _reported(app, ui))
        + _action_html(
            action,
            _start_form(request, action, loaded.spec, ui),
            str(app.project.root),
        )
        + _chain_html(request, action)
    )


def _back_to_study(app: App, job: Job) -> dict | None:
    """The link of a result page back to the study, with the action that is next now."""
    if job.kind not in (
        *STUDY_STEPS,
        "check",
        "commit",
        "report",
        "home",
        "push",
        "setup",
        "settings",
        *REVIEW_JOBS,
    ):
        return None
    loaded = load(app.project.root)
    try:
        ui = studyplan.load_ui(app.project.root)
    except ConfigurationError:
        return None
    if loaded.spec is None or not ui.study:
        return None
    action, _stages, _n = _guide(app, loaded.spec, ui)
    return {
        "text": f"Back to the study. {action.lead}: {action.title}",
        "href": "/study",
    }


REVIEW_JOBS = ("review-intake", "review-commit")
"""The jobs of a gate or a coding after which the study may go on with another action."""

STUDY_STEPS = ("score", "mutate", "local", "rescore", "gate-start", "coding-start")
"""The steps that write into the study directory, in the order of a study."""


ABOVE = "No button: typed in a terminal. The block above this table has the lines."
"""What the row of a stage says if a terminal takes it and the block above shows how."""


def _typed_block(stage: status.Stage, model: str, root: str) -> str:
    """The block above the stages for a next stage that only a terminal takes: the
    numbered steps over the whole width, and what the command does."""
    scripted = stage.command.startswith("bash ")
    title = "start and seal the gate" if scripted else "start the gate"
    note = status.OPERATOR_NOTE if scripted else status.START_NOTE
    return (
        f'<div class="lead"><h3>Next: {html.esc(title)}</h3>'
        + _terminal_html(
            status.operator_lines(stage.command, model),
            root,
            status.AFTER_SCRIPT if scripted else "",
        )
        + f'<p class="note">{html.esc(note)}</p></div>'
    )


def _stage_way(stage: status.Stage, model: str = "") -> object:
    """The way on of a stage: its link, or the command of the operator with what it does.
    The next stage with a command points to the block of `_typed_block` above the table.
    """
    if stage.command and stage.next:
        return html.Html(f"<strong>{html.esc(ABOVE)}</strong>")
    if stage.command:
        scripted = stage.command.startswith("bash ")
        note = status.OPERATOR_NOTE if scripted else status.START_NOTE
        return html.Html(
            f'<pre class="log">{html.esc(status.operator_lines(stage.command, model))}'
            f'</pre><p class="note">{html.esc(note)}</p>'
        )
    if not stage.action:
        return ""
    way = html.link(stage.href, stage.action, new_tab=True)
    if stage.next:  # the link of the stage that is next looks like a button
        return html.Html(str(way).replace("<a ", '<a class="go" ', 1))
    return way


def _study_section(app: App, study: str, found: studyfacts.Results, reviews) -> str:
    """The study directory: its stages with the next one marked, and what it holds."""
    try:
        changed = len(
            studyfacts.study_changes(app.project.root, study, app.project.prefix)
        )
    except ConfigurationError:
        changed = 0
    plan = studyplan.load_ui(app.project.root).plan
    stages = status.study_stages(found, study, reviews, changed, plan, app.project.root)
    try:
        model = config.load_machine(app.project.state_dir).local.model or ""
    except ConfigurationError:
        model = ""
    lines = [
        [
            html.Html(
                html.esc(stage.name)
                + (" " + html.badge("here", "running") if stage.next else "")
            ),
            stage.holds,
            _stage_way(stage, model),
        ]
        for stage in stages
    ]
    rows = status.study_rows(found, study)
    held = (
        "<details><summary>Every result of the study</summary>"
        + html.table(["part", "name", "unit", "result"], rows)
        + "</details>"
        if rows
        else ""
    )
    facts = studyfacts.study_facts(found, study, app.project.root, plan)
    gaps = status.study_gaps(found, study, facts, plan)
    if any(stage.next for stage in stages) and not any(
        "cannot be read" in gap for gap in gaps
    ):
        done = ""
    elif gaps:
        done = (
            '<p class="error">The study is not whole, and no stage of this table brings '
            "what is missing:</p><ul>"
            + "".join(f"<li>{html.esc(gap)}</li>" for gap in gaps)
            + "</ul><p>babregen report lists a missing or wrong result as a deviation "
            "and refuses a record that cannot be read. Say in the protocol what "
            "happened.</p>"
        )
    else:
        done = (
            "<p>Every stage is done. Write the report on the page Study, or in a "
            f"terminal: <code>uv run babregen report {html.esc(study)}</code></p>"
        )
    return (
        f"<h2>Study {html.esc(study)}</h2>"
        '<p class="note">The stages of the study in their order. The steps write into the '
        "study directory, in the places that babregen report reads. Commit the machine "
        "part once, after the last run: a commit between two runs gives them different "
        "base commits. The gate and the coding commit by themselves and come last.</p>"
        + "".join(
            _typed_block(stage, model, str(app.project.root))
            for stage in stages
            if stage.command and stage.next
        )
        + html.table(["stage", "the study holds", "go on"], lines)
        + done
        + held
    )


def _overview_lead(app: App, spec, ui: studyplan.UiConfig) -> str:
    """The block at the head of the overview that names the next action of the study and
    leads to the page Study, which takes it."""
    action, _stages, _n = _guide(app, spec, ui)
    direct = action.href.startswith("/review/")  # the page of a gate or a coding
    go = str(
        html.link(action.href, action.label)
        if direct
        else html.link("/study", "Go to the page Study")
    ).replace("<a ", '<a class="go" ', 1)
    said = (
        "The page of the directory has the button of this step."
        if direct
        else "The page Study takes this action or says how it is taken."
    )
    return (
        f'<div class="lead"><h2>Next in the study: {html.esc(action.title)}</h2>'
        f'<p class="note">{html.esc(guide.WHO[action.who])}</p>'
        f"<p>{said}</p><p>{go}</p></div>"
    )


def overview_page(request: Request) -> Response:
    """``GET /overview``: the state of every unit of the pilots and the review directories."""
    app = request.app
    loaded = load(app.project.root)
    chosen = studyplan.load_ui(app.project.root)
    counters = bar(app)
    if loaded.spec is None:
        return render(
            request, "Overview", unreadable(request, loaded), counters=counters
        )
    if not chosen.pilots:
        body = html.Html(
            "<p>No pilot is chosen yet. "
            f"{html.link('/', 'Choose the package directories')} first.</p>"
        )
        return render(request, "Overview", body, counters=counters)
    found = studyfacts.find_results(app.project.root, chosen.study_dir)
    reviews = status.review_dirs(loaded.spec, found)
    sections = []
    heads = ["unit", *status.COLUMNS]
    for pilot in status.pilot_status(loaded.spec, chosen.pilots, reviews, found):
        title = f"<h2>Pilot {html.esc(pilot.package)}</h2>"
        if pilot.problem:
            sections.append(f'{title}<p class="error">{html.esc(pilot.problem)}</p>')
            continue
        rows = [
            r
            for row in pilot.rows
            for r in unit_rows(app.project.root, row, bool(chosen.study))
        ]
        sections.append(
            f'{title}<p class="note">{html.esc(pilot.path)}</p>'
            + html.table(heads, rows)
        )
    if chosen.study:
        sections.insert(0, _overview_lead(app, loaded.spec, chosen))
        sections.insert(
            0,
            f"<p>{html.link('/study', 'The page Study')} leads through the study "
            f"{html.esc(chosen.study_dir)} one action at a time. The tables of the units "
            "below show all results below regen/runs/.</p>",
        )
        sections.append(_study_section(app, chosen.study_dir, found, reviews))
    else:
        sections.append(
            "<h2>Study</h2><p>No study directory is named. Name one on the "
            f"{html.link('/', 'start page')} to run a study from here: the steps then "
            "write where babregen report reads.</p>"
        )
    tools = " &middot; ".join(
        html.link(f"/step/{name}", steps.STEPS[name].title, new_tab=True)
        for name in (
            "check",
            "compact",
            "measures",
            "new-decision",
            "schema",
            "explain",
            "example",
        )
    )
    sections.append(f"<h2>Steps without a unit</h2><p>{tools}</p>")
    if found.unreadable:
        rows = [[name, reason] for name, reason in found.unreadable]
        sections.append(
            "<h2>Files that cannot be read</h2>"
            '<p class="note">These files below regen/runs/ are left out of the table above.</p>'
            + html.table(["file", "reason"], rows)
        )
    sections.append("<h2>Review directories</h2>")
    if reviews:
        sections.append(_review_rows(reviews))
    else:
        sections.append("<p>There is none below regen/runs/.</p>")
    # a step of the operator changes the state without a request: look again by itself
    refresh = OVERVIEW_REFRESH if status.waits_for_operator(reviews) else 0
    return render(
        request, "Overview", "".join(sections), counters=counters, refresh=refresh
    )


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
    return study, studyfacts.study_changes(root, study, app.project.prefix)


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

    def work() -> Outcome:
        changed = guide.replace_home(app.project.root, study, free)
        return Outcome(
            "ok",
            f"home directory replaced in {len(changed)} files",
            message=f"{guide.REPLACED} stands in the place of the home directory. "
            "Nothing was committed: the commit of the machine part takes the files.",
            tables=(
                {
                    "title": "Changed files",
                    "headers": ["file"],
                    "rows": [[f"{study}/{name}"] for name in changed],
                },
            ),
            next=({"text": "Back to the study", "href": "/study"},),
        )

    return start(
        request,
        "home",
        "replace the home directory in the logs",
        {"files": len(free)},
        work,
        writes=True,
    )


# --- the files of the setup ------------------------------------------------------------

SETUP_TIMEOUT = 1800
"""Seconds that the test suite of the project may take for the log of the setup."""

SETUP_TITLE = "The files of the setup"


def setup_test_command() -> list[str]:
    """The command whose output is the log of the setup: the test suite of the project,
    with the Python that runs the interface."""
    return [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def _setup_buttons(request: Request, study: str, missing: tuple[str, ...]) -> str:
    parts = []
    if "pytest.log" in missing:
        parts.append(
            "<h2>pytest.log</h2><p>The button runs the test suite of the project and "
            f"writes what it prints to {html.esc(study)}/setup/pytest.log. The log must "
            "end with a line that counts only passed tests.</p>"
            f'<pre class="log">{html.esc(shlex.join(setup_test_command()))}</pre>'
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
                "nothing to hash. Use the lines for a terminal below.</p>"
            )
        parts.append(
            "<h2>model-sha256.txt</h2><p>The button reads the chosen model file, which "
            "takes a while for a file of many gigabytes, and writes its SHA-256 and "
            f"its name to {html.esc(study)}/setup/model-sha256.txt. It writes nothing "
            "if the hash differs from the hash that the plan of the study names, or, "
            "with a plan that names none, from the setting Model SHA-256.</p>" + chooser
        )
    return "".join(parts)


def study_setup_page(request: Request) -> Response:
    """``GET /study/setup``: the files of the setup that are missing, each with the
    button that writes it, and the lines that do the same in a terminal."""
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
        + _setup_buttons(request, ui.study_dir, missing)
        + (
            f"<p>No button writes {html.esc(', '.join(other))}: only the protocol says "
            "what such a file holds.</p>"
            if other
            else ""
        )
        + "<details><summary>The same in a terminal</summary>"
        f'<pre class="log">{html.esc(guide.setup_commands(ui.study_dir, missing))}</pre>'
        "</details>" + back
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
    target = root / ui.study_dir / "setup" / name
    rel = f"{ui.study_dir}/setup/{name}"
    back = ({"text": "Back to the study", "href": "/study"},)
    if name == "model-sha256.txt":
        chosen = request.one("file")
        path = next((p for p in model_files() if str(p) == chosen), None)
        if path is None:
            return problem(
                request, 400, SETUP_TITLE,
                "Choose one of the model files that the page lists.",
            )  # fmt: skip

        def work() -> Outcome:
            digest = file_sha256(path)
            planned = (
                ui.plan.generator.model_sha256 if ui.plan and ui.plan.generator else ""
            )
            saved = config.load_machine(app.project.state_dir).local.model_sha256
            wanted = planned or saved
            source = (
                "the hash that the plan of the study names"
                if planned
                else "the setting Model SHA-256"
            )
            if digest != wanted:
                return Outcome(
                    "failed",
                    "the hash of the file differs from "
                    + ("the plan" if planned else "the setting"),
                    message=f"The SHA-256 of {path.parent.name}/{path.name} is {digest}. "
                    f"It differs from {source}, {wanted or 'which is empty'}. "
                    "Nothing was written. Choose the file of the model that the study "
                    "names, or correct the value.",
                    next=(
                        {
                            "text": "Back to the files of the setup",
                            "href": guide.SETUP_HREF,
                        },
                    ),
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("x", encoding="utf-8") as stream:
                stream.write(f"{digest}  {path.name}\n")
            return Outcome(
                "ok", f"{rel} written",
                message=f"{rel} holds the hash {digest} and the name {path.name}. "
                "Nothing was committed.",
                next=back,
            )  # fmt: skip

        return start(request, "setup", f"write {name}", {"file": path.name}, work, True)

    def run() -> Outcome:
        try:
            done = subprocess.run(
                setup_test_command(), cwd=root, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                encoding="utf-8", errors="replace", timeout=SETUP_TIMEOUT, check=False,
            )  # fmt: skip
        except (OSError, subprocess.TimeoutExpired) as exc:
            return Outcome(
                "failed", "the test suite did not end",
                message=f"{exc}. Nothing was written.",
                next=({"text": "Back to the files of the setup", "href": guide.SETUP_HREF},),
            )  # fmt: skip
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as stream:
            stream.write(done.stdout)
        last = (done.stdout.strip().splitlines() or ["no output"])[-1]
        return Outcome(
            "ok" if done.returncode == 0 else "result",
            f"{rel} written",
            message=f"The test suite ended with the code {done.returncode}. The last "
            f"line of the log is: {last}. The log must count only passed tests. "
            "Nothing was committed.",
            next=back,
        )

    return start(request, "setup", f"write {name}", {}, run, True)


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
            "No study directory is named on the start page.",
        )
    if not files:
        body = (
            f"<p>Every file of the machine part of {html.esc(study)} is committed as it "
            f"is.</p><p>{html.link('/overview', 'Back to the overview')}</p>"
        )
        return render(request, "Commit the machine part of the study", body)
    try:
        plan = commit.plan_files(root, files, STUDY_MESSAGE)
    except ConfigurationError as exc:
        return problem(request, 400, "Commit the machine part of the study", str(exc))
    body = (
        f'<p class="note">{html.esc(STUDY_NOTE)}</p>'
        f"<p>{len(files)} files of {html.esc(study)} are new or changed.</p>"
        + sections.commit_block(request, plan, "/study/commit", root)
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
    return sections.commit_job(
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
            "The start page names no study directory, or regen/ui.toml has no plan."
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
    parts = [f'<p class="note">{html.esc(note)}</p>']
    for control, text in texts:
        count = len(text.splitlines())
        parts.append(
            f"<h2>{html.esc(guide.candidate_file(study, control))}</h2>"
            f"<p>{html.esc(guide.source_words(control))}, {count} "
            f"{'line' if count == 1 else 'lines'}. "
            f"Expected: {html.esc(control.expected)}.</p>"
            f'<pre class="log">{html.esc(text)}</pre>'
        )
    label = "Write the file" if len(texts) == 1 else f"Write the {len(texts)} files"
    parts.append(str(html.form(guide.CANDIDATES_HREF, request.token, "", label)))
    return render(request, CANDIDATES, "".join(parts) + back)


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
        html.link(f"/jobs/{job.id}", job.id),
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
    "The commit is made, and the upstream does not hold it yet. Press Push: it is the "
    "next action. The study goes on when the commit is on the upstream."
)
"""What the page of a commit says above its push button while the upstream lacks it."""


def _push_lead(request: Request, job: Job) -> str:
    """The block "Next: push this commit" for the page of a commit that the upstream
    lacks, with the push button in it, so that one control of the page is the next one;
    ``""`` if nothing is to push or the branch has no upstream."""
    if job.kind not in ("commit", "review-commit") or job.exit_class != "ok":
        return ""
    try:
        if commit.plan_push(request.app.project.root).count == 0:
            return ""
    except ConfigurationError:
        return ""
    return (
        '<div class="lead"><h2>Next: push this commit</h2>'
        f'<p class="note">{html.esc(guide.WHO["browser"])}</p>'
        f"<p>{html.esc(PUSH_FIRST)}</p>"
        + sections.push_block(request, f"/push/{job.id}")
        + "</div>"
    )


def _commit_section(request: Request, job: Job, states: dict[str, str]) -> str:
    root = request.app.project.root
    if job.kind in ("commit", "review-commit") and job.exit_class == "ok":
        return "<h2>Push</h2>" + sections.push_block(request, f"/push/{job.id}")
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
    return "<h2>Commit</h2>" + sections.commit_block(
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
        and job.kind in ("mutate", "score", "local", "rescore")
        and any(name.startswith(study + "/") for name in job.files)
    )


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


def _log_may_show(request: Request, job: Job) -> bool:
    """Whether the log of an agent may be shown: after ``answers-final.toml`` is taken in."""
    where = job.inputs.get("dir")
    if not isinstance(where, str) or not below_project(where):
        return False
    return (request.app.project.root / where / "answers-final.toml").is_file()


def _process_section(request: Request, job: Job) -> str:
    """The command line, the progress, the end of the log and the cancel button of a long job."""
    if not job.argv:
        return ""
    runner = request.app.store.runner
    parts = [f'<h2>Command</h2><pre class="log">{html.esc(shlex.join(job.argv))}</pre>']
    hidden = job.kind in HIDDEN_LOG_KINDS and not _log_may_show(request, job)
    if hidden:
        # the output of an agent can hold its proposal: the state and the exit are all there is
        parts.append(
            "<p>The output of this command is not shown here. It can hold the proposal of an "
            "agent; it is shown after the coding is complete.</p>"
        )
        if job.running:
            parts.append(
                html.form(f"/jobs/{job.id}/cancel", request.token, "", "Cancel")
            )
        elif job.exit_class != "ok":
            logs = request.app.store.directory / job.id
            parts.append(
                "<p>The command did not end well, and the reason is in its output. It is "
                f"kept on this machine in <code>{html.esc(logs / 'stderr.log')}</code> and "
                "<code>stdout.log</code> beside it. Whoever runs the agents may read the "
                "two files in a terminal. Whoever codes does not read them before the "
                "coding is complete, because they can hold a proposal.</p>"
            )
        return "".join(parts)
    if job.kind == "mutate":
        done = sum(
            1
            for x in runner.tail(job.id, 100000, 1 << 20).splitlines()
            if re.match(r"M[0-9]+ ", x)
        )
        parts.append(f"<p>{done} mutants done.</p>")
    shown = runner.tail(job.id, reveal=job.kind in HIDDEN_LOG_KINDS)
    parts.append(f'<h2>Log</h2><pre class="log">{html.esc(shown)}</pre>')
    if job.running:
        parts.append(html.form(f"/jobs/{job.id}/cancel", request.token, "", "Cancel"))
    return "".join(parts)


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


def job_page(request: Request) -> Response:
    """``GET /jobs/<id>``: the progress or the result of one job, and its commit button."""
    app = request.app
    root = app.project.root
    job = app.store.get(request.groups[0])
    if job is None:
        return problem(request, 404, "Not found", "There is no such job.")
    facts = [
        ("job", job.id),
        ("kind", job.kind),
        ("started", job.started),
        ("ended", job.ended or "still running"),
        ("elapsed", _elapsed(job)),
        ("state", html.badge(job.exit_class, job.exit_class)),
        ("summary", job.summary),
    ]
    parts = [
        '<dl class="facts">'
        + "".join(f"<dt>{html.esc(k)}</dt><dd>{html.cell(v)}</dd>" for k, v in facts)
        + "</dl>"
    ]
    back = None if job.running else _back_to_study(app, job)
    push = "" if job.running or not back else _push_lead(request, job)
    if push:
        # the push comes before the next action of the study, and its button is the one
        # highlighted control of the page
        parts.append(push)
    elif back and job.inputs.get("phase") != "preview":
        # a preview has one control, its Start button: a link back above it led in a loop
        parts.append(_next_of_study(request))
    if not job.running:
        parts.append(_result_lead(app.store.result(job.id)))
    shown = [
        (k, ", ".join(v) if isinstance(v, list) else str(v))
        for k, v in job.inputs.items()
    ]
    if shown:
        parts.append(
            "<h2>Inputs</h2>"
            + html.table(["name", "value"], [[k, v[:200]] for k, v in shown])
        )
    parts.append(_process_section(request, job))
    result = app.store.result(job.id) if not job.running else None
    if result:
        if result.get("message"):
            parts.append(f"<p>{html.esc(result['message'])}</p>")
        for table in result.get("tables", []):
            rows = [
                [_result_cell(c, root) for c in row] for row in table.get("rows", [])
            ]
            parts.append(f"<h2>{html.esc(table.get('title', ''))}</h2>")
            parts.append(html.table(table.get("headers", []), rows))
        for block in result.get("texts", []):
            parts.append(f"<h2>{html.esc(block.get('title', ''))}</h2>")
            parts.append(f'<pre class="log">{html.esc(block.get("text", ""))}</pre>')
        follow = result.get("form") or {}
        name = str(follow.get("action", "")).removeprefix("/step/")
        if name in steps.STEPS and follow.get("action", "").startswith("/step/"):
            hidden = "".join(
                f'<input type="hidden" name="{html.esc(k)}" value="{html.esc(x)}">'
                for k, x in steps.hidden_fields(follow.get("fields", {}))
            )
            parts.append(
                html.form(
                    follow["action"],
                    request.token,
                    hidden,
                    str(follow.get("button", "Go")),
                )
            )
    states = file_states(app, job.files)  # one git call for the page
    if job.files:
        rows = [
            [html.editor_link(root / n, text=n), state_badge(states[n])]
            for n in job.files
        ]
        parts.append("<h2>Files written</h2>" + html.table(["file", "git"], rows))
    if not job.running and not push:
        parts.append(_commit_section(request, job, states))
    if not job.running:
        after = [i for i in (result or {}).get("next", []) if isinstance(i, dict)]
        again = _again(job)
        if again:
            parts.append(f"<p>{html.esc(NOT_ENDED)}</p>")
            after.insert(0, again)
        if back:
            # the link that names the next action takes the place of a bare one
            after = [i for i in after if i.get("href") != back["href"]]
            after.insert(0, back)
        if not any(i.get("href") == "/overview" for i in after):
            after.append({"text": "Back to the overview", "href": "/overview"})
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
        parts.append(f"<h2>Next</h2><ul>{links}</ul>")
    # the page of an ended run reloads while the chain is on: its block names the run
    # that runs now
    reloads = 3 if job.running else 5 if app.chain and back else 0
    return render(request, job.title, "".join(parts), refresh=reloads)


# --- settings --------------------------------------------------------------------

_FIELDS = (
    (
        "port",
        "Port of the server",
        (
            "The port is fixed for a project: the browser keeps the answers of a "
            "review page for one origin. A change takes effect at the next start."
        ),
    ),
    (
        "model",
        "Model",
        "Model identifier of the model server, as the protocol record names it.",
    ),
    (
        "model_sha256",
        "Model SHA-256",
        (
            "64 hexadecimal digits: what shasum -a 256 prints for the file of the model. "
            "The protocol record names the value that a study expects."
        ),
    ),
    (
        "context_length",
        "Context length",
        (
            "The context length the model was loaded with, as the model server shows it. "
            "The protocol record names the value that a study expects."
        ),
    ),
    (
        "endpoint",
        "Endpoint",
        (
            "The address of the model server on this machine: the scheme http, the host "
            "localhost, 127.0.0.1 or [::1], and the port, with nothing after the port."
        ),
    ),
    (
        "template",
        "Template",
        (
            "The prompt format of the model. It must be the one that the protocol "
            "record of the study names."
        ),
    ),
    (
        "reasoning",
        "Reasoning",
        "Whether the prompt opens a reasoning block; none for a model without one.",
    ),
)

_CHOICES = {"template": config.TEMPLATES, "reasoning": config.REASONING}
"""The settings that are chosen from a list; the empty choice is the default of local."""

_PLACEHOLDERS = {
    "port": str(config.DEFAULT_PORT),
    "model": "as the model server lists it",
    "model_sha256": "the hash of the model file",
    "context_length": "such as 32768",
    "endpoint": "the default of local",
}


def _values(machine: config.MachineConfig) -> dict[str, str]:
    local = machine.local
    raw = {
        "port": machine.port,
        "model": local.model,
        "model_sha256": local.model_sha256,
        "context_length": local.context_length,
        "endpoint": local.endpoint,
        "template": local.template,
        "reasoning": local.reasoning,
    }
    return {key: "" if value is None else str(value) for key, value in raw.items()}


def _setting(key: str, label: str, hint: str, value: str) -> str:
    if key in _CHOICES:
        options = [(name, name) for name in _CHOICES[key]]
        control = html.select(
            key, options, value, "the default of local", optional=True
        )
    else:
        control = (
            f'<input type="text" name="{key}" value="{html.esc(value)}" '
            f'placeholder="{html.esc(_PLACEHOLDERS[key])}">'
        )
    return (
        f'<label class="text">{html.esc(label)}{control}'
        f'<span class="note">{html.esc(hint)}</span></label>'
    )


_NEEDED = ("model", "model_sha256", "context_length")
"""The settings without which the step local does not start."""

_OF_A_STUDY = ("template", "reasoning")
"""The settings that a run of a study needs as well: its record fixes the prompt format."""


def _names_a_study(request: Request) -> bool:
    try:
        return bool(studyplan.load_ui(request.app.project.root).study)
    except ConfigurationError:
        return False


_HASH_LINE = re.compile(r"([0-9a-f]{64})(\s|$)")


def loaded_models(endpoint: str | None, mock: bool) -> list[tuple[str, int]]:
    """The language models that the model server of this machine has loaded, with their
    context lengths. An empty list if the server does not answer: the page then proposes
    nothing. The question is a list of models and no prompt."""
    try:
        client = LmStudioClient(
            endpoint or config.DEFAULT_ENDPOINT, timeout=2.0, mock=mock
        )
        return client.loaded_models()
    except (LmStudioError, ValueError):
        return []


def model_files() -> tuple[Path, ...]:
    """The model files of the model server on this machine, for the hash of one of them."""
    return _model_files()


_UNSET = {
    "port": (str(config.DEFAULT_PORT), "the default"),
    "endpoint": (config.DEFAULT_ENDPOINT, "the default of local"),
    "template": ("", "the default of local"),
    "reasoning": ("", "the default of local"),
}
"""What stands for a value that is not set and not needed: what is used, and why."""


def _sources(
    request: Request, values: dict[str, str], proposed: dict[str, tuple[str, str]]
) -> str:
    """Every value of the settings with where it comes from, and one button that saves
    the values that the page read. The button sends what the table shows."""
    study = _names_a_study(request)
    planned = _planned(request)
    rows = []
    for key, label, _hint in _FIELDS:
        if values[key] and planned.get(key, values[key]) != values[key]:
            rows.append(
                [
                    label,
                    values[key],
                    (
                        "saved, and it differs from the plan of the study, which "
                        f"names {planned[key]}"
                    ),
                ]
            )
        elif values[key]:
            rows.append([label, values[key], "saved"])
        elif key in proposed:
            rows.append(
                [label, proposed[key][0], f"read, not saved: {proposed[key][1]}"]
            )
        elif key in _OF_A_STUDY and study:
            rows.append(
                [
                    label,
                    "",
                    "not set: choose it below, as the record of the study names it",
                ]
            )
        elif key in _NEEDED:
            rows.append([label, "", "not set, and the page found no value to read"])
        else:
            rows.append([label, *_UNSET[key]])
    out = str(html.table(["setting", "value", "where it comes from"], rows))
    if proposed:
        hidden = "".join(
            f'<input type="hidden" name="{key}" value="'
            f'{html.esc(proposed[key][0] if key in proposed else values[key])}">'
            for key, _label, _hint in _FIELDS
        )
        out += (
            "<p>Compare the values that were read with the protocol record of the "
            "study. The button saves them as the table shows them and changes no other "
            "value.</p>"
            + str(html.form("/settings", request.token, hidden, "Use these values"))
        )
    return out


def _hash_chooser(request: Request, values: dict[str, str], proposed: dict) -> str:
    """The model files of this machine with a button that hashes the chosen one and saves
    the hash. Empty if a hash is saved or read, or if no file is found."""
    if values["model_sha256"] or "model_sha256" in proposed:
        return ""
    files = model_files()
    if not files:
        return ""
    picks = "".join(
        f'<label><input type="radio" name="file" value="{html.esc(path)}"'
        f'{" checked" if len(files) == 1 else ""} required> '
        f"{html.esc(path.parent.name)}/{html.esc(path.name)}</label><br>"
        for path in files
    )
    return (
        "<h2>The hash of the model file</h2>"
        "<p>The model server holds these model files. Choose the file of the model that "
        "the study uses. The file is read once, which takes about a minute for 20 GB, "
        "and its SHA-256 is saved as the setting Model SHA-256.</p>"
        + str(
            html.form(
                "/settings/hash",
                request.token,
                f"<p>{picks}</p>",
                "Hash the chosen file and save its SHA-256",
            )
        )
    )


def post_hash(request: Request) -> Response:
    """``POST /settings/hash``: hash one model file of the list and save the hash as the
    setting. Only a file that `model_files` lists is read, never a path of the request.
    """
    app = request.app
    chosen = request.one("file")
    path = next((p for p in model_files() if str(p) == chosen), None)
    if path is None:
        return problem(
            request,
            400,
            "Settings",
            "Choose one of the model files that the page lists.",
        )

    def work() -> Outcome:
        digest = file_sha256(path)
        fields = _values(config.load_machine(app.project.state_dir))
        fields["model_sha256"] = digest
        config.write_machine(app.project.state_dir, config.machine_from_fields(fields))
        return Outcome(
            "ok",
            "hash of the model file saved",
            message=f"The SHA-256 of {path.parent.name}/{path.name} is {digest}. It was "
            "saved as the setting Model SHA-256. Compare it with the protocol record of "
            "the study.",
            next=({"text": "Back to the settings", "href": "/settings"},),
        )

    return start(
        request,
        "settings",
        "hash of the model file",
        {"file": path.name},
        work,
        writes=True,
    )


def _planned(request: Request) -> dict[str, str]:
    """The values of the generator that the plan of the study names, by the key of the
    setting. Empty without a study, without a plan or without the table."""
    try:
        plan = studyplan.load_ui(request.app.project.root).plan
    except ConfigurationError:
        return {}
    made = plan.generator if plan is not None else None
    if made is None:
        return {}
    return {
        key: str(getattr(made, key))
        for key, _label in guide.GENERATOR_KEYS
        if getattr(made, key) not in ("", None)
    }


def _proposals(request: Request, saved: dict[str, str]) -> dict[str, tuple[str, str]]:
    """What the page can read for the needed settings that are not set: the value and
    where it was read. Nothing is saved: the person compares and presses "Save"."""
    app = request.app
    found: dict[str, tuple[str, str]] = {
        key: (value, "the plan of the study names it, in regen/ui.toml")
        for key, value in _planned(request).items()
        if not saved[key]
    }
    missing = [key for key in _NEEDED if not saved[key] and key not in found]
    if not missing:
        return found
    if "model_sha256" in missing:
        try:
            ui = studyplan.load_ui(app.project.root)
            name = f"{ui.study_dir}/setup/model-sha256.txt" if ui.study else ""
            text = (app.project.root / name).read_text(encoding="utf-8") if name else ""
        except (ConfigurationError, OSError, ValueError):
            text = ""
        line = _HASH_LINE.match(text)
        if line:
            found["model_sha256"] = (
                line[1],
                f"read from {name}, which the setup of the study wrote",
            )
    if "model" in missing or "context_length" in missing:
        loaded = loaded_models(saved["endpoint"] or None, app.mock_model)
        if len(loaded) == 1:
            model, length = loaded[0]
            if "model" in missing:
                found["model"] = (
                    model,
                    "the one model that the model server has loaded",
                )
            if "context_length" in missing and saved["model"] in ("", model):
                found["context_length"] = (
                    str(length),
                    f"the model server reports it for the loaded model {model}",
                )
    return found


def settings_page(request: Request) -> Response:
    """``GET /settings``: the values of this machine. A ``machine.toml`` that cannot be
    read is said above an empty form, whose save writes the file anew. A needed value that
    is not set is proposed if the page can read it, and is saved only by the person."""
    try:
        values = _values(config.load_machine(request.app.project.state_dir))
        damaged = ""
    except ConfigurationError as exc:
        values = _values(config.MachineConfig())
        project = request.app.project
        damaged = (
            f'<p class="error">{html.esc(plain(exc, project.root, project.state_dir))} '
            "The file cannot be read, so the form is empty. Enter the values again and "
            "save: the file is then written anew.</p>"
        )
    proposed = _proposals(request, values)
    return render(
        request, "Settings", damaged + _settings_form(request, values, proposed)
    )


def _settings_form(
    request: Request,
    values: dict[str, str],
    proposed: dict[str, tuple[str, str]] | None = None,
) -> str:
    """The form of the settings with `values`, and what the step local still misses. A
    value of `proposed` stands in its empty field and is marked as not saved."""
    proposed = proposed or {}
    inner = "".join(
        _setting(
            key,
            label,
            (
                f"Proposed and not saved yet: {proposed[key][1]}. {hint}"
                if key in proposed
                else hint
            ),
            proposed[key][0] if key in proposed else values[key],
        )
        for key, label, hint in _FIELDS
    )
    study = _names_a_study(request)
    wanted = _NEEDED + (_OF_A_STUDY if study else ())
    needed = [
        label for key, label, _hint in _FIELDS if key in wanted and not values[key]
    ]
    offered = [label for key, label, _hint in _FIELDS if key in proposed]
    ready = (
        f'<p class="error">The step local cannot start yet. Missing: '
        f"{html.esc(', '.join(needed))}.</p>"
        if needed
        else "<p>The step local has the values that it needs from this page.</p>"
    )
    if study and any(not values[key] for key in _OF_A_STUDY):
        ready += (
            "<p>Choose the template and the reasoning mode that the record of the study "
            "names. An empty choice would be the default of the tool, which the record "
            "may not name, and nothing would say so.</p>"
        )
    if offered:
        ready += (
            f"<p>The form holds a proposed value for: {html.esc(', '.join(offered))}. "
            "Nothing is saved yet. Compare each value with the protocol record of the "
            'study, then press "Save".</p>'
        )
    return (
        "<p>These values belong to this clone on this machine. They are kept below the "
        "git directory and are never committed. Empty means not set.</p>"
        + ready
        + _sources(request, values, proposed)
        + _hash_chooser(request, values, proposed)
        + "<h2>Change a value by hand</h2>"
        + html.form("/settings", request.token, inner, "Save")
    )


def post_settings(request: Request) -> Response:
    """``POST /settings``: a job that writes ``machine.toml``."""
    app = request.app
    typed = {key: request.one(key).strip() for key, _label, _hint in _FIELDS}
    try:
        machine = config.machine_from_fields(typed)
    except ConfigurationError as exc:
        # the form again, with what was typed: one wrong field does not cost the others
        body = (
            f'<p class="error">{html.esc(exc)}</p>'
            '<p class="note">Nothing was changed. Correct the field and save again.</p>'
            + _settings_form(request, typed)
        )
        return render(request, "Settings", body, status_code=400)

    def work() -> Outcome:
        path = config.write_machine(app.project.state_dir, machine)
        return Outcome(
            "ok",
            "settings saved",
            message=f"{path.name} was written below the git directory. A new port "
            "takes effect at the next start.",
            next=(
                {"text": "Back to the study", "href": landing(app)},
                {"text": "Back to the settings", "href": "/settings"},
            ),
        )

    try:
        inputs = {k: v for k, v in _values(machine).items() if v}
        job = app.store.run(
            "settings", "Save the settings of this machine", inputs, work
        )
    except Busy as exc:
        return problem(request, 409, "Busy", str(exc))
    return redirect(f"/jobs/{job.id}")


# --- steps, commit and push -----------------------------------------------------


def _step(request: Request) -> tuple[steps.Step, steps.Context] | Response:
    step = steps.STEPS.get(request.groups[0])
    if step is None:
        return problem(request, 404, "Not found", "There is no such step.")
    root = request.app.project.root
    spec = load(root).spec
    if spec is None and step.needs_spec:
        return problem(
            request, 400, step.title, "The records do not load; see the start page."
        )
    ui = studyplan.load_ui(root)
    try:
        machine = config.load_machine(request.app.project.state_dir)
    except ConfigurationError as exc:
        if step.name == "local":  # the one step that reads the settings of this machine
            project = request.app.project
            return problem(
                request, 400, step.title,
                f"{plain(exc, project.root, project.state_dir)} Open the settings page "
                "and save the values again: the file is then written anew.",
            )  # fmt: skip
        machine = config.MachineConfig()
    return step, steps.Context(
        root, spec, ui.pilots, machine, ui.protocol, ui.study_dir, ui.plan
    )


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


def server_ready(local: config.LocalOptions) -> tuple[str, ...]:
    """What the model server says against the settings, before a run starts; empty if
    the run may start. See `babregen_slm.preflight.ready`."""
    return ready(
        str(local.model),
        int(local.context_length or 0),
        local.endpoint or config.DEFAULT_ENDPOINT,
    )


def job_title(step: steps.Step, context: steps.Context, values: dict) -> str:
    """The title of the job of a long step. A run of a study is named with its place in
    the plan, "Run 12 of 41: unit, seed 3", so that the bar and the page of the job say
    which run it is."""
    if step.name != "local" or not context.study:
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
    if step.name == "local":  # the one step that asks the model server
        against = server_ready(context.machine.local)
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
    writes = (
        (step.writes and phase == "write")
        or step.locks
        or bool(values.get("save") or values.get("write"))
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
    return sections.commit_job(
        request,
        f"Commit the files of {job.id}",
        {"job": job.id},
        lambda digest: commit.run_commit(root, job, digest),
    )


def post_push(request: Request) -> Response:
    """``POST /push/<job-id>``: push the branch to its upstream; a job of its own."""
    job = request.app.store.get(request.groups[0])
    if (
        job is None
        or job.kind not in ("commit", "review-commit")
        or job.exit_class != "ok"
    ):
        return problem(
            request, 404, "Not found", "There is no commit job with this id."
        )
    return sections.push_job(request, f"Push after {job.id}", {"job": job.id})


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
    _route("GET", r"/", start_page),
    _route("POST", r"/pilots", post_pilots),
    _route("GET", r"/overview", overview_page),
    _route("GET", r"/jobs", jobs_page),
    _route("GET", rf"/jobs/({JOB_ID.pattern})", job_page),
    _route("GET", r"/settings", settings_page),
    _route("POST", r"/settings", post_settings),
    _route("POST", r"/settings/hash", post_hash),
    _route("POST", r"/project", post_project),
    _route("GET", r"/study", study_page),
    _route("POST", r"/study/chain", post_chain),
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
    *review_pages.ROUTES,
    *coach_pages.ROUTES,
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
