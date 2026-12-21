# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The commit and the push of the files that a job wrote (ADR 0002, section 6).

A commit happens only when the person presses the button of a job page, for the files that
the job recorded, with the message that the page showed. The request carries only the digest
of the file hashes that the page showed. ``git --literal-pathspecs add -- PATH`` and ``git
commit --only -m MESSAGE -- PATH``: never all changes, never a forced add, never an amended
commit, never skipped hooks; other staged changes stay staged. The commit is verified
afterwards (one new commit, exactly the paths, the hashed content, the message, the files
unchanged on disk), because hooks can change all of them. One commit holds at most one file
of an evidence chain. A detached head, a merge or rebase in progress and a missing identity
refuse. Git is never asked on a terminal, date variables are removed, commit stops after 60
seconds and push after 120. Push sends the branch to its own upstream, never forced, with
every commit that the upstream lacks, which the page lists first; after a refusal nothing is
pulled, rebased or merged. The page shows the hash of a file, never its content.

The same module holds what a page shows of a commit and of a push, and the jobs that run
them, for every page that offers them. A job page offers the commit of the files of a job,
and the page of a review directory offers the commit of the fixed files of its next step.
Both show the same plan (the files with their hashes, the branch, the message, a note) with
one button, and both run the same two jobs: a commit, then a push that lists every commit
the upstream lacks and is never forced. The difference is what the form posts to and where
the plan comes from.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import shlex
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from babregen._tools import ConfigurationError, require_executable

from babregen_slm.ui import html
from babregen_slm.ui.jobs import Job, Outcome
from babregen_slm.ui.project import below_project
from babregen_slm.ui.web import Request, Response, start

__all__ = [
    "CHAINS",
    "COMMIT_TIMEOUT",
    "PUSH_TIMEOUT",
    "BranchPlan",
    "Plan",
    "PushPlan",
    "Repository",
    "branch_block",
    "branch_job",
    "chain_conflict",
    "commit_block",
    "commit_job",
    "explain_refusal",
    "git_text",
    "message_for",
    "plan_branch",
    "plan_commit",
    "plan_files",
    "plan_push",
    "publish_option",
    "push_block",
    "push_job",
    "repository",
    "run_branch",
    "run_commit",
    "run_files",
    "run_git",
    "run_plan",
    "run_push",
]

COMMIT_TIMEOUT = 60
"""Seconds that ``git add`` and ``git commit`` may take, hooks included."""

PUSH_TIMEOUT = 120
"""Seconds that ``git push`` may take."""

CHAINS = (("seal.toml", "rating-*.toml"), ("answers-own.toml", "answers-final.toml"))
"""Groups of evidence files of which one commit may hold only one: the checks reject two
of them in one commit."""

_UNSET = ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE")
_ENGLISH = {"LC_ALL": "C", "LANGUAGE": "C"}
"""The message locale of every git call of the interface: what git says reaches a page, and
a page is English. ``LANGUAGE`` is read first by GNU gettext. Paths are not touched: the
interface reads them as bytes of UTF-8 from ``-z`` output, which no locale changes."""
_MOVING = (
    "MERGE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "rebase-merge",
    "rebase-apply",
)


@dataclass(frozen=True)
class Plan:
    """What a commit button would do.

    Attributes:
        files (tuple[tuple[str, str], ...]): Each file, as a POSIX path below the project
            root, with the SHA-256 of its bytes now.
        message (str): The commit message, one line.
        branch (str): The current branch.
        upstream (str | None): The upstream of the branch, or ``None``.
        digest (str): One hash over the paths and hashes, the branch and the message; the
            request carries it back.
        blobs (tuple[tuple[str, str], ...]): The id that git gives each file, made from the
            same bytes as its hash.
    """

    files: tuple[tuple[str, str], ...]
    message: str
    branch: str
    upstream: str | None
    digest: str
    blobs: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class PushPlan:
    """What a push button would send.

    Attributes:
        branch (str): The current branch.
        upstream (str): The upstream, such as ``origin/main``.
        remote (str): The remote of the upstream.
        ref (str): The branch ref on the remote, such as ``refs/heads/main``.
        head (str): The full commit that the push sends.
        commits (tuple[str, ...]): One line per commit that the upstream lacks, newest
            first; at most 50.
        count (int): How many commits the upstream lacks.
    """

    branch: str
    upstream: str
    remote: str
    ref: str
    head: str
    commits: tuple[str, ...]
    count: int


@dataclass(frozen=True)
class BranchPlan:
    """What the button for a branch without an upstream would do.

    Attributes:
        branch (str): The current branch, which stays as it is.
        upstream (str): Its upstream, such as ``origin/main``.
        name (str): The new branch, which does not exist yet.
        head (str): The full commit at which the new branch starts.
    """

    branch: str
    upstream: str
    name: str
    head: str


_BATCH = " -o BatchMode=yes"


def _ssh_command(root: Path, env: dict[str, str]) -> str:
    """The ssh command of the push with ``BatchMode`` added, so that it never asks.

    The command that the person has configured stays: ``GIT_SSH_COMMAND`` of the
    environment, else ``core.sshCommand`` of the repository, else the program of ``GIT_SSH``,
    else plain ``ssh``; only ``-o BatchMode=yes`` is appended.
    """
    if env.get("GIT_SSH_COMMAND"):
        return env["GIT_SSH_COMMAND"] + _BATCH
    done = subprocess.run(
        ["git", "config", "--get", "core.sshCommand"], cwd=root, env=env,
        capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False,
    )  # fmt: skip
    configured = done.stdout.strip() if done.returncode == 0 else ""
    if configured:
        return configured + _BATCH
    if env.get("GIT_SSH"):
        return shlex.quote(env["GIT_SSH"]) + _BATCH
    return "ssh" + _BATCH


def _env(root: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _UNSET}
    env.update(_ENGLISH)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_SSH_COMMAND"] = _ssh_command(root, env)
    env["GCM_INTERACTIVE"] = "never"
    return env


def _git(root: Path, *args: str, timeout: int | None = None, literal: bool = False):
    require_executable("git", "the interface commits with git")
    timeout = timeout or COMMIT_TIMEOUT
    command = ["git", *(["--literal-pathspecs"] if literal else []), *args]
    try:
        return subprocess.run(
            command, cwd=root, env=_env(root), stdin=subprocess.DEVNULL, capture_output=True,
            text=True, encoding="utf-8", errors="replace", timeout=timeout, check=False,
        )  # fmt: skip
    except subprocess.TimeoutExpired as exc:
        raise ConfigurationError(
            f"git {args[0]} stopped after {timeout} seconds; nothing was retried"
        ) from exc


def _text(root: Path, *args: str) -> str | None:
    done = _git(root, *args)
    return done.stdout.strip() if done.returncode == 0 else None


def run_git(
    root: Path, *args: str, timeout: int | None = None
) -> subprocess.CompletedProcess[str]:
    """Run ``git`` with the argument list `args` in `root`, as every call of this module
    does: no shell, no terminal, no date variables, English messages, batch mode for ssh, and a time limit
    (`COMMIT_TIMEOUT` unless `timeout` is given).

    Raises:
        ConfigurationError: If git is missing or stops after the time limit.
    """
    return _git(root, *args, timeout=timeout)


def git_text(root: Path, *args: str) -> str | None:
    """The output of ``git`` with `args`, stripped; ``None`` if git ends with an error."""
    return _text(root, *args)


def _shown(done) -> str:
    return (done.stdout + done.stderr).strip()[-4000:]


_NAME_CONFLICT = re.compile(
    r"'refs/(?:heads|remotes/[^/']+)/([^']+)': "
    r"'refs/(?:heads|remotes/[^/']+)/([^']+)' exists"
)
"""Both forms of git's refusal of a name below a name: the remote's ("cannot lock ref")
and the clone's ("update_ref failed for ref")."""

_NO_RIGHT = re.compile(
    r"permission (?:to \S+ )?denied|not allowed to push|protected branch|\b403\b",
    re.IGNORECASE,
)
"""The common refusals of a push by an account that may not push there."""


def explain_refusal(stderr: str, remote: str, branch: str) -> str:
    """One plain sentence for a refusal of a push that git states in its own words, or
    ``""`` if the text is none that is known.

    Args:
        stderr: What git printed.
        remote: The name of the remote that the push went to.
        branch: The branch that was pushed.
    """
    for name, other in _NAME_CONFLICT.findall(stderr):
        if name == branch and other.startswith(f"{branch}/"):
            return (
                f"The remote {remote} already has a branch whose name begins with "
                f'"{branch}/" ({other}), so git cannot create "{branch}" there. Rename '
                "your branch (git branch -m <new>), or remove or rename the other "
                "branch on the remote. The commit is kept."
            )
    if _NO_RIGHT.search(stderr):
        return (
            f"This account may not push to {remote}. The tutorial publishes to a "
            "repository of your own (a remote named publish)."
        )
    return ""


def _refused(
    done, remote: str, branch: str, what: str = "git push"
) -> ConfigurationError:
    """The error of a push that git ended with a failure: git's words, the sentence of
    `explain_refusal` if there is one, and what the interface does not do."""
    said = explain_refusal(done.stdout + done.stderr, remote, branch)
    return ConfigurationError(
        f"{what} was refused or failed: {_shown(done)}. "
        + (said + " " if said else "")
        + "The interface does not pull, rebase, merge or force; resolve it in a terminal."
    )


def blob_id(data: bytes) -> str:
    """The id git gives a file with these bytes."""
    return hashlib.sha1(
        b"blob %d\0" % len(data) + data, usedforsecurity=False
    ).hexdigest()


def _one_line(text: object) -> str:
    return re.sub(r"\s+", " ", str(text)).strip()[:80]


def message_for(job: Job) -> str | None:
    """The fixed message of the commit for a kind of job; ``None`` if it has none."""
    i = job.inputs
    kinds = {
        "project": lambda: "chore(regen): set the protocol and the study directory of the interface",
        "unit": lambda: f"feat(regen): add the unit record of {_one_line(i['module'])}",
        "add-intent": lambda: f"feat(regen): add an intent item to {_one_line(i['unit'])}",
        "add-consumer": lambda: f"feat(regen): add a consumer to {_one_line(i['unit'])}",
        "add-decision": lambda: f"docs(regen): add the decision {_one_line(i['id'])}",
        "suggest": lambda: f"docs(regen): add suggestions for {_one_line(i['unit'])}",
        "add-evidence": lambda: f"docs(regen): add an observation about {_one_line(i['unit'])}",
        "context": lambda: f"chore(regen): save the regeneration bundle of {_one_line(i['unit'])}",
        "schema": lambda: f"chore(regen): save the schema of {_one_line(i['kind'])}",
        "mutate": lambda: f"chore(regen): record the mutation analysis of {_one_line(i['unit'])}",
        "score": lambda: f"chore(regen): record the score run of {_one_line(i['unit'])}",
        "run": lambda: f"chore(regen): record the local run of {_one_line(i['unit'])}",
        "rescore": lambda: "chore(regen): record the rescored runs of the study",
        "report": lambda: "docs(study): write the report of the study",
        "gate-start": lambda: f"gate({_where(job)}): start",
        "coding-start": lambda: f"coding({_where(job)}): start",
    }
    make = kinds.get(job.kind)
    return make() if make and job.files and job.exit_class in ("ok", "result") else None


def _where(job: Job) -> str:
    """The name of the directory that a start job made, for its commit message; for the
    directory ``gate`` or ``coding`` of a study, the name of the study directory."""
    if not job.files:
        return ""
    made = PurePosixPath(job.files[0]).parent
    named = made.parent if made.name == job.kind.removesuffix("-start") else made
    return _one_line(named.name)


def chain_conflict(paths: Sequence[str]) -> str | None:
    """The reason that two files of one evidence chain may not share a commit, or ``None``."""
    for chain in CHAINS:
        hit = [
            p
            for p in paths
            if any(fnmatch.fnmatch(PurePosixPath(p).name, c) for c in chain)
        ]
        if len(hit) > 1:
            return f"one commit holds at most one of {', '.join(hit)}: commit them one at a time"
    return None


def _safe(root: Path, rel: str) -> bytes:
    path = PurePosixPath(rel)
    if (
        not rel
        or path.is_absolute()
        or ".." in path.parts
        or "\0" in rel
        or "\n" in rel
    ):
        raise ConfigurationError(f"{rel!r} is not a path below the project")
    target = root / rel
    if target.is_symlink() or not target.is_file():
        raise ConfigurationError(f"{rel} is not a file")
    return target.read_bytes()


def _digest(files: tuple[tuple[str, str], ...], branch: str, message: str) -> str:
    """One hash over what a press would do: the files with their hashes, the branch and the
    message. A page shown for another branch or message is another page."""
    lines = [f"{p}\0{h}" for p, h in sorted(files)]
    return hashlib.sha256("\n".join([branch, message, *lines]).encode()).hexdigest()


def _branch(root: Path) -> str:
    branch = _text(root, "symbolic-ref", "-q", "--short", "HEAD")
    if not branch:
        raise ConfigurationError("The head is detached; check out a branch first.")
    gitdir = _text(root, "rev-parse", "--absolute-git-dir") or ""
    for name in _MOVING:
        if (Path(gitdir) / name).exists():
            raise ConfigurationError(
                "A merge, rebase or cherry-pick is in progress; finish it in a terminal first."
            )
    return branch


def _upstream(root: Path) -> str | None:
    return _text(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")


def _identity(root: Path) -> None:
    name = os.environ.get("GIT_AUTHOR_NAME") or _text(
        root, "config", "--get", "user.name"
    )
    email = os.environ.get("GIT_AUTHOR_EMAIL") or _text(
        root, "config", "--get", "user.email"
    )
    if not name or not email:
        raise ConfigurationError(
            "git has no identity: set user.name and user.email (git config) first."
        )


@dataclass(frozen=True)
class Repository:
    """What the setup page shows of the clone: where it stands and who works in it.

    Attributes:
        branch (str): The checked-out branch; ``""`` if there is none.
        problem (str): Why there is no branch (a detached head, a merge or rebase in
            progress, or git that cannot be run); ``""`` with a branch.
        upstream (str | None): The upstream of the branch, if it has one.
        person (str): ``git config user.name``; ``""`` if none is set.
        remotes (tuple[str, ...]): The names of the remotes of the project; empty if it
            has none.
    """

    branch: str
    problem: str
    upstream: str | None
    person: str
    remotes: tuple[str, ...] = ()


def repository(root: Path) -> Repository:
    """The branch, its upstream and the name of the person, as git has them. Nothing is
    written. This function does not raise: a value that git cannot give is left empty and
    the reason is in `Repository.problem`."""
    try:
        branch, problem = _branch(root), ""
    except ConfigurationError as exc:
        branch, problem = "", str(exc)
    try:
        upstream = _upstream(root) if branch else None
        person = _text(root, "config", "--get", "user.name") or ""
        remotes = tuple((_text(root, "remote") or "").split())
    except ConfigurationError as exc:
        return Repository(branch, problem or str(exc), None, "")
    return Repository(branch, problem, upstream, person, remotes)


def _mask(rel: str) -> str:
    """A path for a message; a file below ``sealed/`` is never named."""
    return "(a sealed file)" if "sealed" in PurePosixPath(rel).parts else rel


def _is_deleted(root: Path, rel: str) -> bool:
    """Whether a path that is not on disk is one that ``HEAD`` holds: a deletion to commit."""
    if (root / rel).exists() or (root / rel).is_symlink():
        return False
    held = _git(root, "ls-tree", "--name-only", "HEAD", "--", rel, literal=True)
    return held.returncode == 0 and bool(held.stdout.strip())


def plan_files(root: Path, files: Sequence[str], message: str) -> Plan:
    """What a commit of `files` with `message` would do, with the hashes of the files now.

    A path that is not on disk but in ``HEAD`` is a deletion: it has the hash ``deleted``
    and no blob, and the commit holds its removal.

    Raises:
        ConfigurationError: If there is no file, a file is not a file below the project and
            no tracked one that was removed, two files of an evidence chain are named, the
            head is detached, a merge or rebase is in progress, or git has no identity.
    """
    if not files:
        raise ConfigurationError("there is nothing to commit")
    conflict = chain_conflict(files)
    if conflict:
        raise ConfigurationError(conflict)
    contents: dict[str, bytes | None] = {}
    for rel in files:  # each file is read once
        if not below_project(rel):  # before any git call: the path is not git's to see
            raise ConfigurationError(f"{rel!r} is not a path below the project")
        contents[rel] = None if _is_deleted(root, rel) else _safe(root, rel)
    entries = tuple(
        (rel, "deleted" if data is None else hashlib.sha256(data).hexdigest())
        for rel, data in contents.items()
    )
    blobs = tuple(
        (rel, "" if data is None else blob_id(data)) for rel, data in contents.items()
    )
    branch = _branch(root)
    _identity(root)
    digest = _digest(entries, branch, message)
    return Plan(entries, message, branch, _upstream(root), digest, blobs)


def plan_commit(root: Path, job: Job) -> Plan:
    """What the commit button of `job` would do, with the hashes of the files now.

    Raises:
        ConfigurationError: If the job has no commit message or no file, or `plan_files`
            refuses.
    """
    message = message_for(job)
    if message is None:
        raise ConfigurationError("this job has nothing to commit")
    return plan_files(root, job.files, message)


def run_commit(root: Path, job: Job, offered: str) -> Outcome:
    """Commit the files of `job` and verify the commit; see `run_files`."""
    return run_plan(root, plan_commit(root, job), offered)


def run_files(root: Path, files: Sequence[str], message: str, offered: str) -> Outcome:
    """Commit `files` with `message` and verify the commit; see `run_plan`."""
    return run_plan(root, plan_files(root, files, message), offered)


def run_plan(root: Path, plan: Plan, offered: str) -> Outcome:
    """Commit what `plan` says and verify the commit.

    Args:
        root: The project root.
        plan: The plan made just now from the files as they are.
        offered: The digest that the page showed (`Plan.digest`).

    Returns:
        Outcome: ``ok`` with the files committed and the commit in the message.

    Raises:
        ConfigurationError: With the reason, if a rule refuses, the files are not what the
            page showed, git fails (a hook may refuse) or the verification fails. A commit
            that was made and then fails the verification stays; nothing is undone.
    """
    if plan.digest != offered:
        raise ConfigurationError(
            "A file changed since the page was shown; reload the page."
        )
    paths = [p for p, _ in plan.files]
    expected = dict(plan.blobs)  # from the very bytes that the digest was made from
    before = _text(root, "rev-parse", "-q", "--verify", "HEAD")
    added = _git(root, "add", "--", *paths, literal=True)
    if added.returncode != 0:
        raise ConfigurationError(f"git add failed: {_shown(added)}")
    prefix = _text(root, "rev-parse", "--show-prefix") or ""
    for (
        p
    ) in paths:  # the index holds the bytes that were hashed (a deletion holds none)
        held = _text(root, "rev-parse", f":{prefix}{p}") or ""
        if held != expected[p]:
            raise ConfigurationError(
                f"{_mask(p)} changed while it was staged; nothing was committed"
            )
    done = _git(
        root, "commit", "--only", "-m", plan.message, "--", *paths, literal=True
    )
    if done.returncode != 0:
        raise ConfigurationError(
            "git commit failed after staging the files: " + _shown(done)
        )
    head = _text(root, "rev-parse", "HEAD") or ""
    problems = _verify(root, plan, before, head, expected)
    if problems:
        raise ConfigurationError(
            f"committed {head[:12]}, but the commit is not as shown: {problems}. "
            "Nothing was undone; look at the commit in a terminal."
        )
    shown = tuple(p for p in paths if "sealed" not in PurePosixPath(p).parts)
    held = len(paths) - len(shown)
    kept = (
        f" The commit also took in {html.counted(held, 'file')} below sealed/."
        if held
        else ""
    )
    return Outcome(
        "ok",
        f"committed {head[:12]}",
        message=f"{plan.message} ({head[:12]}) on {plan.branch}.{kept}",
        files=shown,
        next=({"text": "Back to the study", "href": "/study"},),
    )


def _verify(
    root: Path, plan: Plan, before: str | None, head: str, expected: dict[str, str]
) -> str:
    problems = []
    parents = (_text(root, "rev-list", "--parents", "-n", "1", head) or "").split()[1:]
    if parents != ([before] if before else []):
        problems.append("the head did not move by exactly one commit")
    prefix = _text(root, "rev-parse", "--show-prefix") or ""
    done = _git(
        root, "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", "-z", head
    )
    changed = {x for x in done.stdout.split("\0") if x}
    wanted = {prefix + p for p in expected}
    if changed != wanted:
        problems.append(
            f"it holds {sorted(_mask(c) for c in changed)}, not "
            f"{sorted(_mask(w) for w in wanted)}"
        )
    for p, blob in expected.items():
        if (_text(root, "rev-parse", f"{head}:{prefix}{p}") or "") != blob:
            problems.append(f"{_mask(p)} in the commit is not what was hashed")
        elif blob == "":
            if (root / p).exists():
                problems.append(f"{_mask(p)} is back on disk after its removal")
        elif blob_id((root / p).read_bytes()) != blob:
            problems.append(f"{_mask(p)} on disk differs from the commit")
    if (_text(root, "log", "-1", "--format=%B", head) or "").strip() != plan.message:
        problems.append("the message was changed")
    return "; ".join(problems)


def plan_push(root: Path) -> PushPlan:
    """What a push would send.

    Raises:
        ConfigurationError: If the head is detached, a merge or rebase is in progress, or
            the branch has no upstream (the reason says how to set one).
    """
    branch = _branch(root)
    upstream = _upstream(root)
    if upstream is None:
        raise ConfigurationError(
            f"The branch {branch} has no upstream, so there is nothing to push to, and "
            f"no step of this interface needs a push. To publish the branch, set an "
            f"upstream in a terminal (git push -u <remote> {branch}), then reload this page."
        )
    remote = _text(root, "config", "--get", f"branch.{branch}.remote") or ""
    ref = _text(root, "config", "--get", f"branch.{branch}.merge") or ""
    if not remote or remote.startswith("-") or not ref.startswith("refs/heads/"):
        raise ConfigurationError(
            f"The upstream {upstream} of {branch} is not a branch of a remote."
        )
    head = _text(root, "rev-parse", "HEAD") or ""
    log = _text(root, "log", "-n", "50", "--format=%h %s", f"@{{u}}..{head}") or ""
    counted = _text(root, "rev-list", "--count", f"@{{u}}..{head}")
    if counted is None or not (counted.isascii() and counted.isdigit()):
        raise ConfigurationError(
            f"git could not count the commits that {upstream} lacks; nothing is pushed."
        )
    count = int(counted)
    return PushPlan(branch, upstream, remote, ref, head, tuple(log.splitlines()), count)


@dataclass(frozen=True)
class FirstPush:
    """What the first push of a branch without an upstream would do.

    Attributes:
        branch (str): The branch, which becomes a new branch of the remote by this name.
        remote (str): The one remote of the project.
        url (str): The address that the remote pushes to.
        head (str): The commit that is published.
    """

    branch: str
    remote: str
    url: str
    head: str


def plan_first_push(root: Path) -> FirstPush:
    """What the first push of the branch would do: publish it under its own name on the
    one remote of the project and set that as its upstream.

    Raises:
        ConfigurationError: If the head is detached, the branch has an upstream, or the
            project has no remote or more than one, so that the page cannot know where
            the branch belongs.
    """
    branch = _branch(root)
    upstream = _upstream(root)
    if upstream is not None:
        raise ConfigurationError(f"The branch {branch} has the upstream {upstream}.")
    remotes = (_text(root, "remote") or "").split()
    if len(remotes) != 1:
        raise ConfigurationError(
            f"The project has {len(remotes)} remotes, so the page cannot know where "
            f"the branch {branch} belongs. Set the upstream in a terminal "
            f"(git push -u <remote> {branch}), then reload this page."
        )
    remote = remotes[0]
    url = _text(root, "remote", "get-url", "--push", remote) or ""
    head = _text(root, "rev-parse", "HEAD") or ""
    if remote.startswith("-") or branch.startswith("-") or not url or not head:
        raise ConfigurationError(f"The remote {remote} has no address to push to.")
    return FirstPush(branch, remote, url, head)


def run_first_push(root: Path, offered_head: str, offered_url: str) -> Outcome:
    """Publish the branch as a new branch of the remote and set its upstream, never
    forced. The remote is asked first whether it holds a branch of that name.

    Raises:
        ConfigurationError: With the reason, if the head or the address is not the one
            that the page showed, the remote cannot be asked, it already holds a branch
            of that name, git refuses the push, or the upstream does not hold the head
            afterwards. Nothing is pushed then.
    """
    plan = plan_first_push(root)
    if plan.head != offered_head:
        raise ConfigurationError(
            "The head moved since the page was shown; reload the job page."
        )
    if plan.url != offered_url:
        raise ConfigurationError(
            "The address of the remote changed since the page was shown; reload the "
            "job page."
        )
    ref = f"refs/heads/{plan.branch}"
    asked = _git(
        root, "ls-remote", "--heads", "--", plan.remote, ref, timeout=PUSH_TIMEOUT
    )
    if asked.returncode != 0:
        raise ConfigurationError(
            f"git could not ask {plan.url} which branches it holds: {_shown(asked)}. "
            "Nothing was pushed."
        )
    if asked.stdout.strip():
        raise ConfigurationError(
            f"{plan.url} already holds a branch {plan.branch}. A first push publishes "
            "a new name and never writes over one. Nothing was pushed: choose another "
            "name for the branch, or set the upstream in a terminal."
        )
    done = _git(
        root, "push", "-u", "--", plan.remote, plan.branch, timeout=PUSH_TIMEOUT
    )
    if done.returncode != 0:
        raise _refused(done, plan.remote, plan.branch)
    upstream = _upstream(root)
    if (
        upstream != f"{plan.remote}/{plan.branch}"
        or _git(root, "merge-base", "--is-ancestor", plan.head, "@{u}").returncode != 0
    ):
        raise ConfigurationError(
            f"{plan.remote}/{plan.branch} does not hold {plan.head[:12]} after the push"
        )
    return Outcome(
        "ok",
        f"published the branch {plan.branch} at {plan.url}",
        message=f"{plan.remote}/{plan.branch} is the upstream of the branch now and "
        f"holds {plan.head[:12]}.",
    )


def run_push(root: Path, offered_head: str) -> Outcome:
    """Push the branch to its upstream, never forced; verify that the upstream has the head.

    Raises:
        ConfigurationError: With the reason, if the head is not the one that the page
            showed, there is nothing to push, git refuses (for example the upstream is
            ahead; the interface does not pull, rebase or merge) or the upstream does not
            hold the head afterwards.
    """
    plan = plan_push(root)
    if plan.head != offered_head:
        raise ConfigurationError(
            "The head moved since the page was shown; reload the job page."
        )
    if plan.count == 0:
        raise ConfigurationError(
            f"{plan.upstream} already holds every commit; nothing to push."
        )
    done = _git(
        root, "push", "--", plan.remote, f"{plan.head}:{plan.ref}", timeout=PUSH_TIMEOUT
    )
    if done.returncode != 0:
        raise _refused(done, plan.remote, plan.ref.removeprefix("refs/heads/"))
    if _git(root, "merge-base", "--is-ancestor", plan.head, "@{u}").returncode != 0:
        raise ConfigurationError(
            f"{plan.upstream} does not hold {plan.head[:12]} after the push"
        )
    return Outcome(
        "ok",
        f"pushed {plan.count} commits to {plan.upstream}",
        message="Pushed: " + "; ".join(plan.commits),
        next=({"text": "Back to the study", "href": "/study"},),
    )


def plan_branch(root: Path) -> BranchPlan:
    """The new branch without an upstream on which the work can go on without a push.

    The name is that of the current branch with ``-unpushed`` added, and a number if that
    name is taken.

    Raises:
        ConfigurationError: If the head is detached, a merge or rebase is in progress, or
            the branch has no upstream, so that no push is asked for.
    """
    branch = _branch(root)
    upstream = _upstream(root)
    if upstream is None:
        raise ConfigurationError(
            f"The branch {branch} has no upstream, so no push is asked for."
        )
    head = _text(root, "rev-parse", "HEAD") or ""
    name, n = f"{branch}-unpushed", 1
    while (
        _git(root, "show-ref", "--verify", "--quiet", f"refs/heads/{name}").returncode
        == 0
    ):
        n += 1
        name = f"{branch}-unpushed-{n}"
    return BranchPlan(branch, upstream, name, head)


def run_branch(root: Path, offered_head: str, offered_name: str) -> Outcome:
    """Create the branch of `plan_branch` at the head and switch to it; it tracks nothing.

    The branch that was current, its upstream and every commit stay as they are, and
    nothing is pushed.

    Raises:
        ConfigurationError: With the reason, if the head or the name is not what the page
            showed, git refuses, or the new branch is not the current one, moved the head
            or has an upstream afterwards.
    """
    plan = plan_branch(root)
    if plan.head != offered_head or plan.name != offered_name:
        raise ConfigurationError(
            "The head or the branches changed since the page was shown; reload the page."
        )
    done = _git(root, "switch", "--no-track", "-c", plan.name)
    if done.returncode != 0:
        raise ConfigurationError(f"git switch was refused or failed: {_shown(done)}.")
    if (
        _branch(root) != plan.name
        or (_text(root, "rev-parse", "HEAD") or "") != plan.head
        or _upstream(root) is not None
    ):
        raise ConfigurationError(
            f"The branch {plan.name} is not the current branch at {plan.head[:12]} "
            "without an upstream after the switch; look at it in a terminal."
        )
    return Outcome(
        "ok",
        f"now on the branch {plan.name}, which has no upstream",
        message=(
            f"Created {plan.name} at {plan.head[:12]} and switched to it. Nothing was "
            f"pushed, and {plan.branch} with its upstream {plan.upstream} is unchanged. "
            f"To go back: git switch {plan.branch}."
        ),
        next=({"text": "Back to the study", "href": "/study"},),
    )


# --- what a page shows of a commit and a push, and the jobs that run them -------------

COMMIT_NOTE = (
    "Other staged changes stay staged. The commit is verified afterwards; nothing is pushed "
    "by this button. The hash of a file is shown, never its content."
)
PUSH_NOTE = (
    "The push is never forced. After a refusal nothing is pulled, rebased or merged."
)


def commit_block(request: Request, plan: Plan, action: str, root: Path) -> str:
    """The plan of a commit and its button.

    Args:
        request: The request, for the form token.
        plan: The plan, made just now (`babregen_slm.ui.plan_files`).
        action: The route that the button posts to.
        root: The project root, for the editor links.

    Returns:
        str: A table of the files with their hashes (the files below ``sealed/`` only as a
        count, held back), the branch and the message, a note and the form.
    """
    shown = [f for f in plan.files if "sealed" not in Path(f[0]).parts]
    held = len(plan.files) - len(shown)
    rows: list[list[object]] = [
        [html.editor_link(root / f, text=f), h[:16] + "..."] for f, h in shown
    ]
    if held:
        rows.append(
            [f"{html.counted(held, 'file')} below sealed/", "held back, not displayed"]
        )
    upstream = (
        f"{plan.branch} -> {plan.upstream}"
        if plan.upstream
        else f"{plan.branch} (no upstream: nothing is pushed)"
    )
    facts = "".join(
        f"<dt>{html.esc(k)}</dt><dd>{html.esc(v)}</dd>"
        for k, v in (("branch", upstream), ("message", plan.message))
    )
    field = html.Html(f'<input type="hidden" name="digest" value="{plan.digest}">')
    return (
        html.table(["file", "sha256"], rows)
        + f'<dl class="facts">{facts}</dl><p class="note">{COMMIT_NOTE}</p>'
        + html.form(action, request.token, field, "Commit")
    )


def push_block(request: Request, action: str, label: str = "Push") -> str:
    """What a push would send, and its button (named `label`); the reason if there is nothing
    to push or no upstream, or the first push of a branch that has none."""
    try:
        plan = plan_push(request.app.project.root)
    except ConfigurationError as exc:
        return _first_push_block(request, action) or f"<p>{html.esc(exc)}</p>"
    if plan.count == 0:
        return f"<p>{html.esc(plan.upstream)} holds every commit.</p>"
    listed = "".join(f"<li>{html.esc(c)}</li>" for c in plan.commits)
    more = (
        f"<p>and {plan.count - len(plan.commits)} more</p>"
        if plan.count > len(plan.commits)
        else ""
    )
    field = html.Html(f'<input type="hidden" name="head" value="{plan.head}">')
    return (
        f"<p>The push sends every commit that {html.esc(plan.upstream)} lacks, not only "
        f"this one:</p><ul>{listed}</ul>{more}"
        + html.form(action, request.token, field, label)
        + f'<p class="note">{PUSH_NOTE}</p>'
    )


def _first_push_block(request: Request, action: str) -> str:
    """The first push of a branch without an upstream: where it goes, and its button.
    Empty if the branch has an upstream or the page cannot know its remote."""
    try:
        plan = plan_first_push(request.app.project.root)
    except ConfigurationError:
        return ""
    fields = html.Html(
        '<input type="hidden" name="first" value="on">'
        f'<input type="hidden" name="head" value="{html.esc(plan.head)}">'
        f'<input type="hidden" name="url" value="{html.esc(plan.url)}">'
    )
    return (
        f"<p>The branch {html.esc(plan.branch)} has no upstream. The button publishes "
        f"it as a new branch {html.esc(plan.branch)} at</p>"
        f'<pre class="log">{html.esc(plan.url)}</pre>'
        f"<p>with the commit {html.esc(plan.head[:12])}, and sets that branch as the "
        "upstream. It first asks the remote whether the name is free: a name that the "
        "remote holds is never written over.</p>"
        + html.form(
            action,
            request.token,
            fields,
            f"Publish the branch {plan.branch} as a new branch",
        )
        + f'<p class="note">{PUSH_NOTE}</p>'
    )


PUBLISH_NOTE = (
    "Nothing waits for it: the study goes on without an upstream, and every part then "
    "says that it does not push. If you publish the branch, the later commits of the "
    "parts are pushed too."
)
"""What the block "Optional: publish the branch" says first."""


def publish_option(request: Request, action: str) -> str:
    """The quiet block "Optional: publish the branch" for the result of a commit on a
    branch without an upstream: what nothing waits for, where the branch would go, and a
    button that is not the highlighted control of the page. ``""`` if the branch has an
    upstream or the page cannot know its remote."""
    found = _first_push_block(request, action)
    if not found:
        return ""
    return (
        '<div class="about optional"><h2>Optional: publish the branch</h2>'
        f"<p>{html.esc(PUBLISH_NOTE)}</p>{found}</div>"
    )


def _led(run: Callable[[], Outcome], back: tuple[dict[str, str], ...]):  # type: ignore[no-untyped-def]
    """`run`, with the way on of its outcome replaced by `back` if one is given: the job of
    a review directory leads back to the page of the directory, where the next step is.
    """
    if not back:
        return run
    return lambda: replace(run(), next=back)


def commit_job(
    request: Request,
    title: str,
    inputs: dict,
    run: Callable[[str], Outcome],
    kind: str = "commit",
    back: tuple[dict[str, str], ...] = (),
) -> Response:
    """Run a commit as a job of its own: `run` gets the digest that the page showed."""
    digest = request.one("digest")
    return start(request, kind, title, inputs, _led(lambda: run(digest), back), True)


def push_job(
    request: Request, title: str, inputs: dict, back: tuple[dict[str, str], ...] = ()
) -> Response:
    """Run a push as a job of its own: the head that the page showed is checked first."""
    root = request.app.project.root
    head = request.one("head")
    if request.one("first") == "on":  # a branch without an upstream, under a new name
        url = request.one("url")
        run = lambda: run_first_push(root, head, url)
    else:
        run = lambda: run_push(root, head)
    return start(request, "push", title, inputs, _led(run, back), True)


BRANCH_NOTE = (
    "Nothing is pushed and nothing is deleted. The push is what shows that the seal was "
    "there before the rating; without it the blind page records pushed = false."
)


def branch_block(request: Request, action: str) -> str:
    """The way on for who cannot push: the new branch without an upstream, and its button.
    Empty if the branch has no upstream or git is in a state that allows no switch."""
    try:
        plan = plan_branch(request.app.project.root)
    except ConfigurationError:
        return ""
    fields = html.Html(
        f'<input type="hidden" name="head" value="{html.esc(plan.head)}">'
        f'<input type="hidden" name="name" value="{html.esc(plan.name)}">'
    )
    return (
        f"<h2>If you cannot push to {html.esc(plan.upstream)}</h2>"
        f"<p>The work can go on from a new branch without an upstream, "
        f"<code>{html.esc(plan.name)}</code>, which starts at this commit. The branch "
        f"{html.esc(plan.branch)} stays as it is.</p>"
        + html.form(action, request.token, fields, "Continue without a push")
        + f'<p class="note">{BRANCH_NOTE}</p>'
    )


def branch_job(
    request: Request, title: str, inputs: dict, back: tuple[dict[str, str], ...] = ()
) -> Response:
    """Switch to the new branch as a job of its own: head and name are checked first."""
    root = request.app.project.root
    head, name = request.one("head"), request.one("name")
    return start(
        request,
        "branch",
        title,
        inputs,
        _led(lambda: run_branch(root, head, name), back),
        True,
    )
