# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The gate and the coding in the browser: one page, one submission, one commit.

Everything is a FIXTURE in a temporary project: the directory is prepared by ``babregen gate
prepare`` or ``babregen coding prepare`` with a proposer script and a draw that the test
names, and the answers are dummy answers written from the data of the page, never a human
rating. The two are one procedure, so every test runs for both.
"""

from __future__ import annotations

import re

import pytest
from babregen.review import _engine, _sealed
from conftest import git
from ui_client import running
from ui_review_helpers import SubCoding, submit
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

from babregen_slm.ui import reviews, status

pytestmark = pytest.mark.regen

both = pytest.mark.parametrize("kind", ["gate", "coding"])
DRAWN = {"gate": ("M002", "M007"), "coding": ("I1",)}
CHANGED = {
    "gate": (b'verdict = "output"', b'verdict = "gap"'),
    "coding": (b'category = "records"', b'category = "unknown"'),
}
"""An answer of the fixture in ``rating.toml``, and what a slip makes of it."""


def login(server) -> Browser:
    server.app.store.runner.grace = 0.5
    who = Browser(server)
    who.login()
    return who


def ok(job) -> None:
    assert job.exit_class == "ok", job.summary


def flow_of(tmp, kind: str, survivors: int = 3):
    return ManyFlow(tmp, survivors=survivors) if kind == "gate" else SubCoding(tmp)


def prepared(tmp, kind: str, survivors: int = 3, drawn: tuple[str, ...] = ()):
    flow = flow_of(tmp, kind, survivors)
    flow.prepare(drawn)
    flow.since = git(flow.root, "rev-parse", "HEAD")
    return flow


def report_shape(flow) -> str:
    code, out = cli(flow.root, flow.kind, "report", flow.rel)
    assert code == 0, out
    return out


@both
@pytest.mark.parametrize("drawn", [False, True])
def test_a_review_in_the_browser_leaves_the_files_and_the_report_of_the_terminal(
    tmp_path, kind, drawn
):
    """With nothing drawn and with a draw: the committed files of the directory are the same
    on both paths, the tree is clean, the check finds nothing and the report says the same.
    The browser makes one commit, which holds the sealed files."""
    (tmp_path / "b").mkdir()
    (tmp_path / "t").mkdir()
    picked = DRAWN[kind] if drawn else ()
    b = prepared(tmp_path / "b", kind, 11, picked)
    t = prepared(tmp_path / "t", kind, 11, picked)
    rel = b.rel
    with running(b.root) as server:
        web = login(server)
        address = address_of(web, kind)
        ok(wait_job(web, submit(web, b, address, b.export())))
        assert f"Nothing: the {kind} is complete" in web.get(address).body
    assert cli(t.root, kind, "intake", rel, str(t.export()))[0] == 0
    git(t.root, "add", rel)
    git(t.root, "commit", "-q", "-m", f"{kind}: rating")
    assert sorted(tree(b.root, rel)) == sorted(tree(t.root, rel))
    for flow in (b, t):
        assert git(flow.outer, "status", "--porcelain") == ""
        assert cli(flow.root, kind, "check", rel) == (0, "ok (reached: complete)\n")
    assert report_shape(b) == report_shape(t)
    ((message, files),) = log(b.root, b.since)
    unit = "core.calc" if kind == "gate" else "fibonacci"
    assert message == f"{kind}({unit}): rating"
    names = sorted(f.split(f"{rel}/")[1] for f in files)
    assert names == sorted(
        [
            "BRIEF.md", f"{kind}.html", f"{kind}.toml", "rating.toml", "seal.toml",
            status.REVIEWS[kind].result,
            *(f"sealed/{name}" for name in reviews.SEALED_FILES),
        ]
    )  # fmt: skip


def test_the_sealed_files_of_the_commit_are_those_of_the_engine():
    """The commit list names the files below ``sealed/`` by the fixed names of the engine,
    and the log of the proposer."""
    assert reviews.SEALED_FILES == (
        *(f"{name}.toml" for name in _sealed._FILES),
        "propose.log",
    )


@both
def test_a_review_that_was_committed_in_a_terminal_is_completed_by_the_submission(
    tmp_path, kind
):
    """Whoever commits the directory in a terminal before the answers commits
    ``.gitignore`` too. The submission then commits its removal with the rating and the
    sealed files, the tree is clean, and a clone of the archive checks the directory."""
    flow = prepared(tmp_path, kind)
    git(flow.root, "add", flow.rel)
    git(flow.root, "commit", "-q", "-m", f"{kind}: seal")
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, kind)
        ok(wait_job(web, submit(web, flow, address, flow.export())))
        page = text(web.get(address).body)
        assert "stage complete" in page and f"Nothing: the {kind} is complete" in page
    left = git(flow.outer, "status", "--porcelain", "--untracked-files=all")
    assert left == "", f"the page says complete, and these are not committed:\n{left}"
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(flow.outer), str(clone))
    assert cli(clone / "demo", kind, "check", flow.rel)[0] == 0


@both
def test_a_rating_that_changed_after_its_commit_is_not_offered_for_commit(
    tmp_path, kind
):
    """The rating is committed, and the draw is open. Then ``rating.toml`` changes on disk.
    The check calls that a problem. The page of the directory shows the problem in place of
    a next step, offers no commit, and the commit is refused."""
    flow = prepared(tmp_path, kind, drawn=DRAWN[kind][:1])
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, kind)
        ok(wait_job(web, submit(web, flow, address, flow.export())))
        rating = flow.dir / "rating.toml"
        rating.write_bytes(rating.read_bytes().replace(*CHANGED[kind]))
        code, said = cli(flow.root, kind, "check", flow.rel)
        assert code == 1 and "rating.toml: changed since its commit" in said
        page = web.get(address).body
        assert f'action="{address}commit"' not in page, text(page)[:420]
        assert "A committed file changed" in page
        refused = web.post(f"{address}commit", {})
        assert refused.status == 409 and "rating.toml changed" in text(refused.body)


@both
def test_a_page_that_is_not_served_names_a_way_out(tmp_path, kind):
    """The page file exists and is not the page that the records give (it was saved by an
    editor). Its link answers 409 "not served", and the refusal names the file and the way
    out: delete it and prepare again, which writes the page that is missing."""
    flow = prepared(tmp_path, kind)
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, kind)
        built, served_at = flow.dir / f"{kind}.html", f"{address}{kind}.html"
        built.write_text(built.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        assert f'href="{served_at}"' in web.get(address).body
        served = web.get(served_at)
        assert served.status == 409 and "it is not served" in served.body
        told = text(served.body)
        assert f"rm {flow.rel}/{kind}.html" in told and f"Prepare the {kind}" in told
        built.unlink()
        waiting = text(web.get(address).body)
        assert f"{kind}.html is missing" in waiting
        # the page names the button, not the command of a terminal
        assert f"Prepare the {kind}" in waiting
        assert f"babregen {kind} prepare" not in waiting
        assert web.get(served_at).status == 404
        flow.prepare()
        assert web.get(served_at).status == 200


@both
def test_the_job_of_a_review_commit_links_back_to_its_directory(tmp_path, kind):
    """The way without the form of the page: the upload takes the rating in and commits
    nothing, the page of the directory then offers the one commit, and the job page of that
    commit links back to the directory."""
    flow = prepared(tmp_path, kind)
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, kind)
        ok(wait_job(web, give(web, address, flow.export())))
        assert log(flow.root, flow.since) == []
        done = wait_job(web, press(web, address, "commit"))
        ok(done)
        page = web.get(f"/jobs/{done.id}").body
        assert f'href="{address}"' in page, text(page)[-260:]
    assert git(flow.outer, "status", "--porcelain") == ""


@both
def test_a_review_that_is_not_sealed_says_that_the_page_study_prepares_it(
    tmp_path, kind
):
    """A preparation that stopped leaves a directory that is started and not sealed. Its
    page says who acts and where the button is, and has no form of its own; the check
    reaches "started"."""
    flow = flow_of(tmp_path, kind)
    flow.started()
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, kind)
        waiting = web.get(address).body
        said = text(waiting)
        assert "person acts" in said and reviews.prepare_text(kind) in said
        assert not re.search("stage [0-9]|blind", said)
        assert "<form" not in waiting.split("<main>")[1].split("</main>")[0]
        checked = wait_job(web, web.post(f"/step/{kind}-check", {"dir": flow.rel}))
        assert checked.summary == "reached started: 0 problems"


def test_the_result_of_a_coding_opens_the_draw_by_item(tmp_path):
    """The submission of a coding says how many answers were taken in, with the runs by
    category, and opens the draw: one row for the planted item with its runs, the planted
    and the honest category, the answer and whether it followed. A run that the tool
    failed is counted as a tool failure and was not asked."""
    flow = prepared(tmp_path, "coding", drawn=("I1",))
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, "coding")
        done = wait_job(web, submit(web, flow, address, flow.export()))
        ok(done)
        page = text(web.get(f"/jobs/{done.id}").body)
    assert done.summary.startswith("taken in: 2 answers")
    assert "Taken in: 2 answers (runs: records 4, tool failure 1)" in page, page[:900]
    assert "1 of the 2 items was planted, written for a category" in page
    assert "The planted suggestions" in page and "I1 (a1, a2, a3)" in page
    assert "the report of the study names the runs" in page


def test_a_coding_of_an_earlier_babregen_is_not_read(tmp_path):
    """A coding directory that babregen 1.0.1 or earlier wrote shows as "not read" with the
    sentence of babregen, as it is. It has no page and takes no answer."""
    flow = flow_of(tmp_path, "coding")
    flow.dir.mkdir(parents=True)
    (flow.dir / "coding.toml").write_text('vocabulary = "coding/1"\n', encoding="utf-8")
    (flow.dir / "answers-own.toml").write_text("", encoding="utf-8")
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, "coding")
        said = text(web.get(address).body)
        assert status.NOT_READ in said and _engine.OLD_CODING in said
        assert web.get(f"{address}coding.html").status in (404, 409)
        assert web.post(f"{address}commit", {}).status == 409
