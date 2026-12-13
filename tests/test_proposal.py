# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A proposal of pi: what the worktree holds, why it is refused and how it is applied.

The project is a subdirectory ``demo`` of its repository, so that every path carries a prefix.
No pi runs here: the tests edit the worktree themselves, as pi would.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from conftest import git

from babregen_slm import pi, proposal

PREFIX = "demo/"


@pytest.fixture
def clone(tmp_path):
    top = tmp_path / "top"
    (top / "demo" / "regen" / "runs" / "study").mkdir(parents=True)
    (top / "demo" / "regen" / "decisions").mkdir(parents=True)
    (top / "demo" / "src").mkdir()
    (top / "outside").mkdir()
    git(top, "init", "-q", "-b", "main")
    git(top, "config", "user.name", "T")
    git(top, "config", "user.email", "t@example.org")
    (top / "demo" / "src" / "a.py").write_text("one\n")
    (top / "demo" / "src" / "gone.py").write_text("bye\n")
    (top / "demo" / "src" / "tool.sh").write_text("#!/bin/sh\n")
    (top / "demo" / "regen" / "runs" / "study" / "r.toml").write_text("x\n")
    (top / "demo" / "regen" / "decisions" / "d.toml").write_text("x\n")
    (top / "outside" / "o.txt").write_text("o\n")
    (top / "demo" / "src" / "linked").symlink_to("a.py")  # a link that is tracked
    (top / ".gitignore").write_text("*.log\n")
    git(top, "add", ".")
    git(top, "commit", "-q", "-m", "init")
    return top


@pytest.fixture
def made(tmp_path, clone):
    """The worktree, its base commit and the project root of the clone."""
    work = tmp_path / "state" / "worktree"
    base = pi.make_worktree(clone / "demo", work)
    return work, base, clone / "demo"


def edit(work: Path, rel: str, text: str | bytes) -> None:
    path = work / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text)


def refuse(made, **_) -> list[str]:
    work, base, root = made
    return proposal.refusals(proposal.collect(work), root, PREFIX, base, work)


def go(made, shown=None):
    work, base, root = made
    found = proposal.collect(work)
    return proposal.apply(
        found, found.digest if shown is None else shown, root, PREFIX, base, work
    )


# -- collect


def test_the_proposal_lists_new_changed_and_deleted_files_and_names_a_binary_only(made):
    work, _, _ = made
    edit(work, "demo/src/a.py", "two\n")
    edit(work, "demo/src/new.py", "new\n")
    edit(work, "demo/src/blob.bin", b"\x00\x01\x02BINARYMARK")
    (work / "demo/src/gone.py").unlink()
    edit(work, "demo/ignored.log", "log\n")  # ignored: not part of it
    found = proposal.collect(work)
    assert [(c.path, c.kind, c.binary) for c in found.changes] == [
        ("demo/src/a.py", "changed", False),
        ("demo/src/blob.bin", "new", True),
        ("demo/src/gone.py", "deleted", False),
        ("demo/src/new.py", "new", False),
    ]
    assert "+two" in found.diff and "+new" in found.diff and "-bye" in found.diff
    assert "BINARYMARK" not in found.diff and "Binary files" in found.diff
    assert found.count == 4


def test_a_worktree_without_a_change_is_no_proposal(made):
    found = proposal.collect(made[0])
    assert found.count == 0 and found.diff == ""


def test_the_hash_covers_every_byte_of_every_file(made):
    work, _, _ = made
    edit(work, "demo/src/new.py", "new\n")
    first = proposal.collect(work).digest
    assert proposal.collect(work).digest == first
    edit(work, "demo/src/new.py", "newer\n")
    second = proposal.collect(work).digest
    assert second != first
    edit(work, "demo/src/blob.bin", b"\x00A")
    third = proposal.collect(work).digest
    edit(work, "demo/src/blob.bin", b"\x00B")  # the text of the difference is the same
    assert proposal.collect(work).digest != third


# -- the refusals, one test each


@pytest.mark.parametrize(
    "rel",
    [
        "demo/regen/runs/study/new.toml",
        "demo/regen/runs/study/r.toml",
        "demo/regen/decisions/new.toml",
        "demo/regen/decisions/d.toml",
    ],
)
def test_nothing_below_runs_or_decisions_is_applied(made, rel):
    work, _, root = made
    edit(work, rel, "forged\n")
    edit(work, "demo/src/fine.py", "fine\n")
    found = refuse(made)
    assert len(found) == 1 and "never changes" in found[0] and rel in found[0]
    reasons, done = go(made)
    assert reasons == found and done == []
    assert not (root / "src" / "fine.py").exists()  # all or nothing


@pytest.mark.parametrize(
    "rel",
    [
        "regen/Runs/study/x.toml",
        "REGEN/DECISIONS/x.toml",
        "regen/Decisions/x.toml",
        "Regen/runs",
    ],
)
def test_the_two_directories_are_named_as_a_file_system_that_ignores_case_names_them(
    made, rel
):
    """On such a file system a worktree that spells the name otherwise writes into the same
    directory of the clone."""
    work, base, root = made
    fake = proposal.Proposal(
        (proposal.Change("demo/" + rel, "new", "100644", "000000"),), "", "d"
    )
    found = proposal.refusals(fake, root, PREFIX, base, work)
    assert len(found) == 1 and "never changes" in found[0]


def test_a_decomposed_unicode_name_is_folded_to_the_composed_one():
    assert proposal._forbidden("regen/runs/cafe\u0301.toml") == "regen/runs"
    assert proposal._forbidden("re\u0301gen/runs") == ""  # another name


def test_a_path_outside_the_project_is_refused(made):
    work, _, root = made
    edit(work, "outside/o.txt", "changed\n")
    found = refuse(made)
    assert found == ["outside/o.txt lies outside the project."]
    assert (
        go(made)[1] == [] and (root.parent / "outside" / "o.txt").read_text() == "o\n"
    )


def test_a_path_that_resolves_outside_the_project_through_a_link_is_refused(made):
    work, _, root = made
    (root / "src" / "link").symlink_to(root.parent / "outside")  # in the clone only
    edit(work, "demo/src/link/new.txt", "x\n")
    found = refuse(made)
    assert found and "outside the project" in found[0]
    assert not (root.parent / "outside" / "new.txt").exists()
    reasons, _ = go(made)
    assert reasons and not (root.parent / "outside" / "new.txt").exists()


def test_a_symbolic_link_as_a_changed_file_is_refused(made):
    work, _, root = made
    (work / "demo/src/ln").symlink_to("a.py")
    edit(work, "demo/src/fine.py", "fine\n")
    found = refuse(made)
    assert len(found) == 1 and "symbolic link" in found[0] and "demo/src/ln" in found[0]
    assert go(made)[1] == [] and not (root / "src" / "fine.py").exists()


def test_the_removal_of_a_tracked_symbolic_link_is_refused(made):
    work, _, root = made
    (work / "demo/src/linked").unlink()
    found = refuse(made)
    assert len(found) == 1 and "symbolic link" in found[0]
    assert go(made)[1] == [] and (root / "src" / "linked").is_symlink()


def test_a_link_to_a_file_that_is_a_link_in_the_clone_too_is_refused(made):
    work, _, root = made
    (root / "src" / "a.py").unlink()
    (root / "src" / "a.py").symlink_to(root / "src" / "gone.py")
    edit(work, "demo/src/a.py", "two\n")
    assert any("symbolic link" in x for x in refuse(made))


def test_a_target_that_changed_in_the_clone_since_the_worktree_was_made_is_refused(
    made,
):
    work, _, root = made
    edit(work, "demo/src/a.py", "pi's version\n")
    (root / "src" / "a.py").write_text("my own edit, not committed\n")
    found = refuse(made)
    assert len(found) == 1 and "changed in the project" in found[0]
    reasons, done = go(made)
    assert reasons and done == []
    assert (root / "src" / "a.py").read_text() == "my own edit, not committed\n"


def test_a_new_file_where_the_clone_has_an_untracked_one_is_refused(made):
    work, _, root = made
    edit(work, "demo/src/n.py", "pi's\n")
    (root / "src" / "n.py").write_text("mine\n")
    assert any("changed in the project" in x for x in refuse(made))
    assert (root / "src" / "n.py").read_text() == "mine\n"


def test_a_file_that_the_person_committed_since_is_no_conflict_if_it_is_the_base_text(
    made,
):
    work, _, root = made
    edit(work, "demo/src/a.py", "pi's version\n")
    (root / "src" / "other.py").write_text("x\n")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "unrelated")  # HEAD moved, a.py did not
    assert refuse(made) == []


def test_a_proposal_that_changed_after_the_page_showed_it_is_refused(made):
    work, _, root = made
    edit(work, "demo/src/new.py", "new\n")
    shown = proposal.collect(work).digest
    edit(work, "demo/src/new.py", "NEW AFTER THE PAGE\n")
    reasons, _ = go(made, shown)
    assert reasons == [
        "The proposal is not the one that the page showed: it changed after that."
    ]
    assert not (root / "src" / "new.py").exists()


def test_an_empty_proposal_and_a_very_large_one_are_refused(made, monkeypatch):
    work, _, _ = made
    assert refuse(made) == ["The proposal changes no file."]
    monkeypatch.setattr(proposal, "MAX_FILES", 2)
    for n in range(3):
        edit(work, f"demo/src/f{n}.py", "x\n")
    assert "more than the 2" in refuse(made)[0]


# -- the application


def test_the_press_copies_exactly_the_files_of_the_proposal_and_commits_nothing(made):
    work, _base, root = made
    head = git(root, "rev-parse", "HEAD")
    edit(work, "demo/src/a.py", "two\n")
    edit(work, "demo/src/deep/er/new.py", "new\n")
    (work / "demo/src/gone.py").unlink()
    (work / "demo/src/tool.sh").chmod(0o755)
    edit(work, "demo/ignored.log", "log\n")
    (root / "stray.txt").write_text("not part of it\n")
    reasons, done = go(made)
    assert reasons == [] and done == [
        "demo/src/a.py", "demo/src/deep/er/new.py", "demo/src/gone.py", "demo/src/tool.sh",
    ]  # fmt: skip
    assert (root / "src" / "a.py").read_text() == "two\n"
    assert (root / "src" / "deep" / "er" / "new.py").read_text() == "new\n"
    assert not (root / "src" / "gone.py").exists()
    assert os.access(root / "src" / "tool.sh", os.X_OK)
    assert not (root / "ignored.log").exists()  # an ignored file is not part of it
    assert (root / "stray.txt").read_text() == "not part of it\n"
    assert (
        git(root, "rev-parse", "HEAD") == head
        and git(root, "log", "--oneline").count("\n") == 0
    )
    status = git(root, "status", "--porcelain", "--untracked-files=all").splitlines()
    assert sorted(x.split()[-1] for x in status if not x.endswith("stray.txt")) == [
        "demo/src/a.py", "demo/src/deep/er/new.py", "demo/src/gone.py", "demo/src/tool.sh",
    ]  # fmt: skip
    assert git(root, "diff", "--cached", "--name-only") == ""  # nothing is staged


def test_a_failure_in_the_middle_of_the_copy_puts_every_file_back(made, monkeypatch):
    work, _, root = made
    edit(work, "demo/src/a.py", "two\n")
    edit(work, "demo/src/new/n.py", "new\n")
    (work / "demo/src/gone.py").unlink()
    real, count = os.replace, []

    def failing(a, b):
        count.append(b)
        if len(count) == 2:
            raise OSError("disk full")
        return real(a, b)

    monkeypatch.setattr(proposal.os, "replace", failing)
    with pytest.raises(OSError):
        go(made)
    assert (root / "src" / "a.py").read_text() == "one\n"
    assert (root / "src" / "gone.py").read_text() == "bye\n"
    assert not (root / "src" / "new").exists()
    assert not list(root.rglob("*.proposal"))
