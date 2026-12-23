# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The review page is served by the interface and submits its answers by its own form.

Submitting takes the answers in, commits the files of the gate and pushes, without a further
press, and the page that leads to the review page says so before the person opens it. The
tests build real pages with babregen, write the answers with babregen's own format and post
them as the form of the page does: ``application/x-www-form-urlencoded`` with CRLF line ends in
``answers``. Everything is a FIXTURE in a temporary project.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import re
from pathlib import Path

import pytest
from conftest import git
from test_ui_study_stage_links import machine_part
from ui_client import running
from ui_review_helpers import digest_of, submit
from ui_review_walk import (
    Browser,
    ManyFlow,
    address_of,
    give,
    log,
    text,
    wait_job,
)
from ui_study_help import STUDY

from babregen_slm.ui import review_pages

pytestmark = pytest.mark.regen

REL = f"{STUDY}/gate"


def sealed(
    tmp: Path, *, upstream: str = "tracked", survivors: int = 2
) -> tuple[ManyFlow, Path]:
    """A prepared gate of a study whose machine part is committed, with two survivors.
    `upstream` is ``tracked`` (the branch has an upstream), ``remote`` (a remote, no
    upstream) or ``none``."""
    flow = ManyFlow(tmp, survivors=survivors)
    machine_part(flow.root, survivors=survivors)
    bare = tmp / "upstream.git"
    if upstream == "tracked":
        flow.upstream()
    elif upstream == "remote":
        git(tmp, "init", "-q", "--bare", "-b", "main", str(bare))
        git(flow.outer, "remote", "add", "origin", str(bare))
    flow.dir = flow.root / REL
    flow.report_rel = f"{STUDY}/mutation/core.calc.toml"
    flow.prepare()
    flow.since = git(flow.root, "rev-parse", "HEAD")
    return flow, bare


def login(server) -> Browser:
    server.app.store.runner.grace = 0.5
    who = Browser(server)
    who.login()
    return who


def ready(web: Browser, flow: ManyFlow) -> str:
    """The address of the gate, which is prepared and waits for its rating."""
    return address_of(web, "gate")


def raw_get(server, cookie: str, path: str) -> tuple[int, dict[str, str], bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", server.port, timeout=5)
    try:
        connection.request("GET", path, headers={"Cookie": cookie})
        answer = connection.getresponse()
        heads = {k.lower(): v for k, v in answer.getheaders()}
        return answer.status, heads, answer.read()
    finally:
        connection.close()


def commits_since(flow: ManyFlow) -> list[tuple[str, list[str]]]:
    return log(flow.root, flow.since)


def one_lead(page: str) -> None:
    assert page.count('class="lead') == 1, text(page)[:600]


# --- a: the served page, byte for byte, with a policy of hashes --------------------------------


def hash_of(block: str) -> str:
    digest = hashlib.sha256(block.replace("\r\n", "\n").encode("utf-8")).digest()
    return "'sha256-" + base64.b64encode(digest).decode("ascii") + "'"


def test_the_served_page_is_the_file_with_a_policy_of_hashes(tmp_path):
    """The page is served as the file, with links to the editor. Its policy names the hash of the one style block and
    of the one script that runs, allows the form to post to the own address and nothing else,
    has no unsafe-inline and no connect-src. Another page of the interface keeps the strict
    policy. The page has no style attribute, so no unsafe-hashes is allowed."""
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        status, heads, body = raw_get(server, web.cookie, f"{address}gate.html")
        other = web.get("/study")
    on_disk = (flow.dir / "gate.html").read_bytes()
    served = review_pages.with_editor_links(
        on_disk.decode("utf-8"), flow.root.resolve(), flow.dir.resolve()
    )
    assert status == 200 and body == served.encode("utf-8")
    page = on_disk.decode("utf-8")
    style = re.findall(r"<style>(.*?)</style>", page, re.DOTALL)
    script = re.findall(r"<script>(.*?)</script>", page, re.DOTALL)
    assert len(style) == 1 and len(script) == 1
    assert " style=" not in page  # no style attribute: 'unsafe-hashes' is not needed
    policy = heads["content-security-policy"]
    assert f"style-src {hash_of(style[0])};" in policy + ";"
    assert f"script-src {hash_of(script[0])};" in policy + ";"
    assert "default-src 'none'" in policy and "form-action 'self'" in policy
    assert "base-uri 'none'" in policy
    assert "unsafe-inline" not in policy and "unsafe-hashes" not in policy
    assert "connect-src" not in policy and "form-action 'none'" not in policy
    strict = other.headers["content-security-policy"]
    assert "style-src 'self'" in strict and "script-src 'self'" in strict
    assert "sha256" not in strict


# --- b, c: a submission takes in, commits and pushes ------------------------------------------


def test_a_submission_takes_the_answers_in_commits_the_files_and_pushes(tmp_path):
    """The page of the gate posts its form: one job takes the answers in, makes one commit
    with the files of the gate and the message of the commit button, and pushes it to the
    upstream. The result says that the gate is complete and what the draw held, and its one
    highlighted control leads back to the page Study, which has gone on to the report.
    """
    flow, bare = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        answers = flow.export(apart={"M004": "equivalent"})  # its item is "output"
        sent = submit(web, flow, address, answers)
        job = wait_job(web, sent)
        page = web.get(f"/jobs/{job.id}").body
    assert job.kind == "review-submit" and job.exit_class == "ok", job.summary
    ((message, changed),) = commits_since(
        flow
    )  # the submission made exactly one commit
    assert message == "gate(core.calc): rating"
    files = sorted(Path(f.split("\t")[1]).name for f in changed)
    assert files == [
        "BRIEF.md", "draw.toml", "gate.html", "gate.toml", "planted.toml",
        "proposals.toml", "propose.log", "rating.toml", "seal.toml", "verdicts.toml",
    ]  # fmt: skip
    head = git(flow.root, "rev-parse", "HEAD")
    assert git(bare, "rev-parse", "main") == head  # pushed
    # the one highlighted control leads back to the page Study, which has the press of the
    # next part; the job page offers no step of it and no press
    assert filled(page) == ["/study"] and 'class="lead' not in page, text(page)[:600]
    said = text(page)
    assert "The gate is complete." in said and "The study now: Next: Report." in said
    assert "no proposal was planted. The page showed 1 question, and each" in said
    assert (
        "Taken in: 1 rating (survivors: output 1, equivalent 1; 1 survivor with a "
        "verdict of its own)." in said
    )
    assert "Gate" not in said.split("The study now:")[1].split(".")[0]
    assert "/study/part" not in page


def test_line_ends_of_a_textarea_are_taken_as_the_file_that_babregen_wrote(tmp_path):
    """A browser sends the line ends of the textarea as CRLF. The rating file that babregen
    keeps is the answers text with LF, the same as an upload of the file gives."""
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        answers = flow.export()
        sent = submit(web, flow, address, answers)
        assert wait_job(web, sent).exit_class == "ok"
    assert b"\r" not in (flow.dir / "rating.toml").read_bytes()
    assert (flow.dir / "rating.toml").read_bytes() == answers.read_bytes()


@pytest.mark.parametrize("how", ["upload", "form"])
def test_the_upload_and_the_submission_write_the_rating_that_was_given(tmp_path, how):
    """The same answers by the file chooser and by the form leave the same rating file: the
    bytes that were given."""
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        answers = flow.export()
        if how == "upload":
            assert wait_job(web, give(web, address, answers)).exit_class == "ok"
        else:
            sent = submit(web, flow, address, answers)
            assert wait_job(web, sent).exit_class == "ok"
    assert (flow.dir / "rating.toml").read_bytes() == answers.read_bytes()


# --- d: what refuses a submission, without a change -------------------------------------------


def state_of(flow: ManyFlow) -> tuple[str, bool]:
    return (
        git(flow.root, "rev-parse", "HEAD"),
        (flow.dir / "rating.toml").exists(),
    )


@pytest.mark.parametrize(
    "case", ["wrong hash", "no session", "foreign origin", "no origin", "cross site"]
)
def test_a_submission_that_is_not_the_page_or_not_the_interface_changes_nothing(
    tmp_path, case
):
    """A wrong page hash is a 409 with a sentence. A request without the session, with
    another origin, without an origin or from another site is a 403. No job runs, nothing is
    taken in and nothing is committed."""
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        answers = flow.export()
        before, jobs = state_of(flow), len(server.app.store.all())
        kw: dict = {}
        sha = digest_of(flow)
        if case == "wrong hash":
            sha = "0" * 64
        elif case == "no session":
            kw["cookie"] = False
        elif case == "foreign origin":
            kw["headers"] = {"Origin": "http://evil.example"}
        elif case == "no origin":
            kw["origin"] = False
        else:
            kw["headers"] = {"Sec-Fetch-Site": "cross-site"}
        reply = submit(web, flow, address, answers, sha=sha, **kw)
        after, jobs_after = state_of(flow), len(server.app.store.all())
    assert reply.status == (409 if case == "wrong hash" else 403), reply.body[:300]
    if case == "wrong hash":
        assert "not the page" in text(reply.body)
    assert after == before == (before[0], False) and jobs_after == jobs


def test_the_other_forms_still_need_their_token(tmp_path):
    """Only the form of a review page goes without the token of the session."""
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        reply = web.post(f"{address}commit", {}, token=False)
    assert reply.status == 403


def test_a_page_of_another_kind_takes_no_answers(tmp_path):
    """A planted file with the name of the page of a coding is neither served from a gate
    nor taken answers for, and a wrong page hash takes nothing in."""
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        (flow.dir / "coding.html").write_text("<html>planted</html>")
        got = web.get(f"{address}coding.html")
        sent = submit(web, flow, address, flow.export(), sha="1" * 64)
        late = web.post(
            f"{address}coding.html",
            {"answers": "x", "page_sha256": "0" * 64},
            token=False,
        )
    assert got.status in (404, 409) and "planted" not in got.body
    assert sent.status == 409 and late.status in (404, 409)
    assert not (flow.dir / "rating.toml").exists()


# --- e: answers that babregen refuses ---------------------------------------------------------


def test_answers_that_babregen_refuses_commit_nothing_and_lead_back_to_the_page(
    tmp_path,
):
    """A rating without its reason is refused by the intake. Nothing is committed, the result
    names what babregen said, and its one highlighted control leads back to the page."""
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        answers = flow.export().read_text(encoding="utf-8")
        broken = re.sub(r'reason = "[^"]*"', 'reason = ""', answers, count=1)
        assert broken != answers
        job = wait_job(web, submit(web, flow, address, broken))
        page = web.get(f"/jobs/{job.id}").body
    assert job.kind == "review-submit" and job.exit_class == "result", job.summary
    assert commits_since(flow) == []
    assert not (flow.dir / "rating.toml").exists()
    assert "reason" in text(page) and "nothing was committed" in text(page)
    one_lead(page)
    assert page.count('class="go"') == 1
    assert f'class="go" href="{address}gate.html"' in page


# --- f, g: the push ---------------------------------------------------------------------------


def test_a_push_that_fails_keeps_the_commit_and_offers_to_push_again(tmp_path):
    """The upstream refuses the push. The commit stays, the result says what git said and its
    one highlighted control is Push again. When the upstream takes it, the button pushes.
    """
    flow, bare = sealed(tmp_path)
    hook = bare / "hooks" / "pre-receive"
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        hook.write_text("#!/bin/sh\necho 'REMOTE SAYS NO' >&2\nexit 1\n")
        hook.chmod(0o755)
        job = wait_job(web, submit(web, flow, address, flow.export()))
        page = web.get(f"/jobs/{job.id}").body
        made = [m for m, _ in commits_since(flow)]
        hook.unlink()
        head = re.search(r'name="head" value="([0-9a-f]{40})"', page).group(1)
        action = re.search(r'action="(/push/[^"]+)"', page).group(1)
        again = wait_job(web, web.post(action, {"head": head}))
    assert job.exit_class == "failed" and "REMOTE SAYS NO" in text(page)
    assert made == ["gate(core.calc): rating"]
    one_lead(page)
    assert ">Push again</button>" in page and page.count('action="/push/') == 1
    assert 'class="go"' not in page
    assert again.exit_class == "ok"
    assert git(bare, "rev-parse", "main") == git(flow.root, "rev-parse", "HEAD")


def test_without_an_upstream_the_commit_is_made_and_the_study_goes_on_without_a_push(
    tmp_path,
):
    """The branch has a remote and no upstream. The submission commits and tries no push.
    The lead of the result is the next action of the study, the same as on the page Study,
    with its one filled control. The publication is an optional block below it, with an
    outline button."""
    flow, bare = sealed(tmp_path, upstream="remote")
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        job = wait_job(web, submit(web, flow, address, flow.export()))
        page = web.get(f"/jobs/{job.id}").body
        study = web.get("/study").body
    assert job.exit_class == "ok", job.summary
    assert [m for m, _ in commits_since(flow)][-1] == "gate(core.calc): rating"
    assert git(bare, "branch", "--list") == ""  # nothing was pushed
    assert filled(page) == ["/study"] and len(filled(study)) == 1, filled(page)
    assert 'class="lead' not in page and "The study now: Next: Report." in text(page)
    assert "Next: publish the branch" not in page
    assert "goes on when the commit is on the remote" not in text(page)
    assert "is the next action" not in text(page)
    quiet = page.split('<div class="about optional">')[1].split("</div>")[0]
    assert "Optional: publish the branch" in text(quiet)
    assert "Publish the branch main as a new branch</button>" in quiet
    assert 'name="first" value="on"' in quiet and page.count('action="/push/') == 1
    assert "Nothing waits for it" in text(quiet)
    assert "later commits of the parts are pushed too" in text(quiet)
    assert "never written over" in text(quiet) and "never forced" in text(quiet)
    assert page.index("Optional: publish the branch") > page.index('class="go"')


def filled(page: str) -> list[str]:
    """The controls that look like the one button of a page: a link of the class go and a
    button inside a lead."""
    main = page.split("<main>")[1]
    found = re.findall(r'<a class="go" href="([^"]+)"', main)
    for block in main.split('<div class="lead')[1:]:
        found += re.findall(r"<button[^>]*>(.*?)</button>", block.split("</div>")[0])
    return found


# --- h: what the route serves -----------------------------------------------------------------

MARKERS = ("HONESTMARK", "PLANTEDMARK", "REASONMARK")


@pytest.mark.parametrize(
    "tail",
    [
        "sealed/draw.toml",
        "sealed/planted.toml",
        "sealed/propose.log",
        "sealed/proposals.toml",
        "gate.html/../sealed/draw.toml",
        "..%2fsealed%2fdraw.toml",
        "%2e%2e/sealed/draw.toml",
        "%2e%2e%2fsealed%2fdraw.toml",
        "gate.html%2f..%2fsealed%2fdraw.toml",
        "gate.html%00.toml",
        "gate.htm",
        "gate.html.bak",
        "gate-blind.html",
        "coding.html",
        "seal.toml",
        "rating.toml",
        "gate.toml",
        "BRIEF.md",
        "%2fetc%2fpasswd",
        "/etc/passwd",
        "..",
        "../..",
    ],
)
def test_the_route_serves_no_other_file_than_the_page_of_the_gate(tmp_path, tail):
    """Nothing below sealed/ and no other name is served, also with encoded
    path tricks, absolute paths and the page name of an earlier version, by GET and by POST.
    """
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        path = address + tail
        got = web.get(path)
        posted = web.post(path, {"answers": "x", "page_sha256": "0" * 64}, token=False)
        again = web.post(path, {"answers": "x", "page_sha256": "0" * 64})
    for reply in (got, posted, again):
        assert reply.status in (400, 403, 404, 405), (path, reply.status)
        assert not any(m in reply.body for m in MARKERS)


def test_after_the_submission_the_page_is_not_served_and_takes_no_answers(tmp_path):
    """The page is served until its answers are taken in. After the one submission it is
    not served any more, and a second submission is refused."""
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        assert web.get(f"{address}gate.html").status == 200
        answers = flow.export()
        assert wait_job(web, submit(web, flow, address, answers)).exit_class == "ok"
        after = web.get(f"{address}gate.html")
        again = submit(web, flow, address, answers)
    assert after.status == 404 and again.status == 404
    assert len(commits_since(flow)) == 1


# --- i: the sentence before the page ----------------------------------------------------------


def test_the_page_that_leads_to_the_review_page_says_what_the_submission_does(tmp_path):
    """The block that links to the served page says, with the real file names, the branch and
    the upstream, what submitting does. It holds the one highlighted control of the page.
    """
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        page = web.get(address).body
        study = web.get("/study").body
    sentence = (
        "Submitting the answers on that page takes them in, commits rating.toml, "
        "verdicts.toml, seal.toml, gate.html, gate.toml, BRIEF.md, and 4 files below "
        "sealed/ on main and pushes to origin/main."
    )
    assert sentence in text(page), text(page)[:1500]
    assert page.count('class="go"') == 1
    assert f'class="go" href="{address}gate.html" target="_blank"' in page
    assert "Without the interface: download and take in a file" in page
    assert "<details>" in page and "Take the answers in" in page.split("<details>")[1]
    # the page Study leads to the page with the same sentence
    assert sentence in text(study)
    assert f'class="go" href="{address}gate.html" target="_blank"' in study


def test_without_an_upstream_the_sentence_says_that_publishing_is_an_option(
    tmp_path,
):
    flow, _ = sealed(tmp_path, upstream="remote")
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        page = web.get(address).body
    said = text(page)
    assert "BRIEF.md, and 4 files below sealed/ on main." in said
    assert "no upstream" in said and "offers to publish the branch" in said
    assert "an option that nothing waits for" in said
    assert "pushes to" not in said
