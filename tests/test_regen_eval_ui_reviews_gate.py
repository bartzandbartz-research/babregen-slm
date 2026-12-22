# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The gate in the browser: one page, one submission, one commit.

Everything is a FIXTURE in a temporary project: the gate is prepared by ``babregen gate
prepare`` with a proposer script and a draw that the test names, and the answers are dummy
answers written from the data of the page, never a human rating.
"""

from __future__ import annotations

import re

import pytest
from babregen.review import gate
from conftest import git
from gate_project import DIR
from ui_client import running
from ui_review_helpers import submit
from ui_review_walk import (
    Browser,
    ManyFlow,
    address_of,
    cli,
    give,
    log,
    press,
    text,
    tree,
    wait_job,
)

from babregen_slm.ui import reviews

pytestmark = pytest.mark.regen


def login(server) -> Browser:
    server.app.store.runner.grace = 0.5
    who = Browser(server)
    who.login()
    return who


def ok(job) -> None:
    assert job.exit_class == "ok", job.summary


def prepared(tmp, survivors: int = 3, drawn: tuple[str, ...] = ()) -> ManyFlow:
    flow = ManyFlow(tmp, survivors=survivors)
    flow.prepare(drawn)
    flow.since = git(flow.root, "rev-parse", "HEAD")
    return flow


def report_shape(flow: ManyFlow) -> str:
    code, out = cli(flow.root, "gate", "report", DIR)
    assert code == 0, out
    return out


@pytest.mark.parametrize(("survivors", "drawn"), [(1, ()), (11, ("M002", "M007"))])
def test_a_gate_in_the_browser_leaves_the_files_and_the_report_of_the_terminal(
    tmp_path, survivors, drawn
):
    """With no drawn mutant and with two: the committed files of the gate directory are the
    same on both paths, the tree is clean, `gate check` finds nothing and `gate report` says
    the same. The browser makes one commit, which holds the sealed files."""
    (tmp_path / "b").mkdir()
    (tmp_path / "t").mkdir()
    b, t = prepared(tmp_path / "b", survivors, drawn), prepared(
        tmp_path / "t", survivors, drawn
    )
    with running(b.root) as server:
        web = login(server)
        address = address_of(web, "gate")
        ok(wait_job(web, submit(web, b, address, b.export())))
        assert "Nothing: the gate is complete" in web.get(address).body
    assert cli(t.root, "gate", "intake", DIR, str(t.export()))[0] == 0
    git(t.root, "add", DIR)
    git(t.root, "commit", "-q", "-m", "gate: rating")
    assert sorted(tree(b.root, DIR)) == sorted(tree(t.root, DIR))
    for flow in (b, t):
        assert git(flow.outer, "status", "--porcelain") == ""
        assert cli(flow.root, "gate", "check", DIR) == (0, "ok (reached: complete)\n")
    assert report_shape(b) == report_shape(t)
    ((message, files),) = log(b.root, b.since)
    assert message == "gate(core.calc): rating"
    names = sorted(f.split(f"{DIR}/")[1] for f in files)
    assert names == sorted(
        [
            "BRIEF.md", "gate.html", "gate.toml", "rating.toml", "seal.toml",
            "verdicts.toml", *(f"sealed/{name}" for name in reviews.SEALED_FILES),
        ]
    )  # fmt: skip


def test_the_sealed_files_of_the_commit_are_those_of_the_engine():
    """The commit list names the files below ``sealed/`` by the fixed names of the engine,
    and the log of the proposer."""
    assert reviews.SEALED_FILES == (
        *(f"{name}.toml" for name in gate._SEALED_FILES),
        "propose.log",
    )


def test_a_gate_that_was_committed_in_a_terminal_is_completed_by_the_submission(
    tmp_path,
):
    """Whoever commits the gate directory in a terminal before the rating commits
    ``.gitignore`` too. The submission then commits its removal with the rating and the
    sealed files, the tree is clean, and a clone of the archive checks the gate."""
    flow = prepared(tmp_path)
    git(flow.root, "add", DIR)
    git(flow.root, "commit", "-q", "-m", "gate: seal")
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, "gate")
        ok(wait_job(web, submit(web, flow, address, flow.export())))
        page = text(web.get(address).body)
        assert "stage complete" in page and "Nothing: the gate is complete" in page
    left = git(flow.outer, "status", "--porcelain", "--untracked-files=all")
    assert left == "", f"the page says complete, and these are not committed:\n{left}"
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(flow.outer), str(clone))
    assert cli(clone / "demo", "gate", "check", DIR)[0] == 0


def test_a_rating_that_changed_after_its_commit_is_not_offered_for_commit(tmp_path):
    """The rating is committed, and the draw is open. Then ``rating.toml`` changes on disk.
    `gate check` calls that a problem. The page of the gate shows the problem in place of a
    next step, offers no commit, and the commit is refused."""
    flow = prepared(tmp_path, drawn=("M002",))
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, "gate")
        ok(wait_job(web, submit(web, flow, address, flow.export())))
        rating = flow.dir / "rating.toml"
        rating.write_bytes(
            rating.read_bytes().replace(b'verdict = "output"', b'verdict = "gap"')
        )
        code, said = cli(flow.root, "gate", "check", DIR)
        assert code == 1 and "rating.toml: changed since its commit" in said
        page = web.get(address).body
        assert f'action="{address}commit"' not in page, text(page)[:420]
        assert "A committed file changed" in page
        refused = web.post(f"{address}commit", {})
        assert refused.status == 409 and "rating.toml changed" in text(refused.body)


def test_a_page_that_is_not_served_names_a_way_out(tmp_path):
    """The page file exists and is not the page that the records give (it was saved by an
    editor). Its link answers 409 "not served", and the refusal names the file and the way
    out: delete it and prepare the gate again, which writes the page that is missing."""
    flow = prepared(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, "gate")
        built = flow.dir / "gate.html"
        built.write_text(built.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        assert f'href="{address}gate.html"' in web.get(address).body
        served = web.get(f"{address}gate.html")
        assert served.status == 409 and "it is not served" in served.body
        told = text(served.body)
        assert f"rm {DIR}/gate.html" in told and "Prepare the gate" in told
        built.unlink()
        waiting = text(web.get(address).body)
        assert "gate.html is missing" in waiting and "Prepare the gate" in waiting
        # the page names the button, not the command of a terminal
        assert "babregen gate prepare" not in waiting
        assert web.get(f"{address}gate.html").status == 404
        flow.prepare()
        assert web.get(f"{address}gate.html").status == 200


def test_the_job_of_a_review_commit_links_back_to_its_directory(tmp_path):
    """The way without the form of the page: the upload takes the rating in and commits
    nothing, the page of the directory then offers the one commit, and the job page of that
    commit links back to the directory."""
    flow = prepared(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, "gate")
        ok(wait_job(web, give(web, address, flow.export())))
        assert log(flow.root, flow.since) == []
        done = wait_job(web, press(web, address, "commit"))
        ok(done)
        page = web.get(f"/jobs/{done.id}").body
        assert f'href="{address}"' in page, text(page)[-260:]
    assert git(flow.outer, "status", "--porcelain") == ""


def test_a_gate_that_is_not_sealed_says_that_the_page_study_prepares_it(tmp_path):
    """A preparation that stopped leaves a gate that is started and not sealed. Its page
    says who acts and where the button is, and has no form of its own; the check reaches
    "started"."""
    flow = ManyFlow(tmp_path, survivors=3)
    flow.started()
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, "gate")
        waiting = web.get(address).body
        said = text(waiting)
        assert "person acts" in said and reviews.PREPARE_TEXT in said
        assert not re.search("stage [0-9]|blind", said)
        assert "<form" not in waiting.split("<main>")[1].split("</main>")[0]
        checked = wait_job(web, web.post("/step/gate-check", {"dir": DIR}))
        assert checked.summary == "reached started: 0 problems"
