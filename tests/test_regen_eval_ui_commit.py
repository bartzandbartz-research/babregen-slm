# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Durable evaluations of the unit babregen_slm.ui.commit (regen/units/ui.commit.toml).

The commit and the push of the files that a job wrote, in real scratch repositories.
"""

from __future__ import annotations

import hashlib
import re
import stat
import subprocess
from pathlib import Path

import pytest
from babregen import studyplan
from babregen._tools import ConfigurationError
from conftest import git
from ui_client import Client, running

from babregen_slm.ui import commit
from babregen_slm.ui.jobs import Job


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch, tmp_path):
    """No identity, hook or setting of the machine reaches these repositories."""
    empty = tmp_path / "empty.gitconfig"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in (
        "GIT_AUTHOR_NAME",
        "GIT_AUTHOR_EMAIL",
        "GIT_COMMITTER_DATE",
        "GIT_AUTHOR_DATE",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def clone(git_repo, tmp_path):
    """The sample project with an identity and a bare upstream that it tracks."""
    bare = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "checkout", "-q", "-B", "main"], cwd=git_repo, check=True)
    git(git_repo, "config", "user.name", "Rater")
    git(git_repo, "config", "user.email", "rater@example.org")
    git(git_repo, "remote", "add", "origin", str(bare))
    git(git_repo, "push", "-q", "-u", "origin", "main")
    return git_repo


pytestmark = pytest.mark.regen


PROJECT = {"protocol": "why-add"}
"""A post of the setup page that writes regen/ui.toml."""


def job(*files: str, kind: str = "project", **inputs) -> Job:
    return Job(
        "20260101T000000Z-000001", kind, "t", inputs, "x", "y", "ok", tuple(files)
    )


def write(root: Path, rel: str, text: str = "x = 1\n") -> str:
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text(text)
    return rel


def commits(root: Path) -> list[str]:
    return git(root, "rev-list", "--reverse", "HEAD").split()


def test_a_commit_holds_exactly_the_named_files_with_the_shown_message(clone):
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    plan = commit.plan_commit(clone, j)
    assert (
        plan.message
        == "chore(regen): set the protocol and the study directory of the interface"
    )
    assert plan.branch == "main" and plan.upstream == "origin/main"
    before = commits(clone)
    done = commit.run_commit(clone, j, plan.digest)
    after = commits(clone)
    assert after[:-1] == before and len(after) == len(before) + 1
    shown = git(clone, "show", "--name-only", "--format=%s", "HEAD").split(chr(10) * 2)
    assert shown == [plan.message, "regen/ui.toml"]
    assert git(clone, "status", "--porcelain") == ""
    assert done.files == ("regen/ui.toml",) and after[-1][:12] in done.summary
    assert git(clone, "log", "-1", "--format=%an <%ae>") == "Rater <rater@example.org>"


def test_a_project_below_the_top_of_its_repository_commits_its_own_file(clone):
    project = clone / "examples" / "inner"
    write(project, "regen/ui.toml", "format = 1\n")
    write(clone, "regen/ui.toml", "format = 1\n")  # the same name at the top stays out
    j = job("regen/ui.toml")
    plan = commit.plan_commit(project, j)
    commit.run_commit(project, j, plan.digest)
    shown = git(clone, "show", "--name-only", "--format=", "HEAD").split()
    assert shown == ["examples/inner/regen/ui.toml"]
    assert git(clone, "status", "--porcelain").split() == ["??", "regen/ui.toml"]
    assert commit.plan_push(project).count == 1


def test_other_staged_changes_stay_staged_and_uncommitted(clone):
    write(clone, "other.txt", "staged\n")
    git(clone, "add", "other.txt")
    (clone / "README.tmp").write_text("loose\n")
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    commit.run_commit(clone, j, commit.plan_commit(clone, j).digest)
    assert git(clone, "show", "--name-only", "--format=", "HEAD") == "regen/ui.toml"
    assert git(clone, "diff", "--cached", "--name-only") == "other.txt"
    assert "README.tmp" in git(clone, "status", "--porcelain")


@pytest.mark.parametrize(
    "name", ["-dash.toml", "regen/[a]*.toml", "regen/:(top)x.toml", "regen/a b.toml"]
)
def test_a_name_with_a_dash_or_a_pathspec_character_is_taken_literally(clone, name):
    write(clone, name)
    write(
        clone, "regen/a.toml", "decoy = 1\n"
    )  # what the pathspec [a]* would also match
    j = job(name)
    commit.run_commit(clone, j, commit.plan_commit(clone, j).digest)
    assert git(clone, "show", "--name-only", "--format=", "HEAD") == name
    assert "regen/a.toml" in git(clone, "status", "--porcelain")


def test_a_changed_file_is_refused_after_the_page_was_shown(clone):
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    digest = commit.plan_commit(clone, j).digest
    write(clone, "regen/ui.toml", "format = 1\nchanged = 1\n")
    before = commits(clone)
    with pytest.raises(ConfigurationError, match="changed since the page was shown"):
        commit.run_commit(clone, j, digest)
    assert (
        commits(clone) == before and git(clone, "diff", "--cached", "--name-only") == ""
    )


@pytest.mark.parametrize("bad", ["", "../x", "/etc/passwd", "a/../../x", "regen"])
def test_a_job_can_only_name_files_below_the_project(clone, bad):
    (clone / "regen").mkdir(exist_ok=True)
    with pytest.raises(
        ConfigurationError, match="not a path below the project|not a file"
    ):
        commit.plan_commit(clone, job(bad))


def test_a_symbolic_link_is_not_committed(clone):
    (clone / "link.toml").symlink_to(clone / "regen" / "architecture.toml")
    with pytest.raises(ConfigurationError, match="not a file"):
        commit.plan_commit(clone, job("link.toml"))


def test_two_files_of_an_evidence_chain_are_not_committed_together(clone):
    assert commit.chain_conflict(["d/seal.toml", "d/rating-blind.toml"])
    assert commit.chain_conflict(["d/answers-own.toml", "d/answers-final.toml"])
    assert (
        commit.chain_conflict(["d/seal.toml", "d/gate.toml", "d/BRIEF-first.md"])
        is None
    )
    assert commit.chain_conflict(["d/rating-blind.toml"]) is None
    write(clone, "d/seal.toml")
    write(clone, "d/rating-blind.toml")
    with pytest.raises(ConfigurationError, match="at most one"):
        commit.plan_commit(clone, job("d/seal.toml", "d/rating-blind.toml"))


def hook(root: Path, name: str, body: str) -> None:
    path = root / ".git" / "hooks" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


def test_a_hook_that_rejects_stops_the_commit_and_shows_its_words(clone):
    hook(clone, "pre-commit", "echo 'no commits today' >&2\nexit 1\n")
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    before = commits(clone)
    with pytest.raises(ConfigurationError, match="git commit failed.*no commits today"):
        commit.run_commit(clone, j, commit.plan_commit(clone, j).digest)
    assert commits(clone) == before
    assert (
        git(clone, "diff", "--cached", "--name-only") == "regen/ui.toml"
    )  # stays staged


def test_a_hook_that_changes_the_file_is_reported_and_nothing_is_undone(clone):
    hook(clone, "pre-commit", "echo 'added by the hook' >> regen/ui.toml\n")
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    with pytest.raises(
        ConfigurationError, match="not as shown.*differs from the commit"
    ):
        commit.run_commit(clone, j, commit.plan_commit(clone, j).digest)
    assert (
        len(commits(clone)) == 2
    )  # the commit was made and stays; nothing was amended


def test_a_hook_that_changes_the_message_is_reported(clone):
    hook(clone, "commit-msg", 'echo "extra" >> "$1"\n')
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    with pytest.raises(ConfigurationError, match="the message was changed"):
        commit.run_commit(clone, j, commit.plan_commit(clone, j).digest)


def test_a_slow_commit_is_stopped(clone, monkeypatch):
    monkeypatch.setattr(commit, "COMMIT_TIMEOUT", 1)
    hook(clone, "pre-commit", "sleep 20\n")
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    with pytest.raises(ConfigurationError, match="stopped after 1 seconds"):
        commit.run_commit(clone, j, commit.plan_commit(clone, j).digest)


def test_git_gets_no_terminal_no_date_and_batch_ssh(clone, monkeypatch):
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2001-01-01T00:00:00")
    monkeypatch.setenv("GIT_AUTHOR_DATE", "2001-01-01T00:00:00")
    env = commit._env(clone)
    assert (
        env["GIT_TERMINAL_PROMPT"] == "0" and "BatchMode=yes" in env["GIT_SSH_COMMAND"]
    )
    assert "GIT_COMMITTER_DATE" not in env and "GIT_AUTHOR_DATE" not in env
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    commit.run_commit(clone, j, commit.plan_commit(clone, j).digest)
    assert int(git(clone, "log", "-1", "--format=%ct")) > 1_700_000_000  # not 2001


def test_a_detached_head_a_merge_and_a_missing_identity_refuse(clone):
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    (clone / ".git" / "MERGE_HEAD").write_text(git(clone, "rev-parse", "HEAD") + "\n")
    with pytest.raises(ConfigurationError, match="merge, rebase or cherry-pick"):
        commit.plan_commit(clone, j)
    (clone / ".git" / "MERGE_HEAD").unlink()
    git(clone, "config", "--unset", "user.name")
    with pytest.raises(ConfigurationError, match="no identity"):
        commit.plan_commit(clone, j)
    git(clone, "config", "user.name", "Rater")
    git(clone, "checkout", "-q", "--detach")
    with pytest.raises(ConfigurationError, match="detached"):
        commit.plan_commit(clone, j)


def test_a_job_of_a_kind_without_a_message_has_no_commit(clone):
    with pytest.raises(ConfigurationError, match="nothing to commit"):
        commit.plan_commit(clone, job("regen/ui.toml", kind="check"))
    assert commit.message_for(job("a.toml", kind="settings")) is None
    assert (
        commit.message_for(
            Job(
                "20260101T000000Z-000001",
                "project",
                "t",
                {},
                "x",
                "",
                "running",
                ("a",),
            )
        )
        is None
    )


def test_the_messages_are_one_line_and_fixed(clone):
    odd = job("a.toml", kind="new-unit", module="a.b\nSigned-off-by: x")
    assert (
        commit.message_for(odd)
        == "feat(regen): add the unit record of a.b Signed-off-by: x"
    )
    assert "\n" not in commit.message_for(odd)
    named = job("regen/ui.toml", kind="project", protocol="p", study="study")
    assert commit.message_for(named) == (
        "chore(regen): set the protocol and the study directory of the interface"
    )
    dated = job("regen/runs/gate/2026-01-01-calc/gate.toml", kind="gate-start")
    assert commit.message_for(dated) == "gate(2026-01-01-calc): start"
    # the gate and the coding of a study are named by the study directory
    study = job("regen/runs/study/gate/gate.toml", kind="gate-start")
    assert commit.message_for(study) == "gate(study): start"
    study = job("regen/runs/study/coding/coding.toml", kind="coding-start")
    assert commit.message_for(study) == "coding(study): start"
    again = job("regen/runs/study/rescore/a/run.toml", kind="rescore")
    assert commit.message_for(again) == (
        "chore(regen): record the rescored runs of the study"
    )


# -- push


def test_the_push_lists_what_the_upstream_lacks_and_sends_it_unforced(clone):
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    commit.run_commit(clone, j, commit.plan_commit(clone, j).digest)
    write(clone, "regen/b.toml")
    git(clone, "add", "regen/b.toml")
    git(clone, "commit", "-q", "-m", "an older local commit that the push sends too")
    plan = commit.plan_push(clone)
    assert (
        plan.count == 2 and plan.upstream == "origin/main" and plan.remote == "origin"
    )
    assert plan.commits[0].endswith("an older local commit that the push sends too")
    done = commit.run_push(clone, plan.head)
    assert "pushed 2 commits" in done.summary
    assert git(clone, "ls-remote", "origin", "refs/heads/main").split()[0] == plan.head
    assert commit.plan_push(clone).count == 0
    with pytest.raises(ConfigurationError, match="nothing to push"):
        commit.run_push(clone, plan.head)


def test_a_push_needs_the_head_that_the_page_showed(clone):
    write(clone, "regen/ui.toml")
    git(clone, "add", ".")
    git(clone, "commit", "-q", "-m", "one")
    stale = commit.plan_push(clone).head
    git(clone, "commit", "-q", "--allow-empty", "-m", "two")
    with pytest.raises(ConfigurationError, match="head moved"):
        commit.run_push(clone, stale)


def test_a_branch_without_an_upstream_gets_the_reason_and_no_push(clone):
    git(clone, "checkout", "-q", "-b", "lonely")
    with pytest.raises(ConfigurationError, match="no upstream.*git push -u"):
        commit.plan_push(clone)
    write(clone, "regen/ui.toml")  # a commit is still possible
    j = job("regen/ui.toml")
    plan = commit.plan_commit(clone, j)
    assert plan.upstream is None
    commit.run_commit(clone, j, plan.digest)


def test_a_branch_without_an_upstream_is_made_at_the_head_and_nothing_is_pushed(clone):
    write(clone, "regen/ui.toml")
    git(clone, "add", ".")
    git(clone, "commit", "-q", "-m", "a commit that the upstream lacks")
    remote = git(clone, "ls-remote", "origin", "refs/heads/main")
    plan = commit.plan_branch(clone)
    assert (plan.branch, plan.upstream, plan.name) == (
        "main",
        "origin/main",
        "main-unpushed",
    )
    done = commit.run_branch(clone, plan.head, plan.name)
    assert "main-unpushed" in done.summary and "no upstream" in done.summary
    assert git(clone, "symbolic-ref", "--short", "HEAD").strip() == "main-unpushed"
    assert (
        git(clone, "rev-parse", "HEAD") == plan.head == git(clone, "rev-parse", "main")
    )
    assert (
        git(clone, "ls-remote", "origin", "refs/heads/main") == remote
    )  # nothing sent
    assert git(clone, "rev-parse", "--abbrev-ref", "main@{u}").strip() == "origin/main"
    with pytest.raises(
        ConfigurationError, match="no upstream, so no push is asked for"
    ):
        commit.plan_branch(clone)  # the new branch tracks nothing
    git(clone, "switch", "-q", "main")
    assert (
        commit.plan_branch(clone).name == "main-unpushed-2"
    )  # a taken name is not reused


def test_a_new_branch_needs_the_head_and_the_name_that_the_page_showed(clone):
    plan = commit.plan_branch(clone)
    with pytest.raises(ConfigurationError, match="changed since the page was shown"):
        commit.run_branch(clone, plan.head, "another-name")
    git(clone, "commit", "-q", "--allow-empty", "-m", "two")
    with pytest.raises(ConfigurationError, match="changed since the page was shown"):
        commit.run_branch(clone, plan.head, plan.name)
    assert git(clone, "symbolic-ref", "--short", "HEAD").strip() == "main"


def test_an_upstream_that_is_ahead_refuses_the_push_and_nothing_is_forced(
    clone, tmp_path
):
    other = tmp_path / "other"
    subprocess.run(
        ["git", "clone", "-q", str(tmp_path / "upstream.git"), str(other)], check=True
    )
    git(other, "commit", "-q", "--allow-empty", "-m", "somebody else was first")
    git(other, "push", "-q", "origin", "HEAD:main")
    theirs = git(other, "rev-parse", "HEAD")
    write(clone, "regen/ui.toml")
    git(clone, "add", ".")
    git(clone, "commit", "-q", "-m", "mine")
    before = git(clone, "rev-parse", "HEAD")
    with pytest.raises(
        ConfigurationError,
        match="(?s)refused or failed.*does not pull, rebase, merge or force",
    ):
        commit.run_push(clone, commit.plan_push(clone).head)
    assert (
        git(clone, "ls-remote", "origin", "refs/heads/main").split()[0] == theirs
    )  # untouched
    assert git(clone, "rev-parse", "HEAD") == before  # no rebase, no merge
    assert git(clone, "status", "--porcelain") == ""


def test_the_push_never_names_a_force(clone):
    source = Path(commit.__file__).read_text()
    assert "--force" not in source and "+HEAD" not in source and '"-f"' not in source


# -- the buttons over the socket


def job_id(reply) -> str:
    assert reply.status == 303, reply.body
    return reply.headers["location"].rsplit("/", 1)[1]


def test_the_commit_and_push_buttons_on_the_job_pages(clone):
    studyplan.write_ui(clone, studyplan.UiConfig())
    with running(clone) as srv:
        browser = Client(srv)
        browser.login()
        page = browser.get(browser.post("/project", PROJECT).headers["location"]).body
        assert "<h2>Commit</h2>" in page and "regen/ui.toml" in page
        assert (
            "chore(regen): set the protocol and the study directory of the interface"
            in page
        )
        assert (
            "main -&gt; origin/main" in page
            and "Other staged changes stay staged" in page
        )
        assert "format = 1" not in page  # the hash, never the content
        action = re.search(r'action="(/commit/[^"]+)"', page).group(1)
        digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page).group(1)
        wrong = browser.get(
            browser.post(action, {"digest": "0" * 64}).headers["location"]
        ).body
        assert (
            'class="badge failed"' in wrong
            and "changed since the page was shown" in wrong
        )
        done = browser.get(
            browser.post(action, {"digest": digest}).headers["location"]
        ).body
        assert 'class="badge ok"' in done and "committed" in done
        assert (
            git(clone, "log", "-1", "--format=%s")
            == "chore(regen): set the protocol and the study directory of the interface"
        )
        assert (
            "<h2>Push</h2>" in done
            and "<li>" in done
            and "lacks, not only this one" in done
        )
        head = re.search(r'name="head" value="([0-9a-f]{40})"', done).group(1)
        push_action = re.search(r'action="(/push/[^"]+)"', done).group(1)
        pushed = browser.get(
            browser.post(push_action, {"head": head}).headers["location"]
        ).body
        assert 'class="badge ok"' in pushed and "pushed 1 commits" in pushed
        assert git(clone, "ls-remote", "origin", "refs/heads/main").split()[0] == head
        again = browser.get(f"/jobs/{action.rsplit('/', 1)[1]}").body
        assert "committed as they are" in again


def test_the_button_routes_refuse_what_is_not_a_job_of_theirs(clone):
    with running(clone) as srv:
        browser = Client(srv)
        browser.login()
        check = job_id(browser.post("/step/check", {}))
        assert (
            browser.post(f"/commit/{check}", {"digest": "x"}).status == 404
        )  # a check has no commit
        assert browser.post(f"/push/{check}", {"head": "x"}).status == 404
        assert (
            browser.post("/commit/20260101T000000Z-abcdef", {"digest": "x"}).status
            == 404
        )
        assert browser.post("/commit/../x", {"digest": "x"}).status == 404
        assert (
            browser.post(f"/commit/{check}", {"digest": "x"}, token=False).status == 403
        )


def test_no_upstream_shows_the_reason_on_the_commit_job(clone, tmp_path):
    git(clone, "checkout", "-q", "-b", "lonely")
    # with two remotes the page cannot know where the branch belongs: no button
    git(clone, "remote", "add", "second", str(tmp_path / "upstream.git"))
    with running(clone) as srv:
        browser = Client(srv)
        browser.login()
        page = browser.get(browser.post("/project", PROJECT).headers["location"]).body
        assert "no upstream: nothing is pushed" in page
        action = re.search(r'action="(/commit/[^"]+)"', page).group(1)
        digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page).group(1)
        done = browser.get(
            browser.post(action, {"digest": digest}).headers["location"]
        ).body
        assert (
            "has no upstream, so there is nothing to push to" in done
            and "<form" not in done.split("<h2>Push</h2>")[1].split("</main>")[0]
        )


def test_each_file_is_read_once_and_the_hash_and_the_blob_come_from_the_same_bytes(
    clone, monkeypatch
):
    write(clone, "regen/ui.toml", "format = 1\n")
    write(clone, "regen/b.toml", "b = 1\n")
    j = job("regen/ui.toml", "regen/b.toml")
    reads: list[str] = []
    real = commit._safe

    def counted(root, rel):
        reads.append(rel)
        return real(root, rel)

    monkeypatch.setattr(commit, "_safe", counted)
    plan = commit.plan_commit(clone, j)
    assert sorted(reads) == ["regen/b.toml", "regen/ui.toml"]
    for rel, sha in plan.files:
        data = (clone / rel).read_bytes()
        assert sha == hashlib.sha256(data).hexdigest()
        assert dict(plan.blobs)[rel] == commit.blob_id(data)
    reads.clear()
    commit.run_commit(clone, j, plan.digest)
    assert sorted(reads) == [
        "regen/b.toml",
        "regen/ui.toml",
    ]  # once more by the press, not twice


def test_a_file_that_changes_between_the_hash_and_the_add_is_not_committed(
    clone, monkeypatch
):
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    plan = commit.plan_commit(clone, j)
    real = commit._git

    def changing(root, *args, **kw):
        if (
            args[0] == "add"
        ):  # the file changes after it was hashed and before git reads it
            write(clone, "regen/ui.toml", "format = 1\nsneaked = 1\n")
        return real(root, *args, **kw)

    monkeypatch.setattr(commit, "_git", changing)
    before = commits(clone)
    with pytest.raises(ConfigurationError, match="changed while it was staged"):
        commit.run_commit(clone, j, plan.digest)
    assert commits(clone) == before


def test_the_digest_names_the_branch_and_the_message(clone):
    write(clone, "regen/ui.toml", "format = 1\n")
    j = job("regen/ui.toml")
    here = commit.plan_commit(clone, j)
    git(clone, "checkout", "-q", "-b", "other")
    there = commit.plan_commit(clone, j)
    assert here.files == there.files and here.digest != there.digest
    with pytest.raises(ConfigurationError, match="changed since the page was shown"):
        commit.run_commit(
            clone, j, here.digest
        )  # the page was shown for another branch
    other = job("regen/ui.toml", kind="new-unit", module="a.b")
    assert commit.plan_commit(clone, other).digest != there.digest


def test_the_push_carries_the_head_that_was_shown_not_the_word_head(clone, monkeypatch):
    write(clone, "regen/ui.toml")
    git(clone, "add", ".")
    git(clone, "commit", "-q", "-m", "one")
    shown = commit.plan_push(clone).head
    seen: list[tuple[str, ...]] = []
    real = commit._git

    def spy(root, *args, **kw):
        seen.append(args)
        return real(root, *args, **kw)

    monkeypatch.setattr(commit, "_git", spy)
    commit.run_push(clone, shown)
    (push,) = [a for a in seen if a[0] == "push"]
    assert push == ("push", "--", "origin", f"{shown}:refs/heads/main")
    assert "HEAD" not in " ".join(push)


def test_a_failed_count_of_the_commits_is_an_error_not_zero(clone, monkeypatch):
    write(clone, "regen/ui.toml")
    git(clone, "add", ".")
    git(clone, "commit", "-q", "-m", "one")
    real = commit._text

    def failing(root, *args):
        return (
            None if args[0] == "rev-list" and "--count" in args else real(root, *args)
        )

    monkeypatch.setattr(commit, "_text", failing)
    with pytest.raises(ConfigurationError, match="could not count the commits"):
        commit.plan_push(clone)
    with pytest.raises(ConfigurationError, match="could not count"):
        commit.run_push(clone, "0" * 40)


def test_a_configured_ssh_command_is_kept_and_only_batch_mode_is_added(
    clone, monkeypatch
):
    monkeypatch.delenv("GIT_SSH_COMMAND", raising=False)
    monkeypatch.delenv("GIT_SSH", raising=False)
    assert commit._env(clone)["GIT_SSH_COMMAND"] == "ssh -o BatchMode=yes"
    git(clone, "config", "core.sshCommand", "ssh -i /keys/deploy -F /etc/ssh/special")
    assert (
        commit._env(clone)["GIT_SSH_COMMAND"]
        == "ssh -i /keys/deploy -F /etc/ssh/special -o BatchMode=yes"
    )
    monkeypatch.setenv(
        "GIT_SSH_COMMAND", "my-ssh --flag"
    )  # the environment wins, as it does in git
    assert commit._env(clone)["GIT_SSH_COMMAND"] == "my-ssh --flag -o BatchMode=yes"
    monkeypatch.delenv("GIT_SSH_COMMAND")
    git(clone, "config", "--unset", "core.sshCommand")
    monkeypatch.setenv("GIT_SSH", "/opt/my ssh/bin")
    assert commit._env(clone)["GIT_SSH_COMMAND"] == "'/opt/my ssh/bin' -o BatchMode=yes"


# -- the cases that the ADR lists as not verified yet: a deletion, an unchanged path, sealed/


def test_a_staged_deletion_is_committed_as_a_removal_and_verified(clone):
    write(clone, "regen/old.toml", "x = 1\n")
    git(clone, "add", ".")
    git(clone, "commit", "-q", "-m", "tracked")
    (clone / "regen" / "old.toml").unlink()
    plan = commit.plan_files(clone, ["regen/old.toml"], "chore: remove the file")
    assert plan.files == (("regen/old.toml", "deleted"),) and plan.blobs == (
        ("regen/old.toml", ""),
    )
    done = commit.run_plan(clone, plan, plan.digest)
    assert done.files == ("regen/old.toml",)
    assert (
        git(clone, "show", "--name-status", "--format=", "HEAD") == "D\tregen/old.toml"
    )
    assert git(clone, "status", "--porcelain") == ""


def test_a_path_that_is_neither_on_disk_nor_in_head_is_refused(clone):
    with pytest.raises(ConfigurationError, match="is not a file"):
        commit.plan_files(clone, ["regen/never.toml"], "m")
    (clone / "somedir").mkdir()
    with pytest.raises(ConfigurationError, match="is not a file"):
        commit.plan_files(clone, ["somedir"], "m")  # a directory is never a commit path


def test_an_unchanged_path_alone_is_refused_by_git_and_nothing_is_made(clone):
    before = commits(clone)
    plan = commit.plan_files(clone, ["regen/architecture.toml"], "m")
    with pytest.raises(ConfigurationError, match="git commit failed"):
        commit.run_plan(clone, plan, plan.digest)
    assert commits(clone) == before


def test_an_unchanged_path_among_changed_ones_stays_out_of_the_commit_if_the_caller_filters_it(
    clone,
):
    write(clone, "regen/new.toml", "n = 1\n")
    plan = commit.plan_files(clone, ["regen/new.toml"], "m")
    commit.run_plan(clone, plan, plan.digest)
    assert git(clone, "show", "--name-only", "--format=", "HEAD") == "regen/new.toml"


def test_files_below_sealed_are_committed_once_the_ignore_file_is_gone_and_never_named(
    clone,
):
    write(clone, ".gitignore", "sealed/\n")
    git(clone, "add", ".gitignore")
    git(clone, "commit", "-q", "-m", "ignore sealed")
    write(clone, "regen/sealed/first.toml", "SEALEDMARK = 1\n")
    write(clone, "regen/sealed/key.toml", "SEALEDMARK = 2\n")
    files = ["regen/sealed/first.toml", "regen/sealed/key.toml", ".gitignore"]
    (clone / ".gitignore").unlink()  # the last stage of a gate removes it
    plan = commit.plan_files(clone, files, "gate(x): complete")
    done = commit.run_plan(clone, plan, plan.digest)
    assert sorted(
        git(clone, "show", "--name-only", "--format=", "HEAD").splitlines()
    ) == sorted(files)
    assert done.files == (".gitignore",)  # the sealed files are committed, not listed
    assert "SEALEDMARK" not in repr(done)
    assert "first" not in done.message and "key" not in done.message  # no file is named
    assert (
        "took in 2 files below sealed/" in done.message
    )  # the count and the directory only


def test_a_sealed_file_that_is_still_ignored_cannot_be_staged_and_no_name_is_shown(
    clone,
):
    write(clone, ".gitignore", "sealed/\n")
    git(clone, "add", ".gitignore")
    git(clone, "commit", "-q", "-m", "ignore sealed")
    write(clone, "regen/sealed/first.toml", "SEALEDMARK = 1\n")
    plan = commit.plan_files(clone, ["regen/sealed/first.toml"], "m")
    with pytest.raises(ConfigurationError, match="git add failed"):
        commit.run_plan(clone, plan, plan.digest)


def test_a_sealed_file_that_changes_while_staged_is_not_named_in_the_message(
    clone, monkeypatch
):
    write(clone, "regen/sealed/first.toml", "SEALEDMARK = 1\n")
    plan = commit.plan_files(clone, ["regen/sealed/first.toml"], "m")
    real = commit._git

    def changing(root, *args, **kw):
        if args[0] == "add":
            write(clone, "regen/sealed/first.toml", "SEALEDMARK = 2\n")
        return real(root, *args, **kw)

    monkeypatch.setattr(commit, "_git", changing)
    with pytest.raises(ConfigurationError) as refused:
        commit.run_plan(clone, plan, plan.digest)
    assert "(a sealed file)" in str(refused.value) and "first.toml" not in str(
        refused.value
    )


# -- the first push of a branch to a new name (owner decision of 2026-12-11: a button)


def test_the_first_push_publishes_a_new_branch_under_a_free_name_and_sets_the_upstream(
    clone, tmp_path
):
    """A branch without an upstream was published with git push -u in a terminal."""
    git(clone, "checkout", "-q", "-b", "archive/study-v9")
    write(clone, "regen/ui.toml")
    j = job("regen/ui.toml")
    commit.run_commit(clone, j, commit.plan_commit(clone, j).digest)
    plan = commit.plan_first_push(clone)
    assert (plan.branch, plan.remote) == ("archive/study-v9", "origin")
    assert plan.url == str(tmp_path / "upstream.git")
    with pytest.raises(ConfigurationError, match="head moved"):
        commit.run_first_push(clone, "0" * 40, plan.url)
    with pytest.raises(ConfigurationError, match="address of the remote changed"):
        commit.run_first_push(clone, plan.head, "elsewhere")
    done = commit.run_first_push(clone, plan.head, plan.url)
    assert done.exit_class == "ok" and "archive/study-v9" in done.summary
    assert git(clone, "rev-parse", "origin/archive/study-v9") == plan.head
    assert git(clone, "rev-parse", "--abbrev-ref", "@{u}") == "origin/archive/study-v9"
    # the branch has its upstream now: the first push is over
    with pytest.raises(ConfigurationError, match="has the upstream"):
        commit.plan_first_push(clone)


def test_the_first_push_refuses_a_name_that_the_remote_holds_and_never_forces(
    clone, tmp_path, monkeypatch
):
    git(clone, "checkout", "-q", "-b", "taken")
    git(clone, "push", "-q", "origin", "taken")  # no upstream is set by this
    write(clone, "regen/ui.toml")
    j = job("regen/ui.toml")
    commit.run_commit(clone, j, commit.plan_commit(clone, j).digest)
    plan = commit.plan_first_push(clone)
    before = git(clone, "ls-remote", "origin", "refs/heads/taken")
    with pytest.raises(ConfigurationError, match="already holds a branch taken"):
        commit.run_first_push(clone, plan.head, plan.url)
    assert git(clone, "ls-remote", "origin", "refs/heads/taken") == before
    # two remotes: the page cannot know which one is meant
    git(clone, "remote", "add", "second", str(tmp_path / "upstream.git"))
    with pytest.raises(ConfigurationError, match="2 remotes"):
        commit.plan_first_push(clone)
    git(clone, "remote", "remove", "second")
    seen = []
    real = commit._git
    monkeypatch.setattr(
        commit, "_git", lambda root, *a, **k: seen.append(a) or real(root, *a, **k)
    )
    git(clone, "checkout", "-q", "-b", "fresh")
    plan = commit.plan_first_push(clone)
    commit.run_first_push(clone, plan.head, plan.url)
    pushes = [a for a in seen if a[0] == "push"]
    assert pushes == [("push", "-u", "--", "origin", "fresh")]
    assert not any("force" in word or word.startswith("+") for a in seen for word in a)


def test_the_job_page_of_a_commit_offers_the_first_push_with_the_address(
    clone, tmp_path
):
    git(clone, "checkout", "-q", "-b", "lonely")
    with running(clone) as server:
        web = Client(server)
        web.login()
        page = web.get(web.post("/project", PROJECT).headers["location"]).body
        action = re.search(r'action="(/commit/[^"]+)"', page).group(1)
        digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page).group(1)
        made = web.post(action, {"digest": digest})
        page = web.get(made.headers["location"]).body
        assert ">Publish the branch lonely as a new branch</button>" in page
        assert str(tmp_path / "upstream.git") in page
        assert "asks the remote whether the name is free" in page
        fields = dict(
            re.findall(
                r'<input type="hidden" name="(first|head|url)" value="([^"]*)"', page
            )
        )
        assert fields["first"] == "on"
        sent = web.post(f"/push/{made.headers['location'].rsplit('/', 1)[1]}", fields)
        assert sent.status == 303
    assert git(clone, "rev-parse", "--abbrev-ref", "@{u}") == "origin/lonely"


def test_the_repository_names_branch_upstream_and_person_and_never_raises(clone):
    found = commit.repository(clone)
    assert (found.branch, found.upstream, found.person) == (
        "main",
        "origin/main",
        "Rater",
    )
    assert found.problem == ""
    git(clone, "config", "--unset", "user.name")
    git(clone, "checkout", "-q", "--detach")
    odd = commit.repository(clone)
    assert odd.branch == "" and odd.upstream is None
    assert "detached" in odd.problem


def test_git_runs_with_english_messages_whatever_the_locale_of_the_machine(
    clone, monkeypatch
):
    for name in ("LANG", "LC_ALL", "LC_MESSAGES", "LANGUAGE"):
        monkeypatch.setenv(name, "de_DE.UTF-8")
    monkeypatch.setenv("LANGUAGE", "de")
    seen = []
    real = subprocess.run

    def spy(command, **kwargs):
        seen.append((command, kwargs["env"]))
        return real(command, **kwargs)

    monkeypatch.setattr(commit.subprocess, "run", spy)
    done = commit.run_git(clone, "status", "--porcelain")
    assert done.returncode == 0
    assert seen, "git was not run"
    for command, env in seen:
        assert command[0] == "git"
        assert env["LC_ALL"] == "C" and env["LANGUAGE"] == "C", command
    assert "PATH" in seen[-1][1]  # the rest of the environment stays


def test_a_file_name_with_non_ascii_letters_survives_the_message_locale(clone):
    write(clone, "regen/runs/grün ä.txt", "x\n")
    done = commit.run_git(
        clone, "status", "--porcelain=v1", "-z", "--untracked-files=all"
    )
    assert "regen/runs/grün ä.txt" in done.stdout.split("\0")[0]
