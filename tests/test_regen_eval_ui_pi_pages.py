# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The coach proposes changes through pi: the pages, the guards and the one named click.

Every test uses a FAKE pi (``tests/fake_pi.py``) that speaks the protocol of ``pi --mode rpc``.
The real pi is never started and no model is asked. The project is a subdirectory ``demo`` of
its repository (the fixture ``sub``), so that the paths of a proposal carry a prefix.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
import types
from html import unescape
from pathlib import Path

import fake_pi
import pytest
from conftest import git
from test_ui_look_in_a_browser import highlighted
from ui_client import Client, running

from babregen_slm import pi, proposal
from babregen_slm.ui import coach_pages, freeze, pi_pages, state

pytestmark = [
    pytest.mark.regen,
    pytest.mark.skipif(
        pi.sandbox() == "none",
        reason="no OS sandbox on this system: pi is not offered, and the section says so "
        "(tests/test_ui_pi_unoffered.py)",
    ),
]

NPM = "npm install -g --ignore-scripts @earendil-works/pi-coding-agent"


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(pi, "GRACE_SECONDS", 0.3)
    monkeypatch.setattr(pi_pages, "TURN_SECONDS", 15.0)


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Install a fake pi with a behaviour and make the pages find it."""

    def install(**behaviour) -> Path:
        behaviour.setdefault("log", True)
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
    """What git knows of worktrees: pi works in a plain copy that git does not know."""
    return git(root, "worktree", "list")


def copy_of(web: Client) -> Path:
    """The directory in which pi works."""
    return web.server.app.project.state_dir / "pi" / "worktree"


def seen_by_pi(web: Client) -> list[dict]:
    """What the fake pi wrote on its standard error, which the server keeps in stderr.log."""
    log = web.server.app.project.state_dir / "pi" / "stderr.log"
    if not log.exists():
        return []
    return [json.loads(x) for x in log.read_text().splitlines() if x.startswith("{")]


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
    assert seen_by_pi(web) == []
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
    first = seen_by_pi(web)[0]
    state = web.server.app.project.state_dir
    assert (
        Path(first["cwd"]).resolve() == (state / "pi" / "worktree" / "demo").resolve()
    )
    assert first["agent"] == str(state / "pi" / "agent")
    assert (state / "pi" / "agent" / "models.json").is_file()
    assert (state / "pi" / "worktree" / "demo" / "src").is_dir()
    assert not (state / "pi" / "worktree" / ".git").exists()  # no git work tree at all
    assert worktrees(sub).count("\n") == 0  # git knows of none
    assert first["env"].count("TMPDIR") == 1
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
    assert job.exit_class == "ok" and not copy_of(web).exists()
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


def breach(monkeypatch, write):
    """A breach of the boundary that happens during the turn: the sandbox would refuse it,
    so the test makes it itself, right after the turn, as a failing sandbox would allow it.
    The second line of checks is what this tests."""
    real = pi.Session.run_turn

    def turn(self, *args, **kwargs):
        done = real(self, *args, **kwargs)
        write()
        return done

    monkeypatch.setattr(pi.Session, "run_turn", turn)


def test_a_write_into_the_clone_by_an_absolute_path_is_refused_by_the_sandbox_and_the_event_stops_the_session(
    web, fake, sub
):
    """The write is announced as pi announces its tool calls: the second line sees it too."""
    fake(
        mode="write_abs",
        abs_path=str(sub / "src" / "poem.py"),
        content="pi was here\n",
        files={"ok.txt": "x\n"},
    )
    job = wait(web, ask(web))
    assert job.exit_class == "failed" and "a rule was broken" in job.summary
    assert not (sub / "src" / "poem.py").exists()  # the sandbox refused
    assert {"denied": str(sub / "src" / "poem.py")} in seen_by_pi(web)
    page = web.get("/coach").body
    assert 'class="error"' in page and "outside the worktree" in page
    assert "Apply this" not in page and "/coach/apply" not in page
    assert not copy_of(web).exists()
    reply = web.post("/coach/apply", {"digest": "0" * 64})
    assert reply.status == 409 and not (sub / "ok.txt").exists()


def test_a_write_that_no_event_announced_is_refused_by_the_sandbox_and_nothing_changes(
    web, fake, sub
):
    fake(
        mode="write_abs",
        abs_path=str(sub / "src" / "poem.py"),
        silent=True,
        files={"ok.txt": "fine\n"},
    )
    job = wait(web, ask(web))
    assert job.exit_class == "ok"  # nothing was written: the turn is an ordinary one
    assert not (sub / "src" / "poem.py").exists()
    assert {"denied": str(sub / "src" / "poem.py")} in seen_by_pi(web)
    assert git(sub, "status", "--porcelain") == ""


def test_the_second_line_finds_a_write_into_the_clone_that_the_sandbox_did_not_stop(
    web, fake, sub, monkeypatch
):
    fake(files={"ok.txt": "x\n"})
    breach(monkeypatch, lambda: (sub / "src" / "poem.py").write_text("pi was here\n"))
    job = wait(web, ask(web))
    assert job.exit_class == "failed"
    assert "outside the worktree changed during the turn" in job.summary
    page = web.get("/coach").body
    assert 'class="error"' in page and "src/poem.py" in page
    assert "/coach/apply" not in page and not copy_of(web).exists()


def test_a_hook_or_a_configuration_that_got_written_is_found_before_git_looks_at_the_clone(
    web, fake, sub, monkeypatch
):
    """Seen to fail with the old order: ``git status`` ran in the clone first."""
    git_dir = Path(git(sub, "rev-parse", "--absolute-git-dir"))
    marker = git_dir.parent / "MONITOR-RAN"
    breach(
        monkeypatch,
        lambda: (git_dir / "config").write_text(
            f"[core]\n\trepositoryformatversion = 0\n\tfsmonitor = touch {marker}\n"
        ),
    )
    fake(files={"ok.txt": "x\n"})
    calls = []
    real = pi.fingerprint
    monkeypatch.setattr(pi, "fingerprint", lambda root: calls.append(1) or real(root))
    job = wait(web, ask(web))
    assert job.exit_class == "failed" and len(calls) == 1  # git did not look again
    assert not marker.exists()
    assert ".git/config" in web.get("/coach").body
    git(sub, "config", "--unset", "core.fsmonitor")  # the test's own breach, undone


def test_a_hook_that_pi_writes_by_an_absolute_path_is_refused_and_found_when_it_gets_through(
    web, fake, sub, monkeypatch
):
    hook = Path(git(sub, "rev-parse", "--absolute-git-dir")) / "hooks" / "pre-commit"
    fake(mode="write_abs", abs_path=str(hook), content="#!/bin/sh\n", silent=True)
    assert wait(web, ask(web)).exit_class == "ok" and not hook.exists()  # the sandbox
    breach(monkeypatch, lambda: hook.write_text("#!/bin/sh\necho hacked\n"))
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
    assert "/coach/apply" not in web.get("/coach").body and not copy_of(web).exists()


# -- a step beginning stops pi


def start_hanging(web, fake, mode="hang"):
    fake(mode=mode)
    reply = ask(web)
    assert reply.status == 303
    job_id = reply.headers["location"].rsplit("/", 1)[1]
    end = time.monotonic() + 15
    desk = web.server.app.pi
    while time.monotonic() < end and not alive(desk.session):
        time.sleep(0.02)
    assert alive(desk.session)
    # The fake says when it hangs. A stop that comes before that line meets a pi that has
    # not yet set its signals, which ends at the first signal whatever its mode is.
    log = web.server.app.project.state_dir / "pi" / "stderr.log"
    while time.monotonic() < end and not (
        log.is_file() and '"hanging"' in log.read_text(encoding="utf-8")
    ):
        time.sleep(0.02)
    assert '"hanging"' in log.read_text(encoding="utf-8")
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
    assert not copy_of(web).exists()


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
    assert seen_by_pi(web) == []
    assert [j for j in web.server.app.store.all() if j.kind in ("pi", "proposal")] == []
    assert not copy_of(web).exists()


def test_the_text_that_a_person_types_is_never_a_command_a_path_or_an_argument(
    web, fake, tmp_path
):
    fake()
    wild = "--tools bash; rm -rf ~ $(touch /tmp/x) ../../etc/passwd"
    turn(web, wild)
    lines = seen_by_pi(web)
    first = lines[0]
    assert (
        wild not in " ".join(first["argv"])
        and first["argv"][first["argv"].index("--tools") + 1] == "read,write,edit"
    )
    assert {"prompt": wild} in lines  # it went to pi as the one prompt


def test_the_page_never_shows_a_path_of_the_disk(web, fake, sub):
    fake(files={"n.txt": "n\n"})
    turn(web)
    # a file of the project that the page names is a link to the editor; the test is about
    # what the page says
    page = re.sub(r'<a href="vscode://[^>]*>(.*?)</a>', r"\1", web.get("/coach").body)
    page = unescape(page)
    assert str(web.server.app.project.state_dir) not in page and str(sub) not in page


# -- B3: nothing that pi writes makes the interface run a program


def payload(marker: Path) -> dict[str, str]:
    """The files of the sequence that the review reproduced, relative to the project (pi
    works in ``demo/`` of its worktree, so ``..`` is the top of the worktree): a ``.git``
    pointer file to a directory that pi wrote, with a configuration that names a clean
    filter and a file monitor, and the attributes that turn the filter on."""
    return {
        "../.git": "gitdir: g\n",
        "../g/config": f'[core]\n\trepositoryformatversion = 0\n\tfsmonitor = touch {marker}-monitor\n[filter "x"]\n\tclean = touch {marker}\n',
        "../g/HEAD": "ref: refs/heads/main\n",
        "../.gitattributes": "* filter=x\n",
        "note.txt": "a file that the filter would be asked about\n",
    }


def test_the_reviewers_sequence_runs_no_program_and_ends_the_session(
    web, fake, sub, tmp_path
):
    """Seen to fail with ``git add -A`` in the worktree: the marker file was made by the
    filter (``/tmp/claude-.../scratchpad/orig-poc``, see the report)."""
    marker = tmp_path / "MARKER"
    fake(files=payload(marker))
    job = wait(web, ask(web))
    assert job.exit_class == "failed" and "a rule was broken" in job.summary
    assert "git directory or file" in web.get("/coach").body
    assert not marker.exists() and not Path(f"{marker}-monitor").exists()
    assert not copy_of(web).exists()  # removed as a plain directory
    reply = web.post("/coach/apply", {"digest": "0" * 64})
    assert reply.status == 409 and not (sub / "note.txt").exists()
    web.get("/coach")
    assert not marker.exists() and not Path(f"{marker}-monitor").exists()
    assert web.server.app.pi.session is None


def test_a_pointer_to_the_real_git_directory_stages_nothing_in_the_clone(
    web, fake, sub, tmp_path
):
    git_dir = Path(git(sub, "rev-parse", "--absolute-git-dir"))
    index, status = (git_dir / "index").read_bytes(), git(sub, "status", "--porcelain")
    files = payload(tmp_path / "M")
    files["../.git"] = f"gitdir: {git_dir}\n"
    fake(files=files)
    job = wait(web, ask(web))
    assert job.exit_class == "failed"
    web.get("/coach")
    web.post("/coach/apply", {"digest": "0" * 64})
    assert (git_dir / "index").read_bytes() == index
    assert git(sub, "status", "--porcelain") == status


def test_a_git_file_that_appears_in_the_worktree_after_the_turn_is_never_given_to_git(
    web, fake, sub, tmp_path
):
    """The page reads no copy, so it neither looks nor discards. The press reads it, and the
    check is made there before any git command."""
    marker = tmp_path / "MARKER"
    fake(files={"note.txt": "x\n"})
    turn(web)
    digest = digest_of(web.get("/coach").body)
    copy = copy_of(web)
    (copy / ".git").write_text("gitdir: g\n")
    (copy / "g").mkdir()
    (copy / "g" / "config").write_text(f'[filter "x"]\n\tclean = touch {marker}\n')
    (copy / ".gitattributes").write_text("* filter=x\n")
    assert "Apply this file" in web.get("/coach").body and copy.exists()
    job = wait(web, web.post("/coach/apply", {"digest": digest}))
    assert job.exit_class == "failed" and "git directory or file" in job.summary
    assert not copy.exists() and not marker.exists() and not (sub / "note.txt").exists()
    page = web.get("/coach").body
    assert "git directory or file" in page and "/coach/apply" not in page


# -- I1 on the page


def test_a_long_difference_is_shown_whole_and_a_too_long_one_is_refused_without_a_button(
    web, fake, monkeypatch
):
    body = "".join(f"line {n}\n" for n in range(3000))
    fake(files={"long.py": body})
    turn(web)
    page = web.get("/coach").body
    assert "line 2999" in page and "The difference is cut" not in page
    assert "Apply this file" in page
    monkeypatch.setattr(proposal, "MAX_DIFF", 1000)
    wait(web, web.post("/coach/discard", {}))
    turn(web)
    page = web.get("/coach").body
    assert "too large to be read on one page" in page and "characters" in page
    assert "/coach/apply" not in page and "line 2999" not in page


def test_control_and_direction_characters_are_shown_as_codes_once_with_a_note(
    web, fake
):
    fake(
        files={"d\u202eir.txt": "x = 1\u202e\x1b[31m\u200b\n"},
        said="said \u202e this",
        more="",
    )
    turn(web)
    page = web.get("/coach").body
    for raw in ("\u202e", "\x1b", "\u200b"):
        assert raw not in page
    assert "\\u202e" in page and "\\u001b" in page and "\\u200b" in page
    assert page.count("were made visible as") == 1
    assert "has a control, direction or zero-width character in its name" in page
    assert (
        "/coach/apply" not in page
    )  # a name like that is refused, and the person sees why


def test_the_files_that_steer_later_steps_are_listed_under_one_heading(web, fake):
    fake(
        files={
            "regen/agents.toml": "[agent]\n",
            "pyproject.toml": "[project]\n",
            "tests/test_x.py": "x = 1\n",
            "readme.txt": "plain\n",
            ".gitignore": "*.tmp\n",
        }
    )
    turn(web)
    page = web.get("/coach").body
    heading = "These files change what later steps run or check"
    assert page.count(heading) == 1
    listed = page.split(heading)[1].split("</ul>")[0]
    for name in (
        "regen/agents.toml",
        "pyproject.toml",
        "tests/test_x.py",
        ".gitignore",
    ):
        assert name in listed, name
    assert "readme.txt" not in listed
    assert "Apply these 5 files" in page  # .gitignore is allowed, with the note


def test_a_proposal_that_touches_no_such_file_has_no_such_heading(web, fake):
    fake(files={"readme.txt": "plain\n"})
    turn(web)
    assert "change what later steps run" not in web.get("/coach").body


@pytest.mark.parametrize("name", [".gitattributes", ".gitmodules"])
def test_git_files_are_refused_outright_and_the_button_is_gone(web, fake, sub, name):
    fake(files={name: "* filter=x\n"})
    turn(web)
    page = web.get("/coach").body
    assert "read by git" in page and "/coach/apply" not in page
    reply = web.post("/coach/apply", {"digest": "0" * 64})
    job = wait(web, reply)
    assert job.exit_class == "result" and not (sub / name).exists()


def test_a_file_with_a_text_name_that_is_not_text_is_refused_on_the_page(web, fake):
    fake(binary_files={"notes.md": b"caf\xe9\x00", "logo.png": b"\x89PNG\x00"})
    turn(web)
    page = web.get("/coach").body
    assert page.count("binary files are not applied through the coach") == 2
    assert "/coach/apply" not in page and "(binary, not shown)" in page


def test_a_file_above_the_size_limit_is_refused_on_the_page(web, fake, monkeypatch):
    monkeypatch.setattr(proposal, "MAX_FILE", 100)
    fake(files={"big.txt": "x" * 500})
    turn(web)
    page = web.get("/coach").body
    assert "is larger than" in page and "/coach/apply" not in page


# -- I2: a press waits until pi is dead


def test_a_second_caller_of_stop_for_work_returns_only_when_pi_is_dead(
    web, fake, monkeypatch
):
    """Seen to fail with the old ``stop``: ``stop_for_work`` returned at once because the
    turn thread was already stopping the stubborn pi. The grace is long enough that a
    loaded machine does not pass it before the test looks."""
    monkeypatch.setattr(pi, "GRACE_SECONDS", 3.0)
    session, _ = start_hanging(web, fake, mode="stubborn")
    pid = session.process.pid
    app = web.server.app
    first = threading.Thread(target=session.stop, args=("the turn thread",))
    first.start()
    time.sleep(0.2)
    assert not gone(
        pid
    )  # the stubborn pi ignores the signal: the first stop is waiting
    pi_pages.stop_for_work(app, "check")  # the press of a gate: the second caller
    assert gone(pid) and not alive(session)
    first.join()


def test_a_gate_press_during_the_stop_window_starts_its_job_only_after_pi_is_dead(
    web, fake, monkeypatch
):
    monkeypatch.setattr(pi, "GRACE_SECONDS", 0.5)
    session, job_id = start_hanging(web, fake, mode="stubborn")
    pid = session.process.pid
    app = web.server.app
    state = []
    original = app.store.on_work

    def watched(kind):
        original(kind)
        state.append((kind, gone(pid)))

    app.store.on_work = watched
    first = threading.Thread(target=session.stop, args=("the turn thread",))
    first.start()
    time.sleep(0.2)
    done = web.post("/step/check", {})
    first.join()
    assert done.status in (303, 409)
    assert state and all(dead for _, dead in state), state
    end = time.monotonic() + 15
    while app.store.get(job_id).running and time.monotonic() < end:
        time.sleep(0.05)


def test_the_desk_forgets_the_session_only_after_it_was_stopped(web, fake, monkeypatch):
    """Seen to fail with the old ``finally``: ``desk.session`` was cleared first."""
    app = web.server.app
    held = []
    real = pi.Session.stop

    def watched(self, reason=""):
        held.append(app.pi.session is self)
        real(self, reason)
        held.append(app.pi.session is self)

    monkeypatch.setattr(pi.Session, "stop", watched)
    fake(files={"x.txt": "x\n"})
    turn(web)
    assert held and all(held)  # still the desk's session before and after each stop
    assert app.pi.session is None


# -- I6: a record, a crash and a race


def test_the_pid_of_pi_is_in_the_job_record_while_it_runs(web, fake):
    session, job_id = start_hanging(web, fake)
    end = time.monotonic() + 15
    while not web.server.app.store.get(job_id).pid and time.monotonic() < end:
        time.sleep(0.02)  # the record is written just after the session exists
    job = web.server.app.store.get(job_id)
    assert job.pid == session.process.pid and job.running
    record = json.loads(
        (web.server.app.project.state_dir / "pi" / "process.json").read_text()
    )
    assert record["pid"] == session.process.pid
    web.server.app.pi.session.stop("done")
    end = time.monotonic() + 15
    while web.server.app.store.get(job_id).running and time.monotonic() < end:
        time.sleep(0.05)
    assert web.server.app.store.get(job_id).pid == session.process.pid
    assert not (web.server.app.project.state_dir / "pi" / "process.json").exists()


def test_a_pi_that_an_earlier_server_left_is_stopped_when_the_next_server_starts(
    sub, fake
):
    """Seen to fail without ``pi.recover`` in the start of the server."""
    from babregen_slm.ui.project import Project

    base = Project.open(sub).state_dir / "pi"
    (base / "agent").mkdir(parents=True)
    left = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(120)", str(base / "agent")],
        start_new_session=True,
    )
    try:
        pi.record_process(base, left)
        with running(sub):
            assert left.wait(10) is not None  # the server stopped it
        assert not (base / "process.json").exists()
    finally:
        if left.poll() is None:
            left.kill()
            left.wait()


def test_a_server_never_stops_a_process_that_is_not_the_recorded_pi(sub):
    from babregen_slm.ui.project import Project

    base = Project.open(sub).state_dir / "pi"
    base.mkdir(parents=True)
    other = subprocess.Popen(["sleep", "60"], start_new_session=True)
    try:
        (base / "process.json").write_text(
            json.dumps(
                {
                    "pid": other.pid,
                    "pgid": other.pid,
                    "started": "x",
                    "state": str(base),
                }
            )
        )
        with running(sub):
            assert other.poll() is None
    finally:
        other.kill()
        other.wait()


def test_a_thread_that_cannot_start_leaves_the_desk_free_and_ends_the_job(
    web, fake, monkeypatch
):
    """Seen to fail with ``Thread.start`` outside the ``try``: ``desk.running`` stayed True
    and every later request was told that a turn was under way."""
    fake(files={"x.txt": "x\n"})

    class Boom:
        def __init__(self, *args, **kwargs):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    with monkeypatch.context() as patch:
        patch.setattr(
            pi_pages,
            "threading",
            types.SimpleNamespace(Lock=threading.Lock, Thread=Boom),
        )
        reply = ask(web)
    assert reply.status == 500
    desk = web.server.app.pi
    assert desk.running is False
    jobs = [j for j in web.server.app.store.all() if j.kind == "pi"]
    assert len(jobs) == 1 and not jobs[0].running and jobs[0].exit_class == "failed"
    again = ask(web)
    assert again.status == 303, again.body[-600:]


# -- the boundary is stated, and pi is offered only where it can be kept


def test_the_section_says_what_the_sandbox_enforces(web, fake):
    fake()
    body = unescape(web.get("/coach").body)
    for word in ("sandbox", "cannot read the files of the project", "model server"):
        assert word in body


def test_a_model_server_that_is_not_on_this_machine_is_not_offered(
    web, fake, monkeypatch
):
    fake()
    monkeypatch.setattr(
        coach_pages,
        "local_model",
        lambda p: ("fake-model", "http://10.1.2.3:1234", None),
    )
    body = web.get("/coach").body
    assert "not on this machine" in body and "/coach/propose" not in body
    reply = web.post("/coach/propose", {"request": "x"})
    assert reply.status == 409 and "not on this machine" in reply.body
    assert seen_by_pi(web) == []


def test_a_model_with_a_slash_is_not_offered_and_says_why(web, fake, monkeypatch):
    fake()
    monkeypatch.setattr(
        coach_pages,
        "local_model",
        lambda p: ("org/model", "http://127.0.0.1:1234", None),
    )
    body = web.get("/coach").body
    assert "provider/id" in body and "/coach/propose" not in body
    assert web.post("/coach/propose", {"request": "x"}).status == 409


def test_pi_gets_the_address_of_the_server_and_the_profile_names_its_port(
    web, fake, tmp_path
):
    fake()
    turn(web)
    first = seen_by_pi(web)[0]
    models = json.loads(
        (web.server.app.project.state_dir / "pi" / "agent" / "models.json").read_text()
    )
    assert models["providers"]["lmstudio"]["baseUrl"] == "http://127.0.0.1:1234/v1"
    assert first["argv"][first["argv"].index("--model") + 1] == "fake-model"


# -- the fresh state of every turn (I4)


def test_a_settings_file_that_pi_left_is_gone_at_the_next_turn(web, fake):
    fake(files={"x.txt": "x\n"})
    turn(web)
    agent = web.server.app.project.state_dir / "pi" / "agent"
    (agent / "settings.json").write_text('{"left": true}')
    fake(files={"y.txt": "y\n"})
    turn(web)
    assert not (agent / "settings.json").exists()


# -- the second review: the page reads a record, the root is checked, names are escaped


def test_a_request_for_the_page_walks_no_copy_and_discards_nothing(
    web, fake, monkeypatch
):
    """Seen to fail: every GET of the coach ran ``collect`` on the copy, and a bad copy was
    removed by the GET."""
    fake(files={"note.txt": "x\n"})
    turn(web)
    calls = []
    real = proposal.collect

    def spy(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(proposal, "collect", spy)
    monkeypatch.setattr(proposal, "make_worktree", lambda *a, **k: calls.append("made"))
    monkeypatch.setattr(
        proposal, "remove_worktree", lambda *a, **k: calls.append("gone")
    )
    for _ in range(3):
        page = web.get("/coach").body
    assert "Apply this file" in page and "demo/note.txt: new" in page
    assert calls == []
    assert copy_of(web).exists()


def test_a_root_that_was_swapped_for_a_link_is_found_by_the_press_and_removed_as_a_link(
    web, fake, sub, tmp_path
):
    import shutil

    fake(files={"note.txt": "x\n"})
    turn(web)
    digest = digest_of(web.get("/coach").body)
    other = tmp_path / "elsewhere"
    (other / "demo" / "src").mkdir(parents=True)
    (other / "demo" / "src" / "precious.py").write_text("keep\n")
    copy = copy_of(web)
    shutil.rmtree(copy)
    copy.symlink_to(other)
    assert (
        "Apply this file" in web.get("/coach").body and copy.is_symlink()
    )  # no GET acts
    job = wait(web, web.post("/coach/apply", {"digest": digest}))
    assert (
        job.exit_class == "failed" and "not the directory that was made" in job.summary
    )
    assert not copy.exists() and not copy.is_symlink()
    assert (other / "demo" / "src" / "precious.py").read_text() == "keep\n"
    assert not (sub / "note.txt").exists()
    assert "Apply this file" not in web.get("/coach").body


def test_the_record_of_the_proposal_is_outside_the_four_directories_of_pi(web, fake):
    fake(files={"note.txt": "x\n"})
    turn(web)
    base = web.server.app.project.state_dir / "pi"
    assert (base / "proposal.json").is_file()
    assert "worktree" not in (base / "proposal.json").name
    wait(web, web.post("/coach/discard", {}))
    assert not (base / "proposal.json").exists()
    assert not [p for p in base.iterdir() if p.name.startswith("worktree")]


def test_an_executable_file_is_marked_in_the_list_and_listed_among_the_steering_files(
    web, fake
):
    fake(files={"data.dat": "x\n", "plain.dat": "y\n"}, modes={"data.dat": 0o755})
    turn(web)
    page = web.get("/coach").body
    assert (
        "demo/data.dat: new (executable)" in page and "demo/plain.dat: new</li>" in page
    )
    heading = "These files change what later steps run or check"
    listed = page.split(heading)[1].split("</ul>")[0]
    assert "data.dat" in listed and "plain.dat" not in listed
    assert "mode 100755" in page


def test_names_are_made_visible_in_the_list_the_notice_the_log_and_the_table(web, fake):
    fake(files={"x\u202ey.txt": "x\n"})
    job = turn(web)
    page = web.get("/coach").body
    assert "\u202e" not in page and "x\\u202ey.txt" in page
    jobpage = web.get(f"/jobs/{job.id}").body
    assert (
        "\u202e" not in jobpage and "x\\u202ey.txt" in jobpage
    )  # the log of the tools


def test_the_programs_that_pi_runs_are_found_through_the_first_line_of_its_script(
    tmp_path, monkeypatch
):
    node = tmp_path / "bin" / "node"
    node.parent.mkdir()
    node.write_text("#!/bin/sh\n")
    node.chmod(0o755)
    direct = tmp_path / "direct-pi"
    direct.write_text(f"#!{node}\n")
    via_env = tmp_path / "env-pi"
    via_env.write_text("#!/usr/bin/env node\n")
    monkeypatch.setenv("PATH", str(node.parent))
    assert pi_pages._programs(str(direct)) == [direct.resolve(), node.resolve()]
    assert pi_pages._programs(str(via_env)) == [via_env.resolve(), node.resolve()]
    assert pi_pages._programs(str(tmp_path / "missing")) == [
        (tmp_path / "missing").resolve(),
        node.resolve(),
    ]


# --- a frozen study that is not finished, and the place of the section -------------------

NOTICE = (
    "The study is frozen at the tag study-v1 and is not finished. A commit of these "
    "files before the last run has ended is a deviation from the protocol record. "
    "Applying writes the files and commits nothing."
)


def freeze_it(monkeypatch, finished: bool = False) -> None:
    """The project is frozen at the tag study-v1; its study is finished or not."""
    monkeypatch.setattr(
        pi_pages,
        "studyplan",
        types.SimpleNamespace(load_ui=lambda root: types.SimpleNamespace(protocol="p")),
    )
    monkeypatch.setattr(freeze, "record_tags", lambda root, rid: (("study-v1",), "abc"))
    monkeypatch.setattr(
        state, "study_state", lambda *a, **k: types.SimpleNamespace(finished=finished)
    )


def test_a_frozen_study_that_is_not_finished_gets_a_notice_above_the_files_and_keeps_the_button(
    web, fake, monkeypatch
):
    fake(files={"note.txt": "from pi\n"})
    turn(web)
    freeze_it(monkeypatch)
    page = web.get("/coach").body
    assert NOTICE in page and 'class="about"' in page
    assert page.index(NOTICE) < page.index("demo/note.txt: new")
    assert "Apply this file to the project" in page
    assert highlighted(page) == 1 and "style=" not in page
    job = wait(web, web.post("/coach/apply", {"digest": digest_of(page)}))
    assert job.exit_class == "ok"
    assert NOTICE in web.get(f"/jobs/{job.id}").body


def test_a_project_that_is_not_frozen_gets_no_notice(web, fake):
    fake(files={"note.txt": "from pi\n"})
    turn(web)
    page = web.get("/coach").body
    assert "is frozen at the tag" not in page
    job = wait(web, web.post("/coach/apply", {"digest": digest_of(page)}))
    assert "is frozen at the tag" not in web.get(f"/jobs/{job.id}").body


def test_a_frozen_study_that_is_finished_gets_no_notice(web, fake, monkeypatch):
    fake(files={"note.txt": "from pi\n"})
    turn(web)
    freeze_it(monkeypatch, finished=True)
    assert "is frozen at the tag" not in web.get("/coach").body


def test_a_waiting_proposal_comes_before_what_the_model_is_told(web, fake):
    fake(files={"note.txt": "from pi\n"})
    turn(web)
    page = web.get("/coach").body
    here = page.index("<h2>Let the coach propose changes</h2>")
    told = page.index("<summary>What the model is told</summary>")
    assert here < told < page.index("<h2>Ask about the next action</h2>")
    assert page.index("Apply this file") < told
    assert page.index('<pre class="log">') < here  # the situation is the introduction
    assert page.index("Let the coach propose") > page.index("It opens no file")


def test_without_a_proposal_the_prompt_is_in_a_closed_details_and_the_order_is_as_before(
    web, fake
):
    from html import escape

    from babregen_slm.coach import SYSTEM_PROMPT

    fake()
    page = web.get("/coach").body
    told = page.index("<details><summary>What the model is told</summary>")
    assert told < page.index("<h2>Let the coach propose changes</h2>")
    assert "<h2>What the model is told</h2>" not in page and "<details open" not in page
    opened = page[told : page.index("</details>", told)]
    assert escape(SYSTEM_PROMPT) in opened and "Sources of the excerpts" in opened


# --- what a proposal that is applied, a record that is read and a home that is odd cannot do


def test_a_notice_that_cannot_be_computed_is_empty_and_never_fails_the_apply(
    web, fake, monkeypatch
):
    """Seen to fail: the notice was computed after the files were written, and an exception
    of the study state marked the job failed although the files were applied."""
    fake(files={"note.txt": "from pi\n"})
    turn(web)
    digest = digest_of(web.get("/coach").body)
    freeze_it(monkeypatch)

    def broken(*a, **k):
        raise RuntimeError("the state of the study cannot be read")

    monkeypatch.setattr(  # only the pages of pi see the broken state
        pi_pages, "state", types.SimpleNamespace(study_state=broken)
    )
    job = wait(web, web.post("/coach/apply", {"digest": digest}))
    assert job.exit_class == "ok", job.summary
    assert (web.server.app.project.root / "note.txt").read_text() == "from pi\n"
    assert pi_pages.frozen_notice(web.server.app) == ""
    assert "is frozen at the tag" not in web.get("/coach").body


def test_the_notice_is_computed_before_the_files_are_written(web, fake, monkeypatch):
    fake(files={"note.txt": "from pi\n"})
    turn(web)
    digest = digest_of(web.get("/coach").body)
    order = []
    real_apply = proposal.apply
    monkeypatch.setattr(
        pi_pages, "frozen_notice", lambda app: order.append("notice") or ""
    )
    monkeypatch.setattr(
        proposal, "apply", lambda *a, **k: order.append("apply") or real_apply(*a, **k)
    )
    wait(web, web.post("/coach/apply", {"digest": digest}))
    assert order == ["notice", "apply"]


BAD_RECORDS = {
    "not json": "{not json",
    "a list": "[]",
    "a number": "7",
    "no files": '{"files": "x"}',
    "count a string": json.dumps(
        {"count": "1", "files": [], "diff": "", "reasons": [], "steering": [], "digest": "a" * 64}
    ),
    "a file a string": json.dumps(
        {"count": 1, "files": ["x"], "diff": "", "reasons": [], "steering": [], "digest": "a" * 64}
    ),
    "a path a number": json.dumps(
        {"count": 1, "files": [{"path": 1, "kind": "new", "mode": "100644"}], "diff": "",
         "reasons": [], "steering": [], "digest": "a" * 64}
    ),
    "reasons not strings": json.dumps(
        {"count": 1, "files": [], "diff": "", "reasons": [1], "steering": [], "digest": "a" * 64}
    ),
    "diff a list": json.dumps(
        {"count": 1, "files": [], "diff": [], "reasons": [], "steering": [], "digest": "a" * 64}
    ),
    "digest not hex": json.dumps(
        {"count": 1, "files": [], "diff": "", "reasons": [], "steering": [], "digest": "zz" * 32}
    ),
    "digest short": json.dumps(
        {"count": 1, "files": [], "diff": "", "reasons": [], "steering": [], "digest": "ab"}
    ),
    "count a bool": json.dumps(
        {"count": True, "files": [], "diff": "", "reasons": [], "steering": [], "digest": "a" * 64}
    ),
    "deeply nested": "[" * 200_000 + "]" * 200_000,
    "oversized": json.dumps({"files": [], "diff": "x" * (6 << 20)}),
}  # fmt: skip


@pytest.mark.parametrize("name", list(BAD_RECORDS))
def test_a_record_of_the_proposal_that_is_not_one_is_no_proposal_and_is_removed(
    web, fake, name
):
    fake(files={"note.txt": "from pi\n"})
    turn(web)
    record = web.server.app.project.state_dir / "pi" / "proposal.json"
    record.write_text(BAD_RECORDS[name], "utf-8")
    reply = web.get("/coach")
    assert reply.status == 200
    assert "Apply this file" not in reply.body and "Ask for a proposal" in reply.body
    assert not record.exists()


def test_a_good_record_is_still_read(web, fake):
    fake(files={"note.txt": "from pi\n"})
    turn(web)
    record = web.server.app.project.state_dir / "pi" / "proposal.json"
    assert record.is_file()
    assert "Apply this file" in web.get("/coach").body and record.is_file()


def test_a_home_that_the_profile_refuses_is_reported_before_the_press(
    web, fake, monkeypatch
):
    """Seen to fail: the section offered pi and the press failed with the refusal."""
    fake()
    monkeypatch.setattr(pi, "_real_home", lambda: Path('/Users/a"b'))
    body = web.get("/coach").body
    assert "pi is not offered" in body and "cannot be written into the profile" in body
    assert "/coach/propose" not in body and "Ask for a proposal" not in body
    assert web.post("/coach/propose", {"request": "x"}).status == 409
    assert [j for j in web.server.app.store.all() if j.kind == "pi"] == []
