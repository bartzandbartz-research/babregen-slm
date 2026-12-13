# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""How a long job of the interface ends when its command does not end with a result.

The commands run for real against ``FakeServer``: a run that is cancelled, a run that is
aborted, a command that crashes, a run that ends while no server watches it, and the page
of a job that was stopped. The two servers that run as processes use the ports 8821 and
8822.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import time
import tomllib
from html import unescape
from types import SimpleNamespace

import pytest
from babregen import load_spec, studyplan
from babregen.study import read_study
from conftest import GOOD_CALC, git
from fake_server import FakeServer, fenced
from machine_file import write_machine
from ui_client import Client, running
from ui_longhelp import UNIT, finish, job_id, run_toml

from babregen_slm.ui import config, routes
from babregen_slm.ui.jobs import JobStore, Outcome
from babregen_slm.ui.project import Project

needs_lsof = pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof missing")

STUDY = "regen/runs/study"
RUN = f"{STUDY}/core.calc-seed1-try1"


def start_job(browser, step: str, fields: dict):
    """Preview, then the Start button, as the browser does; the reply of the start."""
    reply = browser.post(f"/step/{step}", {**fields, "phase": "preview"})
    assert reply.status == 303, reply.body
    page = browser.get(reply.headers["location"]).body
    form = re.search(
        rf'<form method="post" action="/step/{step}">(.*?)</form>', page, re.DOTALL
    ).group(1)
    posted = {
        name: unescape(value)
        for name, value in re.findall(r'name="([a-z0-9_]+)" value="([^"]*)"', form)
    }
    posted.pop("token")
    return browser.post(f"/step/{step}", posted)


def text(page: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page.split("<main")[1]))


def study(sub, endpoint: str) -> None:
    """The freeze of a study: the endpoint of the machine, the protocol, the directory and
    the plan with its generator."""
    local = config.LocalOptions(endpoint)
    write_machine(Project.open(sub).state_dir, config.MachineConfig(None, local))
    made = studyplan.Generator("fake-model", "ab" * 32, 32768, "qwen4", "off")
    studyplan.write_ui(
        sub,
        studyplan.UiConfig(
            protocol="why-add", study="study", plan=studyplan.StudyPlan(generator=made)
        ),
    )
    run_toml(sub / STUDY / "canary", protocol="canary")  # a run needs a canary
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "protocol")


def slow_model(seconds: float) -> dict:
    slow = {"text": fenced(GOOD_CALC), "finish_reason": "stop", "delay": seconds}
    return {"generate": [slow], "report": ["1. nothing"], "canary": ["no tools"]}


def asked(server, seconds: float = 120) -> None:
    end = time.monotonic() + seconds
    while not server.requests and time.monotonic() < end:
        time.sleep(0.05)
    assert server.requests, "the model was not asked"


@pytest.mark.slow
@needs_lsof
def test_a_cancelled_run_leaves_the_record_that_ctrl_c_leaves(browser, sub):
    """Ctrl-C in a terminal ends ``babregen local`` with ``status = "aborted"`` and the
    class ``interrupted``. The cancel button sends the same signal, so the run has its
    record: the page Study and the report count a first try, and the job says so."""
    with FakeServer(slow_model(60)) as server:
        study(sub, server.url)
        job = job_id(start_job(browser, "local", {"unit": UNIT, "seed": "1"}))
        asked(server)
        assert browser.post(f"/jobs/{job}/cancel", {}).status == 303
        done = finish(browser, job)
        page = browser.get(f"/jobs/{job}").body
        overview = text(browser.get("/study").body)
    record = tomllib.loads((sub / RUN / "run.toml").read_text())
    assert (record["status"], record["abort_class"]) == ("aborted", "interrupted")
    assert (done.exit_class, done.summary) == (
        "cancelled",
        "cancelled by the person, recorded as aborted: interrupted",
    )
    assert f"{RUN}/run.toml" in done.files
    (run,) = read_study(load_spec(sub), sub / STUDY).runs
    assert run["status"] == "aborted"
    assert "core.calc-seed1-try1" in overview
    assert "aborted" in text(page) and "/step/local?" in page


@pytest.mark.slow
@needs_lsof
def test_the_summary_of_an_aborted_run_is_its_abort_class(browser, sub):
    """The exit code 2 of an aborted run fails the job. Its summary is what ``run.toml``
    records, not the last line of the log, and the page names the next action."""
    replies = {"generate": [{"reset": True}], "report": ["1."], "canary": ["no"]}
    with FakeServer(replies) as server:
        study(sub, server.url)
        reply = start_job(browser, "local", {"unit": UNIT, "seed": "1"})
        done = finish(browser, job_id(reply), 300)
    assert (done.exit_class, done.summary) == ("failed", "aborted: network")
    page = browser.get(f"/jobs/{done.id}").body
    assert "which is no verdict on the model" in page
    again = re.search(r'href="(/step/local\?[^"]+)"', page).group(1)
    form = browser.get(unescape(again)).body
    assert re.search(rf'<option value="{UNIT}" selected', form)
    assert re.search(r'<input type="number" name="seed"[^>]* value="1">', form)


@pytest.mark.slow
def test_a_command_that_crashes_has_failed_and_is_no_result(browser, sub):
    """``rescore`` cannot read the candidate of the second run, as with a failing disk,
    and ends with a traceback. The job has failed with the exception as its summary; it
    is not the result "at least one run differs"."""
    study(sub, "http://127.0.0.1:9")
    place = sub / STUDY / "controls" / "candidates"
    place.mkdir(parents=True)
    (place / "calc-positive.py").write_text(GOOD_CALC)
    name = f"{STUDY}/controls/candidates/calc-positive.py"
    fields = {"unit": UNIT, "candidate": name, "base": "HEAD"}
    first = finish(browser, job_id(start_job(browser, "score", fields)))
    assert first.summary == "accepted"
    for seed in (1, 2):  # two runs, made from the scored control
        run = sub / STUDY / f"core.calc-seed{seed}-try1"
        shutil.copytree(sub / STUDY / "controls" / "calc-positive", run)
        record = (run / "run.toml").read_text()
        (run / "run.toml").write_text(
            record.replace('protocol = "score"', 'protocol = "why-add"')
        )
    broken = sub / STUDY / "core.calc-seed2-try1" / "calc-1.py"
    broken.chmod(0)
    try:
        done = finish(browser, job_id(start_job(browser, "rescore", {})), 300)
    finally:
        broken.chmod(0o644)
    log = browser.server.app.store.runner.tail(done.id)
    assert "PermissionError" in log and 'File "' in log  # a traceback, no refusal
    assert done.exit_class == "failed", (done.exit_class, done.summary)
    assert done.summary.startswith("the command crashed: PermissionError")
    assert "/step/rescore" in browser.get(f"/jobs/{done.id}").body


def test_the_module_entry_point_ends_a_crash_with_a_code_of_its_own(tmp_path):
    """Exit code 1 is an answer of a command. A traceback has the code 70."""
    code = (
        "import runpy, sys\n"
        "import babregen.cli as cli\n"
        "def crash(argv=None):\n"
        "    raise RuntimeError('boom')\n"
        "cli.main = crash\n"
        "sys.argv = ['babregen']\n"
        "runpy.run_module('babregen', run_name='__main__')\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 70 and "RuntimeError: boom" in done.stderr
    usage = subprocess.run(
        [sys.executable, "-m", "babregen", "no-such-command"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert usage.returncode == 2  # an argument error keeps its code


def serve(sub, port: int):
    """``babregen-slm start`` as a process of its own, and a browser that is logged in."""
    process = subprocess.Popen(
        [sys.executable, "-u", "-m", "babregen_slm", "--root", str(sub), "start"]
        + ["--no-browser", "--port", str(port)],
        cwd=sub,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    url, seen = "", []
    for _ in range(50):
        line = process.stdout.readline()
        seen.append(line)
        if "open http" in line:
            url = line.split("open ")[1].split()[0]
        if "serving" in line or not line:
            break
    if not url:
        process.kill()
        process.wait()
        raise RuntimeError("".join(seen).strip())
    stub = SimpleNamespace(origin=f"http://127.0.0.1:{port}", port=port, launch_url=url)
    browser = Client(stub)
    browser.login()
    return process, browser


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.slow
@needs_lsof
def test_a_run_that_ended_without_a_server_shows_its_result(sub):
    """The server is killed while a run goes on. The command has a session of its own
    and runs to its end. The next start shows the result of the run on the page of the
    job and does not call it interrupted."""
    job, pid, process = "", 0, None
    with FakeServer(slow_model(4)) as server:
        study(sub, server.url)
        process, browser = serve(sub, 8821)
        try:
            job = job_id(start_job(browser, "local", {"unit": UNIT, "seed": "1"}))
            asked(server)
            state = Project.open(sub).state_dir
            record = (state / "jobs" / job / "job.toml").read_text()
            pid = int(re.search(r"pid = (\d+)", record).group(1))
        finally:
            process.kill()  # no cleanup, as when the machine takes the process away
            process.wait()
        try:
            end = time.monotonic() + 120
            while alive(pid) and time.monotonic() < end:
                time.sleep(0.2)
        finally:
            if alive(pid):
                os.kill(pid, signal.SIGKILL)
        assert (sub / RUN / "run.toml").is_file()  # the command ended its run
    process, browser = serve(sub, 8822)
    try:
        page = text(browser.get(f"/jobs/{job}").body)
        listed = text(browser.get("/jobs").body)
    finally:
        process.send_signal(signal.SIGINT)
        process.wait(30)
    assert "summary accepted (the command ended while no server ran)" in page
    assert "did not see its exit code" in page and "Final module" in page
    assert "interrupted" not in listed


SLEEP = "import time; time.sleep(600)"


def test_the_page_of_a_stopped_job_names_the_next_action(git_repo):
    """The page of a job that was stopped with its server says that nothing is taken back
    and links the form of the same step, filled with the values of the job."""
    studyplan.write_ui(git_repo, studyplan.UiConfig())
    store = JobStore(Project.open(git_repo).state_dir)
    store.runner.grace = 0.5
    job = store.runner.start(
        "local", "local: a run",
        {"unit": UNIT, "seed": 3, "canary": True, "phase": "start"},
        [sys.executable, "-c", SLEEP], git_repo, lambda code: Outcome("ok", "done"),
    )  # fmt: skip
    store.runner.stop()
    with running(git_repo) as srv:
        browser = Client(srv)
        browser.login()
        page = browser.get(f"/jobs/{job.id}").body
        done = srv.app.store.run("check", "A check", {}, Outcome)
        fine = browser.get(f"/jobs/{done.id}").body
    assert "interrupted: the server stopped" in page
    assert routes.NOT_ENDED in unescape(page)
    after = unescape(page.split("<h2>Next</h2>")[1])
    assert 'href="/step/local?unit=samplepkg.core.calc&seed=3&canary=on"' in after
    assert "Start this step again" in after
    # a job that ended with a result has no such link
    assert "Start this step again" not in fine and routes.NOT_ENDED not in unescape(
        fine
    )
