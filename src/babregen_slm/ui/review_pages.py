# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The pages of the two human steps: the page of a gate or coding directory, the review page
itself, the intake of the answers, the commits of the evidence chain and the agent button.

A directory is named by its address (`babregen_slm.ui.status.ReviewDir.id`), chosen from the
directories that the setup page lists; a request never carries a path. The page of a directory
is built on `babregen.review.gate.status` and `babregen.review.coding.status` only (see
`babregen_slm.ui.reviews`) and shows nothing below ``sealed/`` or ``proposals/``.

A review page is served only if its bytes equal what the review engine rebuilds for that
stage, so a file that somebody placed there is not served and a page of a later stage cannot
be reached before its stage. It is served unchanged, byte for byte, with a content security
policy for this route alone that allows exactly its own inline style and script by their
hashes. The answers a person gives on the page live in the storage of the browser for the
origin of this server, which is why the port is fixed for a project; nothing of the interface
reads or writes that storage, and no answer travels to the server by script.

The form of the page posts to the address of the page itself (`submit_page`). One job takes
the answers in, commits the files of the stage with the message of the commit button, and
pushes to the upstream of the branch. The page of the directory says so, with the real file
names and branch, before the person opens the page, because the button of the page is the
words of the review engine and cannot say it. The upload of a downloaded file and the commit
button of the page of the directory stay for a page that was opened as a file, which can only
download.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from html import unescape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import quote

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen._tools import ConfigurationError
from babregen.review import coding, gate
from babregen.review.page import strip_rater
from babregen.spec import RegenSpec

from babregen_slm.ui import (
    agents,
    commit,
    guide,
    html,
    reviews,
    state,
    status,
)
from babregen_slm.ui.jobs import Busy, Job, JobStore, Outcome
from babregen_slm.ui.project import load, plain
from babregen_slm.ui.web import (
    App,
    Request,
    Response,
    Route,
    busy,
    file_states,
    problem,
    redirect,
    render,
    start,
)

__all__ = [
    "ROUTES",
    "AgentCall",
    "AgentRefused",
    "commit_work",
    "page_policy",
    "page_work",
    "prepare_agent",
    "report_policy",
    "with_editor_links",
]

_ID = r"((?:gate|coding)-[0-9a-f]{10})"
_PAGE = r"((?:gate-(?:blind|second|third))|(?:coding-(?:own|final)))"


# --- the content security policy of a review page --------------------------------------------


class _Inline(HTMLParser):
    """The text of every executable ``<script>`` and every ``<style>`` of a page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.styles: list[str] = []
        self.scripts: list[str] = []
        self._open: list[str] | None = None
        self._kind = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("style", "script"):
            kind = dict(attrs).get("type") or ""
            data = tag == "script" and kind not in ("", "text/javascript", "module")
            self._open = [] if not data else None
            self._kind = tag

    def handle_data(self, data: str) -> None:
        if self._open is not None:
            self._open.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == self._kind and self._open is not None:
            (self.styles if tag == "style" else self.scripts).append(
                "".join(self._open)
            )
        if tag in ("style", "script"):
            self._open = None
            self._kind = ""


def _hash(text: str) -> str:
    """The hash of the text of an inline element as a browser takes it: with every line end
    normalised to a line feed, as the HTML parser does before it hashes the script or style.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


def page_policy(page: bytes) -> str:
    """The content security policy of a review page, from the bytes that are served.

    It allows the inline style and the inline script of that page by their SHA-256 hashes and
    nothing else: no resource, no connection (there is no ``connect-src``, so ``default-src
    'none'`` holds for ``fetch``), no frame, no base address. The one form of the page may post
    to the address that served it (``form-action 'self'``), which is how a submission reaches
    `submit_page`.

    The rules of the browser that this relies on (CSP level 3 and the HTML standard):
    a ``<script>`` or ``<style>`` element without a ``src`` or ``href`` is allowed by a hash
    source if the SHA-256 of its text, with line ends as the parser makes them, is in the
    list; the JSON data block ``<script type="application/json">`` is a data block, which is
    never executed, so no check applies to it and it needs no entry; an inline attribute
    ``style="..."`` would need ``'unsafe-hashes'`` and is not allowed here, and the engine
    writes none (a test pins that); the script sets ``hidden`` and ``disabled`` and reads
    and writes the storage and the form, none of which a policy of this kind governs.
    """
    parser = _Inline()
    parser.feed(page.decode("utf-8"))
    parser.close()
    styles = " ".join(_hash(t) for t in parser.styles) or "'none'"
    scripts = " ".join(_hash(t) for t in parser.scripts) or "'none'"
    return (
        f"default-src 'none'; style-src {styles}; script-src {scripts}; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )


def report_policy(page: bytes) -> str:
    """The content security policy of the report page of a study, from the bytes that are
    served.

    The report is one file without a script: it holds one ``<style>`` element and inline
    ``<svg>`` charts, which load nothing and whose presentation attributes no policy governs.
    The policy allows the style by its SHA-256 hash (as `page_policy` does, with the same
    reading of the text of the element) and nothing else: ``default-src 'none'`` covers the
    script, the image, the font and the connection, and no form may post.
    """
    parser = _Inline()
    parser.feed(page.decode("utf-8"))
    parser.close()
    styles = " ".join(_hash(t) for t in parser.styles) or "'none'"
    return (
        f"default-src 'none'; style-src {styles}; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'none'"
    )


# --- finding the directory ----------------------------------------------------------------------


def _found(request: Request) -> tuple[RegenSpec, status.ReviewDir] | Response:
    """The records and the directory named by the address, or the refusal."""
    spec = load(request.app.project.root).spec
    if spec is None:
        return problem(
            request, 400, "Review", "The records do not load; see the setup page."
        )
    for info in status.review_dirs(spec):
        if info.id == request.groups[0]:
            return spec, info
    return problem(request, 404, "Not found", "There is no such review directory.")


def _states(app: App, info: status.ReviewDir) -> tuple[dict[str, str], tuple[str, ...]]:
    names = reviews.run_names(app.project.root, info) if info.kind == "coding" else ()
    return file_states(app, reviews.candidate_paths(info, names)), names


def _check_link(root: Path, info: status.ReviewDir) -> str:
    """The link to the check of the directory, or the reason that it is not offered yet."""
    reason = reviews.check_refusal(root, info)
    if reason:
        return f"The check is not offered yet. {html.esc(reason)}"
    where = f"/step/{info.kind}-check?dir={quote(info.path)}"
    return str(html.link(where, "Run the check", new_tab=True))


# --- the page of a directory ----------------------------------------------------------------------

_BUTTONS = (
    "propose",
    "check",
    "page",
    "commit-final",
)  # next steps with an agent beside them


def _clock(kind: str) -> str:
    limit = reviews.CLOCK_LIMITS[kind]
    return (
        f'<p id="clock" class="note" data-server-time="{int(time.time())}" '
        f'data-limit="{limit}"></p>'
    )


def _commit_section(request: Request, info: status.ReviewDir) -> str:
    root = request.app.project.root
    states, names = _states(request.app, info)
    got = reviews.commit_files(root, info, states, names)
    if got is None or not got[0]:
        return "<p>There is nothing to commit for this step.</p>"
    try:
        plan = commit.plan_files(root, got[0], got[1])
    except ConfigurationError as exc:
        return f'<p class="error">{html.esc(plain(exc, root))}</p>'
    return commit.commit_block(request, plan, f"/review/{info.id}/commit", root)


def _names(files: list[str]) -> str:
    """The names of files below the project for a sentence: the file names with the serial
    comma, and the files below ``sealed/`` only as a count, as the commit page does."""
    shown = [
        PurePosixPath(f).name for f in files if "sealed" not in PurePosixPath(f).parts
    ]
    held = len(files) - len(shown)
    if held:
        shown.append(f"{html.counted(held, 'file')} below sealed/")
    if len(shown) < 3:
        return " and ".join(shown)
    return ", ".join(shown[:-1]) + ", and " + shown[-1]


def submit_sentence(
    app: App, info: status.ReviewDir, stage: str, root: Path | None = None
) -> str:
    """What a submission of the page of `stage` does, in plain words, with the real file names,
    branch and upstream: the sentence that the interface says before the page is opened,
    because the button of the page says "Submit the answers" and no more.

    ``""`` if the commit that follows is refused (a committed file changed) or git cannot say
    on which branch it would be made.
    """
    root = root or app.project.root
    states, names = _states(app, info)
    got = reviews.submit_files(root, info, stage, states, names)
    repo = commit.repository(root)
    if got is None or not got[0] or not repo.branch:
        return ""
    files = _names(got[0])
    head = f"Submitting the answers on that page takes them in, commits {files} on {repo.branch}"
    if repo.upstream:
        return f"{head} and pushes to {repo.upstream}."
    if not repo.remotes:
        return (
            f"{head}. The branch has no upstream and the project has no remote, so "
            "nothing is pushed."
        )
    try:
        commit.plan_first_push(root)
    except (
        ConfigurationError
    ):  # several remotes: the result cannot know where to publish
        return f"{head}. The branch has no upstream, so nothing is pushed."
    return (
        f"{head}. The branch has no upstream, so nothing is pushed by the submission: "
        "the result offers to publish the branch, as an option that nothing waits for."
    )


SERVED_NOTE = (
    "The answers you give on the page are kept by your browser for this address, which "
    "includes the port. That is why the port of a project is fixed: a page opened from "
    "another address, or from a file, does not see them. Nothing is sent to the server "
    "while you answer."
)
"""What the block that leads to a review page says of the answers while they are given."""


def _lead(title: str, body: str) -> str:
    """The highlighted block of a page: its heading, who acts, and `body`."""
    return (
        f'<div class="lead"><h2>Next: {html.esc(title[:1].lower() + title[1:])}</h2>'
        f'<p class="note">{html.esc(guide.WHO["browser"])}</p>{body}</div>'
    )


def _upload_details(request: Request, info: status.ReviewDir) -> str:
    """The way without the form of the page, for a page that was opened as a file: the file
    that its download button saved goes to the intake, and a commit follows by its own button.
    """
    file = html.Html(
        '<label class="text">The downloaded answers file, unchanged'
        '<input type="file" name="answers" required></label>'
    )
    form = (
        f'<form method="post" action="/review/{info.id}/intake" enctype="multipart/form-data">'
        f'<input type="hidden" name="token" value="{html.esc(request.token)}">{file}'
        '<p><button type="submit">Take the answers in</button></p></form>'
    )
    return (
        "<details><summary>Without the interface: download and take in a file</summary>"
        "<p>A page that is opened as a file cannot submit, it can only download. Press the "
        "download button of that page, choose the downloaded file here, and take it in. "
        "Nothing is committed or pushed by this button: the commit and the push follow by "
        "their own buttons on this page.</p>"
        f"{form}</details>"
    )


def _rate_section(
    request: Request, spec: RegenSpec, info: status.ReviewDir, st: gate.ReviewStatus
) -> str:
    """The one action of a stage that a person does, as the one highlighted block of the page.

    Before the page is built it is a button that builds the page and leads to it. After, it is
    the link to the page that the interface serves, in a tab of its own, with the sentence that
    says what a submission does. The upload of a downloaded file is below, closed.
    """
    stage = reviews.next_stage(spec, info)
    if not stage:
        return '<p class="error">The stage of this directory cannot be read.</p>'
    label = reviews.rate_label(info, stage)
    if st.next_step == "page":
        return _lead(
            label,
            "<p>The button builds the page of this stage from the records, as a job, and "
            "the result of the job leads to it.</p>"
            + str(html.form(f"/review/{info.id}/page", request.token, "", label)),
        )
    opened = str(
        html.link(f"/review/{info.id}/{info.kind}-{stage}.html", label, new_tab=True)
    ).replace("<a ", '<a class="go" ', 1)
    sentence = submit_sentence(request.app, info, stage)
    return (
        _lead(
            label,
            f"<p>{html.esc(sentence)}</p><p>{opened}</p>"
            "<p>The page opens in a tab of its own, and this tab stays as it is.</p>"
            f'<p class="note">{html.esc(SERVED_NOTE)}</p>',
        )
        + _clock(info.kind)
        + _upload_details(request, info)
    )


_APPROVAL_WORDS = {
    state: html.esc(text).replace(
        agents.APPROVE_COMMAND, f"<code>{agents.APPROVE_COMMAND}</code>"
    )
    for state, text in agents.APPROVAL_WORDS.items()
}
"""`agents.APPROVAL_WORDS` as HTML, with the command of the terminal in code."""


def _agent_form(request: Request, info: status.ReviewDir, role: str) -> str:
    """The paragraph or the button for one role."""
    root = request.app.project.root
    try:
        agent = agents.find(root, role)
    except ConfigurationError as exc:
        return f'<p class="error">{html.esc(plain(exc, root))}</p>'
    if agent is None:
        return (
            f"<p>No command is configured for <code>{role}</code>. Write "
            "<code>regen/agents.toml</code> (<code>babregen help example agents</code> prints a "
            "template). "
            + html.esc(agents.RESTART_SENTENCE).replace(
                agents.APPROVE_COMMAND, f"<code>{agents.APPROVE_COMMAND}</code>"
            )
            + "</p>"
        )
    state = agents.approval_state(root, agent)
    if state != "yes":
        return f"<p>The command for <code>{role}</code> {_APPROVAL_WORDS[state]}</p>"
    field = html.Html(f'<input type="hidden" name="role" value="{role}">')
    label = (
        "Run the proposing agent"
        if role == "coding-propose"
        else "Run the checking agent"
    )
    return html.form(f"/review/{info.id}/agent", request.token, field, label)


def _agent_state(info: status.ReviewDir) -> str:
    st = info.raw
    if st is None or st.proposals is None:
        return ""
    passes = (
        ""
        if st.proposals_pass is None
        else f"; they pass the check: {'yes' if st.proposals_pass else 'no'}"
    )
    return f"<p>A proposal is present: {'yes' if st.proposals else 'no'}{passes}.</p>"


def _agent_section(request: Request, info: status.ReviewDir) -> str:
    root = request.app.project.root
    reason = reviews.agent_allowed(
        info, (root / info.path / "coding-final.html").exists()
    )
    if reason:
        return f"<p>{html.esc(reason)}</p>"
    out = [
        (
            '<p class="note">The agent\'s output is not shown here, because it can hold the '
            "proposal. This page shows the state and the exit only.</p>"
        )
    ]
    running = request.app.store.current()
    if running is not None and running.kind == "agent":
        out.append(
            f"<p>An agent runs: {html.link(f'/jobs/{running.id}', running.title)}</p>"
        )
    present = bool(info.raw and info.raw.proposals)
    out += [
        _agent_form(request, info, role)
        for role in agents.CODING_ROLES
        if role == "coding-propose" or present
    ]
    out.append(_agent_state(info))
    return "".join(out)


def _facts(root: Path, info: status.ReviewDir) -> str:
    facts: list[tuple[str, object]] = [
        ("kind", info.kind),
        ("directory", html.editor_link(root / info.path, text=info.path)),
        (
            "stage",
            html.badge(info.stage, "ok" if info.stage == "complete" else "result"),
        ),
    ]
    if info.facts:
        facts.append(("facts", ", ".join(info.facts)))
    rows = "".join(f"<dt>{html.esc(k)}</dt><dd>{html.cell(v)}</dd>" for k, v in facts)
    return f'<dl class="facts">{rows}</dl>'


def _rates(st: gate.ReviewStatus) -> bool:
    """Whether the page of the directory shows the block of a stage (`_rate_section`): the
    page is to be built and nothing blocks it, or the answers are awaited."""
    return st.next_step == "intake" or (st.next_step == "page" and not st.blocked)


def _next_step(info: status.ReviewDir, st: gate.ReviewStatus) -> str:
    """Who acts next and what they do, and the reason that the command that refuses gives.
    The block of a stage has its own heading and says who acts, so only the reason stays.
    """
    if _rates(st):
        return f'<p class="error">{html.esc(st.blocked)}</p>' if st.blocked else ""
    step = reviews.WHO[info.kind].get(
        st.next_step, reviews.Step("person", st.next_step)
    )
    out = [
        (
            f"<h2>Next: {html.esc(info.next)}</h2><p><strong>{html.esc(step.who)}</strong> "
            f"acts. {html.esc(step.text)}</p>"
        )
    ]
    if st.blocked:
        failing = st.next_step not in (
            *reviews.COMMIT_STEPS,
            *status.PREPARE_STEPS,
            "push-seal",
            *(("propose",) if info.label == "finished" else ()),
        )
        out.append(
            f'<p class="{"error" if failing else ""}">{html.esc(st.blocked)}</p>'
        )
    return "".join(out)


def _buttons(
    request: Request, spec: RegenSpec, info: status.ReviewDir, st: gate.ReviewStatus
) -> tuple[str, str]:
    """The buttons that the next step allows: the one that is the next action, and the
    others. The block of a stage (`_rate_section`) is highlighted by its own lead."""
    action, first, others = st.next_step, "", []
    if _rates(st):
        others.append(_rate_section(request, spec, info, st))
    elif action in reviews.COMMIT_STEPS:
        first = _commit_section(request, info)
    elif action == "push-seal":
        first = commit.push_block(request, f"/review/{info.id}/push")
        others.append(commit.branch_block(request, f"/review/{info.id}/branch"))
    if info.kind == "coding" and action in _BUTTONS and st.committed:
        others.append("<h2>Agent</h2>" + _agent_section(request, info))
    return first, "".join(others)


UNREAD_UPSTREAM = (
    "The branch names the upstream {name}, and git cannot read it here, so nothing shows "
    "that the seal was pushed before the rating: the blind page will record pushed = false. "
    "If the seal is to be on the upstream first, run git fetch in a terminal, load this page "
    "again and push."
)


def _unread_upstream(root: Path, info: status.ReviewDir, st: gate.ReviewStatus) -> str:
    """The note of a gate before its blind rating whose branch names an upstream that git
    cannot read. The status then has no answer on the push, as for a branch without an
    upstream, and the page would say nothing of a push."""
    before_blind = st.stage in ("ready", "page-built") and st.drawn is None
    if info.kind != "gate" or not before_blind or st.pushed is not None:
        return ""
    try:
        name = _git.upstream_named(root)
    except ConfigurationError:
        return ""
    if not name:
        return ""
    return f'<p class="error">{html.esc(UNREAD_UPSTREAM.format(name=name))}</p>'


def _study_press(
    request: Request, info: status.ReviewDir, st: gate.ReviewStatus
) -> str:
    """The highlighted control of a directory of the study that has no button of its own at
    this step: the link to the page Study. At a step that the press of the part Coding takes
    it says so, and the agent buttons below stay for a person who wants a single step. ``""``
    for a directory outside the study and for a step with a control or a stage of its own.
    """
    now = state.of_request(request)
    if _rates(st) or now is None or info.path != f"{now.ui.study_dir}/{info.kind}":
        return ""
    if reviews.coding_machine_next(request.app.project.root, info):
        text = (
            "The press of the page Study runs the proposing agent, the checking agent and "
            "the check, and builds the page of the final answers."
        )
        title, label = "let the agents write the proposals", "Continue: Coding"
    else:
        text = (
            "Nothing is left to do on this page. The page Study says what comes next."
        )
        title, label = "back to the study", "Back to the study"
    go = str(html.link("/study", label)).replace("<a ", '<a class="go" ', 1)
    return _lead(title, f"<p>{html.esc(text)} {go}</p>")


def directory_page(request: Request) -> Response:
    """``GET /review/<id>/``: where the directory stands, who acts next and the buttons."""
    got = _found(request)
    if isinstance(got, Response):
        return got
    spec, info = got
    root, st = request.app.project.root, info.raw
    title = f"{info.kind.title()} {info.path}"
    parts = [_facts(root, info)]
    if info.kind == "gate":
        parts.append(
            '<p class="note">Whoever drew and sealed the proposals does not rate.</p>'
        )
    if st is None or st.stage == "other-version":
        why = info.blocked or "The state of this directory could not be made."
        parts.append(f'<p class="error">{html.esc(why)}</p>')
        parts.append(
            f"<p>Only the check is offered here. {_check_link(root, info)}</p>"
        )
        return render(request, title, "".join(parts))
    states, names = _states(request.app, info)
    changed = reviews.changed_text(reviews.changed_after_commit(info, states, names))
    if changed:
        parts.append(
            f'<h2>A committed file changed</h2><p class="error">{html.esc(changed)}</p>'
            f"<p>{_check_link(root, info)}</p>"
        )
        return render(request, title, "".join(parts))
    first, others = _buttons(request, spec, info, st)
    first = first or _study_press(request, info, st)
    said = _next_step(info, st) + _unread_upstream(root, info, st)
    # the control of the next action is the one highlighted control; the others are quiet
    parts.append(
        f'<div class="lead">{said}{first}</div>' if "<button" in first else said + first
    )
    parts += [others, f"<p>{_check_link(root, info)}</p>"]
    return render(request, title, "".join(parts))


# --- serving a review page --------------------------------------------------------------------------


def _verified(
    request: Request,
) -> tuple[RegenSpec, status.ReviewDir, str, bytes] | Response:
    """The page of the address, if it may be served and answered: the directory, its stage
    and the bytes of the file.

    The name is one of the page files that the engine writes (the route allows no other). The
    page is of the stage that is open for answers (`reviews.next_stage`): a page of an earlier
    stage has its answers taken in, and a page of a later one does not exist before the rating
    of the stage before it is taken in. The bytes are what the engine rebuilds for the stage,
    so a file that somebody placed there is not served. Every refusal says why, without a
    path of this machine.
    """
    got = _found(request)
    if isinstance(got, Response):
        return got
    spec, info = got
    name = request.groups[1]
    kind, _, stage = name.partition("-")
    root = request.app.project.root
    path = root / info.path / f"{name}.html"
    if kind != info.kind:
        return problem(
            request, 404, "Not found", "This page does not belong to this directory."
        )
    if info.raw is None or info.raw.stage == "other-version":
        why = info.blocked or "The state of this directory could not be made."
        return problem(request, 409, "Not served", why)
    if not path.is_file():
        return problem(request, 404, "Not found", "This page is not built yet.")
    if reviews.next_stage(spec, info) != stage:
        return problem(
            request, 404, "Not found",
            "This page is not the one that is open for answers: its answers are taken in "
            "already, or the stage before it is not taken in yet.",
        )  # fmt: skip
    try:
        if kind == "gate":
            wanted = set(gate.rebuild_pages(spec, root / info.path, stage).values())
        else:
            wanted = {coding.rebuild_page(spec, root / info.path, stage)}
    except (ConfigurationError, gate.Failed, OSError, ValueError, KeyError) as exc:
        return problem(request, 409, "Not served", plain(exc, root))
    data = path.read_bytes()
    if _without_name(data) not in wanted:
        rel = f"{info.path}/{name}.html"
        return problem(
            request, 409, "Not served",
            f"The page file {rel} is not the page that the records give; it is not "
            "served. It was changed after it was built, or a record that it is built from "
            "was. Nothing is lost with the file: your answers are kept by the browser, not "
            f"in it. Delete it in a terminal with: rm {rel} Then load the page of the "
            f'directory again and press "{reviews.rate_label(info, stage)}".',
        )  # fmt: skip
    return spec, info, stage, data


def _without_name(data: bytes) -> bytes:
    """The page file without the name of the person that the build put into its fields, as
    the rebuild has it. A file that is no UTF-8 text is returned as it is and equals no
    rebuild."""
    try:
        return strip_rater(data.decode("utf-8")).encode("utf-8")
    except UnicodeDecodeError:
        return data


_NAMED_FILE = re.compile(r"<code>([^<>]+)</code>(, lines? ([0-9]+))?")
_DATA_BLOCK = '<script type="application/json"'


def with_editor_links(page: str, root: Path) -> str:
    """A review page in which every file of the project that it names opens in the editor.

    A path in a ``code`` element becomes a link if it is a file below `root` and no part of
    it is ``sealed``; a line number that follows it is the line that the editor opens. One
    line under the title links the project directory. Only the markup above the data block
    is touched: the data, the style and the script stay as they are, so the hash that the
    answers carry stays the hash of the file, and the policy of the page still holds. The
    links hold the absolute path of this machine and exist only in the served copy.
    """
    head, mark, rest = page.partition(_DATA_BLOCK)

    def link(found: re.Match[str]) -> str:
        rel = PurePosixPath(unescape(found[1]))
        if rel.is_absolute() or ".." in rel.parts or "sealed" in rel.parts:
            return found[0]
        file = root / rel
        if not file.is_file():
            return found[0]
        line = int(found[3]) if found[3] else None
        opened = html.editor_link(file, line, text=str(rel))
        return f"{opened}{found[2] or ''}"

    head = _NAMED_FILE.sub(link, head)
    note = (
        '<p class="small">A file name on this page opens the file in the editor. '
        f"{html.editor_link(root, text='Open the project directory')}. The links exist "
        "only while the interface serves this page.</p>"
    )
    return head.replace("</h1>", "</h1>\n" + note, 1) + mark + rest


def serve_page(request: Request) -> Response:
    """``GET /review/<id>/<page>.html``: the review page, if it is the open one and equals
    the rebuild.

    The page is the file with one addition (`with_editor_links`): the files that it names
    are links that open in the editor. The data block, the style and the script are served
    byte for byte, with a policy for this route alone (`page_policy`), so the hash that the
    answers carry stays the hash of the file.
    """
    got = _verified(request)
    if isinstance(got, Response):
        return got
    text = with_editor_links(got[3].decode("utf-8"), request.app.project.root)
    data = text.encode("utf-8")
    return Response(200, data, "text/html; charset=utf-8", policy=page_policy(data))


PAGE_HASH = re.compile(rb'<meta name="page-sha256" content="([0-9a-f]{64})">')
"""The hash of a page as the engine writes it into the file."""

STALE_PAGE = (
    "These answers were given on a page that is not the page of this directory now: the "
    "page hash they carry is not the hash of the page file. Nothing was taken in and "
    "nothing was committed. Load the page again from the page of the directory."
)
"""What a submission with another page hash is told."""


def submit_page(request: Request) -> Response:
    """``POST /review/<id>/<page>.html``: the form of the page. One job takes the answers in,
    commits the files of the stage and pushes.

    The request is guarded by the server (`babregen_slm.ui.server.Handler._submit`): the
    session cookie and the own origin, and no token, because the page is served unchanged.
    Here the page must be the open one, the next step must be the intake, and the field
    ``page_sha256`` must be the hash of the page file. The textarea sends its line ends as
    CRLF, and the answers are taken as LF. The commit is the one that the button of the
    directory page makes at that step, so a submission and an upload followed by the button
    leave the same commit. A refusal of the intake commits nothing.
    """
    got = _verified(request)
    if isinstance(got, Response):
        return got
    spec, info, stage, data = got
    refusal = _step_guard(request, info, "intake")
    if refusal is not None:
        return refusal
    found = PAGE_HASH.search(data)
    if found is None or request.one("page_sha256").encode() != found.group(1):
        return problem(request, 409, "Not taken in", STALE_PAGE)
    answers = request.one("answers").replace("\r\n", "\n").encode("utf-8")
    root, store = request.app.project.root, request.app.store
    name = f"{info.kind}-{stage}.html"

    def work(job: Job) -> Outcome:
        target = _write_upload(store, job, answers)
        try:
            back = (
                {
                    "text": f"Back to the page: {reviews.rate_label(info, stage)}",
                    "href": f"/review/{info.id}/{name}",
                    "lead": SUBMIT_REFUSED,
                },
            )
            taken = _intake(spec, root, info, target, back, SUBMIT_WAY)
        finally:
            target.unlink(missing_ok=True)  # on every path, also when intake raises
        if taken.exit_class != "ok":
            return taken
        return _commit_and_push(request.app, spec, info, taken)

    inputs = {"dir": info.path, "stage": stage, "bytes": len(answers)}
    return start(
        request, "review-submit", f"Submit answers into {info.path}", inputs, work,
        True, True,
    )  # fmt: skip


SUBMIT_REFUSED = (
    "Babregen refused these answers, and nothing was taken in or committed. The answers "
    "are still in your browser, kept for this page by its hash. Go back to the page, "
    "correct what the problems name, and submit again."
)
"""What the result of a refused submission says above the link back to the page."""

SUBMIT_WAY = (
    "Nothing was taken in and nothing was committed. The answers you gave are still in "
    "your browser."
)
"""What a refused submission is followed by, after the faults of the engine."""


def _commit_and_push(
    app: App, spec: RegenSpec, info: status.ReviewDir, taken: Outcome
) -> Outcome:
    """The commit of the step that the intake reached, then the push to the upstream.

    The commit is `reviews.commit_files` of the directory as it is now and the message of
    its commit button, made by `commit.run_plan` with the digest of the plan that was just
    made. With no upstream no push is tried: the page of the result offers to publish the branch, as
    an option.
    A push that fails leaves the commit, and the result offers to push again.
    """
    root = app.project.root
    back = _back(info)

    def stopped(summary: str, message: str, *, files: tuple[str, ...] = ()) -> Outcome:
        return Outcome(
            "failed", summary, message=f"{taken.message} {message}", files=files,
            texts=taken.texts, next=back,
        )  # fmt: skip

    now = next((i for i in status.review_dirs(spec) if i.id == info.id), None)
    if now is None:
        return stopped("taken in, not committed", "The directory cannot be read now.")
    states, names = _states(app, now)
    picked = reviews.commit_files(root, now, states, names)
    if picked is None or not picked[0]:
        return stopped(
            "taken in, not committed",
            "There is nothing to commit for the next step. Look at the page of the "
            "directory.",
        )
    try:
        plan = commit.plan_files(root, picked[0], picked[1])
        made = commit.run_plan(root, plan, plan.digest)
    except ConfigurationError as exc:
        return stopped(
            "taken in, not committed",
            f"The commit failed: {plain(exc, root)} The directory page has the commit "
            "button for what was taken in.",
        )
    where = f"{made.message}"
    done = replace(taken, files=made.files, next=back)
    try:
        pushing = commit.plan_push(root)
    except ConfigurationError:
        return replace(
            done, summary=f"{taken.summary}, {made.summary}",
            message=f"{taken.message} {where} The branch has no upstream, so nothing was "
            "pushed.",
        )  # fmt: skip
    try:
        sent = commit.run_push(root, pushing.head)
    except ConfigurationError as exc:
        return Outcome(
            "failed", f"{made.summary}, the push failed",
            message=f"{taken.message} {where} The push failed: {plain(exc, root)} The "
            "commit stays.",
            files=made.files, texts=taken.texts, next=back,
        )  # fmt: skip
    return replace(
        done,
        summary=f"{taken.summary}, {made.summary}, {sent.summary}",
        message=f"{taken.message} {where} {sent.message}",
    )


# --- building a page, taking answers in, committing, pushing -----------------------------------------


def _step_guard(
    request: Request, info: status.ReviewDir, *steps: str
) -> Response | None:
    """The refusal of every POST of a directory: the state could not be made, the directory
    is of another version, or the next step is not one of `steps` (any, if none is given).
    """
    st = info.raw
    if st is None or st.stage == "other-version":
        return problem(
            request, 409, "Not now", info.blocked or "The state could not be made."
        )
    if steps and st.next_step not in steps:
        return problem(
            request, 409, "Not now", f"The next step is not this one: {info.next}."
        )
    return None


def _guarded(
    request: Request, *steps: str
) -> tuple[RegenSpec, status.ReviewDir] | Response:
    """The records and the directory, if the next step is one of `steps`; else the refusal."""
    got = _found(request)
    if isinstance(got, Response):
        return got
    return _step_guard(request, got[1], *steps) or got


OPEN_AND_ANSWER = (
    "The page opens in a tab of its own, and this tab stays as it is. Answer there, and "
    "press Submit the answers at the end of the page."
)
"""What the result of a built page says above the link that opens the page."""


def page_work(app: App, spec: RegenSpec, info: status.ReviewDir):
    """The work of the job that builds the next page of `info` from the records."""
    root = app.project.root
    rater = commit.repository(root).person or None

    def work() -> Outcome:
        if info.kind == "gate":
            path, problems = gate.page(spec, root / info.path, rater).path, []
        else:
            made, problems = coding.page(root, root / info.path, rater)
            path = made.path if made is not None else root
        if problems:
            return Outcome.problems(
                f"{len(problems)} problems", [plain(p.format(), root) for p in problems]
            )
        rel = path.resolve().relative_to(root.resolve()).as_posix()
        name = Path(rel).name
        opens: tuple[Mapping[str, str | bool], ...] = ()
        if re.fullmatch(rf"{_PAGE}\.html", name):
            now = next((i for i in status.review_dirs(spec) if i.id == info.id), info)
            stage = name.removesuffix(".html").partition("-")[2]
            opens = (
                {
                    "text": reviews.rate_label(now, stage),
                    "href": f"/review/{info.id}/{name}",
                    "lead": f"{OPEN_AND_ANSWER} {submit_sentence(app, now, stage)}",
                    "new_tab": True,
                },
            )
        return Outcome(
            "ok", f"built {name}",
            message=f"The page {rel} was built from the records.",
            files=(rel,), next=(*opens, *_back(info)),
        )  # fmt: skip

    return work


def post_page(request: Request) -> Response:
    """``POST /review/<id>/page``: build the next page as a job."""
    got = _guarded(request, "page")
    if isinstance(got, Response):
        return got
    spec, info = got
    if info.raw and info.raw.blocked:
        return problem(request, 409, "Not now", info.raw.blocked)
    return start(
        request,
        "review-page",
        f"Build a page of {info.path}",
        {"dir": info.path},
        page_work(request.app, spec, info),
        True,
    )


def _write_upload(store: JobStore, job: Job, data: bytes) -> Path:
    """The answers as a file of the directory of the job, exactly the bytes given, for the
    intake of the engine to read. The caller removes it."""
    target = store.directory / job.id / "upload.toml"
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    return target


def post_intake(request: Request) -> Response:
    """``POST /review/<id>/intake``: hand the uploaded bytes, unchanged, to the intake. This
    is the way for a page that was opened as a file; a submission of the served page is
    `submit_page`."""
    got = _guarded(request, "intake")
    if isinstance(got, Response):
        return got
    spec, info = got
    data = request.files.get("answers", b"")
    root, store = request.app.project.root, request.app.store

    def work(job: Job) -> Outcome:
        target = _write_upload(store, job, data)
        try:
            return _intake(spec, root, info, target, _back(info), INTAKE_WAY)
        finally:
            target.unlink(missing_ok=True)  # on every path, also when intake raises

    inputs = {"dir": info.path, "bytes": len(data)}
    return start(
        request,
        "review-intake",
        f"Take answers into {info.path}",
        inputs,
        work,
        True,
        True,
    )


INTAKE_WAY = (
    "Nothing was taken in. Open the page of this directory again, answer there, export "
    "the answers from that page, and upload the file it gives."
)
"""What a refused answers file is followed by: the action, after the faults of the engine."""


def _intake(
    spec: RegenSpec,
    root: Path,
    info: status.ReviewDir,
    source: Path,
    back: tuple[dict[str, str], ...],
    way: str,
) -> Outcome:
    """The intake of the engine on the file `source`. Every message is the engine's own, with
    the file it was given called "the uploaded file" and no path of this machine.

    Args:
        back: The way on of a refusal and of a success.
        way: What a refusal says after the faults of the engine.
    """

    def words(line: object) -> str:
        said = str(line).replace(str(source), "the uploaded file")
        return plain(said.replace(str(source.resolve()), "the uploaded file"), root)

    def refused(lines: Sequence[object]) -> Outcome:
        return Outcome.problems(
            f"refused: {len(lines)} problems",
            [words(x) for x in lines],
            message=way,
            next=back,
        )

    where = root / info.path
    try:
        if info.kind == "gate":
            return _taken_gate(gate.intake(spec, where, source), info, back)
        found, got = coding.intake(root, where, source)
    except gate.Failed as exc:
        return refused(exc.problems)
    except ConfigurationError as exc:
        return Outcome("failed", words(exc), message=words(exc), next=back)
    if found or got is None:
        return refused([p.format() for p in found])
    rel = got.path.resolve().relative_to(root.resolve()).as_posix()
    texts = ({"title": "Both answers", "text": got.summary},) if got.summary else ()
    message = f"Taken in: the {got.stage} answers, {html.counted(got.runs, 'run')}."
    return Outcome(
        "ok",
        f"taken in: {got.stage}",
        message=message,
        files=(rel,),
        texts=texts,
        next=back,
    )


def _taken_gate(
    taken: gate.Intaken, info: status.ReviewDir, back: tuple[dict[str, str], ...]
) -> Outcome:
    written = [f"{info.path}/rating-{taken.stage}.toml"]
    message = (
        f"Taken in: the {taken.stage} stage, {html.counted(taken.ratings, 'rating')}."
    )
    if taken.verdicts is not None:
        written.append(f"{info.path}/verdicts.toml")
        message += (
            " The last stage is in: "
            + ", ".join(f"{k} {v}" for k, v in taken.verdicts.items())
            + "."
        )
    return Outcome(
        "ok",
        f"taken in: {taken.stage}",
        message=message,
        files=tuple(written),
        next=back,
    )


def _back(info: status.ReviewDir) -> tuple[dict[str, str], ...]:
    """The way on of a job of a directory: its page, where the next step is."""
    return ({"text": "Back to the directory", "href": f"/review/{info.id}/"},)


def commit_work(app: App, info: status.ReviewDir):
    """The inputs, the files and the message of the commit of the next step of `info`, or
    the reason, as text, that there is nothing to commit now."""
    root = app.project.root
    states, names = _states(app, info)
    changed = reviews.changed_text(reviews.changed_after_commit(info, states, names))
    if changed:
        return changed
    picked = reviews.commit_files(root, info, states, names)
    if picked is None or not picked[0]:
        return "There is nothing to commit for this step."
    inputs = {"dir": info.path, "step": info.raw.next_step if info.raw else ""}
    return inputs, picked[0], picked[1]


def post_commit(request: Request) -> Response:
    """``POST /review/<id>/commit``: commit the fixed files of the next step; a job of its own."""
    got = _guarded(request, *reviews.COMMIT_STEPS)
    if isinstance(got, Response):
        return got
    _spec, info = got
    app, root = request.app, request.app.project.root
    made = commit_work(app, info)
    if isinstance(made, str):
        return problem(request, 409, "Not now", made)
    inputs, files, message = made
    return commit.commit_job(
        request, f"Commit the files of {info.path}", inputs,
        lambda digest: commit.run_files(root, files, message, digest), "review-commit",
        _back(info),
    )  # fmt: skip


def post_push(request: Request) -> Response:
    """``POST /review/<id>/push``: push the branch to its upstream, never forced."""
    got = _guarded(request, "push-seal")
    if isinstance(got, Response):
        return got
    return commit.push_job(
        request, f"Push for {got[1].path}", {"dir": got[1].path}, _back(got[1])
    )


def post_branch(request: Request) -> Response:
    """``POST /review/<id>/branch``: go on from a new branch without an upstream."""
    got = _guarded(request, "push-seal")
    if isinstance(got, Response):
        return got
    return commit.branch_job(
        request,
        f"Branch without an upstream for {got[1].path}",
        {"dir": got[1].path},
        _back(got[1]),
    )


@dataclass(frozen=True)
class AgentRefused:
    """Why an agent of a coding does not start: the status of the answer to a button, the
    heading and the sentence."""

    status: int
    title: str
    text: str


@dataclass(frozen=True)
class AgentCall:
    """An approved agent command, ready to start as a job of the kind ``agent``, whose log is
    hidden (`babregen_slm.ui.jobs.HIDDEN_LOG_KINDS`): its output can hold a proposal.

    Attributes:
        title (str): The line of the job in the lists.
        inputs (dict[str, str]): The values behind the command line.
        argv (list[str]): The program and its arguments, never a string for a shell.
        timeout_s (int): The time limit of the command, in seconds.
        collect (Callable[[int], Outcome]): The end of the job, which names no file and no
            content of the output.
    """

    title: str
    inputs: dict[str, str]
    argv: list[str]
    timeout_s: int
    collect: Callable[[int], Outcome]


def prepare_agent(
    root: Path, info: status.ReviewDir, role: str
) -> AgentCall | AgentRefused:
    """The command of the agent `role` for the coding `info`, with every refusal of the
    button: the role, the stage of the coding, a missing proposal to check, a command that is
    not configured or not approved. The command line is fixed by ``regen/agents.toml`` and
    the directory; no text of a person or a model reaches it."""
    if role not in agents.CODING_ROLES:
        return AgentRefused(400, "Agent", "There is no button for this role.")
    reason = reviews.agent_allowed(
        info, (root / info.path / "coding-final.html").exists()
    )
    if reason:
        return AgentRefused(409, "Not now", reason)
    if role == "coding-check" and not (info.raw and info.raw.proposals):
        return AgentRefused(409, "Not now", "There is no proposal to check yet.")
    try:
        agent = agents.find(root, role)
    except ConfigurationError as exc:
        return AgentRefused(400, "Agent", plain(exc, root))
    if agent is None:
        return AgentRefused(400, "Agent", f"No command is configured for {role}.")
    state = agents.approval_state(root, agent)
    if state != "yes":
        return AgentRefused(
            403, "Agent", f"The command for {role} {agents.APPROVAL_WORDS[state]}"
        )
    brief = (
        f"{info.path}/{'BRIEF.md' if role == 'coding-propose' else 'BRIEF-CHECK.md'}"
    )
    try:
        argv = agents.start_command(
            root,
            agent,
            {
                "brief": brief,
                "target": f"{info.path}/proposals",
                "model": agents.plan_model(root),
            },
        )
    except agents.NotApproved as exc:
        return AgentRefused(403, "Agent", str(exc))
    except ConfigurationError as exc:
        return AgentRefused(400, "Agent", str(exc))

    def collect(code: int) -> Outcome:
        return Outcome(
            summary=f"the {role} agent ended",
            message="The agent ended. Its output is not shown here: it can hold the proposal. "
            "The directory page shows whether a proposal is present and passes the check.",
            next=({"text": "Back to the directory", "href": f"/review/{info.id}/"},),
        )

    return AgentCall(
        f"Run the {role} agent", {"dir": info.path, "role": role}, argv, agent.timeout_s,
        collect,
    )  # fmt: skip


def post_agent(request: Request) -> Response:
    """``POST /review/<id>/agent``: run an approved agent command as a long job."""
    got = _guarded(request)  # the reasons that fit an agent are given by agent_allowed
    if isinstance(got, Response):
        return got
    _spec, info = got
    root = request.app.project.root
    call = prepare_agent(root, info, request.one("role"))
    if isinstance(call, AgentRefused):
        return problem(request, call.status, call.title, call.text)
    try:
        job = request.app.store.runner.start(
            "agent", call.title, call.inputs, call.argv, root, call.collect,
            timeout=call.timeout_s, results=False,
        )  # fmt: skip
    except Busy as exc:
        return busy(request, exc)
    return redirect(f"/jobs/{job.id}")


ROUTES: tuple[Route, ...] = tuple(
    Route(method, re.compile(pattern), handler)
    for method, pattern, handler in (
        ("GET", rf"/review/{_ID}/", directory_page),
        ("GET", rf"/review/{_ID}/{_PAGE}\.html", serve_page),
        ("POST", rf"/review/{_ID}/{_PAGE}\.html", submit_page),
        ("POST", rf"/review/{_ID}/page", post_page),
        ("POST", rf"/review/{_ID}/intake", post_intake),
        ("POST", rf"/review/{_ID}/commit", post_commit),
        ("POST", rf"/review/{_ID}/push", post_push),
        ("POST", rf"/review/{_ID}/branch", post_branch),
        ("POST", rf"/review/{_ID}/agent", post_agent),
    )
)
"""The routes of the review pages, added to the table of `babregen_slm.ui.routes`."""
