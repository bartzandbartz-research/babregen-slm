# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The commit and the push as they are shown and run, for every page that offers them.

A job page offers the commit of the files of a job, and the page of a review directory offers
the commit of the fixed files of its next step. Both show the same plan (the files with their
hashes, the branch, the message, a note) with one button, and both run the same two jobs: a
commit, then a push that lists every commit the upstream lacks and is never forced. The
difference is what the form posts to and where the plan comes from.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from babregen._tools import ConfigurationError

from babregen_slm.ui import commit, html
from babregen_slm.ui.jobs import Outcome
from babregen_slm.ui.web import Request, Response, start

__all__ = [
    "branch_block",
    "branch_job",
    "commit_block",
    "commit_job",
    "push_block",
    "push_job",
]

COMMIT_NOTE = (
    "Other staged changes stay staged. The commit is verified afterwards; nothing is pushed "
    "by this button. The hash of a file is shown, never its content."
)
PUSH_NOTE = (
    "The push is never forced. After a refusal nothing is pulled, rebased or merged."
)


def commit_block(request: Request, plan: commit.Plan, action: str, root: Path) -> str:
    """The plan of a commit and its button.

    Args:
        request: The request, for the form token.
        plan: The plan, made just now (`babregen_slm.ui.commit.plan_files`).
        action: The route that the button posts to.
        root: The project root, for the editor links.

    Returns:
        str: A table of the files with their hashes (the files below ``sealed/`` only as a
        count, held back), the branch and the message, a note and the form.
    """
    shown = [f for f in plan.files if "sealed" not in Path(f[0]).parts]
    held = len(plan.files) - len(shown)
    rows: list[list[object]] = [
        [html.editor_link(root / f, text=f), h[:16] + "..."] for f, h in shown
    ]
    if held:
        rows.append([f"{held} files below sealed/", "held back, not displayed"])
    upstream = (
        f"{plan.branch} -> {plan.upstream}"
        if plan.upstream
        else f"{plan.branch} (no upstream: nothing is pushed)"
    )
    facts = "".join(
        f"<dt>{html.esc(k)}</dt><dd>{html.esc(v)}</dd>"
        for k, v in (("branch", upstream), ("message", plan.message))
    )
    field = html.Html(f'<input type="hidden" name="digest" value="{plan.digest}">')
    return (
        html.table(["file", "sha256"], rows)
        + f'<dl class="facts">{facts}</dl><p class="note">{COMMIT_NOTE}</p>'
        + html.form(action, request.token, field, "Commit")
    )


def push_block(request: Request, action: str, label: str = "Push") -> str:
    """What a push would send, and its button (named `label`); the reason if there is nothing
    to push or no upstream, or the first push of a branch that has none."""
    try:
        plan = commit.plan_push(request.app.project.root)
    except ConfigurationError as exc:
        return _first_push_block(request, action) or f"<p>{html.esc(exc)}</p>"
    if plan.count == 0:
        return f"<p>{html.esc(plan.upstream)} holds every commit.</p>"
    listed = "".join(f"<li>{html.esc(c)}</li>" for c in plan.commits)
    more = (
        f"<p>and {plan.count - len(plan.commits)} more</p>"
        if plan.count > len(plan.commits)
        else ""
    )
    field = html.Html(f'<input type="hidden" name="head" value="{plan.head}">')
    return (
        f"<p>The push sends every commit that {html.esc(plan.upstream)} lacks, not only "
        f"this one:</p><ul>{listed}</ul>{more}"
        + html.form(action, request.token, field, label)
        + f'<p class="note">{PUSH_NOTE}</p>'
    )


def _first_push_block(request: Request, action: str) -> str:
    """The first push of a branch without an upstream: where it goes, and its button.
    Empty if the branch has an upstream or the page cannot know its remote."""
    try:
        plan = commit.plan_first_push(request.app.project.root)
    except ConfigurationError:
        return ""
    fields = html.Html(
        '<input type="hidden" name="first" value="on">'
        f'<input type="hidden" name="head" value="{html.esc(plan.head)}">'
        f'<input type="hidden" name="url" value="{html.esc(plan.url)}">'
    )
    return (
        f"<p>The branch {html.esc(plan.branch)} has no upstream. The button publishes "
        f"it as a new branch {html.esc(plan.branch)} at</p>"
        f'<pre class="log">{html.esc(plan.url)}</pre>'
        f"<p>with the commit {html.esc(plan.head[:12])}, and sets that branch as the "
        "upstream. It first asks the remote whether the name is free: a name that the "
        "remote holds is never written over.</p>"
        + html.form(
            action,
            request.token,
            fields,
            f"Publish the branch {plan.branch} as a new branch",
        )
        + f'<p class="note">{PUSH_NOTE}</p>'
    )


def _led(run: Callable[[], Outcome], back: tuple[dict[str, str], ...]):  # type: ignore[no-untyped-def]
    """`run`, with the way on of its outcome replaced by `back` if one is given: the job of
    a review directory leads back to the page of the directory, where the next step is.
    """
    if not back:
        return run
    return lambda: replace(run(), next=back)


def commit_job(
    request: Request,
    title: str,
    inputs: dict,
    run: Callable[[str], Outcome],
    kind: str = "commit",
    back: tuple[dict[str, str], ...] = (),
) -> Response:
    """Run a commit as a job of its own: `run` gets the digest that the page showed."""
    digest = request.one("digest")
    return start(request, kind, title, inputs, _led(lambda: run(digest), back), True)


def push_job(
    request: Request, title: str, inputs: dict, back: tuple[dict[str, str], ...] = ()
) -> Response:
    """Run a push as a job of its own: the head that the page showed is checked first."""
    root = request.app.project.root
    head = request.one("head")
    if request.one("first") == "on":  # a branch without an upstream, under a new name
        url = request.one("url")
        run = lambda: commit.run_first_push(root, head, url)
    else:
        run = lambda: commit.run_push(root, head)
    return start(request, "push", title, inputs, _led(run, back), True)


BRANCH_NOTE = (
    "Nothing is pushed and nothing is deleted. The push is what shows that the seal was "
    "there before the rating; without it the blind page records pushed = false."
)


def branch_block(request: Request, action: str) -> str:
    """The way on for who cannot push: the new branch without an upstream, and its button.
    Empty if the branch has no upstream or git is in a state that allows no switch."""
    try:
        plan = commit.plan_branch(request.app.project.root)
    except ConfigurationError:
        return ""
    fields = html.Html(
        f'<input type="hidden" name="head" value="{html.esc(plan.head)}">'
        f'<input type="hidden" name="name" value="{html.esc(plan.name)}">'
    )
    return (
        f"<h2>If you cannot push to {html.esc(plan.upstream)}</h2>"
        f"<p>The work can go on from a new branch without an upstream, "
        f"<code>{html.esc(plan.name)}</code>, which starts at this commit. The branch "
        f"{html.esc(plan.branch)} stays as it is.</p>"
        + html.form(action, request.token, fields, "Continue without a push")
        + f'<p class="note">{BRANCH_NOTE}</p>'
    )


def branch_job(
    request: Request, title: str, inputs: dict, back: tuple[dict[str, str], ...] = ()
) -> Response:
    """Switch to the new branch as a job of its own: head and name are checked first."""
    root = request.app.project.root
    head, name = request.one("head"), request.one("name")
    return start(
        request,
        "branch",
        title,
        inputs,
        _led(lambda: commit.run_branch(root, head, name), back),
        True,
    )
