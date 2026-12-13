# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The server is stopped while a long job runs, and a second start meets a running server.

Each test runs ``babregen_slm.ui.serve`` in a process of its own, with a long job (``sleep``)
that is started as soon as the server is bound, and sends that process a signal. The
tests come from the deep check of the browser path of 2026-12-05.
"""

from __future__ import annotations

import http.client
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from babregen._tools import ConfigurationError
from ui_client import running

from babregen_slm import ui
from babregen_slm.ui.project import Project

pytestmark = pytest.mark.regen


SERVE = """
import sys, time
from pathlib import Path
from babregen_slm import ui
from babregen_slm.ui.jobs import Outcome

root = Path(sys.argv[1])
child = sys.argv[2]

def ready(server):
    job = server.app.store.runner.start(
        "local", "A long job", {"unit": "x"}, [sys.executable, "-c", child], root,
        lambda code: Outcome("ok", "done"),
    )
    print("job", job.id, job.pid, flush=True)

ui.serve(root, 0, open_browser=False, ready=ready)
print("returned", flush=True)
"""

SLEEP = "import time; time.sleep(600)"
DEAF = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(600)"


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def wait_gone(pid: int, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not alive(pid):
            return True
        time.sleep(0.05)
    return False


class Served:
    """``serve`` in a process of its own, with a long job."""

    def __init__(self, root: Path, child: str = SLEEP) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-c", SERVE, str(root), child],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,  # a terminal of its own, as far as signals go
        )
        assert self.process.stdout is not None
        lines = []
        for line in self.process.stdout:
            lines.append(line)
            if line.startswith("job "):
                break
        self.printed = "".join(lines)
        _word, self.job_id, pid = lines[-1].split()
        self.job_pid = int(pid)

    def signal(self, number: int) -> None:
        os.kill(self.process.pid, number)

    def end(self, seconds: float = 30) -> tuple[int, str, str]:
        out, err = self.process.communicate(timeout=seconds)
        return self.process.returncode, self.printed + out, err

    def cleanup(self) -> None:
        for pid in (self.process.pid, self.job_pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        if self.process.poll() is None:
            self.process.wait(10)


@pytest.fixture
def served(git_repo):
    made: list[Served] = []

    def make(child: str = SLEEP) -> Served:
        made.append(Served(git_repo, child))
        return made[-1]

    yield make
    for one in made:
        one.cleanup()


def record(root: Path, job_id: str) -> str:
    return (Project.open(root).state_dir / "jobs" / job_id / "job.toml").read_text()


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_ctrl_c_and_sigterm_stop_the_job_and_record_it(git_repo, served, number):
    """Sound: the job is stopped, recorded as interrupted, and the server ends with 0."""
    run = served()
    run.signal(number)
    code, out, err = run.end()
    assert code == 0 and "returned" in out, (code, out, err)
    assert wait_gone(run.job_pid, 5)
    text = record(git_repo, run.job_id)
    assert 'exit_class = "interrupted"' in text
    assert "interrupted: the server stopped" in text
    assert not (Project.open(git_repo).state_dir / "launch.html").exists()


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_the_stopped_server_says_that_it_stopped_a_job(git_repo, served, number):
    """The terminal after Ctrl-C while a job ran names the job that was stopped, because
    the stop of a run of a study has a cost."""
    run = served()
    run.signal(number)
    _code, out, err = run.end()
    assert f"the job {run.job_id} was stopped" in err, repr(out + err)
    assert "recorded as interrupted" in err


def test_a_closed_terminal_stops_the_job_like_ctrl_c(git_repo, served):
    """The window of the terminal is closed: the server gets SIGHUP. Its long job leads
    a session of its own and would run on with nobody who waits for it, limits it or
    records it, so the server stops as it does for SIGTERM."""
    run = served()
    run.signal(signal.SIGHUP)
    code, _out, _err = run.end()
    gone = wait_gone(run.job_pid, 8)
    text = record(git_repo, run.job_id)
    assert gone, f"the server ended with {code}; the job {run.job_pid} runs on"
    assert 'exit_class = "interrupted"' in text


@pytest.mark.slow
def test_a_second_ctrl_c_does_not_leave_a_job_behind(git_repo, served):
    """The command does not end on the first signal (it ignores SIGTERM), the server
    waits for the grace, and the person presses Ctrl-C again. The job is still killed
    and recorded, and the server ends without a traceback."""
    run = served(DEAF)
    run.signal(signal.SIGINT)
    time.sleep(1.0)
    run.signal(signal.SIGINT)
    code, _out, err = run.end()
    gone = wait_gone(run.job_pid, 8)
    text = record(git_repo, run.job_id)
    state = text.split("exit_class = ")[1].split("\n")[0]
    found = {
        "exit code": code,
        "traceback": "Traceback" in err,
        "job is gone": gone,
        "record": state,
        "launch file left": (Project.open(git_repo).state_dir / "launch.html").exists(),
    }
    assert found == {
        "exit code": 0,
        "traceback": False,
        "job is gone": True,
        "record": '"interrupted"',
        "launch file left": False,
    }


def test_a_second_start_gets_a_new_address_of_the_running_server(git_repo, served):
    """The browser lost its cookie while a long job runs. A second ``babregen-slm start`` does
    not start a server and does not refuse: it prints a new one-time address of the
    running server, which keeps its job."""
    run = served()
    second = subprocess.run(
        [
            sys.executable,
            "-m",
            "babregen_slm",
            "--root",
            str(git_repo),
            "start",
            "--no-browser",
        ],
        capture_output=True,
        check=False,
        text=True,
        timeout=30,
    )
    assert second.returncode == 0, second.stderr
    assert "runs already" in second.stdout and "keeps running" in second.stdout
    address = re.search(
        r"open (http://127\.0\.0\.1:(\d+)(/launch\?token=\S+))", second.stdout
    )
    assert address is not None, second.stdout
    connection = http.client.HTTPConnection(
        "127.0.0.1", int(address.group(2)), timeout=5
    )
    try:
        connection.request("GET", address.group(3))
        reply = connection.getresponse()
        assert reply.status == 303 and "SameSite=Lax" in reply.headers["Set-Cookie"]
    finally:
        connection.close()
    assert alive(run.job_pid), "the job of the running server was stopped"
    assert 'exit_class = "running"' in record(git_repo, run.job_id)


def test_a_server_that_does_not_say_renews_is_not_signalled(git_repo):
    """A server of an older version would be ended by the signal. The second start asks
    only a server whose lock file says that it answers; otherwise it refuses as before
    and names the process."""
    with running(git_repo) as first:
        lock = (Project.open(git_repo).state_dir / "server.lock").read_text().split()
        assert lock[2:] == []  # a server in a thread installs no handler and says so
        with pytest.raises(ConfigurationError, match="already runs") as refused:
            ui.serve(git_repo, 0, open_browser=False)
        assert str(os.getpid()) in str(refused.value)
        assert first.launch_url is not None  # nothing was asked of it
