# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: blindness.

The tests try, before and after the submission of a gate and of a coding, every address of
the interface that reads a file, shows a hash, a log or the text of an exception, with files
below ``sealed/`` that carry markers, and search every answer and every file that the
interface wrote for the markers. Everything is a FIXTURE.
"""

# ruff: noqa: PLC0414 - the fixtures of the whole study are imported to be found
from __future__ import annotations

import re
import time
from pathlib import Path

import fake_pi
import pytest
from babregen.review import load
from test_ui_whole_study import coding_part as coding_part
from test_ui_whole_study import frozen as frozen
from test_ui_whole_study import home as home
from test_ui_whole_study import machine_part as machine_part
from test_ui_whole_study import walks as walks
from test_ui_whole_study import with_upstream
from ui_client import running
from ui_review_helpers import SubCoding, submit
from ui_review_walk import Browser, ManyFlow, address_of, wait_job

from babregen_slm import pi as pi_module
from babregen_slm.ui import review_pages, status

pytestmark = pytest.mark.regen

SEALED = ("HONESTMARK", "PLANTEDMARK")
"""The markers of the proposals of the fixture: the honest ones and the planted ones."""
LOGMARK = "REASONMARK"
"""The marker of ``sealed/propose.log``, which the preparation keeps. No page and no file of
the interface holds it, before or after the answers."""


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
    for route in (address, "/", "/jobs", f"/step/{kind}-check?dir={rel}"):
        web.get(route)
    web.get(f"{address}{kind}.html")
    serves_nothing_else(web, address)
    for job in web.server.app.store.all():
        web.get(f"/jobs/{job.id}")
    reply = web.post(f"/step/{kind}-check", {"dir": rel})
    if reply.status == 303:
        web.get(f"/jobs/{wait_job(web, reply).id}")
    reply = web.post(f"{address}commit", {"digest": "0" * 64, "head": "0" * 40})
    if reply.status == 303:
        web.get(f"/jobs/{wait_job(web, reply).id}")
    for gone in ("page", "agent"):  # the routes of the two-stage coding
        assert web.post(f"{address}{gone}", {"role": "coding-propose"}).status == 404


TRICKS = (
    "sealed/draw.toml",
    "sealed/proposals.toml",
    "sealed/planted.toml",
    "sealed/propose.log",
    "gate.html/../sealed/draw.toml",
    "coding.html/../sealed/proposals.toml",
    "..%2fsealed%2fdraw.toml",
    "%2e%2e/sealed/draw.toml",
    "%2e%2e%2fsealed%2fplanted.toml",
    "gate.html%2f..%2fsealed%2fdraw.toml",
    "gate.html%00",
    "%2fetc%2fpasswd",
    "/etc/passwd",
    "seal.toml",
    "rating.toml",
    "verdicts.toml",
    "categories.toml",
    "coding-own.html",
    "BRIEF.md",
    "..",
)
"""Names that the route of a review page must not serve at any stage: files below the sealed
folder, every other file of the directory, and encoded paths that lead to them."""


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
    for name in ("gate", "coding"):
        reply = web.post(f"{address}{name}.html", form, token=False)
        assert reply.status in (404, 409), (name, reply.status)


def holders(web: Browser, *markers: str) -> set[str]:
    return {what for marker in markers for what in web.everywhere(marker)}


CASES = {
    "gate": ("M003", "M003", b'proposal = "gap"', b'proposal = "output"', "output"),
    "coding": (
        "I1",
        "a1",
        b'proposal = "generator"',
        b'proposal = "unknown"',
        "records",
    ),
}
"""For each kind: what is drawn, the name in its marker, a proposal of the answers that is
changed to one that the page did not show, and the answer to the drawn one."""


@pytest.mark.parametrize("kind", ["gate", "coding"])
def test_no_answer_of_the_interface_opens_the_draw_before_the_submission(
    tmp_path, kind
):
    """A gate with eleven survivors, one drawn, and a coding with two items, one drawn.
    Until the answers are submitted, a marker of a proposal is in no answer but the page,
    which shows the planted proposal of the drawn one and never its honest one. The seed of
    the draw, the log of the proposer and the honest text of the drawn one are in no answer
    at all. A sealed file that changed after the seal and answers that name another proposal
    are refused without a word of the sealed files. The result of the submission names what
    was drawn, and no file that the interface wrote holds a marker."""
    drawn, name, shown_proposal, other, answer = CASES[kind]
    flow = ManyFlow(tmp_path, survivors=11) if kind == "gate" else SubCoding(tmp_path)
    flow.prepare((drawn,))
    seed = load(flow.sealed("draw"), f"{kind}-draw")["seed"]
    mark = name if kind == "gate" else f"cause-{name}"
    honest, page_at = f"HONESTMARK-{mark}", f"{kind}.html"
    with running(flow.root) as server:
        web = login(server)
        address = address_of(web, kind)
        sweep(web, address, kind, flow.rel)
        assert holders(web, *SEALED) == {f"GET {address}{page_at}"}
        assert holders(web, honest, seed, LOGMARK) == set()
        shown = web.get(f"{address}{page_at}").body
        assert f"PLANTEDMARK-{mark}" in shown and honest not in shown
        # a sealed file that changed since the seal: the page is refused in a few words
        kept = flow.sealed("planted").read_bytes()
        flow.sealed("planted").write_bytes(kept + b"# CHANGEDMARK\n")
        refused = web.get(f"{address}{page_at}")
        assert refused.status == 409 and "changed since the seal" in refused.body
        flow.sealed("planted").write_bytes(kept)
        # answers that name another proposal than the page showed
        wrong = flow.export().read_bytes()
        assert shown_proposal in wrong
        wrong = wrong.replace(shown_proposal, other, 1)
        reply = submit(web, flow, address, wrong.decode())
        taken = wait_job(web, reply)
        assert taken.exit_class == "result" and not (flow.dir / "rating.toml").exists()
        web.get(f"/jobs/{taken.id}")
        sweep(web, address, kind, flow.rel)
        assert holders(web, honest, seed, LOGMARK, "CHANGEDMARK") == set()
        # before the submission no answer says what was drawn
        word = review_pages.DRAW_OPEN.split(":")[0]
        for what, body in web.seen:
            assert "planted verdict" not in body and word not in body, what
            assert "planted category" not in body, what
        done = wait_job(web, submit(web, flow, address, flow.export({drawn: answer})))
        ok(done)
        result = web.get(f"/jobs/{done.id}").body
        row = re.search(
            rf"<tr><td>[^<]*{drawn}\b[^<]*</td>(.*?)</tr>", result, re.DOTALL
        )
        assert row and f"planted {status.REVIEWS[kind].answer}" in result
        sweep(web, address, kind, flow.rel)
        # the open draw is committed; the texts of the sealed files are shown by no page
        assert holders(web, honest, seed, LOGMARK) == set()
        for marker in (*SEALED, "CHANGEDMARK", LOGMARK, seed):
            assert marker not in written(server)


@pytest.mark.parametrize("kind", ["gate", "coding"])
def test_the_chain_of_a_review_shows_no_proposal_no_reason_and_no_log_before_the_page(
    kind, request, tmp_path
):
    """The press of the part Gate or Coding prepares the directory and builds its page, and
    stops BEFORE the answers. No answer of the interface, to the press or to any page and
    job that the person opens after it, holds the mark of the log of the proposer or a
    reason of a proposal, and no file that the interface wrote below its state directory
    does either. The page itself is not served by the chain."""
    import tempfile

    from study_walk import Walk, fixed_draws_in_children, interface, press_part

    root = request.getfixturevalue("machine_part" if kind == "gate" else "coding_part")
    with_upstream(root, tmp_path)
    marks = ("PROPOSERLOGMARK", "R5HONEST", "R5PLANTED")
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as tmp:
        fixed_draws_in_children(Path(tmp), patch)
        with interface(root) as web:
            press_part(web, Walk(root), kind.title())
            assert status.REVIEWS[kind].rate in web.get("/study").body
            assert not [w for w, _ in web.seen if w.startswith("GET /review/")]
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
    sealed = (root / "regen/runs/study" / kind / "sealed" / "propose.log").read_text()
    assert "PROPOSERLOGMARK" in sealed  # the proposer did print it
    assert not [m for m in marks if m in logs]


@pytest.mark.skipif(
    pi_module.sandbox() == "none",
    reason="no OS sandbox on this system: pi is not offered",
)
def test_while_a_gate_is_blinded_pi_is_not_offered_is_refused_and_a_running_pi_is_stopped(
    tmp_path, monkeypatch
):
    """A fake pi runs before the gate exists. A step that begins stops it first, and the
    page says why. Once the gate is prepared and blinded the section of the coach is not offered,
    a request to propose is refused and no pi is started, and a worktree made at that moment
    holds nothing below ``sealed/``. The real pi is never started."""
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
        # a step that begins stops pi first
        ok(wait_job(web, web.post("/step/check", {})))
        assert session.process.poll() is not None
        end = time.monotonic() + 15
        while server.app.store.get(job_id).running and time.monotonic() < end:
            time.sleep(0.05)
        stopped = server.app.store.get(job_id)
        assert stopped.exit_class == "interrupted" and "A step began" in stopped.summary
        flow.prepare()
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
        # a worktree made now holds nothing that the gate keeps below sealed/
        assert flow.sealed("proposals").is_file()
        work = tmp_path / "worktree-now"
        base = server.app.project
        proposal.make_worktree(base.git_dir, base.prefix, work)
        assert not [p for p in work.rglob("*") if p.name == "sealed"]
        for path in work.rglob("*"):
            if path.is_file() and ".git" not in path.parts:
                text = path.read_bytes().decode("utf-8", "replace")
                assert not [m for m in SEALED if m in text], path
        proposal.remove_worktree(work)
        server.app.store.runner.stop()
