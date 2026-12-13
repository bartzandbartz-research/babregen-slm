# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The module that talks to pi, tested against a FAKE pi (``tests/fake_pi.py``).

The real pi is never started. The fake speaks the JSON-lines protocol of ``pi --mode rpc`` and
does nothing else. Each guard of `babregen_slm.pi` has a test here that was seen to fail when
the guard was taken out.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
from pathlib import Path

import fake_pi
import pytest
from conftest import git

from babregen_slm import pi
from babregen_slm.ui.jobs import Busy, JobStore

SOURCE = Path(pi.__file__)


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(pi, "GRACE_SECONDS", 0.3)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.name", "T")
    git(root, "config", "user.email", "t@example.org")
    (root / "a.txt").write_text("one\n")
    (root / ".gitignore").write_text("ignored/\n")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "init")
    return root


@pytest.fixture
def runner(tmp_path):
    store = JobStore(tmp_path / "state")
    yield store.runner
    store.runner.stop()


def start(runner, tmp_path, cwd, **behaviour):
    """A session with the fake pi, started as the pages start it. Returns it and its log."""
    log = tmp_path / "fake.log"
    exe = fake_pi.install(tmp_path / "bin", log=str(log), **behaviour)
    agent, prompt, home = pi.prepare(
        tmp_path / "pi", "http://127.0.0.1:1234", "m-1", None
    )
    argv = pi.start_line(str(exe), agent, "m-1", prompt)
    session = pi.Session.start(
        runner.spawn,
        argv,
        cwd,
        pi.child_env(agent, home),
        subprocess.DEVNULL,
        runner.release,
    )
    return session, log


def seen(log: Path) -> list[dict]:
    return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []


# -- the start line


def line(tmp_path, model="m-1", agent=None) -> list[str]:
    agent = agent or tmp_path / "pi" / "agent"
    return pi.start_line(
        "/usr/bin/pi", agent, model, tmp_path / "pi" / "system-prompt.md"
    )


def test_the_tools_of_the_start_line_are_exactly_read_write_and_edit(tmp_path):
    argv = line(tmp_path)
    assert argv[argv.index("--tools") + 1] == "read,write,edit"
    assert argv.count("--tools") == 1
    assert "bash" not in " ".join(argv)


def test_the_start_line_switches_off_everything_beyond_the_three_tools(tmp_path):
    argv = line(tmp_path)
    for flag in (
        "--no-extensions", "--no-mcp", "--no-skills", "--no-prompt-templates",
        "--no-context-files", "--no-approve", "--no-session", "--offline",
    ):  # fmt: skip
        assert flag in argv, flag
    assert argv[argv.index("--mode") + 1] == "rpc"
    assert argv[argv.index("--provider") + 1] == "lmstudio"
    assert argv[argv.index("--agent-dir") + 1] == str(tmp_path / "pi" / "agent")
    assert argv[argv.index("--system-prompt") + 1].endswith("system-prompt.md")


@pytest.mark.parametrize("model", ["-x", "--tools", "", "m\n--tools", "m\0"])
def test_a_model_that_would_be_read_as_an_option_is_refused(tmp_path, model):
    with pytest.raises(pi.Refused):
        line(tmp_path, model=model)


@pytest.mark.parametrize("path", [Path("-agent"), Path("relative/agent")])
def test_a_path_that_is_not_absolute_or_begins_with_a_dash_is_refused(tmp_path, path):
    with pytest.raises(pi.Refused):
        line(tmp_path, agent=path)
    with pytest.raises(pi.Refused):
        pi.start_line("-pi", tmp_path, "m", tmp_path / "p")


def test_the_environment_of_pi_holds_its_own_home_and_nothing_secret(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("OPENAI_API_KEY", "SECRETMARK")
    monkeypatch.setenv("PI_OFFLINE", "0")
    env = pi.child_env(tmp_path / "agent", tmp_path / "home")
    assert env["HOME"] == str(tmp_path / "home")
    assert env["PI_CODING_AGENT_DIR"] == str(tmp_path / "agent")
    assert "SECRETMARK" not in json.dumps(env) and "PI_OFFLINE" not in env


def test_the_configuration_of_the_agent_is_written_below_the_state_directory(tmp_path):
    base = tmp_path / "state" / "pi"
    agent, prompt, home = pi.prepare(base, "http://127.0.0.1:1234", "qwen-3", 16384)
    models = json.loads((agent / "models.json").read_text())
    entry = models["providers"]["lmstudio"]
    assert entry["baseUrl"] == "http://127.0.0.1:1234/v1"
    assert entry["api"] == "openai-completions" and entry["apiKey"] == "lmstudio"
    assert entry["models"] == [
        {"id": "qwen-3", "contextWindow": 16384, "maxTokens": 8192}
    ]
    assert all(base in p.parents for p in (agent, prompt, home))
    assert "regen/runs/" in prompt.read_text()


# -- the one writer to the standard input of pi


class Sink:
    def __init__(self):
        self.data = b""

    def write(self, data):
        self.data += data

    def flush(self):
        pass


@pytest.mark.parametrize(
    "message",
    [
        {"type": "bash", "command": "ls"},
        {"id": "1", "type": "bash", "command": "rm -rf ~"},
        {"type": "get_state"},
        {"type": "new_session"},
        {"type": "set_model"},
        {"type": "abort_bash"},
        {"type": ""},
        {},
        {"type": ["prompt"]},
        {"type": "prompt", "message": "x", "images": []},
        {"type": "prompt", "message": "x", "streamingBehavior": "steer"},
        {"type": "prompt", "message": ""},
        {"type": "prompt", "message": 3},
        {"type": "abort", "command": "ls"},
    ],
)
def test_nothing_but_a_prompt_and_an_abort_is_ever_written_to_pi(message):
    sink = Sink()
    with pytest.raises(pi.ProtocolError):
        pi.send(sink, message)
    assert sink.data == b""


def test_a_prompt_and_an_abort_are_written_as_one_line_each():
    sink = Sink()
    pi.send(sink, {"id": "t", "type": "prompt", "message": "line one\nline two  "})
    pi.send(sink, {"type": "abort"})
    lines = sink.data.split(b"\n")
    assert len(lines) == 3 and lines[2] == b""
    assert json.loads(lines[0])["message"] == "line one\nline two  "


def test_the_shell_command_of_pi_is_named_in_no_other_place_of_the_module():
    """The word is in the one check of the start line. The refusal of `send` is a list of
    what is allowed and names nothing else."""
    source = SOURCE.read_text()
    tree = ast.parse(source)
    where = []
    for function in ast.walk(tree):
        if isinstance(function, ast.FunctionDef):
            for node in ast.walk(function):
                if isinstance(node, ast.Constant) and node.value == "bash":
                    where.append(function.name)
    assert source.count('"bash"') == 1 and where == ["start_line"], where
    assert "'bash'" not in source


def test_the_session_has_no_other_way_to_write_than_send():
    tree = ast.parse(SOURCE.read_text())
    writers = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and node.attr in ("write", "writelines", "communicate")
    ]
    assert len(writers) == 1  # the write inside `send`


# -- a turn


def test_a_normal_turn_collects_the_text_and_the_tool_events(tmp_path, repo, runner):
    (repo / "work").mkdir()
    session, log = start(runner, tmp_path, repo / "work", files={"new.txt": "hello\n"})
    turn = session.run_turn("do it", 20, repo / "work", repo)
    session.stop("the turn is over")
    assert turn.end == "settled" and turn.text == "I changed it. <b>done</b>"
    assert turn.tools == [pi.ToolCall("write", ("new.txt",))]
    assert (repo / "work" / "new.txt").read_text() == "hello\n"
    kinds = [x["received"] for x in seen(log) if "received" in x]
    assert kinds[:1] == ["prompt"] and "abort" in kinds
    assert {"input": "closed"} in seen(log)  # closing the input ends it
    assert session.process.poll() is not None


def test_pi_gets_its_own_home_and_agent_directory_and_the_flags_of_the_line(
    tmp_path, repo, runner
):
    session, log = start(runner, tmp_path, repo)
    session.run_turn("x", 20, repo, repo)
    session.stop("done")
    first = seen(log)[0]
    assert first["home"] == str(tmp_path / "pi" / "home")
    assert first["agent"] == str(tmp_path / "pi" / "agent")
    assert first["cwd"] == str(repo.resolve()) or first["cwd"] == str(repo)
    assert first["argv"][first["argv"].index("--tools") + 1] == "read,write,edit"
    assert "HOME" in first["env"] and "PI_CODING_AGENT_DIR" in first["env"]
    assert not [n for n in first["env"] if n.startswith(("OPENAI", "ANTHROPIC", "AWS"))]


def test_a_tool_event_for_the_shell_ends_the_turn_as_a_violation(
    tmp_path, repo, runner
):
    session, _ = start(runner, tmp_path, repo, mode="tool", tool="bash")
    turn = session.run_turn("x", 20, repo, repo)
    session.stop("done")
    assert turn.end == "violation" and "bash" in turn.detail
    assert pi.tool_violations(turn.tools, repo, repo)


def test_a_turn_that_never_ends_is_stopped_at_its_time_limit(tmp_path, repo, runner):
    session, _ = start(runner, tmp_path, repo, mode="hang")
    turn = session.run_turn("x", 0.6, repo, repo)
    assert turn.end == "timeout" and "0.6 seconds" in turn.detail
    session.stop("the turn is over")
    assert session.process.poll() is not None


def test_a_pi_that_ignores_the_end_of_its_input_and_the_terminate_signal_is_killed(
    tmp_path, repo, runner
):
    session, _ = start(runner, tmp_path, repo, mode="stubborn")
    turn = session.run_turn("x", 0.5, repo, repo)
    assert turn.end == "timeout"
    session.stop("the turn is over")
    assert session.process.returncode == -9  # SIGKILL
    with pytest.raises(ProcessLookupError):
        os.killpg(session.process.pid, 0)


def test_a_pi_that_exits_in_the_middle_of_a_turn_ends_the_turn(tmp_path, repo, runner):
    session, _ = start(runner, tmp_path, repo, mode="exit")
    turn = session.run_turn("x", 20, repo, repo)
    session.stop("done")
    assert turn.end == "exited" and "ended before" in turn.detail


def test_a_line_that_is_no_json_ends_the_turn(tmp_path, repo, runner):
    session, _ = start(runner, tmp_path, repo, mode="invalid")
    turn = session.run_turn("x", 20, repo, repo)
    session.stop("done")
    assert turn.end == "invalid"


def test_a_line_of_two_megabytes_ends_the_turn(tmp_path, repo, runner):
    session, _ = start(runner, tmp_path, repo, mode="huge")
    turn = session.run_turn("x", 20, repo, repo)
    session.stop("done")
    assert turn.end == "too long" and str(pi.MAX_LINE) in turn.detail


def test_a_prompt_that_pi_refuses_ends_the_turn(tmp_path, repo, runner):
    session, _ = start(runner, tmp_path, repo, mode="refuse")
    turn = session.run_turn("x", 20, repo, repo)
    session.stop("done")
    assert turn.end == "refused" and "no model" in turn.detail


def test_a_stop_from_another_thread_ends_the_turn_with_its_reason(
    tmp_path, repo, runner
):
    import threading

    session, _ = start(runner, tmp_path, repo, mode="hang")
    threading.Timer(0.4, session.stop, args=("A step began.",)).start()
    turn = session.run_turn("x", 20, repo, repo)
    assert turn.end == "stopped" and turn.detail == "A step began."
    assert session.process.poll() is not None


# -- the tool events


def calls(*pairs) -> list[pi.ToolCall]:
    return [pi.ToolCall(name, tuple(paths)) for name, *paths in pairs]


def test_a_write_inside_the_worktree_is_no_violation(tmp_path):
    work = tmp_path / "wt"
    (work / "demo").mkdir(parents=True)
    ok = calls(
        ("write", "x.txt"),
        ("edit", "sub/y.txt"),
        ("write", str(work / "demo" / "z")),
        ("read", "/etc/hosts"),
    )
    assert pi.tool_violations(ok, work / "demo", work) == []


@pytest.mark.parametrize(
    "path",
    ["/etc/hosts", "../../outside.txt", "../../../x", "~/x", "~", "sub/../../../x"],
)
def test_a_write_or_edit_outside_the_worktree_is_a_violation(tmp_path, path):
    work = tmp_path / "wt"
    (work / "demo").mkdir(parents=True)
    for tool in ("write", "edit"):
        found = pi.tool_violations(calls((tool, path)), work / "demo", work)
        assert found and "outside the worktree" in found[0], (tool, path)


def test_a_write_through_a_link_that_leaves_the_worktree_is_a_violation(tmp_path):
    work, other = tmp_path / "wt", tmp_path / "other"
    work.mkdir()
    other.mkdir()
    (work / "link").symlink_to(other)
    assert pi.tool_violations(calls(("write", "link/x")), work, work)


def test_a_tool_that_is_not_one_of_the_three_and_a_write_without_a_path_are_violations(
    tmp_path,
):
    for name in ("bash", "grep", "codemode", "?"):
        assert pi.tool_violations(calls((name,)), tmp_path, tmp_path)
    assert pi.tool_violations([pi.ToolCall("write")], tmp_path, tmp_path)


# -- the worktree and the fingerprint of the clone


def test_the_worktree_holds_what_head_tracks_and_nothing_else(tmp_path, repo):
    (repo / "ignored").mkdir()
    (repo / "ignored" / "secret.txt").write_text("SEALEDMARK")
    (repo / "sealed").mkdir()
    (repo / "sealed" / "key.toml").write_text("SEALEDMARK")
    (repo / "a.txt").write_text("edited, not committed\n")
    work = tmp_path / "state" / "pi" / "worktree"
    base = pi.make_worktree(repo, work)
    assert base == git(repo, "rev-parse", "HEAD")
    assert sorted(p.name for p in work.iterdir()) == [".git", ".gitignore", "a.txt"]
    assert (work / "a.txt").read_text() == "one\n"
    assert "worktree" in git(repo, "worktree", "list")


def test_removing_the_worktree_leaves_no_trace_in_the_repository(tmp_path, repo):
    work = tmp_path / "state" / "pi" / "worktree"
    pi.make_worktree(repo, work)
    pi.remove_worktree(repo, work)
    assert not work.exists()
    assert git(repo, "worktree", "list").count("\n") == 0
    assert (
        not list((repo / ".git" / "worktrees").glob("*"))
        if (repo / ".git" / "worktrees").exists()
        else True
    )
    pi.remove_worktree(repo, work)  # again: nothing to do


def test_a_worktree_that_an_earlier_run_left_is_replaced_by_a_fresh_one(tmp_path, repo):
    work = tmp_path / "state" / "pi" / "worktree"
    pi.make_worktree(repo, work)
    (work / "left-over.txt").write_text("x")
    (repo / "b.txt").write_text("two\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "second")
    pi.make_worktree(repo, work)
    assert not (work / "left-over.txt").exists() and (work / "b.txt").exists()


def test_a_repository_without_a_commit_has_no_worktree(tmp_path):
    root = tmp_path / "empty"
    root.mkdir()
    git(root, "init", "-q")
    with pytest.raises(pi.PiError):
        pi.make_worktree(root, tmp_path / "wt")


def test_the_fingerprint_sees_every_change_of_the_clone(tmp_path, repo):
    before = pi.fingerprint(repo)
    assert before.differs(pi.fingerprint(repo)) == []
    (repo / "a.txt").write_text("changed\n")
    one = pi.fingerprint(repo)
    assert before.differs(one) == ["a.txt"]
    (repo / "a.txt").write_text("changed again\n")  # a file that status listed already
    assert one.differs(pi.fingerprint(repo)) == ["a.txt"]
    (repo / "new.txt").write_text("n")
    two = pi.fingerprint(repo)
    assert one.differs(two) == ["a.txt", "new.txt"] or "new.txt" in one.differs(two)
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "more")
    assert "HEAD" in two.differs(pi.fingerprint(repo))


def test_the_fingerprint_sees_a_hook_and_the_configuration_of_the_repository(
    tmp_path, repo
):
    before = pi.fingerprint(repo)
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 0\n")
    assert before.differs(pi.fingerprint(repo)) == [".git/hooks/pre-commit"]
    now = pi.fingerprint(repo)
    git(repo, "config", "core.editor", "true")
    assert ".git/config" in now.differs(pi.fingerprint(repo))


def test_a_write_into_the_clone_by_an_absolute_path_changes_the_fingerprint(
    tmp_path, repo, runner
):
    (repo / "work").mkdir()
    before = pi.fingerprint(repo)
    target = repo / "a.txt"
    session, _ = start(
        runner,
        tmp_path,
        repo / "work",
        mode="write_abs",
        abs_path=str(target),
        silent=True,
    )
    turn = session.run_turn("x", 20, repo / "work", repo / "work")
    session.stop("done")
    assert turn.end == "settled" and turn.tools == []  # nothing was announced
    assert before.differs(pi.fingerprint(repo)) == ["a.txt"]


# -- the registration with the runner


def test_a_running_pi_is_stopped_with_the_runner_of_the_server(tmp_path, repo):
    store = JobStore(tmp_path / "state")
    session, _ = start(store.runner, tmp_path, repo, mode="hang")
    assert session.process in store.runner._children and session.process.poll() is None
    store.runner.stop()
    assert session.process.wait(5) is not None
    with pytest.raises(ProcessLookupError):
        os.killpg(session.process.pid, 0)
    session.stop("cleanup")
    with pytest.raises(Busy):  # a stopping server starts no pi
        start(store.runner, tmp_path, repo)


def test_a_stopped_session_is_released_by_the_runner(tmp_path, repo, runner):
    session, _ = start(runner, tmp_path, repo)
    session.stop("done")
    assert session.process not in runner._children
    session.stop("again")  # safe
