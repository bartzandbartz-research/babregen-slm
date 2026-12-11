# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: the coding.

A test whose name starts with ``test_finding_`` states what would be right and FAILS today;
the others hold. Everything is a FIXTURE in a temporary project: the answers are dummy
answers written from the data of the page, never a human coding, and the proposals are
written by the test in the place of an agent.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from babregen import studyplan
from coding_project import RUN_NAME, valid_proposal, write_proposal
from conftest import git
from ui_client import running
from ui_review_helpers import sub_coding
from ui_review_walk import (
    Browser,
    address_of,
    cli,
    export_coding,
    give,
    log,
    press,
    text,
    tree,
    wait_job,
)

pytestmark = pytest.mark.regen

SECOND = "second-run"
RUNS = [f"regen/runs/study/{RUN_NAME}", f"regen/runs/study/{SECOND}"]


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    home = tmp_path / "config-home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


def project(tmp: Path, *, study: bool = False, second: bool = True):
    """A committed project with one or two rejected runs below ``regen/runs/study``."""
    made = sub_coding(tmp)
    if second:
        made.copy_run(SECOND)
    if study:
        studyplan.write_ui(
            made.root, studyplan.UiConfig(("samplepkg.core",), study="study")
        )
    git(made.root, "add", "-A", ".")
    git(made.root, "commit", "-q", "-m", "the runs")
    made.since = git(made.root, "rev-parse", "HEAD")
    return made


def login(server) -> Browser:
    server.app.store.runner.grace = 0.5
    who = Browser(server)
    who.login()
    return who


def ok(job) -> None:
    assert job.exit_class == "ok", job.summary


def proposal(made, name: str, where: Path | None = None) -> Path:
    data = valid_proposal(made)
    data["run"] = name
    if where is None:
        return write_proposal(made, data, name)
    from babregen.review import dump

    path = where / "proposals" / f"{name}.toml"
    path.write_text(dump("proposal", data), encoding="utf-8")
    return path


def start_in_browser(web: Browser, made, runs) -> str:
    started = wait_job(web, web.post("/step/coding-start", {"runs": runs}))
    ok(started)
    made.where = made.root / started.files[0].rsplit("/", 1)[0]
    return address_of(web, "coding")


def own_committed(web: Browser, made, tmp: Path, runs=RUNS) -> str:
    address = start_in_browser(web, made, runs)
    ok(wait_job(web, press(web, address, "page")))
    ok(
        wait_job(
            web, give(web, address, export_coding(made.where, "own", tmp / "own.toml"))
        )
    )
    ok(wait_job(web, press(web, address, "commit")))
    return address


def names(root: Path, rel: str) -> set[str]:
    return {name.split(rel + "/", 1)[1] for name in tree(root, rel)}


# -- sound: several runs on both paths -----------------------------------------------------------


def test_a_coding_of_two_runs_in_the_browser_leaves_the_files_and_the_report_of_the_terminal(
    tmp_path,
):
    """Two rejected runs, a proposal for each: the committed files of the coding directory
    have the same names on both paths, with the same two commit messages, `coding check`
    finds nothing and `coding report` says the same."""
    (tmp_path / "b").mkdir()
    (tmp_path / "t").mkdir()
    b = project(tmp_path / "b")
    with running(b.root) as server:
        web = login(server)
        address = own_committed(web, b, tmp_path / "b")
        for name in (RUN_NAME, SECOND):
            proposal(b, name)
        ok(wait_job(web, press(web, address, "page")))
        final = export_coding(b.where, "final", tmp_path / "b" / "final.toml")
        ok(wait_job(web, give(web, address, final)))
        ok(wait_job(web, press(web, address, "commit")))
        assert "Nothing: the coding is complete" in web.get(address).body
    brel = b.where.relative_to(b.root).as_posix()

    t = project(tmp_path / "t")
    trel = "regen/runs/coding/term"
    where = t.root / trel
    assert cli(t.root, "coding", "start", trel, *RUNS)[0] == 0
    assert cli(t.root, "coding", "page", trel)[0] == 0
    own = export_coding(where, "own", tmp_path / "t" / "own.toml")
    assert cli(t.root, "coding", "intake", trel, str(own))[0] == 0
    for name in (
        "coding.toml",
        "BRIEF.md",
        "BRIEF-CHECK.md",
        "coding-own.html",
        "answers-own.toml",
    ):
        git(t.root, "add", f"{trel}/{name}")
    git(t.root, "commit", "-q", "-m", "coding: own answers")
    for name in (RUN_NAME, SECOND):
        proposal(t, name, where)
    assert cli(t.root, "coding", "check", trel)[0] == 0
    assert cli(t.root, "coding", "page", trel)[0] == 0
    final = export_coding(where, "final", tmp_path / "t" / "final.toml")
    assert cli(t.root, "coding", "intake", trel, str(final))[0] == 0
    assert (
        cli(t.root, "coding", "check", trel)[0] == 0
    )  # the tutorial checks before the commit
    git(t.root, "add", trel)
    git(t.root, "commit", "-q", "-m", "coding: final answers")

    assert names(b.root, brel) == names(t.root, trel)
    assert [m for m, _ in log(b.root, b.since)] == [m for m, _ in log(t.root, t.since)]
    assert [sorted(Path(f).name for f in fs) for _, fs in log(b.root, b.since)] == [
        sorted(Path(f).name for f in fs) for _, fs in log(t.root, t.since)
    ]
    for root, rel in ((b.root, brel), (t.root, trel)):
        assert git(root, "status", "--porcelain", "--", ".") == ""
        assert cli(root, "coding", "check", rel) == (0, "ok\n")
    said = [
        cli(root, "coding", "report", rel)[1].replace(rel, "DIR")
        for root, rel in ((b.root, brel), (t.root, trel))
    ]
    assert said[0] == said[1]


# -- finding R4-5: the check is refused with a reason that is not true ---------------------------


def test_the_check_is_offered_once_the_final_answers_are_taken_in(tmp_path):
    """The terminal tutorial runs `coding check` between the intake of the final answers and
    their commit. At that stage the page of the coding says "The check is not offered yet ...
    the own answers are not committed yet ... commit answers-own.toml first", and the step
    answers 409 with the same words. The own answers are committed: the page reads the field
    `committed` of the status, which is about `answers-final.toml` at this stage."""
    made = project(tmp_path, second=False)
    with running(made.root) as server:
        web = login(server)
        address = own_committed(web, made, tmp_path, RUNS[0])
        proposal(made, RUN_NAME)
        ok(wait_job(web, press(web, address, "page")))
        final = export_coding(made.where, "final", tmp_path / "final.toml")
        ok(wait_job(web, give(web, address, final)))
        rel = made.where.relative_to(made.root).as_posix()
        assert (
            git(made.root, "status", "--porcelain", "--", f"{rel}/answers-own.toml")
            == ""
        )
        assert cli(made.root, "coding", "check", rel)[0] == 0  # the command runs here
        page = text(web.get(address).body)
        assert "commit answers-own.toml first" not in page, page[-330:]
        assert web.post("/step/coding-check", {"dir": rel}).status == 303


def test_a_coding_of_another_version_with_a_proposal_can_be_checked(
    tmp_path, monkeypatch
):
    """The page of a directory of another version says "Only the check is offered here". If a
    proposal is present, the next sentence takes that back with the same untrue reason, for
    good: nothing in the interface changes the state of this directory."""
    from babregen.review import _engine

    made = project(tmp_path, second=False)
    with running(made.root) as server:
        web = login(server)
        address = own_committed(web, made, tmp_path, RUNS[0])
        proposal(made, RUN_NAME)
        rel = made.where.relative_to(made.root).as_posix()
        monkeypatch.setattr(_engine, "__version__", "9.9.9")
        assert cli(made.root, "coding", "check", rel)[0] == 0  # the command checks it
        page = text(web.get(address).body)
        assert "Only the check is offered here." in page
        assert "The check is not offered yet." not in page, page[-330:]


# -- finding R4-6: a coding that is finished after the first stage waits for ever ----------------


def test_a_coding_without_a_proposal_is_shown_as_finished_after_the_first_stage(
    tmp_path,
):
    """No run has a proposal (no agent is configured, or the script of the tutorial removed
    every proposal that did not pass, which the tutorial calls allowed). The engine says that
    such a coding is finished after the first stage; `coding check` says ok and `coding
    report` reports it. The page says "waiting for the agent", shows the sentence of the
    engine as an error, reloads itself every five seconds, and the overview labels it
    "blocked". No page says that the coding is finished and that nothing is left to do.
    """
    made = project(tmp_path)
    with running(made.root) as server:
        web = login(server)
        address = own_committed(web, made, tmp_path)
        rel = made.where.relative_to(made.root).as_posix()
        assert cli(made.root, "coding", "check", rel) == (0, "ok\n")
        assert "own answers only" in cli(made.root, "coding", "report", rel)[1]
        reply = web.get(address).body
        page, over = text(reply), text(web.get("/overview").body)
        assert (
            "finished after the first stage" in page
        )  # the words of the engine are there
        problems = []
        if 'class="error"' in reply.split("<main>")[1]:
            problems.append("the page shows the sentence as an error")
        if 'data-refresh="5"' in reply:
            problems.append("the page reloads itself every 5 seconds")
        if "waiting for the agent" in page:
            problems.append("the page says: waiting for the agent")
        if "blocked: " in over:
            problems.append("the overview labels the coding blocked")
        assert not problems, problems


# -- finding R4-7: own answers that changed after their commit are offered for a second commit ---


def test_own_answers_that_changed_after_their_commit_are_not_offered_for_commit(
    tmp_path,
):
    """The own answers are committed, the final page with the proposal is built and served.
    Then `answers-own.toml` changes on disk. `coding check` calls it a problem ("changed since
    its commit"); the page of the coding calls it the next step and offers the commit.
    """
    made = project(tmp_path, second=False)
    with running(made.root) as server:
        web = login(server)
        address = own_committed(web, made, tmp_path, RUNS[0])
        proposal(made, RUN_NAME)
        ok(wait_job(web, press(web, address, "page")))
        assert (
            web.get(f"{address}coding-final.html").status == 200
        )  # the proposal was shown
        own = made.where / "answers-own.toml"
        own.write_bytes(
            own.read_bytes().replace(b"ambiguous knowledge", b"generator error")
        )
        rel = made.where.relative_to(made.root).as_posix()
        code, said = cli(made.root, "coding", "check", rel)
        assert code == 1 and "changed since its commit" in said
        page = web.get(address).body
        assert f'action="{address}commit"' not in page, text(page)[:420]


def test_rewritten_own_answers_do_not_end_in_a_coding_without_problems(tmp_path):
    """The same walk to its end: the archive holds own answers that were written after the
    proposal was seen, and the check says nothing. The part of the engine: `coding check`
    asks which commit added the own answers, not whether a later one changed them."""
    made = project(tmp_path, second=False)
    with running(made.root) as server:
        web = login(server)
        address = own_committed(web, made, tmp_path, RUNS[0])
        proposal(made, RUN_NAME)
        ok(wait_job(web, press(web, address, "page")))
        own = made.where / "answers-own.toml"
        own.write_bytes(
            own.read_bytes().replace(b"ambiguous knowledge", b"generator error")
        )
        refused = web.post(f"{address}commit", {})
        assert refused.status == 409 and "answers-own.toml changed" in text(
            refused.body
        )
        rel = made.where.relative_to(made.root).as_posix()
        # a terminal can still commit the file a second time: the check must say so
        git(made.root, "commit", "-q", "-m", "coding: again", f"{rel}/answers-own.toml")
        (made.where / "coding-final.html").unlink()  # the stale page
        ok(wait_job(web, press(web, address, "page")))
        final = export_coding(made.where, "final", tmp_path / "final.toml")
        ok(wait_job(web, give(web, address, final)))
        ok(wait_job(web, press(web, address, "commit")))
        checked = wait_job(web, web.post("/step/coding-check", {"dir": rel}))
    touched = git(made.root, "log", "--format=%s", "--", f"{rel}/answers-own.toml")
    assert len(touched.splitlines()) == 2
    code, said = cli(made.root, "coding", "check", rel)
    assert code == 1 and "2 commits changed it" in said
    assert checked.summary != "0 problems", (
        "two commits changed answers-own.toml, the second after the final page was served, "
        "and the check of the finished coding reports: " + checked.summary
    )


# -- finding R4-1 for the coding: the start files are in one commit list only --------------------


def test_the_start_files_of_a_coding_are_committed_when_the_own_answers_were_committed_in_a_terminal(
    tmp_path,
):
    """`coding intake` leaves the commit to the person. Whoever commits `answers-own.toml`
    alone in a terminal and goes on in the browser gets a coding that the page calls complete
    while `coding.toml`, the briefs and the first page were never committed."""
    made = project(tmp_path, second=False)
    with running(made.root) as server:
        web = login(server)
        address = start_in_browser(web, made, RUNS[0])
        ok(wait_job(web, press(web, address, "page")))
        own = export_coding(made.where, "own", tmp_path / "own.toml")
        ok(wait_job(web, give(web, address, own)))
        rel = made.where.relative_to(made.root).as_posix()
        git(made.root, "add", f"{rel}/answers-own.toml")
        git(made.root, "commit", "-q", "-m", "coding: own answers")
        proposal(made, RUN_NAME)
        ok(wait_job(web, press(web, address, "page")))
        final = export_coding(made.where, "final", tmp_path / "final.toml")
        ok(wait_job(web, give(web, address, final)))
        ok(wait_job(web, press(web, address, "commit")))
        assert "Nothing: the coding is complete" in web.get(address).body
    left = git(made.root, "status", "--porcelain", "--untracked-files=all", "--", rel)
    assert left == "", f"the page says complete, and these are not committed:\n{left}"
