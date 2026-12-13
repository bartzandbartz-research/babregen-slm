# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A proposal of pi: what the work tree of pi holds against its base commit, and its application.

pi works in a plain copy of the project at ``HEAD`` (`make_worktree`). The copy is made from
the objects of the commit, byte for byte, without a checkout: no attribute, filter or
configuration of the repository acts on it, and it is no git work tree. No git command ever
runs inside it, because what pi wrote there is not trusted: a file ``.git``, a configuration
or an attribute file that pi wrote would otherwise make git run a program of pi's choice.

`collect` reads that copy with the code of this module only. It walks the files without
following a link, compares every file with the blob of the base commit, and builds the
difference with `difflib` from the bytes. Git runs only in the clone, as ``git ls-tree``,
``git cat-file`` and ``git check-ignore`` with an explicit git directory and work tree
(`babregen_slm.pi.run_git`). `refusals` says why a proposal must not be applied. `apply`
copies exactly the bytes that `collect` read and hashed, all files or none, and commits
nothing. Whoever applies passes the digest that the person saw, and `apply` is given a
proposal that was collected again, so that a proposal that changed after the page was shown is
not applied.

The root of the copy is the one directory that `make_worktree` made. Its device and inode are
kept in a record next to it, outside the directories that pi may write in, and every entry
point that touches the copy (`collect`, `apply`, `remove_worktree`) looks at the root without
following a link and requires that directory (`check_root`). What may be applied is text only,
never a path that the clone ignores, never a path with a control character in its name, and
the page shows the mode of every file whose mode is not 100644.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import unicodedata
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from difflib import unified_diff
from pathlib import Path, PurePosixPath

from babregen_slm.pi import PiError, run_git, shown_name, wipe

__all__ = [
    "FORBIDDEN",
    "MAX_DEPTH",
    "MAX_DIFF",
    "MAX_ENTRIES",
    "MAX_FILE",
    "MAX_FILES",
    "MAX_TOTAL",
    "Change",
    "Proposal",
    "Violation",
    "apply",
    "check_root",
    "collect",
    "describe",
    "executable",
    "make_worktree",
    "refusals",
    "remove_worktree",
    "steering",
    "visible",
]

FORBIDDEN = ("regen/runs", "regen/decisions")
"""The directories of a project, relative to its root, that a proposal never touches: the
runs of a study are written by babregen, and a decision record needs the approval of its owner."""

MAX_FILES = 200
"""The most files that one proposal may change."""

MAX_FILE = 2 << 20
"""The most bytes of a file that a proposal may hold."""

MAX_TOTAL = 8 << 20
"""The most bytes of all the files of a proposal together."""

MAX_DIFF = 400_000
"""The most characters of the difference of a proposal. A longer one is refused, because a
person must be able to read all of it on one page."""

MAX_TREE = 512 << 20
"""The most bytes of the project that are copied for pi."""

MAX_ENTRIES = 50_000
"""The most entries (files, links and directories) that a work tree may hold."""

MAX_DEPTH = 64
"""The most levels of directories below the root of a work tree."""

_SYMLINK, _SUBMODULE = "120000", "160000"
_FILE, _EXECUTABLE = "100644", "100755"
_KIND = {"A": "new", "M": "changed", "D": "deleted"}

_STEERING = (
    "regen/agents.toml",
    "pyproject.toml",
    "uv.lock",
    "conftest.py",
    ".gitignore",
    "regen/ui.toml",
    "regen/architecture.toml",
)
_STEERING_NAMES = (
    "makefile", "gnumakefile", "justfile", "tox.ini", "setup.cfg", ".envrc",
    ".pre-commit-config.yaml", "package.json", ".gitlab-ci.yml",
)  # fmt: skip
_STEERING_DIRECTORIES = (".github", ".vscode", ".idea")
_TOOL_DIRECTORIES = (
    ".venv", "venv", "env", "node_modules", "__pycache__", ".tox", ".nox", ".direnv",
    "site-packages", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".cache", "dist",
    "build", ".eggs",
)  # fmt: skip
"""The directories of tools, below which a proposal never writes, ignored or not. A part of
a path that ends in ``.egg-info`` is one too (`_is_tool`)."""

_TEMPORARY = ".babregen-slm-"
"""The start of the name of every temporary file of the press (`apply`). A proposal never
names a path whose last part starts with it."""


def _is_tool(part: str) -> bool:
    """Whether a part of a path is the directory of a tool, in any case."""
    folded = _fold(part)
    return folded in _TOOL_DIRECTORIES or folded.endswith(".egg-info")


def _runs_at_start(name: str) -> bool:
    """Whether the file `name` is read by Python when it starts: ``*.pth``,
    ``sitecustomize*`` and ``usercustomize*``."""
    folded = _fold(name)
    return folded.endswith(".pth") or folded.startswith(
        ("sitecustomize", "usercustomize")
    )


class Violation(PiError):
    """A work tree that holds what pi must never leave there: a git directory or file, a
    file that cannot be read, or more entries than a project has."""


@dataclass(frozen=True)
class Change:
    """One file of a proposal.

    Attributes:
        path (str): The path in the repository, with ``/``.
        kind (str): ``new``, ``changed`` or ``deleted``.
        mode (str): The git mode of the file in the work tree; ``000000`` for a deleted one.
        old_mode (str): The git mode in the base commit; ``000000`` for a new one.
        binary (bool): Whether the new content of the file is not text (not UTF-8, or holds
            a NUL). Such a file is refused, and the page names it only.
        base_id (str): The id of the blob in the base commit; ``""`` for a new file.
        size (int): The bytes of the file in the worktree.
    """

    path: str
    kind: str
    mode: str
    old_mode: str
    binary: bool = False
    base_id: str = ""
    size: int = 0


@dataclass(frozen=True)
class Proposal:
    """The changes of a work tree against its base commit.

    Attributes:
        changes (tuple[Change, ...]): The files, in path order.
        diff (str): The difference as text, with every control character made visible
            (`visible`) and every name made visible (`shown_name`); a binary file is named
            only. Empty if it is too long.
        digest (str): A SHA-256 over the base commit and, for every change, its path, kind,
            mode and the SHA-256 of its bytes, so that it differs if any byte differs.
        data (dict[str, bytes]): The bytes of every new or changed file, as they were read
            once and hashed. `apply` writes these bytes and reads the work tree no more.
        problems (tuple[str, ...]): Why the proposal cannot be applied, found while it was
            read: a file that is too large or is not text, a binary file that became text, a
            link, a path that git reads as a git file, a difference that is too long. Names
            in them are made visible.
        diff_chars (int): The characters of the difference before it was dropped.
        seen (bool): Whether a control character was made visible in the difference or in a
            name.
        algorithm (str): ``sha1`` or ``sha256``, how the repository names its blobs.
    """

    changes: tuple[Change, ...]
    diff: str
    digest: str
    data: dict[str, bytes] = field(default_factory=dict, repr=False)
    problems: tuple[str, ...] = ()
    diff_chars: int = 0
    seen: bool = False
    algorithm: str = "sha1"

    @property
    def count(self) -> int:
        return len(self.changes)


# --- names ---------------------------------------------------------------------------------


def visible(text: str) -> tuple[str, bool]:
    """`text` with every control character, every format character (the signs of direction
    and the spaces of no width among them), the line and paragraph separators and every
    lone surrogate written as ``\\uXXXX`` (``\\UXXXXXXXX`` above ``U+FFFF``). A newline and a
    tab stay.

    Returns:
        tuple[str, bool]: The text, and whether anything was changed.
    """
    out = []
    for char in text:
        if char not in "\n\t" and (
            unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp")
        ):
            code = ord(char)
            out.append(f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
        else:
            out.append(char)
    shown = "".join(out)
    return shown, shown != text


def _fold(part: str) -> str:
    """One part of a path in the form in which a file system that ignores case, Unicode
    form, characters of no width and a trailing dot or space would compare it."""
    kept = "".join(c for c in part if unicodedata.category(c) != "Cf")
    return unicodedata.normalize("NFC", kept).casefold().rstrip(" .")


def _folded(path: str) -> tuple[str, ...]:
    return tuple(_fold(p) for p in PurePosixPath(path).parts)


def _is_git(part: str) -> bool:
    """Whether a part of a path is the directory of git, in any of the forms in which a file
    system reads it as such."""
    return _fold(part) in (".git", "git~1")


def _forbidden(rel: str) -> str:
    """The forbidden directory that `rel` (below the project) lies in, or ``""``."""
    parts = _folded(rel)
    for name in FORBIDDEN:
        wanted = _folded(name)
        if parts[: len(wanted)] == wanted:
            return name
    return ""


def steering(paths: list[str], executable: Collection[str] = ()) -> list[str]:
    """The paths among `paths` (below the project) that change what later steps run or
    check: the agents, the dependencies, the tests, every Python file, the files that git
    and the interface read, the architecture and the unit records, the files that a tool
    runs (``Makefile``, ``tox.ini``, ``setup.cfg``, ``package.json``, ``.envrc``, ``.env*``,
    ``*.pth``, ``sitecustomize*``, ``usercustomize*``, the configuration of pre-commit, of
    the CI and of the editors, shell scripts, ``Dockerfile*``), and every path in
    `executable`, a file with an executable mode."""
    found = []
    for path in paths:
        parts = _folded(path)
        joined = "/".join(parts)
        name = parts[-1]
        if (
            joined in _STEERING
            or path in executable
            or joined.endswith(".py")
            or name in (".gitattributes", ".gitmodules", ".gitignore", *_STEERING_NAMES)
            or name.startswith((".env", "sitecustomize", "usercustomize", "dockerfile"))
            or name.endswith((".pth", ".sh"))
            or any(d in parts[:-1] for d in ("tests", *_STEERING_DIRECTORIES))
            or joined.startswith("regen/units/")
        ):
            found.append(path)
    return found


def executable(found: Proposal) -> frozenset[str]:
    """The paths in the repository of the files of `found` that have an executable mode."""
    return frozenset(
        c.path for c in found.changes if c.kind != "deleted" and c.mode == _EXECUTABLE
    )


# --- the objects of the clone --------------------------------------------------------------


@dataclass(frozen=True)
class _Blob:
    mode: str
    id: str
    size: int


def _blob_id(data: bytes, algorithm: str) -> str:
    return hashlib.new(algorithm, b"blob %d\0" % len(data) + data).hexdigest()


def _tree(git_dir: Path, base: str, prefix: str) -> tuple[dict[str, _Blob], str]:
    """The files of the commit `base` below `prefix`: path to mode, id and size. Entries that
    are submodules are left out. Also the algorithm that names the blobs."""
    args = ["ls-tree", "-r", "-z", "-l", "--full-tree", base]
    if prefix:
        args += ["--", prefix]
    listed = run_git(git_dir, *args, git_dir=git_dir).stdout
    found: dict[str, _Blob] = {}
    algorithm = "sha1"
    for entry in listed.decode("utf-8", "surrogateescape").split("\0"):
        if not entry:
            continue
        head, _, path = entry.partition("\t")
        mode, kind, name, size = head.split()
        algorithm = "sha256" if len(name) == 64 else "sha1"
        if kind == "blob":
            found[path] = _Blob(mode, name, int(size))
    return found, algorithm


def _blobs(git_dir: Path, ids: list[str]) -> dict[str, bytes]:
    """The content of the blobs `ids`, read by ``git cat-file --batch`` from the clone."""
    out: dict[str, bytes] = {}
    for at in range(0, len(ids), 128):
        chunk = ids[at : at + 128]
        raw = run_git(
            git_dir,
            "cat-file",
            "--batch",
            git_dir=git_dir,
            stdin="".join(f"{i}\n" for i in chunk).encode(),
        ).stdout
        place = 0
        while place < len(raw):
            end = raw.index(b"\n", place)
            header = raw[place:end].split()
            if len(header) < 3 or header[1] != b"blob":
                raise PiError(
                    f"git has no blob for {raw[place:end].decode(errors='replace')}"
                )
            size = int(header[2])
            out[header[0].decode()] = raw[end + 1 : end + 1 + size]
            place = end + 1 + size + 1
    return out


# --- the copy of the project ---------------------------------------------------------------


def _record_of(worktree: Path) -> Path:
    """The record of the root of `worktree`: a file next to it, and so outside the four
    directories that pi may write in."""
    return worktree.with_name(worktree.name + ".identity")


def check_root(worktree: Path) -> None:
    """Require that the root of `worktree` is the real directory that `make_worktree` made.

    The root is looked at without following a link, and its device and inode must equal
    those in the record that `make_worktree` wrote next to it. Code in the sandbox that
    replaces the root by a link, or by another directory, is found here.

    Raises:
        Violation: If the root is gone, is a link or no directory, is another directory
            than the one that was made, or has no record.
    """
    try:
        info = os.lstat(worktree)
    except OSError as exc:
        raise Violation(f"the work tree cannot be looked at: {exc.strerror}") from exc
    try:
        record = json.loads(_record_of(worktree).read_text("utf-8"))
        wanted = (int(record["dev"]), int(record["ino"]))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Violation("the record of the root of the work tree is missing") from exc
    if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != wanted:
        raise Violation(
            "the root of the work tree is not the directory that was made for pi: it was "
            "replaced by a link or by another directory"
        )


def remove_worktree(worktree: Path) -> None:
    """Remove the work tree of pi and the record of its root, however pi left it. A root
    that was replaced by a link is unlinked and the link is not followed."""
    wipe(worktree)
    _record_of(worktree).unlink(missing_ok=True)


def _safe_parts(path: str) -> list[str]:
    parts = path.split("/")
    if any(p in ("", ".", "..") or "\0" in p or _is_git(p) for p in parts):
        raise PiError(f"the commit holds a path that is not copied for pi: {path!r}")
    return parts


def make_worktree(git_dir: Path, prefix: str, worktree: Path) -> str:
    """Copy the project at ``HEAD`` of the clone into `worktree`, and return the commit.

    The files are written from the blobs of the commit, with their mode and without any
    attribute, filter, line-ending setting or hook of the repository. Only the files below
    `prefix` are copied, and only what ``HEAD`` tracks: ignored and untracked files, among
    them the sealed proposals of a gate, the logs of jobs and results that are not
    committed, are not in it. A work tree that an earlier run left is removed first.

    Args:
        git_dir: The git directory of the clone.
        prefix: The path of the project in its repository, with a trailing slash, or ``""``.
        worktree: The directory to make, below the state directory.

    Returns:
        str: The commit that the copy was made from.

    Raises:
        PiError: If the repository has no commit, a path is not one that may be copied, the
            project is larger than `MAX_TREE`, or git fails.
    """
    remove_worktree(worktree)
    base = (
        run_git(git_dir, "rev-parse", "--verify", "HEAD^{commit}", git_dir=git_dir)
        .stdout.decode()
        .strip()
    )
    files, _ = _tree(git_dir, base, prefix)
    if sum(b.size for b in files.values()) > MAX_TREE:
        raise PiError(f"the project is larger than {MAX_TREE >> 20} MiB")
    worktree.mkdir(parents=True, exist_ok=True, mode=0o700)
    made = os.lstat(worktree)
    if not stat.S_ISDIR(made.st_mode):
        raise PiError("the work tree was replaced while it was made")
    _record_of(worktree).write_text(
        json.dumps({"dev": made.st_dev, "ino": made.st_ino}) + "\n", "utf-8"
    )
    ordered = sorted(files.items(), key=lambda item: item[1].mode == _SYMLINK)
    wanted = sorted({b.id for b in files.values()})
    content = _blobs(git_dir, wanted)
    for path, blob in ordered:
        parts = _safe_parts(path)
        here = worktree
        for part in parts[:-1]:
            here = here / part
            try:
                here.mkdir(mode=0o700)
            except FileExistsError:
                pass
            if not stat.S_ISDIR(os.lstat(here).st_mode):
                raise PiError(f"{path} would be written through a link")
        target = here / parts[-1]
        if blob.mode == _SYMLINK:
            os.symlink(content[blob.id].decode("utf-8", "surrogateescape"), target)
            continue
        descriptor = os.open(
            target,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o755 if blob.mode == _EXECUTABLE else 0o644,
        )
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content[blob.id])
    return base


# --- reading the work tree -----------------------------------------------------------------


@dataclass
class _Seen:
    kind: str  # file, link or other
    mode: str = _FILE
    size: int = 0
    blob: str = ""
    sha256: str = ""
    data: bytes | None = None
    target: str = ""


def _read(path: Path, algorithm: str, old_size: int | None) -> _Seen:
    """One regular file, read once: its blob id, its SHA-256 and, up to `MAX_FILE`, its bytes.

    A file larger than `MAX_FILE` is not read, unless it is exactly as large as the file of
    the base commit that it may be equal to: then it is hashed, to learn that it is that
    file, and its bytes are not kept. The size is taken from the descriptor, before a byte
    is read.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise Violation(
            f"{shown_name(path.name)} cannot be read: {exc.strerror}"
        ) from exc
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            os.close(descriptor)
            return _Seen("other")
        mode = _EXECUTABLE if info.st_mode & 0o111 else _FILE
        if info.st_size > MAX_FILE and info.st_size != old_size:
            os.close(descriptor)
            return _Seen("file", mode, info.st_size)
    except BaseException:
        os.close(descriptor)
        raise
    with os.fdopen(descriptor, "rb") as handle:
        blob = hashlib.new(algorithm, b"blob %d\0" % info.st_size)
        whole = hashlib.sha256()
        kept: list[bytes] = []
        total = 0
        while chunk := handle.read(1 << 20):
            blob.update(chunk)
            whole.update(chunk)
            total += len(chunk)
            if total <= MAX_FILE:
                kept.append(chunk)
        if total != info.st_size:
            raise Violation(f"{shown_name(path.name)} changed while it was read")
    return _Seen(
        "file",
        mode,
        total,
        blob.hexdigest(),
        whole.hexdigest(),
        b"".join(kept) if total <= MAX_FILE else None,
    )


def _walk(worktree: Path, algorithm: str, sizes: Mapping[str, int]) -> dict[str, _Seen]:
    """Every file and link of the work tree, without following a link. A git directory or
    file anywhere is a `Violation`, and so is a tree of more than `MAX_ENTRIES` entries
    (directories count), one deeper than `MAX_DEPTH` levels, and a root that is not the
    directory that was made, now or when the walk ends.

    Args:
        worktree: The root.
        algorithm: How the repository names its blobs.
        sizes: Path to the size of the blob in the base commit, so that a file as large as
            its old self can be recognised without keeping it.
    """
    check_root(worktree)
    seen: dict[str, _Seen] = {}
    count = 0
    stack = [(worktree, "", 0)]
    while stack:
        directory, rel, depth = stack.pop()
        try:
            with os.scandir(directory) as entries:
                listed = sorted(entries, key=lambda e: e.name)
        except OSError as exc:
            raise Violation(f"a directory cannot be read: {exc.strerror}") from exc
        for entry in listed:
            path = rel + os.fsdecode(entry.name)
            if _is_git(entry.name):
                raise Violation(
                    f"{shown_name(path)} is a git directory or file, and pi must leave none in its work tree"
                )
            count += 1
            if count > MAX_ENTRIES:
                raise Violation(f"the work tree holds more than {MAX_ENTRIES} entries")
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                if depth + 1 > MAX_DEPTH:
                    raise Violation(
                        f"{shown_name(path)} lies deeper than {MAX_DEPTH} levels of directories"
                    )
                stack.append((Path(entry.path), path + "/", depth + 1))
            elif stat.S_ISLNK(info.st_mode):
                seen[path] = _Seen("link", _SYMLINK, target=os.readlink(entry.path))
            elif stat.S_ISREG(info.st_mode):
                seen[path] = _read(Path(entry.path), algorithm, sizes.get(path))
            else:
                seen[path] = _Seen("other")
    check_root(worktree)
    return seen


def _is_text(data: bytes) -> bool:
    if b"\0" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _lines(text: str) -> list[str]:
    """The lines of `text`, split at ``\\n`` alone, each with its end; a last line without an
    end is marked as git marks it."""
    parts = text.split("\n")
    lines = [p + "\n" for p in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1] + "\n\\ No newline at end of file\n")
    return lines


def collect(worktree: Path, git_dir: Path, base: str, prefix: str) -> Proposal:
    """What `worktree` holds against the commit `base`: new files included.

    No git command runs in `worktree`. The files are read once and hashed, compared with the
    blobs of the commit that ``git ls-tree`` lists in the clone, and the difference is made
    by `difflib` from the bytes.

    Args:
        worktree: The work tree of pi.
        git_dir: The git directory of the clone.
        base: The commit that the work tree was made from.
        prefix: The path of the project in its repository, with a trailing slash, or ``""``.

    Raises:
        Violation: If the work tree holds a git directory or file, cannot be read, is too
            large or too deep, or its root is not the directory that was made.
        PiError: If git cannot read the clone.
    """
    check_root(worktree)
    old, algorithm = _tree(git_dir, base, prefix)
    here = _walk(worktree, algorithm, {p: b.size for p, b in old.items()})
    problems: list[str] = []
    changes: list[Change] = []
    data: dict[str, bytes] = {}
    for path in sorted(old.keys() | here.keys()):
        was, now = old.get(path), here.get(path)
        if now is None:
            assert was is not None
            changes.append(Change(path, "deleted", "000000", was.mode, False, was.id))
            continue
        if now.kind == "other":
            problems.append(f"{shown_name(path)} is no regular file or link.")
            continue
        if (
            was is not None
            and now.kind == "file"
            and (now.blob, now.mode)
            == (
                was.id,
                was.mode,
            )
        ):
            continue
        if now.kind == "link":
            same = (
                was is not None
                and was.mode == _SYMLINK
                and _blob_id(now.target.encode("utf-8", "surrogateescape"), algorithm)
                == was.id
            )
            if not same:
                changes.append(
                    Change(
                        path,
                        "new" if was is None else "changed",
                        _SYMLINK,
                        was.mode if was else "000000",
                        False,
                        was.id if was else "",
                    )
                )
            continue
        binary = now.data is not None and not _is_text(now.data)
        changes.append(
            Change(
                path,
                "new" if was is None else "changed",
                now.mode,
                was.mode if was else "000000",
                binary,
                was.id if was else "",
                now.size,
            )
        )
        if now.data is None:
            problems.append(f"{shown_name(path)} is larger than {MAX_FILE >> 20} MiB.")
        else:
            data[path] = now.data
    problems += _structure(changes, here, sum(len(d) for d in data.values()))
    shown, text, seen = _difference(git_dir, changes, old, data, problems)
    digest = hashlib.sha256()
    digest.update(f"{base}\n".encode())
    for change in changes:
        item = here.get(change.path)
        content = "-" if item is None else (item.sha256 or item.target)
        digest.update(
            f"{change.path}\0{change.kind}\0{change.mode}\0{content}\0{change.size}\n".encode(
                "utf-8", "surrogateescape"
            )
        )
    return Proposal(
        tuple(changes),
        shown,
        digest.hexdigest(),
        data,
        tuple(problems),
        text,
        seen,
        algorithm,
    )


def _structure(changes: list[Change], here: dict[str, _Seen], total: int) -> list[str]:
    """The problems of the whole: too many bytes, a file that is not text (binary files are
    never applied through the coach), a name that is no UTF-8."""
    problems = []
    if total > MAX_TOTAL:
        problems.append(
            f"The files of the proposal together hold more than {MAX_TOTAL >> 20} MiB."
        )
    for change in changes:
        shown = shown_name(change.path)
        if change.kind != "deleted" and change.binary:
            problems.append(
                f"{shown} is not text (not valid UTF-8, or it holds a NUL character), and "
                "binary files are not applied through the coach."
            )
        try:
            change.path.encode("utf-8")
        except UnicodeEncodeError:
            problems.append(f"{shown} is no valid UTF-8 name.")
    return problems


def _difference(
    git_dir: Path,
    changes: list[Change],
    old: dict[str, _Blob],
    data: dict[str, bytes],
    problems: list[str],
) -> tuple[str, int, bool]:
    """The text of the difference of `changes`, made visible, and its length before it was
    dropped for being too long, and whether a character was made visible.

    What is shown is decided from the new content: new text is shown in full, also over a
    file that was binary (which is then a problem, and the proposal is refused); a file whose
    new content is binary is named only; a deleted binary file is named. Every file name goes
    through `shown_name`, so that no name can make a line of the difference. Every new or
    changed file whose mode is not 100644 has a line with its mode.
    """
    wanted = sorted(
        {
            c.base_id
            for c in changes
            if c.base_id
            and old[c.path].mode != _SYMLINK
            and old[c.path].size <= MAX_FILE
        }
    )
    before = _blobs(git_dir, wanted)
    out: list[str] = []
    for change in changes:
        if (
            change.mode == _SYMLINK
            or old.get(change.path, _Blob("", "", 0)).mode == _SYMLINK
        ):
            continue
        name = shown_name(change.path)
        deleted = change.kind == "deleted"
        if not deleted and change.path not in data:
            continue  # larger than the cap: a problem already
        was = before.get(change.base_id, b"") if change.base_id else b""
        if change.base_id and change.base_id not in before:
            problems.append(
                f"{name} is larger than {MAX_FILE >> 20} MiB in the base commit."
            )
            continue
        if change.binary or (deleted and not _is_text(was)):
            out.append(f"Binary file {name} {change.kind} (not shown)\n")
            continue
        old_text = was.decode() if _is_text(was) else ""
        if change.base_id and not _is_text(was) and not deleted:
            problems.append(
                f"{name} was a binary file and is now text. A proposal never turns a "
                "binary file into a text file."
            )
            out.append(f"{name}: was a binary file, its new text is shown whole\n")
        if not deleted:
            if change.kind == "new":
                if change.mode != _FILE:
                    out.append(f"{name}: new file, mode {change.mode}\n")
            elif change.mode != change.old_mode:
                out.append(f"{name}: mode {change.old_mode} to {change.mode}\n")
            elif change.mode != _FILE:
                out.append(f"{name}: mode {change.mode}\n")
        out.extend(
            unified_diff(
                _lines(old_text),
                _lines("" if deleted else data[change.path].decode()),
                f"a/{name}" if change.kind != "new" else "/dev/null",
                f"b/{name}" if not deleted else "/dev/null",
            )
        )
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
    raw = "".join(out)
    shown, seen = visible(raw)
    if len(shown) > MAX_DIFF:
        problems.append(
            f"The difference is too large to be read on one page: {len(shown)} characters "
            f"(the limit is {MAX_DIFF})."
        )
        return "", len(shown), seen
    return shown, len(shown), seen


# --- the clone -----------------------------------------------------------------------------


def _top(root: Path, prefix: str) -> Path:
    """The top of the repository: the project root without the path of the project in it."""
    top = root.resolve()
    for _ in PurePosixPath(prefix).parts:
        top = top.parent
    return top


def _bad_name(path: str) -> str:
    """What is wrong with the name `path`, or ``""``: a control character (C0, C1, DEL), a
    format character (a sign of direction, a space of no width), a line or paragraph
    separator or a lone surrogate in it, or a space at the start or end of a part."""
    for part in path.split("/"):
        if any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in part):
            return "a control, direction or zero-width character"
        if part != part.strip():
            return "a space at the start or the end of a part"
    return ""


def _ignored(top: Path, git_dir: Path, paths: list[str]) -> tuple[set[str], str]:
    """Which of `paths` the clone ignores, by ``git check-ignore`` run in the clone with
    its git directory and work tree named. Never run in the copy. The second value is a
    sentence if git could not say."""
    if not paths:
        return set(), ""
    stdin = b"".join(p.encode("utf-8", "surrogateescape") + b"\0" for p in paths)
    try:
        done = run_git(
            top, "check-ignore", "-z", "--stdin",
            git_dir=git_dir, work_tree=top, stdin=stdin, check=False,
        )  # fmt: skip
    except PiError as exc:
        return set(), f"git could not say which paths the project ignores: {exc}"
    if done.returncode not in (0, 1):
        said = done.stderr.decode("utf-8", "replace").strip()
        return (
            set(),
            f"git could not say which paths the project ignores: {shown_name(said)}",
        )
    listed = done.stdout.decode("utf-8", "surrogateescape").split("\0")
    return {p for p in listed if p}, ""


def _file_above(target: Path, top: Path) -> Path | None:
    """The first existing parent of `target` below `top` that is no directory, or ``None``."""
    for parent in target.parents:
        if parent == top or top not in parent.parents:
            return None
        try:
            info = os.lstat(parent)
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(info.st_mode) or (
            stat.S_ISLNK(info.st_mode) and parent.is_dir()
        ):
            return None
        return parent
    return None


def refusals(proposal: Proposal, root: Path, prefix: str, git_dir: Path) -> list[str]:
    """Why `proposal` must not be applied to the clone, one sentence for each reason.

    Every name in a sentence goes through `shown_name`. Besides what `collect` found, a
    proposal is refused for a path outside the project, a git path, a path below
    ``regen/runs`` or ``regen/decisions``, one that resolves there, a name with a control,
    direction or zero-width character or a space at the edge of a part, a path below the
    directory of a tool (``.venv``, ``node_modules``, ``__pycache__``, ``.tox``, ``.nox``,
    ``.direnv``, ``venv``, ``env``, ``site-packages``, ``dist``, ``build``, the caches and
    ``*.egg-info``, also where a link in the clone leads there), a file that Python reads at
    start (``*.pth``, ``sitecustomize*``, ``usercustomize*``), a name that starts with
    ``.babregen-slm-``, a path that the clone ignores, a link or a submodule, a file of the clone
    that would become a directory and the reverse, and a target that changed in the clone
    since the copy was made.

    Args:
        proposal: What `collect` found.
        root: The project root in the clone.
        prefix: The path of the project in its repository, with a trailing slash, or ``""``.
        git_dir: The git directory of the clone.

    Returns:
        list[str]: Empty if the proposal may be applied.
    """
    found = list(proposal.problems)
    if not proposal.changes and not found:
        return ["The proposal changes no file."]
    if proposal.count > MAX_FILES:
        found.append(
            f"The proposal changes {proposal.count} files, more than the {MAX_FILES} that one proposal may."
        )
    top = _top(root, prefix)
    project = root.resolve()
    guarded = {git_dir.resolve(), (top / ".git").resolve()}
    clear: list[str] = []
    for change in proposal.changes:
        path = change.path
        shown = shown_name(path)
        if bad := _bad_name(path):
            found.append(
                f"{shown} has {bad} in its name, which a proposal never changes."
            )
            continue
        if prefix and not path.startswith(prefix):
            found.append(f"{shown} lies outside the project.")
            continue
        rel = path[len(prefix) :]
        pure = PurePosixPath(path)
        if pure.is_absolute() or ".." in pure.parts or not rel:
            found.append(f"{shown} is not a path below the project.")
            continue
        if any(_is_git(part) for part in pure.parts):
            found.append(
                f"{shown} has a git directory in its path, which a proposal never changes."
            )
            continue
        if _fold(pure.name) in (".gitattributes", ".gitmodules"):
            found.append(
                f"{shown} is read by git, which then runs programs because of it. A proposal never changes it."
            )
            continue
        if name := _forbidden(rel):
            found.append(f"{shown} lies below {name}/, which a proposal never changes.")
            continue
        if tool := next((p for p in PurePosixPath(rel).parts if _is_tool(p)), None):
            found.append(
                f"{shown} lies below {shown_name(tool)}/, a directory of a tool, which a proposal never changes."
            )
            continue
        if _fold(pure.name).startswith(_TEMPORARY):
            found.append(
                f"{shown} is named like a temporary file of the press, which a proposal never changes."
            )
            continue
        if _runs_at_start(pure.name):
            found.append(
                f"{shown} is read by Python when it starts, and runs code because of it. A proposal never changes it."
            )
            continue
        target = top / path
        resolved = target.parent.resolve()
        if project not in resolved.parents and resolved != project:
            found.append(f"{shown} resolves to a place outside the project.")
            continue
        if any(_is_tool(p) for p in resolved.relative_to(project).parts):
            found.append(
                f"{shown} resolves to a directory of a tool, which a proposal never changes."
            )
            continue
        if any(resolved == g or g in resolved.parents for g in guarded) or _forbidden(
            resolved.relative_to(project).as_posix()
        ):
            found.append(
                f"{shown} resolves to a place below regen/runs, regen/decisions or .git, which a proposal never changes."
            )
            continue
        if _SYMLINK in (change.mode, change.old_mode) or _SUBMODULE in (
            change.mode,
            change.old_mode,
        ):
            found.append(
                f"{shown} is a symbolic link or a submodule, which a proposal never changes."
            )
            continue
        if target.is_symlink() or target.is_dir():
            found.append(f"{shown} is a symbolic link or a directory in the project.")
            continue
        if (above := _file_above(target, top)) is not None:
            found.append(
                f"{shown} would turn {shown_name(above.relative_to(top).as_posix())}, a "
                "file of the project, into a directory."
            )
            continue
        now = (
            _blob_id(target.read_bytes(), proposal.algorithm)
            if target.is_file()
            else ""
        )
        if now != change.base_id:
            found.append(
                f"{shown} changed in the project since the worktree was made, and a change of your own would be lost."
            )
            continue
        if change.kind != "deleted":
            clear.append(path)
    ignored, said = _ignored(top, git_dir, clear)
    if said:
        found.append(said)
    found += [
        f"{shown_name(p)} is ignored by git in the project, and a proposal never changes an ignored path."
        for p in clear
        if p in ignored
    ]
    return found


def _mode_of(change: Change, before: tuple[bytes, int] | None, mask: int) -> int:
    """The permission bits of a file that `apply` writes. A new file gets 0644 or 0755, as
    the umask of the process allows. A changed file keeps the bits it has, except for the
    executable ones, which follow the mode of the proposal: none for 100644, and for 100755
    one for each class that may read. Never a setuid, setgid or sticky bit."""
    if before is None:
        return (0o755 if change.mode == _EXECUTABLE else 0o644) & ~mask
    bits = before[1] & 0o666
    if change.mode == _EXECUTABLE:
        bits |= (bits & 0o444) >> 2
    return bits


def _restore(target: Path, content: bytes, mode: int) -> None:
    """Put the bytes and the mode that `target` had back."""
    target.write_bytes(content)
    target.chmod(mode & 0o7777)


def apply(
    proposal: Proposal,
    shown: str,
    root: Path,
    prefix: str,
    git_dir: Path,
    worktree: Path,
) -> tuple[list[str], list[str]]:
    """Write the files of `proposal` into the clone, all or none, in two phases.

    The first phase decides: the root of the copy is still the one that was made, the digest
    is the one that the person saw, and `refusals` finds nothing, which includes that no
    file would become a directory and no directory a file. Then every new content is written
    to a file next to its target, made by ``tempfile.mkstemp`` with a random name that starts
    with ``.babregen-slm-`` (so that it is no path of the proposal and no file that exists),
    so that a full disk stops the work before any target is touched. A changed file keeps its
    permission bits, except that the executable bits follow the mode of the proposal. The second phase replaces and deletes the targets. If it fails, each file that
    was touched is put back in a try of its own, the directories that were made are removed,
    and a file that cannot be put back is reported.

    The bytes written are the bytes in `proposal.data`, which `collect` read once and
    hashed: the work tree is not read again.

    Args:
        proposal: What `collect` found now.
        shown: The digest of the proposal that the person saw.
        root: The project root in the clone.
        prefix: The path of the project in its repository, with a trailing slash, or ``""``.
        git_dir: The git directory of the clone.
        worktree: The work tree that `proposal` was collected from.

    Returns:
        tuple[list[str], list[str]]: The reasons for a refusal, in which case nothing was
        written; otherwise an empty list and the paths in the repository that were written
        or deleted.

    Raises:
        Violation: If the root of the copy is not the directory that was made.
        PiError: If a write failed and a file could not be put back.
        OSError: If a write failed and everything was put back.
    """
    check_root(worktree)
    if proposal.digest != shown:
        return [
            "The proposal is not the one that the page showed: it changed after that."
        ], []
    if reasons := refusals(proposal, root, prefix, git_dir):
        return reasons, []
    top = _top(root, prefix)
    saved: dict[Path, tuple[bytes, int] | None] = {}
    for change in proposal.changes:
        target = top / change.path
        saved[target] = (
            (target.read_bytes(), target.stat().st_mode) if target.exists() else None
        )
    made: list[Path] = []
    parts: dict[Path, Path] = {}
    touched: list[Path] = []
    mask = os.umask(0)
    os.umask(mask)
    done: list[str] = []
    try:
        for change in proposal.changes:
            if change.kind == "deleted":
                continue
            target = top / change.path
            for parent in reversed(target.relative_to(top).parents):
                if not (top / parent).exists():
                    (top / parent).mkdir()
                    made.append(top / parent)
            descriptor, name = tempfile.mkstemp(
                dir=target.parent, prefix=_TEMPORARY, suffix=".tmp"
            )
            part = Path(name)
            parts[target] = part
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(proposal.data[change.path])
                os.fchmod(
                    handle.fileno(),
                    _mode_of(change, saved[target], mask),
                )
        for change in proposal.changes:
            target = top / change.path
            touched.append(target)
            if change.kind == "deleted":
                target.unlink()
            else:
                os.replace(parts[target], target)
                del parts[target]
            done.append(change.path)
    except BaseException as failure:
        failed = _roll_back(parts.values(), touched, saved, made, top)
        if failed:
            raise PiError(
                "the proposal could not be applied, and these files could not be put "
                "back: " + ", ".join(failed)
            ) from failure
        raise
    return [], done


def _roll_back(
    parts: Collection[Path],
    touched: list[Path],
    saved: Mapping[Path, tuple[bytes, int] | None],
    made: list[Path],
    top: Path,
) -> list[str]:
    """Undo a failed `apply`: remove the files that wait to be moved, put every touched file
    back, each in a try of its own, and remove the directories that were made, deepest first.

    Returns:
        list[str]: The names of what could not be put back, made visible.
    """
    failed: list[str] = []
    for part in parts:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            failed.append(shown_name(part.relative_to(top).as_posix()))
    for target in reversed(touched):
        try:
            before = saved[target]
            if before is None:
                target.unlink(missing_ok=True)
            else:
                _restore(target, *before)
        except OSError:
            failed.append(shown_name(target.relative_to(top).as_posix()))
    for directory in reversed(made):
        try:
            directory.rmdir()
        except OSError:
            if directory.exists() and not any(directory.iterdir()):
                failed.append(shown_name(directory.relative_to(top).as_posix()))
    return failed


# --- what the page shows -------------------------------------------------------------------


def describe(
    found: Proposal, root: Path, prefix: str, git_dir: Path
) -> dict[str, object]:
    """The record that the page of the coach shows, made once, when the turn ends.

    The page reads this record and never the copy, so that a request for the page walks
    nothing and discards nothing. The values are plain text and numbers (JSON), with names
    as they are: the page makes them visible when it prints them.

    Returns:
        dict[str, object]: ``digest``, ``count``, ``diff``, ``seen`` (whether a character
        was made visible), ``files`` (path, kind and mode of each change), ``steering``
        (the paths below the project that change what later steps run or check) and
        ``reasons`` (what `refusals` says; empty if the proposal may be applied).
    """
    own = [c.path[len(prefix) :] for c in found.changes if c.path.startswith(prefix)]
    modes = {c.path[len(prefix) :] for c in found.changes if c.mode == _EXECUTABLE}
    return {
        "digest": found.digest,
        "count": found.count,
        "diff": found.diff,
        "seen": found.seen or any(shown_name(c.path) != c.path for c in found.changes),
        "files": [
            {"path": c.path, "kind": c.kind, "mode": c.mode, "binary": c.binary}
            for c in found.changes
        ],
        "steering": steering(own, modes),
        "reasons": refusals(found, root, prefix, git_dir),
    }
