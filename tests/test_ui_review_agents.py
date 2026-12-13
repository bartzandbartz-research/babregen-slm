# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: the agent
commands of the coding.

A test whose name starts with ``test_finding_`` states what would be right and FAILS today;
the others hold. Everything is a FIXTURE; the agent is a line of Python, never a model.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from babregen.spec import toml_string
from coding_project import RUN_NAME
from conftest import git
from ui_client import running
from ui_review_helpers import sub_coding
from ui_review_walk import (
    Browser,
    address_of,
    export_coding,
    give,
    press,
    text,
    wait_job,
)

from babregen_slm.ui import agents

pytestmark = pytest.mark.regen


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    home = tmp_path / "config-home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


@pytest.fixture
def made(tmp_path):
    project = sub_coding(tmp_path)
    git(project.root, "add", "-A", ".")
    git(project.root, "commit", "-q", "-m", "the run")
    return project


@pytest.fixture
def web(made):
    with running(made.root) as server:
        server.app.store.runner.grace = 0.5
        who = Browser(server)
        who.login()
        yield who


def own_committed(web: Browser, made, tmp: Path) -> str:
    started = wait_job(
        web, web.post("/step/coding-start", {"runs": f"regen/runs/study/{RUN_NAME}"})
    )
    assert started.exit_class == "ok", started.summary
    made.where = made.root / started.files[0].rsplit("/", 1)[0]
    address = address_of(web, "coding")
    assert wait_job(web, press(web, address, "page")).exit_class == "ok"
    own = export_coding(made.where, "own", tmp / "own.toml")
    assert wait_job(web, give(web, address, own)).exit_class == "ok"
    assert wait_job(web, press(web, address, "commit")).exit_class == "ok"
    return address


def configure(
    made, argv: list[str], timeout: int = 60, role: str = "coding-propose"
) -> None:
    words = ", ".join(toml_string(a) for a in argv)
    (made.root / "regen" / "agents.toml").write_text(
        f'format = 1\n\n[[agent]]\nrole = "{role}"\nargv = [{words}]\ntimeout_s = {timeout}\n',
        encoding="utf-8",
    )


def approve(made) -> int:
    return agents.approve(
        made.root, ask=lambda _q: "y", out=lambda _l: None, is_terminal=lambda: True
    )


# -- finding R4-8: `python` of a virtual environment becomes the interpreter behind it ------------


def test_an_agent_command_runs_the_program_that_the_terminal_would_run(
    web, made, tmp_path, monkeypatch
):
    """`resolve_program` follows symbolic links, and the resolved path is what runs. The
    `python` of a virtual environment is a link to the interpreter that the environment was
    made from; started by its real path, that interpreter does not know the environment. A
    command that starts with `python` (or `.venv/bin/python`) and works in the terminal that
    started the server therefore fails on the button, and its output is hidden."""
    bin_dir = str(Path(sys.executable).parent)
    monkeypatch.setenv("PATH", bin_dir + os.pathsep + os.environ.get("PATH", ""))
    line = ["python", "-c", "import babregen"]
    assert Path(sys.executable).is_symlink(), "this test needs a virtual environment"
    in_terminal = subprocess.run(line, cwd=made.root, check=False)
    assert in_terminal.returncode == 0  # the command works where the server was started
    address = own_committed(web, made, tmp_path)
    configure(made, line)
    assert approve(made) == 1
    job = wait_job(web, press(web, address, "agent"))
    log = Path(web.server.app.project.state_dir) / "jobs" / job.id / "stderr.log"
    assert job.exit_class == "ok", (
        f"state {job.exit_class}; it ran {job.argv[0]}, the terminal runs "
        f"{bin_dir}/python; the hidden log ends: {log.read_text().strip()[-60:]}"
    )


# -- finding R4-9: an agent that fails leaves no reason and no place to look ----------------------


def test_an_agent_that_fails_says_where_its_output_is(web, made, tmp_path):
    """The output of an agent is hidden because it can hold the proposal, also when the agent
    fails before it wrote one. The job page then shows "exit code 2" and that the output "is
    shown after the coding is complete". With an agent that fails the coding does not get
    there. No page names the log files or another way to learn the reason."""
    address = own_committed(web, made, tmp_path)
    # the command line is shown on the pages, so the marker is put together by the agent
    code = "import sys; print('WHY-IT' + '-FAILED', file=sys.stderr); sys.exit(2)"
    configure(made, [sys.executable, "-c", code])
    assert approve(made) == 1
    job = wait_job(web, press(web, address, "agent"))
    assert job.exit_class == "failed" and job.summary == "exit code 2"
    logs = Path(web.server.app.project.state_dir) / "jobs" / job.id
    assert (
        "WHY-IT-FAILED" in (logs / "stderr.log").read_text()
    )  # the reason exists on disk
    shown = text(web.get(f"/jobs/{job.id}").body) + text(web.get(address).body)
    assert "WHY-IT-FAILED" not in shown  # hidden, as decided
    assert "stderr.log" in shown or "terminal" in shown, (
        "nothing says where the reason is: "
        + text(web.get(f"/jobs/{job.id}").body)[-420:]
    )


def test_an_agent_that_ends_with_exit_code_1_has_failed(web, made, tmp_path):
    """Exit code 1 is the code of a Python program that ends with an exception, and of
    `sys.exit("a message")`. For a command of babregen it means a result (survivors, a
    rejected candidate), and the runner reads the code of an agent by the same table: an agent
    that crashed is shown with the state `result` and the summary "the coding-propose agent
    ended", as if it had done its work."""
    address = own_committed(web, made, tmp_path)
    configure(
        made, [sys.executable, "-c", "raise RuntimeError('the model server is down')"]
    )
    assert approve(made) == 1
    job = wait_job(web, press(web, address, "agent"))
    assert (job.exit_class, job.summary) == ("failed", "exit code 1"), (
        job.exit_class,
        job.summary,
    )


# -- sound ------------------------------------------------------------------------------------------


def test_an_agent_runs_in_the_project_root_with_the_environment_of_the_server(
    web, made, tmp_path, monkeypatch
):
    """The working directory is the project root, the environment is that of the server (a
    variable set before the press is seen), `{brief}` and `{target}` are paths below the
    project, and standard input is closed."""
    monkeypatch.setenv("R4_MARK", "from-the-server")
    out = tmp_path / "seen.txt"
    code = (
        "import os, sys; open(sys.argv[1], 'w').write('|'.join([os.getcwd(), "
        "os.environ.get('R4_MARK', ''), sys.argv[2], sys.argv[3], repr(sys.stdin.read())]))"
    )
    address = own_committed(web, made, tmp_path)
    configure(made, [sys.executable, "-c", code, str(out), "{brief}", "{target}"])
    assert approve(made) == 1
    job = wait_job(web, press(web, address, "agent"))
    assert job.exit_class == "ok", job.summary
    rel = made.where.relative_to(made.root).as_posix()
    cwd, mark, brief, target, stdin = out.read_text().split("|")
    assert Path(cwd).resolve() == made.root.resolve()
    assert (mark, brief, target, stdin) == (
        "from-the-server",
        f"{rel}/BRIEF.md",
        f"{rel}/proposals",
        "''",
    )


def test_one_agent_runs_at_a_time_and_no_step_writes_beside_it(web, made, tmp_path):
    """While an agent runs, a second press, the page button and an intake answer 409 and
    start nothing; the page of the coding links the job that runs."""
    address = own_committed(web, made, tmp_path)
    configure(made, [sys.executable, "-c", "import time; time.sleep(4)"], timeout=30)
    assert approve(made) == 1
    page = web.get(address).body
    first = press(web, address, "agent", page)
    assert first.status == 303
    second = press(web, address, "agent", page)
    assert second.status == 409 and "a long job is running" in second.body
    taken = give(web, address, b"x = 1\n")
    assert taken.status == 409
    assert "An agent runs:" in web.get(address).body
    job = wait_job(web, first)
    assert job.exit_class == "ok"
    kinds = [j.kind for j in web.server.app.store.all()]
    assert kinds.count("agent") == 1


def test_what_an_approval_is_bound_to(made, tmp_path):
    """The approval holds for one command of one role in one project: a changed argument, a
    changed time limit, another role or another project root needs a new one; a comment in
    the file or another entry does not."""
    script = made.root / "regen" / "agent.py"
    script.write_text("print('x')\n")
    line = [sys.executable, "regen/agent.py", "{brief}"]
    configure(made, line)
    assert approve(made) == 1
    agent = agents.find(made.root, "coding-propose")
    assert agents.is_approved(made.root, agent)
    path = agents.agents_path(made.root)
    path.write_text(path.read_text() + "# a comment\n")
    assert agents.is_approved(made.root, agents.find(made.root, "coding-propose"))
    configure(made, line, timeout=61)
    assert not agents.is_approved(made.root, agents.find(made.root, "coding-propose"))
    configure(made, [*line, "--more"])
    assert not agents.is_approved(made.root, agents.find(made.root, "coding-propose"))
    configure(made, line, role="coding-check")
    assert not agents.is_approved(made.root, agents.find(made.root, "coding-check"))
    configure(made, line)
    assert agents.is_approved(made.root, agents.find(made.root, "coding-propose"))
    script.write_text("print('y')\n")  # a file of the project that the command names
    assert not agents.is_approved(made.root, agents.find(made.root, "coding-propose"))
    script.write_text("print('x')\n")
    moved = tmp_path / "moved"
    made.root.rename(moved)
    assert not agents.is_approved(moved, agents.find(moved, "coding-propose"))


def test_an_agent_that_runs_too_long_leaves_the_page_with_its_button(
    web, made, tmp_path
):
    """After the time limit the job says why it was stopped, the page of the coding still
    offers the agent, and a partial output is left as it is."""
    address = own_committed(web, made, tmp_path)
    code = (
        "import sys, time; open(sys.argv[1] + '/partial.txt', 'w').write('half'); "
        "time.sleep(30)"
    )
    configure(made, [sys.executable, "-c", code, "{target}"], timeout=1)
    assert approve(made) == 1
    started = time.monotonic()
    job = wait_job(web, press(web, address, "agent"))
    assert job.summary == "stopped after 1 seconds: the time limit"
    assert time.monotonic() - started < 15
    assert (made.where / "proposals" / "partial.txt").read_text() == "half"
    page = web.get(address).body
    assert "Run the proposing agent" in page


def test_a_program_that_vanishes_before_the_start_is_refused_in_words(
    web, made, tmp_path, monkeypatch
):
    """The program was there at the check and is gone at the start: the page says so, and
    nothing runs under the name of the word ``None``."""
    address = own_committed(web, made, tmp_path)
    configure(made, [sys.executable, "-c", "pass"])
    assert approve(made) == 1
    page = web.get(address).body  # the button is there: the approval holds
    gone: list[int] = []
    real_state, real_found = agents.approval_state, agents.program_as_found

    def state_then_vanish(root, agent):
        found = real_state(root, agent)  # checked while the program is still there
        gone.append(1)
        return found

    monkeypatch.setattr(agents, "approval_state", state_then_vanish)
    monkeypatch.setattr(
        agents,
        "program_as_found",
        lambda root, name: None if gone else real_found(root, name),
    )
    reply = press(web, address, "agent", page)
    said = text(reply.body)
    assert reply.status in (400, 403), reply.status
    assert "cannot be found" in said and "None" not in said
    assert web.server.app.store.runner.running() is None
