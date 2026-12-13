# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The module that talks to pi, tested against a FAKE pi (``tests/fake_pi.py``).

The real pi is never started. The fake speaks the JSON-lines protocol of ``pi --mode rpc`` and
does nothing else. Each guard of `babregen_slm.pi` has a test here that was seen to fail when
the guard was taken out.
"""

from __future__ import annotations

import ast
import inspect
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import fake_pi
import pytest
from conftest import git

from babregen_slm import pi
from babregen_slm.ui.jobs import Busy, JobStore

SOURCE = Path(pi.__file__)


needs_sandbox = pytest.mark.skipif(
    pi.sandbox() == "none",
    reason="this system has no OS sandbox, so pi is not offered and no session starts",
)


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


def rules(tmp_path, hidden=(), port=1234) -> str:
    """The profile for the directory ``<tmp_path>/pi``, as the pages make it."""
    return pi.profile(tmp_path / "pi", list(hidden), tmp_path / "approvals", port)


def start(runner, tmp_path, cwd=None, hidden=(), **behaviour):
    """A session with the fake pi, started as the pages start it: through `start_line`, so
    inside the sandbox. Returns it and the log of its standard error."""
    log = tmp_path / "fake.log"
    exe = fake_pi.install(tmp_path / "bin", log=True, **behaviour)
    base = tmp_path / "pi"
    made = pi.prepare(base, "http://127.0.0.1:1234", "m-1", None)
    work = base / "worktree"
    work.mkdir(exist_ok=True)
    argv = pi.start_line(
        str(exe), made.agent, "m-1", made.prompt, rules(tmp_path, hidden)
    )
    session = pi.Session.start(
        runner.spawn,
        argv,
        cwd or work,
        pi.child_env(made.agent, made.home, made.tmp),
        log,
        runner.release,
    )
    return session, log


def seen(log: Path) -> list[dict]:
    if not log.exists():
        return []
    return [json.loads(x) for x in log.read_text().splitlines() if x.startswith("{")]


# -- the start line


@pytest.fixture(autouse=True)
def _sandbox_of_the_tests(monkeypatch):
    """The start line needs a sandbox. The tests of the line itself run on every system, so
    that they are made with a stand-in for the answer of `sandbox`; the tests that start a
    process are skipped where there is none (`needs_sandbox`), and they do not use this.
    """
    real = pi.sandbox()
    monkeypatch.setattr(
        pi, "sandbox", lambda: real if real != "none" else "sandbox-exec"
    )


def line(tmp_path, model="m-1", agent=None) -> list[str]:
    agent = agent or tmp_path / "pi" / "agent"
    return pi.start_line(
        "/usr/bin/pi",
        agent,
        model,
        tmp_path / "pi" / "agent" / "system-prompt.md",
        rules(tmp_path),
    )


def test_the_tools_of_the_start_line_are_exactly_read_write_and_edit(tmp_path):
    argv = line(tmp_path)
    assert argv[argv.index("--tools") + 1] == "read,write,edit"
    assert argv.count("--tools") == 1
    assert "bash" not in " ".join(argv[3:])  # the profile names the shell: to deny it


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


@pytest.mark.parametrize(
    "model",
    ["-x", "--tools", "", "m\n--tools", "m\0", "lmstudio/m", "a b", "m;ls", "m$x"],
)
def test_a_model_that_would_be_read_as_an_option_is_refused(tmp_path, model):
    with pytest.raises(pi.Refused):
        line(tmp_path, model=model)


@pytest.mark.parametrize("path", [Path("-agent"), Path("relative/agent")])
def test_a_path_that_is_not_absolute_or_begins_with_a_dash_is_refused(tmp_path, path):
    with pytest.raises(pi.Refused):
        line(tmp_path, agent=path)
    with pytest.raises(pi.Refused):
        pi.start_line("-pi", tmp_path, "m", tmp_path / "p", rules(tmp_path))


def test_the_environment_of_pi_holds_its_own_home_and_nothing_secret(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("OPENAI_API_KEY", "SECRETMARK")
    monkeypatch.setenv("PI_OFFLINE", "0")
    monkeypatch.setenv("TMPDIR", "/somewhere/else")
    env = pi.child_env(tmp_path / "agent", tmp_path / "home", tmp_path / "tmp")
    assert env["TMPDIR"] == str(tmp_path / "tmp")  # the one place that it may write to
    assert env["HOME"] == str(tmp_path / "home")
    assert env["PI_CODING_AGENT_DIR"] == str(tmp_path / "agent")
    assert "SECRETMARK" not in json.dumps(env) and "PI_OFFLINE" not in env


def test_the_configuration_of_the_agent_is_written_below_the_state_directory(tmp_path):
    base = tmp_path / "state" / "pi"
    made = pi.prepare(base, "http://127.0.0.1:1234", "qwen-3", 16384)
    agent, prompt, home = made.agent, made.prompt, made.home
    models = json.loads((agent / "models.json").read_text())
    entry = models["providers"]["lmstudio"]
    assert entry["baseUrl"] == "http://127.0.0.1:1234/v1"
    assert entry["api"] == "openai-completions" and entry["apiKey"] == "lmstudio"
    assert entry["models"] == [
        {"id": "qwen-3", "contextWindow": 16384, "maxTokens": 8192}
    ]
    assert all(base in p.parents for p in (agent, prompt, home, made.tmp))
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
    pi.send(sink, {"id": "t", "type": "prompt", "message": "line one\nline two \u2028"})
    pi.send(sink, {"type": "abort"})
    lines = sink.data.split(b"\n")
    assert len(lines) == 3 and lines[2] == b""
    assert json.loads(lines[0])["message"] == "line one\nline two \u2028"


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


def test_the_session_has_no_other_way_to_write_to_pi_than_send():
    """The two writes of the module are the one inside `send` and the one that keeps the
    standard error of pi in a log file."""
    tree = ast.parse(SOURCE.read_text())
    where = []
    for function in ast.walk(tree):
        if isinstance(function, ast.FunctionDef):
            for node in ast.walk(function):
                if isinstance(node, ast.Attribute) and node.attr in (
                    "write",
                    "writelines",
                    "communicate",
                ):
                    where.append(function.name)
    assert sorted(where) == ["_drain", "send"], where


# -- a turn


@needs_sandbox
def test_a_normal_turn_collects_the_text_and_the_tool_events(tmp_path, runner):
    session, log = start(runner, tmp_path, files={"new.txt": "hello\n"})
    work = tmp_path / "pi" / "worktree"
    turn = session.run_turn("do it", 20, work, work)
    session.stop("the turn is over")
    assert turn.end == "settled" and turn.text == "I changed it. <b>done</b>"
    assert turn.tools == [pi.ToolCall("write", ("new.txt",))]
    assert (work / "new.txt").read_text() == "hello\n"
    kinds = [x["received"] for x in seen(log) if "received" in x]
    assert kinds[:1] == ["prompt"] and "abort" in kinds
    assert {"input": "closed"} in seen(log)  # closing the input ends it
    assert session.process.poll() is not None


@needs_sandbox
def test_pi_gets_its_own_home_and_agent_directory_and_the_flags_of_the_line(
    tmp_path, runner
):
    session, log = start(runner, tmp_path)
    work = tmp_path / "pi" / "worktree"
    session.run_turn("x", 20, work, work)
    session.stop("done")
    first = seen(log)[0]
    assert first["home"] == str(tmp_path / "pi" / "home")
    assert first["agent"] == str(tmp_path / "pi" / "agent")
    assert Path(first["cwd"]).resolve() == work.resolve()
    assert first["argv"][first["argv"].index("--tools") + 1] == "read,write,edit"
    assert "HOME" in first["env"] and "PI_CODING_AGENT_DIR" in first["env"]
    assert "TMPDIR" in first["env"]
    assert not [n for n in first["env"] if n.startswith(("OPENAI", "ANTHROPIC", "AWS"))]


@needs_sandbox
def test_a_tool_event_for_the_shell_ends_the_turn_as_a_violation(tmp_path, runner):
    session, _ = start(runner, tmp_path, mode="tool", tool="bash")
    work = tmp_path / "pi" / "worktree"
    turn = session.run_turn("x", 20, work, work)
    session.stop("done")
    assert turn.end == "violation" and "bash" in turn.detail
    assert pi.tool_violations(turn.tools, work, work)


@needs_sandbox
def test_a_turn_that_never_ends_is_stopped_at_its_time_limit(tmp_path, runner):
    session, _ = start(runner, tmp_path, mode="hang")
    work = tmp_path / "pi" / "worktree"
    turn = session.run_turn("x", 0.6, work, work)
    assert turn.end == "timeout" and "0.6 seconds" in turn.detail
    session.stop("the turn is over")
    assert session.process.poll() is not None


@needs_sandbox
def test_a_pi_that_ignores_the_end_of_its_input_and_the_terminate_signal_is_killed(
    tmp_path, runner
):
    session, _ = start(runner, tmp_path, mode="stubborn")
    work = tmp_path / "pi" / "worktree"
    turn = session.run_turn("x", 0.5, work, work)
    assert turn.end == "timeout"
    session.stop("the turn is over")
    assert session.process.returncode == -9  # SIGKILL
    with pytest.raises(ProcessLookupError):
        os.killpg(session.process.pid, 0)


@needs_sandbox
@pytest.mark.parametrize(
    ("mode", "end", "word"),
    [
        ("exit", "exited", "ended before"),
        ("invalid", "invalid", ""),
        ("huge", "too long", str(pi.MAX_LINE)),
        ("refuse", "refused", "no model"),
    ],
)
def test_a_pi_that_exits_or_breaks_the_protocol_ends_the_turn(
    tmp_path, runner, mode, end, word
):
    session, _ = start(runner, tmp_path, mode=mode)
    work = tmp_path / "pi" / "worktree"
    turn = session.run_turn("x", 20, work, work)
    session.stop("done")
    assert turn.end == end and word in turn.detail


@needs_sandbox
def test_a_stop_from_another_thread_ends_the_turn_with_its_reason(tmp_path, runner):
    session, _ = start(runner, tmp_path, mode="hang")
    work = tmp_path / "pi" / "worktree"
    threading.Timer(0.4, session.stop, args=("A step began.",)).start()
    turn = session.run_turn("x", 20, work, work)
    assert turn.end == "stopped" and turn.detail == "A step began."
    assert session.process.poll() is not None


# -- I2: a stop returns only when pi is dead, for every caller


@needs_sandbox
def test_a_second_caller_of_stop_returns_only_after_the_process_is_gone(
    tmp_path, runner, monkeypatch
):
    """Seen to fail with the old ``_done`` flag: the second caller returned at once, while
    the stubborn pi still lived."""
    monkeypatch.setattr(pi, "GRACE_SECONDS", 1.0)
    session, _ = start(runner, tmp_path, mode="stubborn")
    work = tmp_path / "pi" / "worktree"
    session.run_turn("x", 0.5, work, work)
    pid = session.process.pid
    first = threading.Thread(target=session.stop, args=("one",))
    first.start()
    time.sleep(0.3)  # the first stop is in its grace time: pi ignores the signals
    assert not first.is_alive() or session.process.poll() is None
    started = time.monotonic()
    session.stop("two")  # the second caller
    assert session.process.poll() is not None
    with pytest.raises(ProcessLookupError):
        os.killpg(pid, 0)
    assert time.monotonic() - started > 0.2  # it waited for the first stop
    first.join()


@needs_sandbox
def test_stop_waits_for_the_children_of_pi_too(tmp_path, runner):
    session, _ = start(runner, tmp_path, mode="hang")
    session.stop("done")
    with pytest.raises(ProcessLookupError):
        os.killpg(session.process.pid, 0)


# -- L5, L1: the pipes of pi are bounded


@needs_sandbox
def test_the_lines_of_pi_wait_in_a_bounded_queue_and_pi_is_held_back(
    tmp_path, runner, monkeypatch
):
    """Seen to fail with the unbounded queue: 5000 lines were queued without a reader."""
    session, _ = start(runner, tmp_path, mode="flood", lines=5000)
    send_prompt = threading.Thread(
        target=lambda: pi.send(
            session.process.stdin, {"id": "t", "type": "prompt", "message": "x"}
        )
    )
    send_prompt.start()
    time.sleep(1.5)  # nobody calls run_turn: nobody reads
    assert session._lines.qsize() <= pi.QUEUE_LINES
    session.stop("done")
    send_prompt.join()
    assert session.process.poll() is not None


@needs_sandbox
def test_the_standard_error_of_pi_is_kept_up_to_a_limit(tmp_path, runner, monkeypatch):
    """Seen to fail without the cap: three megabytes were kept."""
    monkeypatch.setattr(pi, "MAX_STDERR", 100_000)
    session, log = start(runner, tmp_path, mode="noisy", megabytes=3)
    work = tmp_path / "pi" / "worktree"
    session.run_turn("x", 3, work, work)
    session.stop("done")
    assert 0 < log.stat().st_size <= 100_000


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
        ("write", "~tilde-at-the-end"),
        ("read", "/etc/hosts"),
    )
    assert pi.tool_violations(ok, work / "demo", work) == []


@pytest.mark.parametrize(
    "path",
    [
        "/etc/hosts",
        "../../outside.txt",
        "../../../x",
        "~/x",
        "~",
        "sub/../../../x",
        # the forms that pi turns into another path before it opens the file
        "@/Users/x/.zshrc",
        "@~/.zshrc",
        "@@/etc/hosts",
        "file:///etc/x",
        "@file:///etc/x",
        "file://localhost/etc/x",
        "http://example.org/x",
        "x\x00y",
        "x\ny",
        "x\x1b[31m",
        "x\x7f",
        "x\u0085y",
        "../../../config",  # the worktree sits inside .git
    ],
)
def test_a_write_or_edit_in_a_form_that_leaves_the_worktree_or_cannot_be_judged_is_a_violation(
    tmp_path, path
):
    """Seen to fail with the old check, which did none of pi's normalisation: ``@/Users/x``,
    ``@~/x`` and ``file:///etc/x`` were taken as paths inside the worktree."""
    work = tmp_path / "wt"
    (work / "demo").mkdir(parents=True)
    for tool in ("write", "edit"):
        found = pi.tool_violations(calls((tool, path)), work / "demo", work)
        assert found and "outside the worktree" in found[0], (tool, path)
        assert "\x00" not in found[0] and "\x1b" not in found[0]  # shown visibly


def test_the_normalisation_of_the_path_follows_the_code_of_pi():
    """What ``normalizePath`` of ``dist/utils/paths.js`` does, in its order."""
    assert pi._pi_path("@a/b") == "a/b"
    assert pi._pi_path("@@a") == "@a"  # one prefix only: the rest is judged as it is
    assert pi._pi_path("\u00a0\u2003x") == "  x"
    assert pi._pi_path("file:///a%20b/c") == "/a b/c"
    assert pi._pi_path("~/x") == "~/x"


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


# -- the fingerprint of the clone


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


def test_the_fingerprint_sees_a_hook_the_attributes_and_the_configuration(
    tmp_path, repo
):
    before = pi.fingerprint(repo)
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\nexit 0\n")
    assert before.differs(pi.fingerprint(repo)) == [".git/hooks/pre-commit"]
    now = pi.fingerprint(repo)
    git(repo, "config", "core.editor", "true")
    assert ".git/config" in now.differs(pi.fingerprint(repo))
    again = pi.fingerprint(repo)
    (repo / ".git" / "info" / "attributes").write_text("* filter=x\n")
    assert again.differs(pi.fingerprint(repo)) == [".git/info/attributes"]


def test_the_guards_are_read_without_git(repo, monkeypatch):
    """The comparison that comes before any git command looks at the clone."""
    monkeypatch.setattr(
        pi, "run_git", lambda *a, **k: pytest.fail("git must not run for the guards")
    )
    found = pi.guards(repo / ".git")
    assert ".git/config" in found and ".git/info/attributes" in found


# -- B1: the start is one function, and it cannot make a line without the sandbox


def test_the_line_begins_with_the_sandbox_and_the_profile_is_one_argument(tmp_path):
    argv = line(tmp_path)
    assert argv[:2] == [pi.SANDBOX_EXEC, "-p"] and argv[2].startswith("(version 1)\n")
    assert argv[3] == "/usr/bin/pi" and argv.count("(version 1)\n") == 0
    assert pi.SANDBOX_EXEC == "/usr/bin/sandbox-exec"


def test_without_a_sandbox_no_line_is_made(tmp_path, monkeypatch):
    monkeypatch.setattr(pi, "sandbox", lambda: "none")
    with pytest.raises(pi.Refused, match="sandbox of macOS"):
        line(tmp_path)


@pytest.mark.parametrize(
    "rules_text", ["", "(version 1)\n(allow default)\n", "x\n(deny file-write*)"]
)
def test_a_text_that_is_no_profile_that_denies_writing_is_no_profile(
    tmp_path, rules_text
):
    with pytest.raises(pi.Refused):
        pi.start_line("/usr/bin/pi", tmp_path / "a", "m", tmp_path / "p", rules_text)


def test_a_session_cannot_be_started_with_a_line_that_is_not_made_by_start_line(
    tmp_path, runner
):
    spawned = []
    plain = ["/bin/sh", "-c", "echo hi"]
    for argv in (plain, [pi.SANDBOX_EXEC, "-p"], [pi.SANDBOX_EXEC, "-f", "x", "y"]):
        with pytest.raises(pi.Refused):
            pi.Session.start(
                lambda *a: spawned.append(a), argv, tmp_path, {}, None, runner.release
            )
    assert spawned == []


def test_nothing_switches_the_sandbox_off(monkeypatch):
    """No parameter, no flag and no variable of the environment reaches `sandbox`,
    `start_line` or `Session.start`; the only places that read the environment are the
    two functions that make the environment of a child."""
    tree = ast.parse(SOURCE.read_text())
    readers = {
        f.name
        for f in ast.walk(tree)
        if isinstance(f, ast.FunctionDef)
        for n in ast.walk(f)
        if isinstance(n, ast.Attribute) and n.attr in ("environ", "getenv")
    }
    assert readers == {"child_env", "_git_env"}
    assert inspect.signature(pi.sandbox).parameters == {}
    for name in ("PI_SANDBOX", "BABREGEN_SLM_NO_SANDBOX", "NO_SANDBOX"):
        monkeypatch.setenv(name, "0")
    real = pi.sandbox()
    assert pi.sandbox() == real


def test_the_pages_start_pi_through_start_line_only():
    """One call of `start_line` and one of `Session.start` in the pages, and the second is
    given the first's result."""
    from babregen_slm.ui import pi_pages

    tree = ast.parse(Path(pi_pages.__file__).read_text())
    calls_found = {
        ast.unparse(n.func)
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    starts = [
        ast.unparse(n)
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and ast.unparse(n.func) == "pi.Session.start"
    ]
    assert len(starts) == 1 and "argv" in starts[0]
    assigned = [
        ast.unparse(n.value)
        for n in ast.walk(tree)
        if isinstance(n, ast.Assign)
        and isinstance(n.targets[0], ast.Name)
        and n.targets[0].id == "argv"
    ]
    assert len(assigned) == 1 and assigned[0].startswith("pi.start_line(")
    assert "subprocess.Popen" not in calls_found


# -- the endpoint and the model


@pytest.mark.parametrize(
    ("endpoint", "url", "port"),
    [
        ("http://127.0.0.1:1234", "http://127.0.0.1:1234/v1", 1234),
        ("http://localhost:1234/", "http://127.0.0.1:1234/v1", 1234),
        ("http://localhost:1234/v1", "http://127.0.0.1:1234/v1", 1234),
        ("localhost:4321", "http://127.0.0.1:4321/v1", 4321),
        ("http://[::1]:1234", "http://[::1]:1234/v1", 1234),
        ("http://LOCALHOST", "http://127.0.0.1:80/v1", 80),
        ("https://127.0.0.1", "https://127.0.0.1:443/v1", 443),
    ],
)
def test_a_model_server_on_this_machine_is_given_to_pi_as_an_address(
    endpoint, url, port
):
    assert pi.local_endpoint(endpoint) == (url, port)


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://192.168.1.5:1234",
        "http://example.org:1234",
        "http://127.0.0.2:1234",
        "http://localhost.evil.example:1234",
        "ftp://localhost:21",
        "http://127.0.0.1:99999",
        "",
    ],
)
def test_a_model_server_that_is_not_on_this_machine_is_refused(endpoint):
    with pytest.raises(pi.Refused):
        pi.local_endpoint(endpoint)


def test_prepare_refuses_a_server_that_is_not_on_this_machine(tmp_path):
    with pytest.raises(pi.Refused, match="not on this machine"):
        pi.prepare(tmp_path / "pi", "http://10.0.0.5:1234", "m", None)
    assert not (tmp_path / "pi" / "agent").exists()


@pytest.mark.parametrize("model", ["org/model", "a b", "m\u00e9", "-m", "m/", "../m"])
def test_a_model_with_a_slash_or_another_sign_pi_cannot_take_is_refused_with_a_sentence(
    tmp_path, model
):
    with pytest.raises(pi.Refused, match="provider/id"):
        pi.prepare(tmp_path / "pi", "http://127.0.0.1:1", model, None)
    with pytest.raises(pi.Refused, match="provider/id"):
        line(tmp_path, model=model)


@pytest.mark.parametrize("model", ["qwen3-4b", "qwen2.5-coder:7b", "Llama_3.1", "m-1"])
def test_a_plain_model_identifier_is_taken(tmp_path, model):
    pi.prepare(tmp_path / "pi", "http://127.0.0.1:1", model, None)
    assert model in line(tmp_path, model=model)


# -- I4: fresh state for every turn


def test_nothing_that_pi_left_reaches_the_next_turn(tmp_path):
    """Seen to fail with ``mkdir(exist_ok=True)``: the ``settings.json`` was still there."""
    base = tmp_path / "state" / "pi"
    made = pi.prepare(base, "http://127.0.0.1:1234", "m", None)
    (made.agent / "settings.json").write_text('{"left": true}')
    (made.home / ".cache").mkdir()
    (made.home / ".cache" / "x").write_text("x")
    (made.tmp / "scratch").write_text("x")
    (made.agent / "locked").mkdir()
    (made.agent / "locked" / "f").write_text("x")
    (made.agent / "locked").chmod(0)
    again = pi.prepare(base, "http://127.0.0.1:1234", "m", None)
    assert again == made
    assert not (again.agent / "settings.json").exists()
    assert list(again.home.iterdir()) == [] and list(again.tmp.iterdir()) == []
    assert sorted(p.name for p in again.agent.iterdir()) == [
        "models.json",
        "system-prompt.md",
    ]


def test_a_directory_of_pi_that_is_a_link_is_removed_as_a_link_and_not_followed(
    tmp_path,
):
    base = tmp_path / "state" / "pi"
    other = tmp_path / "other"
    other.mkdir()
    (other / "precious").write_text("keep")
    pi.prepare(base, "http://127.0.0.1:1234", "m", None)
    (base / "home").rmdir()
    (base / "home").symlink_to(other)
    made = pi.prepare(base, "http://127.0.0.1:1234", "m", None)
    assert not made.home.is_symlink() and (other / "precious").read_text() == "keep"


def test_a_base_directory_that_is_a_link_is_refused(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "pi").symlink_to(tmp_path / "real")
    with pytest.raises(pi.Refused, match="is a link"):
        pi.prepare(tmp_path / "pi", "http://127.0.0.1:1234", "m", None)


# -- the registration with the runner


@needs_sandbox
def test_a_running_pi_is_stopped_with_the_runner_of_the_server(tmp_path):
    store = JobStore(tmp_path / "state")
    session, _ = start(store.runner, tmp_path, mode="hang")
    assert session.process in store.runner._children and session.process.poll() is None
    store.runner.stop()
    assert session.process.wait(5) is not None
    with pytest.raises(ProcessLookupError):
        os.killpg(session.process.pid, 0)
    session.stop("cleanup")
    with pytest.raises(Busy):  # a stopping server starts no pi
        start(store.runner, tmp_path)


@needs_sandbox
def test_a_stopped_session_is_released_by_the_runner(tmp_path, runner):
    session, _ = start(runner, tmp_path)
    session.stop("done")
    assert session.process not in runner._children
    session.stop("again")  # safe


# -- I6: a pi that an earlier server left


@needs_sandbox
def test_a_pi_that_a_server_left_running_is_stopped_when_the_next_server_starts(
    tmp_path, runner
):
    """The record is written when pi starts. A server that dies leaves pi and the record;
    the next one finds the same process and stops it."""
    session, _ = start(runner, tmp_path, mode="hang")
    base = tmp_path / "pi"
    pi.record_process(base, session.process)
    pid = session.process.pid
    assert json.loads((base / "process.json").read_text())["pid"] == pid
    assert pi.recover(base) is True  # the new server
    session.process.wait(5)
    with pytest.raises(ProcessLookupError):
        os.killpg(pid, 0)
    assert not (base / "process.json").exists()
    session.stop("cleanup")


def test_a_record_of_a_process_that_is_not_pi_never_kills_it(tmp_path):
    """Seen to fail without the check of the start time and the command line: a reused pid
    would have been killed."""
    base = tmp_path / "pi"
    base.mkdir()
    sleeper = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        for record in (
            {
                "pid": sleeper.pid,
                "started": pi._ps(sleeper.pid, "lstart"),
            },  # no state dir
            {
                "pid": sleeper.pid,
                "started": "Mon Jan  1 00:00:00 2001",
            },  # another start
            {"pid": sleeper.pid, "started": ""},
            {"pid": os.getpid(), "started": pi._ps(os.getpid(), "lstart")},
            {"pid": 1, "started": "x"},
            {"pid": "x"},
        ):
            (base / "process.json").write_text(
                json.dumps({**record, "state": str(base)})
            )
            assert pi.recover(base) is False
            assert sleeper.poll() is None
            assert not (base / "process.json").exists()
    finally:
        sleeper.kill()
        sleeper.wait()


def test_a_missing_or_broken_record_stops_nothing(tmp_path):
    base = tmp_path / "pi"
    base.mkdir()
    assert pi.recover(base) is False
    (base / "process.json").write_text("not json")
    assert pi.recover(base) is False and not (base / "process.json").exists()


# -- the removal of a tree that a program built


def deep_tree(root: Path, levels: int, name: str = "d" * 100) -> None:
    """`levels` nested directories, made through one descriptor, so that no path is longer
    than the system allows to be named at once."""
    root.mkdir()
    descriptor = os.open(root, os.O_RDONLY)
    for _ in range(levels):
        os.mkdir(name, dir_fd=descriptor)
        inner = os.open(name, os.O_RDONLY, dir_fd=descriptor)
        os.close(descriptor)
        descriptor = inner
    with os.fdopen(
        os.open("leaf", os.O_WRONLY | os.O_CREAT, 0o644, dir_fd=descriptor), "w"
    ) as leaf:
        leaf.write("x")
    os.close(descriptor)


def test_a_tree_300_levels_deep_with_long_names_is_removed(tmp_path):
    """Seen to fail: a path of 30000 characters made every call by path answer "File name
    too long", and the removal failed for good."""
    root = tmp_path / "deep"
    deep_tree(root, 300)
    pi.wipe(root)
    assert not root.exists()


def test_a_read_only_directory_and_one_with_no_permission_are_removed(tmp_path):
    root = tmp_path / "tree"
    (root / "ro" / "inner").mkdir(parents=True)
    (root / "ro" / "f").write_text("x")
    (root / "none").mkdir()
    (root / "none" / "g").write_text("x")
    (root / "ro" / "inner").chmod(0o500)
    (root / "ro").chmod(0o500)
    (root / "none").chmod(0)
    pi.wipe(root)
    assert not root.exists()


def test_a_link_inside_the_tree_is_removed_as_a_link_and_its_target_is_not_touched(
    tmp_path,
):
    other = tmp_path / "other"
    (other / "locked").mkdir(parents=True)
    (other / "locked" / "precious").write_text("keep")
    (other / "locked").chmod(0o500)
    root = tmp_path / "tree"
    root.mkdir()
    (root / "to-other").symlink_to(other)
    (root / "to-file").symlink_to(other / "locked" / "precious")
    try:
        pi.wipe(root)
        assert not root.exists()
        assert (other / "locked" / "precious").read_text() == "keep"
        assert (other / "locked").stat().st_mode & 0o777 == 0o500
    finally:
        (other / "locked").chmod(0o700)


def test_a_file_that_cannot_be_removed_is_reported_by_its_path_and_the_rest_goes(
    tmp_path,
):
    root = tmp_path / "tree"
    root.mkdir()
    stuck = root / "stuck.txt"
    stuck.write_text("x")
    (root / "other.txt").write_text("x")
    subprocess.run(["chflags", "uchg", str(stuck)], check=True)
    try:
        with pytest.raises(pi.PiError, match="stuck.txt"):
            pi.wipe(root)
        assert not (root / "other.txt").exists()
    finally:
        subprocess.run(["chflags", "nouchg", str(stuck)], check=True)
    pi.wipe(root)
    assert not root.exists()


def test_a_link_at_the_root_is_unlinked_and_not_followed(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "precious").write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(other)
    pi.wipe(link)
    assert not link.is_symlink() and (other / "precious").read_text() == "keep"
    pi.wipe(tmp_path / "nothing")  # nothing there: nothing to do


@pytest.mark.parametrize("what", ["link", "dangling", "file"])
def test_prepare_makes_real_directories_whatever_a_program_left_in_their_place(
    tmp_path, what
):
    base = tmp_path / "state" / "pi"
    other = tmp_path / "other"
    other.mkdir()
    (other / "precious").write_text("keep")
    pi.prepare(base, "http://127.0.0.1:1234", "m", None)
    for name in ("agent", "home", "tmp"):
        pi.wipe(base / name)
        if what == "link":
            (base / name).symlink_to(other)
        elif what == "dangling":
            (base / name).symlink_to(tmp_path / "nowhere")
        else:
            (base / name).write_text("x")
    made = pi.prepare(base, "http://127.0.0.1:1234", "m", None)
    for directory in (made.agent, made.home, made.tmp):
        assert directory.is_dir() and not directory.is_symlink()
    assert (other / "precious").read_text() == "keep"


# -- a deeply nested line is an invalid line


@needs_sandbox
def test_a_line_that_nests_deeper_than_the_parser_allows_is_an_invalid_line(
    tmp_path, runner
):
    """Seen to fail: the turn raised ``RecursionError``."""
    session, _ = start(runner, tmp_path, mode="deep")
    try:
        turn = session.run_turn(
            "x", 30, tmp_path / "pi" / "worktree", tmp_path / "pi" / "worktree"
        )
    finally:
        session.stop("done")
    assert turn.end == "invalid"


# -- a pi that an earlier server left, found by the path that the profile holds


@pytest.mark.parametrize("through", ["alias in the record", "alias in the command"])
def test_recover_compares_the_resolved_paths_both_ways(tmp_path, through):
    """Seen to fail: ``str(base)`` was looked for in a command line that holds the resolved
    path, because the profile is written from resolved paths."""
    real = tmp_path / "real" / "pi"
    real.mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path / "real")
    in_record, in_command = (
        (alias / "pi", real)
        if through == "alias in the record"
        else (real, alias / "pi")
    )
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", str(in_command)],
        start_new_session=True,
    )
    try:
        record = {
            "pid": process.pid,
            "started": pi._ps(process.pid, "lstart"),
            "state": str(in_record),
        }
        in_record.mkdir(exist_ok=True)
        (in_record / "process.json").write_text(json.dumps(record))
        assert pi.recover(in_record) is True
        assert process.wait(10) is not None
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


# -- the session checks the profile it is given


REQUIRED = [
    "(deny file-write*)", "(deny file-read-data", "(deny file-read* file-write*",
    "(deny network*)", "(allow network-outbound", "(deny signal)",
    "(deny mach-lookup (global-name-prefix", "(deny process-exec",
    "(deny file-write-unlink",
]  # fmt: skip


@pytest.mark.parametrize("prefix", REQUIRED)
def test_a_profile_without_a_rule_that_the_design_relies_on_is_refused_by_both_functions(
    tmp_path, runner, prefix
):
    """Seen to fail: only ``(deny file-write*)`` was looked for."""
    kept = [x for x in rules(tmp_path).splitlines() if not x.startswith(prefix)]
    weak = "\n".join(kept) + "\n"
    assert len(kept) < len(rules(tmp_path).splitlines())
    with pytest.raises(pi.Refused):
        pi.start_line("/usr/bin/pi", tmp_path / "a", "m", tmp_path / "p", weak)
    spawned = []
    argv = [pi.SANDBOX_EXEC, "-p", weak, "/usr/bin/pi"]
    with pytest.raises(pi.Refused):
        pi.Session.start(
            lambda *a: spawned.append(a), argv, tmp_path, {}, None, runner.release
        )
    assert spawned == []


def test_a_profile_whose_guards_come_before_the_allowances_is_refused(tmp_path, runner):
    lines = rules(tmp_path).splitlines()
    guard = next(x for x in lines if x.startswith("(deny file-write-unlink"))
    moved = [x for x in lines if x != guard]
    moved.insert(3, guard)
    with pytest.raises(pi.Refused):
        pi.start_line(
            "/usr/bin/pi", tmp_path / "a", "m", tmp_path / "p", "\n".join(moved) + "\n"
        )


def test_the_profile_that_the_pages_build_passes_the_check_of_the_session(
    tmp_path, runner
):
    argv = pi.start_line(
        "/usr/bin/pi", tmp_path / "a", "m", tmp_path / "p", rules(tmp_path)
    )
    spawned = []
    with pytest.raises(StopIteration):
        pi.Session.start(
            lambda *a: (_ for _ in ()).throw(StopIteration()),
            argv,
            tmp_path,
            {},
            None,
            runner.release,
        )
    assert spawned == []


def test_the_path_of_the_user_secrets_is_the_home_of_the_account_and_not_the_one_of_pi(
    tmp_path,
):
    text = rules(tmp_path)
    assert f'{tmp_path / "pi" / "home"}/.ssh' not in text and '/.ssh"))' in text
