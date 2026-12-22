# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What every page of the interface is built from: the request, the response, the route and
the small functions that render a page, report a problem, refuse a busy project or start a
job. `babregen_slm.ui.routes` and `babregen_slm.ui.review_pages` hold the pages themselves.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen import studyfacts, studyplan
from babregen._tools import ConfigurationError

from babregen_slm.ui import html
from babregen_slm.ui.jobs import Busy, JobStore, Outcome
from babregen_slm.ui.project import Loaded, Project, below_project, plain

if TYPE_CHECKING:
    from babregen_slm.coach import Situation
    from babregen_slm.ui.chain import Chain, Ended
    from babregen_slm.ui.pi_pages import Desk

__all__ = [
    "HTML",
    "IGNORED_NOTE",
    "App",
    "Handler",
    "Request",
    "Response",
    "Route",
    "bar",
    "busy",
    "file_states",
    "plain",
    "problem",
    "redirect",
    "render",
    "shown_states",
    "start",
    "state_badge",
    "uncommitted",
    "unreadable",
]

HTML = "text/html; charset=utf-8"


@dataclass
class App:
    """What the pages need: the project and its jobs.

    Attributes:
        project (Project): The project of this server.
        store (JobStore): Its jobs.
        mock_model (bool): Whether the coach answers with a fixed text instead of asking
            the model server; for a trial without a model, and for tests.
        panel (Callable | None): What stands beside every page: a function that returns
            the panel as HTML and whether an answer is still awaited.
        coach_job (str): The id of the last job of the panel of the coach, kept while
            the server runs.
        chain (Chain | None): The chain of a part that runs now; ``None`` if none does.
            Off at every start of the server.
        ended (Ended | None): How the last chain ended, for the page Study.
        proposals (Callable | None): The section of the page of the coach that offers
            proposals of changes: a function of the request and the situation that returns
            the HTML and whether the section comes first on the page, because a proposal
            or a notice of pi waits; ``None`` without it.
        pi (Desk | None): What the server knows of pi (`babregen_slm.ui.pi_pages`); made on
            first use.
    """

    project: Project
    store: JobStore
    mock_model: bool = False
    panel: Callable[[Request, bool], tuple[str, bool]] | None = None
    coach_job: str = ""
    chain: Chain | None = None
    ended: Ended | None = None
    proposals: Callable[[Request, Situation], tuple[str, bool]] | None = None
    pi: Desk | None = None


@dataclass
class Request:
    """One request that passed the checks of the server.

    Attributes:
        method (str): ``GET`` or ``POST``.
        path (str): The path as sent, without the query.
        query (dict[str, list[str]]): The parsed query.
        form (dict[str, list[str]]): The parsed form of a POST, without the token.
        token (str): The token of this session, for the forms of a page.
        app (App): The project and its jobs.
        groups (tuple[str, ...]): The parts of the path that the pattern captured.
        files (dict[str, bytes]): The files of a multipart POST by field name; empty for
            any other request.
        memo (dict[str, object]): What the pages made for this request and may reuse, such
            as the state of the study (`babregen_slm.ui.state.of_request`).

    """

    method: str
    path: str
    query: dict[str, list[str]]
    form: dict[str, list[str]]
    token: str
    app: App
    groups: tuple[str, ...] = ()
    files: dict[str, bytes] = field(default_factory=dict)
    memo: dict[str, object] = field(default_factory=dict)

    def one(self, name: str) -> str:
        """The first value of a form field; ``""`` if it is absent."""
        return (self.form.get(name) or [""])[0]


@dataclass
class Response:
    """What a page function returns.

    Attributes:
        status (int): The HTTP status.
        body (bytes): The content.
        content_type (str): The media type.
        location (str): For a redirect, the address to go to.
        headers (dict[str, str]): Further headers.
        policy (str): A content security policy for this response alone; ``""`` for the
            policy of every page of the interface.

    """

    status: int = 200
    body: bytes = b""
    content_type: str = HTML
    location: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    policy: str = ""


Handler = Callable[[Request], Response]


@dataclass(frozen=True)
class Route:
    """One entry of the table: a method, a pattern for the whole path and the function."""

    method: str
    pattern: re.Pattern[str]
    handler: Handler


def uncommitted(app: App) -> list[tuple[str, str]] | None:
    """The files of the project that git reports as new, changed or removed, each as the
    two letters of its state and its path in the repository (with the prefix of the
    project); ``None`` if git cannot say."""
    done = _git.run(
        app.project.root, "status", "--porcelain=v1", "-z", "--untracked-files=all",
        "--no-renames", "--", ".",
    )  # fmt: skip
    if done.returncode != 0:
        return None
    return [(e[:2], e[3:]) for e in done.stdout.split("\0") if len(e) > 3]


def _waits_for_reproduce(app: App, found: list[tuple[str, str]]) -> bool:
    """Whether every file in `found` is a file of the machine part of the study that the
    commit of the part Reproduce takes (`studyfacts.study_changes`, the rule of the row of
    the study). ``False`` if there is no study or git cannot say."""
    if not found:
        return False
    try:
        study = studyplan.load_ui(app.project.root).study_dir
        if not study:
            return False
        taken = [
            name
            for name in studyfacts.study_changes(
                app.project.root, study, app.project.prefix
            )
            if not name.startswith(f"{study}/change/")  # the part Change commits these
        ]
    except ConfigurationError:
        return False
    return {path.removeprefix(app.project.prefix) for _, path in found} == set(taken)


def not_committed(app: App) -> tuple[str, str]:
    """The one counter of the files that git reports as new, changed or removed below the
    project, on every page: its label and its value. It counts what ``git status`` lists,
    whoever wrote it, so it agrees with the row of the study and with a terminal.

    The label is "not committed". It is "waits for the commit of Reproduce" if every one of
    the files is a file of the machine part of the study, which that commit takes, so that
    the bar does not read as a warning during the machine parts. The value is ``unknown`` if
    git cannot say.
    """
    found = uncommitted(app)
    if found is None:
        return "not committed", "unknown"
    if _waits_for_reproduce(app, found):
        return "waits for the commit of Reproduce", str(len(found))
    return "not committed", str(len(found))


def bar(app: App) -> list[tuple[str, object]]:
    """The counters of the top bar."""
    running = app.store.current()
    return [
        ("running", running.title if running else "nothing"),
        not_committed(app),
    ]


TYPED = ("/step/", "/coach")
"""The beginnings of the paths of the pages with fields that a person fills: the forms of
the steps and the coach. They do not reload themselves, because a reload would empty the
fields. The setup page, the path ``/`` itself, is such a page too (`is_typed`)."""


def is_typed(path: str) -> bool:
    """Whether the page at `path` holds fields that a reload would empty."""
    return path == "/" or path.startswith(TYPED)


def render(
    request: Request,
    title: str,
    body: str,
    *,
    status_code: int = 200,
    refresh: int = 0,
    counters: list[tuple[str, object]] | None = None,
    bare: bool = False,
) -> Response:
    """One page of the interface. A `bare` page has no coach beside it, no link in its bar
    and no counter: the page after which nothing answers any more."""
    app = request.app
    shown = [] if bare else bar(app) if counters is None else counters
    aside, awaited = (
        app.panel(request, bool(refresh)) if app.panel and not bare else ("", False)
    )
    if awaited and not refresh and not is_typed(request.path):
        refresh = 3  # the answer of the coach: the page reloads until it is there
    text = html.page(
        title=title,
        project=app.project.name,
        counters=shown,
        body=body,
        refresh=refresh,
        nav=not bare,
        here=request.path,
        aside=aside,
    )
    if status_code < 400:  # a refusal names no path of this machine
        text = html.with_file_links(text, app.project.root)
    return Response(status_code, text.encode("utf-8"))


def way_back(app: App) -> html.Html:
    """Where a refusal leads: the page Study if the project names a study, which says
    what is next, and the setup page otherwise."""
    try:
        study = bool(studyplan.load_ui(app.project.root).study)
    except ConfigurationError:
        study = False
    if study:
        return html.Html(f"back to the {html.link('/study', 'study')}")
    return html.Html(f"to the {html.link('/', 'setup page')}")


def problem(request: Request, status_code: int, title: str, message: str) -> Response:
    body = (
        f'<p class="error">{html.esc(message)}</p>'
        '<p class="note">Nothing was changed. The back button of the browser returns to '
        f"the page you came from, or go {way_back(request.app)}.</p>"
    )
    return render(request, title, body, status_code=status_code, counters=[])


def redirect(location: str) -> Response:
    """A 303 to `location`, which the browser follows with a GET."""
    return Response(303, b"", location=location)


IGNORED_NOTE = "not meant for a commit"
"""What the table of the files of a job says of a file that git ignores."""


def state_badge(state: str) -> html.Html:
    """The label of a git state: ``clean`` green, ``ignored`` and ``removed`` neutral, any
    other amber."""
    kind = {"clean": "ok", "ignored": "", "removed": ""}.get(state, "result")
    return html.badge(state, kind)


def unreadable(request: Request, loaded: Loaded) -> str:
    root = request.app.project.root
    if loaded.missing:
        hint = (
            "<p>This project has no architecture record yet. Run "
            "<code>babregen init</code> in the project, which drafts "
            f"{html.editor_link(root / 'regen' / 'architecture.toml', text='regen/architecture.toml')}"
            " from the source tree, and reload this page.</p>"
        )
        return hint
    return (
        '<p class="error">The records of this project do not load.</p>'
        f'<pre class="log">{html.esc(loaded.problem)}</pre>'
        "<p>Fix them in VS Code and reload this page; <code>babregen check</code> "
        "names every problem.</p>"
    )


def file_states(app: App, names: list[str] | tuple[str, ...]) -> dict[str, str]:
    """The git state of project files with one git call; a name that is not a plain path
    below the project (a damaged record) is ``unreadable``."""
    good = [n for n in names if below_project(n)]
    found = _git.states(app.project.root, good, app.project.prefix)
    return {n: found.get(n, "unreadable") for n in names}


def shown_states(app: App, names: list[str] | tuple[str, ...]) -> dict[str, str]:
    """`file_states`, with ``ignored`` for a file that git ignores and that no commit
    holds: a table of files says so, where git status itself lists it with the untracked
    ones. One more git call, and only if a file is untracked.

    A listed path that is not on disk and that ``HEAD`` does not hold is ``removed``: a
    file that babregen deleted and that a commit took out (``_git.states`` calls it
    ``untracked``, as it does for a path that never existed). A deletion that no commit
    holds yet keeps the state that git gives it, ``modified``."""
    found = file_states(app, names)
    root = app.project.root
    for n, state in found.items():
        if state == "untracked" and below_project(n) and not os.path.lexists(root / n):
            found[n] = "removed"
    loose = [n for n, state in found.items() if state == "untracked"]
    if not loose:
        return found
    done = _git.run(
        app.project.root, "-c", "core.quotepath=off", "check-ignore", "--", *loose
    )  # exit 1: none of them is ignored
    if done.returncode == 0:
        found |= {n: "ignored" for n in done.stdout.splitlines() if n in found}
    return found


def busy(request: Request, exc: Busy) -> Response:
    """The 409 for a refused action; it links to the long job that runs, if that is why."""
    body = f'<p class="error">{html.esc(exc)}</p>'
    if exc.job_id:
        body += f"<p>{html.link(f'/jobs/{exc.job_id}', 'Open the running job')}</p>"
    body += (
        '<p class="note">Nothing was changed: a second press of a button, or another '
        f"action that is still running, is refused. Go {way_back(request.app)}.</p>"
    )
    return render(request, "Busy", body, status_code=409, counters=[])


def start(
    request: Request,
    kind: str,
    title: str,
    inputs: dict,
    work: Callable[..., Outcome],
    writes: bool = False,
    pass_job: bool = False,
    argv: tuple[str, ...] | list[str] = (),
) -> Response:
    """Run `work` as a job and redirect to its page; a busy project answers 409. With
    `pass_job` the function gets the job record, to find the directory of the job. `argv`
    is the command that `work` runs, if it runs one, for the record of the job."""
    try:
        job = request.app.store.run(
            kind, title, inputs, work, writes=writes, pass_job=pass_job, argv=argv
        )
    except Busy as exc:
        return busy(request, exc)
    return redirect(f"/jobs/{job.id}")
