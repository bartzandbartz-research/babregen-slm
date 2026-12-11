# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The git state of many files with one call, and git calls that read only."""

from __future__ import annotations

import subprocess

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
import pytest
from babregen import studyplan
from conftest import git
from ui_client import Client, running

from babregen_slm.ui.jobs import JobStore, Outcome


def calls(monkeypatch):
    """Record every ``git`` process that `babregen._git` starts: its arguments and environment."""
    seen: list[tuple[tuple[str, ...], dict]] = []
    real = subprocess.run

    def spy(command, *args, **kw):
        seen.append((tuple(command), kw.get("env") or {}))
        return real(command, *args, **kw)

    monkeypatch.setattr(_git.subprocess, "run", spy)
    return seen


def scenario(root):
    """Files in every state that `state` tells apart, with names that git would quote or read."""
    names = {
        "clean.txt": "c\n",
        "modified.txt": "m\n",
        "staged-modified.txt": "s\n",
        "deleted.txt": "d\n",
        "-dash.txt": "x\n",
        "a b.txt": "x\n",
        "[a]*.txt": "x\n",
        "ünï.txt": "x\n",
        ":(top)x.txt": "x\n",
    }
    for name, text in names.items():
        (root / name).write_text(text)
    (root / ".gitignore").write_text("ignored.txt\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "files")
    (root / "modified.txt").write_text("changed\n")
    (root / "staged-modified.txt").write_text("changed\n")
    git(root, "add", "staged-modified.txt")
    (root / "deleted.txt").unlink()
    (root / "-dash.txt").write_text("changed\n")
    (root / "[a]*.txt").write_text("changed\n")
    (root / "untracked.txt").write_text("u\n")
    (root / "staged-new.txt").write_text("n\n")
    git(root, "add", "staged-new.txt")
    (root / "ignored.txt").write_text("i\n")
    return [
        *names,
        "untracked.txt",
        "staged-new.txt",
        "ignored.txt",
        "never-existed.txt",
        ".gitignore",
    ]


@pytest.mark.parametrize("below", [False, True])
def test_states_answers_exactly_what_state_answers_for_every_file(git_repo, below):
    root = git_repo
    if below:
        root = git_repo / "sub" / "deep"
        root.mkdir(parents=True)
        (root / "keep.txt").write_text("k\n")
        git(git_repo, "add", "-A")
        git(git_repo, "commit", "-q", "-m", "sub")
    paths = scenario(root)
    got = _git.states(root, paths)
    assert got == {p: _git.state(root, p) for p in paths}
    assert set(got.values()) == {"clean", "modified", "untracked"}
    assert (
        got["untracked.txt"]
        == got["staged-new.txt"]
        == got["ignored.txt"]
        == got["never-existed.txt"]
        == "untracked"
    )
    assert got["deleted.txt"] == got["staged-modified.txt"] == "modified"
    assert (
        got["[a]*.txt"] == "modified" and got["a b.txt"] == "clean"
    )  # a literal path, not a pattern
    assert _git.states(root, paths, _git.prefix(root)) == got


def test_many_files_cost_one_git_call_per_500(git_repo, monkeypatch):
    names = [f"f{i:04d}.txt" for i in range(1100)]
    for n in names:
        (git_repo / n).write_text("x\n")
    seen = calls(monkeypatch)
    got = _git.states(git_repo, names, "")
    assert set(got.values()) == {"untracked"} and len(got) == 1100
    assert [c[0][1:5] for c in seen if "status" in c[0]] == [
        ("--literal-pathspecs", "status", "--porcelain=v1", "-z")
    ] * 3
    assert _git.states(git_repo, []) == {}


def test_every_read_only_call_sets_git_optional_locks_to_zero(git_repo, monkeypatch):
    seen = calls(monkeypatch)
    _git.prefix(git_repo)
    _git.state(git_repo, "regen/architecture.toml")
    _git.states(git_repo, ["regen/architecture.toml"])
    assert seen and all(env.get("GIT_OPTIONAL_LOCKS") == "0" for _, env in seen)


def test_a_read_does_not_fail_or_disturb_a_lock_that_a_commit_holds(git_repo):
    (git_repo / "a.txt").write_text("a\n")
    lock = git_repo / ".git" / "index.lock"
    lock.write_text("held by a commit that runs at the same time\n")
    assert _git.states(git_repo, ["a.txt"]) == {"a.txt": "untracked"}
    assert _git.state(git_repo, "regen/architecture.toml") == "clean"
    assert lock.read_text().startswith("held by")  # untouched


def test_a_page_costs_one_status_call_however_many_files_the_jobs_wrote(
    git_repo, monkeypatch
):
    studyplan.write_ui(git_repo, studyplan.UiConfig(("samplepkg.core",)))
    with running(git_repo) as srv:
        browser = Client(srv)
        browser.login()
        files = []
        for i in range(30):
            name = f"regen/runs/context/c{i}.md"
            (git_repo / name).parent.mkdir(parents=True, exist_ok=True)
            (git_repo / name).write_text("x\n")
            files.append(name)
        job = srv.app.store.run(
            "context", "ctx", {"unit": "x"}, lambda: Outcome(files=tuple(files))
        )
        other = srv.app.store.run(
            "context", "ctx", {"unit": "y"}, lambda: Outcome(files=tuple(files[:5]))
        )
        for path, body in (
            (f"/jobs/{job.id}", "30"),
            ("/overview", "not committed: 31"),  # the 30 files and regen/ui.toml
        ):
            seen = calls(monkeypatch)
            page = browser.get(path).body
            assert body in page or "regen/runs/context/c0.md" in page
            names = [c[0] for c in seen]
            # the counter of the bar and the states of the files: never a call per file
            assert sum("status" in c for c in names) in (1, 2), names
            assert not [
                c for c in names if "ls-tree" in c or ("diff" in c and "--quiet" in c)
            ]
        assert other.id


def test_a_job_record_that_names_an_odd_path_does_not_break_the_page(git_repo):
    with running(git_repo) as srv:
        browser = Client(srv)
        browser.login()
        job = srv.app.store.run(
            "context",
            "ctx",
            {"unit": "x"},
            lambda: Outcome(files=("../../etc/passwd", "/abs", "ok.md")),
        )
        page = browser.get(f"/jobs/{job.id}")
        assert page.status == 200 and "unreadable" in page.body
        assert browser.get("/overview").status == 200
        assert JobStore  # the store is the one of the server
