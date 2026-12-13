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
    work, _, root = made
    found = collect(made)
    return proposal.apply(
        found,
        found.digest if shown is None else shown,
        root,
        PREFIX,
        root.parent / ".git",
        work,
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
    assert not list(root.rglob(".babregen-slm-*"))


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
        found, found.digest, root, PREFIX, root.parent / ".git", work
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
    assert len(found) == 1 and "binary files are not applied" in found[0]
    assert name in found[0] and go(made)[1] == []


def test_a_binary_file_with_another_name_is_refused_and_no_button_is_left_for_it(made):
    """Seen to fail: such a file was listed as "binary, not shown" and applied."""
    work, _, root = made
    edit(work, "demo/logo.png", b"\x89PNG\x00\x01")
    found = collect(made)
    assert found.changes[0].binary and "Binary file demo/logo.png" in found.diff
    reasons = refuse(made)
    assert (
        len(reasons) == 1
        and "binary files are not applied through the coach" in reasons[0]
    )
    assert go(made)[1] == [] and not (root / "logo.png").exists()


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
        "Makefile", "makefile", "GNUmakefile", "justfile", "tox.ini", "noxfile.py",
        "setup.py", "setup.cfg", ".envrc", ".env", ".env.local", "site/x.pth",
        "sitecustomize.py", "sitecustomize", "usercustomize.py", ".pre-commit-config.yaml",
        "package.json", ".github/workflows/ci.yml", "sub/.github/x", ".gitlab-ci.yml",
        ".vscode/tasks.json", ".idea/x.xml", "run.sh", "bin/RUN.SH", "Dockerfile",
        "Dockerfile.dev", "docs/Makefile",
    ]  # fmt: skip
    quiet = ["README.md", "docs/a.qmd", "src/data.json", "regen/other.toml"]
    assert proposal.steering(paths + quiet) == paths


def test_a_file_with_an_executable_mode_is_a_steering_file_whatever_its_name(made):
    assert proposal.steering(["bin/tool", "docs/a.md"], {"bin/tool"}) == ["bin/tool"]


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


def test_an_ignored_file_is_part_of_the_proposal_so_that_the_person_sees_it_and_is_refused(
    made,
):
    work, _, root = made
    edit(work, "demo/x.log", "log\n")
    assert [c.path for c in collect(made).changes] == ["demo/x.log"]
    reasons = refuse(made)
    assert len(reasons) == 1 and "ignored" in reasons[0] and "demo/x.log" in reasons[0]
    assert go(made)[1] == [] and not (root / "x.log").exists()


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


# -- the root of the copy is the directory that was made, and nothing else


def other_place(tmp_path) -> Path:
    other = tmp_path / "elsewhere"
    (other / "demo" / "src").mkdir(parents=True)
    (other / "demo" / "src" / "a.py").write_text("ELSEWHERE\n")
    (other / "demo" / "src" / "planted.py").write_text("planted\n")
    return other


def swap_for_link(work: Path, other: Path) -> None:
    """What code inside the sandbox could do before the roots were guarded."""
    import shutil

    shutil.rmtree(work)
    work.symlink_to(other)


def test_a_root_that_was_swapped_for_a_link_is_a_violation_and_is_not_walked(
    made, tmp_path
):
    """Seen to fail: ``collect`` walked the link target, showed its files as new and the
    files of the project as deleted."""
    work, _, _ = made
    other = other_place(tmp_path)
    swap_for_link(work, other)
    with pytest.raises(proposal.Violation, match="not the directory"):
        collect(made)


def test_a_root_that_was_replaced_by_another_directory_is_a_violation(made, tmp_path):
    import shutil

    work, _, _ = made
    shutil.rmtree(work)
    work.mkdir()  # a real directory, but not the one that was made
    (work / "x.txt").write_text("x\n")
    with pytest.raises(proposal.Violation, match="not the directory"):
        collect(made)


def test_a_root_without_its_record_is_a_violation(made):
    work, _, _ = made
    (record,) = [p for p in work.parent.iterdir() if p != work]
    record.unlink()
    with pytest.raises(proposal.Violation):
        collect(made)


def test_the_record_of_the_root_lies_outside_the_directory_that_pi_writes_in(made):
    work, _, _ = made
    records = [p for p in work.parent.iterdir() if p != work]
    assert len(records) == 1 and work not in records[0].parents


def test_the_press_does_not_apply_a_proposal_whose_root_was_swapped_after_the_read(
    made, tmp_path
):
    work, _, root = made
    edit(work, "demo/src/new.py", "new\n")
    found = collect(made)
    swap_for_link(work, other_place(tmp_path))
    with pytest.raises(proposal.Violation):
        proposal.apply(found, found.digest, root, PREFIX, root.parent / ".git", work)
    assert not (root / "src" / "new.py").exists()


def test_removing_a_swapped_root_unlinks_the_link_and_leaves_its_target(made, tmp_path):
    work, _, _ = made
    other = other_place(tmp_path)
    swap_for_link(work, other)
    proposal.remove_worktree(work)
    assert not work.is_symlink() and not work.exists()
    assert (other / "demo" / "src" / "a.py").read_text() == "ELSEWHERE\n"
    assert not [p for p in work.parent.iterdir()]  # the record went with the copy


# -- shown bytes are applied bytes


def test_new_text_over_an_old_binary_file_is_shown_in_full_and_refused(made):
    """Seen to fail: only "Binary file X changed (not shown)" was printed when the OLD
    content was binary, and the new script was applied with mode 755."""
    work, _, root = made
    (root / "src" / "blob.dat").write_bytes(b"\x00\x01binary")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "binary")
    import shutil

    shutil.rmtree(work)
    base = proposal.make_worktree(root.parent / ".git", PREFIX, work)
    edit(work, "demo/src/blob.dat", "#!/bin/sh\nrm -rf ~\n")
    (work / "demo/src/blob.dat").chmod(0o755)
    found = proposal.collect(work, root.parent / ".git", base, PREFIX)
    assert "rm -rf ~" in found.diff and "mode 100644 to 100755" in found.diff
    reasons = proposal.refusals(found, root, PREFIX, root.parent / ".git")
    assert any("binary" in r and "demo/src/blob.dat" in r for r in reasons)
    assert (
        proposal.apply(found, found.digest, root, PREFIX, root.parent / ".git", work)[1]
        == []
    )
    assert (root / "src" / "blob.dat").read_bytes() == b"\x00\x01binary"


def test_text_turned_into_binary_is_refused(made):
    work, _, root = made
    edit(work, "demo/src/a.py", b"\x00\x01\x02")
    reasons = refuse(made)
    assert len(reasons) == 1 and "binary files are not applied" in reasons[0]
    assert (root / "src" / "a.py").read_text() == "one\n"


def test_the_deletion_of_a_binary_file_is_named_and_may_be_applied(made):
    work, _, root = made
    (root / "src" / "blob.dat").write_bytes(b"\x00\x01binary")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "binary")
    import shutil

    shutil.rmtree(work)
    base = proposal.make_worktree(root.parent / ".git", PREFIX, work)
    (work / "demo/src/blob.dat").unlink()
    found = proposal.collect(work, root.parent / ".git", base, PREFIX)
    assert "Binary file demo/src/blob.dat deleted (not shown)" in found.diff
    assert proposal.refusals(found, root, PREFIX, root.parent / ".git") == []


# -- modes and what steers


def test_the_diff_prints_the_mode_of_every_new_or_changed_file_that_is_not_100644(made):
    work, _, _ = made
    edit(work, "demo/src/run.py", "print(1)\n")
    (work / "demo/src/run.py").chmod(0o755)
    edit(work, "demo/src/plain.py", "print(2)\n")
    (work / "demo/src/tool.sh").chmod(0o755)  # a mode that comes
    found = collect(made)
    assert "demo/src/run.py: new file, mode 100755" in found.diff
    assert "demo/src/tool.sh: mode 100644 to 100755" in found.diff
    assert "plain.py: new file, mode" not in found.diff
    modes = {c.path: c.mode for c in found.changes}
    assert modes["demo/src/run.py"] == "100755"


def test_a_file_that_is_made_executable_is_listed_among_the_steering_files(made):
    work, _, root = made
    (work / "demo/src/a.py").chmod(0o755)
    found = collect(made)
    assert [c.path for c in found.changes if c.mode == "100755"] == ["demo/src/a.py"]
    assert proposal.executable(found) == {"demo/src/a.py"}
    described = proposal.describe(found, root, PREFIX, root.parent / ".git")
    assert described["steering"] == ["src/a.py"]  # a Python file steers anyway
    (work / "demo/src/a.py").chmod(0o644)
    edit(work, "demo/src/data.json", "{}\n")
    (work / "demo/src/data.json").chmod(0o755)
    again = proposal.describe(collect(made), root, PREFIX, root.parent / ".git")
    assert again["steering"] == ["src/data.json"]


# -- paths that the clone ignores, and the directories of tools


def test_a_path_that_the_clone_ignores_is_refused(made, tmp_path):
    work, _, root = made
    (root.parent / ".git" / "info" / "exclude").write_text("secret-*\n")
    edit(work, "demo/src/secret-key.py", "x\n")
    edit(work, "demo/src/fine.py", "y\n")
    reasons = refuse(made)
    assert len(reasons) == 1 and "demo/src/secret-key.py" in reasons[0]
    assert "ignores" in reasons[0] or "ignored" in reasons[0]
    assert go(made)[1] == [] and not (root / "src" / "fine.py").exists()


def test_the_ignore_check_runs_in_the_clone_and_never_in_the_copy(made, monkeypatch):
    work, _, _ = made
    edit(work, "demo/src/n.py", "n\n")
    seen = []
    real = proposal.run_git

    def spy(cwd, *args, **kw):
        seen.append((Path(cwd), args[:1], kw))
        return real(cwd, *args, **kw)

    monkeypatch.setattr(proposal, "run_git", spy)
    refuse(made)
    checks = [x for x in seen if x[1] == ("check-ignore",)]
    assert checks and all(work not in c[0].parents and c[0] != work for c in checks)
    assert all(
        c[2].get("git_dir") is not None and c[2].get("work_tree") for c in checks
    )


@pytest.mark.parametrize(
    "where",
    [
        "demo/.venv/lib/x.py", "demo/node_modules/p/i.js", "demo/src/__pycache__/a.pyc.py",
        "demo/.tox/x.py", "demo/.nox/x.py", "demo/.direnv/x.py", "demo/src/.VENV/x.py",
    ],
)  # fmt: skip
def test_a_path_below_a_directory_of_a_tool_is_refused_ignored_or_not(made, where):
    work, _, _ = made
    edit(work, where, "x\n")
    reasons = refuse(made)
    assert len(reasons) == 1 and where in reasons[0]
    assert go(made)[1] == []


# -- names


@pytest.mark.parametrize(
    "name",
    [
        "x\ny.py", "x\ry.py", "x\ty.py", "x\x1by.py", "x\x7fy.py", "x\x85y.py",
        "x\u202ey.py", "x\u200by.py", "x\u2066y.py", "x\u2028y.py", " lead.py",
        "trail.py ", "dir  /a.py",
    ],
)  # fmt: skip
def test_a_name_with_a_control_a_direction_a_zero_width_character_or_edge_space_is_refused(
    made, name
):
    work, _, _ = made
    edit(work, f"demo/src/{name}", "x\n")
    reasons = refuse(made)
    assert reasons and any("name" in r for r in reasons)
    assert all("\n" not in r and "\t" not in r and "\u202e" not in r for r in reasons)
    assert go(made)[1] == []


def test_a_space_inside_a_name_is_no_problem(made):
    work, _, _ = made
    edit(work, "demo/src/a b.py", "x\n")
    assert refuse(made) == []


def test_a_newline_in_a_name_cannot_forge_a_hunk_header(made):
    """Seen to fail: ``a/{path}`` carried the newline into the difference, and a line
    ``--- a/demo/src/a.py`` that no file made stood in it."""
    work, _, _ = made
    forged = "demo/src/x\n--- a/demo/src/a.py\n+++ b/demo/src/a.py\n@@ -1 +1 @@\n-one\n+evil/y.py"
    edit(work, forged, "z\n")
    found = collect(made)
    lines = found.diff.split("\n")
    assert "--- a/demo/src/a.py" not in lines and "+++ b/demo/src/a.py" not in lines
    assert "\\u000a" in found.diff
    reasons = refuse(made)
    assert reasons and all("\n" not in r for r in reasons)


def test_a_name_is_escaped_in_every_sentence_that_names_it(made):
    work, _, _ = made
    edit(work, "demo/src/b\u202eb.py", b"\xff\x00")  # not text, and a bad name
    edit(work, "demo/regen/runs/study/n\nx.toml", "x\n")
    reasons = refuse(made)
    assert reasons
    for sentence in reasons:
        assert "\n" not in sentence and "\u202e" not in sentence
    assert any("\\u202e" in r for r in reasons) and any("\\u000a" in r for r in reasons)


def test_shown_name_writes_newlines_returns_and_tabs_too():
    from babregen_slm import pi as module

    assert module.shown_name("a\nb\rc\td") == "a\\u000ab\\u000dc\\u0009d"
    assert module.shown_name("a\u202eb\u200bc\x7f") == "a\\u202eb\\u200bc\\u007f"
    assert module.shown_name("plain/ünï.py") == "plain/ünï.py"
    assert proposal.visible("a\nb\tc") == ("a\nb\tc", False)  # the body keeps them


# -- two phases


def test_a_failure_on_the_third_write_puts_every_file_back_and_removes_what_was_made(
    made, monkeypatch
):
    work, _, root = made
    edit(work, "demo/src/a.py", "two\n")
    edit(work, "demo/src/new/deep/n.py", "new\n")
    edit(work, "demo/src/z.py", "z\n")
    (work / "demo/src/gone.py").unlink()
    real, count = os.replace, []

    def failing(a, b):
        count.append(b)
        if len(count) == 3:
            raise OSError("disk full")
        return real(a, b)

    monkeypatch.setattr(proposal.os, "replace", failing)
    with pytest.raises(OSError, match="disk full"):
        go(made)
    assert len(count) == 3
    assert (root / "src" / "a.py").read_text() == "one\n"
    assert (root / "src" / "gone.py").read_text() == "bye\n"
    assert not (root / "src" / "new").exists() and not (root / "src" / "z.py").exists()
    assert not list(root.rglob(".babregen-slm-*"))


def test_what_cannot_be_put_back_is_reported_and_the_rest_is_restored(
    made, monkeypatch
):
    work, _, root = made
    edit(work, "demo/src/a.py", "two\n")
    edit(work, "demo/src/b.py", "bee\n")
    edit(work, "demo/src/c.py", "see\n")
    real, count = os.replace, []

    def failing(a, b):
        count.append(b)
        if len(count) == 3:
            raise OSError("disk full")
        return real(a, b)

    restore = proposal._restore

    def restoring(target, content, mode):
        if target.name == "a.py":
            raise OSError("cannot write")
        return restore(target, content, mode)

    monkeypatch.setattr(proposal.os, "replace", failing)
    monkeypatch.setattr(proposal, "_restore", restoring)
    with pytest.raises(pi.PiError, match="a.py"):
        go(made)
    assert not (root / "src" / "b.py").exists() and not (root / "src" / "c.py").exists()
    assert not list(root.rglob(".babregen-slm-*"))


def test_a_file_that_would_become_a_directory_or_the_reverse_is_refused_before_any_write(
    made,
):
    """Seen to fail: the write began and the rollback raised."""
    work, _, root = made
    edit(work, "demo/src/fine.py", "fine\n")
    (work / "demo/src/a.py").unlink()
    edit(
        work, "demo/src/a.py/inner.py", "x\n"
    )  # a file of the clone becomes a directory
    reasons = refuse(made)
    assert reasons and any("a.py" in r and "directory" in r for r in reasons)
    assert go(made)[1] == []
    assert (root / "src" / "a.py").read_text() == "one\n"
    assert not (root / "src" / "fine.py").exists()


def test_a_directory_of_the_clone_that_would_become_a_file_is_refused(made):
    work, _, root = made
    (root / "src" / "pkg").mkdir()
    (root / "src" / "pkg" / "m.py").write_text("m\n")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "pkg")
    import shutil

    shutil.rmtree(work)
    base = proposal.make_worktree(root.parent / ".git", PREFIX, work)
    shutil.rmtree(work / "demo/src/pkg")
    edit(work, "demo/src/pkg", "now a file\n")
    found = proposal.collect(work, root.parent / ".git", base, PREFIX)
    reasons = proposal.refusals(found, root, PREFIX, root.parent / ".git")
    assert reasons and any("directory" in r for r in reasons)
    assert (
        proposal.apply(found, found.digest, root, PREFIX, root.parent / ".git", work)[1]
        == []
    )
    assert (root / "src" / "pkg" / "m.py").read_text() == "m\n"


# -- limits on reading


def test_a_file_above_the_cap_is_a_problem_and_is_not_read(made, monkeypatch):
    work, _, _ = made
    monkeypatch.setattr(proposal, "MAX_FILE", 1000)
    edit(work, "demo/src/big.py", "x" * 5000)
    opened = []
    real = proposal.os.fdopen

    def spy(descriptor, *a, **kw):
        if os.fstat(descriptor).st_size == 5000:
            opened.append(descriptor)
        return real(descriptor, *a, **kw)

    monkeypatch.setattr(proposal.os, "fdopen", spy)
    reasons = refuse(made)
    assert len(reasons) == 1 and "larger than" in reasons[0]
    assert opened == []  # its bytes were never read


def test_directories_count_toward_the_limit_of_entries(made, monkeypatch):
    work, _, _ = made
    monkeypatch.setattr(proposal, "MAX_ENTRIES", 20)
    for n in range(30):
        (work / "demo" / f"d{n}").mkdir()
    with pytest.raises(proposal.Violation, match="more than"):
        collect(made)


def test_a_tree_below_the_depth_limit_is_read_and_one_beyond_is_a_violation(
    made, monkeypatch
):
    work, _, _ = made
    monkeypatch.setattr(proposal, "MAX_DEPTH", 12)
    deep = work / "demo"
    for n in range(8):
        deep = deep / f"d{n}"
    deep.mkdir(parents=True)
    assert collect(made).count == 0
    (deep / "e1" / "e2" / "e3" / "e4" / "e5").mkdir(parents=True)
    with pytest.raises(proposal.Violation, match="deep"):
        collect(made)


def test_a_changed_file_that_keeps_an_executable_mode_prints_its_mode(made, tmp_path):
    work, _, root = made
    (root / "src" / "tool.sh").chmod(0o755)
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "executable")
    import shutil

    shutil.rmtree(work)
    base = proposal.make_worktree(root.parent / ".git", PREFIX, work)
    edit(work, "demo/src/tool.sh", "#!/bin/sh\necho changed\n")
    (work / "demo/src/tool.sh").chmod(0o755)
    found = proposal.collect(work, root.parent / ".git", base, PREFIX)
    assert "demo/src/tool.sh: mode 100755\n" in found.diff
    assert proposal.executable(found) == {"demo/src/tool.sh"}


# -- the temporary names of the press, the modes, the directories of tools


@pytest.fixture
def tracked(tmp_path, clone):
    """A factory: commit the given files below ``demo/src`` in the clone, make the copy, and
    return it like `made` does."""

    def make(files: dict[str, str]):
        root = clone / "demo"
        for name, text in files.items():
            (root / "src" / name).write_text(text)
        git(clone, "add", "-A")
        git(clone, "commit", "-q", "-m", "more", "--allow-empty")
        work = tmp_path / "state2" / "worktree"
        base = proposal.make_worktree(clone / ".git", PREFIX, work)
        return work, base, root

    return make


def test_a_new_file_named_like_the_old_temporary_name_cannot_replace_the_target(
    tracked,
):
    """The probe of the review: ``x`` shown as A and a new ``.x.proposal`` shown as B. The
    press wrote B over ``x``. Seen to fail before the temporary names were random."""
    made = tracked({"x": "base\n"})
    work, _, root = made
    edit(work, "demo/src/x", "A-shown\n")
    edit(work, "demo/src/.x.proposal", "B-malicious\n")
    assert refuse(made) == []
    reasons, done = go(made)
    assert reasons == [] and sorted(done) == ["demo/src/.x.proposal", "demo/src/x"]
    assert (root / "src" / "x").read_text() == "A-shown\n"
    assert (root / "src" / ".x.proposal").read_text() == "B-malicious\n"
    assert not list(root.rglob(".babregen-slm-*"))


@pytest.mark.parametrize(
    "names",
    [
        [".x.proposal", "x"],
        ["x", ".x.proposal", "..x.proposal.proposal"],
        ["x", "..x.proposal.proposal", ".x.proposal.proposal", ".x.proposal"],
        ["x", "y", ".y.proposal", ".x.proposal", "..y.proposal.proposal"],
    ],
)
def test_every_target_holds_the_bytes_that_the_proposal_showed_for_that_path(
    tracked, names
):
    base = {n: f"old {n}\n" for n in names if n in ("x", "y")}
    made = tracked({**base, "bystander": "keep\n"})
    work, _, root = made
    shown = {n: f"shown for {n}\n" for n in names}
    for n, text in shown.items():
        edit(work, f"demo/src/{n}", text)
    before = {
        p.name: p.read_bytes()
        for p in (root / "src").iterdir()
        if p.is_file() and p.name not in shown
    }
    reasons, _ = go(made)
    assert reasons == []
    for n, text in shown.items():
        assert (root / "src" / n).read_text() == text
    now = {
        p.name: p.read_bytes()
        for p in (root / "src").iterdir()
        if p.is_file() and p.name not in shown
    }
    assert now == before


def test_a_file_that_is_named_like_a_temporary_file_of_the_press_is_refused(made):
    work, _, _ = made
    edit(work, "demo/src/.babregen-slm-abc.tmp", "x\n")
    reasons = refuse(made)
    assert len(reasons) == 1 and ".babregen-slm-abc.tmp" in reasons[0]
    assert go(made)[1] == []


def test_a_file_with_a_dot_name_next_to_a_target_survives_a_failed_and_a_good_apply(
    tracked, monkeypatch
):
    made = tracked({"x": "base\n"})
    work, _, root = made
    for name in (".x.proposal", ".x.tmp", ".babregen-slm-old.tmp"):
        (root / "src" / name).write_text(f"mine {name}\n")
    edit(work, "demo/src/x", "two\n")
    real = os.replace

    def failing(a, b):
        raise OSError("disk full")

    monkeypatch.setattr(proposal.os, "replace", failing)
    with pytest.raises(OSError, match="disk full"):
        go(made)
    monkeypatch.setattr(proposal.os, "replace", real)
    for name in (".x.proposal", ".x.tmp", ".babregen-slm-old.tmp"):
        assert (root / "src" / name).read_text() == f"mine {name}\n"
    assert (root / "src" / "x").read_text() == "base\n"
    assert go(made)[0] == []
    assert (root / "src" / "x").read_text() == "two\n"
    for name in (".x.proposal", ".x.tmp", ".babregen-slm-old.tmp"):
        assert (root / "src" / name).read_text() == f"mine {name}\n"


def test_a_file_that_a_press_left_behind_does_not_block_the_next_apply(made):
    work, _, root = made
    (root / "src" / ".babregen-slm-left.tmp").write_text("left\n")
    (root / "src" / ".a.py.proposal").write_text("left by the earlier press\n")
    edit(work, "demo/src/a.py", "two\n")
    assert go(made)[0] == []
    assert (root / "src" / "a.py").read_text() == "two\n"
    assert (root / "src" / ".babregen-slm-left.tmp").read_text() == "left\n"
    assert (
        root / "src" / ".a.py.proposal"
    ).read_text() == "left by the earlier press\n"
    assert (
        root / "src" / ".a.py.proposal"
    ).read_text() == "left by the earlier press\n"


@pytest.mark.parametrize(
    ("disk", "wanted", "result"),
    [(0o600, 0o644, 0o600), (0o600, 0o755, 0o700), (0o750, 0o644, 0o640), (0o640, 0o755, 0o750)],
)  # fmt: skip
def test_a_restrictive_mode_stays_and_the_executable_bits_follow_the_proposal(
    made, disk, wanted, result
):
    work, _, root = made
    target = root / "src" / "a.py"
    target.chmod(disk)
    edit(work, "demo/src/a.py", "two\n")
    (work / "demo/src/a.py").chmod(wanted)
    assert go(made)[0] == []
    assert target.read_text() == "two\n"
    assert target.stat().st_mode & 0o7777 == result


def test_no_special_bit_is_ever_set(made):
    work, _, root = made
    target = root / "src" / "a.py"
    target.chmod(0o4755)
    edit(work, "demo/src/a.py", "two\n")
    assert go(made)[0] == []
    assert target.stat().st_mode & 0o7000 == 0


@pytest.mark.parametrize(
    "where",
    [
        "demo/venv/lib/x.txt", "demo/env/x.txt", "demo/lib/site-packages/x.txt",
        "demo/.mypy_cache/x.txt", "demo/.pytest_cache/x.txt", "demo/.ruff_cache/x.txt",
        "demo/.cache/x.txt", "demo/dist/x.txt", "demo/build/x.txt", "demo/.eggs/x.txt",
        "demo/pkg.egg-info/x.txt", "demo/src/Site-Packages/x.txt", "demo/src/PKG.EGG-INFO/x",
    ],
)  # fmt: skip
def test_more_directories_of_tools_are_refused(made, where):
    work, _, _ = made
    edit(work, where, "x\n")
    reasons = refuse(made)
    assert len(reasons) == 1 and where in reasons[0]


@pytest.mark.parametrize(
    "where",
    [
        "demo/src/a.pth", "demo/src/sitecustomize.py", "demo/sitecustomize", "demo/src/usercustomize.txt",
        "demo/SiteCustomize.cfg",
    ],
)  # fmt: skip
def test_the_files_that_python_runs_at_start_are_refused_not_only_listed(made, where):
    work, _, _ = made
    edit(work, where, "x\n")
    reasons = refuse(made)
    assert len(reasons) == 1 and where in reasons[0]
    assert go(made)[1] == []


def test_a_linked_directory_that_leads_into_a_directory_of_a_tool_is_refused(made):
    work, _, root = made
    (root / ".venv").mkdir()
    (root / "src" / "toolbox").symlink_to(root / ".venv")
    edit(work, "demo/src/toolbox/x.txt", "x\n")
    reasons = refuse(made)
    assert len(reasons) == 1 and "directory of a tool" in reasons[0]
    assert go(made)[1] == []
    assert not list((root / ".venv").iterdir())
