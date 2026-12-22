# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The fifth look: eight faults that a person met on a whole scratch study.

Every test builds its project from the fixtures of the other test files. Nothing runs a real
model.
"""

from __future__ import annotations

import re
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from babregen import studyplan
from conftest import git
from test_regen_eval_ui_guide import PLAN, canary
from test_ui_review_submit import hash_of, login, raw_get, ready, sealed, submit
from test_ui_study_finished import finished
from ui_client import Client, running
from ui_review_walk import text, wait_job
from ui_study_help import STUDY, run, text_of

from babregen_slm.ui import chain, commit, html, parts
from babregen_slm.ui.jobs import Outcome

pytestmark = pytest.mark.regen


@contextmanager
def served(flow):
    """A server on the project of `flow` with a logged-in browser: ``(server, browser)``."""
    with running(flow.root) as server:
        yield server, login(server)


def lead_of(body: str) -> str:
    """The text of the first highlighted block of a page."""
    return text(body.split('<div class="lead', 1)[1].split("</div>", 1)[0])


# --- 3: no promise of a publication without a remote --------------------------------------------


def test_without_a_remote_the_sentence_promises_no_option_to_publish(tmp_path):
    flow, _ = sealed(tmp_path, upstream="none")
    with served(flow) as (_, web):
        said = text(web.get(ready(web, flow)).body)
    assert "no upstream" in said and "nothing is pushed" in said
    assert "the project has no remote" in said
    assert "offers to publish" not in said
    assert "option that nothing waits for" not in said


def test_with_a_remote_and_no_upstream_the_sentence_still_offers_to_publish(tmp_path):
    flow, _ = sealed(tmp_path, upstream="remote")
    with served(flow) as (_, web):
        said = text(web.get(ready(web, flow)).body)
    assert "offers to publish the branch" in said and "no remote" not in said


def test_with_two_remotes_the_sentence_promises_no_option_either(tmp_path):
    flow, bare = sealed(tmp_path, upstream="remote")
    git(flow.outer, "remote", "add", "second", str(bare))
    with served(flow) as (_, web):
        said = text(web.get(ready(web, flow)).body)
    assert "no upstream, so nothing is pushed." in said
    assert "offers to publish" not in said and "has no remote" not in said


# --- 2: a file that babregen removed, the files below sealed/ -----------------------------------


def rows_of(body: str) -> dict[str, str]:
    table = body.split("<h2>Files written</h2>")[1].split("</table>")[0]
    return {
        text_of(a).strip(): b
        for a, b in re.findall(
            r"<tr><td>(.*?)</td><td>(.*?)</td></tr>", table, re.DOTALL
        )
    }


def test_a_file_that_is_gone_and_that_head_does_not_hold_reads_removed(sub):
    (sub / "gone.txt").write_text("x\n")
    (sub / "later.txt").write_text("x\n")
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "files")
    (sub / "gone.txt").unlink()
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "removal")  # HEAD holds no gone.txt, the disk none
    (sub / "later.txt").unlink()  # a deletion that no commit holds yet
    with running(sub) as server:
        web = Client(server)
        web.login()
        job = server.app.store.run(
            "setup", "w", {},
            lambda: Outcome("ok", "written", files=("gone.txt", "later.txt")),
            writes=True,
        )  # fmt: skip
        rows = rows_of(web.get(f"/jobs/{job.id}").body)
    assert 'class="badge ">removed</span>' in rows["gone.txt"]
    assert "untracked" not in rows["gone.txt"]
    assert 'class="badge result">modified</span>' in rows["later.txt"]


def test_the_commit_names_how_many_files_below_sealed_it_took_in(sub):
    (sub / "sealed").mkdir()
    for name in ("a.toml", "b.toml"):
        (sub / "sealed" / name).write_text("x = 1\n")
    (sub / "verdicts.toml").write_text("x = 1\n")
    plan = commit.plan_files(
        sub, ["verdicts.toml", "sealed/a.toml", "sealed/b.toml"], "m"
    )
    made = commit.run_plan(sub, plan, plan.digest)
    assert made.files == ("verdicts.toml",)
    assert "The commit also took in 2 files below sealed/." in made.message
    assert "a.toml" not in made.message and "b.toml" not in made.message


# --- 6: one is singular -------------------------------------------------------------------------


def test_the_count_helper_has_the_singular_for_one():
    assert html.counted(1, "run") == "1 run"
    assert html.counted(0, "rating") == "0 ratings"
    assert html.counted(2, "file") == "2 files"
    assert html.counted(2, "mutant", "mutants") == "2 mutants"


def test_one_survivor_one_rating_are_said_in_the_singular(tmp_path):
    flow, _ = sealed(tmp_path, survivors=1)
    with served(flow) as (_, web):
        address = ready(web, flow)
        facts = text(web.get(address).body)
        job = wait_job(web, submit(web, flow, address, "blind", flow.export("blind")))
        page = text(web.get(f"/jobs/{job.id}").body)
    assert "1 survivor " in facts and "1 survivors" not in facts
    assert "Taken in: the blind stage, 1 rating." in page, page[:800]
    assert "1 ratings" not in page


# --- 4: the Study page opens the rating page itself ----------------------------------------------


def test_the_study_page_opens_the_rating_page_in_a_tab_and_keeps_the_directory_quiet(
    tmp_path,
):
    flow, _ = sealed(tmp_path)
    with served(flow) as (_, web):
        address = ready(web, flow)
        study = web.get("/study").body
        directory = web.get(address).body
    lead = study.split('<div class="lead', 1)[1].split("</div>", 1)[0]
    opened = f'class="go" href="{address}gate-blind.html" target="_blank"'
    assert opened in lead and opened in directory  # the same target, the same address
    assert f'class="go" href="{address}"' not in lead
    assert f'<a href="{address}">the page of the directory</a>' in lead
    assert lead.count('class="go"') == 1
    assert "kept by your browser" not in text(lead)


# --- 5: a continued part says what its press does next ------------------------------------------


def test_the_continued_gate_says_which_page_it_builds_and_not_the_whole_part(tmp_path):
    flow, _ = sealed(tmp_path)
    with served(flow) as (_, web):
        address = ready(web, flow)
        job = wait_job(web, submit(web, flow, address, "blind", flow.export("blind")))
        said = lead_of(web.get("/study").body)
        after = web.get(f"/jobs/{job.id}").body
    assert "Continue: Gate" in said
    # the page of the job names the part and leaves its press to the page Study
    assert "The study now: Next: Gate." in text(after)
    assert '<div class="lead' not in after and "builds the page" not in text(after)
    assert re.search(r"Gate: builds the page of stage 2 of [23]\.", said), said
    assert "commits the seal" not in said and "prepares the gate" not in said


def test_the_press_of_the_first_gate_part_still_names_the_whole_part():
    whole = parts.sentence(parts.GATE, branch="study", upstream="origin/study")
    assert "prepares the gate with the proposer, commits the seal on study" in whole
    later = parts.sentence(
        parts.GATE,
        "page",
        branch="study",
        upstream="origin/study",
        stage="stage 3 of 3",
    )
    assert later.startswith("Gate: builds the page of stage 3 of 3.")


def test_the_continued_coding_says_what_the_agents_do_next():
    said = parts.sentence(
        parts.CODING, "propose", branch="study", upstream="origin/study"
    )
    assert said == (
        "Coding: lets the agents of regen/agents.toml write and check the proposals, "
        "checks every quotation, and builds the page of the final answers. It stops "
        "where the answers are yours."
    )
    assert "starts the coding" not in said


# --- 7: the stop of the runs --------------------------------------------------------------------


def test_a_run_that_ended_aborted_is_called_aborted_and_not_failed(monkeypatch):
    app = SimpleNamespace(
        project=None,
        store=SimpleNamespace(current=lambda: None, on_work=None),
        ended=None,
        chain=None,
    )
    now = SimpleNamespace(
        part=2, finished=False, step="runs", changed=0, pushing=False, rows=(),
        action=SimpleNamespace(state="runs", title="t"), stages=(0,),
    )  # fmt: skip
    monkeypatch.setattr("babregen_slm.ui.state.study_state", lambda project, cur: now)
    job = SimpleNamespace(
        title="Run 3 of 4", summary="aborted: network", exit_class="failed"
    )
    chain.press(app, 2, lambda a, n: chain.Step("runs", "Run 3", lambda: job))
    end = time.monotonic() + 5
    while app.chain is not None and time.monotonic() < end:
        time.sleep(0.01)
    assert app.ended.failed
    assert app.ended.sentence == (
        "Run 3 of 4 ended aborted (network), so nothing after it has run."
    )


def test_the_press_after_an_aborted_run_says_what_it_does(sub):
    """The code agrees: the form of the step takes the first free name ``-try<k>``, so the
    aborted directory stays, and the chain goes on with the runs that are left."""
    canary(sub)
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    run(sub, "core.calc-seed1-try1", 1, accepted=True, base=base)
    run(sub, "core.calc-seed2-try1", 2, status="aborted", abort_class="network")
    ui = studyplan.UiConfig(protocol="why-add", study="study", plan=PLAN)
    studyplan.write_ui(sub, ui)
    with running(sub) as server:
        web = Client(server)
        web.login()
        said = lead_of(web.get("/study").body)
    assert "Continue: Run" in said
    assert (
        "Run: runs this seed again as a new attempt and then the runs that are left. "
        "The aborted attempt stays in the records and is counted as aborted."
    ) in said
    assert "starts the 2 runs of the plan" not in said


# --- 1, 8: the report of a finished study opens in the browser -----------------------------------

REPORT_HTML = (
    '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
    "<title>Report</title>\n<style>\nbody { color: #111; }\r\nh1 { font-size: 1.5rem; }\n"
    "</style>\n</head>\n<body><h1>Report</h1>"
    '<svg width="10" height="10"><rect width="5" height="5" fill="#333"/></svg>'
    "</body>\n</html>\n"
)


def with_report(sub) -> None:
    """A finished study whose REPORT.html has a style block and an svg, committed."""
    finished(sub)
    (sub / STUDY / "REPORT.html").write_bytes(REPORT_HTML.encode())
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "docs(study): the report with a style")


def test_the_route_serves_the_committed_report_byte_for_byte_with_its_own_policy(sub):
    with_report(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        status, heads, body = raw_get(server, web.cookie, "/study/report.html")
        other = web.get("/study")
    assert status == 200 and body == (sub / STUDY / "REPORT.html").read_bytes()
    assert heads["content-type"].startswith("text/html")
    style = re.findall(r"<style>(.*?)</style>", REPORT_HTML, re.DOTALL)
    assert len(style) == 1
    assert heads["content-security-policy"] == (
        f"default-src 'none'; style-src {hash_of(style[0])}; frame-ancestors 'none'; "
        "base-uri 'none'; form-action 'none'"
    )
    assert "style-src 'self'" in other.headers["content-security-policy"]


def test_the_route_refuses_a_report_that_changed_since_its_commit(sub):
    with_report(sub)
    (sub / STUDY / "REPORT.html").write_text(REPORT_HTML + "<!-- changed -->\n")
    with running(sub) as server:
        web = Client(server)
        web.login()
        reply = web.get("/study/report.html")
    assert reply.status == 409
    assert "changed since its commit" in text_of(reply.body)
    assert "<svg" not in reply.body


def test_the_route_refuses_an_uncommitted_report_and_an_absent_one(sub):
    finished(sub)
    git(sub, "rm", "-q", "--cached", f"{STUDY}/REPORT.html")
    git(sub, "commit", "-q", "-m", "untrack")
    with running(sub) as server:
        web = Client(server)
        web.login()
        untracked = web.get("/study/report.html")
        (sub / STUDY / "REPORT.html").unlink()
        absent = web.get("/study/report.html")
    assert untracked.status == 409 and "not committed" in text_of(untracked.body)
    assert absent.status == 404 and "no REPORT.html" in text_of(absent.body)


def test_the_route_refuses_a_link_in_the_place_of_the_report(sub):
    with_report(sub)
    target = sub.parent / "elsewhere.html"
    target.write_text("<p>secret</p>")
    (sub / STUDY / "REPORT.html").unlink()
    (sub / STUDY / "REPORT.html").symlink_to(target)
    with running(sub) as server:
        web = Client(server)
        web.login()
        reply = web.get("/study/report.html")
    assert reply.status == 409 and "secret" not in reply.body


def test_the_finished_lead_links_the_report_for_the_browser_and_the_editor_for_the_rest(
    sub,
):
    with_report(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    lead = body.split('<div class="lead done', 1)[1].split("</div>", 1)[0]
    main = '<a href="/study/report.html" target="_blank" rel="noopener">'
    assert main in lead
    shown = text_of(lead)
    assert "Open the report in the browser" in shown
    assert '/REPORT.md">' in lead and '/figures">' in lead  # links of the editor
    assert "in the editor" in shown and f"{STUDY}/REPORT.md" in shown
    assert f"{STUDY}/figures" in shown
    assert 'class="go"' not in lead and "<button" not in lead
    assert (
        "To publish it, run git push -u REMOTE" in shown and "in a terminal." in shown
    )


def test_without_a_report_page_the_finished_lead_has_the_editor_links_only(sub):
    finished(sub)
    git(sub, "rm", "-q", f"{STUDY}/REPORT.html")
    git(sub, "commit", "-q", "-m", "no page")
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    lead = body.split('<div class="lead done', 1)[1].split("</div>", 1)[0]
    assert "/study/report.html" not in lead
    assert '/REPORT.md">' in lead and '/figures">' in lead


# --- sixth look: a stop that the person has acted on is not said again --------------------------


def test_a_stop_at_an_action_of_the_person_is_not_said_once_that_action_is_done(
    tmp_path,
):
    flow, _ = sealed(tmp_path)
    said = "Gate stopped at: rate the survivors."
    with served(flow) as (server, web):
        # the chain stopped at an action that is not the next one any more
        server.app.ended = chain.Ended(parts.GATE, said, False, "done-since", "x.")
        gone = web.get("/study").body
        # a failure is said until a new chain ends
        server.app.ended = chain.Ended(parts.GATE, said, True, "done-since", "x.")
        kept = web.get("/study").body
    assert said not in gone and said in kept
