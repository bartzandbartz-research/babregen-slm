# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The commit of a gate by its button, in states that the person does not choose.

The button is the way of a person who took the answers in as a file; the submission of the
page commits by itself (`test_ui_review_submit`). Everything is a FIXTURE in a temporary
project.
"""

from __future__ import annotations

import pytest
from conftest import git
from gate_project import DIR
from ui_client import running
from ui_review_walk import (
    Browser,
    ManyFlow,
    address_of,
    cli,
    give,
    log,
    press,
    wait_job,
)

from babregen_slm.ui import reviews

pytestmark = pytest.mark.regen


def rated(web: Browser, flow: ManyFlow) -> str:
    """The rating of the gate is taken in from a file and not committed; its address."""
    flow.prepare()
    flow.since = git(flow.root, "rev-parse", "HEAD")
    address = address_of(web, "gate")
    ok(wait_job(web, give(web, address, flow.export())))
    return address


def login(server) -> Browser:
    server.app.store.runner.grace = 0.5
    who = Browser(server)
    who.login()
    return who


def ok(job) -> None:
    assert job.exit_class == "ok", job.summary


def test_a_commit_of_the_gate_leaves_every_other_change_as_it_was(tmp_path):
    """Another file is staged, a tracked file is changed and a file is untracked when the
    gate is committed. The commit holds the files of its list, the staged file stays staged
    and out of the commit, and the others stay as they were."""
    flow = ManyFlow(tmp_path, survivors=2)
    flow.report()
    (flow.root / "staged.txt").write_text("staged\n")
    git(flow.root, "add", "staged.txt")
    name = next(
        n for n in git(flow.root, "ls-files").splitlines() if n.endswith("__init__.py")
    )
    tracked = flow.root / name
    with running(flow.root) as server:
        web = login(server)
        address = rated(web, flow)
        tracked.write_text(tracked.read_text() + "\n# changed\n")
        (flow.root / "loose.txt").write_text("loose\n")
        ok(wait_job(web, press(web, address, "commit")))
    ((message, files),) = log(flow.root, flow.since)
    assert message == "gate(core.calc): rating"
    assert sorted(f.split(f"{DIR}/")[1] for f in files) == sorted(
        [
            "BRIEF.md", "gate.html", "gate.toml", "rating.toml", "seal.toml",
            "verdicts.toml", *(f"sealed/{name}" for name in reviews.SEALED_FILES),
        ]
    )  # fmt: skip
    assert cli(flow.root, "gate", "check", DIR)[0] == 0
    left = {
        line.strip() for line in git(flow.outer, "status", "--porcelain").splitlines()
    }
    assert left == {f"M demo/{name}", "?? demo/loose.txt", "A  demo/staged.txt"}


def test_a_file_that_changes_after_the_page_was_shown_stops_the_commit(tmp_path):
    """The page of the gate is open, then a file of the commit changes. The button of the
    old page makes no commit."""
    flow = ManyFlow(tmp_path, survivors=2)
    with running(flow.root) as server:
        web = login(server)
        address = rated(web, flow)
        old = web.get(address).body
        brief = flow.dir / "BRIEF.md"
        brief.write_bytes(brief.read_bytes() + b"\n")
        job = wait_job(web, press(web, address, "commit", old))
        assert job.exit_class == "failed"
        assert (
            job.summary == "A file changed since the page was shown; reload the page."
        )
        assert log(flow.root, flow.since) == []
