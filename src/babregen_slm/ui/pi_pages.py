# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The coach proposes changes through pi, and a person applies them with one named click.

pi (`babregen_slm.pi`) is an optional coding agent. It is offered only where an operating
system sandbox exists (macOS, ``sandbox-exec``, which Apple has deprecated and still ships)
and only with a model server on this machine. A turn is a job. pi works in a plain copy of the
project at ``HEAD`` below the state directory, never in the clone. The sandbox, and not pi,
keeps it there: it may write only in four directories of the state directory, it may not
read the data of the files of the clone, of the git directory with the state of this interface
or of the approvals of agents, and it may connect only to the model server. After the turn the
tool events are checked, the copy is read without any git command in it, and the clone is
compared with what it was before. When the turn ends, the proposal is made once and kept in a
record of the interface next to the copy (`proposal.describe`). The page of the coach shows that
record, the difference and one button, named by the number of files it copies, and never reads
the copy: a request for the page walks nothing and discards nothing. The press reads the copy
again, compares its digest with the one that the page showed, writes exactly those bytes into
the clone, commits nothing and removes the copy. Only text is applied, never a path that the
clone ignores, and the mode of every file that is not 100644 is shown.

pi never runs beside a step. While a gate or a coding is blinded, while a step or a chain
runs, or while the records of the project do not load, the section is not offered, a request is
refused, and a pi that runs is stopped, and is gone before the step begins, when a step
begins (`stop_for_work`, called by the job store for every job that is not a question or a
turn).

The text of the model is shown escaped, with control characters and the signs of direction made
visible. It never becomes a command, an argument, a path or a button: the command line of pi is
built from the plan, and the files of a proposal are those that are found in the copy.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
from pathlib import Path

from babregen import studyplan
from babregen._tools import ConfigurationError

import babregen_slm.pi as pi  # noqa: PLR0402 - the check reads "from babregen_slm import" as the root package
import babregen_slm.proposal as proposal  # noqa: PLR0402 - the check reads "from babregen_slm import" as the root package
from babregen_slm.coach import Situation
from babregen_slm.ui import agents, coach_pages, freeze, html, state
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
    "frozen_notice",
    "section",
    "stop_for_work",
    "unavailable",
    "why_not",
]

NPM_LINE = "npm install -g --ignore-scripts @earendil-works/pi-coding-agent"
"""How pi is installed, as the README of pi 1.10.0 gives it."""

TURN_SECONDS = 600.0
"""The seconds that one turn may take."""

_MADE = threading.Lock()


class Desk:
    """What the server knows of pi: the process of a turn, the work tree and what is to be
    told. One per server.

    Attributes:
        lock: Held while a process is started or registered, and by `stop_for_work`.
        session: The running pi, or ``None``. It is cleared only after the session has been
            stopped, so that a ``None`` means that no pi of this server lives.
        running: Whether a turn is under way.
        base: The commit of the work tree; ``""`` if there is no work tree.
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
    """The working directory of pi: the project inside the work tree."""
    return _worktree(app) / app.project.prefix.rstrip("/")


def unavailable(app: App) -> str:
    """Why pi cannot be offered on this system or with this machine file, as a sentence;
    ``""`` if it can. There is no sandbox (`babregen_slm.pi.sandbox`), the model server is
    not on this machine, the model of the plan has an identifier that pi cannot take, or the
    profile of the sandbox cannot be made for the home of the user and the state directory
    (`babregen_slm.pi.profile` refuses a path with a quote, a backslash or a control
    character).
    """
    if pi.sandbox() == "none":
        return pi.NO_SANDBOX
    model, endpoint, _ = coach_pages.local_model(app.project)
    try:
        pi.local_endpoint(endpoint)
    except pi.Refused as exc:
        return f"{exc}."
    if model and pi.MODEL_ID.fullmatch(model) is None:
        return (
            f"The model of the plan has the identifier {model!r}, which pi cannot take: "
            "pi reads a model as provider/id, so the identifier may hold letters, digits "
            "and the signs . _ : - and no slash."
        )
    try:  # the profile that the press would make, with the places of this machine
        pi.profile(
            _base(app), [app.project.root, app.project.git_dir],
            agents.approvals_path().parent, pi.local_endpoint(endpoint)[1],
        )  # fmt: skip
    except pi.Refused as exc:
        return f"The profile of the sandbox cannot be made: {exc}."
    return ""


def why_not(app: App, now: Situation) -> str:
    """Why pi may not run now, as a sentence; ``""`` if it may. This is the state in which
    the coach steps back (`babregen_slm.coach.Situation.step_back`: records that do not load,
    a gate or a coding that is blinded, a step that runs), and a chain or an action in the
    server."""
    if reason := now.step_back():
        return reason
    if app.chain is not None or app.store.current() is not None:
        return "A step or a chain runs. The model server serves one request at a time."
    return ""


def stop_for_work(app: App, kind: str) -> None:
    """Stop pi because a step begins: called by the job store before a job of any kind but
    a question or a turn exists, and by the press of a part. It returns only when no pi of
    this server lives, whoever else is stopping it. The work tree goes with the turn, since
    the check of the turn cannot be completed."""
    desk = app.pi
    if desk is None:
        return
    with desk.lock:
        session = desk.session
    if session is None:
        return
    why = f"A step began ({kind}). pi works only while no step runs and no gate or coding is blinded."
    session.stop(why)


def _record(app: App) -> Path:
    """The record of the proposal that the page shows: in the directory of pi but outside the
    four directories that pi may write in."""
    return _base(app) / "proposal.json"


def _discard(app: App, desk: Desk) -> None:
    """Remove the copy, its record of the root and the record of the proposal. A root that
    was swapped for a link is unlinked, never followed."""
    proposal.remove_worktree(_worktree(app))
    _record(app).unlink(missing_ok=True)
    desk.base = ""


_MAX_RECORD = 4 << 20
"""The most bytes of the record of a proposal that is read. The record is made by this
server, and a longer one is no record of it."""

_DIGEST = re.compile(r"[0-9a-f]{64}")


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(x, str) for x in value)


def _is_record(record: object) -> bool:
    """Whether `record` has the shape that `babregen_slm.proposal.describe` makes."""
    if not isinstance(record, dict):
        return False
    files = record.get("files")
    return (
        isinstance(record.get("count"), int)
        and not isinstance(record.get("count"), bool)
        and isinstance(files, list)
        and all(
            isinstance(f, dict)
            and all(isinstance(f.get(k), str) for k in ("path", "kind", "mode"))
            for f in files
        )
        and isinstance(record.get("diff"), str)
        and _strings(record.get("reasons"))
        and _strings(record.get("steering"))
        and isinstance(record.get("digest"), str)
        and _DIGEST.fullmatch(record["digest"]) is not None
    )


def _stored(app: App) -> dict | None:
    """The record of the proposal; ``None`` if there is none. A record that cannot be read,
    is too long (`_MAX_RECORD`), is nested beyond the parser or has not the shape that
    `babregen_slm.proposal.describe` makes is no record: it is removed, so that the page is
    a normal page."""
    path = _record(app)
    try:
        with path.open("rb") as handle:
            raw = handle.read(_MAX_RECORD + 1)
    except FileNotFoundError:
        return None
    except OSError:
        raw = b""
    try:
        if len(raw) > _MAX_RECORD:
            raise ValueError("too long")
        record = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        record = None
    if _is_record(record):
        return record
    path.unlink(missing_ok=True)
    return None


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
        "rows": [
            [
                pi.shown_name(c.name),
                ", ".join(pi.shown_name(p) for p in c.paths) or "none",
            ]
            for c in turn.tools
        ],
    }


def _turn(
    app: App, desk: Desk, job, text: str, exe: str, model: str, endpoint: str, window
) -> None:
    """The work of a turn; it ends the job. The thread that runs it never raises."""
    root, worktree, cwd = app.project.root, _worktree(app), _cwd(app)
    try:
        outcome = _run(
            app, desk, job, text, exe, model, endpoint, window, root, worktree, cwd
        )
    except (pi.PiError, ConfigurationError, OSError, ValueError) as exc:
        outcome = Outcome("failed", f"pi did not run: {exc}"[:300], message=str(exc))
        desk.notice = outcome.message
    except Exception as exc:  # noqa: BLE001 - a crash is the result of the job
        outcome = Outcome("failed", f"crash: {type(exc).__name__}: {exc}"[:300])
        desk.notice = outcome.summary
    finally:
        # pi is stopped first, and the desk forgets it only afterwards: whoever sees no
        # session knows that no pi of this server lives.
        session = desk.session
        if session is not None:
            session.stop("the turn is over")
        with desk.lock:
            desk.session = None
        (_base(app) / "process.json").unlink(missing_ok=True)
        desk.running = False
    app.store.finish(app.store.get(job.id) or job, outcome)


def _fail(
    app: App,
    desk: Desk,
    summary: str,
    notice: str,
    turn: pi.Turn,
    exit_class: str = "failed",
) -> Outcome:
    """The end of a turn that leaves nothing to apply: the work tree is removed."""
    _discard(app, desk)
    desk.notice = notice
    return Outcome(
        exit_class,
        summary,
        message=notice,
        tables=(_log(turn),) if turn.tools else (),
        texts=_said_texts(turn) if turn.text else (),
        next=({"text": "Back to the coach", "href": "/coach"},),
    )


def _said_texts(turn: pi.Turn) -> tuple[dict[str, str], ...]:
    shown, _ = proposal.visible(turn.text)
    return ({"title": "What pi said", "text": shown},)


def _hidden(app: App) -> list[Path]:
    """The directories of the clone that pi must not read: its work tree at the top of the
    repository, the project and the git directories."""
    root = app.project.root
    top = pi.run_git(root, "rev-parse", "--show-toplevel").stdout.decode().strip()
    common = pi.run_git(root, "rev-parse", "--git-common-dir").stdout.decode().strip()
    places = [Path(top), root, app.project.git_dir, root / common]
    return list(dict.fromkeys(p.resolve() for p in places))


def _programs(exe: str) -> list[Path]:
    """The programs that pi runs and that the profile must leave readable if they lie in a
    secret place of the home: pi itself, the interpreter of its first line (Node, found on
    the ``PATH`` if the line is ``env node``) and Node."""
    found = [Path(os.path.realpath(exe))]
    try:
        with open(exe, "rb") as handle:
            first = handle.readline(512).decode("utf-8", "replace")
    except OSError:
        first = ""
    words = first[2:].split() if first.startswith("#!") else []
    if words and os.path.basename(words[0]) == "env" and len(words) > 1:
        words = words[1:]
    if words:
        interpreter = words[0] if os.path.isabs(words[0]) else shutil.which(words[0])
        if interpreter:
            found.append(Path(os.path.realpath(interpreter)))
    if node := shutil.which("node"):
        found.append(Path(os.path.realpath(node)))
    return list(dict.fromkeys(found))


def _run(
    app, desk, job, text, exe, model, endpoint, window, root, worktree, cwd
) -> Outcome:
    if reason := unavailable(app):
        raise ValueError(reason)
    _record(app).unlink(missing_ok=True)
    prepared = pi.prepare(_base(app), endpoint, model, window)
    argv = pi.start_line(
        exe, prepared.agent, model, prepared.prompt,
        _base(app), _hidden(app), agents.approvals_path().parent,
        pi.local_endpoint(endpoint)[1], keep=_programs(exe),
    )  # fmt: skip
    git_dir, prefix = app.project.git_dir, app.project.prefix
    with desk.lock:
        if not desk.base:
            desk.base = proposal.make_worktree(git_dir, prefix, worktree)
        cwd.mkdir(parents=True, exist_ok=True)
        with app.store.quiet() as held:
            if not held:
                raise ValueError(
                    "another action is running; pi starts when it has ended"
                )
            if reason := why_not(app, coach_pages.situation(app)):
                raise ValueError(reason)
            before = pi.fingerprint(root)
            desk.session = pi.Session.start(
                app.store.runner.spawn, argv, cwd,
                pi.child_env(prepared.agent, prepared.home, prepared.tmp),
                _base(app) / "stderr.log", app.store.runner.release,
            )  # fmt: skip
            pi.record_process(_base(app), desk.session.process)
            app.store.record_process(job, desk.session.process.pid)
        session = desk.session
    turn = session.run_turn(text, TURN_SECONDS, cwd, worktree)
    session.stop("the turn is over")
    (_base(app) / "process.json").unlink(missing_ok=True)
    if turn.end == "stopped":
        return _fail(
            app, desk, "stopped: " + turn.detail, turn.detail, turn, "interrupted"
        )
    # The checks that need no git come first, then the copy is read, then git looks at the clone.
    broken = pi.tool_violations(turn.tools, cwd, worktree)
    if broken or turn.end == "violation":
        said = (broken or [turn.detail])[0]
        return _fail(
            app, desk, "a rule was broken during the turn",
            f"pi broke a rule: {said}. The session was stopped and nothing can be applied.", turn,
        )  # fmt: skip
    try:
        found = proposal.collect(worktree, git_dir, desk.base, prefix)
    except proposal.Violation as exc:
        return _fail(
            app, desk, "a rule was broken during the turn",
            f"pi broke a rule: {pi.shown_name(str(exc))}. The session was stopped and nothing can be applied.", turn,
        )  # fmt: skip
    # git reads the configuration, the attributes and the hooks of the clone, so they are
    # compared first, without git: a changed one is never given to a git command.
    now = pi.guards(git_dir)
    moved = sorted(
        k
        for k in now.keys() | {k for k in before.files if k.startswith(".git/")}
        if before.files.get(k) != now.get(k)
    )
    if not moved:
        moved = before.differs(pi.fingerprint(root))
    if moved:
        shown = ", ".join(moved[:12]) + (" and more" if len(moved) > 12 else "")
        return _fail(
            app, desk, "something outside the worktree changed during the turn",
            f"Something outside the worktree changed during the turn: {pi.shown_name(shown)}. "
            "The session was stopped and nothing can be applied.", turn,
        )  # fmt: skip
    if turn.end != "settled":
        return _fail(
            app,
            desk,
            f"the turn ended: {turn.end}",
            f"The turn did not end well ({turn.end}): {turn.detail}. Nothing can be applied.",
            turn,
        )
    _record(app).write_text(
        json.dumps(proposal.describe(found, root, prefix, git_dir)) + "\n", "utf-8"
    )
    desk.notice = ""
    return Outcome(
        "ok",
        f"pi proposes {_files(found.count)}",
        message=(
            f"pi changed {_files(found.count)} in its worktree. Nothing is in the project: "
            "the page of the coach shows the difference and the button that applies it."
            + (" " + _SEEN if _said_texts(turn)[0]["text"] != turn.text else "")
        ),
        tables=(_log(turn),) if turn.tools else (),
        texts=_said_texts(turn),
        next=(
            {"text": "Review the proposal on the page of the coach", "href": "/coach"},
        ),
    )


_SEEN = (
    "Characters that cannot be seen or that change the direction of text were made "
    "visible as \\uXXXX."
)


def _files(n: int) -> str:
    return "1 file" if n == 1 else f"{n} files"


def post_propose(request: Request) -> Response:
    """``POST /coach/propose``: one turn of pi, as a job, in the work tree."""
    app = request.app
    desk = desk_of(app)
    exe = pi.find()
    model, endpoint, window = coach_pages.local_model(app.project)
    if exe is None or not model:
        return problem(
            request, 409, "Coach", "pi is not installed, or the plan names no model."
        )
    if reason := unavailable(app):
        return problem(request, 409, "Coach", reason + " pi is not started.")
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
    job = None
    try:
        first = re.sub(r"\s+", " ", text)[:80]
        job = app.store.create("pi", "proposal from pi", {"begins": first})
        desk.job = job.id
        threading.Thread(
            target=_turn, args=(app, desk, job, text, exe, model, endpoint, window),
            daemon=True, name="pi-turn",
        ).start()  # fmt: skip
    except BaseException as exc:
        desk.running = False
        if job is not None:
            app.store.finish(
                job, Outcome("failed", f"the turn could not start: {exc}"[:300])
            )
        raise
    return Response(303, b"", location=f"/jobs/{job.id}")


# --- the proposal ----------------------------------------------------------------------


def _current(app: App, desk: Desk) -> proposal.Proposal | None:
    """What the work tree holds now; ``None`` if there is no work tree. Only a press calls
    this, and never a request for the page.

    A work tree that holds what pi must not leave there, or whose root is not the directory
    that was made, is removed (a link is unlinked and not followed) and the notice says so.
    """
    if not desk.base or not os.path.lexists(_worktree(app)):
        return None
    try:
        return proposal.collect(
            _worktree(app), app.project.git_dir, desk.base, app.project.prefix
        )
    except proposal.Violation as exc:
        _discard(app, desk)
        desk.notice = (
            f"pi broke a rule: {pi.shown_name(str(exc))}. "
            "The work tree was removed and nothing can be applied."
        )
        return None
    except pi.PiError:
        return None


def post_apply(request: Request) -> Response:
    """``POST /coach/apply``: write the files of the proposal that the page showed into the
    project. Nothing is written unless every check passes, and nothing is committed."""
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
            raise ValueError(desk.notice or "the worktree of the proposal is gone")
        frozen = frozen_notice(
            app
        )  # before the files are written: nothing after them may fail
        try:
            reasons, done = proposal.apply(
                found, shown, app.project.root, app.project.prefix,
                app.project.git_dir, _worktree(app),
            )  # fmt: skip
        except proposal.Violation as exc:
            _discard(app, desk)
            desk.notice = (
                f"pi broke a rule: {pi.shown_name(str(exc))}. "
                "The work tree was removed and nothing can be applied."
            )
            raise ValueError(desk.notice) from exc
        if reasons:
            _record(app).write_text(  # the page shows what the press found
                json.dumps(
                    proposal.describe(
                        found, app.project.root, app.project.prefix, app.project.git_dir
                    )
                )
                + "\n",
                "utf-8",
            )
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
        message = (
            f"{_files(len(done))} copied from the proposal of pi into the project. Nothing "
            "is committed: look at the files and commit them through the pages as usual."
        )
        if frozen:
            message += " " + frozen
        return Outcome(
            "ok",
            f"{_files(len(done))} applied",
            message=message,
            files=tuple(pi.shown_name(p) for p in here),
            tables=(
                {
                    "title": "Files",
                    "headers": ["file", "what happened"],
                    "rows": [
                        [
                            pi.shown_name(p[len(prefix) :]),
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
    """``POST /coach/discard``: remove the work tree, so that the next turn starts from the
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


def frozen_notice(app: App) -> str:
    """The sentence that a frozen study that is not finished gets above a proposal.

    The protocol of a study says that until the last run has ended no commit touches the
    package outside ``regen/runs/``. A proposal is a notice and no refusal: the person
    decides and may work on a deviation on purpose.

    Returns:
        str: The sentence as plain text; ``""`` if the project is not frozen (the tags of
        `babregen_slm.ui.freeze.record_tags`, as for `babregen_slm.ui.routes`), the study is
        finished (`babregen_slm.ui.state.StudyState.finished`), or ``regen/ui.toml`` or the
        state of the study cannot be read (any exception: the notice is only a notice).
    """
    root = app.project.root
    try:
        protocol = studyplan.load_ui(root).protocol
        tags = freeze.record_tags(root, protocol)[0] if protocol else ()
        if not tags:
            return ""
        study = state.study_state(app.project)
        if study is not None and study.finished:
            return ""
    except Exception:  # noqa: BLE001 - a notice is no reason to fail a page or a job
        return ""
    return (
        f"The study is frozen at the tag {', '.join(tags)} and is not finished. A commit "
        "of these files before the last run has ended is a deviation from the protocol "
        "record. Applying writes the files and commits nothing."
    )


def _waits(app: App, desk: Desk) -> bool:
    """Whether a proposal waits or a notice of a turn is shown: the section then comes
    first on the page."""
    if desk.notice:
        return True
    found = _stored(app) if desk.base and not desk.running else None
    return bool(found and found.get("count"))


def section(request: Request, now: Situation) -> tuple[str, bool]:
    """The section "Let the coach propose changes" of the page of the coach, and whether it
    comes first on the page, because a proposal waits or the notice of a turn is shown
    (`babregen_slm.ui.coach_pages.coach_page` puts it before the text that the model is
    told).

    The one filled control of the page is the button of this section: "Ask for a proposal"
    while there is no proposal, "Apply ..." while there is one that may be applied. Every
    other button of the section is outlined. Without a sandbox on this system, without pi,
    without a model in the plan, with a model server that is not on this machine, or where
    pi may not run, there is no form at all.
    """
    app = request.app
    return _section(request, now), _waits(app, desk_of(app))


def _section(request: Request, now: Situation) -> str:
    app = request.app
    desk = desk_of(app)
    parts = ["<h2>Let the coach propose changes</h2>"]
    if pi.sandbox() == "none":
        parts.append(f'<p class="note">{html.esc(pi.NO_SANDBOX)}</p>')
        return "".join(parts)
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
    if why := unavailable(app):
        parts.append(f'<p class="note">{html.esc(why)} pi is not offered.</p>')
        return "".join(parts)
    parts.append(
        '<p class="note">pi is a coding agent on this machine. It works in a copy of the '
        "project at its last commit, never in the project itself, inside the sandbox of "
        "macOS. It may write only in its own directories, it cannot read the files of the "
        "project or the approvals, and it may connect only to the model server. It reads, "
        "writes and edits files and runs nothing. You read what it changed and decide.</p>"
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
    found = _stored(app) if desk.base else None
    parts.append(_said(app, desk))
    if found is not None and found.get("count"):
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
    return f'<h3>What pi said</h3><pre class="log">{html.esc(proposal.visible(said["What pi said"])[0])}</pre>'


def _proposal(request: Request, found: dict) -> str:
    """The proposal as the record of the turn holds it: the list, the files that steer, the
    difference, the reasons of a refusal and the button. Every name is made visible."""
    count = int(found.get("count", 0))
    parts = []
    if frozen := frozen_notice(request.app):
        parts.append(
            f'<div class="about" id="study-frozen"><p>{html.esc(frozen)}</p></div>'
        )
    parts.append(
        f"<h3>{html.esc(_files(count).capitalize())} changed in the worktree</h3>"
    )
    seen = bool(found.get("seen"))
    items = []
    for item in found["files"]:
        path, kind = str(item.get("path", "")), str(item.get("kind", ""))
        hid = pi.shown_name(path) != path
        seen = seen or hid
        notes = []
        if item.get("binary"):
            notes.append("binary, not shown")
        if item.get("mode") == "100755":
            notes.append("executable")
        note = f" ({', '.join(notes)})" if notes else ""
        items.append(
            f"<li>{html.esc(pi.shown_name(path))}: {html.esc(kind)}{note}</li>"
        )
    parts.append(f"<ul>{''.join(items)}</ul>")
    if seen:
        parts.append(f'<p class="note">{html.esc(_SEEN)}</p>')
    if steered := found.get("steering"):
        parts.append("<h3>These files change what later steps run or check</h3>")
        parts.append(
            "<p>Read them with care, because they decide what a step runs or what a check "
            "accepts.</p><ul>"
            + "".join(f"<li>{html.esc(pi.shown_name(str(p)))}</li>" for p in steered)
            + "</ul>"
        )
    if found.get("diff"):
        parts.append(f'<pre class="log">{html.esc(str(found["diff"]))}</pre>')
    reasons = [str(r) for r in found.get("reasons", [])]
    label = (
        "Apply this file to the project"
        if count == 1
        else f"Apply these {count} files to the project"
    )
    if reasons:
        parts.append('<p class="error">This proposal cannot be applied:</p><ul>')
        parts.append(
            "".join(f"<li>{html.esc(pi.shown_name(r))}</li>" for r in reasons) + "</ul>"
        )
        ask = _ask(request, False, True)
    else:
        digest = f'<input type="hidden" name="digest" value="{html.esc(str(found["digest"]))}">'
        parts.append(
            _lead(str(html.form("/coach/apply", request.token, digest, label)))
        )
        parts.append(
            '<p class="note">The press writes these files, with the bytes that you see here, '
            "and nothing else into the project. It commits nothing.</p>"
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
