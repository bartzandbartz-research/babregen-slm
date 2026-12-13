# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A proposal of pi: what the work tree holds, why it is refused and how it is applied.

The project is a subdirectory ``demo`` of its repository, so that every path carries a prefix.
No pi runs here: the tests edit the work tree themselves, as pi would. Every test that
protects against what pi might write there was seen to fail before the guard it tests.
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
    """The work tree, its base commit and the project root of the clone."""
    work = tmp_path / "state" / "worktree"
    base = proposal.make_worktree(clone / ".git", PREFIX, work)
    return work, base, clone / "demo"


def edit(work: Path, rel: str, text: str | bytes) -> None:
    path = work / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text)


def collect(made):
    work, base, root = made
    return proposal.collect(work, root.parent / ".git", base, PREFIX)


def refuse(made, **_) -> list[str]:
    _, _, root = made
    return proposal.refusals(collect(made), root, PREFIX, root.parent / ".git")


def go(made, shown=None):
    _, _, root = made
    found = collect(made)
    return proposal.apply(
        found,
        found.digest if shown is None else shown,
        root,
        PREFIX,
        root.parent / ".git",
    )


# -- collect


def test_the_proposal_lists_new_changed_and_deleted_files_and_names_a_binary_only(made):
    work, _, _ = made
    edit(work, "demo/src/a.py", "two\n")
    edit(work, "demo/src/new.py", "new\n")
    edit(work, "demo/src/blob.bin", b"\x00\x01\x02BINARYMARK")
    (work / "demo/src/gone.py").unlink()
    found = collect(made)
    assert [(c.path, c.kind, c.binary) for c in found.changes] == [
        ("demo/src/a.py", "changed", False),
        ("demo/src/blob.bin", "new", True),
        ("demo/src/gone.py", "deleted", False),
        ("demo/src/new.py", "new", False),
    ]
    assert "+two" in found.diff and "+new" in found.diff and "-bye" in found.diff
    assert (
        "BINARYMARK" not in found.diff and "Binary file demo/src/blob.bin" in found.diff
    )
    assert found.count == 4


def test_a_worktree_without_a_change_is_no_proposal(made):
    found = collect(made)
    assert found.count == 0 and found.diff == ""


def test_the_hash_covers_every_byte_of_every_file(made):
    work, _, _ = made
    edit(work, "demo/src/new.py", "new\n")
    first = collect(made).digest
    assert collect(made).digest == first
    edit(work, "demo/src/new.py", "newer\n")
    second = collect(made).digest
    assert second != first
    edit(work, "demo/src/blob.bin", b"\x00A")
    third = collect(made).digest
    edit(work, "demo/src/blob.bin", b"\x00B")  # the text of the difference is the same
    assert collect(made).digest != third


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
    _work, _base, root = made
    fake = proposal.Proposal(
        (proposal.Change("demo/" + rel, "new", "100644", "000000"),), "", "d"
    )
    found = proposal.refusals(fake, root, PREFIX, root.parent / ".git")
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
    shown = collect(made).digest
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
    (root / "stray.txt").write_text("not part of it\n")
    reasons, done = go(made)
    assert reasons == [] and done == [
        "demo/src/a.py", "demo/src/deep/er/new.py", "demo/src/gone.py", "demo/src/tool.sh",
    ]  # fmt: skip
    assert (root / "src" / "a.py").read_text() == "two\n"
    assert (root / "src" / "deep" / "er" / "new.py").read_text() == "new\n"
    assert not (root / "src" / "gone.py").exists()
    assert os.access(root / "src" / "tool.sh", os.X_OK)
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


# -- the copy of the project: bytes of the commit, no git work tree


def test_the_worktree_holds_what_head_tracks_below_the_project_and_nothing_else(
    tmp_path, clone
):
    (clone / "demo" / "sealed").mkdir()
    (clone / "demo" / "sealed" / "key.toml").write_text("SEALEDMARK")  # untracked
    (clone / "demo" / "src" / "a.py").write_text("edited, not committed\n")
    (clone / "demo" / "x.log").write_text("ignored\n")
    work = tmp_path / "state" / "worktree"
    base = proposal.make_worktree(clone / ".git", PREFIX, work)
    assert base == git(clone, "rev-parse", "HEAD")
    files = sorted(
        p.relative_to(work).as_posix()
        for p in work.rglob("*")
        if p.is_file() or p.is_symlink()
    )
    assert files == [
        "demo/regen/decisions/d.toml",
        "demo/regen/runs/study/r.toml",
        "demo/src/a.py",
        "demo/src/gone.py",
        "demo/src/linked",
        "demo/src/tool.sh",
    ]  # no outside/, no .gitignore of the top, no sealed/, no .git
    assert (work / "demo/src/a.py").read_text() == "one\n"
    assert (work / "demo/src/linked").is_symlink()
    assert not (work / ".git").exists()


def test_the_copy_is_made_from_the_blobs_and_no_attribute_or_filter_acts_on_it(
    tmp_path, clone
):
    """Seen to fail with ``git worktree add``: the smudge filter of the clone ran."""
    marker = tmp_path / "SMUDGE-RAN"
    git(clone, "config", "filter.x.smudge", f"touch {marker}; cat")
    git(clone, "config", "core.autocrlf", "true")
    (clone / "demo" / ".gitattributes").write_text("* filter=x text eol=crlf\n")
    git(clone, "add", ".")
    git(clone, "commit", "-q", "-m", "attributes")
    work = tmp_path / "state" / "worktree"
    proposal.make_worktree(clone / ".git", PREFIX, work)
    assert not marker.exists()
    assert (work / "demo/src/a.py").read_bytes() == b"one\n"  # no CRLF conversion
    assert (
        proposal.collect(
            work, clone / ".git", git(clone, "rev-parse", "HEAD"), PREFIX
        ).count
        == 0
    )


def test_a_repository_without_a_commit_has_no_worktree(tmp_path):
    root = tmp_path / "empty"
    root.mkdir()
    git(root, "init", "-q")
    with pytest.raises(pi.PiError):
        proposal.make_worktree(root / ".git", "", tmp_path / "wt")


def test_a_worktree_that_an_earlier_run_left_is_replaced_by_a_fresh_one(
    tmp_path, clone
):
    work = tmp_path / "state" / "worktree"
    proposal.make_worktree(clone / ".git", PREFIX, work)
    (work / "left-over.txt").write_text("x")
    (clone / "demo" / "b.txt").write_text("two\n")
    git(clone, "add", ".")
    git(clone, "commit", "-q", "-m", "second")
    proposal.make_worktree(clone / ".git", PREFIX, work)
    assert not (work / "left-over.txt").exists() and (work / "demo/b.txt").exists()


def test_removing_the_worktree_removes_a_directory_that_pi_made_unreadable(
    tmp_path, clone
):
    work = tmp_path / "state" / "worktree"
    proposal.make_worktree(clone / ".git", PREFIX, work)
    locked = work / "demo" / "locked"
    locked.mkdir()
    (locked / "f").write_text("x")
    locked.chmod(0)
    proposal.remove_worktree(work)
    assert not work.exists()
    proposal.remove_worktree(work)  # again: nothing to do


# -- B3: nothing that pi writes makes the interface run a program


def reviewers_sequence(work: Path, marker: Path, gitdir_line: str = "gitdir: g\n"):
    """What the review reproduced: a ``.git`` pointer file that names a directory pi wrote,
    a configuration there with a filter and a monitor that touch a marker, and attributes
    that turn the filter on."""
    edit(work, ".git", gitdir_line)
    edit(
        work,
        "g/config",
        f"[core]\n\trepositoryformatversion = 0\n\tfsmonitor = touch {marker}-monitor\n"
        f'[filter "x"]\n\tclean = touch {marker}\n',
    )
    edit(work, "g/HEAD", "ref: refs/heads/main\n")
    edit(work, ".gitattributes", "* filter=x\n")
    edit(work, "demo/src/new.py", "new\n")


def test_a_git_pointer_pi_wrote_is_a_violation_and_no_program_runs(made, tmp_path):
    work, _base, _root = made
    marker = tmp_path / "MARKER"
    reviewers_sequence(work, marker)
    with pytest.raises(proposal.Violation, match="git directory or file"):
        collect(made)
    assert not marker.exists() and not Path(f"{marker}-monitor").exists()


def test_a_pointer_to_the_real_git_directory_leaves_the_index_of_the_clone_alone(
    made, tmp_path, clone
):
    work, _, _root = made
    index = (clone / ".git" / "index").read_bytes()
    status = git(clone, "status", "--porcelain")
    reviewers_sequence(work, tmp_path / "M", f"gitdir: {clone / '.git'}\n")
    with pytest.raises(proposal.Violation):
        collect(made)
    assert (clone / ".git" / "index").read_bytes() == index
    assert git(clone, "status", "--porcelain") == status


@pytest.mark.parametrize(
    "where",
    [
        ".git",
        ".GIT",
        ".Git",
        "demo/src/.git",
        "demo/src/deep/.git/config",
        ".git ",
        ".g\u200bit",
        "GIT~1",
    ],
)
def test_a_git_directory_or_file_anywhere_in_the_worktree_is_a_violation(made, where):
    work, _, _ = made
    edit(work, where, "gitdir: x\n")
    with pytest.raises(proposal.Violation):
        collect(made)


def test_the_proposal_is_read_without_git_in_the_worktree(made, monkeypatch):
    """Seen to fail with ``git add -A`` in the worktree: the call named the worktree."""
    work, _, _ = made
    edit(work, "demo/src/new.py", "new\n")
    seen = []
    real = proposal.run_git

    def spy(cwd, *args, **kw):
        seen.append((Path(cwd), args[:1], kw.get("git_dir")))
        return real(cwd, *args, **kw)

    monkeypatch.setattr(proposal, "run_git", spy)
    collect(made)
    assert seen and all(w != work and work not in w.parents for w, _, _ in seen)
    assert all(g is not None for _, _, g in seen)  # always an explicit git directory


def test_git_in_the_clone_runs_no_program_of_the_configuration(tmp_path, clone):
    """Seen to fail with the old ``run_git``: ``core.fsmonitor`` ran with ``git status``."""
    marker = tmp_path / "MONITOR"
    git(clone, "config", "core.fsmonitor", f"touch {marker}")
    git(clone, "config", "diff.external", f"touch {marker}")
    (clone / "demo" / "src" / "a.py").write_text("changed\n")
    before = pi.fingerprint(clone / "demo")
    assert before.files["demo/src/a.py"].startswith(" M ")
    assert not marker.exists()


def test_a_git_environment_of_the_server_is_not_inherited(tmp_path, clone, monkeypatch):
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nowhere"))
    monkeypatch.setenv("GIT_WORK_TREE", str(tmp_path / "nowhere"))
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "core.fsmonitor")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", f"touch {tmp_path / 'ENV'}")
    assert pi.run_git(clone, "rev-parse", "--show-toplevel").stdout.strip()
    pi.fingerprint(clone / "demo")
    assert not (tmp_path / "ENV").exists()


# -- I1: what the person sees is what is applied


def test_the_digest_binds_the_bytes_the_mode_and_a_deletion(made):
    work, _, _ = made
    edit(work, "demo/src/a.py", "two\n")
    first = collect(made).digest
    (work / "demo/src/tool.sh").chmod(0o755)
    second = collect(made).digest
    (work / "demo/src/gone.py").unlink()
    third = collect(made).digest
    assert len({first, second, third}) == 3


def test_the_press_writes_the_bytes_that_were_hashed_and_reads_the_worktree_no_more(
    made,
):
    """Seen to fail with ``shutil.copyfile`` from the worktree: the later bytes were
    written."""
    work, _, root = made
    edit(work, "demo/src/a.py", "what the page showed\n")
    found = collect(made)
    edit(work, "demo/src/a.py", "CHANGED AFTER THE HASH\n")
    reasons, done = proposal.apply(
        found, found.digest, root, PREFIX, root.parent / ".git"
    )
    assert reasons == [] and done == ["demo/src/a.py"]
    assert (root / "src" / "a.py").read_text() == "what the page showed\n"


@pytest.mark.parametrize(
    "name",
    [
        "a.py",
        "a.toml",
        "a.md",
        "a.qmd",
        "a.txt",
        "a.cfg",
        "a.ini",
        "a.yml",
        "a.yaml",
        "a.json",
        "a.sh",
        "LICENSE",
        "Makefile",
    ],
)
def test_a_file_with_a_text_name_that_is_no_text_is_refused_not_named_as_binary(
    made, name
):
    work, _, _ = made
    edit(work, f"demo/{name}", b"\xff\xfe\x00 not text")
    found = refuse(made)
    assert len(found) == 1 and "cannot be shown" in found[0] and name in found[0]
    assert go(made)[1] == []


def test_a_binary_file_with_another_name_is_named_and_may_be_applied(made):
    work, _, root = made
    edit(work, "demo/logo.png", b"\x89PNG\x00\x01")
    found = collect(made)
    assert found.changes[0].binary and "Binary file demo/logo.png" in found.diff
    assert refuse(made) == []
    assert go(made)[1] == ["demo/logo.png"]
    assert (root / "logo.png").read_bytes() == b"\x89PNG\x00\x01"


def test_a_difference_above_the_limit_is_refused_with_its_size_and_not_cut(
    made, monkeypatch
):
    work, _, root = made
    monkeypatch.setattr(proposal, "MAX_DIFF", 200)
    edit(work, "demo/src/big.py", "".join(f"line {n}\n" for n in range(100)))
    found = collect(made)
    assert found.diff == "" and found.diff_chars > 200
    reasons = refuse(made)
    assert any(
        f"too large to be read on one page: {found.diff_chars} characters" in r
        for r in reasons
    )
    assert go(made)[1] == [] and not (root / "src" / "big.py").exists()


def test_the_whole_difference_up_to_the_limit_is_shown(made):
    work, _, _ = made
    body = "".join(f"line {n}\n" for n in range(5000))
    edit(work, "demo/src/big.py", body)
    found = collect(made)
    assert body.splitlines()[-1] in found.diff and refuse(made) == []


def test_control_and_direction_characters_are_made_visible_in_the_difference(made):
    work, _, _ = made
    edit(work, "demo/src/n.py", "x = 1\u202e # reversed\x1b[31m red\u200b\r\n")
    edit(work, "demo/src/na\u202eme.py", "y\n")
    found = collect(made)
    assert "\u202e" not in found.diff and "\x1b" not in found.diff
    for shown in ("\\u202e", "\\u001b", "\\u200b", "\\u000d"):
        assert shown in found.diff, shown
    assert "\\u202e" in found.diff.split("na")[1]  # the file name in the header
    assert found.seen
    assert proposal.visible("a\nb\tc") == ("a\nb\tc", False)
    assert proposal.visible("\U000e0041")[0] == "\\U000e0041"


def test_a_proposal_that_touches_what_later_runs_is_listed(made):
    paths = [
        "regen/agents.toml", "pyproject.toml", "uv.lock", "conftest.py",
        "tests/test_x.py", "src/deep/tests/data.json", "src/a.py", ".gitignore",
        "regen/ui.toml", "regen/architecture.toml", "regen/units/ui.x.toml",
    ]  # fmt: skip
    quiet = ["README.md", "docs/a.qmd", "src/data.json", "regen/other.toml"]
    assert proposal.steering(paths + quiet) == paths


@pytest.mark.parametrize("name", [".gitattributes", ".gitmodules", ".GitAttributes"])
def test_git_files_that_make_git_run_programs_are_refused_outright(made, name):
    work, _, root = made
    edit(work, f"demo/{name}", "* filter=x\n")
    found = refuse(made)
    assert len(found) == 1 and "read by git" in found[0]
    assert go(made)[1] == [] and not (root / name).exists()


def test_a_gitignore_is_allowed_and_listed_among_the_files_that_steer(made):
    work, _, _ = made
    edit(work, "demo/.gitignore", "*.tmp\n")
    assert refuse(made) == []
    assert proposal.steering(["demo/.gitignore"[5:]]) == [".gitignore"]


def test_a_component_git_in_the_path_is_refused(made):
    _, _, root = made
    fake = proposal.Proposal(
        (proposal.Change("demo/src/.git/hooks/pre-commit", "new", "100755", "000000"),),
        "", "d",
    )  # fmt: skip
    found = proposal.refusals(fake, root, PREFIX, root.parent / ".git")
    assert len(found) == 1 and "git directory" in found[0]


def test_a_target_whose_directory_resolves_below_runs_is_refused(made):
    """A link in the clone that leads into regen/runs: the path does not say so."""
    work, _, root = made
    (root / "src" / "lnk").symlink_to(root / "regen" / "runs" / "study")
    edit(work, "demo/src/lnk/x.toml", "forged\n")
    found = refuse(made)
    assert found and "below regen/runs, regen/decisions or .git" in found[0]
    assert not (root / "regen" / "runs" / "study" / "x.toml").exists()


def test_a_target_whose_directory_resolves_into_the_git_directory_is_refused(
    tmp_path,
):
    """The project is the top of its repository: a link ``hooks`` to ``.git/hooks``."""
    top = tmp_path / "top"
    top.mkdir()
    git(top, "init", "-q", "-b", "main")
    (top / "a.txt").write_text("a\n")
    git(top, "add", ".")
    git(top, "commit", "-q", "-m", "init")
    (top / "hooks").symlink_to(top / ".git" / "hooks")
    work = tmp_path / "wt"
    base = proposal.make_worktree(top / ".git", "", work)
    edit(work, "hooks/pre-commit", "#!/bin/sh\necho hacked\n")
    found = proposal.refusals(
        proposal.collect(work, top / ".git", base, ""), top, "", top / ".git"
    )
    assert found and "regen/runs, regen/decisions or .git" in found[0]
    assert not (top / ".git" / "hooks" / "pre-commit").exists()


def test_an_ignored_file_is_part_of_the_proposal_so_that_the_person_sees_it(made):
    work, _, _ = made
    edit(work, "demo/x.log", "log\n")
    assert [c.path for c in collect(made).changes] == ["demo/x.log"]


# -- L1: limits


def test_a_file_above_the_size_limit_is_refused_and_an_old_large_file_is_not(
    tmp_path, clone, monkeypatch
):
    (clone / "demo" / "old.dat").write_bytes(b"x" * 5000)
    git(clone, "add", ".")
    git(clone, "commit", "-q", "-m", "big")
    work = tmp_path / "state" / "worktree"
    base = proposal.make_worktree(clone / ".git", PREFIX, work)
    made = (work, base, clone / "demo")
    monkeypatch.setattr(proposal, "MAX_FILE", 1000)
    assert refuse(made) == [
        "The proposal changes no file."
    ]  # unchanged, not "too large"
    edit(work, "demo/new.dat", b"y" * 2000)
    found = refuse(made)
    assert len(found) == 1 and "larger than" in found[0] and "new.dat" in found[0]
    assert go(made)[1] == []


def test_a_file_that_is_no_regular_file_is_refused(made):
    work, _, _ = made
    os.mkfifo(work / "demo" / "pipe")
    assert any("no regular file" in r for r in refuse(made))
