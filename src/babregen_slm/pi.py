"""pi, an external coding agent, as the coach's way to propose changes to the files of a project.

pi is a Node program that is not part of this package. It is optional, like the model server:
without it every other page works. This module starts it, talks to it and checks what it did.

pi has no sandbox and no confirmation of its own, and the model that drives it is not trusted.
The boundary is therefore made by the operating system and not by pi:

* pi is started only inside an OS sandbox (`sandbox`, `profile`, `start_line`). On macOS that is
  Apple's ``sandbox-exec``, a tool that Apple has deprecated and still ships. Where there is
  none, pi is not offered at all, and no flag or variable starts it without. `start_line`
  takes the arguments of the profile and writes the profile itself, and `Session.start`
  accepts only the `StartLine` that it made, so no caller can pass a profile as text.
* The profile denies every write except four directories below the state directory of the
  project (the copy of the project that pi works in, its agent directory, its home and its
  temporary directory) and two devices, and it denies deleting, renaming or replacing those
  four directories themselves. It denies reading the data of the files of the clone (its work
  tree and its git directory, with the sealed proposals of a gate, the job logs and the state
  of the interface), of the directory of the approvals and of the secret places of the home
  of the user (`SECRET_PLACES`), and denies the network except the one port of the model
  server on this machine. It denies signals to every process but the process itself and its
  children, the Spotlight, pasteboard and keychain services, and the start of the programs in
  `HELPER_PROGRAMS`.
* That list of programs is a second line and no boundary: an interpreter or a tool that lies
  elsewhere on the disk still starts. The boundaries are the rules for files and the network.
* A second line of checks stays: the tool events of the turn (`tool_violations`) and a
  comparison of the clone before and after the turn (`fingerprint`).

What the sandbox does not do: pi can still read files elsewhere on this machine that are not
denied, for example other projects and another clone of the same study, and it can read the
names and sizes of the files of the project. A process that runs code inside the sandbox can
also read the arguments and the environment of other processes of the same user
(``sysctl kern.procargs2``): four deny rules were tried and none blocked it. The three tools
of pi cannot do this, and the interface passes no secret in its own arguments or environment
to a child (`child_env` keeps five variables and three paths). The profile was tested with stand-ins for pi (a
fake that speaks its protocol and small probe programs), never with pi or Node.

The start line follows the documentation of pi 1.10.0.
"""

from __future__ import annotations

import errno
import hashlib
import io
import json
import os
import pwd
import queue
import re
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Self
from urllib.parse import unquote, urlsplit

from babregen_slm.lmstudio import DEFAULT_CONTEXT_LENGTH

__all__ = [
    "HELPER_PROGRAMS",
    "ISOLATION",
    "MAX_LINE",
    "MESSAGE_TYPES",
    "MODEL_ID",
    "NO_SANDBOX",
    "PROVIDER",
    "SANDBOX_EXEC",
    "SECRET_PLACES",
    "SYSTEM_PROMPT",
    "TOOLS",
    "Fingerprint",
    "PiError",
    "Prepared",
    "ProtocolError",
    "Refused",
    "Session",
    "StartLine",
    "ToolCall",
    "Turn",
    "child_env",
    "find",
    "fingerprint",
    "guards",
    "local_endpoint",
    "prepare",
    "profile",
    "record_process",
    "recover",
    "run_git",
    "sandbox",
    "send",
    "shown_name",
    "start_line",
    "tool_violations",
    "wipe",
]

EXECUTABLE = "pi"
"""The name of the program that is looked up on ``PATH``."""

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
"""The sandbox of macOS. pi is started as ``sandbox-exec -p <profile> pi ...`` and in no
other way."""

NO_SANDBOX = (
    "Proposals through pi need the sandbox of macOS for now, and this system has none."
)
"""The sentence that says why pi is not offered where `sandbox` is ``"none"``."""

PROVIDER = "lmstudio"
"""The provider of ``models.json`` that the start line names."""

MODEL_ID = re.compile(r"[A-Za-z0-9._:-]+")
"""The identifiers of a model that pi takes: it reads ``provider/id``, so a ``/`` is refused."""

TOOLS = ("read", "write", "edit")
"""The tools that pi gets: it reads files and proposes changes to them, and runs nothing."""

ISOLATION = (
    "--no-extensions",
    "--no-mcp",
    "--no-skills",
    "--no-prompt-templates",
    "--no-context-files",
    "--no-approve",
    "--no-session",
    "--offline",
)
"""The flags that switch off everything of pi that reaches beyond the three tools: extensions,
MCP servers, skills, prompt templates, context files, the trust of project files, the session
file and the network (documentation of pi, ``docs/cli.md``)."""

MESSAGE_TYPES = ("prompt", "abort")
"""The only types of message that `send` writes to pi."""

_KEYS = {"prompt": {"id", "type", "message"}, "abort": {"id", "type"}}

MAX_LINE = 1 << 20
"""The most bytes of one line of pi that is read; a longer line ends the session."""

MAX_TEXT = 200_000
"""The most characters of the answer of the model that a turn keeps."""

MAX_STDERR = 1 << 20
"""The most bytes of the standard error of pi that are kept in ``stderr.log``."""

QUEUE_LINES = 256
"""The most lines of pi that wait to be read; pi is held back by a full pipe beyond that."""

SETTLE_SECONDS = 10.0
"""How long a turn waits for ``agent_settled`` after ``agent_end``."""

GRACE_SECONDS = 1.0
"""How long a stop waits for the group of pi to end after it closed the standard input, and
again after the terminate signal, before the next signal."""

SYSTEM_PROMPT = """\
You propose changes to the files of the project that you can see. You can read, write and
edit files in the directory you work in, and you can run nothing: you have no shell and no
test runner.

Rules:
1. Change only what the request asks for, and say in a few sentences what you changed and why.
2. Do not touch the directories regen/runs/ and regen/decisions/. The records of a study are
   written by the command line tool babregen, never by you.
3. Your changes are a proposal. A person reads the difference and decides whether it is
   applied to the project. Nothing you write is committed.
4. If the request needs a command to be run, say which command, and do not try to run it.
"""
"""The fixed system prompt of pi."""

_ENV_KEPT = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM")
"""The variables of the environment of the server that pi inherits; nothing else is passed."""

_PATH_KEYS = ("path", "file_path", "filePath", "file")
"""The names under which the arguments of a tool event carry the path of a file."""

_LOCAL_HOSTS = {"localhost": "127.0.0.1", "127.0.0.1": "127.0.0.1", "::1": "[::1]"}
"""The hosts that are this machine, and how ``models.json`` writes them: as an address, so
that pi looks no name up."""


SECRET_PLACES = (
    ".ssh", ".aws", ".gnupg", ".config", ".netrc", "Library/Keychains",
    "Library/Cookies", "Library/Application Support", ".pypirc", ".npmrc", ".docker",
    ".kube", ".lmstudio", ".zsh_history", ".bash_history", ".gitconfig",
    ".git-credentials", ".zshrc", ".zprofile", ".zshenv", ".bash_profile", ".bashrc",
    ".profile", ".cache", ".cargo", ".pi", ".azure", ".oci", ".vault-token",
    ".terraform.d", ".gem", ".m2", ".gradle", ".local/share", "Library/Mail",
    "Library/Messages", "Library/Safari", "Library/Preferences", "Documents", "Desktop",
    "Downloads", "sciebo",
)  # fmt: skip
"""The places below the home of the user whose data pi may not read, as the profile writes
them. The agent directory of pi is in the state directory, and the model server is reached
over the network, so pi needs none of them. This is a second line behind the rule that pi
reads nothing of the clone: it keeps a pi that is led astray from the first files that a
person would think of."""

HELPER_PROGRAMS = (
    "/usr/bin/osascript", "/usr/bin/open", "/usr/bin/security", "/usr/bin/pbcopy",
    "/usr/bin/pbpaste", "/usr/bin/mdfind", "/usr/bin/mdls", "/usr/bin/sqlite3",
    "/usr/bin/ssh", "/usr/bin/scp", "/usr/bin/curl", "/usr/bin/nc", "/usr/bin/git",
    "/bin/launchctl", "/usr/bin/crontab", "/usr/bin/at", "/usr/bin/defaults",
    "/usr/bin/killall", "/bin/kill", "/usr/bin/pkill", "/usr/bin/sudo", "/usr/bin/su",
    "/usr/bin/login", "/usr/bin/screen", "/usr/bin/tmux", "/usr/bin/python3",
    "/usr/bin/perl", "/usr/bin/ruby", "/bin/sh", "/bin/bash", "/bin/zsh", "/bin/csh",
    "/bin/tcsh", "/bin/ksh", "/bin/dash",
)  # fmt: skip
"""The programs that the profile forbids to start, by their path. The obvious helpers of an
escape: shells, interpreters of the system, the clipboard, Spotlight, the keychain,
AppleScript, remote shells and the tools that send signals or schedule work. The list is a
second line and no boundary: a program of the same kind that lies elsewhere, for example a
Python of a package manager, still starts. Node and ``/usr/bin/env``, which pi needs, are not
on it."""

_MACH_DENIED = (
    '(deny mach-lookup (global-name-prefix "com.apple.metadata"))',
    '(deny mach-lookup (global-name "com.apple.pasteboard.1"))',
    (
        '(deny mach-lookup (global-name "com.apple.SecurityServer") '
        '(global-name "com.apple.secd") (global-name "com.apple.securityd"))'
    ),
)
"""The services that the profile hides: Spotlight (a search of the content of files that the
sandbox hides), the pasteboard and the keychain daemons. Found by probing ``mdfind``,
``pbpaste`` and ``security`` in ``sandbox-exec``. No service that a TCP client of this machine
needs is among them."""


class PiError(Exception):
    """Something about pi that a person has to be told."""


class ProtocolError(PiError):
    """A message that must not be sent, or a line of pi that is no record of the protocol."""


class Refused(PiError):
    """A value that must not become part of the start line."""


def find() -> str | None:
    """The path of ``pi`` on ``PATH``, or ``None``. pi is never started to ask for a version."""
    return shutil.which(EXECUTABLE)


def sandbox() -> str:
    """The sandbox of this system: ``"sandbox-exec"`` on macOS if the tool is there, else
    ``"none"``. Nothing else switches pi between a sandbox and none."""
    if sys.platform == "darwin" and os.access(SANDBOX_EXEC, os.X_OK):
        return "sandbox-exec"
    return "none"


def _word(name: str, value: str) -> str:
    if not value or value.startswith("-") or any(c in value for c in "\0\r\n"):
        raise Refused(
            f"{name} {value!r} is empty, begins with a dash or holds a line end"
        )
    return value


def _model(value: str) -> str:
    if MODEL_ID.fullmatch(value) is None or value.startswith("-"):
        raise Refused(
            f"the model {value!r} cannot be given to pi: pi reads a model as provider/id, "
            "so an identifier takes letters, digits and the signs . _ : - and no slash"
        )
    return value


def _path(name: str, value: Path) -> str:
    text = str(value)
    if not value.is_absolute():
        raise Refused(f"{name} {text!r} is not an absolute path")
    return _word(name, text)


def local_endpoint(endpoint: str) -> tuple[str, int]:
    """The base URL that pi gets, and the port, of a model server on this machine.

    The host is written as an address (``127.0.0.1``), so that pi looks no name up and the
    sandbox needs no rule for the resolver.

    Raises:
        Refused: If the endpoint is not this machine (``localhost``, ``127.0.0.1``, ``::1``)
            or names no usable port.
    """
    text = endpoint if "://" in endpoint else f"http://{endpoint}"
    try:
        parts = urlsplit(text)
        host, port = (parts.hostname or "").lower(), parts.port
    except ValueError as exc:
        raise Refused(f"the endpoint {endpoint!r} is not an address: {exc}") from exc
    if parts.scheme not in ("http", "https") or host not in _LOCAL_HOSTS:
        raise Refused(
            f"the model server at {endpoint} is not on this machine, and pi works only "
            "with a model server on localhost, 127.0.0.1 or ::1"
        )
    port = port or (443 if parts.scheme == "https" else 80)
    path = parts.path.rstrip("/")
    path = path if path.endswith("/v1") else path + "/v1"
    return f"{parts.scheme}://{_LOCAL_HOSTS[host]}:{port}{path}", port


def shown_name(name: str) -> str:
    """`name` of a file or a path, for a sentence, a header, a list, a notice or a log: every
    control character (a newline, a return and a tab among them), every format character (the
    signs of direction and the spaces of no width), the line and paragraph separators and
    every lone surrogate written as ``\\uXXXX`` (``\\UXXXXXXXX`` above ``U+FFFF``).

    The name of a file that pi made is text of pi. This function is the one way in which it is
    printed anywhere but in the body of a difference.
    """
    out = []
    for char in name:
        if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp"):
            code = ord(char)
            out.append(f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}")
        else:
            out.append(char)
    return "".join(out)


def _quoted(path: Path | str) -> str:
    """`path` as a string of the profile, in its resolved form (``/private/tmp``, not
    ``/tmp``). A path that holds a quote, a backslash or a control character is refused, not
    escaped."""
    _plain_text(str(path))  # before the system is asked about it
    resolved = os.path.realpath(path)
    _plain_text(resolved)
    return f'"{resolved}"'


def _plain_text(text: str) -> None:
    if not text.startswith("/") or any(
        c in '"\\' or unicodedata.category(c) == "Cc" for c in text
    ):
        raise Refused(
            f"the path {text!r} holds a quote, a backslash or a control character and "
            "cannot be written into the profile of the sandbox"
        )


def _real_home() -> Path:
    """The home directory of the account that runs this interface, from the account database
    and not from ``HOME``, which is the home of pi in the environment of a child."""
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def _kept(places: Sequence[str], keep: Sequence[Path]) -> list[str]:
    """The rules that let a program of pi be read although it lies in a secret place: pi or
    Node installed below the home (nvm, ``~/.npm-global``). For a path inside a secret place
    this is the first directory below that place (``~/.config/npm``), or the file itself if it
    stands directly in it. Nothing is written for a path that is not inside one."""
    rules: list[str] = []
    for program in keep:
        real = os.path.realpath(program)
        for place in places:
            if not real.startswith(place + os.sep):
                continue
            parts = Path(real).relative_to(place).parts
            if len(parts) > 1 or os.path.isdir(real):
                rule = (
                    f"(allow file-read-data (subpath {_quoted(Path(place, parts[0]))}))"
                )
            else:
                rule = f"(allow file-read-data (literal {_quoted(real)}))"
            if rule not in rules:
                rules.append(rule)
    return rules


def profile(
    base: Path,
    hidden: Sequence[Path],
    approvals: Path,
    port: int,
    home: Path | None = None,
    keep: Sequence[Path] = (),
) -> str:
    """The profile of the sandbox of pi (``sandbox-exec -p``), made from resolved paths.

    The rules, in the order in which they are written (a later rule wins):

    1. everything is allowed, then every write is denied;
    2. the data of every file below each of `hidden` is not readable (the work tree of the
       clone, its git directory with the state of the interface);
    3. the directory of the approvals is neither readable nor writable, also if it does not
       exist yet;
    4. the data of every place in `SECRET_PLACES` below the real home of the user is not
       readable, except the program of pi or Node that lies in one of them (`keep`);
    5. every network access is denied, except a connection to `port` on this machine;
    6. signals are denied, except to the process itself and its children;
    7. the services of Spotlight, the pasteboard and the keychain are denied, and so is the
       start of every program in `HELPER_PROGRAMS`. That list is a second line and no
       boundary: a program of the same kind elsewhere on the disk still starts;
    8. last, the writes to ``/dev/null`` and a device that every process opens, and reading
       and writing below the four directories of pi: ``worktree``, ``agent``, ``home`` and
       ``tmp`` of `base`, and then the denial to delete, rename or replace those four
       directories themselves, so that a program inside cannot swap one for a link.

    Only the data of files is hidden, and not their metadata: a program that resolves a
    path looks at every directory above it, and a Node program that cannot would not start.
    Names in a hidden directory cannot be listed, and a file cannot be opened.

    Args:
        base: ``<state directory>/pi``.
        hidden: The directories of the clone that pi must not read: its top-level work tree
            and its git directories.
        approvals: The directory of the file of the approvals of agents.
        port: The port of the model server.
        home: The home directory whose secret places are hidden; the home of the account
            that runs this interface if ``None``, and never the home of pi.
        keep: The paths of the programs that pi runs (pi, Node). One that lies in a secret
            place stays readable, with the first directory below that place.

    Raises:
        Refused: If a path holds a quote, a backslash or a control character, or the
            directory of the approvals overlaps a directory of pi.
    """
    for path in (base, approvals, *hidden):
        _plain_text(str(path))
    top = os.path.realpath(base)
    allowed = [os.path.join(top, name) for name in ("worktree", "agent", "home", "tmp")]
    secret = os.path.realpath(approvals)
    for place in allowed:
        if (
            place == secret
            or place.startswith(secret + os.sep)
            or secret.startswith(place + os.sep)
        ):
            raise Refused("the directory of the approvals overlaps a directory of pi")
    if not isinstance(port, int) or not 0 < port < 65536:
        raise Refused(f"{port!r} is not a port")
    house = os.path.realpath(home if home is not None else _real_home())
    places = [os.path.join(house, name) for name in SECRET_PLACES]
    lines = ["(version 1)", "(allow default)", "(deny file-write*)"]
    lines += [f"(deny file-read-data (subpath {_quoted(path)}))" for path in hidden]
    lines += [f"(deny file-read* file-write* (subpath {_quoted(secret)}))"]
    lines += [f"(deny file-read-data (subpath {_quoted(place)}))" for place in places]
    lines += _kept(places, keep)
    lines += [
        "(deny network*)",
        f'(allow network-outbound (remote ip "localhost:{port}"))',
        "(deny signal)",
        "(allow signal (target self) (target children))",
        *_MACH_DENIED,
        "(deny process-exec "
        + " ".join(f'(literal "{x}")' for x in HELPER_PROGRAMS)
        + ")",
        '(allow file-write* (literal "/dev/null") (literal "/dev/dtracehelper"))',
    ]
    lines += [
        f"(allow file-read-data file-write* (subpath {_quoted(place)}))"
        for place in allowed
    ]
    nodes = " ".join(f"(literal {_quoted(place)})" for place in allowed)
    lines.append(f"(deny file-write-unlink file-write-create file-write-flags {nodes})")
    return "\n".join(lines) + "\n"


_SEAL = object()


class StartLine(tuple[str, ...]):
    """The command line of pi inside the sandbox, as `start_line` makes it: an immutable
    sequence of words. `Session.start` accepts nothing else, so that no caller can hand it a
    profile as text. Made only by `start_line`."""

    __slots__ = ()

    def __new__(cls, words: Sequence[str], seal: object) -> Self:
        if seal is not _SEAL:
            raise Refused("a start line is made by start_line only")
        return super().__new__(cls, words)


def start_line(
    executable: str,
    agent_dir: Path,
    model: str,
    system_prompt: Path,
    base: Path,
    hidden: Sequence[Path],
    approvals: Path,
    port: int,
    home: Path | None = None,
    keep: Sequence[Path] = (),
) -> StartLine:
    """The command line that starts pi in the mode of the protocol, inside the sandbox.

    This is the only function that makes the command line of pi, and its result always begins
    with the sandbox: where there is none, it raises. It makes the profile itself from the
    arguments of `profile` and takes no profile as text, so that the profile is always the
    one that `profile` writes.

    Args:
        executable: The absolute path of ``pi`` (`find`).
        agent_dir: The agent directory below the state directory, never ``~/.pi``.
        model: The identifier of the model, as ``models.json`` of the agent directory names it.
        system_prompt: The file with the system prompt.
        base, hidden, approvals, port, home, keep: The arguments of `profile`.

    Raises:
        Refused: If there is no sandbox on this system, `profile` refuses an argument, a path
            is not absolute, or a word is empty, begins with ``-``, holds a line end or is no
            model identifier: it would be read as an option.
    """
    if sandbox() == "none":
        raise Refused(NO_SANDBOX)
    rules = profile(base, hidden, approvals, port, home, keep)
    tools = ",".join(TOOLS)
    if "bash" in tools.split(","):  # a defect of TOOLS must never reach pi
        raise Refused("the tools of pi never include the shell")
    return StartLine(
        [
            SANDBOX_EXEC, "-p", rules,
            _path("the executable", Path(executable)),
            "--agent-dir", _path("the agent directory", agent_dir),
            "--mode", "rpc",
            "--tools", tools,
            *ISOLATION,
            "--provider", PROVIDER,
            "--model", _model(model),
            "--system-prompt", _path("the system prompt", system_prompt),
        ],
        _SEAL,
    )  # fmt: skip


def child_env(agent_dir: Path, home: Path, tmp: Path) -> dict[str, str]:
    """The environment of pi: a few variables of the server (`_ENV_KEPT`, none of them a
    secret), the agent directory, a home directory and a temporary directory of its own, so
    that nothing of the real home of the user is looked up and nothing is written outside the
    four directories of the sandbox. No other variable of the server is passed, because a
    process in the sandbox can read the environment of its siblings."""
    kept = {k: os.environ[k] for k in _ENV_KEPT if k in os.environ}
    return {
        **kept,
        "HOME": str(home),
        "PI_CODING_AGENT_DIR": str(agent_dir),
        "TMPDIR": str(tmp),
    }


@dataclass(frozen=True)
class Prepared:
    """What `prepare` made below ``<state directory>/pi``.

    Attributes:
        agent (Path): The agent directory, with ``models.json`` and the system prompt.
        prompt (Path): The file of the system prompt, in the agent directory.
        home (Path): The home directory of pi.
        tmp (Path): The temporary directory of pi.
    """

    agent: Path
    prompt: Path
    home: Path
    tmp: Path


def _open_directory(name: str | Path, dir_fd: int | None = None) -> int:
    """A descriptor of the directory `name`, which is refused if it is a link."""
    return os.open(
        name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd
    )


def _unlock(name: str | Path, dir_fd: int | None = None) -> None:
    """Give the owner every right on the directory `name`, without following a link."""
    try:
        os.chmod(name, 0o700, dir_fd=dir_fd, follow_symlinks=False)
    except NotImplementedError:  # a system that cannot change the mode of a link
        os.chmod(name, 0o700, dir_fd=dir_fd)


def _empty(path: Path) -> list[str]:
    """Remove everything below the directory `path`, and return what could not be removed.

    The tree is walked through directory descriptors only, one directory open at a time, so
    that a path of any length works, a link is removed and never entered, and a directory
    that was swapped for something else while it was removed is noticed. A directory with no
    permission gets one before it is entered.

    Raises:
        OSError: If the tree changed in a way that makes the walk unsafe.
    """
    stuck: list[str] = []
    _unlock(path)
    here = _open_directory(path)
    try:
        info = os.fstat(here)
        who = (info.st_dev, info.st_ino)
        names = os.listdir(here)
        trail: list[tuple[str, tuple[int, int], list[str]]] = []

        def shown(name: str) -> str:
            return "/".join([*(t[0] for t in trail), name])

        while True:
            while names:
                name = names.pop()
                try:
                    found = os.stat(name, dir_fd=here, follow_symlinks=False)
                    if not stat.S_ISDIR(found.st_mode):
                        os.unlink(name, dir_fd=here)
                        continue
                    _unlock(name, here)
                    inner = _open_directory(name, here)
                    seen = os.fstat(inner)
                    if (seen.st_dev, seen.st_ino) != (found.st_dev, found.st_ino):
                        os.close(inner)
                        raise OSError(errno.EBUSY, "changed while it was removed")
                    trail.append((name, who, names))
                    os.close(here)
                    here, who = inner, (seen.st_dev, seen.st_ino)
                    names = os.listdir(here)
                except OSError as exc:
                    stuck.append(f"{shown(name)} ({exc.strerror})")
            if not trail:
                return stuck
            name, above, names = trail.pop()
            parent = _open_directory("..", here)
            seen = os.fstat(parent)
            if (seen.st_dev, seen.st_ino) != above:
                os.close(parent)
                raise OSError(errno.EBUSY, "a directory changed while it was removed")
            os.close(here)
            here, who = parent, above
            try:
                os.rmdir(name, dir_fd=here)
            except OSError as exc:
                if exc.errno != errno.ENOTEMPTY:  # else something below is reported
                    stuck.append(f"{shown(name)} ({exc.strerror})")
    finally:
        os.close(here)


def wipe(path: Path) -> None:
    """Remove what lies at `path`: a link or a file as such, a directory with its content,
    also if a program made parts of it unreadable or built it deeper than a path can be
    named.

    A link is never followed, at the top or inside. What cannot be removed (a file with an
    immutable flag, for example) is reported by its path, and the rest is removed.

    Raises:
        PiError: If something cannot be removed, naming up to five paths.
    """
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise PiError(f"{path} cannot be removed: {exc.strerror}") from exc
    try:
        if not stat.S_ISDIR(info.st_mode):
            os.unlink(path)
            return
        stuck = _empty(path)
        if not stuck:
            os.rmdir(path)
    except OSError as exc:
        raise PiError(f"{path} cannot be removed: {exc.strerror}") from exc
    if stuck:
        named = ", ".join(shown_name(x) for x in stuck[:5])
        more = f" and {len(stuck) - 5} more" if len(stuck) > 5 else ""
        raise PiError(f"{path} cannot be removed completely, left: {named}{more}")


def prepare(
    base: Path, endpoint: str, model: str, context_window: int | None
) -> Prepared:
    """Make the agent directory, the home and the temporary directory new, and write what pi
    reads there.

    The three directories are removed first and made again, so that nothing that pi left
    (a ``settings.json``, a cache) reaches the next turn. Each is checked to be the expected
    name below `base` and not a link. Writes ``models.json`` from the endpoint of the model
    server and the model of the plan, and the system prompt. Nothing is written outside
    `base`.

    Args:
        base: ``<state directory>/pi``.
        endpoint: The address of the model server, as ``machine.toml`` names it.
        model: The model identifier of ``[plan.generator]``.
        context_window: The context length of the plan, or ``None`` for
            `babregen_slm.lmstudio.DEFAULT_CONTEXT_LENGTH`.

    Raises:
        Refused: If the model is no identifier that pi takes, or the endpoint is not this
            machine.
    """
    _model(model)
    url, _ = local_endpoint(endpoint)
    if base.is_symlink():
        raise Refused(f"{base} is a link")
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    made = {}
    for name in ("agent", "home", "tmp"):
        directory = base / name
        if directory.parent != base or directory.name != name:
            raise Refused(f"{directory} is not the {name} directory of pi")
        wipe(directory)
        directory.mkdir(mode=0o700)
        if not stat.S_ISDIR(os.lstat(directory).st_mode):
            raise Refused(f"{directory} is not a directory that was made for pi")
        made[name] = directory
    models = {
        "providers": {
            PROVIDER: {
                "baseUrl": url,
                "api": "openai-completions",
                "apiKey": "lmstudio",
                "models": [
                    {
                        "id": model,
                        "contextWindow": context_window or DEFAULT_CONTEXT_LENGTH,
                        "maxTokens": 8192,
                    }
                ],
            }
        }
    }
    (made["agent"] / "models.json").write_text(
        json.dumps(models, indent=2) + "\n", "utf-8"
    )
    prompt = made["agent"] / "system-prompt.md"
    prompt.write_text(SYSTEM_PROMPT, encoding="utf-8")
    return Prepared(made["agent"], prompt, made["home"], made["tmp"])


def send(stream: IO[bytes], message: Mapping[str, Any]) -> None:
    """Write one record to the standard input of pi: the only function that does.

    Only the types in `MESSAGE_TYPES` are accepted, each with the keys that it needs. pi
    knows other commands, among them one that runs a shell command. They are refused here
    and nowhere else is a record written.

    Raises:
        ProtocolError: If the type is not allowed, a key is not, or the text is not a string.
    """
    kind = message.get("type")
    if not isinstance(kind, str) or kind not in MESSAGE_TYPES:
        raise ProtocolError(f"the message type {kind!r} is never sent to pi")
    if not set(message) <= _KEYS[kind]:
        raise ProtocolError(f"a message of type {kind} has keys that it must not have")
    if kind == "prompt" and not (
        isinstance(message.get("message"), str) and message["message"]
    ):
        raise ProtocolError("a prompt holds one text")
    stream.write(json.dumps(dict(message)).encode("utf-8") + b"\n")
    stream.flush()


@dataclass(frozen=True)
class ToolCall:
    """One tool event of a turn, as it is logged: the name and the paths of its arguments."""

    name: str
    paths: tuple[str, ...] = ()


@dataclass
class Turn:
    """What one prompt to pi led to.

    Attributes:
        text (str): What the model said.
        tools (list[ToolCall]): The tool events, in order.
        end (str): How it ended: ``settled``, ``timeout``, ``exited``, ``stopped``,
            ``invalid`` (a line that is no record), ``too long``, ``refused`` (pi refused
            the prompt) or ``violation`` (a tool that is not allowed, or a write outside the
            worktree).
        detail (str): A sentence for the end, if it is not ``settled``.
    """

    text: str = ""
    tools: list[ToolCall] = field(default_factory=list)
    end: str = ""
    detail: str = ""


def _paths(args: object) -> tuple[str, ...]:
    if not isinstance(args, dict):
        return ()
    return tuple(v for k in _PATH_KEYS if isinstance(v := args.get(k), str))


_UNICODE_SPACES = re.compile("[  -   　]")
"""The spaces that pi turns into a plain space (``UNICODE_SPACES`` of ``utils/paths.js``)."""


def _pi_path(name: str) -> str:
    """The path as pi's tools read it: ``normalizePath`` of ``dist/utils/paths.js`` with
    ``normalizeUnicodeSpaces`` and ``stripAtPrefix``, in its order: Unicode spaces become a
    space, one leading ``@`` goes, then ``~`` and ``~/`` name the home of pi and
    ``file://`` is turned into the path of the URL. The home of pi is never inside the
    worktree, so ``~`` is left as it is here and judged by the caller."""
    text = _UNICODE_SPACES.sub(" ", name)
    text = text.removeprefix("@")
    if text == "~" or text.startswith("~/"):
        return text
    if text.startswith("file://"):
        return unquote(urlsplit(text).path)
    return text


def _path_violation(name: str, cwd: Path, top: str) -> bool:
    """Whether the tool path `name` leaves the worktree `top` or cannot be judged."""
    if any(unicodedata.category(c) == "Cc" for c in name):
        return True
    text = _pi_path(name)
    if "://" in name or "://" in text or text.startswith("@"):
        return True
    if text == "~" or text.startswith("~/"):
        return True
    where = os.path.realpath(os.path.join(cwd, text))
    return where != top and not where.startswith(top + os.sep)


def tool_violations(calls: list[ToolCall], cwd: Path, worktree: Path) -> list[str]:
    """What in the tool events breaks the rules: a tool that is not in `TOOLS`, a ``write`` or
    ``edit`` that names no path, a path that resolves outside `worktree` after pi's own
    normalisation (`_pi_path`), or a path that cannot be judged: one with a control
    character, a ``://`` or a ``@`` that is left after the one that pi strips.

    This is the second line. The sandbox forbids a write outside the worktree before it
    happens. A ``read`` is logged and not judged: it may name any path that the sandbox
    leaves readable.

    Args:
        calls: The events of the turn.
        cwd: The working directory of pi, inside `worktree`; a relative path is taken from it.
        worktree: The worktree of the session.

    Returns:
        list[str]: One sentence for each break; empty if there is none.
    """
    top = os.path.realpath(worktree)
    found = []
    for call in calls:
        if call.name not in TOOLS:
            found.append(f"the tool {call.name!r} is not one of {', '.join(TOOLS)}")
            continue
        if call.name == "read":
            continue
        if not call.paths:
            found.append(f"a {call.name} names no path that could be checked")
        for name in call.paths:
            if _path_violation(name, cwd, top):
                found.append(
                    f"a {call.name} names {shown_name(name)}, outside the worktree or in a form that cannot be judged"
                )
    return found


class Session:
    """One running pi: a child of the server that is talked to line by line.

    Start it with `Session.start`. `run_turn` sends one prompt and collects what comes back.
    `stop` ends it and is safe to call from any thread and more than once: every caller
    returns only when pi and its process group are gone.
    """

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        release: Callable[[subprocess.Popen[bytes]], None],
        log: Path | None,
    ) -> None:
        self.process = process
        self.reason = ""
        self._release = release
        self._lines: queue.Queue[bytes | None] = queue.Queue(QUEUE_LINES)
        self._note = threading.Lock()
        self._stop = threading.Lock()
        self._done = False
        self._closing = False
        self._reader = threading.Thread(
            target=self._read, daemon=True, name="pi-reader"
        )
        self._errors = threading.Thread(
            target=self._drain, args=(log,), daemon=True, name="pi-stderr"
        )
        self._reader.start()
        self._errors.start()

    @classmethod
    def start(
        cls,
        spawn: Callable[..., subprocess.Popen[bytes]],
        argv: StartLine,
        cwd: Path,
        env: Mapping[str, str],
        log: Path | None,
        release: Callable[[subprocess.Popen[bytes]], None],
    ) -> Session:
        """Start `argv` through `spawn` (the one of the runner of the server, which registers
        the child so that the server leaves none behind).

        The standard error of pi is read by the session and kept in `log`, which never grows
        beyond `MAX_STDERR` bytes; with no `log` it is dropped.

        Raises:
            Refused: If `argv` is not what `start_line` made (a list, a tuple or a copy of
                one that was changed is not), or there is no sandbox on this system.
        """
        if sandbox() == "none" or not isinstance(argv, StartLine):
            raise Refused("pi is started only inside the sandbox")
        return cls(spawn(list(argv), cwd, env, subprocess.PIPE), release, log)

    def _put(self, item: bytes | None) -> None:
        """Queue a line; a full queue holds pi back until the turn reads, or the session
        closes."""
        while not self._closing:
            try:
                self._lines.put(item, timeout=0.2)
                return
            except queue.Full:
                continue

    def _read(self) -> None:
        stream = self.process.stdout
        assert stream is not None
        try:
            while True:
                line = stream.readline(MAX_LINE + 1)
                self._put(line or None)
                if not line or len(line) > MAX_LINE:
                    return
        except (OSError, ValueError):
            self._put(None)

    def _drain(self, log: Path | None) -> None:
        """Read the standard error until it ends and keep the first `MAX_STDERR` bytes."""
        stream = self.process.stderr
        # `Popen` with the default buffer size opens a pipe as a `BufferedReader`.
        assert isinstance(stream, io.BufferedReader)
        handle = None
        kept = 0
        try:
            if log is not None:
                handle = log.open("ab")
                kept = handle.tell()
            # `read1` returns what is there, so the log fills while pi runs. `read` would
            # wait for a full block or the end of pi.
            while chunk := stream.read1(1 << 16):
                if handle is not None and kept < MAX_STDERR:
                    part = chunk[: MAX_STDERR - kept]
                    handle.write(part)
                    handle.flush()
                    kept += len(part)
        except (OSError, ValueError):
            pass
        finally:
            if handle is not None:
                handle.close()

    def _next(self, deadline: float) -> dict[str, Any] | None:
        """The next record, or ``None`` at the end of the output or after the deadline.

        Raises:
            ProtocolError: For a line that is too long or that is no JSON object.
        """
        try:
            line = self._lines.get(timeout=max(0.0, deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError from None
        if line is None:
            return None
        if len(line) > MAX_LINE:
            raise ProtocolError("too long")
        try:
            record = json.loads(line.rstrip(b"\r\n").decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise ProtocolError("invalid") from None
        if not isinstance(record, dict):
            raise ProtocolError("invalid")
        return record

    def run_turn(self, prompt: str, timeout: float, cwd: Path, worktree: Path) -> Turn:
        """Send `prompt` and read until pi has settled, ends, or breaks a rule.

        Args:
            prompt: The text of the person.
            timeout: Seconds for the whole turn.
            cwd: The working directory of pi.
            worktree: The worktree, for the check of the write paths.

        Returns:
            Turn: Never raises for what pi does; the end says what happened.
        """
        turn = Turn()
        deadline = time.monotonic() + timeout
        stdin = self.process.stdin
        assert stdin is not None
        try:
            send(stdin, {"id": "turn", "type": "prompt", "message": prompt})
        except (OSError, ValueError):
            turn.end, turn.detail = "exited", "pi was gone before it got the prompt"
            return turn
        ended = 0.0
        while True:
            try:
                record = self._next(
                    min(deadline, ended + SETTLE_SECONDS) if ended else deadline
                )
            except TimeoutError:
                if ended:
                    turn.end = "settled"
                    return turn
                turn.end, turn.detail = (
                    "timeout",
                    f"no end of the turn after {timeout:g} seconds",
                )
                return turn
            except ProtocolError as exc:
                turn.end = str(exc)
                turn.detail = (
                    f"a line of pi is longer than {MAX_LINE} bytes"
                    if turn.end == "too long"
                    else "pi wrote a line that is no record of the protocol"
                )
                return turn
            if record is None:
                turn.end = "stopped" if self.reason else "exited"
                turn.detail = self.reason or "pi ended before the turn was over"
                return turn
            kind = record.get("type")
            if kind == "response" and record.get("success") is False:
                turn.end, turn.detail = (
                    "refused",
                    f"pi refused the prompt: {record.get('error', '')}"[:300],
                )
                return turn
            if kind == "message_update":
                update = record.get("assistantMessageEvent")
                if isinstance(update, dict) and update.get("type") == "text_delta":
                    delta = update.get("delta")
                    if isinstance(delta, str) and len(turn.text) < MAX_TEXT:
                        turn.text += delta[: MAX_TEXT - len(turn.text)]
            elif kind == "tool_execution_start":
                name = record.get("toolName")
                turn.tools.append(
                    ToolCall(
                        name if isinstance(name, str) else "?",
                        _paths(record.get("args")),
                    )
                )
                if found := tool_violations(turn.tools[-1:], cwd, worktree):
                    turn.end, turn.detail = "violation", found[0]
                    return turn
            elif kind == "agent_end" and not record.get("willRetry"):
                ended = time.monotonic()
            elif kind == "agent_settled":
                turn.end = "settled"
                return turn

    def stop(self, reason: str = "") -> None:
        """End pi: abort the work, close its input, wait for its process group to end, ask it
        to end and kill it if it does not.

        Safe to call from any thread and again: the first caller does the work and every
        other caller waits for it, so that a caller that returns knows that pi is gone.
        """
        with self._note:
            self.reason = self.reason or reason
        with self._stop:
            if self._done:
                return
            try:
                self._end()
            finally:
                self._done = True

    def _end(self) -> None:
        process = self.process
        group = process.pid
        try:
            if process.poll() is None and process.stdin is not None:
                try:
                    send(process.stdin, {"type": "abort"})
                except (OSError, ValueError):
                    pass
            if process.stdin is not None:
                try:
                    process.stdin.close()
                except (OSError, ValueError):
                    pass
            if not self._gone(group, GRACE_SECONDS):
                _signal_group(group, signal.SIGTERM)
                if not self._gone(group, GRACE_SECONDS):
                    _signal_group(group, signal.SIGKILL)
                    self._gone(group, max(5 * GRACE_SECONDS, 5.0))
            process.wait()
        finally:
            self._closing = True
            self._release(process)
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()
            self._reader.join(GRACE_SECONDS)
            self._errors.join(GRACE_SECONDS)

    def _gone(self, group: int, seconds: float) -> bool:
        """Wait up to `seconds` until pi has ended and its process group has no member."""
        end = time.monotonic() + seconds
        while True:
            self.process.poll()  # reaps the leader, so that it is no zombie of the group
            try:
                os.killpg(group, 0)
            except (ProcessLookupError, PermissionError):
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.02)


def _signal_group(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


# --- a pi that an earlier server left ----------------------------------------------------


def _ps(pid: int, field_name: str) -> str:
    done = subprocess.run(
        ["ps", "-ww", "-o", f"{field_name}=", "-p", str(pid)],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    return " ".join(done.stdout.split()) if done.returncode == 0 else ""


def record_process(base: Path, process: subprocess.Popen[bytes]) -> None:
    """Write ``<base>/process.json``: the pid, the group and the start time of pi, so that a
    server that starts after a crash can stop it (`recover`)."""
    record = {
        "pid": process.pid,
        "pgid": process.pid,
        "started": _ps(process.pid, "lstart"),
        "state": str(base),
    }
    (base / "process.json").write_text(json.dumps(record) + "\n", "utf-8")


def _names(base: Path, command: str) -> bool:
    """Whether the command line `command` names the directory `base`: by the path as it was
    written, by its resolved path (the profile is written from resolved paths), or by a path
    in the command line that resolves to it or to a place below it."""
    real = os.path.realpath(base)
    if str(base) in command or real in command:
        return True
    for word in re.findall(r"/[^\s\"']+", command):
        found = os.path.realpath(word)
        if found == real or found.startswith(real + os.sep):
            return True
    return False


def recover(base: Path) -> bool:
    """Stop a pi that an earlier server of this state directory left running.

    The record ``<base>/process.json`` is trusted only if the process with that id still
    started at the recorded time and its command line names `base`: a process that merely
    reuses the number is never touched. The record is removed.

    Returns:
        bool: Whether a pi was stopped.
    """
    path = base / "process.json"
    try:
        record = json.loads(path.read_text("utf-8"))
        pid, started = int(record["pid"]), str(record["started"])
    except (OSError, ValueError, KeyError, TypeError):
        path.unlink(missing_ok=True)
        return False
    path.unlink(missing_ok=True)
    if pid <= 1 or not started:
        return False
    if _ps(pid, "lstart") != started or not _names(base, _ps(pid, "command")):
        return False
    for sig in (signal.SIGTERM, signal.SIGKILL):
        _signal_group(pid, sig)
        end = time.monotonic() + GRACE_SECONDS * 3
        while time.monotonic() < end:
            try:
                os.killpg(pid, 0)
            except (ProcessLookupError, PermissionError):
                return True
            time.sleep(0.05)
    return True


# --- git: the check of the clone ---------------------------------------------------------

_GIT_HARDENED = (
    "-c", "core.fsmonitor=false",
    "-c", f"core.attributesFile={os.devnull}",
    "-c", f"core.hooksPath={os.devnull}",
    "-c", "diff.external=",
    "-c", "protocol.allow=never",
)  # fmt: skip
"""The configuration that every git call of this feature gets on its command line, so that
no program named in a configuration file, an attribute file or a hook runs."""

_GIT_ENV_KEPT = ("PATH", "LANG", "LC_ALL", "LC_CTYPE")


def _git_env() -> dict[str, str]:
    """The environment of a git call: a few variables of the server and no ``GIT_*`` of it,
    no configuration of the user or the system and no attributes of the system."""
    kept = {k: os.environ[k] for k in _GIT_ENV_KEPT if k in os.environ}
    return {
        **kept,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_OPTIONAL_LOCKS": "0",
    }


def run_git(
    cwd: Path,
    *args: str,
    check: bool = True,
    git_dir: Path | None = None,
    work_tree: Path | None = None,
    stdin: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """``git`` with `args`, as an argument list, with its output as bytes.

    No program that a configuration, an attribute or a hook names runs: the call gets the
    protections of `_GIT_HARDENED` and a cleaned environment (`_git_env`). With `git_dir` the
    repository is that directory and is not looked for from `cwd`, and with `work_tree` its
    work tree is that directory.

    Raises:
        PiError: If git cannot run, or `check` is set and it fails.
    """
    where = ["--git-dir", str(git_dir)] if git_dir is not None else []
    if work_tree is not None:
        where += ["--work-tree", str(work_tree)]
    try:
        done = subprocess.run(
            ["git", *_GIT_HARDENED, *where, *args],
            cwd=cwd, env=_git_env(), input=stdin, capture_output=True, check=False,
            timeout=120,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PiError(f"git {args[0]} did not run: {exc}") from exc
    if check and done.returncode != 0:
        said = done.stderr.decode("utf-8", "replace").strip()
        raise PiError(f"git {args[0]} failed: {said or done.returncode}")
    return done


@dataclass(frozen=True)
class Fingerprint:
    """The state of the clone at one moment: ``HEAD``, every file that ``git status`` lists
    with a hash of its content, and the configuration and the hooks of the repository.

    Attributes:
        head (str): The commit of ``HEAD``.
        files (dict[str, str]): Path to ``"<status> <hash>"``.
    """

    head: str
    files: dict[str, str]

    def differs(self, other: Fingerprint) -> list[str]:
        """The paths that differ between the two, sorted; ``HEAD`` counts as the path
        ``HEAD``."""
        paths = {
            p
            for p in self.files.keys() | other.files.keys()
            if self.files.get(p) != other.files.get(p)
        }
        if self.head != other.head:
            paths.add("HEAD")
        return sorted(paths)


def _digest(path: Path) -> str:
    if path.is_symlink():
        return "link " + os.readlink(path)
    if not path.exists():
        return "gone"
    if not path.is_file():
        return "directory"
    sha = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                sha.update(chunk)
    except OSError as exc:
        return f"unreadable {exc.strerror}"
    return sha.hexdigest()


def guards(git_dir: Path) -> dict[str, str]:
    """A hash of every file of the git directory that makes git run a program: the
    configuration, the attributes, the list of exclusions and the hooks. No git command is
    run to read them, so this is the check to make before any git command looks at a clone
    that pi may have touched."""
    found = {}
    for name in ("config", "info/exclude", "info/attributes"):
        found[f".git/{name}"] = _digest(git_dir / name)
    hooks = git_dir / "hooks"
    if hooks.is_dir():
        for hook in sorted(hooks.iterdir()):
            found[f".git/hooks/{hook.name}"] = _digest(hook)
    return found


def fingerprint(root: Path) -> Fingerprint:
    """The `Fingerprint` of the clone that holds `root`.

    ``git status --porcelain=v1 -z`` lists what is changed or untracked. Each listed file
    is read and hashed, so that a file that is changed again between two looks differs. The
    configuration of the repository, its attributes and its hooks are part of it, because a
    hook is a program that git runs. This is the second line behind the sandbox, and it runs
    after the cheap checks that need no git.

    Raises:
        PiError: If git cannot say.
    """
    top = Path(run_git(root, "rev-parse", "--show-toplevel").stdout.decode().strip())
    git_dir = Path(
        run_git(root, "rev-parse", "--absolute-git-dir").stdout.decode().strip()
    )
    head = run_git(root, "rev-parse", "HEAD", check=False).stdout.decode().strip()
    listed = run_git(
        root, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames"
    ).stdout
    files: dict[str, str] = {}
    for entry in listed.decode("utf-8", "surrogateescape").split("\0"):
        if len(entry) > 3:
            files[entry[3:]] = f"{entry[:2]} {_digest(top / entry[3:])}"
    files.update(guards(git_dir))
    return Fingerprint(head, files)
