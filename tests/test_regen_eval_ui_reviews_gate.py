# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: the gate.

A test whose name starts with ``test_finding_`` states what would be right and FAILS today;
the others hold. Everything is a FIXTURE in a temporary project: the answers are dummy
answers written from the data of the page, never a human rating, and the operator steps (the
two agents, assign, seal) are done by the test between the requests.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from babregen.review.vocab import drawn_count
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
    tree,
    wait_job,
)

pytestmark = pytest.mark.regen

TERMINAL = "regen/runs/gate/term"


def stages_of(survivors: int) -> tuple[str, ...]:
    return (
        ("blind", "second", "third") if drawn_count(survivors) else ("blind", "second")
    )


def site(flow):
    return running(flow.root)


def login(server) -> Browser:
    server.app.store.runner.grace = 0.5
    who = Browser(server)
    who.login()
    return who


def ok(job) -> None:
    assert job.exit_class == "ok", job.summary


def rate_in_the_browser(web: Browser, flow: ManyFlow, address: str) -> None:
    """Every stage from the built page to the commit of its rating, by the buttons."""
    for stage in stages_of(flow.survivors):
        ok(wait_job(web, press(web, address, "page")))
        ok(wait_job(web, give(web, address, flow.export(stage))))
        ok(wait_job(web, press(web, address, "commit")))


def terminal_gate(tmp: Path, survivors: int) -> tuple[ManyFlow, str]:
    """A whole gate by the commands and the commits of the terminal tutorial."""
    flow = ManyFlow(tmp, survivors=survivors)
    report = flow.mutation_report()
    flow.since = git(flow.root, "rev-parse", "HEAD")
    flow.dir = flow.root / TERMINAL
    assert cli(flow.root, "gate", "start", TERMINAL, report)[0] == 0
    flow.operator()
    git(flow.root, "add", f"{TERMINAL}/seal.toml")
    git(flow.root, "commit", "-q", "-m", "gate: seal")
    stages = stages_of(survivors)
    for stage in stages:
        assert cli(flow.root, "gate", "page", TERMINAL)[0] == 0
        assert (
            cli(flow.root, "gate", "intake", TERMINAL, str(flow.export(stage)))[0] == 0
        )
        if stage != stages[-1]:
            git(flow.root, "add", f"{TERMINAL}/rating-{stage}.toml")
            git(flow.root, "add", f"{TERMINAL}/gate-{stage}.html")
            git(flow.root, "commit", "-q", "-m", f"gate: {stage} rating")
    git(flow.root, "add", TERMINAL)
    git(flow.root, "commit", "-q", "-m", "gate: third rating and verdicts")
    return flow, TERMINAL


def browser_gate(tmp: Path, survivors: int) -> tuple[ManyFlow, str]:
    """A whole gate by the requests of the interface; the operator works in a terminal."""
    flow = ManyFlow(tmp, survivors=survivors)
    report = flow.mutation_report()
    flow.since = git(flow.root, "rev-parse", "HEAD")
    with site(flow) as server:
        web = login(server)
        started = wait_job(web, web.post("/step/gate-start", {"reports": report}))
        ok(started)
        flow.dir = flow.root / started.files[0].rsplit("/", 1)[0]
        address = address_of(web, "gate")
        flow.operator()
        ok(wait_job(web, press(web, address, "commit")))
        rate_in_the_browser(web, flow, address)
        assert "Nothing: the gate is complete" in web.get(address).body
    return flow, flow.dir.relative_to(flow.root).as_posix()


def names(flow: ManyFlow, rel: str) -> set[str]:
    return {name.split(rel + "/", 1)[1] for name in tree(flow.root, rel)}


def report_shape(flow: ManyFlow, rel: str) -> str:
    """The report of a gate without what the draw decides: the place, the shown verdicts."""
    code, out = cli(flow.root, "gate", "report", rel)
    assert code == 0, out
    out = out.replace(rel, "DIR")
    return "\n".join(
        " ".join(line.split())  # the width of a column follows the drawn words
        for line in out.splitlines()
        if not re.match(r"samplepkg\.core\.calc M\d+ ", line) and "  for: " not in line
    )


# -- sound: the two paths leave the same gate ---------------------------------------------------


@pytest.mark.parametrize("survivors", [1, 2, 11])
def test_a_gate_in_the_browser_leaves_the_files_and_the_report_of_the_terminal(
    tmp_path, survivors
):
    """One, two and eleven survivors (the drawn rule gives 0, 1 and 1): the committed files of
    the gate directory have the same names on both paths, the tree is clean, `gate check`
    finds nothing and `gate report` says the same. The history differs, and the test names
    how: the browser commits the start files with the seal and `.gitignore` comes and goes.
    """
    (tmp_path / "b").mkdir()
    (tmp_path / "t").mkdir()
    b, brel = browser_gate(tmp_path / "b", survivors)
    t, trel = terminal_gate(tmp_path / "t", survivors)
    assert names(b, brel) == names(t, trel)
    for flow, rel in ((b, brel), (t, trel)):
        assert git(flow.outer, "status", "--porcelain") == ""
        assert cli(flow.root, "gate", "check", rel) == (
            0,
            "ok (stage reached: complete)\n",
        )
    assert report_shape(b, brel) == report_shape(t, trel)
    # the named differences of the history
    browser = [message for message, _ in log(b.root, b.since)]
    terminal = [message for message, _ in log(t.root, t.since)]
    rated = len(stages_of(survivors)) - 1
    assert browser == [
        "gate(core.calc): seal",
        *["gate(core.calc): rating"] * rated,
        "gate(core.calc): complete",
    ]
    assert len(terminal) == len(browser)
    first = dict(log(b.root, b.since))["gate(core.calc): seal"]
    assert sorted(Path(f.split("\t")[1]).name for f in first) == sorted(
        [".gitignore", "BRIEF-first.md", "BRIEF-second.md", "gate.toml", "seal.toml"]
    )
    assert [f for f in log(t.root, t.since)[0][1]] == [f"A\tdemo/{trel}/seal.toml"]


# -- finding R4-1: the start files are in one commit list only ------------------------------------


def test_the_start_files_are_committed_when_the_seal_was_committed_in_a_terminal(
    tmp_path,
):
    """`gate seal` prints "next: commit <dir>/seal.toml ..., then run `babregen gate page`",
    and the terminal tutorial commits `seal.toml` alone. Whoever does that and goes on in the
    browser gets a gate that the page calls complete while `gate.toml` and the two briefs
    were never committed: the list of the seal commit is the only one that names them. A
    clone of the archive cannot check the gate."""
    flow = ManyFlow(tmp_path, survivors=3)
    report = flow.mutation_report()
    rel = "regen/runs/gate/g"
    flow.dir = flow.root / rel
    assert cli(flow.root, "gate", "start", rel, report)[0] == 0
    flow.operator()
    git(flow.root, "add", f"{rel}/seal.toml")  # what `gate seal` says to do next
    git(flow.root, "commit", "-q", "-m", "gate: seal")
    with site(flow) as server:
        web = login(server)
        address = address_of(web, "gate")
        rate_in_the_browser(web, flow, address)
        page = text(web.get(address).body)
        assert "stage complete" in page and "Nothing: the gate is complete" in page
    left = git(flow.outer, "status", "--porcelain", "--untracked-files=all")
    assert left == "", f"the page says complete, and these are not committed:\n{left}"
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(flow.outer), str(clone))
    assert cli(clone / "demo", "gate", "check", rel)[0] == 0


# -- finding R4-2: a committed rating that changed is offered for a second commit -----------------


def second_page_seen(tmp_path) -> tuple[ManyFlow, str]:
    flow = ManyFlow(tmp_path, survivors=3)
    report = flow.mutation_report()
    rel = "regen/runs/gate/g"
    flow.dir = flow.root / rel
    assert cli(flow.root, "gate", "start", rel, report)[0] == 0
    flow.operator()
    return flow, rel


def test_a_blind_rating_that_changed_after_its_commit_is_not_offered_for_commit(
    tmp_path,
):
    """The blind rating is committed, the second page with the proposals is built and served.
    Then `rating-blind.toml` changes on disk. `gate check` calls that a problem ("changed
    since its commit"). The page of the gate calls it the next step, "commit the rating", and
    its button commits the changed blind rating in a second commit."""
    flow, rel = second_page_seen(tmp_path)
    with site(flow) as server:
        web = login(server)
        address = address_of(web, "gate")
        ok(wait_job(web, press(web, address, "commit")))
        ok(wait_job(web, press(web, address, "page")))
        ok(wait_job(web, give(web, address, flow.export("blind"))))
        ok(wait_job(web, press(web, address, "commit")))
        ok(wait_job(web, press(web, address, "page")))
        seen = web.get(f"{address}gate-second.html")
        assert seen.status == 200 and "MARK-" in seen.body  # the proposals were shown
        rating = flow.dir / "rating-blind.toml"
        committed = rating.read_bytes()
        rating.write_bytes(committed.replace(b'verdict = "output"', b'verdict = "gap"'))
        code, said = cli(flow.root, "gate", "check", rel)
        assert code == 1 and "rating-blind.toml: changed since its commit" in said
        page = web.get(address).body
        offered = f'action="{address}commit"' in page
        assert not offered, (
            "the page offers to commit a blind rating that changed after its commit: "
            + text(page)[:420]
        )


def test_a_rewritten_blind_rating_does_not_end_in_a_gate_without_problems(tmp_path):
    """The same walk to its end, by the buttons and one deleted page file: the archive holds
    blind ratings that were written after the proposals were seen, and both checks say 0
    problems. The part of the engine: `gate check` asks which commit added a rating, not
    whether a later commit changed it."""
    flow, rel = second_page_seen(tmp_path)
    with site(flow) as server:
        web = login(server)
        address = address_of(web, "gate")
        ok(wait_job(web, press(web, address, "commit")))
        ok(wait_job(web, press(web, address, "page")))
        ok(wait_job(web, give(web, address, flow.export("blind"))))
        ok(wait_job(web, press(web, address, "commit")))
        ok(wait_job(web, press(web, address, "page")))
        rating = flow.dir / "rating-blind.toml"
        rating.write_bytes(
            rating.read_bytes().replace(b'verdict = "output"', b'verdict = "gap"')
        )
        refused = web.post(f"{address}commit", {})
        assert refused.status == 409 and "rating-blind.toml changed" in text(
            refused.body
        )
        # a terminal can still commit the file a second time: the check must say so
        git(
            flow.root,
            "commit",
            "-q",
            "-m",
            "gate: a rating again",
            f"{rel}/rating-blind.toml",
        )
        (flow.dir / "gate-second.html").unlink()  # the stale page; see the next test
        for stage in ("second", "third"):
            ok(wait_job(web, press(web, address, "page")))
            ok(wait_job(web, give(web, address, flow.export(stage))))
            ok(wait_job(web, press(web, address, "commit")))
        checked = wait_job(web, web.post("/step/gate-check", {"dir": rel}))
    touched = git(
        flow.root, "log", "--format=%s", "--", f"{rel}/rating-blind.toml"
    ).splitlines()
    assert len(touched) == 2  # two commits hold the blind rating
    assert checked.summary != "reached complete: 0 problems", (
        "two commits changed rating-blind.toml, the second after the second page was "
        "served, and the check of the finished gate reports: " + checked.summary
    )
    code, said = cli(flow.root, "gate", "check", rel)
    assert code == 1 and "rating-blind.toml: 2 commits changed it" in said


# -- finding R4-3: a page file that is not the rebuild is a dead end ------------------------------


def test_a_page_that_is_not_served_names_a_way_out(tmp_path):
    """The page file of the next stage exists and is not the page that the records give (its
    inputs changed, or the file was saved by an editor). The page of the gate says "rate the
    page", its link answers 409 "not served", and the button that builds the page is refused
    because a page exists. The refusal names the file and the way out: delete it and build
    the page again."""
    flow, _rel = second_page_seen(tmp_path)
    with site(flow) as server:
        web = login(server)
        address = address_of(web, "gate")
        ok(wait_job(web, press(web, address, "commit")))
        ok(wait_job(web, press(web, address, "page")))
        built = flow.dir / "gate-blind.html"
        built.write_text(built.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        page = web.get(address).body
        # the page of the gate still sends there
        assert f'href="{address}gate-blind.html"' in page
        served = web.get(f"{address}gate-blind.html")
        assert served.status == 409 and "it is not served" in served.body
        again = web.post(f"{address}page", {})
        assert again.status == 409  # and it cannot be built again
        told = text(page) + " " + text(served.body) + " " + text(again.body)
        assert "gate-blind.html" in told and re.search(
            r"delete|remove|rm ", told
        ), "no answer names the file to delete: " + text(served.body)


# -- finding R4-4: after a commit of a review directory the job page does not lead back ----------


def test_the_job_of_a_review_commit_links_back_to_its_directory(tmp_path):
    """The gate has four commits and the coding two. The job page of an intake links "Back to
    the directory"; the job page of a commit (and of a push) links to the overview only, so
    the next step, which is a button of the page of the directory, is two pages away."""
    flow, _rel = second_page_seen(tmp_path)
    with site(flow) as server:
        web = login(server)
        address = address_of(web, "gate")
        done = wait_job(web, press(web, address, "commit"))
        ok(done)
        page = web.get(f"/jobs/{done.id}").body
        assert f'href="{address}"' in page, text(page)[-260:]


# -- sound: the owner's walk of 2026-12-05 ----------------------------------------------------------


def test_a_gate_started_and_committed_in_the_browser_goes_on_after_its_seal(
    tmp_path,
):
    """The gate is started by the step of the interface, the start is committed by the button
    of its job ("gate(...): start"), the seal is made by the commands that the step "Prepare
    the gate" runs (here the test runs them). The commit of the seal
    then lists one file, the gate ends complete with a clean tree, and the check finds
    nothing. What the page says while it waits is pinned here too (known finding 1)."""
    from ui_review_helpers import hidden

    flow = ManyFlow(tmp_path, survivors=3)
    report = flow.mutation_report()
    with site(flow) as server:
        web = login(server)
        started = wait_job(web, web.post("/step/gate-start", {"reports": report}))
        ok(started)
        flow.dir = flow.root / started.files[0].rsplit("/", 1)[0]
        rel = flow.dir.relative_to(flow.root).as_posix()
        job = web.get(f"/jobs/{started.id}").body
        action = f"/commit/{started.id}"
        ok(wait_job(web, web.post(action, hidden(job, action))))
        assert git(flow.root, "log", "-1", "--format=%s").endswith("): start")
        address = address_of(web, "gate")
        waiting = web.get(address).body
        said = text(waiting)
        assert (
            "person acts" in said
            and "the first proposal is missing: prepare the gate" in said
        )
        assert "operator" not in said and "BRIEF-first.md" not in said
        assert "<form" not in waiting.split("<main>")[1].split("</main>")[0]
        checked = wait_job(web, web.post("/step/gate-check", {"dir": rel}))
        assert checked.summary == "reached started: 0 problems"
        flow.operator()
        page = web.get(address).body
        table = page.split("<table", 1)[1].split("</table>", 1)[0]
        assert (
            table.count("<tr>") - 1 == 1 and "seal.toml" in table
        )  # one file, not five
        ok(wait_job(web, press(web, address, "commit", page)))
        rate_in_the_browser(web, flow, address)
    assert git(flow.outer, "status", "--porcelain") == ""
    assert cli(flow.root, "gate", "check", rel)[0] == 0
