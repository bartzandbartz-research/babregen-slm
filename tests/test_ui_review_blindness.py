# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: blindness.

Both tests hold today. They try, at every stage of a gate and of a coding, every address of
the interface that reads a file, shows a hash, a log or the text of an exception, with files
below ``sealed/`` and ``proposals/`` that carry markers, and search every answer and every
file that the interface wrote for the markers. Everything is a FIXTURE.
"""

# ruff: noqa: PLC0414 - the fixtures of the whole study are imported to be found
from __future__ import annotations

import re
import time
from pathlib import Path

import fake_pi
import pytest
from babregen.review import dump
from coding_project import RUN_NAME, valid_proposal, write_proposal
from conftest import git
from test_ui_whole_study import coding_part as coding_part
from test_ui_whole_study import frozen as frozen
from test_ui_whole_study import home as home
from test_ui_whole_study import machine_part as machine_part
from test_ui_whole_study import walks as walks
from test_ui_whole_study import with_upstream
from ui_client import running
from ui_review_helpers import sub_coding
from ui_review_walk import (
    Browser,
    ManyFlow,
    address_of,
    export_coding,
    give,
    press,
    wait_job,
)

from babregen_slm import pi as pi_module

pytestmark = pytest.mark.regen

SEALED = ("FIRSTMARK", "SECONDMARK")
LOGMARK = "LOGMARK"
"""The marker of ``sealed/propose-first.log``, which ``babregen gate prepare`` keeps. No page
and no file of the interface holds it, at any stage, not even after the last rating."""


def login(server) -> Browser:
    server.app.store.runner.grace = 0.5
    who = Browser(server)
    who.login()
    return who


def ok(job) -> None:
    assert job.exit_class == "ok", job.summary


def written(server) -> str:
    """Every byte that the interface wrote below its state directory, as text."""
    out = []
    for path in sorted(Path(server.app.project.state_dir).rglob("*")):
        if path.is_file():
            out.append(path.read_bytes().decode("utf-8", "replace"))
    return "\n".join(out)


def sweep(web: Browser, address: str, kind: str, rel: str) -> None:
    """Every address that could show something of a review directory, in and out of turn."""
    pages = (
        ("gate-blind", "gate-second", "gate-third")
        if kind == "gate"
        else ("coding-own", "coding-final")
    )
    for route in (address, "/", "/jobs", f"/step/{kind}-check?dir={rel}"):
        web.get(route)
    for name in pages:
        web.get(f"{address}{name}.html")
    serves_nothing_else(web, address)
    for job in web.server.app.store.all():
        web.get(f"/jobs/{job.id}")
    reply = web.post(f"/step/{kind}-check", {"dir": rel})
    if reply.status == 303:
        web.get(f"/jobs/{wait_job(web, reply).id}")
    offered = web.get(address).body
    for action in ("page", "commit", "push", "branch"):
        if action == "page" and f'action="{address}page"' in offered:
            continue  # in turn it would build the page: the test presses it itself
        reply = web.post(f"{address}{action}", {"digest": "0" * 64, "head": "0" * 40})
        if reply.status == 303:
            web.get(f"/jobs/{wait_job(web, reply).id}")
    for role in ("coding-propose", "coding-check", "gate-propose"):
        reply = web.post(f"{address}agent", {"role": role})
        if kind == "gate" or role == "gate-propose":
            assert reply.status in (400, 404, 409), (role, reply.status)


TRICKS = (
    "sealed/key.toml",
    "sealed/shown.toml",
    "sealed/first.toml",
    "sealed/second.toml",
    "sealed/assignment.toml",
    "sealed/propose-first.log",
    "proposals/STRAYMARK.txt",
    "proposals/second-run.toml",
    "proposals/second-run.check.toml",
    "gate-blind.html/../sealed/key.toml",
    "coding-own.html/../proposals/second-run.toml",
    "..%2fsealed%2fkey.toml",
    "%2e%2e/sealed/key.toml",
    "%2e%2e%2fproposals%2fsecond-run.toml",
    "gate-blind.html%2f..%2fsealed%2fkey.toml",
    "gate-blind.html%00",
    "%2fetc%2fpasswd",
    "/etc/passwd",
    "seal.toml",
    "rating-blind.toml",
    "verdicts.toml",
    "answers-own.toml",
    "BRIEF.md",
    "..",
)
"""Names that the route of a review page must not serve at any stage: files below the sealed
and the proposal folder, every other file of the directory, and encoded paths that lead to
them."""


def serves_nothing_else(web: Browser, address: str) -> None:
    """The routes of the served pages answer none of `TRICKS` and take no post for them, and
    a post to a page name without the right page hash is refused."""
    form = {"answers": "x", "page_sha256": "0" * 64}
    for tail in TRICKS:
        for reply in (
            web.get(address + tail),
            web.post(address + tail, form, token=False),
            web.post(address + tail, form),
        ):
            assert reply.status in (400, 403, 404, 405), (tail, reply.status)
    for name in (
        "gate-blind",
        "gate-second",
        "gate-third",
        "coding-own",
        "coding-final",
    ):
        reply = web.post(f"{address}{name}.html", form, token=False)
        assert reply.status in (404, 409), (name, reply.status)


def holders(web: Browser, *markers: str) -> set[str]:
    return {what for marker in markers for what in web.everywhere(marker)}


def test_no_answer_of_the_interface_holds_a_sealed_text_before_its_stage(tmp_path):
    """A gate with eleven survivors, one drawn. Until the last rating is taken in, a marker of
    ``sealed/`` is in no answer but the review page of the stage that may show it: the blind
    page shows none, the second page the shown proposals and not the honest text of the drawn
    mutant, the third page that text. A sealed file that changed after the seal, a rating
    that names another proposal and a rating of a later stage are refused without a word of
    the sealed files. No file that the interface wrote holds a marker."""
    flow = ManyFlow(tmp_path, survivors=11)
    report = flow.mutation_report()
    with running(flow.root) as server:
        web = login(server)
        started = wait_job(web, web.post("/step/gate-start", {"reports": report}))
        ok(started)
        flow.dir = flow.root / started.files[0].rsplit("/", 1)[0]
        rel = flow.dir.relative_to(flow.root).as_posix()
        address = address_of(web, "gate")
        flow.write_first()
        (flow.dir / "sealed" / "propose-first.log").write_text(
            f"{LOGMARK} equivalent: the reason of the proposer\n", encoding="utf-8"
        )
        sweep(web, address, "gate", rel)
        assert holders(web, LOGMARK) == set()
        from babregen.review import gate

        gate.assign(flow.spec, flow.dir)
        sweep(web, address, "gate", rel)
        flow.write_second()
        sweep(web, address, "gate", rel)
        gate.seal(flow.spec, flow.dir)
        sweep(
            web, address, "gate", rel
        )  # the commit of the sweep is refused: a wrong digest
        ok(wait_job(web, press(web, address, "commit")))
        # a sealed file that changed since the seal: the page is refused in a few words
        shown = flow.sealed("shown")
        kept = shown.read_bytes()
        shown.write_bytes(kept + b"# CHANGEDMARK\n")
        refused = wait_job(web, press(web, address, "page"))
        assert (
            refused.exit_class == "failed"
            and "changed since the seal" in refused.summary
        )
        web.get(f"/jobs/{refused.id}")
        shown.write_bytes(kept)
        sweep(web, address, "gate", rel)
        assert holders(web, *SEALED, "CHANGEDMARK") == set()

        ok(wait_job(web, press(web, address, "page")))
        sweep(web, address, "gate", rel)
        blind = flow.export("blind")
        # a rating of the blind page that claims proposals, and one of a later stage
        for wrong in (
            blind.read_bytes().replace(b'stage = "blind"', b'stage = "second"'),
            blind.read_bytes().replace(
                b"shown_at", b'proposal_shown = "' + b"0" * 64 + b'"\nshown_at', 1
            ),
        ):
            reply = give(web, address, wrong)
            if reply.status == 303:
                web.get(f"/jobs/{wait_job(web, reply).id}")
        assert not (flow.dir / "rating-blind.toml").exists()
        ok(wait_job(web, give(web, address, blind)))
        sweep(web, address, "gate", rel)
        assert (
            holders(web, *SEALED) == set()
        )  # the blind stage is over, nothing was shown
        ok(wait_job(web, press(web, address, "commit")))
        sweep(web, address, "gate", rel)
        assert (
            holders(web, *SEALED) == set()
        )  # committed, the second page not built yet
        assert holders(web, LOGMARK) == set()

        drawn = flow.drawn()  # the test may look: it is the operator here
        assert len(drawn) == 1
        honest = f"FIRSTMARK-{drawn[0]}"
        ok(wait_job(web, press(web, address, "page")))
        sweep(web, address, "gate", rel)
        assert holders(web, *SEALED) == {f"GET {address}gate-second.html"}
        assert (
            holders(web, honest) == set()
        )  # the honest text of the drawn mutant waits
        ok(wait_job(web, give(web, address, flow.export("second"))))
        sweep(web, address, "gate", rel)
        ok(wait_job(web, press(web, address, "commit")))
        sweep(web, address, "gate", rel)
        assert holders(web, honest) == set()
        ok(wait_job(web, press(web, address, "page")))
        sweep(web, address, "gate", rel)
        assert holders(web, honest) == {f"GET {address}gate-third.html"}
        assert holders(web, *SEALED) == {
            f"GET {address}gate-second.html",
            f"GET {address}gate-third.html",
        }
        for marker in (*SEALED, "CHANGEDMARK", LOGMARK):
            assert marker not in written(server)
        assert holders(web, LOGMARK) == set()  # also after the last rating
        # the page of the gate never says which mutant was drawn
        for what, body in web.seen:
            if what == f"GET {address}":
                assert not re.search(rf"\b{drawn[0]}\b", body)


def test_no_answer_of_the_interface_holds_a_word_of_a_proposal_before_the_own_answers_are_committed(
    tmp_path, monkeypatch
):
    """A coding of two runs whose proposals are there from the start: one that passes, with a
    marker in its text, one that fails its format in a way that the loader quotes, a check
    file and a stray file. Until `answers-own.toml` is committed, no marker is in any answer
    or in any file that the interface wrote; an answers file of the final stage and a planted
    final page are refused without a word of them."""
    home = tmp_path / "config-home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    made = sub_coding(tmp_path)
    made.copy_run("second-run")
    git(made.root, "add", "-A", ".")
    git(made.root, "commit", "-q", "-m", "the runs")
    markers = ("PROPMARK", "VOCABMARK", "CHECKMARK", "STRAYMARK")
    with running(made.root) as server:
        web = login(server)
        runs = [f"regen/runs/study/{RUN_NAME}", "regen/runs/study/second-run"]
        started = wait_job(web, web.post("/step/coding-start", {"runs": runs}))
        ok(started)
        made.where = made.root / started.files[0].rsplit("/", 1)[0]
        rel = made.where.relative_to(made.root).as_posix()
        address = address_of(web, "coding")
        good = valid_proposal(made)
        good["dominant_cause"] = "PROPMARK the records demand a TypeError."
        write_proposal(made, good)
        bad = dump("proposal", valid_proposal(made) | {"run": "second-run"})
        assert 'category = "generator error"' in bad
        (made.where / "proposals" / "second-run.toml").write_text(
            bad.replace('category = "generator error"', 'category = "VOCABMARK"', 1),
            encoding="utf-8",
        )
        (made.where / "proposals" / f"{RUN_NAME}.check.toml").write_text(
            'format = 1\ncomment = "CHECKMARK"\n', encoding="utf-8"
        )
        (made.where / "proposals" / "STRAYMARK.txt").write_text("STRAYMARK\n")

        def clean(stage: str) -> None:
            sweep(web, address, "coding", rel)
            found = holders(web, *markers)
            assert found == set(), (stage, found)
            text = written(server)
            assert not [m for m in markers if m in text], stage

        clean("started")
        ok(wait_job(web, press(web, address, "page")))
        clean("own-page")
        # a planted final page, and an answers file of the final stage
        (made.where / "coding-final.html").write_text(
            "<p>PROPMARK</p>", encoding="utf-8"
        )
        assert web.get(f"{address}coding-final.html").status in (404, 409)
        (made.where / "coding-final.html").unlink()
        own = export_coding(made.where, "own", tmp_path / "own.toml")
        final = own.read_bytes().replace(b'stage = "own"', b'stage = "final"')
        reply = give(web, address, final)
        if reply.status == 303:
            web.get(f"/jobs/{wait_job(web, reply).id}")
        assert not (made.where / "answers-final.toml").exists()
        clean("own-page, after the wrong uploads")
        ok(wait_job(web, give(web, address, own)))
        clean("own-taken")
        assert "The check is not offered yet." in web.get(address).body


def test_the_chain_of_the_gate_shows_no_proposal_no_verdict_no_reason_and_no_log_before_the_page(
    machine_part, tmp_path
):
    """The press of the part Gate prepares the gate, commits and pushes the seal and builds the
    blind page, and stops BEFORE the rating. No answer of the interface, to the press or to
    any page and job that the person opens after it, holds the mark of the log of the
    proposer or a reason of a proposal, and no file that the interface wrote below its state
    directory does either. The blind page itself is not served by the chain."""
    import tempfile

    from study_walk import Walk, fixed_draws_in_children, interface, press_part

    root = machine_part
    with_upstream(root, tmp_path)
    marks = ("PROPOSERLOGMARK", "R5FIRST", "R5SECOND")
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as tmp:
        fixed_draws_in_children(Path(tmp), patch)
        with interface(root) as web:
            press_part(web, Walk(root), "Gate")
            assert "Rate the survivors (stage 1" in web.get("/study").body
            assert not [w for w, _ in web.seen if "gate-blind.html" in w]
            for job in web.server.app.store.all():
                web.get(f"/jobs/{job.id}")
            web.get("/jobs")
            web.get("/")
            for mark in marks:
                assert web.everywhere(mark) == [], mark
            logs = "".join(
                path.read_bytes().decode("utf-8", "replace")
                for path in Path(web.server.app.project.state_dir).rglob("*")
                if path.is_file()
            )
    assert not [m for m in marks if m in logs]


def test_the_chain_of_the_coding_shows_no_proposal_and_no_log_before_the_final_page(
    coding_part, tmp_path
):
    """The two presses of the part Coding. The proposer of the walk prints a marker on its
    standard output and on its standard error and writes proposals and checks whose text
    carries another. No answer of the interface, to a press or to any page, job or list that
    the person opens, holds a marker of the log, and the marker of a proposal is in no answer
    but the final page that babregen builds. Before the own answers are committed, no proposal
    exists at all. On disk the log of an agent is in the two files of its job, which no page
    shows, and nowhere else."""
    from study_walk import Walk, coding_download, interface, press_part, submit

    root = coding_part
    logs, proposal = ("R5AGENTLOG", "R5AGENTERR"), "R5PROPOSAL"
    with interface(root) as web:
        walk, downloads = Walk(root), tmp_path / "downloads"
        press_part(web, walk, "Coding")  # the start and the page of the own answers
        address = address_of(web, "coding")
        proposals = root / "regen/runs/study/coding/proposals"
        assert not list(
            proposals.glob("*")
        )  # nothing is proposed before the own answers

        def open_everything() -> None:
            for route in ("/", "/study", "/jobs", address):
                web.get(route)
            for job in web.server.app.store.all():
                web.get(f"/jobs/{job.id}")

        open_everything()
        for mark in (*logs, proposal):
            assert web.everywhere(mark) == [], mark
        served_at = f"{address}coding-own.html"
        served = web.get(served_at)
        own = coding_download(root, "own", served.body, downloads)
        ok(wait_job(web, submit(web, served_at, served.body, own)))
        press_part(web, walk, "Coding")  # the agents, the check, the final page
        assert list(proposals.glob("*.toml"))  # the agents wrote there, and only there
        open_everything()
        for mark in logs:
            assert web.everywhere(mark) == [], mark
        assert web.everywhere(proposal) == []  # the final page is not opened yet
        final = web.get(f"{address}coding-final.html")
        assert proposal in final.body  # babregen puts the proposal on its page
        assert web.everywhere(proposal) == [f"GET {address}coding-final.html"]
        # the text of the job that the chain ran: counts and no content
        for job in web.server.app.store.all():
            if job.kind == "agent":
                shown = web.get(f"/jobs/{job.id}").body
                assert "is not shown here" in shown
        state = Path(web.server.app.project.state_dir)
        for path in sorted(state.rglob("*")):
            if path.is_file():
                text = path.read_bytes().decode("utf-8", "replace")
                found = [m for m in (*logs, proposal) if m in text]
                assert not found or path.name in ("stdout.log", "stderr.log"), (
                    path,
                    found,
                )


@pytest.mark.skipif(
    pi_module.sandbox() == "none",
    reason="no OS sandbox on this system: pi is not offered",
)
def test_while_a_gate_is_blinded_pi_is_not_offered_is_refused_and_a_running_pi_is_stopped(
    tmp_path, monkeypatch
):
    """A fake pi runs before the gate exists. The press that starts the gate stops it first,
    and the page says why. Once the gate is blinded the section of the coach is not offered,
    a request to propose is refused and no pi is started, and a worktree made at that moment
    holds nothing below ``sealed/`` or ``proposals/``. The real pi is never started."""
    from babregen_slm import pi, proposal
    from babregen_slm.ui import coach_pages, pi_pages

    exe = fake_pi.install(tmp_path / "bin", mode="hang", log=True)
    monkeypatch.setattr(pi, "find", lambda: str(exe))
    monkeypatch.setattr(pi, "GRACE_SECONDS", 0.3)
    monkeypatch.setattr(
        coach_pages,
        "local_model",
        lambda p: ("fake-model", "http://127.0.0.1:1234", None),
    )
    flow = ManyFlow(tmp_path, survivors=11)
    report = flow.mutation_report()
    with running(flow.root) as server:
        web = login(server)
        log = server.app.project.state_dir / "pi" / "stderr.log"
        assert 'action="/coach/propose"' in web.get("/coach").body
        asked = web.post("/coach/propose", {"request": "add a file"})
        assert asked.status == 303
        job_id = asked.headers["location"].rsplit("/", 1)[1]
        desk = pi_pages.desk_of(server.app)
        end = time.monotonic() + 15
        while time.monotonic() < end and not (
            desk.session and desk.session.process.poll() is None
        ):
            time.sleep(0.02)
        session = desk.session
        assert session is not None and session.process.poll() is None
        # the fake writes to its standard error at its start: wait for that line, so that
        # the stop below does not come before it
        end = time.monotonic() + 15
        while time.monotonic() < end and not (log.is_file() and log.read_text()):
            time.sleep(0.02)
        # the press of the gate stops pi first
        started = wait_job(web, web.post("/step/gate-start", {"reports": report}))
        ok(started)
        assert session.process.poll() is not None
        end = time.monotonic() + 15
        while server.app.store.get(job_id).running and time.monotonic() < end:
            time.sleep(0.05)
        stopped = server.app.store.get(job_id)
        assert stopped.exit_class == "interrupted" and "A step began" in stopped.summary
        flow.dir = flow.root / started.files[0].rsplit("/", 1)[0]
        flow.write_first()
        # blinded: not offered, refused, nothing started
        lines = log.read_text().splitlines()
        assert lines  # the fake wrote to its standard error
        page = web.get("/coach").body
        assert "Let the coach propose changes" in page
        assert (
            'action="/coach/propose"' not in page and "Ask for a proposal" not in page
        )
        assert "blinded" in page
        refused = web.post("/coach/propose", {"request": "read sealed/"})
        assert refused.status == 409 and "blinded" in refused.body
        assert web.post("/coach/apply", {"digest": "0" * 64}).status == 409
        assert log.read_text().splitlines() == lines  # no pi was started again
        assert not [
            j for j in server.app.store.all() if j.kind == "pi" and j.id != job_id
        ]
        # a worktree made now holds nothing that the gate keeps below sealed/ or proposals/
        assert list(flow.dir.rglob("first.toml")) or list(
            (flow.dir / "sealed").glob("*")
        )
        work = tmp_path / "worktree-now"
        base = server.app.project
        proposal.make_worktree(base.git_dir, base.prefix, work)
        assert not [p for p in work.rglob("*") if p.name in ("sealed", "proposals")]
        for path in work.rglob("*"):
            if path.is_file() and ".git" not in path.parts:
                text = path.read_bytes().decode("utf-8", "replace")
                assert not [m for m in SEALED if m in text], path
        proposal.remove_worktree(work)
        server.app.store.runner.stop()
