# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: the commits
and the push of a gate, in states that the person does not choose.

A test whose name starts with ``test_finding_`` states what would be right and FAILS today;
the others hold. Everything is a FIXTURE in a temporary project.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from conftest import git
from ui_client import running
from ui_review_walk import (
    Browser,
    ManyFlow,
    address_of,
    cli,
    give,
    log,
    press,
    text,
    wait_job,
)

pytestmark = pytest.mark.regen

REL = "regen/runs/gate/g"


def sealed(tmp: Path, *, upstream: bool = False) -> tuple[ManyFlow, Path | None]:
    flow = ManyFlow(tmp, survivors=2)
    bare = flow.upstream() if upstream else None
    report = flow.mutation_report()
    if upstream:
        git(flow.outer, "push", "-q")
    flow.dir = flow.root / REL
    assert cli(flow.root, "gate", "start", REL, report)[0] == 0
    flow.operator()
    flow.since = git(flow.root, "rev-parse", "HEAD")
    return flow, bare


def login(server) -> Browser:
    server.app.store.runner.grace = 0.5
    who = Browser(server)
    who.login()
    return who


def ok(job) -> None:
    assert job.exit_class == "ok", job.summary


def test_a_commit_of_the_gate_leaves_every_other_change_as_it_was(tmp_path):
    """Another file is staged, a tracked file is changed and a file is untracked when the seal
    is committed. The commit holds the five files of its list, the staged file stays staged
    and out of the commit, the others stay as they were, and the gate goes on with the dirty
    tree to its end."""
    flow, _ = sealed(tmp_path)
    (flow.root / "staged.txt").write_text("staged\n")
    git(flow.root, "add", "staged.txt")
    name = next(
        n for n in git(flow.root, "ls-files").splitlines() if n.endswith("__init__.py")
    )
    tracked = flow.root / name
    tracked.write_text(tracked.read_text() + "\n# changed\n")
    (flow.root / "loose.txt").write_text("loose\n")
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, "gate")
        ok(wait_job(web, press(web, address, "commit")))
        message, files = log(flow.root, flow.since)[0]
        assert message == "gate(core.calc): seal"
        assert sorted(Path(f.split("\t")[1]).name for f in files) == sorted(
            [
                ".gitignore",
                "BRIEF-first.md",
                "BRIEF-second.md",
                "gate.toml",
                "seal.toml",
            ]
        )
        for stage in ("blind", "second", "third"):
            ok(wait_job(web, press(web, address, "page")))
            ok(wait_job(web, give(web, address, flow.export(stage))))
            ok(wait_job(web, press(web, address, "commit")))
    assert cli(flow.root, "gate", "check", REL)[0] == 0
    left = {
        line.strip() for line in git(flow.outer, "status", "--porcelain").splitlines()
    }
    assert left == {f"M demo/{name}", "?? demo/loose.txt", "A  demo/staged.txt"}


def test_a_file_that_changes_after_the_page_was_shown_stops_the_commit(tmp_path):
    """The page of the gate is open, then `seal.toml` changes. The button of the old page
    makes no commit; the page loaded again commits what is there now."""
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, "gate")
        old = web.get(address).body
        seal = flow.dir / "seal.toml"
        seal.write_bytes(seal.read_bytes() + b"\n")
        job = wait_job(web, press(web, address, "commit", old))
        assert job.exit_class == "failed"
        assert (
            job.summary == "A file changed since the page was shown; reload the page."
        )
        assert log(flow.root, flow.since) == []


@pytest.mark.parametrize("what", ["refuses", "gone", "ahead"])
def test_a_push_that_fails_leaves_the_push_and_the_way_without_it(tmp_path, what):
    """The upstream refuses the push, is gone, or holds a commit that the branch lacks. The
    job fails in the words of git and says that the interface does not pull or force; the
    page of the gate keeps the push and the new branch without an upstream; the page of the
    blind stage is not built before one of the two is done."""
    flow, bare = sealed(tmp_path, upstream=True)
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, "gate")
        ok(wait_job(web, press(web, address, "commit")))
        if what == "refuses":
            hook = bare / "hooks" / "pre-receive"
            hook.write_text("#!/bin/sh\necho 'REMOTE SAYS NO' >&2\nexit 1\n")
            hook.chmod(0o755)
        elif what == "gone":
            shutil.rmtree(bare)
        else:
            other = tmp_path / "other"
            git(tmp_path, "clone", "-q", str(bare), str(other))
            git(other, "config", "user.name", "O")
            git(other, "config", "user.email", "o@example.org")
            (other / "x.txt").write_text("x\n")
            git(other, "add", "x.txt")
            git(other, "commit", "-q", "-m", "other work")
            git(other, "push", "-q")
        page = web.get(address).body
        job = wait_job(web, press(web, address, "push", page))
        assert job.exit_class == "failed"
        assert job.summary.startswith("git push was refused or failed")
        assert "resolve it in a terminal" in job.summary
        if what == "refuses":
            assert "REMOTE SAYS NO" in job.summary
        page = web.get(address).body
        assert f'action="{address}push"' in page and f'action="{address}branch"' in page
        assert web.post(f"{address}page", {}).status == 409
        ok(wait_job(web, press(web, address, "branch", page)))
        ok(wait_job(web, press(web, address, "page")))
        assert "pushed = false" in (flow.dir / "gate-blind.html").read_text()
        assert git(flow.root, "branch", "--show-current") == "main-unpushed"


def test_a_branch_whose_upstream_cannot_be_read_is_not_shown_as_one_without_upstream(
    tmp_path,
):
    """The branch names an upstream in its configuration and the remote-tracking ref is
    missing (a pruned fetch, a renamed branch of the remote). The page of the gate then says
    nothing of a push, the blind page is built with pushed = false, and no word tells the
    person that the seal was not pushed although the branch has an upstream."""
    flow, _bare = sealed(tmp_path, upstream=True)
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, "gate")
        ok(wait_job(web, press(web, address, "commit")))
        git(flow.outer, "update-ref", "-d", "refs/remotes/origin/main")
        assert git(flow.outer, "config", "branch.main.merge") == "refs/heads/main"
        page = text(web.get(address).body)
        assert "push" in page.lower(), page[:420]
