# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A finished study, a file that git ignores and a job that ran no program.

The faults come from the real study of 2026-12-14. The branch had no upstream, the coding was
not needed, the report was committed at HEAD and the tree was clean. The page Study still
offered the press of the part Report, and the person pressed it twice.
"""

from __future__ import annotations

import re
import time

import pytest
from conftest import git
from test_ui_study_stage_links import machine_part
from ui_client import Client, running
from ui_study_help import STUDY, text_of

from babregen_slm.ui.jobs import Outcome

pytestmark = pytest.mark.regen

REPORT = f"{STUDY}/REPORT.md"


def finished(sub) -> str:
    """The study of `sub` after its report is written and committed at HEAD; the commit."""
    machine_part(sub, survivors=0)
    (sub / STUDY / "figures").mkdir()
    (sub / STUDY / "REPORT.md").write_text("# report\n")
    (sub / STUDY / "REPORT.html").write_text("<p>report</p>\n")
    (sub / STUDY / "figures" / "runs.svg").write_text("<svg></svg>\n")
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "docs(study): write the report of the study")
    return git(sub, "rev-parse", "--short", "HEAD")


def filled(body: str) -> list[str]:
    """The controls that look like the one button of a page: a link of the class go and
    a button inside a block of the class lead."""
    found = re.findall(r'<a class="go" href="([^"]+)"', body)
    for block in body.split('<div class="lead')[1:]:
        found += re.findall(r"<button[^>]*>(.*?)</button>", block.split("</div>")[0])
    return found


def main(body: str) -> str:
    return text_of(body.split("<main>")[1])


@pytest.mark.parametrize("address", ["/study", "/"])
def test_a_finished_study_says_done_and_offers_no_press(sub, address):
    made = finished(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get(address).body
    shown = main(body)
    assert "Done: the study is finished" in shown
    assert "Next: Report" not in shown
    assert filled(body) == []
    assert 'action="/study/part"' not in body
    assert REPORT in shown and made in shown
    assert "Report &#10003;" in body or address == "/"


def test_the_finished_study_links_the_report_and_the_figures(sub):
    finished(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    lead = body.split('<div class="lead done', 1)[1].split("</div>", 1)[0]
    assert "REPORT.md" in lead and "REPORT.html" in lead and "figures" in lead
    assert 'href="/study/report.html" target="_blank"' in lead
    assert (
        lead.count("vscode://file") == 2
    )  # REPORT.md and figures; the page opens in the browser


def test_without_an_upstream_the_finished_study_says_quietly_that_it_is_not_published(
    sub,
):
    finished(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    lead = body.split('<div class="lead done', 1)[1].split("</div>", 1)[0]
    assert "not published" in text_of(lead)
    assert "<button" not in lead and 'class="go"' not in body


def test_a_second_press_of_the_report_on_a_finished_study_is_refused(sub):
    finished(sub)
    before = (sub / STUDY / "REPORT.md").read_bytes()
    with running(sub) as server:
        web = Client(server)
        web.login()
        reply = web.post("/study/part", {"part": "6", "seen": "0" * 16})
        assert reply.status == 409
        assert "The study is finished" in text_of(reply.body)
        assert "Nothing was written" in text_of(reply.body)
        assert server.app.store.all() == []
    assert (sub / STUDY / "REPORT.md").read_bytes() == before
    assert git(sub, "status", "--porcelain") == ""


def test_a_file_that_git_ignores_is_shown_as_ignored_and_not_as_untracked(sub):
    (sub / ".gitignore").write_text("*.keep\n")
    git(sub, "add", ".gitignore")
    git(sub, "commit", "-q", "-m", "ignore")
    with running(sub) as server:
        web = Client(server)
        web.login()
        (sub / "a.keep").write_text("x\n")
        (sub / "b.txt").write_text("x\n")

        def work() -> Outcome:
            return Outcome("ok", "written", files=("a.keep", "b.txt"))

        job = server.app.store.run("setup", "write files", {}, work, writes=True)
        body = web.get(f"/jobs/{job.id}").body
    table = body.split("<h2>Files written</h2>")[1].split("</table>")[0]
    rows = {
        text_of(a).strip(): b
        for a, b in re.findall(
            r"<tr><td>(.*?)</td><td>(.*?)</td></tr>", table, re.DOTALL
        )
    }
    assert 'class="badge ">ignored</span>' in rows["a.keep"]
    assert "not meant for a commit" in text_of(rows["a.keep"])
    assert 'class="badge result">untracked</span>' in rows["b.txt"]


def test_a_job_that_started_no_program_shows_no_empty_command(sub):
    """Point 5 of the study of 2026-12-14: a job of the interface itself has ``argv = []``.
    Its page shows no empty command block, so nothing is changed there."""
    with running(sub) as server:
        web = Client(server)
        web.login()
        job = server.app.store.run("pi", "ask", {}, lambda: Outcome("ok", "done"))
        body = web.get(f"/jobs/{job.id}").body
    assert job.argv == ()
    assert "<h2>Command</h2>" not in body and "<pre" not in body.split("<main>")[1]


def test_a_finished_study_says_how_to_end_and_one_button_stops_the_interface(
    sub, monkeypatch
):
    from babregen_slm.ui import routes

    finished(sub)
    sent = []
    monkeypatch.setattr(routes.os, "kill", lambda pid, number: sent.append(number))
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
        assert "To finish" in body and "Ctrl-C in the terminal" in body
        assert 'action="/stop"' in body and "Stop the interface</button>" in body
        token = re.search(r'name="token" value="([^"]+)"', body)
        assert token
        # a step that runs is not cut off by the button
        server.app.chain = object()
        busy = web.post("/stop", {"token": token[1]})
        server.app.chain = None
        assert "A step runs" in busy.body and not sent
        reply = web.post("/stop", {"token": token[1]})
        assert reply.status == 200 and routes.STOPPED in text_of(reply.body)
        for _ in range(100):
            if sent:
                break
            time.sleep(0.05)
    assert sent == [routes.signal.SIGTERM]
