# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Shared fixtures: the sample repository is the single source of test data."""

from __future__ import annotations

import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest
from babregen import make_sample_repo, studyplan

UNIT_FILE = "regen/units/core.calc.toml"
ARCH_FILE = "regen/architecture.toml"
DECISION_FILE = "regen/decisions/why-add.toml"
UNIT_NAME = "samplepkg.core.calc"


def core_docs() -> Path:
    """The directory ``docs`` of the checkout of babregen that this environment runs, if
    babregen is installed from a checkout; a path that does not exist otherwise."""
    import babregen

    return Path(babregen.__file__).resolve().parents[2] / "docs"


def write(root: Path, rel: str, text: str) -> None:
    """Write a dedented text file below `root`, creating parent directories."""
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text).lstrip(), encoding="utf-8")


def edit(root: Path, rel: str, old: str, new: str) -> None:
    """Replace `old` by `new` in a file of the repository, which must contain it."""
    path = root / rel
    text = path.read_text(encoding="utf-8")
    assert old in text, f"{old!r} not in {rel}"
    path.write_text(text.replace(old, new), encoding="utf-8")


def ids(findings, level="error"):
    """Sorted finding IDs of one level."""
    return sorted(f.id for f in findings if f.level == level)


GOLDEN = Path(__file__).parent / "golden"


def golden(name: str) -> str:
    """Text of a golden file (pre-port ``scripts/regen.py`` output, schema of spotregen 0.2.0)."""
    return (GOLDEN / name).read_text(encoding="utf-8")


def break_sample_repo(root: Path) -> None:
    """The mutation the ``broken-*`` golden files were generated from."""
    write(root, "src/samplepkg/core/bad.py", "from samplepkg.app import main\n")
    write(root, "scripts/use_it.py", "from samplepkg.core import calc\n")
    write(root, "docs/guide.qmd", "nothing here\n")


@pytest.fixture
def repo(tmp_path):
    """A consistent sample repository: one unit, two consumers, one evaluation."""
    return make_sample_repo(tmp_path / "repo")


@pytest.fixture
def broken_repo(repo):
    """The sample repository with a forbidden import, a hidden consumer and a stale one."""
    break_sample_repo(repo)
    return repo


GOOD_CALC = '''"""Calculator."""


def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b
'''
BAD_CALC = GOOD_CALC.replace("a + b", "a - b")


def git_available() -> bool:
    """Whether git is installed (the drivers score candidates in a git worktree)."""
    return shutil.which("git") is not None


def git(root: Path, *args: str) -> str:
    """Run git in `root` with a throwaway identity."""
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def git_repo(repo):
    """The sample repository as a committed git repository with a unit test file."""
    write(
        repo,
        "tests/test_calc.py",
        """
        from samplepkg.core.calc import add


        def test_unit_add():
            assert add(1, 1) == 2
        """,
    )
    edit(
        repo,
        UNIT_FILE,
        "depends_on = []",
        'depends_on = []\nunit_tests = ["tests/test_calc.py"]',
    )
    git(repo, "init", "-q")
    # an identity of the repository: a page with a commit block must not depend on the
    # global configuration of whoever runs the tests
    git(repo, "config", "user.name", "t")
    git(repo, "config", "user.email", "t@example.org")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "init")
    return repo


@pytest.fixture
def sub(tmp_path):
    """A sample project in the subdirectory ``demo`` of its repository (the interface)."""

    outer = tmp_path / "outer"
    outer.mkdir()
    root = make_sample_repo(outer / "demo")
    git(outer, "init", "-q", "-b", "main")
    git(outer, "config", "user.name", "Rater")
    git(outer, "config", "user.email", "rater@example.org")
    git(outer, "add", ".")
    git(outer, "commit", "-q", "-m", "init")
    studyplan.write_ui(root, studyplan.UiConfig(("samplepkg.core",)))
    git(outer, "add", ".")
    git(outer, "commit", "-q", "-m", "pilots")
    return root


@pytest.fixture
def browser(sub):
    """A logged-in browser on a server for the project `sub`."""
    from ui_client import Client, running

    with running(sub) as srv:
        srv.app.store.runner.grace = 0.5
        who = Client(srv)
        who.login()
        yield who


@pytest.fixture(autouse=True)
def _no_home_directory_in_the_logs(monkeypatch):
    """The logs of pytest name the Python of this machine, which may lie in the home
    directory. A study of a test is led as if it did not: the step of the page "Study"
    that replaces the home directory has a test of its own, which sets the path."""
    from babregen_slm.ui import guide

    monkeypatch.setattr(guide, "home_directory", lambda: "/home/of-nobody")


@pytest.fixture(autouse=True)
def _no_model_server_for_the_settings(monkeypatch):
    """The settings page asks the model server of the machine which model is loaded. A
    test must not depend on what the machine of the tests has loaded: the page is told
    that nothing is. The tests of the proposals set their own answer."""
    from babregen_slm.ui import routes

    monkeypatch.setattr(routes, "loaded_models", lambda endpoint, mock: [])
    monkeypatch.setattr(routes, "model_files", tuple)  # nor on its model files


@pytest.fixture(autouse=True)
def _no_model_server_before_a_run(monkeypatch):
    """Before a run starts, the interface asks the model server what is loaded. With no
    endpoint in the settings that is the server of the machine of the tests, so a test
    is told that the run may start. The tests of the question set the real function."""
    from babregen_slm.ui import routes

    monkeypatch.setattr(routes, "server_ready", lambda local: ())
