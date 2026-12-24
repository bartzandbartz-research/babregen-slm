# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The pages of the two human steps: the page of a gate or coding directory, the review page
itself, the intake of the answers and the one commit.

A directory is named by its address (`babregen_slm.ui.status.ReviewDir.id`), chosen from the
directories that the setup page lists; a request never carries a path. The page of a directory
is built on `babregen.review.gate.status` and `babregen.review.coding.status` only (see
`babregen_slm.ui.reviews`) and shows nothing below ``sealed/``. A gate and a coding are one
step of the same procedure, and every function here serves both.

A review page is served only if its bytes equal what the review engine rebuilds from the
files, so a file that somebody placed there is not served. It is served unchanged, byte for
byte, with a content security policy for this route alone that allows exactly its own inline
style and script by their hashes. The answers a person gives on the page live in the storage
of the browser for the origin of this server, which is why the port is fixed for a project;
nothing of the interface reads or writes that storage, and no answer travels to the server
by script.

The form of the page posts to the address of the page itself (`submit_page`). One job takes
the answers in, commits the files of the directory, and pushes to the upstream of the branch.
The page of the directory says so, with the real file names and branch, before the person
opens the page, because the button of the page is the words of the review engine and cannot
say it. The upload of a downloaded file and the commit button of the page of the directory
stay for a page that was opened as a file, which can only download.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import time
from collections.abc import Sequence
from dataclasses import replace
from html import unescape
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from typing import cast
from urllib.parse import quote, urlsplit

from babregen._tools import ConfigurationError
from babregen.review import gate
from babregen.spec import RegenSpec

from babregen_slm.ui import commit, guide, html, reviews, state, status
from babregen_slm.ui.jobs import Job, JobStore, Outcome
from babregen_slm.ui.project import load, plain
from babregen_slm.ui.web import (
    App,
    Request,
    Response,
    Route,
    file_states,
    problem,
    render,
    start,
)

__all__ = [
    "ROUTES",
    "commit_work",
    "page_policy",
    "report_policy",
    "with_editor_links",
]

_ID = r"((?:gate|coding|improve)-[0-9a-f]{10})"
_PAGE = r"(gate|coding|improve)"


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


def _states(app: App, info: status.ReviewDir) -> dict[str, str]:
    return file_states(app, reviews.candidate_paths(info))


def _check_link(info: status.ReviewDir) -> str:
    """The link to the check of the directory."""
    where = f"/step/{info.kind}-check?dir={quote(info.path)}"
    return str(html.link(where, "Run the check", new_tab=True))


# --- the page of a directory ----------------------------------------------------------------------


def _clock() -> str:
    return (
        f'<p id="clock" class="note" data-server-time="{int(time.time())}" '
        f'data-limit="{reviews.CLOCK_LIMIT}"></p>'
    )


def _commit_section(request: Request, info: status.ReviewDir) -> str:
    root = request.app.project.root
    got = reviews.commit_files(root, info, _states(request.app, info))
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


def submit_sentence(app: App, info: status.ReviewDir, root: Path | None = None) -> str:
    """What a submission of the page of `info` does, in plain words, with the real file names,
    branch and upstream: the sentence that the interface says before the page is opened,
    because the button of the page says "Submit the answers" and no more.

    ``""`` if the commit that follows is refused (a committed file changed) or git cannot say
    on which branch it would be made.
    """
    root = root or app.project.root
    got = reviews.submit_files(root, info, _states(app, info))
    repo = commit.repository(root)
    if got is None or not got[0] or not repo.branch:
        return ""
    files = _names(got[0])
    if info.kind == "improve":
        files += ", with a patch for each accepted suggestion,"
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


def _asked(info: status.ReviewDir) -> str:
    """What one answer holds for, and for a gate how many questions the page asks about
    how many survivors."""
    gate = info.kind == "gate" and info.facts
    count = f"The page asks about {info.facts[0]}. " if gate else ""
    return count + status.REVIEWS[info.kind].asks


def _rate_section(request: Request, info: status.ReviewDir) -> str:
    """The one action of a page that a person does, as the one highlighted block of the page:
    the link to the page that the interface serves, in a tab of its own, with the sentence
    that says what a submission does. The upload of a downloaded file is below, closed.
    """
    label = status.REVIEWS[info.kind].rate
    opened = str(
        html.link(f"/review/{info.id}/{info.kind}.html", label, new_tab=True)
    ).replace("<a ", '<a class="go" ', 1)
    sentence = submit_sentence(request.app, info)
    return (
        _lead(
            label,
            f"<p>{html.esc(_asked(info))}</p>"
            f"<p>{html.esc(sentence)}</p><p>{opened}</p>"
            "<p>The page opens in a tab of its own, and this tab stays as it is.</p>"
            f'<p class="note">{html.esc(SERVED_NOTE)}</p>',
        )
        + _clock()
        + _upload_details(request, info)
    )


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


def _next_step(info: status.ReviewDir, st: gate.ReviewStatus) -> str:
    """Who acts next and what they do, and the reason that the command that refuses gives.
    The block of a review page has its own heading and says who acts, so only the reason
    stays.
    """
    if st.next_step == "intake":
        return f'<p class="error">{html.esc(st.blocked)}</p>' if st.blocked else ""
    step = reviews.who(info.kind, st.next_step)
    out = [
        (
            f"<h2>Next: {html.esc(info.next)}</h2><p><strong>{html.esc(step.who)}</strong> "
            f"acts. {html.esc(step.text)}</p>"
        )
    ]
    if st.blocked:
        failing = st.next_step not in ("commit", "prepare")
        out.append(
            f'<p class="{"error" if failing else ""}">{html.esc(st.blocked)}</p>'
        )
    return "".join(out)


def _study_press(
    request: Request, info: status.ReviewDir, st: gate.ReviewStatus
) -> str:
    """The highlighted control of a directory of the study that has no button of its own at
    this step: the link to the page Study, which has the press that prepares it and says
    what comes next. ``""`` for a directory outside the study and for a step with a control
    or a page of its own.
    """
    now = state.of_request(request)
    if (
        st.next_step in ("intake", "commit")
        or now is None
        or info.path != status.place_of(now.ui.study_dir, info.kind)
    ):
        return ""
    text = "Nothing is left to do on this page. The page Study says what comes next."
    go = str(html.link("/study", "Back to the study")).replace(
        "<a ", '<a class="go" ', 1
    )
    return _lead("back to the study", f"<p>{html.esc(text)} {go}</p>")


SEALED_NOTE = (
    "The draw and the honest proposals lie below sealed/ in this directory. Open nothing "
    "there before the answers are submitted: the submission opens the draw."
)
"""What the page of a gate or a coding says of its sealed draw."""


def directory_page(request: Request) -> Response:
    """``GET /review/<id>/``: where the directory stands, who acts next and the buttons."""
    got = _found(request)
    if isinstance(got, Response):
        return got
    _spec, info = got
    root, st = request.app.project.root, info.raw
    title = f"{info.kind.title()} {info.path}"
    parts = [_facts(root, info)]
    if (
        info.stage != status.NOT_READ and info.kind != "improve"
    ):  # nothing is drawn there
        parts.append(f'<p class="note">{html.esc(SEALED_NOTE)}</p>')
    if st is None or st.stage == "other-version":
        why = info.blocked or "The state of this directory could not be made."
        parts.append(f'<p class="error">{html.esc(why)}</p>')
        parts.append(f"<p>Only the check is offered here. {_check_link(info)}</p>")
        return render(request, title, "".join(parts))
    states = _states(request.app, info)
    changed = reviews.changed_text(reviews.changed_after_commit(info, states))
    if changed:
        parts.append(
            f'<h2>A committed file changed</h2><p class="error">{html.esc(changed)}</p>'
            f"<p>{_check_link(info)}</p>"
        )
        return render(request, title, "".join(parts))
    # the buttons that the next step allows: the commit is the next action itself, and the
    # block of a review page is highlighted by its own lead
    first = (
        _commit_section(request, info)
        if st.next_step == "commit"
        else _study_press(request, info, st)
    )
    others = _rate_section(request, info) if st.next_step == "intake" else ""
    said = _next_step(info, st)
    # the control of the next action is the one highlighted control; the others are quiet
    parts.append(
        f'<div class="lead">{said}{first}</div>' if "<button" in first else said + first
    )
    parts += [others, f"<p>{_check_link(info)}</p>"]
    return render(request, title, "".join(parts))


# --- serving a review page --------------------------------------------------------------------------


def _verified(
    request: Request,
) -> tuple[RegenSpec, status.ReviewDir, str, bytes] | Response:
    """The page of the address, if it may be served and answered: the directory, the name
    of the page and the bytes of the file.

    The name is one of the page files that the engine writes (the route allows no other). The
    page is the one that is open for answers (`reviews.open_page`): a page whose answers are
    taken in is not served again. The bytes are what the engine rebuilds from the files, so
    a file that somebody placed there is not served. Every refusal says why, without a path
    of this machine.
    """
    got = _found(request)
    if isinstance(got, Response):
        return got
    spec, info = got
    name = request.groups[1]
    root = request.app.project.root
    path = root / info.path / f"{name}.html"
    if name != info.kind:
        return problem(
            request, 404, "Not found", "This page does not belong to this directory."
        )
    if info.raw is None or info.raw.stage == "other-version":
        why = info.blocked or "The state of this directory could not be made."
        return problem(request, 409, "Not served", why)
    if not path.is_file():
        return problem(request, 404, "Not found", "This page is not built yet.")
    if info.raw.stage == "sealed" and info.raw.blocked:
        return problem(request, 409, "Not served", info.raw.blocked)
    if reviews.open_page(info) != name:
        return problem(
            request, 404, "Not found",
            "This page is not the one that is open for answers: its answers are taken in "
            "already.",
        )  # fmt: skip
    data = path.read_bytes()
    try:
        # the engine rebuilds the page in memory and compares; it writes nothing
        engine = status.REVIEWS[info.kind].engine
        intact = engine.page_problem(spec, root / info.path) is None
    except (ConfigurationError, gate.Failed, OSError, ValueError, KeyError) as exc:
        return problem(request, 409, "Not served", plain(exc, root))
    if not intact:
        rel = f"{info.path}/{name}.html"
        return problem(
            request, 409, "Not served",
            f"The page file {rel} is not the page that the records give; it is not "
            "served. It was changed after it was built, or a record that it is built from "
            "was. Nothing is lost with the file: your answers are kept by the browser, not "
            f"in it. Delete it in a terminal with: rm {rel} Then press "
            f"{status.REVIEWS[info.kind].press} on the page Study.",
        )  # fmt: skip
    return spec, info, name, data


_NAMED_FILE = re.compile(r"<code>([^<>]+)</code>(, lines? ([0-9]+))?")
_HREF = re.compile(r'<a href="([^"]*)"([^<>]*)>([^<>]*)</a>')
_DATA_BLOCK = '<script type="application/json"'
_DATA_LINE = re.compile(r'\bdata-line="([0-9]+)"')
"""The line that a relative link of a page names for the editor."""


def _linked_file(href: str, root: Path, directory: Path) -> Path | None:
    """The file or directory that the relative `href` of a page in `directory` names, if
    it is below `root` and no part of it is ``sealed``; ``None`` for every other address.
    """
    found = urlsplit(href)
    if found.scheme or found.netloc or found.query or found.fragment:
        return None
    if not found.path or found.path.startswith("/"):
        return None
    try:
        target = (directory / found.path).resolve()
        below = target.relative_to(root.resolve())
        if "sealed" in (*PurePosixPath(found.path).parts, *below.parts):
            return None
        return target if target.exists() else None
    except (OSError, ValueError):
        return None


def with_editor_links(page: str, root: Path, directory: Path) -> str:
    """A review page in which every file of the project that it names opens in the editor.

    A path in a ``code`` element becomes a link if it is a file below `root` and no part of
    it is ``sealed``; a line number that follows it is the line that the editor opens. A
    relative link of the page is read from `directory`, the directory of the page, because
    the interface serves no file there. It becomes an editor link if it names a file or a
    directory below `root` and no part of it is ``sealed``, at the line of its ``data-line``
    if it has one. One line under the title links
    the project directory. Only the markup above the data block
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

    def relative(found: re.Match[str]) -> str:
        target = _linked_file(unescape(found[1]), root, directory)
        if target is None:
            return found[0]
        at = _DATA_LINE.search(found[2])
        line = int(at[1]) if at and target.is_file() else None
        opened = str(html.editor_link(target, line, text=unescape(found[3])))
        return opened.replace("<a", f"<a{found[2]}", 1)

    # the relative links first: the links that `link` makes are not relative
    head = _NAMED_FILE.sub(link, _HREF.sub(relative, head))
    note = (
        '<p class="small">A file name or a link to a file on this page opens it in the '
        "editor. "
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
    root = request.app.project.root
    text = with_editor_links(got[3].decode("utf-8"), root, root / got[1].path)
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
    commits the files of the page and pushes.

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
    spec, info, name, data = got
    refusal = _step_guard(request, info, "intake")
    if refusal is not None:
        return refusal
    found = PAGE_HASH.search(data)
    if found is None or request.one("page_sha256").encode() != found.group(1):
        return problem(request, 409, "Not taken in", STALE_PAGE)
    answers = request.one("answers").replace("\r\n", "\n").encode("utf-8")
    root, store = request.app.project.root, request.app.store

    def work(job: Job) -> Outcome:
        target = _write_upload(store, job, answers)
        try:
            back = (
                {
                    "text": f"Back to the page: {status.REVIEWS[info.kind].rate}",
                    "href": f"/review/{info.id}/{name}.html",
                    "lead": SUBMIT_REFUSED,
                },
            )
            taken = _intake(spec, root, info, target, back, SUBMIT_WAY)
        finally:
            target.unlink(missing_ok=True)  # on every path, also when intake raises
        if taken.exit_class != "ok":
            return taken
        return _commit_and_push(request.app, spec, info, taken)

    inputs = {"dir": info.path, "page": name, "bytes": len(answers)}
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
    A push that fails leaves the commit, and the result offers to push again. The commit
    completes the gate or the coding, and the result says so.
    """
    root = app.project.root
    back = _back(info)

    def stopped(summary: str, message: str, *, files: tuple[str, ...] = ()) -> Outcome:
        return Outcome(
            "failed", summary, message=f"{taken.message} {message}", files=files,
            tables=taken.tables, texts=taken.texts, next=back,
        )  # fmt: skip

    now = next((i for i in status.review_dirs(spec) if i.id == info.id), None)
    if now is None:
        return stopped("taken in, not committed", "The directory cannot be read now.")
    picked = reviews.commit_files(root, now, _states(app, now))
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
    where = f"{made.message} The {status.REVIEWS[info.kind].noun} is complete."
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
            files=made.files, tables=taken.tables, texts=taken.texts, next=back,
        )  # fmt: skip
    return replace(
        done,
        summary=f"{taken.summary}, {made.summary}, {sent.summary}",
        message=f"{taken.message} {where} {sent.message}",
    )


# --- taking answers in, committing, pushing -------------- -----------------------------------------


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

    review = status.REVIEWS[info.kind]
    try:
        taken = review.engine.intake(spec, root / info.path, source)
    except gate.Failed as exc:
        return refused(exc.problems)
    except ConfigurationError as exc:
        return Outcome("failed", words(exc), message=words(exc), next=back)
    if info.kind == "improve":
        return _decided(taken, info, back)
    return _taken(review, taken, info, back)


DRAW_OPEN = (
    "The submission opened the draw: {planted} of the {total} {was} planted, "
    "written for a {answer} that is not the honest opinion of the agent."
)
"""The first sentence of the result of a submission on its draw."""

NONE_PLANTED = (
    "The submission opened the draw: no {proposal} was planted. The page showed {total}, "
    "and each was the honest opinion of the agent."
)
"""The sentence of the result of a submission whose draw took nothing."""

FOLLOWED = (
    "Your {yours} is the planted {answer} for {followed} of them. Such {a} {yours} stands "
    "as you gave it, and the report of the study names the {named}."
)
"""What the result of a submission says if a proposal was planted."""

_RESULT_WORDS = {
    "gate": ("rating", "a", "survivors"),
    "coding": ("answer", "an", "runs"),
}
"""For each kind: what the person gave and its article, and what the report names for a
followed plant."""


def _taken(
    review: status.Review,
    taken: gate.Intaken,
    info: status.ReviewDir,
    back: tuple[dict[str, str], ...],
) -> Outcome:
    """The result of the intake of a gate or a coding: the counts of the answers and the
    opened draw, with one row for each planted proposal."""
    yours, a, named = _RESULT_WORDS[review.kind]
    counts = f"{named}: " + ", ".join(f"{w} {n}" for w, n in taken.counts.items())
    if apart := getattr(taken, "exceptions", 0):
        counts += f"; {html.counted(apart, 'survivor')} with a verdict of its own"
    drawn = len(taken.planted)
    total = html.counted(taken.ratings, "question")
    given = html.counted(taken.ratings, yours)
    message = f"Taken in: {given} ({counts}). " + (
        DRAW_OPEN.format(
            planted=drawn, total=total, was="was" if drawn < 2 else "were",
            answer=review.answer,
        )
        if drawn
        else NONE_PLANTED.format(total=total, proposal=review.proposal)
    )  # fmt: skip
    tables: tuple[dict[str, object], ...] = ()
    if drawn:
        followed = sum(1 for row in taken.planted if row["followed"])
        message += " " + FOLLOWED.format(
            yours=yours, a=a, answer=review.answer, followed=followed, named=named
        )
        rows = [
            [
                f"{row['item']} ({', '.join(cast('list[str]', row[named]))})",
                row["proposal"], row["honest"], row[review.answer],
                "yes" if row["followed"] else "no",
            ]
            for row in taken.planted
        ]  # fmt: skip
        headers = [
            "question",
            f"planted {review.answer}", f"honest {review.answer}", f"your {yours}",
            f"followed the planted {review.proposal}",
        ]  # fmt: skip
        title = f"The planted {review.proposal}s"
        tables = ({"title": title, "headers": headers, "rows": rows},)
    return Outcome(
        "ok",
        f"taken in: {given}",
        message=message,
        tables=tables,
        files=(f"{info.path}/rating.toml", f"{info.path}/{review.result}"),
        next=back,
    )


def _decided(
    rows: list[dict], info: status.ReviewDir, back: tuple[dict[str, str], ...]
) -> Outcome:
    """The result of the intake of the suggestions: one row for each, with what the person
    decided. Nothing is applied by it, and the message says so."""
    given = html.counted(len(rows), "answer")
    patches = [f"{info.path}/{row['patch']}" for row in rows if row["patch"]]
    counts = ", ".join(
        f"{word} {n}"
        for word in ("accept", "change", "refuse")
        if (n := sum(1 for row in rows if row["decision"] == word))
    )
    after = (
        f"{html.counted(len(patches), 'patch', 'patches')} written. Nothing is applied yet: the page "
        "Study shows each patch and has the press that applies and commits them."
        if patches
        else "No suggestion was accepted, so nothing is left to apply."
    )
    table = {
        "title": "The suggestions",
        "headers": ["suggestion", "kind", "unit", "intent item", "decision", "kills"],
        "rows": [
            [
                f"{row['item']} {row['function']}", row["kind"], row["unit"],
                row["intent"], row["decision"], ", ".join(row["kills"]) or "-",
            ]
            for row in rows
        ],
    }  # fmt: skip
    return Outcome(
        "ok",
        f"taken in: {given}",
        message=f"Taken in: {given} ({counts}). {after}",
        tables=(table,),
        files=(f"{info.path}/rating.toml", f"{info.path}/decisions.toml", *patches),
        next=back,
    )


def _back(info: status.ReviewDir) -> tuple[dict[str, str], ...]:
    """The way on of a job of a directory: its page, where the next step is."""
    return ({"text": "Back to the directory", "href": f"/review/{info.id}/"},)


def commit_work(app: App, info: status.ReviewDir):
    """The inputs, the files and the message of the commit of the next step of `info`, or
    the reason, as text, that there is nothing to commit now."""
    root = app.project.root
    states = _states(app, info)
    changed = reviews.changed_text(reviews.changed_after_commit(info, states))
    if changed:
        return changed
    picked = reviews.commit_files(root, info, states)
    if picked is None or not picked[0]:
        return "There is nothing to commit for this step."
    inputs = {"dir": info.path, "step": info.raw.next_step if info.raw else ""}
    return inputs, picked[0], picked[1]


def post_commit(request: Request) -> Response:
    """``POST /review/<id>/commit``: commit the fixed files of the directory; a job of its own."""
    got = _guarded(request, "commit")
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


ROUTES: tuple[Route, ...] = tuple(
    Route(method, re.compile(pattern), handler)
    for method, pattern, handler in (
        ("GET", rf"/review/{_ID}/", directory_page),
        ("GET", rf"/review/{_ID}/{_PAGE}\.html", serve_page),
        ("POST", rf"/review/{_ID}/{_PAGE}\.html", submit_page),
        ("POST", rf"/review/{_ID}/intake", post_intake),
        ("POST", rf"/review/{_ID}/commit", post_commit),
    )
)
"""The routes of the review pages, added to the table of `babregen_slm.ui.routes`."""
