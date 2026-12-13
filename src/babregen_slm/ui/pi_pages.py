# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The coach proposes changes through pi, and a person applies them with one named click.

pi (`babregen_slm.pi`) is an optional coding agent. A turn is a job: pi works in a git
worktree of the project at ``HEAD`` below the state directory, never in the clone. After the
turn the clone is compared with what it was before, and the tool events are checked. If all
is well, the page of the coach shows the difference of the worktree and one button, named by
the number of files it copies. The press copies exactly those files into the clone, commits
nothing and removes the worktree.

pi never runs beside a step. While a gate or a coding is blinded, while a step or a chain
runs, or while the records of the project do not load, the section is not offered, a request is
refused, and a pi that runs is stopped when a step begins (`stop_for_work`, called by the job
store for every job that is not a question or a turn).

The text of the model is shown escaped. It never becomes a command, an argument, a path or a
button: the command line of pi is built from the plan, and the files of a proposal are those
that git finds in the worktree.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

from babregen._tools import ConfigurationError

import babregen_slm.pi as pi  # noqa: PLR0402 - the check reads "from babregen_slm import" as the root package
import babregen_slm.proposal as proposal  # noqa: PLR0402 - the check reads "from babregen_slm import" as the root package
from babregen_slm.coach import Situation
from babregen_slm.ui import coach_pages, html
from babregen_slm.ui.jobs import Outcome
from babregen_slm.ui.web import (
    App,
    Request,
    Response,
    Route,
    problem,
    start,
)

__all__ = [
    "NPM_LINE",
    "ROUTES",
    "TURN_SECONDS",
    "Desk",
    "desk_of",
    "section",
    "stop_for_work",
    "why_not",
]

NPM_LINE = "npm install -g --ignore-scripts @earendil-works/pi-coding-agent"
"""How pi is installed, as the README of pi 1.10.0 gives it."""

TURN_SECONDS = 600.0
"""The seconds that one turn may take."""

_MADE = threading.Lock()


class Desk:
    """What the server knows of pi: the process of a turn, the worktree and what is to be
    told. One per server.

    Attributes:
        lock: Held while a process is started or registered, and by `stop_for_work`.
        session: The running pi, or ``None``.
        running: Whether a turn is under way.
        base: The commit of the worktree; ``""`` if there is no worktree.
        notice: A sentence that the page shows in red: why pi was stopped, or what broke a rule.
        job: The id of the last turn.
    """

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.session: pi.Session | None = None
        self.running = False
        self.base = ""
        self.notice = ""
        self.job = ""


def desk_of(app: App) -> Desk:
    """The `Desk` of the server; made on first use."""
    with _MADE:
        if app.pi is None:
            app.pi = Desk()
        return app.pi


def _base(app: App) -> Path:
    return app.project.state_dir / "pi"


def _worktree(app: App) -> Path:
    return _base(app) / "worktree"


def _cwd(app: App) -> Path:
    """The working directory of pi: the project inside the worktree."""
    return _worktree(app) / app.project.prefix.rstrip("/")


def why_not(app: App, now: Situation) -> str:
    """Why pi may not run now, as a sentence; ``""`` if it may. This is the state in which
    the coach steps back: a gate or a coding that is blinded, a step that runs, a chain, an
    action in the server, or records that do not load (the gates are then unknown)."""
    if now.lead == "Stop":
        return "The records of the project do not load, so it is not known whether a gate is blinded."
    if now.blinded:
        return "A gate or a coding is blinded until its last rating is taken in."
    if now.busy or app.chain is not None or app.store.current() is not None:
        return "A step or a chain runs. The model server serves one request at a time."
    return ""


def stop_for_work(app: App, kind: str) -> None:
    """Stop pi because a step begins: called by the job store before a job of any kind but
    a question or a turn exists, and by the press of a part. The worktree goes with it, since
    the check of the turn cannot be completed."""
    desk = app.pi
    if desk is None:
        return
    with desk.lock:
        session = desk.session
    if session is None:
        return
    why = f"A step began ({kind}). pi works only while no step runs and no gate is blinded."
    session.stop(why)


def _discard(app: App, desk: Desk) -> None:
    pi.remove_worktree(app.project.root, _worktree(app))
    desk.base = ""


def _text(request: Request) -> str:
    text = request.one("request").replace("\r\n", "\n").strip()
    if not text:
        raise ValueError("the request is empty")
    if len(text) > coach_pages.MAX_TEXT:
        raise ValueError(
            f"the request holds more than {coach_pages.MAX_TEXT} characters"
        )
    return text


# --- a turn ----------------------------------------------------------------------------


def _log(turn: pi.Turn) -> dict:
    return {
        "title": "What pi did with its tools",
        "headers": ["tool", "paths"],
        "rows": [[c.name, ", ".join(c.paths) or "none"] for c in turn.tools],
    }


def _turn(
    app: App, desk: Desk, job, text: str, exe: str, model: str, endpoint: str, window
) -> None:
    """The work of a turn; it ends the job. The thread that runs it never raises."""
    root, worktree, cwd = app.project.root, _worktree(app), _cwd(app)
    session: pi.Session | None = None
    try:
        outcome = _run(
            app, desk, text, exe, model, endpoint, window, root, worktree, cwd
        )
    except (pi.PiError, ConfigurationError, OSError, ValueError) as exc:
        outcome = Outcome("failed", f"pi did not run: {exc}"[:300], message=str(exc))
        desk.notice = outcome.message
    except Exception as exc:  # noqa: BLE001 - a crash is the result of the job
        outcome = Outcome("failed", f"crash: {type(exc).__name__}: {exc}"[:300])
        desk.notice = outcome.summary
    finally:
        with desk.lock:
            session, desk.session = desk.session, None
        if session is not None:
            session.stop("the turn is over")
        desk.running = False
    app.store.finish(job, outcome)


def _fail(
    app: App,
    desk: Desk,
    summary: str,
    notice: str,
    turn: pi.Turn,
    exit_class: str = "failed",
) -> Outcome:
    """The end of a turn that leaves nothing to apply: the worktree is removed."""
    _discard(app, desk)
    desk.notice = notice
    return Outcome(
        exit_class,
        summary,
        message=notice,
        tables=(_log(turn),) if turn.tools else (),
        texts=({"title": "What pi said", "text": turn.text},) if turn.text else (),
        next=({"text": "Back to the coach", "href": "/coach"},),
    )


def _run(app, desk, text, exe, model, endpoint, window, root, worktree, cwd) -> Outcome:
    agent, prompt, home = pi.prepare(_base(app), endpoint, model, window)
    argv = pi.start_line(exe, agent, model, prompt)
    with desk.lock:
        if not desk.base:
            desk.base = pi.make_worktree(root, worktree)
        cwd.mkdir(parents=True, exist_ok=True)
        with app.store.quiet() as held:
            if not held:
                raise ValueError(
                    "another action is running; pi starts when it has ended"
                )
            if reason := why_not(app, coach_pages.situation(app)):
                raise ValueError(reason)
            before = pi.fingerprint(root)
            with (_base(app) / "stderr.log").open("ab") as errors:
                desk.session = pi.Session.start(
                    app.store.runner.spawn, argv, cwd, pi.child_env(agent, home),
                    errors, app.store.runner.release,
                )  # fmt: skip
        session = desk.session
    turn = session.run_turn(text, TURN_SECONDS, cwd, worktree)
    session.stop("the turn is over")
    after = pi.fingerprint(root)
    if turn.end == "stopped":
        return _fail(
            app, desk, "stopped: " + turn.detail, turn.detail, turn, "interrupted"
        )
    if moved := before.differs(after):
        shown = ", ".join(moved[:12]) + (" and more" if len(moved) > 12 else "")
        return _fail(
            app, desk, "something outside the worktree changed during the turn",
            f"Something outside the worktree changed during the turn: {shown}. "
            "The session was stopped and nothing can be applied.", turn,
        )  # fmt: skip
    broken = pi.tool_violations(turn.tools, cwd, worktree)
    if broken or turn.end == "violation":
        said = (broken or [turn.detail])[0]
        return _fail(
            app, desk, "a rule was broken during the turn",
            f"pi broke a rule: {said}. The session was stopped and nothing can be applied.", turn,
        )  # fmt: skip
    if turn.end != "settled":
        return _fail(
            app,
            desk,
            f"the turn ended: {turn.end}",
            f"The turn did not end well ({turn.end}): {turn.detail}. Nothing can be applied.",
            turn,
        )
    desk.notice = ""
    found = proposal.collect(worktree)
    return Outcome(
        "ok",
        f"pi proposes {_files(found.count)}",
        message=(
            f"pi changed {_files(found.count)} in its worktree. Nothing is in the project: "
            "the page of the coach shows the difference and the button that applies it."
        ),
        tables=(_log(turn),) if turn.tools else (),
        texts=({"title": "What pi said", "text": turn.text},),
        next=(
            {"text": "Review the proposal on the page of the coach", "href": "/coach"},
        ),
    )


def _files(n: int) -> str:
    return "1 file" if n == 1 else f"{n} files"


def post_propose(request: Request) -> Response:
    """``POST /coach/propose``: one turn of pi, as a job, in the worktree."""
    app = request.app
    desk = desk_of(app)
    exe = pi.find()
    model, endpoint, window = coach_pages.local_model(app.project)
    if exe is None or not model:
        return problem(
            request, 409, "Coach", "pi is not installed, or the plan names no model."
        )
    try:
        text = _text(request)
    except ValueError as exc:
        return problem(request, 400, "Coach", str(exc))
    if reason := why_not(app, coach_pages.situation(app)):
        return problem(request, 409, "Coach", reason + " pi is not asked.")
    with desk.lock:
        if desk.running:
            return problem(request, 409, "Coach", "A turn of pi is under way.")
        desk.running = True
    try:
        first = re.sub(r"\s+", " ", text)[:80]
        job = app.store.create("pi", "proposal from pi", {"begins": first})
    except BaseException:
        desk.running = False
        raise
    desk.job = job.id
    threading.Thread(
        target=_turn, args=(app, desk, job, text, exe, model, endpoint, window),
        daemon=True, name="pi-turn",
    ).start()  # fmt: skip
    return Response(303, b"", location=f"/jobs/{job.id}")


# --- the proposal ----------------------------------------------------------------------


def _current(app: App, desk: Desk) -> proposal.Proposal | None:
    """What the worktree holds now; ``None`` if there is no worktree."""
    if not desk.base or not _worktree(app).is_dir():
        return None
    try:
        return proposal.collect(_worktree(app))
    except pi.PiError:
        return None


def post_apply(request: Request) -> Response:
    """``POST /coach/apply``: copy the files of the proposal that the page showed into the
    project. Nothing is copied unless every check passes, and nothing is committed."""
    app = request.app
    desk = desk_of(app)
    if reason := why_not(app, coach_pages.situation(app)):
        return problem(request, 409, "Coach", reason + " Nothing was applied.")
    if desk.running or not desk.base:
        return problem(request, 409, "Coach", "There is no proposal to apply.")
    shown = request.one("digest")

    def work() -> Outcome:
        found = _current(app, desk)
        if found is None:
            raise ValueError("the worktree of the proposal is gone")
        reasons, done = proposal.apply(
            found,
            shown,
            app.project.root,
            app.project.prefix,
            desk.base,
            _worktree(app),
        )
        if reasons:
            return Outcome.problems(
                "not applied: " + reasons[0][:200], reasons,
                message="Nothing was copied. The proposal stays in its worktree.",
                next=({"text": "Back to the coach", "href": "/coach"},),
            )  # fmt: skip
        prefix = app.project.prefix
        here = tuple(
            p[len(prefix) :]
            for p in done
            if (app.project.root / p[len(prefix) :]).is_file()
        )
        _discard(app, desk)
        desk.notice = ""
        return Outcome(
            "ok",
            f"{_files(len(done))} applied",
            message=(
                f"{_files(len(done))} copied from the proposal of pi into the project. Nothing "
                "is committed: look at the files and commit them through the pages as usual."
            ),
            files=here,
            tables=(
                {
                    "title": "Files",
                    "headers": ["file", "what happened"],
                    "rows": [
                        [
                            p[len(prefix) :],
                            "deleted" if p[len(prefix) :] not in here else "written",
                        ]
                        for p in done
                    ],
                },
            ),
            next=({"text": "Back to the coach", "href": "/coach"},),
        )

    return start(
        request,
        "proposal",
        "apply the proposal of pi",
        {"digest": shown[:64]},
        work,
        writes=True,
    )


def post_discard(request: Request) -> Response:
    """``POST /coach/discard``: remove the worktree, so that the next turn starts from the
    ``HEAD`` of the project."""
    app = request.app
    desk = desk_of(app)
    if desk.running:
        return problem(request, 409, "Coach", "A turn of pi is under way.")

    def work() -> Outcome:
        _discard(app, desk)
        desk.notice = ""
        return Outcome(
            "ok", "proposal discarded", message="The worktree is removed. Nothing was changed in the project.",
            next=({"text": "Back to the coach", "href": "/coach"},),
        )  # fmt: skip

    return start(request, "proposal", "discard the proposal of pi", {}, work)


# --- the section of the page of the coach -----------------------------------------------


def _lead(inner: str) -> str:
    """A block of the page whose button is the one filled control of the page."""
    return f'<div class="lead">{inner}</div>'


def _ask(request: Request, filled: bool, held: bool) -> str:
    field = (
        '<p><label>What should pi change?<br><textarea name="request" rows="5" cols="80" '
        f'maxlength="{coach_pages.MAX_TEXT}" required></textarea></label></p>'
    )
    note = (
        '<p class="note">pi continues from the files of the proposal above.</p>'
        if held
        else ""
    )
    form = str(html.form("/coach/propose", request.token, field, "Ask for a proposal"))
    return note + (_lead(form) if filled else form)


def section(request: Request, now: Situation) -> str:
    """The section "Let the coach propose changes" of the page of the coach.

    The one filled control of the page is the button of this section: "Ask for a proposal"
    while there is no proposal, "Apply ..." while there is one that may be applied. Every
    other button of the section is outlined. Without pi, without a model in the plan, or
    where pi may not run, there is no form at all.
    """
    app = request.app
    desk = desk_of(app)
    parts = ["<h2>Let the coach propose changes</h2>"]
    exe = pi.find()
    model = coach_pages.local_model(app.project)[0]
    if exe is None:
        parts.append(
            "<p>pi is not installed, so the coach explains and proposes no changes. Install it with "
            f"<code>{html.esc(NPM_LINE)}</code> and start this interface again.</p>"
        )
        return "".join(parts)
    if not model:
        parts.append(
            '<p class="note">The plan names no model. Name it in [plan.generator] of '
            "regen/ui.toml, and the coach can ask pi for a proposal.</p>"
        )
        return "".join(parts)
    parts.append(
        '<p class="note">pi is a coding agent on this machine. It works in a copy of the '
        "project at its last commit, never in the project itself. It reads, writes and "
        "edits files and runs nothing. You read what it changed and decide.</p>"
    )
    if desk.notice:
        parts.append(f'<p class="error">{html.esc(desk.notice)}</p>')
    if reason := why_not(app, now):
        parts.append(f'<p class="note">{html.esc(reason)} pi is not offered now.</p>')
        return "".join(parts)
    if desk.running:
        parts.append(
            '<p class="note">pi is working. '
            f"{html.link(f'/jobs/{desk.job}', 'The page of the turn')} loads again until it ends.</p>"
        )
        return "".join(parts)
    found = _current(app, desk)
    parts.append(_said(app, desk))
    if found is not None and found.count:
        parts.append(_proposal(request, found))
        return "".join(parts)
    if found is not None:
        parts.append('<p class="note">pi has changed no file in its worktree.</p>')
    parts.append(_ask(request, True, False))
    return "".join(parts)


def _said(app: App, desk: Desk) -> str:
    """What the model said in its last turn, escaped; ``""`` if it said nothing."""
    last = app.store.result(desk.job) if desk.job else None
    said = {t.get("title"): t.get("text", "") for t in (last or {}).get("texts", [])}
    if not said.get("What pi said"):
        return ""
    return (
        f'<h3>What pi said</h3><pre class="log">{html.esc(said["What pi said"])}</pre>'
    )


def _proposal(request: Request, found: proposal.Proposal) -> str:
    app = request.app
    desk = desk_of(app)
    parts = []
    parts.append(
        f"<h3>{html.esc(_files(found.count).capitalize())} changed in the worktree</h3>"
    )
    items = "".join(
        f"<li>{html.esc(c.path)}: {html.esc(c.kind)}{' (binary, not shown)' if c.binary else ''}</li>"
        for c in found.changes
    )
    parts.append(f"<ul>{items}</ul>")
    shown = found.diff[: proposal.SHOWN_CHARS]
    parts.append(f'<pre class="log">{html.esc(shown)}</pre>')
    if len(found.diff) > len(shown):
        parts.append(
            '<p class="note">The difference is cut here. The button applies all of it.</p>'
        )
    reasons = proposal.refusals(
        found, app.project.root, app.project.prefix, desk.base, _worktree(app)
    )
    many = found.count
    label = (
        "Apply this file to the project"
        if many == 1
        else f"Apply these {many} files to the project"
    )
    if reasons:
        parts.append('<p class="error">This proposal cannot be applied:</p><ul>')
        parts.append("".join(f"<li>{html.esc(r)}</li>" for r in reasons) + "</ul>")
        ask = _ask(request, False, True)
    else:
        digest = f'<input type="hidden" name="digest" value="{html.esc(found.digest)}">'
        parts.append(
            _lead(str(html.form("/coach/apply", request.token, digest, label)))
        )
        parts.append(
            '<p class="note">The press copies these files and nothing else into the project. '
            "It commits nothing.</p>"
        )
        ask = _ask(request, False, True)
    parts.append(
        str(html.form("/coach/discard", request.token, "", "Discard the proposal"))
    )
    parts.append(ask)
    return "".join(parts)


ROUTES: tuple[Route, ...] = (
    Route("POST", re.compile(r"/coach/propose"), post_propose),
    Route("POST", re.compile(r"/coach/apply"), post_apply),
    Route("POST", re.compile(r"/coach/discard"), post_discard),
)
