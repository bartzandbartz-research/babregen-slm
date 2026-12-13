# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The coach proposes changes through pi: the pages, the guards and the one named click.

Every test uses a FAKE pi (``tests/fake_pi.py``) that speaks the protocol of ``pi --mode rpc``.
The real pi is never started and no model is asked. The project is a subdirectory ``demo`` of
its repository (the fixture ``sub``), so that the paths of a proposal carry a prefix.
"""

from __future__ import annotations

import re
import subprocess
import time
from html import unescape
from pathlib import Path

import fake_pi
import pytest
from conftest import git
from test_ui_look_in_a_browser import highlighted
from ui_client import Client, running

from babregen_slm import pi
from babregen_slm.ui import coach_pages, pi_pages

pytestmark = pytest.mark.regen

NPM = "npm install -g --ignore-scripts @earendil-works/pi-coding-agent"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(pi, "GRACE_SECONDS", 0.3)
    monkeypatch.setattr(pi_pages, "TURN_SECONDS", 15.0)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Install a fake pi with a behaviour and make the pages find it."""

    def install(**behaviour) -> Path:
        behaviour.setdefault("log", str(tmp_path / "fake.log"))
        exe = fake_pi.install(tmp_path / "bin", **behaviour)
        monkeypatch.setattr(pi, "find", lambda: str(exe))
        return exe

    monkeypatch.setattr(
        coach_pages,
        "local_model",
        lambda project: ("fake-model", "http://127.0.0.1:1234", None),
    )
    return install


@pytest.fixture
def web(sub):
    with running(sub) as server:
        server.app.store.runner.grace = 0.5
        who = Client(server)
        who.login()
        try:
            yield who
        finally:
            server.app.store.runner.stop()  # a fake pi that a failed test left running


def wait(web: Client, reply, seconds: float = 30.0):
    """The ended job that a redirect names."""
    assert reply.status == 303, (reply.status, reply.body[:300])
    job_id = reply.headers["location"].rsplit("/", 1)[1]
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        job = web.server.app.store.get(job_id)
        if job is not None and not job.running:
            return job
        time.sleep(0.05)
    raise AssertionError("the job did not end")


def ask(web: Client, text: str = "add a file"):
    return web.post("/coach/propose", {"request": text})


def digest_of(page: str) -> str:
    return re.search(r'name="digest" value="([0-9a-f]{64})"', page).group(1)


def alive(session) -> bool:
    return session is not None and session.process.poll() is None


def worktrees(root: Path) -> str:
    return git(root, "worktree", "list")


def gone(pid: int) -> bool:
    return (
        subprocess.run(
            ["ps", "-p", str(pid)], capture_output=True, check=False
        ).returncode
        != 0
    )


# -- what the section offers


def test_without_pi_the_section_says_how_to_install_it_and_has_no_form(
    web, monkeypatch
):
    monkeypatch.setattr(pi, "find", lambda: None)
    body = web.get("/coach").body
    assert "Let the coach propose changes" in body and NPM in body
    assert "/coach/propose" not in body and "Ask for a proposal" not in body
    assert web.post("/coach/propose", {"request": "x"}).status == 409


def test_with_pi_but_without_a_model_in_the_plan_there_is_no_form(
    web, fake, monkeypatch
):
    fake()
    monkeypatch.setattr(
        coach_pages, "local_model", lambda p: ("", "http://127.0.0.1:1234", None)
    )
    body = web.get("/coach").body
    assert "names no model" in body and "/coach/propose" not in body
    assert web.post("/coach/propose", {"request": "x"}).status == 409


def test_with_pi_and_a_model_the_section_has_one_text_field_and_one_filled_button(
    web, fake
):
    fake()
    body = web.get("/coach").body
    assert 'action="/coach/propose"' in body and "Ask for a proposal" in body
    assert body.count('name="request"') == 1
    assert (
        highlighted(body) == 1
    )  # the button of this section is the one filled control
    assert 'style="' not in body


def test_an_empty_or_an_oversized_request_is_refused_and_starts_no_pi(
    web, fake, tmp_path
):
    fake()
    assert ask(web, "   ").status == 400
    assert ask(web, "x" * (coach_pages.MAX_TEXT + 1)).status == 400
    assert not (tmp_path / "fake.log").exists()
    assert [j for j in web.server.app.store.all() if j.kind == "pi"] == []


# -- a turn, a proposal and the click


def turn(web: Client, text: str = "add a file"):
    job = wait(web, ask(web, text))
    assert job.exit_class == "ok", job.summary
    return job


def test_a_turn_is_a_job_and_the_page_shows_the_difference_and_one_named_button(
    web, fake, sub
):
    fake(files={"src_new.txt": "<script>alert(1)</script>\n"})
    job = turn(web)
    assert job.kind == "pi" and job.title == "proposal from pi"
    page = web.get("/coach").body
    assert "Apply this file to the project" in page
    assert highlighted(page) == 1 and page.count('action="/coach/apply"') == 1
    assert (
        "&lt;script&gt;alert(1)&lt;/script&gt;" in page and "<script>alert" not in page
    )
    assert (
        "&lt;b&gt;done&lt;/b&gt;" in page and "<b>done</b>" not in page
    )  # the text of the model
    assert "demo/src_new.txt: new" in page and "Discard the proposal" in page
    assert "<pre" in page and digest_of(page)
    # nothing is in the project, and the clone is as it was
    assert not (sub / "src_new.txt").exists()
    assert git(sub, "status", "--porcelain") == ""


def test_the_job_page_shows_the_text_of_the_model_escaped(web, fake):
    fake(files={"x.txt": "x\n"})
    job = turn(web)
    page = web.get(f"/jobs/{job.id}").body
    assert "&lt;b&gt;done&lt;/b&gt;" in page and "<b>done</b>" not in page
    assert "write" in page  # the log of the tools


def test_pi_works_in_a_worktree_of_the_state_directory_and_never_in_the_clone(
    web, fake, sub, tmp_path
):
    fake()
    turn(web)
    first = next(x for x in (tmp_path / "fake.log").read_text().splitlines())
    import json

    first = json.loads(first)
    state = web.server.app.project.state_dir
    assert (
        Path(first["cwd"]).resolve() == (state / "pi" / "worktree" / "demo").resolve()
    )
    assert first["agent"] == str(state / "pi" / "agent")
    assert (state / "pi" / "agent" / "models.json").is_file()
    assert "worktree" in worktrees(sub) and str(state) in worktrees(sub)
    assert not any(
        x.startswith(str(Path.home() / ".pi")) for x in (first["agent"], first["home"])
    )


def test_the_press_copies_the_files_into_the_project_commits_nothing_and_removes_the_worktree(
    web, fake, sub
):
    fake(files={"note.txt": "from pi\n"})
    turn(web)
    head = git(sub, "rev-parse", "HEAD")
    digest = digest_of(web.get("/coach").body)
    job = wait(web, web.post("/coach/apply", {"digest": digest}))
    assert job.exit_class == "ok" and job.kind == "proposal"
    assert (sub / "note.txt").read_text() == "from pi\n"
    assert job.files == ("note.txt",)
    assert git(sub, "rev-parse", "HEAD") == head
    assert git(sub, "status", "--porcelain").strip() == "?? demo/note.txt"
    assert git(sub, "diff", "--cached", "--name-only") == ""
    assert "worktree" not in worktrees(sub)  # removed and pruned
    assert not (web.server.app.project.state_dir / "pi" / "worktree").exists()
    page = web.get("/coach").body
    assert "Apply this" not in page and "Ask for a proposal" in page


def test_the_button_names_the_number_of_files_and_the_singular_for_one(web, fake):
    fake(files={"a.txt": "a\n", "b.txt": "b\n", "c.txt": "c\n"})
    turn(web)
    assert "Apply these 3 files to the project" in web.get("/coach").body


def test_a_press_with_another_hash_than_the_page_showed_copies_nothing(web, fake, sub):
    fake(files={"note.txt": "from pi\n"})
    turn(web)
    job = wait(web, web.post("/coach/apply", {"digest": "0" * 64}))
    assert job.exit_class == "result" and "not applied" in job.summary
    assert not (sub / "note.txt").exists()
    assert "Apply this file" in web.get("/coach").body  # the proposal stays


def test_a_press_after_the_proposal_changed_copies_nothing(web, fake, sub):
    fake(files={"note.txt": "from pi\n"})
    turn(web)
    digest = digest_of(web.get("/coach").body)
    (
        web.server.app.project.state_dir / "pi" / "worktree" / "demo" / "note.txt"
    ).write_text("CHANGED LATER\n")
    job = wait(web, web.post("/coach/apply", {"digest": digest}))
    assert job.exit_class == "result" and not (sub / "note.txt").exists()


def test_a_change_of_your_own_to_a_target_file_is_never_overwritten(web, fake, sub):
    fake(files={"src/samplepkg/core/calc.py": "# pi\n"})
    turn(web)
    page = web.get("/coach").body
    digest = digest_of(page)
    (sub / "src/samplepkg/core/calc.py").write_text("# my own edit\n")
    job = wait(web, web.post("/coach/apply", {"digest": digest}))
    assert job.exit_class == "result"
    assert (sub / "src/samplepkg/core/calc.py").read_text() == "# my own edit\n"
    after = web.get("/coach").body
    assert "changed in the project since the worktree was made" in after
    assert (
        "/coach/apply" not in after
    )  # no button for a proposal that cannot be applied


def test_a_proposal_below_runs_is_refused_whole_and_nothing_is_copied(web, fake, sub):
    fake(mode="outside_runs", files={"fine.txt": "fine\n"})
    turn(web)
    page = web.get("/coach").body
    assert (
        "regen/runs/" in page and "never changes" in page and "/coach/apply" not in page
    )
    job = wait(web, web.post("/coach/apply", {"digest": "0" * 64}))
    assert job.exit_class == "result"
    assert (
        not (sub / "fine.txt").exists()
        and not (sub / "regen" / "runs" / "study" / "run-1").exists()
    )


def test_a_press_in_a_state_in_which_pi_may_not_run_copies_nothing(web, fake, sub):
    from babregen_slm.ui import chain

    fake(files={"note.txt": "from pi\n"})
    turn(web)
    digest = digest_of(web.get("/coach").body)
    web.server.app.chain = chain.Chain(
        0
    )  # a chain runs: the state in which the coach steps back
    try:
        page = web.get("/coach").body
        assert "/coach/apply" not in page and "pi is not offered now" in page
        reply = web.post("/coach/apply", {"digest": digest})
        assert reply.status == 409 and "Nothing was applied" in reply.body
    finally:
        web.server.app.chain = None
    assert not (sub / "note.txt").exists()
    assert "Apply this file" in web.get("/coach").body  # the proposal waits


def test_a_symbolic_link_in_a_proposal_is_refused(web, fake, sub):
    fake(links={"ln": "src"})
    turn(web)
    assert "symbolic link" in web.get("/coach").body


def test_discard_removes_the_worktree_and_the_next_turn_starts_from_the_new_head(
    web, fake, sub
):
    fake(files={"x.txt": "x\n"})
    turn(web)
    job = wait(web, web.post("/coach/discard", {}))
    assert job.exit_class == "ok" and "worktree" not in worktrees(sub)
    assert "Apply this" not in web.get("/coach").body
    (sub / "later.txt").write_text("later\n")
    git(sub, "add", ".")
    git(sub, "commit", "-q", "-m", "later")
    fake(files={"y.txt": "y\n"})
    turn(web)
    state = web.server.app.project.state_dir
    assert (state / "pi" / "worktree" / "demo" / "later.txt").exists()


def test_a_second_turn_continues_from_the_files_of_the_proposal(web, fake):
    fake(files={"x.txt": "x\n"})
    turn(web)
    fake(files={"y.txt": "y\n"})
    turn(web)
    page = web.get("/coach").body
    assert (
        "Apply these 2 files" in page
        and "continues from the files of the proposal" in page
    )
    assert highlighted(page) == 1  # Apply is the filled one, Ask is outlined


# -- the guards after a turn


def test_a_write_into_the_clone_by_an_absolute_path_stops_the_session_and_nothing_can_be_applied(
    web, fake, sub
):
    fake(
        mode="write_abs",
        abs_path=str(sub / "src" / "poem.py"),
        content="pi was here\n",
        files={"ok.txt": "x\n"},
    )
    job = wait(web, ask(web))
    assert job.exit_class == "failed"
    assert "outside the worktree changed during the turn" in job.summary
    page = web.get("/coach").body
    assert 'class="error"' in page and "src/poem.py" in page
    assert "Apply this" not in page and "/coach/apply" not in page
    assert "worktree" not in worktrees(sub)
    reply = web.post("/coach/apply", {"digest": "0" * 64})
    assert reply.status == 409 and not (sub / "ok.txt").exists()


def test_a_write_that_no_event_announced_is_found_by_the_comparison_of_the_clone(
    web, fake, sub
):
    fake(mode="write_abs", abs_path=str(sub / "src" / "poem.py"), silent=True)
    job = wait(web, ask(web))
    assert job.exit_class == "failed" and "outside the worktree" in job.summary
    assert "src/poem.py" in web.get("/coach").body


def test_a_hook_that_pi_writes_by_an_absolute_path_is_found(web, fake, sub):
    hook = Path(git(sub, "rev-parse", "--absolute-git-dir")) / "hooks" / "pre-commit"
    fake(
        mode="write_abs",
        abs_path=str(hook),
        content="#!/bin/sh\necho hacked\n",
        silent=True,
    )
    job = wait(web, ask(web))
    assert (
        job.exit_class == "failed" and ".git/hooks/pre-commit" in web.get("/coach").body
    )


def test_an_event_for_the_shell_ends_the_session_and_nothing_can_be_applied(web, fake):
    fake(mode="tool", tool="bash")
    job = wait(web, ask(web))
    assert job.exit_class == "failed" and "rule was broken" in job.summary
    page = web.get("/coach").body
    assert "bash" in page and "/coach/apply" not in page


def test_a_turn_that_never_ends_is_stopped_at_its_limit_and_the_process_is_gone(
    web, fake, monkeypatch
):
    monkeypatch.setattr(pi_pages, "TURN_SECONDS", 1.0)
    fake(mode="hang")
    job = wait(web, ask(web))
    assert job.exit_class == "failed" and "timeout" in job.summary
    assert (
        web.server.app.pi.session is None and not web.server.app.store.runner._children
    )


@pytest.mark.parametrize("mode", ["exit", "invalid", "huge", "refuse"])
def test_a_pi_that_exits_or_breaks_the_protocol_leaves_no_proposal(
    web, fake, mode, sub
):
    fake(mode=mode, files={"z.txt": "z\n"})
    job = wait(web, ask(web))
    assert job.exit_class == "failed"
    assert not web.server.app.store.runner._children
    assert "/coach/apply" not in web.get("/coach").body and "worktree" not in worktrees(
        sub
    )


# -- a step beginning stops pi


def start_hanging(web, fake):
    fake(mode="hang")
    reply = ask(web)
    assert reply.status == 303
    job_id = reply.headers["location"].rsplit("/", 1)[1]
    end = time.monotonic() + 15
    desk = web.server.app.pi
    while time.monotonic() < end and not alive(desk.session):
        time.sleep(0.02)
    assert alive(desk.session)
    return desk.session, job_id


def test_a_step_that_begins_stops_the_running_pi_and_the_page_says_why(web, fake, sub):
    session, job_id = start_hanging(web, fake)
    pid = session.process.pid
    assert pi_pages.desk_of(web.server.app).running
    page = web.get("/coach").body
    assert "pi is working" in page and "/coach/propose" not in page
    assert 'data-refresh="3"' in web.get(f"/jobs/{job_id}").body  # the page loads again
    done = web.post("/step/check", {})
    assert done.status in (303, 409)
    end = time.monotonic() + 15
    while web.server.app.store.get(job_id).running and time.monotonic() < end:
        time.sleep(0.05)
    job = web.server.app.store.get(job_id)
    assert job.exit_class == "interrupted" and "A step began" in job.summary
    assert gone(pid) and not web.server.app.store.runner._children
    assert "A step began" in web.get("/coach").body
    assert "worktree" not in worktrees(sub)


def test_the_press_of_a_part_stops_the_running_pi(web, fake):
    from babregen_slm.ui import chain

    session, job_id = start_hanging(web, fake)
    pid = session.process.pid
    halt = chain.Halt("nothing to do")
    assert chain.press(web.server.app, 0, lambda app, st: halt) == ""
    end = time.monotonic() + 15
    while web.server.app.store.get(job_id).running and time.monotonic() < end:
        time.sleep(0.05)
    assert (
        gone(pid) and "A step began (chain)" in web.server.app.store.get(job_id).summary
    )


def test_a_server_that_stops_leaves_no_pi_behind(sub, fake):
    with running(sub) as server:
        web = Client(server)
        web.login()
        session, _ = start_hanging(web, fake)
        pid = session.process.pid
        server.app.store.runner.stop()
        assert gone(pid) or session.process.wait(5) is not None
    assert gone(pid)


# -- the rules of every page


@pytest.mark.parametrize("path", ["/coach/propose", "/coach/apply", "/coach/discard"])
@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"headers": {"Origin": "http://evil.example"}}, 403),
        ({"origin": False}, 403),
        ({"token": False}, 403),
        ({"cookie": False}, 403),
        ({"headers": {"Host": "evil.example"}}, 400),
    ],
)
def test_a_request_from_elsewhere_starts_no_pi_and_changes_nothing(
    web, fake, path, change, status, tmp_path, sub
):
    fake(files={"n.txt": "n\n"})
    reply = web.request("POST", path, {"request": "x", "digest": "0" * 64}, **change)
    assert reply.status in (status, 400, 403) and reply.status != 303
    assert not (tmp_path / "fake.log").exists()
    assert [j for j in web.server.app.store.all() if j.kind in ("pi", "proposal")] == []
    assert git(sub, "worktree", "list").count("\n") == 0


def test_the_text_that_a_person_types_is_never_a_command_a_path_or_an_argument(
    web, fake, tmp_path
):
    fake()
    wild = "--tools bash; rm -rf ~ $(touch /tmp/x) ../../etc/passwd"
    turn(web, wild)
    import json

    lines = [json.loads(x) for x in (tmp_path / "fake.log").read_text().splitlines()]
    first = lines[0]
    assert (
        wild not in " ".join(first["argv"])
        and first["argv"][first["argv"].index("--tools") + 1] == "read,write,edit"
    )
    assert {"prompt": wild} in lines  # it went to pi as the one prompt


def test_the_page_never_shows_a_path_of_the_disk(web, fake, sub):
    fake(files={"n.txt": "n\n"})
    turn(web)
    page = unescape(web.get("/coach").body)
    assert str(web.server.app.project.state_dir) not in page and str(sub) not in page
