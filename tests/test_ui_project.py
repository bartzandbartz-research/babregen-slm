# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The project of the interface: its state directory, its modules."""

from __future__ import annotations

import re

import pytest
from babregen import load_spec
from babregen._tools import ConfigurationError
from conftest import git, write

from babregen_slm.ui import project


def test_names_are_ordered_with_digits_as_numbers():
    """Seed 2 comes before seed 10, a second try after the first, and a name without a
    number is ordered by its characters."""
    names = ["u-seed10-try1", "u-seed2-try2", "u-seed2-try1", "u-seed1-try1", "canary"]
    assert sorted(names, key=project.by_number) == [
        "canary", "u-seed1-try1", "u-seed2-try1", "u-seed2-try2", "u-seed10-try1",
    ]  # fmt: skip
    assert sorted(["a/9/run.toml", "a/10/run.toml"], key=project.by_number) == [
        "a/9/run.toml", "a/10/run.toml",
    ]  # fmt: skip


def test_a_project_needs_a_git_repository(repo):
    with pytest.raises(ConfigurationError, match="needs a git repository"):
        project.Project.open(repo)


def test_the_state_directory_is_below_the_git_directory(git_repo):
    found = project.Project.open(git_repo)
    assert found.key == "root"
    assert found.state_dir == git_repo.resolve() / ".git" / "babregen-ui" / "root"
    assert found.name == "repo"


def test_the_key_comes_from_the_position_inside_the_repository(git_repo):
    inner = git_repo.parent / "outer"
    inner.mkdir()
    git(inner, "init", "-q")
    (inner / "demo").mkdir()
    (inner / "demo" / "a.txt").write_text("x")
    found = project.Project.open(inner / "demo")
    assert re.fullmatch(r"demo-[0-9a-f]{8}", found.key)
    assert found.git_dir == inner.resolve() / ".git"


def test_the_modules_of_the_package_and_its_subpackages_are_listed(repo):
    spec = load_spec(repo)
    assert project.project_modules(spec) == (
        "samplepkg.app.main",
        "samplepkg.core.calc",
    )


def test_a_directory_that_is_no_package_has_no_modules_listed(repo):
    write(repo, "src/samplepkg/core/data/x.py", "")
    write(repo, "src/samplepkg/core/not-a-name/__init__.py", "")
    write(repo, "src/samplepkg/core/not-a-name/y.py", "")
    assert project.project_modules(load_spec(repo)) == (
        "samplepkg.app.main",
        "samplepkg.core.calc",
    )


def test_a_missing_package_directory_lists_nothing(repo):
    spec = load_spec(repo)
    (repo / "src" / "samplepkg" / "core" / "calc.py").unlink()
    for path in sorted((repo / "src").rglob("*"), reverse=True):
        path.unlink() if path.is_file() else path.rmdir()
    assert project.project_modules(spec) == ()


def test_loading_reports_instead_of_raising(repo, tmp_path):
    assert project.load(repo).problem == ""
    assert project.load(tmp_path).missing
    (repo / "regen" / "architecture.toml").write_text("package = [\n")
    broken = project.load(repo)
    assert broken.spec is None
    assert "architecture.toml" in broken.problem
    assert not broken.missing


def test_two_positions_never_share_a_state_directory(git_repo):
    """``a/b`` and ``a-b`` give the same readable name but not the same key."""
    keys = set()
    for name in ("a/b", "a-b", "a_b", "root"):
        place = git_repo / name
        place.mkdir(parents=True)
        (place / "x.txt").write_text("x")
        keys.add(project.Project.open(place).key)
    assert len(keys) == 4 and "root" not in keys
    assert project.Project.open(git_repo).key == "root"
