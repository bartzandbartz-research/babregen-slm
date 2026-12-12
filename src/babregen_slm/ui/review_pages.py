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
reads or writes that storage, and no answer travels to the server by script: the person
downloads the answers file and gives it, unchanged, to the intake.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import time
from collections.abc import Sequence
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen._tools import ConfigurationError
from babregen.review import coding, gate
from babregen.spec import RegenSpec

from babregen_slm.ui import agents, commit, html, reviews, sections, status
from babregen_slm.ui.jobs import Busy, Job, Outcome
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

__all__ = ["ROUTES", "page_policy"]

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
    nothing else: no resource, no connection, no form, no frame, no base address. The JSON
    data block of the page is data, not script, and needs no entry.
    """
    parser = _Inline()
    parser.feed(page.decode("utf-8"))
    parser.close()
    styles = " ".join(_hash(t) for t in parser.styles) or "'none'"
    scripts = " ".join(_hash(t) for t in parser.scripts) or "'none'"
    return (
        f"default-src 'none'; style-src {styles}; script-src {scripts}; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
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
    return sections.commit_block(request, plan, f"/review/{info.id}/commit", root)


def _upload_section(request: Request, spec: RegenSpec, info: status.ReviewDir) -> str:
    stage = reviews.next_stage(spec, info)
    name = f"{info.kind}-{stage}.html"
    opened = html.link(
        f"/review/{info.id}/{name}", f"Open the {stage} page", new_tab=True
    )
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
        f"<p>{opened}. It opens in its own tab.</p>"
        '<p class="note">The answers you give on the page are kept by your browser for this '
        "address, which includes the port. That is why the port of a project is fixed: a page "
        "opened from another address, or from a file, does not see them. Nothing is sent to the "
        "server while you answer. When you are done, press the download button of the page and "
        "choose the downloaded file here; the interface passes exactly its bytes to the intake, "
        "which checks them.</p>"
        f"{_clock(info.kind)}{form}"
    )


def _approval(root: Path, agent: agents.Agent) -> str:
    """``yes``, ``no`` or ``unreadable`` (the approvals file cannot be read)."""
    try:
        return "yes" if agents.is_approved(root, agent) else "no"
    except ConfigurationError:
        return "unreadable"


_APPROVAL_WORDS = {
    "no": (
        "is not approved, or something changed since it was approved: the command, a file of "
        "the project that it names, or the program that its first word resolves to in the "
        "environment of this server. Run <code>babregen-slm web --approve</code> in a terminal that "
        "has the same PATH as the one that started the server."
    ),
    "unreadable": (
        "cannot be checked: the file of the approvals cannot be read. Run "
        "<code>babregen-slm web --approve</code> in a terminal."
    ),
}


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
            "<code>regen/agents.toml</code> (<code>babregen example agents</code> prints a "
            "template) and approve it with <code>babregen-slm web --approve</code>.</p>"
        )
    state = _approval(root, agent)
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
        for role in agents.ROLES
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


def _operator(info: status.ReviewDir, step: reviews.Step) -> str:
    """What the rater hands to the operator of an agent step: the brief, the file that the
    agent writes, a prompt to copy and the command that follows."""
    brief = html.esc(f"{info.path}/{step.brief}")
    then = html.esc(step.then.replace("{dir}", info.path))
    return (
        "<p>If you rate, do not do this yourself: hand it to the operator, who works in the "
        "project root.</p>"
        f"<p>The brief is <code>{brief}</code>. The agent writes "
        f"<code>{html.esc(f'{info.path}/{step.writes}')}</code>.</p>"
        "<p>The prompt for a fresh agent session:</p>"
        f'<pre class="log">Follow {brief} exactly.</pre>'
        f'<p>When the file is written, the operator runs:</p><pre class="log">{then}</pre>'
    )


def _next_step(info: status.ReviewDir, st: gate.ReviewStatus) -> str:
    """Who acts next and what they do, the command of an operator, and the reason that the
    command that refuses gives."""
    step = reviews.WHO[info.kind].get(
        st.next_step, reviews.Step("person", st.next_step)
    )
    out = [
        (
            f"<h2>Next: {html.esc(info.next)}</h2><p><strong>{html.esc(step.who)}</strong> "
            f"acts. {html.esc(step.text)}</p>"
        )
    ]
    if step.command:
        shown = step.command.replace("{dir}", info.path)
        out.append(f'<pre class="log">{html.esc(shown)}</pre>')
    if step.brief:
        out.append(_operator(info, step))
    if st.blocked:
        waits = info.label == "waiting for"
        failing = not waits and st.next_step not in (
            *reviews.COMMIT_STEPS,
            "push-seal",
            *(("propose",) if info.label == "finished" else ()),
        )
        lead = "Waiting for: " if waits else ""
        out.append(
            f'<p class="{"error" if failing else ""}">{lead}{html.esc(st.blocked)}</p>'
        )
    return "".join(out)


def _buttons(
    request: Request, spec: RegenSpec, info: status.ReviewDir, st: gate.ReviewStatus
) -> str:
    """The buttons that the next step allows."""
    action, out = st.next_step, []
    if action == "page" and not st.blocked:
        stage = reviews.next_stage(spec, info)
        out.append(
            html.form(
                f"/review/{info.id}/page", request.token, "", f"Build the {stage} page"
            )
        )
    elif action == "intake":
        out.append(_upload_section(request, spec, info))
    elif action in reviews.COMMIT_STEPS:
        out.append(_commit_section(request, info))
    elif action == "push-seal":
        out.append(sections.push_block(request, f"/review/{info.id}/push"))
        out.append(sections.branch_block(request, f"/review/{info.id}/branch"))
    if info.kind == "coding" and action in _BUTTONS and st.committed:
        out.append("<h2>Agent</h2>" + _agent_section(request, info))
    return "".join(out)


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
    waits = (
        reviews.WHO[info.kind].get(st.next_step, reviews.Step("person", "")).who
        == "operator"
    )
    parts += [
        _next_step(info, st),
        _unread_upstream(root, info, st),
        _buttons(request, spec, info, st),
        f"<p>{_check_link(root, info)}</p>",
    ]
    return render(request, title, "".join(parts), refresh=5 if waits else 0)


# --- serving a review page --------------------------------------------------------------------------


def serve_page(request: Request) -> Response:
    """``GET /review/<id>/<page>.html``: the review page, if it equals the rebuild.

    The page is served byte for byte, with a policy for this route alone. A file that is not
    the page that the records give, a page of a stage that is not reached, a directory of
    another version, a directory whose records are damaged: nothing is served, and the reason
    says why, without a path of this machine.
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
    try:
        if kind == "gate":
            wanted = set(gate.rebuild_pages(spec, root / info.path, stage).values())
        else:
            wanted = {coding.rebuild_page(spec, root / info.path, stage)}
    except (ConfigurationError, gate.Failed, OSError, ValueError, KeyError) as exc:
        return problem(request, 409, "Not served", plain(exc, root))
    data = path.read_bytes()
    if data not in wanted:
        rel = f"{info.path}/{name}.html"
        return problem(
            request, 409, "Not served",
            f"The page file {rel} is not the page that the records give; it is not "
            "served. It was changed after it was built, or a record that it is built from "
            "was. Nothing is lost with the file: your answers are kept by the browser, not "
            f"in it. Delete it in a terminal with: rm {rel} Then load the page of the "
            f'directory again and press "Build the {stage} page".',
        )  # fmt: skip
    return Response(200, data, "text/html; charset=utf-8", policy=page_policy(data))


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
    "The page opens in a tab of its own, and this tab stays as it is. Answer there. "
    "When every answer is saved, press the download button of the page. Then come "
    "back to this tab, open the page of the directory and give the downloaded file, "
    "unchanged, to the interface."
)
"""What the result of a built page says above the link that opens the page."""


def post_page(request: Request) -> Response:
    """``POST /review/<id>/page``: build the next page as a job."""
    got = _guarded(request, "page")
    if isinstance(got, Response):
        return got
    spec, info = got
    if info.raw and info.raw.blocked:
        return problem(request, 409, "Not now", info.raw.blocked)
    root = request.app.project.root

    def work() -> Outcome:
        if info.kind == "gate":
            path, problems = gate.page(spec, root / info.path).path, []
        else:
            made, problems = coding.page(root, root / info.path)
            path = made.path if made is not None else root
        if problems:
            return Outcome.problems(
                f"{len(problems)} problems", [plain(p.format(), root) for p in problems]
            )
        rel = path.resolve().relative_to(root.resolve()).as_posix()
        name = Path(rel).name
        opens = (
            (
                {
                    "text": f"Open the page {name}",
                    "href": f"/review/{info.id}/{name}",
                    "lead": OPEN_AND_ANSWER,
                    "new_tab": True,
                },
            )
            if re.fullmatch(rf"{_PAGE}\.html", name)
            else ()
        )
        return Outcome(
            "ok", f"built {name}",
            message=f"The page {rel} was built from the records. Open it, answer there and export the answers.",
            files=(rel,), next=(*opens, *_back(info)),
        )  # fmt: skip

    return start(
        request,
        "review-page",
        f"Build a page of {info.path}",
        {"dir": info.path},
        work,
        True,
    )


def post_intake(request: Request) -> Response:
    """``POST /review/<id>/intake``: hand the uploaded bytes, unchanged, to the intake."""
    got = _guarded(request, "intake")
    if isinstance(got, Response):
        return got
    spec, info = got
    data = request.files.get("answers", b"")
    root, store = request.app.project.root, request.app.store

    def work(job: Job) -> Outcome:
        target = store.directory / job.id / "upload.toml"
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)  # exactly the bytes that were sent
        try:
            return _intake(spec, root, info, target)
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
    spec: RegenSpec, root: Path, info: status.ReviewDir, source: Path
) -> Outcome:
    """The intake of the engine on the uploaded file. Every message is the engine's own, with
    the file it was given called "the uploaded file" and no path of this machine."""
    back = ({"text": "Back to the directory", "href": f"/review/{info.id}/"},)

    def words(line: object) -> str:
        said = str(line).replace(str(source), "the uploaded file")
        return plain(said.replace(str(source.resolve()), "the uploaded file"), root)

    def refused(lines: Sequence[object]) -> Outcome:
        return Outcome.problems(
            f"refused: {len(lines)} problems",
            [words(x) for x in lines],
            message=INTAKE_WAY,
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
    message = f"Taken in: the {got.stage} answers, {got.runs} runs."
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
    message = f"Taken in: the {taken.stage} stage, {taken.ratings} ratings."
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


def post_commit(request: Request) -> Response:
    """``POST /review/<id>/commit``: commit the fixed files of the next step; a job of its own."""
    got = _guarded(request, *reviews.COMMIT_STEPS)
    if isinstance(got, Response):
        return got
    _spec, info = got
    app, root = request.app, request.app.project.root
    states, names = _states(app, info)
    changed = reviews.changed_text(reviews.changed_after_commit(info, states, names))
    if changed:
        return problem(request, 409, "Not now", changed)
    picked = reviews.commit_files(root, info, states, names)
    if picked is None or not picked[0]:
        return problem(
            request, 409, "Not now", "There is nothing to commit for this step."
        )
    files, message = picked
    inputs = {"dir": info.path, "step": info.raw.next_step if info.raw else ""}
    return sections.commit_job(
        request, f"Commit the files of {info.path}", inputs,
        lambda digest: commit.run_files(root, files, message, digest), "review-commit",
        _back(info),
    )  # fmt: skip


def post_push(request: Request) -> Response:
    """``POST /review/<id>/push``: push the branch to its upstream, never forced."""
    got = _guarded(request, "push-seal")
    if isinstance(got, Response):
        return got
    return sections.push_job(
        request, f"Push for {got[1].path}", {"dir": got[1].path}, _back(got[1])
    )


def post_branch(request: Request) -> Response:
    """``POST /review/<id>/branch``: go on from a new branch without an upstream."""
    got = _guarded(request, "push-seal")
    if isinstance(got, Response):
        return got
    return sections.branch_job(
        request,
        f"Branch without an upstream for {got[1].path}",
        {"dir": got[1].path},
        _back(got[1]),
    )


def post_agent(request: Request) -> Response:
    """``POST /review/<id>/agent``: run an approved agent command as a long job."""
    got = _guarded(request)  # the reasons that fit an agent are given by agent_allowed
    if isinstance(got, Response):
        return got
    _spec, info = got
    root, role = request.app.project.root, request.one("role")
    if role not in agents.ROLES:
        return problem(request, 400, "Agent", "There is no button for this role.")
    reason = reviews.agent_allowed(
        info, (root / info.path / "coding-final.html").exists()
    )
    if reason:
        return problem(request, 409, "Not now", reason)
    if role == "coding-check" and not (info.raw and info.raw.proposals):
        return problem(request, 409, "Not now", "There is no proposal to check yet.")
    try:
        agent = agents.find(root, role)
    except ConfigurationError as exc:
        return problem(request, 400, "Agent", plain(exc, root))
    if agent is None:
        return problem(request, 400, "Agent", f"No command is configured for {role}.")
    state = _approval(root, agent)
    if state != "yes":
        return problem(
            request,
            403,
            "Agent",
            f"The command for {role} {re.sub('<[^>]+>', '', _APPROVAL_WORDS[state])}",
        )
    brief = (
        f"{info.path}/{'BRIEF.md' if role == 'coding-propose' else 'BRIEF-CHECK.md'}"
    )
    argv = agents.expand(agent, brief, f"{info.path}/proposals")
    # the approved program, started by the path that a terminal would start it by
    argv[0] = str(agents.program_as_found(root, agent.argv[0]))

    def collect(code: int) -> Outcome:
        return Outcome(
            summary=f"the {role} agent ended",
            message="The agent ended. Its output is not shown here: it can hold the proposal. "
            "The directory page shows whether a proposal is present and passes the check.",
            next=({"text": "Back to the directory", "href": f"/review/{info.id}/"},),
        )

    try:
        job = request.app.store.runner.start(
            "agent", f"Run the {role} agent", {"dir": info.path, "role": role},
            argv, root, collect, timeout=agent.timeout_s, results=False,
        )  # fmt: skip
    except Busy as exc:
        return busy(request, exc)
    return redirect(f"/jobs/{job.id}")


ROUTES: tuple[Route, ...] = tuple(
    Route(method, re.compile(pattern), handler)
    for method, pattern, handler in (
        ("GET", rf"/review/{_ID}/", directory_page),
        ("GET", rf"/review/{_ID}/{_PAGE}\.html", serve_page),
        ("POST", rf"/review/{_ID}/page", post_page),
        ("POST", rf"/review/{_ID}/intake", post_intake),
        ("POST", rf"/review/{_ID}/commit", post_commit),
        ("POST", rf"/review/{_ID}/push", post_push),
        ("POST", rf"/review/{_ID}/branch", post_branch),
        ("POST", rf"/review/{_ID}/agent", post_agent),
    )
)
"""The routes of the review pages, added to the table of `babregen_slm.ui.routes`."""
