# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A proposal of pi: what a worktree holds against its base commit, and its application.

`collect` reads the worktree: the files that are new, changed or deleted against the commit
it was made from, a text of the difference and a hash of both. `refusals` says why that
proposal must not be applied to the clone, and `apply` copies exactly its files into the
clone, all or none, and commits nothing. Whoever applies passes the hash that the person saw,
and `apply` computes it again from the worktree, so that a proposal that changed after the
page was shown is not applied.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from babregen_slm.pi import run_git

__all__ = [
    "FORBIDDEN",
    "MAX_FILES",
    "SHOWN_CHARS",
    "Change",
    "Proposal",
    "apply",
    "collect",
    "refusals",
]

FORBIDDEN = ("regen/runs", "regen/decisions")
"""The directories of a project, relative to its root, that a proposal never touches: the
runs of a study are written by babregen, and a decision record needs the approval of its owner."""

MAX_FILES = 200
"""The most files that one proposal may change."""

SHOWN_CHARS = 200_000
"""The most characters of the difference that a page shows; the hash covers all of it."""

_KIND = {"A": "new", "M": "changed", "D": "deleted"}
_SYMLINK, _SUBMODULE = "120000", "160000"


@dataclass(frozen=True)
class Change:
    """One file of a proposal.

    Attributes:
        path (str): The path in the repository, with ``/``.
        kind (str): ``new``, ``changed`` or ``deleted``.
        mode (str): The git mode of the file in the worktree; ``000000`` for a deleted one.
        old_mode (str): The git mode in the base commit; ``000000`` for a new one.
        binary (bool): Whether git treats the file as binary: the page names it only.
    """

    path: str
    kind: str
    mode: str
    old_mode: str
    binary: bool = False


@dataclass(frozen=True)
class Proposal:
    """The changes of a worktree against its base commit.

    Attributes:
        changes (tuple[Change, ...]): The files, in path order.
        diff (str): The difference as text; a binary file is named only.
        digest (str): A SHA-256 over the raw difference of git, which holds the hash of every
            new content, so that it differs if any byte of any file differs.
    """

    changes: tuple[Change, ...]
    diff: str
    digest: str

    @property
    def count(self) -> int:
        return len(self.changes)


def collect(worktree: Path) -> Proposal:
    """What `worktree` holds against its ``HEAD``: new files included, ignored files not.

    The files are added to the index of the worktree, which is the index of no other
    checkout, so that new files show up in the difference. Nothing is committed.

    Raises:
        PiError: If git fails.
    """
    run_git(worktree, "add", "-A")
    base = ("--no-renames", "--no-ext-diff", "--no-textconv", "--no-color")
    raw = run_git(
        worktree, "diff", "--cached", *base, "--raw", "-z", "--no-abbrev", "HEAD"
    ).stdout
    numstat = run_git(
        worktree, "diff", "--cached", *base, "--numstat", "-z", "HEAD"
    ).stdout
    text = run_git(worktree, "diff", "--cached", *base, "HEAD").stdout
    binary = set()
    for entry in numstat.split(b"\0"):
        if entry.startswith(b"-\t-\t"):
            binary.add(entry.split(b"\t", 2)[2].decode("utf-8", "surrogateescape"))
    fields = raw.split(b"\0")
    changes = []
    for at in range(0, len(fields) - 1, 2):
        head, path = fields[at].decode(), fields[at + 1].decode(
            "utf-8", "surrogateescape"
        )
        old_mode, mode = head[1:].split()[:2]
        status = head.split()[-1][0]
        changes.append(
            Change(path, _KIND.get(status, "changed"), mode, old_mode, path in binary)
        )
    changes.sort(key=lambda c: c.path)
    digest = hashlib.sha256(raw + b"\0" + text).hexdigest()
    return Proposal(tuple(changes), text.decode("utf-8", "replace"), digest)


def _folded(path: str) -> tuple[str, ...]:
    """The parts of `path`, in the form in which a file system that ignores case and
    Unicode form would compare them."""
    return tuple(
        unicodedata.normalize("NFC", p).casefold() for p in PurePosixPath(path).parts
    )


def _forbidden(rel: str) -> str:
    """The forbidden directory that `rel` (below the project) lies in, or ``""``."""
    parts = _folded(rel)
    for name in FORBIDDEN:
        wanted = _folded(name)
        if parts[: len(wanted)] == wanted:
            return name
    return ""


def _base_bytes(root: Path, base: str, path: str) -> bytes | None:
    """The content of `path` in the commit `base`; ``None`` if the commit has no such file."""
    done = run_git(root, "cat-file", "blob", f"{base}:{path}", check=False)
    return done.stdout if done.returncode == 0 else None


def refusals(
    proposal: Proposal, root: Path, prefix: str, base: str, worktree: Path
) -> list[str]:
    """Why `proposal` must not be applied to the clone, one sentence for each reason.

    Args:
        proposal: What `collect` found.
        root: The project root in the clone.
        prefix: The path of the project in its repository, with a trailing slash, or ``""``.
        base: The commit that the worktree was made from.
        worktree: The worktree.

    Returns:
        list[str]: Empty if the proposal may be applied.
    """
    if not proposal.changes:
        return ["The proposal changes no file."]
    found = []
    if proposal.count > MAX_FILES:
        found.append(
            f"The proposal changes {proposal.count} files, more than the {MAX_FILES} that one proposal may."
        )
    top = Path(run_git(root, "rev-parse", "--show-toplevel").stdout.decode().strip())
    project = root.resolve()
    for change in proposal.changes:
        path = change.path
        if prefix and not path.startswith(prefix):
            found.append(f"{path} lies outside the project.")
            continue
        rel = path[len(prefix) :]
        pure = PurePosixPath(path)
        if pure.is_absolute() or ".." in pure.parts or not rel:
            found.append(f"{path} is not a path below the project.")
            continue
        if name := _forbidden(rel):
            found.append(f"{path} lies below {name}/, which a proposal never changes.")
            continue
        target = top / path
        if (
            project not in (resolved := target.parent.resolve()).parents
            and resolved != project
        ):
            found.append(f"{path} resolves to a place outside the project.")
            continue
        if _SYMLINK in (change.mode, change.old_mode) or _SUBMODULE in (
            change.mode,
            change.old_mode,
        ):
            found.append(
                f"{path} is a symbolic link or a submodule, which a proposal never changes."
            )
            continue
        if change.kind != "deleted" and (worktree / path).is_symlink():
            found.append(f"{path} is a symbolic link in the worktree.")
            continue
        if target.is_symlink() or target.is_dir():
            found.append(f"{path} is a symbolic link or a directory in the project.")
            continue
        was = _base_bytes(root, base, path)
        now = target.read_bytes() if target.is_file() else None
        if now != was:
            found.append(
                f"{path} changed in the project since the worktree was made, and a change of your own would be lost."
            )
    return found


def apply(
    proposal: Proposal, shown: str, root: Path, prefix: str, base: str, worktree: Path
) -> tuple[list[str], list[str]]:
    """Copy the files of `proposal` from the worktree into the clone, all or none.

    Args:
        proposal: What `collect` found now.
        shown: The hash of the proposal that the person saw.
        root: The project root in the clone.
        prefix: The path of the project in its repository, with a trailing slash, or ``""``.
        base: The commit that the worktree was made from.
        worktree: The worktree.

    Returns:
        tuple[list[str], list[str]]: The reasons for a refusal, in which case nothing was
        copied; otherwise an empty list and the paths in the repository that were written
        or deleted.
    """
    if proposal.digest != shown:
        return [
            "The proposal is not the one that the page showed: it changed after that."
        ], []
    if reasons := refusals(proposal, root, prefix, base, worktree):
        return reasons, []
    top = Path(run_git(root, "rev-parse", "--show-toplevel").stdout.decode().strip())
    saved: list[tuple[Path, bytes | None, int]] = []
    made: list[Path] = []
    parts: list[Path] = []
    done: list[str] = []
    try:
        for change in proposal.changes:
            target = top / change.path
            if target.exists():
                saved.append((target, target.read_bytes(), target.stat().st_mode))
            else:
                saved.append((target, None, 0))
            if change.kind == "deleted":
                target.unlink()
            else:
                for parent in reversed(target.relative_to(top).parents):
                    if not (top / parent).exists():
                        (top / parent).mkdir()
                        made.append(top / parent)
                part = target.with_name(f".{target.name}.proposal")
                parts.append(part)
                shutil.copyfile(worktree / change.path, part)
                shutil.copymode(worktree / change.path, part)
                os.replace(part, target)
            done.append(change.path)
    except BaseException:
        for part in parts:
            part.unlink(missing_ok=True)
        for target, content, mode in reversed(saved):
            if content is None:
                target.unlink(missing_ok=True)
            else:
                target.write_bytes(content)
                target.chmod(mode)
        for directory in reversed(made):
            if not any(directory.iterdir()):
                directory.rmdir()
        raise
    return [], done
