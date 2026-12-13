# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""pi, an external coding agent, as the coach's way to propose changes to the files of a project.

pi is a Node program that is not part of this package. It is optional, like the model server:
without it every other page works. This module starts it, talks to it and checks what it did.
It never starts it in the clone of the project. It works in a git worktree of the project at
``HEAD`` inside the state directory, with its own agent directory, so that nothing of the
sealed proposals of a gate, no job log and no uncommitted result is in what it sees.

What this module enforces, and what it cannot:

* The start line is built by `start_line`, which lists the tools ``read``, ``write`` and
  ``edit`` and no other, and switches off extensions, MCP servers, skills, prompt templates,
  context files, project trust, the session file and the network.
* One function writes to the standard input of pi, `send`. It accepts the message types
  ``prompt`` and ``abort`` and raises for anything else.
* After a turn the clone is compared with what it was before (`fingerprint`), and the tool
  events of the turn are checked (`tool_violations`): a tool outside the three, or a write
  outside the worktree, ends the session.
* pi has no sandbox, no confirmation and a read tool that accepts an absolute path. Nothing
  here prevents pi from reading any file that the user can read. These guards limit writing
  and timing, not reading.

The start line follows the documentation of pi 1.10.0. It was built and tested against a fake
pi that speaks the same protocol (JSON lines over standard input and output), never against
the real program.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

__all__ = [
    "ISOLATION",
    "MAX_LINE",
    "MESSAGE_TYPES",
    "PROVIDER",
    "SYSTEM_PROMPT",
    "TOOLS",
    "Fingerprint",
    "PiError",
    "ProtocolError",
    "Refused",
    "Session",
    "ToolCall",
    "Turn",
    "child_env",
    "find",
    "fingerprint",
    "make_worktree",
    "prepare",
    "remove_worktree",
    "run_git",
    "send",
    "start_line",
    "tool_violations",
]

EXECUTABLE = "pi"
"""The name of the program that is looked up on ``PATH``."""

PROVIDER = "lmstudio"
"""The provider of ``models.json`` that the start line names."""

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

SETTLE_SECONDS = 10.0
"""How long a turn waits for ``agent_settled`` after ``agent_end``."""

GRACE_SECONDS = 1.0
"""How long a stop waits after it closed the standard input, and again after the terminate
signal, before the next signal."""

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

_ENV_KEPT = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TERM")
"""The variables of the environment of the server that pi inherits; nothing else is passed."""

_PATH_KEYS = ("path", "file_path", "filePath", "file")
"""The names under which the arguments of a tool event carry the path of a file."""


class PiError(Exception):
    """Something about pi that a person has to be told."""


class ProtocolError(PiError):
    """A message that must not be sent, or a line of pi that is no record of the protocol."""


class Refused(PiError):
    """A value that must not become part of the start line."""


def find() -> str | None:
    """The path of ``pi`` on ``PATH``, or ``None``. pi is never started to ask for a version."""
    return shutil.which(EXECUTABLE)


def _word(name: str, value: str) -> str:
    if not value or value.startswith("-") or any(c in value for c in "\0\r\n"):
        raise Refused(
            f"{name} {value!r} is empty, begins with a dash or holds a line end"
        )
    return value


def _path(name: str, value: Path) -> str:
    text = str(value)
    if not value.is_absolute():
        raise Refused(f"{name} {text!r} is not an absolute path")
    return _word(name, text)


def start_line(
    executable: str, agent_dir: Path, model: str, system_prompt: Path
) -> list[str]:
    """The argument list that starts pi in the mode of the protocol.

    Args:
        executable: The absolute path of ``pi`` (`find`).
        agent_dir: The agent directory below the state directory, never ``~/.pi``.
        model: The identifier of the model, as ``models.json`` of the agent directory names it.
        system_prompt: The file with the system prompt.

    Raises:
        Refused: If a path is not absolute, or a word is empty, begins with ``-`` or holds a
            line end: it would be read as an option.
    """
    tools = ",".join(TOOLS)
    if "bash" in tools.split(","):  # a defect of TOOLS must never reach pi
        raise Refused("the tools of pi never include the shell")
    return [
        _path("the executable", Path(executable)),
        "--agent-dir", _path("the agent directory", agent_dir),
        "--mode", "rpc",
        "--tools", tools,
        *ISOLATION,
        "--provider", PROVIDER,
        "--model", _word("the model", model),
        "--system-prompt", _path("the system prompt", system_prompt),
    ]  # fmt: skip


def child_env(agent_dir: Path, home: Path) -> dict[str, str]:
    """The environment of pi: a few variables of the server, the agent directory and a home
    directory of its own, so that nothing of the real home of the user is looked up."""
    kept = {k: os.environ[k] for k in _ENV_KEPT if k in os.environ}
    return {**kept, "HOME": str(home), "PI_CODING_AGENT_DIR": str(agent_dir)}


def prepare(
    base: Path, endpoint: str, model: str, context_window: int | None
) -> tuple[Path, Path, Path]:
    """Make the agent directory and write what pi reads there.

    Writes ``models.json`` from the endpoint of the model server and the model of the plan,
    and the system prompt. Nothing is written outside `base`.

    Args:
        base: ``<state directory>/pi``.
        endpoint: The address of the model server, as ``machine.toml`` names it.
        model: The model identifier of ``[plan.generator]``.
        context_window: The context length of the plan, or ``None`` for 32768.

    Returns:
        tuple[Path, Path, Path]: The agent directory, the file of the system prompt and the
        home directory of pi.

    Raises:
        Refused: If the model is not one plain word.
    """
    _word("the model", model)
    agent = base / "agent"
    home = base / "home"
    for directory in (agent, home):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    url = endpoint.rstrip("/")
    url = url if url.endswith("/v1") else url + "/v1"
    models = {
        "providers": {
            PROVIDER: {
                "baseUrl": url,
                "api": "openai-completions",
                "apiKey": "lmstudio",
                "models": [
                    {
                        "id": model,
                        "contextWindow": context_window or 32768,
                        "maxTokens": 8192,
                    }
                ],
            }
        }
    }
    (agent / "models.json").write_text(json.dumps(models, indent=2) + "\n", "utf-8")
    prompt = base / "system-prompt.md"
    prompt.write_text(SYSTEM_PROMPT, encoding="utf-8")
    return agent, prompt, home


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


def tool_violations(calls: list[ToolCall], cwd: Path, worktree: Path) -> list[str]:
    """What in the tool events breaks the rules: a tool that is not in `TOOLS`, a ``write`` or
    ``edit`` that names no path or a path that resolves outside `worktree`.

    A ``read`` is logged and not judged: it may name any path, which nothing can prevent.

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
            where = os.path.realpath(os.path.join(cwd, os.path.expanduser(name)))
            if name.startswith("~") or (
                where != top and not where.startswith(top + os.sep)
            ):
                found.append(f"a {call.name} names {name}, outside the worktree")
    return found


class Session:
    """One running pi: a child of the server that is talked to line by line.

    Start it with `Session.start`. `run_turn` sends one prompt and collects what comes back.
    `stop` ends it and is safe to call from any thread and more than once.
    """

    def __init__(
        self,
        process: subprocess.Popen[bytes],
        release: Callable[[subprocess.Popen[bytes]], None],
    ) -> None:
        self.process = process
        self.reason = ""
        self._release = release
        self._lines: queue.Queue[bytes | None] = queue.Queue()
        self._once = threading.Lock()
        self._done = False
        self._reader = threading.Thread(
            target=self._read, daemon=True, name="pi-reader"
        )
        self._reader.start()

    @classmethod
    def start(
        cls,
        spawn: Callable[..., subprocess.Popen[bytes]],
        argv: list[str],
        cwd: Path,
        env: Mapping[str, str],
        stderr: IO[bytes] | int,
        release: Callable[[subprocess.Popen[bytes]], None],
    ) -> Session:
        """Start `argv` through `spawn` (the one of the runner of the server, which registers
        the child so that the server leaves none behind)."""
        return cls(spawn(argv, cwd, env, stderr), release)

    def _read(self) -> None:
        stream = self.process.stdout
        assert stream is not None
        try:
            while True:
                line = stream.readline(MAX_LINE + 1)
                self._lines.put(line or None)
                if not line or len(line) > MAX_LINE:
                    return
        except (OSError, ValueError):
            self._lines.put(None)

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
        except (ValueError, UnicodeDecodeError):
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
        try:
            send(self.process.stdin, {"id": "turn", "type": "prompt", "message": prompt})  # type: ignore[arg-type]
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
        """End pi: abort the work, close its input, ask its group to end and kill it if it
        does not. Safe to call again."""
        with self._once:
            if self._done:
                return
            self._done = True
            self.reason = self.reason or reason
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
            for sig in (None, signal.SIGTERM):
                if sig is not None:
                    _signal_group(group, sig)
                try:
                    process.wait(GRACE_SECONDS)
                    break
                except subprocess.TimeoutExpired:
                    continue
            _signal_group(group, signal.SIGKILL)  # what is left of the group
            process.wait()
        finally:
            self._release(process)
            if process.stdout is not None:
                process.stdout.close()
            self._reader.join(GRACE_SECONDS)


def _signal_group(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


# --- git: the worktree and the check of the clone ---------------------------------------


def run_git(
    cwd: Path, *args: str, check: bool = True
) -> subprocess.CompletedProcess[bytes]:
    """``git`` with `args` in `cwd`, as an argument list, with its output as bytes.

    The hooks of the repository are off and no terminal is asked.

    Raises:
        PiError: If git cannot run, or `check` is set and it fails.
    """
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}
    try:
        done = subprocess.run(
            ["git", "-c", f"core.hooksPath={os.devnull}", *args],
            cwd=cwd, env=env, capture_output=True, check=False, timeout=120,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise PiError(f"git {args[0]} did not run: {exc}") from exc
    if check and done.returncode != 0:
        said = done.stderr.decode("utf-8", "replace").strip()
        raise PiError(f"git {args[0]} failed: {said or done.returncode}")
    return done


def remove_worktree(root: Path, worktree: Path) -> None:
    """Remove the worktree: ``git worktree remove --force``, then ``git worktree prune``. A
    directory that git does not know any more is deleted too; it lies in the state directory.
    """
    run_git(root, "worktree", "remove", "--force", str(worktree), check=False)
    if worktree.exists() or worktree.is_symlink():
        if worktree.is_symlink() or worktree.is_file():
            worktree.unlink()
        else:
            shutil.rmtree(worktree, ignore_errors=True)
    run_git(root, "worktree", "prune", check=False)


def make_worktree(root: Path, worktree: Path) -> str:
    """A detached git worktree of the repository of `root` at its ``HEAD``, at `worktree`.

    Only what ``HEAD`` tracks is in it: ignored and untracked files, among them the sealed
    proposals of a gate, the logs of jobs and results that are not committed, are not. A
    worktree that an earlier run left is removed first.

    Returns:
        str: The commit that the worktree was made from.

    Raises:
        PiError: If the repository has no commit or git fails.
    """
    remove_worktree(root, worktree)
    worktree.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    run_git(root, "worktree", "add", "--detach", str(worktree), "HEAD")
    return run_git(worktree, "rev-parse", "HEAD").stdout.decode().strip()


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


def fingerprint(root: Path) -> Fingerprint:
    """The `Fingerprint` of the clone that holds `root`.

    ``git status --porcelain=v1 -z`` lists what is changed or untracked. Each listed file
    is read and hashed, so that a file that is changed again between two looks differs. The
    configuration of the repository and its hooks are part of it, because a hook is a program
    that git runs.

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
    for name in ("config", "info/exclude"):
        files[f".git/{name}"] = _digest(git_dir / name)
    hooks = git_dir / "hooks"
    if hooks.is_dir():
        for found in sorted(hooks.iterdir()):
            files[f".git/hooks/{found.name}"] = _digest(found)
    return Fingerprint(head, files)
