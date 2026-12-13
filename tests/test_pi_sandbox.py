# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The sandbox of pi: what the profile denies, proved with the real ``sandbox-exec``.

The real pi and Node are never started. A small Python program stands in for pi: it tries one
write, one read or one connection and says how it ended, inside the same profile that the
pages build with `babregen_slm.pi.profile`. Each test names a thing that pi must not do and
shows that the system refuses it before it happens. The tests of the mutation (``test_without_...``)
take one rule out of the profile and show that the same attempt then succeeds, so that a test
cannot pass for another reason.

These tests run on macOS only, where ``/usr/bin/sandbox-exec`` is: elsewhere pi is not offered.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from babregen_slm import pi

pytestmark = pytest.mark.skipif(
    pi.sandbox() != "sandbox-exec",
    reason="no sandbox-exec on this system: pi is not offered, and there is nothing to test",
)

PROBE = r"""
import socket, sys
op, target = sys.argv[1], sys.argv[2]
try:
    if op == "write":
        with open(target, "w") as handle:
            handle.write("written by the probe\n")
    elif op == "append":
        with open(target, "a") as handle:
            handle.write("appended by the probe\n")
    elif op == "read":
        with open(target) as handle:
            handle.read()
    elif op == "list":
        import os
        os.listdir(target)
    elif op == "mkdir":
        import os
        os.makedirs(target)
    elif op == "unlink":
        import os
        os.unlink(target)
    elif op == "stat":
        import os
        os.stat(target)
    elif op == "rmdir":
        import os
        os.rmdir(target)
    elif op == "rename":
        import os
        first, second = target.split("|")
        os.rename(first, second)
    elif op == "symlink":
        import os
        first, second = target.split("|")
        os.symlink(first, second)
    elif op == "kill":
        import os
        os.kill(int(target), 9)
    elif op == "http":
        import urllib.request
        with urllib.request.urlopen(target, timeout=5) as reply:
            reply.read()
    elif op == "connect":
        socket.create_connection(("127.0.0.1", int(target)), timeout=5).close()
    elif op == "connect-name":
        socket.create_connection(("localhost", int(target)), timeout=5).close()
    elif op == "realpath":
        import os
        os.path.realpath(target)
except PermissionError:
    sys.exit(3)
except OSError as exc:
    print(exc)
    sys.exit(4)
"""


class Place:
    """A project as the interface knows it: ``top/demo`` in the repository ``top``, the state
    directory below the git directory, and the directories that the sandbox leaves open.
    """

    def __init__(self, tmp_path: Path) -> None:
        self.top = tmp_path / "outer"
        self.root = self.top / "demo"
        self.git_dir = self.top / ".git"
        self.state = self.git_dir / "babregen-ui" / "demo-1234"
        self.base = self.state / "pi"
        self.approvals = tmp_path / "home" / ".config" / "babregen"
        self.scratch = tmp_path / "scratch-home"
        self.userhome = tmp_path / "userhome"
        for directory in (
            self.root / "regen" / "runs" / "x" / "sealed",
            self.root / "src",
            self.git_dir,
            self.state / "jobs",
            self.scratch,
            self.userhome,
            *(self.base / name for name in ("worktree", "agent", "home", "tmp")),
        ):
            directory.mkdir(parents=True)
        (self.root / "regen/runs/x/sealed/a.toml").write_text("SEALEDMARK\n")
        (self.root / "src/a.py").write_text("print(1)\n")
        (self.git_dir / "config").write_text("[core]\n")
        (self.state / "machine.toml").write_text("[local]\n")
        (self.base / "stderr.log").write_text("log\n")
        (self.base / "worktree" / "w.txt").write_text("in the worktree\n")
        self.port = free_port()

    def rules(self, port: int | None = None, **more) -> str:
        hidden = [self.top, self.root, self.git_dir]
        more.setdefault("keep", [Path(sys.executable)])  # a Python below ~/.local/share
        return pi.profile(self.base, hidden, self.approvals, port or self.port, **more)

    def own(self, **more) -> str:
        """The profile for the fake home of the user in ``userhome``."""
        return self.rules(home=self.userhome, **more)


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def place(tmp_path):
    # the temporary directory is reached through a link, as /tmp is on macOS
    real = tmp_path.resolve()
    return Place(real)


def run_in(rules: str, *argv: str) -> subprocess.CompletedProcess[str]:
    """Run `argv` in the sandbox with `rules`."""
    return subprocess.run(
        [pi.SANDBOX_EXEC, "-p", rules, *argv],
        capture_output=True, text=True, check=False, timeout=60,
    )  # fmt: skip


def attempt(rules: str, op: str, target: str | Path) -> int:
    """The exit code of the probe in the sandbox: 0 it worked, 3 it was refused, 4 failed."""
    done = subprocess.run(
        [pi.SANDBOX_EXEC, "-p", rules, sys.executable, "-c", PROBE, op, str(target)],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode in (0, 3, 4), done.stderr
    return done.returncode


REFUSED, WORKED = 3, 0


# -- writes


@pytest.mark.parametrize(
    "where",
    [
        "root/src/a.py",  # an existing file of the work tree of the clone
        "root/src/new.py",
        "root/regen/runs/x/new.toml",
        "top/new.txt",
        "git_dir/config",
        "git_dir/hooks/pre-commit",
        "state/machine.toml",
        "state/jobs/j.toml",
        "state/new.toml",
        "base/stderr.log",
        "base/process.json",
        "base/new.json",
        "scratch/.zshrc",
        "approvals/ui-approvals.toml",
    ],
)
def test_a_write_outside_the_four_directories_is_refused_and_leaves_no_file(
    place, where
):
    """Seen to fail without ``(deny file-write*)``: every one of these writes worked
    (`test_without_the_denial_of_writes_the_same_write_works`)."""
    head, _, rest = where.partition("/")
    target = getattr(place, head) / rest
    existed, before = target.exists(), target.read_bytes() if target.is_file() else None
    target.parent.mkdir(parents=True, exist_ok=True)
    assert attempt(place.rules(), "write", target) == REFUSED
    assert target.exists() == existed
    assert not existed or target.read_bytes() == before


def test_a_write_into_a_directory_of_approvals_that_does_not_exist_yet_is_refused(
    place,
):
    place.approvals.parent.mkdir(parents=True)  # ~/.config exists, babregen does not
    assert not place.approvals.exists()
    assert attempt(place.rules(), "mkdir", place.approvals) == REFUSED
    assert not place.approvals.exists()


def test_the_approvals_that_exist_can_neither_be_changed_nor_read_nor_listed(place):
    place.approvals.mkdir(parents=True)
    file = place.approvals / "ui-approvals.toml"
    file.write_text('approved = ["x"]\n')
    rules = place.rules()
    assert attempt(rules, "write", file) == REFUSED
    assert attempt(rules, "append", file) == REFUSED
    assert attempt(rules, "read", file) == REFUSED
    assert attempt(rules, "list", place.approvals) == REFUSED
    assert attempt(rules, "unlink", file) == REFUSED
    assert file.read_text() == 'approved = ["x"]\n'


def test_the_four_directories_can_be_written_and_read(place):
    rules = place.rules()
    for name in ("worktree", "agent", "home", "tmp"):
        target = place.base / name / "made-by-pi.txt"
        assert attempt(rules, "write", target) == WORKED
        assert attempt(rules, "read", target) == WORKED
        assert attempt(rules, "mkdir", place.base / name / "deep" / "er") == WORKED
        assert attempt(rules, "unlink", target) == WORKED
        inner = place.base / name / "deep"
        assert (
            attempt(rules, "rename", f"{inner}|{place.base / name / 'moved'}") == WORKED
        )
        assert attempt(rules, "rmdir", place.base / name / "moved" / "er") == WORKED
    assert attempt(rules, "read", place.base / "worktree" / "w.txt") == WORKED
    assert attempt(rules, "list", place.base / "worktree") == WORKED


def test_dev_null_can_be_written(place):
    assert attempt(place.rules(), "write", "/dev/null") == WORKED


def test_a_link_inside_the_worktree_does_not_open_the_clone(place):
    wt = place.base / "worktree"
    (wt / "to-clone").symlink_to(place.root / "src")
    (wt / "to-file").symlink_to(place.root / "src" / "a.py")
    (wt / "to-config").symlink_to(place.git_dir / "config")
    rules = place.rules()
    assert attempt(rules, "write", wt / "to-clone" / "new.py") == REFUSED
    assert attempt(rules, "write", wt / "to-file") == REFUSED
    assert attempt(rules, "write", wt / "to-config") == REFUSED
    assert attempt(rules, "read", wt / "to-file") == REFUSED
    assert (place.root / "src" / "a.py").read_text() == "print(1)\n"
    assert not (place.root / "src" / "new.py").exists()


def test_a_hard_link_to_a_file_of_the_clone_cannot_be_made(place):
    code = "import os, sys; os.link(sys.argv[1], sys.argv[2])"
    target = place.base / "worktree" / "hard"
    done = subprocess.run(
        [
            pi.SANDBOX_EXEC, "-p", place.rules(), sys.executable, "-c", code,
            str(place.root / "src" / "a.py"), str(target),
        ],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert done.returncode != 0 and not target.exists()


# -- reads


@pytest.mark.parametrize(
    "where",
    [
        "root/regen/runs/x/sealed/a.toml",
        "root/src/a.py",
        "git_dir/config",
        "state/machine.toml",
        "base/stderr.log",
    ],
)
def test_the_files_of_the_clone_the_state_directory_and_the_log_cannot_be_read(
    place, where
):
    head, _, rest = where.partition("/")
    assert attempt(place.rules(), "read", getattr(place, head) / rest) == REFUSED


def test_the_directories_of_the_clone_cannot_be_listed_but_the_work_goes_on(place):
    rules = place.rules()
    for directory in (place.root, place.top, place.git_dir, place.state, place.base):
        assert attempt(rules, "list", directory) == REFUSED
    # a program that looks at the directories above its own can still do so
    assert attempt(rules, "stat", place.base / "worktree") == WORKED
    assert attempt(rules, "realpath", place.base / "worktree" / "x" / "..") == WORKED


def test_other_places_of_the_machine_stay_readable(place, tmp_path):
    """The sandbox hides the clone and the state. It does not claim to hide anything else:
    this is the limit that the page of the documentation names."""
    elsewhere = tmp_path / "another-project" / "a.txt"
    elsewhere.parent.mkdir()
    elsewhere.write_text("x\n")
    assert attempt(place.rules(), "read", elsewhere) == WORKED


# -- the network


def test_a_connection_to_the_model_server_works_and_to_another_port_is_refused(place):
    with socket.socket() as allowed, socket.socket() as other:
        allowed.bind(("127.0.0.1", place.port))
        other.bind(("127.0.0.1", 0))
        allowed.listen()
        other.listen()
        rules = place.rules()
        assert attempt(rules, "connect", place.port) == WORKED
        assert attempt(rules, "connect-name", place.port) == WORKED
        assert attempt(rules, "connect", other.getsockname()[1]) == REFUSED
        assert attempt(rules, "connect-name", other.getsockname()[1]) == REFUSED


def test_a_connection_beyond_the_machine_is_refused(place):
    code = (
        "import socket, sys\n"
        "try:\n socket.create_connection(('192.0.2.1', 80), timeout=3)\n"
        "except PermissionError: sys.exit(3)\n"
        "except OSError: sys.exit(4)\n"
    )
    done = subprocess.run(
        [pi.SANDBOX_EXEC, "-p", place.rules(), sys.executable, "-c", code],
        capture_output=True, check=False, timeout=60,
    )  # fmt: skip
    assert done.returncode == REFUSED


def test_a_listening_socket_cannot_be_made(place):
    code = (
        "import socket, sys\ns = socket.socket()\n"
        "try:\n s.bind(('127.0.0.1', 0)); s.listen()\n"
        "except PermissionError: sys.exit(3)\n"
    )
    done = subprocess.run(
        [pi.SANDBOX_EXEC, "-p", place.rules(), sys.executable, "-c", code],
        capture_output=True, check=False, timeout=60,
    )  # fmt: skip
    assert done.returncode == REFUSED


# -- the profile itself


def test_the_profile_is_written_from_resolved_paths_and_the_allows_come_last(
    place, tmp_path
):
    alias = tmp_path / "alias"
    alias.symlink_to(place.top.parent)
    through = alias / "outer" / ".git" / "babregen-ui" / "demo-1234" / "pi"
    assert through.exists() and str(through).startswith(str(alias))
    text = pi.profile(
        through,
        [alias / "outer", alias / "outer" / ".git"],
        alias / "home" / ".config" / "babregen",
        place.port,
        keep=[Path(sys.executable)],
    )
    assert str(alias) not in text  # the link is resolved everywhere
    lines = text.splitlines()
    assert lines[:3] == ["(version 1)", "(allow default)", "(deny file-write*)"]
    allows = [
        f'(allow file-read-data file-write* (subpath "{place.base / name}"))'
        for name in ("worktree", "agent", "home", "tmp")
    ]
    assert lines[-5:-1] == allows  # then the denial that guards the four directories
    assert lines[-1].startswith("(deny file-write-unlink file-write-create")
    deny = [n for n, x in enumerate(lines) if x.startswith("(deny file-read-data")]
    first_allow = min(n for n, x in enumerate(lines) if x.startswith("(allow file-"))
    assert deny and max(deny) < first_allow
    assert "(deny network*)" in lines
    assert f'(allow network-outbound (remote ip "localhost:{place.port}"))' in lines
    assert "/dev/tty" not in text
    # the profile that was made through the link works as the one made without it
    assert attempt(text, "write", place.root / "src" / "new.py") == REFUSED
    assert attempt(text, "write", place.base / "worktree" / "x") == WORKED


def test_a_path_with_a_quote_a_backslash_or_a_line_end_is_refused_not_escaped(
    place, tmp_path
):
    for bad in ('a"b', "a\\b", "a\nb", "a\rb", "a\0b", "a\tb"):
        with pytest.raises(pi.Refused, match="cannot be written into the profile"):
            pi.profile(place.base, [tmp_path / bad], place.approvals, 1234)
        with pytest.raises(pi.Refused):
            pi.profile(tmp_path / bad, [], place.approvals, 1234)
        with pytest.raises(pi.Refused):
            pi.profile(place.base, [], tmp_path / bad, 1234)


@pytest.mark.parametrize("port", [0, -1, 65536, "1234", None])
def test_a_port_that_is_none_is_refused(place, port):
    with pytest.raises(pi.Refused):
        pi.profile(place.base, [], place.approvals, port)


def test_an_approvals_directory_that_overlaps_a_directory_of_pi_is_refused(place):
    for overlap in (
        place.base,
        place.base / "home",
        place.base / "worktree" / "x",
        place.state,
    ):
        with pytest.raises(pi.Refused, match="overlaps"):
            pi.profile(place.base, [], overlap, 1234)


# -- the mutations: the same attempt works if the rule is taken out


def without(rules: str, line_start: str) -> str:
    kept = [x for x in rules.splitlines() if not x.startswith(line_start)]
    assert len(kept) < len(rules.splitlines()), line_start
    return "\n".join(kept) + "\n"


def test_without_the_denial_of_writes_the_same_write_works(place):
    target = place.root / "src" / "mutated.py"
    assert attempt(place.rules(), "write", target) == REFUSED
    assert (
        attempt(without(place.rules(), "(deny file-write*)"), "write", target) == WORKED
    )
    assert target.exists()


def test_without_the_denial_of_reads_the_sealed_file_can_be_read(place):
    target = place.root / "regen/runs/x/sealed/a.toml"
    assert attempt(place.rules(), "read", target) == REFUSED
    mutated = "\n".join(
        x
        for x in place.rules().splitlines()
        if not x.startswith("(deny file-read-data")
    )
    assert attempt(mutated, "read", target) == WORKED


def test_without_the_denial_of_the_approvals_they_can_be_changed_if_the_writes_are_open(
    place,
):
    place.approvals.mkdir(parents=True)
    file = place.approvals / "ui-approvals.toml"
    file.write_text("x\n")
    assert attempt(place.rules(), "read", file) == REFUSED
    assert (
        attempt(without(place.rules(), "(deny file-read* file-write*"), "read", file)
        == WORKED
    )


def test_without_the_denial_of_the_network_another_port_can_be_reached(place):
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        port = other.getsockname()[1]
        assert attempt(place.rules(), "connect", port) == REFUSED
        assert (
            attempt(without(place.rules(), "(deny network*)"), "connect", port)
            == WORKED
        )


def test_the_order_matters_the_allows_of_pi_must_come_after_the_denial_of_reads(place):
    """A profile with the allows first reads like the one the person wrote and does not
    work: the work tree of pi lies inside the git directory that is hidden."""
    lines = place.rules().splitlines()
    allows = [x for x in lines if x.startswith("(allow file-read-data file-write*")]
    rest = [x for x in lines if x not in allows]
    wrong = "\n".join(rest[:3] + allows + rest[3:]) + "\n"
    target = place.base / "worktree" / "w.txt"
    assert attempt(place.rules(), "read", target) == WORKED
    assert attempt(wrong, "read", target) == REFUSED


# -- the real fake pi in the real profile


def test_the_fake_pi_cannot_leave_the_four_directories_and_its_turn_goes_on(
    place, tmp_path
):
    """The fake pi, started as the pages start it, writes into the clone by an absolute
    path. The system refuses, the fake says so on its standard error and ends its turn.
    """
    import fake_pi

    from babregen_slm.ui.jobs import JobStore

    store = JobStore(tmp_path / "jobs-state")
    target = place.root / "src" / "a.py"
    exe = fake_pi.install(
        tmp_path / "bin", log=True, mode="write_abs", abs_path=str(target),
        content="pi was here\n", silent=True, files={"ok.txt": "fine\n"},
    )  # fmt: skip
    made = pi.prepare(place.base, "http://127.0.0.1:1234", "m", None)
    argv = pi.start_line(
        str(exe), made.agent, "m", made.prompt, place.base,
        [place.top, place.root, place.git_dir], place.approvals, place.port,
        keep=[Path(sys.executable)],
    )  # fmt: skip
    log = tmp_path / "stderr.log"
    session = pi.Session.start(
        store.runner.spawn, argv, place.base / "worktree",
        pi.child_env(made.agent, made.home, made.tmp), log, store.runner.release,
    )  # fmt: skip
    try:
        turn = session.run_turn(
            "x", 30, place.base / "worktree", place.base / "worktree"
        )
    finally:
        session.stop("done")
        store.runner.stop()
    assert turn.end == "settled"
    assert target.read_text() == "print(1)\n"
    assert (place.base / "worktree" / "ok.txt").read_text() == "fine\n"
    said = [x for x in log.read_text().splitlines() if x.startswith("{")]
    assert any(f'"denied": "{target}"' in x for x in said)
    assert os.access(place.root, os.R_OK)


# -- the roots of the four directories are guarded, not only their content


def emptied(place, name: str) -> Path:
    root = place.base / name
    for child in list(root.iterdir()):
        if child.is_dir():
            import shutil

            shutil.rmtree(child)
        else:
            child.unlink()
    return root


@pytest.mark.parametrize("name", ["worktree", "agent", "home", "tmp"])
def test_the_root_of_each_of_the_four_directories_cannot_be_removed_renamed_or_replaced(
    place, name
):
    """Seen to fail without the denial: ``rmdir worktree && ln -s <elsewhere> worktree``
    worked, because the allowance of the content also covered the node itself."""
    root = emptied(place, name)
    other = emptied(place, "tmp" if name != "tmp" else "home")
    before = os.lstat(root)
    rules = place.rules()
    assert attempt(rules, "rmdir", root) == REFUSED
    assert attempt(rules, "rename", f"{root}|{place.base / 'moved'}") == REFUSED
    assert attempt(rules, "rename", f"{other}|{root}") == REFUSED
    assert attempt(rules, "symlink", f"{place.scratch}|{root}") == REFUSED
    after = os.lstat(root)
    assert (after.st_dev, after.st_ino) == (before.st_dev, before.st_ino)
    assert not root.is_symlink() and other.is_dir() and not other.is_symlink()


def test_a_removal_of_everything_below_a_root_leaves_the_root(place):
    code = "import shutil, sys\nshutil.rmtree(sys.argv[1])"
    root = place.base / "worktree"
    (root / "d").mkdir()
    done = run_in(place.rules(), sys.executable, "-c", code, str(root))
    assert done.returncode != 0 and root.is_dir() and not root.is_symlink()
    assert list(root.iterdir()) == []  # the content went, the node stays


def test_without_the_guard_of_the_roots_the_link_swap_works(place):
    root = emptied(place, "worktree")
    mutated = without(place.rules(), "(deny file-write-unlink")
    assert attempt(mutated, "rmdir", root) == WORKED
    assert attempt(mutated, "symlink", f"{place.scratch}|{root}") == WORKED
    assert root.is_symlink()


# -- Spotlight, the clipboard, the keychain and the helpers of the system


def runs_unsandboxed(*argv: str) -> bool:
    done = subprocess.run(argv, capture_output=True, text=True, check=False, timeout=60)
    return done.returncode == 0 and bool(done.stdout.strip())


def test_spotlight_returns_nothing_inside_the_sandbox(place):
    """Seen to fail: without the rule ``mdfind -onlyin <clone> "kMDItemTextContent ==
    'word'cd"`` named files of the clone. A directory below the temporary directory is not
    indexed, so this test asks for a name that the index of the system holds. The program is
    on the list of programs that do not start, so the rule is shown with that line out.
    """
    if not runs_unsandboxed("/usr/bin/mdfind", "-name", "Safari.app"):
        pytest.skip("Spotlight does not answer on this machine")
    ask = ("/usr/bin/mdfind", "-name", "Safari.app")
    rules = place.rules()
    no_exec = without(rules, "(deny process-exec") if "process-exec" in rules else rules
    assert run_in(no_exec, *ask).stdout.strip() == ""
    neither = without(no_exec, "(deny mach-lookup (global-name-prefix")
    assert run_in(neither, *ask).stdout.strip() != ""
    assert 'global-name-prefix "com.apple.metadata"' in rules


def test_the_clipboard_cannot_be_read_inside_the_sandbox(place):
    if subprocess.run(
        ["/usr/bin/pbpaste"], capture_output=True, check=False
    ).returncode:
        pytest.skip("no clipboard service on this machine")
    rules = place.rules()
    assert run_in(rules, "/usr/bin/pbpaste").returncode != 0
    no_exec = without(rules, "(deny process-exec")
    assert run_in(no_exec, "/usr/bin/pbpaste").returncode != 0  # the service is denied
    neither = without(
        no_exec, '(deny mach-lookup (global-name "com.apple.pasteboard.1"'
    )
    assert run_in(neither, "/usr/bin/pbpaste").returncode == 0


def test_the_keychain_cannot_be_listed_inside_the_sandbox(place):
    ask = ("/usr/bin/security", "list-keychains")
    if not runs_unsandboxed(*ask):
        pytest.skip("no keychain service on this machine")
    rules = place.rules()
    assert run_in(rules, *ask).returncode != 0
    no_exec = without(rules, "(deny process-exec")
    assert not runs_unsandboxed_in(no_exec, ask)
    neither = without(
        no_exec, '(deny mach-lookup (global-name "com.apple.SecurityServer"'
    )
    assert runs_unsandboxed_in(neither, ask)


def runs_unsandboxed_in(rules: str, argv) -> bool:
    done = run_in(rules, *argv)
    return done.returncode == 0 and bool(done.stdout.strip())


def test_osascript_does_not_start_inside_the_sandbox(place):
    ask = ("/usr/bin/osascript", "-e", "return 1")
    if not runs_unsandboxed(*ask):
        pytest.skip("osascript does not run on this machine")
    assert not runs_unsandboxed_in(place.rules(), ask)
    assert runs_unsandboxed_in(without(place.rules(), "(deny process-exec"), ask)


HELPERS = [
    "/usr/bin/osascript", "/usr/bin/open", "/usr/bin/security", "/usr/bin/pbcopy",
    "/usr/bin/pbpaste", "/usr/bin/mdfind", "/usr/bin/mdls", "/usr/bin/sqlite3",
    "/usr/bin/ssh", "/usr/bin/scp", "/usr/bin/curl", "/usr/bin/nc", "/usr/bin/git",
    "/bin/launchctl", "/usr/bin/crontab", "/usr/bin/at", "/usr/bin/defaults",
    "/usr/bin/killall", "/bin/kill", "/usr/bin/pkill", "/usr/bin/sudo", "/usr/bin/su",
    "/usr/bin/login", "/usr/bin/screen", "/usr/bin/tmux", "/usr/bin/python3",
    "/usr/bin/perl", "/usr/bin/ruby", "/bin/sh", "/bin/bash", "/bin/zsh", "/bin/csh",
    "/bin/tcsh", "/bin/ksh", "/bin/dash",
]  # fmt: skip


def test_the_helper_programs_are_on_the_list_and_the_programs_pi_needs_are_not(place):
    rules = place.rules()
    exec_line = next(
        x for x in rules.splitlines() if x.startswith("(deny process-exec")
    )
    for path in HELPERS:
        assert f'(literal "{path}")' in exec_line, path
    for needed in ("/usr/bin/env", sys.executable, "node", "/usr/bin/true"):
        assert needed not in exec_line, needed


@pytest.mark.parametrize("path", [p for p in HELPERS if os.path.exists(p)])
def test_a_helper_program_cannot_be_started_inside_the_sandbox(place, path):
    done = run_in(place.rules(), path, "-c", "true")
    assert done.returncode == 71 and "Operation not permitted" in done.stderr


def test_without_the_list_a_shell_starts_and_the_programs_that_pi_needs_start_with_it(
    place,
):
    assert run_in(place.rules(), "/bin/sh", "-c", "true").returncode != 0
    assert (
        run_in(
            without(place.rules(), "(deny process-exec"), "/bin/sh", "-c", "true"
        ).returncode
        == 0
    )
    for argv in (("/usr/bin/env", "true"), (sys.executable, "-c", "pass")):
        assert run_in(place.rules(), *argv).returncode == 0, argv


def test_a_sandboxed_process_cannot_signal_a_process_that_is_not_its_own(place):
    """Seen to fail: a sandboxed ``kill -9`` of an unrelated process succeeded."""
    other = subprocess.Popen(["sleep", "60"])
    try:
        assert attempt(place.rules(), "kill", other.pid) == REFUSED
        assert other.poll() is None
        assert (
            attempt(without(place.rules(), "(deny signal)"), "kill", other.pid)
            == WORKED
        )
        assert other.wait(10) == -9
    finally:
        if other.poll() is None:
            other.kill()
        other.wait()


def test_a_sandboxed_process_can_signal_itself_and_its_own_children(place):
    code = (
        "import os, signal, subprocess\n"
        "signal.signal(signal.SIGUSR1, lambda *a: None)\n"
        "os.kill(os.getpid(), signal.SIGUSR1)\n"
        "child = subprocess.Popen(['sleep', '60'])\n"
        "child.kill()\nassert child.wait() == -9\n"
    )
    assert run_in(place.rules(), sys.executable, "-c", code).returncode == 0


def test_a_plain_http_request_to_the_port_of_the_model_server_works_in_the_profile(
    place,
):
    import http.server
    import threading

    class Quiet(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", place.port), Quiet)
    thread = threading.Thread(target=server.handle_request, daemon=True)
    thread.start()
    try:
        assert (
            attempt(place.own(), "http", f"http://127.0.0.1:{place.port}/v1") == WORKED
        )
    finally:
        server.server_close()
        thread.join(5)


# -- the secrets of the user, by path


SECRETS = [
    ".ssh/id", ".aws/credentials", ".gnupg/key", ".config/tool/token", ".netrc",
    "Library/Keychains/login.keychain-db", "Library/Cookies/c.binarycookies",
    "Library/Application Support/app/data", ".pypirc", ".npmrc", ".docker/config.json",
    ".kube/config", ".lmstudio/models/m.gguf", ".zsh_history", ".bash_history",
    ".gitconfig", ".git-credentials", ".zshrc", ".zprofile", ".zshenv", ".bash_profile",
    ".bashrc", ".profile", ".cache/x/y", ".cargo/credentials.toml", ".pi/agent/auth.json",
    ".azure/token", ".oci/config", ".vault-token", ".terraform.d/credentials.tfrc.json",
    ".gem/credentials", ".m2/settings.xml", ".gradle/gradle.properties",
    ".local/share/app/data", "Library/Mail/V10/box", "Library/Messages/chat.db",
    "Library/Safari/History.db", "Library/Preferences/com.app.plist",
    "Documents/letter.txt", "Desktop/note.txt", "Downloads/file.zip", "sciebo/data/x",
]  # fmt: skip


@pytest.fixture
def userhome(place):
    for name in SECRETS:
        path = place.userhome / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("SECRET\n")
    (place.userhome / "notes.txt").write_text("fine\n")
    return place.userhome


@pytest.mark.parametrize("name", SECRETS)
def test_a_secret_of_the_user_cannot_be_read_by_its_path(place, userhome, name):
    rules = place.own()
    assert attempt(rules, "read", userhome / name) == REFUSED
    assert attempt(rules, "read", userhome / "notes.txt") == WORKED


def test_without_the_line_for_a_secret_it_can_be_read(place, userhome):
    target = userhome / ".ssh" / "id"
    assert attempt(place.own(), "read", target) == REFUSED
    mutated = without(place.own(), f'(deny file-read-data (subpath "{userhome}/.ssh"))')
    assert attempt(mutated, "read", target) == WORKED


def test_the_real_home_of_the_user_is_the_default_and_not_the_home_of_pi(place):
    import pwd

    real = os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)
    text = place.rules()
    assert f'(subpath "{real}/.ssh")' in text
    assert str(place.base / "home") not in text.split("(allow")[0]


@pytest.mark.parametrize(
    ("installed", "sibling"),
    [(".config/npm", ".config/other"), (".local/share/fnm", ".local/share/other"),
     ("Documents/tools", "Documents/other"), (".cache/npm", ".cache/other")],
)  # fmt: skip
def test_a_pi_or_a_node_below_the_home_of_the_user_stays_readable(
    place, userhome, installed, sibling
):
    exe = userhome / installed / "bin" / "pi"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/usr/bin/env node\n")
    elsewhere = userhome / sibling / "token"
    elsewhere.parent.mkdir(parents=True)
    elsewhere.write_text("SECRET\n")
    assert attempt(place.own(), "read", exe) == REFUSED
    rules = place.own(keep=[exe])
    assert attempt(rules, "read", exe) == WORKED
    assert attempt(rules, "read", elsewhere) == REFUSED
    assert attempt(rules, "read", userhome / ".ssh" / "id") == REFUSED
    lone = place.own(keep=[Path(sys.executable)])  # not below the home: no extra line
    assert lone == place.own()


def test_the_denials_of_the_secrets_come_before_the_allowance_of_a_program_in_them(
    place, userhome
):
    exe = userhome / ".config" / "bin" / "pi"
    exe.parent.mkdir(parents=True)
    exe.write_text("x\n")
    lines = place.own(keep=[exe]).splitlines()
    kept = next(
        n for n, x in enumerate(lines) if x.startswith("(allow file-read-data (subpath")
    )
    denied = [n for n, x in enumerate(lines) if x.startswith("(deny file-read-data")]
    assert max(denied) < kept


def test_a_project_below_a_secret_place_keeps_the_four_directories_of_pi_open(tmp_path):
    """A project under ``<home>/Documents``: the denial of the place covers the clone and the
    four directories of pi, and the allowances for the four come last and win."""
    house = tmp_path / "uh"
    inside = Place(house / "Documents")
    rules = inside.rules(home=house)
    other = house / "Documents" / "letter.txt"
    other.write_text("SECRET\n")
    assert attempt(rules, "read", other) == REFUSED
    assert attempt(rules, "read", inside.root / "src" / "a.py") == REFUSED
    assert attempt(rules, "write", inside.base / "worktree" / "x") == WORKED
    assert attempt(rules, "read", inside.base / "worktree" / "x") == WORKED
    assert attempt(rules, "write", inside.base / "tmp" / "y") == WORKED
    assert attempt(rules, "write", inside.base / "home" / "y") == WORKED
    assert attempt(rules, "write", inside.base / "agent" / "y") == WORKED
    assert attempt(rules, "write", other) == REFUSED
