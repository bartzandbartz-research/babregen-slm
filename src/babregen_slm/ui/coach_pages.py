# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The page of the coach: a question about the next action, or a failed command to explain.

The coach is a small language model on this machine (`babregen_slm.coach`). It is told the
next action of the study in the words of the page "Study", what the person types into the
form, and excerpts of the documentation of babregen and babregen-slm from the corpus of the
package (`babregen_slm.corpus`), and nothing else: no file of the project is opened for it,
and no log of a job is passed to it. While a gate or a coding of the project is blinded, nothing that a
person types is passed to the model, and no excerpt is searched; the fixed list of known
failures answers alone. While a step runs the model is not asked either, because the model
server of a study serves one request at a time.

Every question is a job, so the list of jobs records what was asked and what was answered.
The coach runs no command and writes no file of the project.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen import jsonout, studyfacts, studyplan
from babregen._tools import ConfigurationError
from babregen.commands import add_deviation
from babregen.spec import SpecError

from babregen_slm.coach import (
    SYSTEM_PROMPT,
    Answer,
    Situation,
    SlmCoach,
    compose,
)
from babregen_slm.lmstudio import LmStudioClient
from babregen_slm.ui import commit, config, guide, html, prose, state, status
from babregen_slm.ui.jobs import JOB_ID, Outcome
from babregen_slm.ui.project import Project, load
from babregen_slm.ui.web import (
    App,
    Request,
    Response,
    Route,
    is_typed,
    problem,
    redirect,
    render,
    start,
)

__all__ = [
    "DEFAULT_ENDPOINT",
    "MAX_TEXT",
    "ROUTES",
    "blinded",
    "blinded_by",
    "coach_of",
    "local_model",
    "situation",
    "situation_of",
]

DEFAULT_ENDPOINT = config.DEFAULT_ENDPOINT
"""The model server that is asked if ``machine.toml`` names none."""

MAX_TEXT = 8000
"""The most characters of a question or of pasted output that a request may hold."""

_OPEN = ("commit", "none")
"""The next steps of a gate or a coding whose answers are taken in: its draw is open, and it
is no longer blinded. Before that, from its start on, it is blinded: what the coach or pi
says could steer the answers."""


def blinded_by(reviews: tuple[status.ReviewDir, ...]) -> tuple[str, ...]:
    """What is blinded: ``gate`` and ``coding``, in that order, each if a directory of that
    kind is not answered to its end.

    A directory whose status cannot be made counts as blinded: what is not known is not
    assumed to be open. A directory of another version of babregen, or one that an earlier
    babregen wrote (`status.NOT_READ`), blinds nothing: this interface takes no answer
    into it.
    """
    shut = {
        review.kind
        for review in reviews
        if review.stage != status.NOT_READ
        and (
            review.raw is None
            or (
                review.raw.next_step not in _OPEN
                and review.raw.stage != "other-version"
            )
        )
    }
    return tuple(kind for kind in ("gate", "coding") if kind in shut)


def blinded(reviews: tuple[status.ReviewDir, ...]) -> bool:
    """Whether a gate or a coding of the project is not rated or answered to its end."""
    return bool(blinded_by(reviews))


def situation_of(
    project: Project, busy: bool, study: state.StudyState | None = None
) -> Situation:
    """What the coach is told about the project: the next action of the study, as the
    page "Study" says it.

    Args:
        project: The project.
        busy: Whether a step runs, which may hold the model server.
        study: The state of the study if the request has made it already
            (`babregen_slm.ui.state.of_request`); made here otherwise.
    """
    root = project.root
    loaded = load(root)
    try:
        ui = studyplan.load_ui(root)
    except ConfigurationError:
        ui = studyplan.UiConfig()
    if loaded.spec is None:
        return Situation(
            project=project.name,
            lead="Stop",
            title="the records of the project do not load",
            text="babregen check names every problem.",
            busy=busy,
        )
    if not ui.study_dir:
        shut = blinded_by(
            status.review_dirs(loaded.spec, studyfacts.find_results(root, ""))
        )
        return Situation(
            project=project.name,
            protocol=ui.protocol,
            title="name the study directory on the setup page",
            blinded=bool(shut),
            blinded_by=shut or ("gate",),
            busy=busy,
        )
    study = study or state.study_state(project)
    if study is None:
        return Situation(
            project=project.name,
            lead="Stop",
            title="the records of the study do not load",
            text="babregen check names every problem.",
            busy=busy,
        )
    action = study.action
    shut = blinded_by(study.reviews)
    return Situation(
        project=project.name,
        study=ui.study_dir,
        protocol=ui.protocol,
        lead=action.lead,
        title=action.title,
        who=guide.WHO[action.who],
        text=action.text,
        command=action.command,
        blinded=bool(shut),
        blinded_by=shut or ("gate",),
        busy=busy,
        finished=study.finished,
        upstream=commit.repository(root).upstream or "",
    )


def situation(app: App, request: Request | None = None) -> Situation:
    """`situation_of` for the project of the server; a long step that runs makes it busy.
    With the `request` that holds the state of the study, that state is used."""
    study = state.of_request(request) if request is not None else None
    return situation_of(app.project, app.store.runner.running() is not None, study)


def _machine(project: Project) -> config.MachineConfig:
    try:
        return config.load_machine(project.state_dir)
    except ConfigurationError:
        return config.MachineConfig()


def _plan_model(project: Project) -> str:
    """The model of ``[plan.generator]``; ``""`` if the plan names none or does not load."""
    try:
        plan = studyplan.load_ui(project.root).plan
    except ConfigurationError:
        return ""
    return plan.generator.model if plan is not None and plan.generator else ""


def local_model(project: Project) -> tuple[str, str, int | None]:
    """The model of ``[plan.generator]``, the endpoint of the machine and the context length
    of the plan: what pi is configured from (`babregen_slm.ui.pi_pages`).

    Returns:
        tuple[str, str, int | None]: The model, ``""`` if the plan names none; the endpoint;
        the context length, ``None`` if the plan leaves it open.
    """
    try:
        plan = studyplan.load_ui(project.root).plan
    except ConfigurationError:
        plan = None
    generator = plan.generator if plan is not None else None
    endpoint = _machine(project).local.endpoint or DEFAULT_ENDPOINT
    if generator is None:
        return "", endpoint, None
    return generator.model, endpoint, generator.context_length


def coach_of(project: Project, mock: bool = False) -> SlmCoach:
    """The coach of the project, with the model of its plan and the endpoint of its machine.

    Args:
        project: The project.
        mock: Whether the coach answers with a fixed text and asks no model server.
    """
    local = _machine(project).local
    client = LmStudioClient(local.endpoint or DEFAULT_ENDPOINT, mock=mock)
    return SlmCoach(client, _plan_model(project) or ("mock-model" if mock else None))


def _texts(shown: str, reply) -> tuple[dict[str, str], ...]:
    """The texts of an answer for the page of its job: the words of the person, the
    answer, and the excerpts of the documentation that the model was given."""
    texts = [
        {"title": "You wrote", "text": shown},
        {"title": "The coach", "text": reply.content},
    ]
    if isinstance(reply, Answer) and reply.excerpts:
        texts.append(
            {
                "title": "Excerpts of the documentation that the model was given",
                "text": "\n\n".join(
                    f"{chunk.label}\n{chunk.text}" for chunk in reply.excerpts
                ),
            }
        )
    return tuple(texts)


def _area(name: str, label: str) -> str:
    return (
        f'<p><label>{html.esc(label)}<br><textarea name="{name}" rows="6" cols="80" '
        f'maxlength="{MAX_TEXT}" required></textarea></label></p>'
    )


CHOOSE_CLAUSE = "choose the clause that was deviated from"
"""The first entry of the list of the clauses in the form of a deviation."""


def _clause_field(project: Project, protocol: str) -> str:
    """The field of the clause in the form of a deviation: the numbered clauses of the
    protocol record as a list, each with its number and its title, under a first entry
    that says what to choose. No clause is chosen for the person. A record that does not
    load or holds no numbered clause gets a field for the number."""
    spec = load(project.root).spec
    record = spec.decisions.get(protocol) if spec is not None else None
    found = jsonout.clauses(record.decision)["clauses"] if record is not None else []
    if not isinstance(found, list) or not found:
        field = (
            '<input type="number" name="clause" min="1" max="99" placeholder="number" '
            "required>"
        )
    else:
        options = [(str(c["n"]), f"({c['n']}) {c['title']}") for c in found]
        field = str(html.select("clause", options, blank=CHOOSE_CLAUSE, required=True))
    return f'<p><label class="text">Clause of the protocol record{field}</label></p>'


def coach_page(request: Request) -> Response:
    """``GET /coach``: the two forms of the coach and what it is told."""
    now = situation(request.app)
    parts = [
        (
            '<p class="note">The coach is a small language model on this machine. It '
            "explains; it runs no command and writes no file. It is told the lines below, "
            "excerpts of the documentation of babregen and babregen-slm, and what you "
            "type. It opens no file of the project, and the excerpts come from a fixed "
            "file of the package that holds no study data.</p>"
        ),
        f'<pre class="log">{html.esc(now.lines())}</pre>',
    ]
    if now.busy:
        parts.append(
            '<p class="note">A step runs. The model is not asked until it ends; the '
            "fixed list of known failures answers.</p>"
        )
    if now.blinded:
        parts.append(
            f'<p class="note">{html.esc(now.what.capitalize())} is blinded. Output that you '
            "paste is not passed to the model; the fixed list of known failures answers.</p>"
        )
    # the last exchange of the panel, by the rule of the panel; this page does not reload
    last, _ = _last(request.app, now, request.path, False)
    if last:
        parts.append(f"<h2>The last answer of the panel</h2>{last}")
    told = _told(now)
    if request.app.proposals is None:
        parts += told
    else:
        offer, first = request.app.proposals(request, now)
        parts += [offer, *told] if first else [*told, offer]
    parts.append("<h2>Ask about the next action</h2>")
    parts.append(
        html.form(
            "/coach/ask", request.token, _area("question", "Your question"), "Ask"
        )
    )
    parts.append("<h2>Explain a failed command</h2>")
    parts.append(
        html.form(
            "/coach/diagnose",
            request.token,
            _area("output", "The output of the command, as the terminal printed it"),
            "Explain",
        )
    )
    parts.append("<h2>Write down a deviation</h2>")
    if now.study:
        parts.append(
            '<p class="note">A deviation from the protocol record is entered when it '
            f"occurs, as one block of {html.esc(now.study)}/deviations.toml. The button "
            "appends the block with your words, through babregen add deviation, which "
            "counts the ids. An earlier block stays as it is. If no other file of the "
            "study waits for a commit, the file is committed by itself; otherwise it "
            "goes into the commit of those files.</p>"
        )
        parts.append(
            html.form(
                "/coach/deviation",
                request.token,
                _clause_field(request.app.project, now.protocol)
                + _area("text", "What the clause says, what happened, and when"),
                f"Append the deviation to {now.study}/deviations.toml",
            )
        )
    else:
        parts.append(
            '<p class="note">The file of the deviations belongs to a study. Name the '
            "study directory on the setup page first.</p>"
        )
    return render(request, "Coach", "".join(parts))


def _told(now: Situation) -> list[str]:
    """What the model is told when the button "Explain this step" is pressed: the system
    text and the whole prompt, with the excerpts and their sources, in a closed
    ``<details>`` element so that the forms below it need no scrolling. A question of your
    own gets excerpts of its own, which its answer shows. While a gate or a coding is blinded or a
    step runs the model is not asked and no excerpt is searched, so none is shown."""
    if now.blinded or now.busy:
        return []
    prompt, excerpts = compose(EXPLAIN, now, of_step=True)
    found = (
        "".join(f"<li>{html.esc(chunk.label)}</li>" for chunk in excerpts)
        or "<li>no page of the documentation matches</li>"
    )
    return [
        (
            "<details><summary>What the model is told</summary>"
            '<p class="note">This is the whole text for the button Explain this step: '
            "the rules, then the lines above, the excerpts and the fixed question. The "
            "excerpts are searched with the words of the next action. A question of "
            "your own gets excerpts of its own, and its answer lists them.</p>"
            f'<pre class="log">{html.esc(SYSTEM_PROMPT)}</pre>'
            f'<pre class="log">{html.esc(prompt)}</pre>'
            f"<p>Sources of the excerpts:</p><ul>{found}</ul></details>"
        )
    ]


def _text(request: Request, name: str) -> str:
    text = request.one(name).replace("\r\n", "\n").strip()
    if not text:
        raise ValueError(f"the field {name} is empty")
    if len(text) > MAX_TEXT:
        raise ValueError(f"the field {name} holds more than {MAX_TEXT} characters")
    return text


def _answer(request: Request, name: str, title: str) -> Response:
    app = request.app
    now = situation(app)  # before the job: the job of the question is no step
    coach = coach_of(app.project, app.mock_model)

    def work() -> Outcome:
        text = _text(request, name)
        reply = (
            coach.ask(text, now) if name == "question" else coach.diagnose(text, now)
        )
        asked = "the model " + reply.model if reply.source != "fallback" else "no model"
        return Outcome(
            "ok",
            f"answered by {asked}",
            message=f"Answered by {asked}. The coach explains; the checks of babregen "
            "decide.",
            texts=_texts(text, reply),
            next=({"text": "Back to the coach", "href": "/coach"},),
        )

    first = re.sub(r"\s+", " ", request.one(name)).strip()[:80]
    return start(request, "coach", title, {"begins": first}, work)


def post_ask(request: Request) -> Response:
    """``POST /coach/ask``: one question, answered as a job. From the panel of a page the
    answer comes into that panel; from the page of the coach it is a page of its own."""
    if "page" in request.form:
        try:
            text = _text(request, "question")
        except ValueError as exc:
            return problem(request, 400, "Coach", str(exc))
        return _aside(
            request,
            "question to the coach",
            text,
            lambda coach, now: coach.ask(text, now),
        )
    return _answer(request, "question", "question to the coach")


# --- the panel of every page ------------------------------------------------------------

_ONE = threading.Lock()
"""One question of the panel at a time: the model server serves one request."""

_PAGE = re.compile(r"/(?!/)[A-Za-z0-9/_.-]*")
"""The path of a page of the interface, to which the panel leads back."""

EXPLAIN = (
    "Explain the next action of the study in plain words: what it does, why it comes "
    "now, and what I will see when it is done."
)
"""The fixed question of the button "Explain this step"."""


def _asked_at(now: Situation) -> str:
    """The next action of the study in one line: what an answer of the panel was asked
    about, kept with its job."""
    return f"{now.lead}: {now.title}"


def _aside(request: Request, title: str, shown: str, ask) -> Response:
    """Answer in a thread of its own, outside the lock of the project, and lead back to
    the page of the panel at once. `ask` gets the coach and the situation."""
    app = request.app
    page = request.one("page")
    if not _PAGE.fullmatch(page):
        return problem(
            request, 400, "Coach", "The panel names no page of the interface."
        )
    if not _ONE.acquire(blocking=False):
        return problem(
            request,
            409,
            "Coach",
            "The coach is still answering the question before. Wait for its answer.",
        )
    try:
        now = situation(app, request)  # as the panel reads it
        coach = coach_of(app.project, app.mock_model)
        job = app.store.create(
            "coach", title, {"begins": shown[:80], "at": _asked_at(now)}
        )
    except BaseException:
        _ONE.release()
        raise

    def work() -> None:
        try:
            try:
                reply = ask(coach, now)
                by = (
                    "the model " + reply.model
                    if reply.source != "fallback"
                    else "no model"
                )
                outcome = Outcome(
                    "ok",
                    f"answered by {by}",
                    message=f"Answered by {by}. The coach explains; the checks of "
                    "babregen decide.",
                    texts=_texts(shown, reply),
                )
            except Exception as exc:  # noqa: BLE001 - the panel says what failed
                outcome = Outcome("failed", f"the coach did not answer: {exc}"[:300])
            app.store.finish(job, outcome)
        finally:
            _ONE.release()

    app.coach_job = job.id
    threading.Thread(target=work, daemon=True, name="coach").start()
    return redirect(f"{page}#coach")


def _failure(app: App, page: str) -> str:
    """The words of the page of a failed job: its title and how it ended. Empty if `page`
    is no such page."""
    found = re.fullmatch(r"/jobs/(.+)", page)
    job = app.store.get(found[1]) if found and JOB_ID.fullmatch(found[1]) else None
    if job is None or job.running:
        return ""
    if job.exit_class not in ("failed", "interrupted"):
        return ""
    return f"{job.title}: {job.exit_class}. {job.summary}"


def post_explain(request: Request) -> Response:
    """``POST /coach/explain``: the fixed question about the next action, or, with
    ``failure``, the explanation of the failed job whose page the panel stands on. The
    coach is told the words of that page and nothing else."""
    if request.one("failure"):
        words = _failure(request.app, request.one("page"))
        if not words:
            return problem(request, 400, "Coach", "This page shows no failed job.")
        return _aside(
            request,
            "failed job for the coach",
            words,
            lambda coach, now: coach.diagnose(words, now),
        )
    return _aside(
        request,
        "step for the coach",
        EXPLAIN,
        lambda coach, now: coach.ask(EXPLAIN, now, of_step=True),
    )


def _last(app: App, now: Situation, page: str, again: bool) -> tuple[str, bool]:
    """The last exchange of the panel as HTML, and whether its answer is awaited.

    `page` is the path of the page that shows it, and `again` says whether that page loads
    itself again while the answer is awaited. A page with fields does not, so the note
    says that the answer is there after a reload. The link is the path of the page
    without ``#coach``: a browser that already stands at that address with the same
    fragment would scroll and load nothing.

    An answer is shown only while the next action of the study is the one that it was
    asked at. After that the panel says at which action it was asked and links its page:
    an explanation of an earlier step beside a later one reads as one of the later step.
    """
    job = app.store.get(app.coach_job) if app.coach_job else None
    if job is None:
        return "", False
    at = str(job.inputs.get("at", ""))
    if not job.running and at != _asked_at(now):
        return (
            '<p class="note">The last answer was asked at an earlier action of the '
            f"study ({html.esc(at)}) and is not shown here. "
            f"{html.link(f'/jobs/{job.id}', 'The page of this answer')}.</p>"
        ), False
    if job.running:
        if again:
            how = (
                "The page loads again until the answer is here, or "
                f"{html.link(page, 'load it yourself')}."
            )
        else:
            how = (
                "This page holds fields and does not load itself again. The answer is "
                f"shown after a reload: {html.link(page, 'load this page again')}."
            )
        return f'<p class="note">The coach is answering. {how}</p>', True
    result = app.store.result(job.id) or {}
    texts = {t.get("title"): t.get("text", "") for t in result.get("texts", [])}
    if "The coach" not in texts:
        return f'<p class="error">{html.esc(job.summary)}</p>', False
    shown = (
        f'<p class="asked">{html.esc(texts.get("You wrote", ""))}</p>'
        f'<div class="answer">{prose.render_answer(texts["The coach"])}</div>'
        f'<p class="note">{html.esc(job.summary.capitalize())}, {html.esc(job.ended)}. '
        f"{html.link(f'/jobs/{job.id}', 'The page of this answer')}.</p>"
    )
    return shown, False


def panel(request: Request, reloads: bool = False) -> tuple[str, bool]:
    """The coach beside a page: what it may be asked now, and its last answer.

    A page that loads itself again holds no field for a question: the reload would
    empty it. The buttons stay, and the page of the coach takes the question. A page with
    fields (`is_typed`) does not load itself again for an answer; while one is awaited
    there, the panel holds no field and says how to see the answer.

    Args:
        request: The request of the page.
        reloads: Whether the page loads itself again.

    Returns:
        tuple[str, bool]: The panel as HTML, and whether an answer is awaited. The page of
            the coach itself has no panel: it holds the forms.
    """
    app, page = request.app, request.path
    if page.startswith("/coach"):
        return "", False
    try:
        now = situation(app, request)
    except (ConfigurationError, OSError):
        return "", False  # a project that does not load still gets its pages
    hidden = f'<input type="hidden" name="page" value="{html.esc(page)}">'
    parts = [
        '<aside id="coach" class="coach"><h2>Coach</h2>',
        (
            '<p class="note">A small language model on this machine. It explains and '
            "decides nothing. It is told the next action of the study, excerpts of the "
            "documentation, and what you type. It opens no file.</p>"
        ),
    ]
    silent = ""
    if now.busy:
        silent = "A step runs: the model is not asked. The fixed list of known failures answers."
    elif now.blinded:
        silent = (
            f"{now.what.capitalize()} is blinded: the model is not asked until its "
            "answers are taken in. The fixed list of known failures answers."
        )
    if silent:
        parts.append(f'<p class="note">{html.esc(silent)}</p>')
    parts.append(
        str(html.form("/coach/explain", request.token, hidden, "Explain this step"))
    )
    if _failure(app, page):
        parts.append(
            str(
                html.form(
                    "/coach/explain",
                    request.token,
                    hidden + '<input type="hidden" name="failure" value="on">',
                    "Explain this failure",
                )
            )
        )
    again = reloads or not is_typed(page)  # as `render` decides it
    last, awaited = _last(app, now, page, again)
    if not silent and (reloads or (awaited and again)):
        parts.append(
            '<p class="note">This page loads itself again, so it holds no field for a '
            f"question. {html.link('/coach', 'Ask on the page of the coach')}.</p>"
        )
    elif not silent and not awaited:
        parts.append(
            str(
                html.form(
                    "/coach/ask",
                    request.token,
                    hidden
                    + '<p><label>Your question<br><textarea name="question" rows="3" '
                    f'maxlength="{MAX_TEXT}" required></textarea></label></p>',
                    "Ask",
                )
            )
        )
    parts.append(last)
    parts.append(
        f"<p>{html.link('/coach', 'Write down a deviation')} and see what the coach is "
        "told.</p></aside>"
    )
    return "".join(parts), awaited


def post_diagnose(request: Request) -> Response:
    """``POST /coach/diagnose``: the output of a failed command, explained as a job."""
    return _answer(request, "output", "failed command for the coach")


DEVIATION_MESSAGE = "study: a deviation"
"""The message of the commit that holds a deviation alone."""


def _commit_alone(root: Path, study: str, target: str) -> str:
    """Commit the file of the deviations by itself if nothing else of the study waits for a
    commit, and say what was done.

    While other files of the study are not committed, the file goes into their commit: the
    commit of the machine part takes it. After that commit the study directory is clean,
    and a file that stays uncommitted there would stop the next part, so the entry gets a
    commit of its own. Only this one file is committed.
    """
    mine = _git.prefix(root) + target  # git names a file from the top of the repository
    others = [f for _state, f in _git.status_entries(root, [study]) if f != mine]
    if others:
        return (
            "Nothing was committed: the file is committed with the other files of the "
            "study that wait for their commit."
        )
    try:
        plan = commit.plan_files(root, [target], DEVIATION_MESSAGE)
        done = commit.run_plan(root, plan, plan.digest)
    except ConfigurationError as exc:
        return (
            f"The file could not be committed: {exc} Commit it in a terminal with "
            f'git add {target} && git commit -m "{DEVIATION_MESSAGE}".'
        )
    return f"It was committed by itself: {done.message}"


def post_deviation(request: Request) -> Response:
    """``POST /coach/deviation``: append one deviation to ``deviations.toml`` of the study.

    The block holds the words of the person and is written by babregen
    (``babregen add deviation``), which counts the ids and leaves earlier blocks as they
    are. A wording of the model stands beside it and never inside it. The file is
    committed by itself if no other file of the study waits for a commit
    (`_commit_alone`).
    """
    app = request.app
    now = situation(app)
    # while a step runs the model server is held: the block needs no model
    coach = coach_of(app.project, app.mock_model)

    def work() -> Outcome:
        if not now.study:
            raise ValueError("no study directory is named, so there is no file")
        text = _text(request, "text")
        clause = request.one("clause").strip()
        if not clause.isdigit() or not 1 <= int(clause) <= 99:
            raise ValueError("the clause is a number of the protocol record")
        try:
            path, block_id, block = add_deviation.append(
                app.project.root / now.study, int(clause), text
            )
        except (SpecError, ConfigurationError) as exc:
            raise ValueError(str(exc)) from exc
        target = path.relative_to(app.project.root).as_posix()
        texts = [{"title": f"The block that was appended to {target}", "text": block}]
        kept = _commit_alone(app.project.root, now.study, target)
        draft = coach.draft_deviation(int(clause), text, block_id, polish=not now.busy)
        if draft.suggestion:
            texts.append(
                {
                    "title": "A wording that the model proposes. It is no part of the "
                    "entry",
                    "text": draft.suggestion,
                }
            )
        return Outcome(
            "ok",
            f"deviation {block_id} appended",
            message=f"The deviation {block_id} was appended to {target} with your "
            f"words. {kept}",
            texts=tuple(texts),
            next=({"text": "Back to the coach", "href": "/coach"},),
        )

    first = re.sub(r"\s+", " ", request.one("text")).strip()[:80]
    return start(
        request, "coach", "entry of a deviation", {"begins": first}, work, writes=True
    )


ROUTES: tuple[Route, ...] = (
    Route("GET", re.compile(r"/coach"), coach_page),
    Route("POST", re.compile(r"/coach/ask"), post_ask),
    Route("POST", re.compile(r"/coach/explain"), post_explain),
    Route("POST", re.compile(r"/coach/diagnose"), post_diagnose),
    Route("POST", re.compile(r"/coach/deviation"), post_deviation),
)
