# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The page of the coach: a question about the next action, or a failed command to explain.

The coach is a small language model on this machine (`babregen_slm.coach`). It is told the
next action of the study in the words of the page "Study" and what the person types into
the form, and nothing else: no file is opened for it, and no log of a job is passed to it.
While a gate of the project is blinded, the output that a person pastes is not passed to the
model either; the fixed list of known failures answers alone. While a step runs the model is
not asked, because the model server of a study serves one request at a time.

Every question is a job, so the list of jobs records what was asked and what was answered.
The coach runs no command and writes no file of the project.
"""

from __future__ import annotations

import re

from babregen import studyfacts, studyplan
from babregen._tools import ConfigurationError

from babregen_slm.coach import Situation, SlmCoach
from babregen_slm.lmstudio import LmStudioClient
from babregen_slm.ui import config, guide, html, status
from babregen_slm.ui.jobs import Outcome
from babregen_slm.ui.project import Project, load
from babregen_slm.ui.web import App, Request, Response, Route, render, start

__all__ = [
    "DEFAULT_ENDPOINT",
    "MAX_TEXT",
    "ROUTES",
    "blinded",
    "coach_of",
    "situation",
    "situation_of",
]

DEFAULT_ENDPOINT = "http://127.0.0.1:1234"
"""The model server that is asked if the settings name none."""

MAX_TEXT = 8000
"""The most characters of a question or of pasted output that a request may hold."""

_OPEN_GATE = ("check", "none")
"""The next steps of a gate whose ratings are complete: it is no longer blinded."""


def blinded(reviews: tuple[status.ReviewDir, ...]) -> bool:
    """Whether a gate of the project is not rated to its end.

    A gate whose status cannot be made counts as blinded: what is not known is not
    assumed to be open.
    """
    return any(
        review.kind == "gate"
        and (review.raw is None or review.raw.next_step not in _OPEN_GATE)
        for review in reviews
    )


def situation_of(project: Project, busy: bool) -> Situation:
    """What the coach is told about the project: the next action of the study, as the
    page "Study" says it.

    Args:
        project: The project.
        busy: Whether a step runs, which may hold the model server.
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
    found = studyfacts.find_results(root, ui.study_dir)
    reviews = status.review_dirs(loaded.spec, found)
    if not ui.study_dir:
        return Situation(
            project=project.name,
            protocol=ui.protocol,
            title="name the study directory on the start page",
            blinded=blinded(reviews),
            busy=busy,
        )
    action, _, _ = guide.decide(
        root, loaded.spec, ui, _machine(project), found, reviews, project.prefix
    )
    return Situation(
        project=project.name,
        study=ui.study_dir,
        protocol=ui.protocol,
        lead=action.lead,
        title=action.title,
        who=guide.WHO[action.who],
        text=action.text,
        command=action.command,
        blinded=blinded(reviews),
        busy=busy,
    )


def situation(app: App) -> Situation:
    """`situation_of` for the project of the server; a long step that runs makes it busy."""
    return situation_of(app.project, app.store.runner.running() is not None)


def _machine(project: Project) -> config.MachineConfig:
    try:
        return config.load_machine(project.state_dir)
    except ConfigurationError:
        return config.MachineConfig()


def coach_of(project: Project, mock: bool = False) -> SlmCoach:
    """The coach of the project, with the model and the endpoint of its settings.

    Args:
        project: The project.
        mock: Whether the coach answers with a fixed text and asks no model server.
    """
    local = _machine(project).local
    client = LmStudioClient(local.endpoint or DEFAULT_ENDPOINT, mock=mock)
    return SlmCoach(client, local.model or ("mock-model" if mock else None))


def _area(name: str, label: str) -> str:
    return (
        f'<p><label>{html.esc(label)}<br><textarea name="{name}" rows="6" cols="80" '
        f'maxlength="{MAX_TEXT}" required></textarea></label></p>'
    )


def coach_page(request: Request) -> Response:
    """``GET /coach``: the two forms of the coach and what it is told."""
    now = situation(request.app)
    parts = [
        (
            '<p class="note">The coach is a small language model on this machine. It '
            "explains; it runs no command and writes no file. It is told the lines below "
            "and what you type, and it opens no file of the project.</p>"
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
            '<p class="note">A gate is blinded. Output that you paste is not passed to '
            "the model; the fixed list of known failures answers.</p>"
        )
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
            f"occurs, as one block of {html.esc(now.study)}/deviations.toml. The form "
            "makes the block from your words and the lines for a terminal that append "
            "it. Nothing is written by this page.</p>"
        )
        parts.append(
            html.form(
                "/coach/deviation",
                request.token,
                '<p><label>Id, counting your entries: D1, D2, ...<br><input type="text" '
                'name="id" value="D1" maxlength="20" required></label></p>'
                "<p><label>Clause of the protocol record<br>"
                '<input type="number" name="clause" min="1" max="99" required></label></p>'
                + _area("text", "What the clause says, what happened, and when"),
                "Make the entry",
            )
        )
    else:
        parts.append(
            '<p class="note">The file of the deviations belongs to a study. Name the '
            "study directory on the start page first.</p>"
        )
    return render(request, "Coach", "".join(parts))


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
            texts=(
                {"title": "You wrote", "text": text},
                {"title": "The coach", "text": reply.content},
            ),
            next=({"text": "Back to the coach", "href": "/coach"},),
        )

    first = re.sub(r"\s+", " ", request.one(name)).strip()[:80]
    return start(request, "coach", title, {"begins": first}, work)


def post_ask(request: Request) -> Response:
    """``POST /coach/ask``: one question, answered as a job."""
    return _answer(request, "question", "question to the coach")


def post_diagnose(request: Request) -> Response:
    """``POST /coach/diagnose``: the output of a failed command, explained as a job."""
    return _answer(request, "output", "failed command for the coach")


def post_deviation(request: Request) -> Response:
    """``POST /coach/deviation``: the block of a deviation from the words of the person,
    with the lines for a terminal that append it. The page writes no file."""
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
        draft = coach.draft_deviation(
            int(clause), text, request.one("id").strip(), polish=not now.busy
        )
        target = f"{now.study}/deviations.toml"
        lines = f"cat >> {target} <<'EOF'\n{draft.block}EOF"
        texts = [
            {"title": "Type this in a terminal, in the project root", "text": lines},
            {
                "title": "After the commit of the machine part, a later entry gets a "
                "commit of its own",
                "text": f'git add {target} && git commit -m "study: a deviation"',
            },
        ]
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
            "entry made, nothing written",
            message="The entry holds your words. Nothing was written: the lines for a "
            "terminal append it to the file of the deviations.",
            texts=tuple(texts),
            next=({"text": "Back to the coach", "href": "/coach"},),
        )

    first = re.sub(r"\s+", " ", request.one("text")).strip()[:80]
    return start(request, "coach", "entry of a deviation", {"begins": first}, work)


ROUTES: tuple[Route, ...] = (
    Route("GET", re.compile(r"/coach"), coach_page),
    Route("POST", re.compile(r"/coach/ask"), post_ask),
    Route("POST", re.compile(r"/coach/diagnose"), post_diagnose),
    Route("POST", re.compile(r"/coach/deviation"), post_deviation),
)
