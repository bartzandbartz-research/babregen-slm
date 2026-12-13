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
difference with `difflib` from the bytes. Git runs only in the clone, as ``git ls-tree`` and
``git cat-file`` with an explicit git directory (`babregen_slm.pi.run_git`). `refusals` says
why a proposal must not be applied. `apply` copies exactly the bytes that `collect` read and
hashed, all files or none, and commits nothing. Whoever applies passes the digest that the
person saw, and `apply` is given a proposal that was collected again, so that a proposal that
changed after the page was shown is not applied.
"""

from __future__ import annotations

import hashlib
import os
import stat
import unicodedata
from dataclasses import dataclass, field
from difflib import unified_diff
from pathlib import Path, PurePosixPath

from babregen_slm.pi import PiError, run_git, wipe

__all__ = [
    "FORBIDDEN",
    "MAX_DIFF",
    "MAX_FILE",
    "MAX_FILES",
    "MAX_TOTAL",
    "Change",
    "Proposal",
    "Violation",
    "apply",
    "collect",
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
"""The most files and links that a work tree may hold."""

_SYMLINK, _SUBMODULE = "120000", "160000"
_FILE, _EXECUTABLE = "100644", "100755"
_KIND = {"A": "new", "M": "changed", "D": "deleted"}

_TEXT_SUFFIXES = (
    ".py",
    ".toml",
    ".md",
    ".qmd",
    ".txt",
    ".cfg",
    ".ini",
    ".yml",
    ".yaml",
    ".json",
    ".sh",
)
"""The endings of a name that is read as text: a file with one of them, or with none, that
git or the decoder takes for binary is refused, not shown as binary."""

_STEERING = (
    "regen/agents.toml",
    "pyproject.toml",
    "uv.lock",
    "conftest.py",
    ".gitignore",
    "regen/ui.toml",
    "regen/architecture.toml",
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
        binary (bool): Whether the file is not text (not UTF-8, or holds a NUL): the page
            names it only.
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
            (`visible`); a binary file is named only. Empty if it is too long.
        digest (str): A SHA-256 over the base commit and, for every change, its path, kind,
            mode and the SHA-256 of its bytes, so that it differs if any byte differs.
        data (dict[str, bytes]): The bytes of every new or changed file, as they were read
            once and hashed. `apply` writes these bytes and reads the work tree no more.
        problems (tuple[str, ...]): Why the proposal cannot be applied, found while it was
            read: a file that is too large or looks like text and is not, a link, a path
            that git reads as a git file, a difference that is too long.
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


def steering(paths: list[str]) -> list[str]:
    """The paths among `paths` (below the project) that change what later steps run or
    check: the agents, the dependencies, the tests, every Python file, the files that git
    and the interface read, the architecture and the unit records."""
    found = []
    for path in paths:
        parts = _folded(path)
        joined = "/".join(parts)
        if (
            joined in _STEERING
            or joined.endswith(".py")
            or parts[-1] in (".gitattributes", ".gitmodules", ".gitignore")
            or "tests" in parts[:-1]
            or joined.startswith("regen/units/")
        ):
            found.append(path)
    return found


def _text_name(path: str) -> bool:
    name = PurePosixPath(path).name.lower()
    suffix = PurePosixPath(name).suffix
    return not suffix or suffix in _TEXT_SUFFIXES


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


def remove_worktree(worktree: Path) -> None:
    """Remove the work tree of pi: a plain removal of the directory, however pi left it."""
    wipe(worktree)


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


def _read(path: Path, algorithm: str) -> _Seen:
    """One regular file, read once: its blob id, its SHA-256 and, up to `MAX_FILE`, its bytes."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise Violation(f"{path.name} cannot be read: {exc.strerror}") from exc
    with os.fdopen(descriptor, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            return _Seen("other")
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
            raise Violation(f"{path.name} changed while it was read")
    return _Seen(
        "file",
        _EXECUTABLE if info.st_mode & 0o111 else _FILE,
        total,
        blob.hexdigest(),
        whole.hexdigest(),
        b"".join(kept) if total <= MAX_FILE else None,
    )


def _walk(worktree: Path, algorithm: str) -> dict[str, _Seen]:
    """Every file and link of the work tree, without following a link. A git directory or
    file anywhere is a `Violation`, and so is a tree of more than `MAX_ENTRIES` entries.
    """
    seen: dict[str, _Seen] = {}
    stack = [(worktree, "")]
    while stack:
        directory, rel = stack.pop()
        try:
            with os.scandir(directory) as entries:
                listed = sorted(entries, key=lambda e: e.name)
        except OSError as exc:
            raise Violation(f"a directory cannot be read: {exc.strerror}") from exc
        for entry in listed:
            path = rel + os.fsdecode(entry.name)
            if _is_git(entry.name):
                raise Violation(
                    f"{path} is a git directory or file, and pi must leave none in its work tree"
                )
            info = entry.stat(follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                stack.append((Path(entry.path), path + "/"))
            elif stat.S_ISLNK(info.st_mode):
                seen[path] = _Seen("link", _SYMLINK, target=os.readlink(entry.path))
            elif stat.S_ISREG(info.st_mode):
                seen[path] = _read(Path(entry.path), algorithm)
            else:
                seen[path] = _Seen("other")
            if len(seen) > MAX_ENTRIES:
                raise Violation(f"the work tree holds more than {MAX_ENTRIES} files")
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
        Violation: If the work tree holds a git directory or file or cannot be read.
        PiError: If git cannot read the clone.
    """
    old, algorithm = _tree(git_dir, base, prefix)
    here = _walk(worktree, algorithm)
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
            problems.append(f"{path} is no regular file or link.")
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
            problems.append(f"{path} is larger than {MAX_FILE >> 20} MiB.")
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
    """The problems of the whole: too many files or bytes, a file that looks like text and
    is not, a link, a name that is no UTF-8."""
    problems = []
    if total > MAX_TOTAL:
        problems.append(
            f"The files of the proposal together hold more than {MAX_TOTAL >> 20} MiB."
        )
    for change in changes:
        if change.kind != "deleted" and change.binary and _text_name(change.path):
            problems.append(
                f"{change.path} has the name of a text file and is not valid UTF-8 text "
                "or holds a NUL character, so it cannot be shown. It is refused."
            )
        try:
            change.path.encode("utf-8")
        except UnicodeEncodeError:
            problems.append(f"{change.path!r} is no valid UTF-8 name.")
    return problems


def _difference(
    git_dir: Path,
    changes: list[Change],
    old: dict[str, _Blob],
    data: dict[str, bytes],
    problems: list[str],
) -> tuple[str, int, bool]:
    """The text of the difference of `changes`, made visible, and its length before it was
    dropped for being too long, and whether a character was made visible."""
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
        after = data.get(change.path, b"")
        was = before.get(change.base_id, b"") if change.base_id else b""
        if change.base_id and change.base_id not in before:
            problems.append(
                f"{change.path} is larger than {MAX_FILE >> 20} MiB in the base commit."
            )
            continue
        if change.binary or not _is_text(was):
            out.append(f"Binary file {change.path} {change.kind} (not shown)\n")
            continue
        if change.mode != change.old_mode and change.kind == "changed":
            out.append(f"{change.path}: mode {change.old_mode} to {change.mode}\n")
        out.extend(
            unified_diff(
                _lines(was.decode()),
                _lines(after.decode()),
                f"a/{change.path}" if change.kind != "new" else "/dev/null",
                f"b/{change.path}" if change.kind != "deleted" else "/dev/null",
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


def refusals(proposal: Proposal, root: Path, prefix: str, git_dir: Path) -> list[str]:
    """Why `proposal` must not be applied to the clone, one sentence for each reason.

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
    for change in proposal.changes:
        path = change.path
        shown = visible(path)[0]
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
        target = top / path
        resolved = target.parent.resolve()
        if project not in resolved.parents and resolved != project:
            found.append(f"{shown} resolves to a place outside the project.")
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
        now = (
            _blob_id(target.read_bytes(), proposal.algorithm)
            if target.is_file()
            else ""
        )
        if now != change.base_id:
            found.append(
                f"{shown} changed in the project since the worktree was made, and a change of your own would be lost."
            )
    return found


def apply(
    proposal: Proposal, shown: str, root: Path, prefix: str, git_dir: Path
) -> tuple[list[str], list[str]]:
    """Write the files of `proposal` into the clone, all or none.

    The bytes written are the bytes in `proposal.data`, which `collect` read once and
    hashed: the work tree is not read again.

    Args:
        proposal: What `collect` found now.
        shown: The digest of the proposal that the person saw.
        root: The project root in the clone.
        prefix: The path of the project in its repository, with a trailing slash, or ``""``.
        git_dir: The git directory of the clone.

    Returns:
        tuple[list[str], list[str]]: The reasons for a refusal, in which case nothing was
        written; otherwise an empty list and the paths in the repository that were written
        or deleted.
    """
    if proposal.digest != shown:
        return [
            "The proposal is not the one that the page showed: it changed after that."
        ], []
    if reasons := refusals(proposal, root, prefix, git_dir):
        return reasons, []
    top = _top(root, prefix)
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
                descriptor = os.open(
                    part,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o755 if change.mode == _EXECUTABLE else 0o644,
                )
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(proposal.data[change.path])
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
