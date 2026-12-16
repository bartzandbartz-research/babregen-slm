# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The job store: every action of the interface is a job with an address.

A job has an id and a directory ``<git-dir>/babregen-ui/<key>/jobs/<id>/`` below the git
directory, so that no job is tracked or makes the tree dirty: ``job.toml`` (kind, inputs,
start, end, exit class, the files written) and ``result.json`` (what the result page shows).
A job without an end is interrupted when the store opens. `JobStore.run` runs a function in
the thread of the request under the project lock; a second changing action is refused
(`Busy`). A subprocess job adds a way to run and finish a job; the record, the lock and the
pages stay as they are.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
import time
import tomllib
import traceback
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from babregen._tools import ConfigurationError
from babregen.spec import SpecError, toml_string

__all__ = [
    "CRASH_CODE",
    "EXIT_CLASSES",
    "HIDDEN_LOG_KINDS",
    "JOB_ID",
    "PASSIVE_KINDS",
    "Busy",
    "Job",
    "JobStore",
    "Outcome",
    "Runner",
    "stamp",
]

JOB_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{6}")
"""The shape of a job id: the start time in UTC and its microseconds as six hexadecimal
digits, so that ids sort by time. A lookup accepts nothing else, which keeps a request from naming a path."""

EXIT_CLASSES = ("running", "ok", "result", "failed", "interrupted", "cancelled")
"""How a job ended. ``result`` is an answer of the tool that is not a success, for example
findings or survivors; only ``failed`` (a refusal, a crash, a time limit) and
``interrupted`` (the server stopped, or the process was killed by a signal) are failures of
the job itself. ``cancelled`` is a stop that the person asked for."""

CRASH_CODE = 70
"""The exit code of ``python -m babregen`` after an exception that no command expected: a
crash. It is no code of a command, so a job never reads a traceback as a result."""

PASSIVE_KINDS = ("coach", "pi")
"""The kinds of job that change nothing and begin no step: a question to the coach and a turn
of pi. Every other job tells `JobStore.on_work` that it begins."""

HIDDEN_LOG_KINDS = ("agent",)
"""The kinds of job whose log is not shown before the stage that allows it."""

_FORMAT = 1
_KEY = re.compile(r"[A-Za-z0-9_-]+")
_Value = str | int | bool | list[str] | tuple[str, ...]


def stamp(moment: datetime | None = None) -> str:
    """A time as the files of babregen write it, in UTC: ``2026-01-31T09:30:00Z``."""
    return (moment or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Busy(Exception):
    """Another changing action runs; the text names it.

    Attributes:
        job_id (str): The id of the long job that is running, if that is the reason, so
            that the page can link to it; ``""`` otherwise.
    """

    def __init__(self, message: str, job_id: str = "") -> None:
        super().__init__(message)
        self.job_id = job_id


@dataclass(frozen=True)
class Job:
    """The record of one action.

    Attributes:
        id (str): The id, see `JOB_ID`.
        kind (str): What was asked, for example ``project`` or ``setup``.
        title (str): One line for the lists.
        inputs (Mapping[str, str | int | bool | list[str]]): The values that were asked.
        started (str): The start time.
        ended (str): The end time; ``""`` while the job runs.
        exit_class (str): One of `EXIT_CLASSES`.
        files (tuple[str, ...]): The files the job wrote, as POSIX paths below the
            project root. A commit button works from this list.
        summary (str): One line on how it ended.

    """

    id: str
    kind: str
    title: str
    inputs: Mapping[str, _Value]
    started: str
    ended: str = ""
    exit_class: str = "running"
    files: tuple[str, ...] = ()
    summary: str = ""
    argv: tuple[str, ...] = ()
    pid: int = 0

    @property
    def running(self) -> bool:
        return not self.ended


@dataclass(frozen=True)
class Outcome:
    """What a job function returns: how it ended and what the result page shows.

    Attributes:
        exit_class (str): ``ok``, ``result`` or ``failed``.
        summary (str): One line, shown in the list of jobs.
        message (str): A short paragraph on the result page.
        tables (tuple[dict, ...]): Tables to show, each ``{"title", "headers", "rows"}``.
        files (tuple[str, ...]): The files written, as POSIX paths below the project root.
        next (tuple[Mapping[str, str | bool], ...]): Links to the next steps, each
            ``{"text", "href"}``.
        recorded (bool): Whether `summary` is what the command itself recorded about an
            end that is no verdict, for example ``aborted: network`` from ``run.toml``.
            Such a summary is kept when the exit code fails the job, and it is added to
            the summary of a job that was stopped.

    """

    exit_class: str = "ok"
    summary: str = ""
    message: str = ""
    tables: tuple[dict[str, Any], ...] = ()
    files: tuple[str, ...] = ()
    next: tuple[Mapping[str, str | bool], ...] = ()
    texts: tuple[dict[str, str], ...] = ()
    form: dict[str, Any] = field(default_factory=dict)
    recorded: bool = False

    @classmethod
    def problems(cls, summary: str, lines: Sequence[str], **more: Any) -> Outcome:
        """A refusal of a content check: the exit class ``result`` and one row for each
        problem, in the words of the command that found it."""
        table = {
            "title": "Problems",
            "headers": ["problem"],
            "rows": [[x] for x in lines],
        }
        return cls("result", summary, tables=(table,), **more)

    def document(self) -> dict[str, Any]:
        """The content of ``result.json``."""
        return {
            "message": self.message,
            "tables": list(self.tables),
            "next": list(self.next),
            "texts": list(self.texts),
            "form": self.form,
        }


def _value(value: _Value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return toml_string(value)
    return "[" + ", ".join(toml_string(item) for item in value) + "]"


def _dump(job: Job) -> str:
    lines = [
        f"format = {_FORMAT}",
        f"id = {toml_string(job.id)}",
        f"kind = {toml_string(job.kind)}",
        f"title = {toml_string(job.title)}",
        f"started = {toml_string(job.started)}",
        f"ended = {toml_string(job.ended)}",
        f"exit_class = {toml_string(job.exit_class)}",
        f"summary = {toml_string(job.summary)}",
        f"files = {_value(list(job.files))}",
        f"argv = {_value(list(job.argv))}",
        f"pid = {job.pid}",
        "",
        "[inputs]",
    ]
    for key, value in job.inputs.items():
        if not _KEY.fullmatch(key):
            raise ValueError(f"input name {key!r} is not a bare TOML key")
        lines.append(f"{key} = {_value(value)}")
    return "\n".join(lines) + "\n"


def _write(path: Path, text: str) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    os.replace(temporary, path)


def _words(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ValueError("argv is not a list of strings")
    return tuple(value)


def _pid(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 2**22:
        raise ValueError("pid is not a process id")
    return value


def _read(path: Path) -> Job:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        if data["format"] != _FORMAT or data["exit_class"] not in EXIT_CLASSES:
            raise ValueError("unknown format or exit class")
        if not JOB_ID.fullmatch(data["id"]) or path.parent.name != data["id"]:
            raise ValueError("the id does not match the directory")
        return Job(
            id=data["id"],
            kind=data["kind"],
            title=data["title"],
            inputs=dict(data["inputs"]),
            started=data["started"],
            ended=data["ended"],
            exit_class=data["exit_class"],
            files=tuple(data["files"]),
            summary=data["summary"],
            argv=_words(data.get("argv", [])),
            pid=_pid(data.get("pid", 0)),
        )
    except (OSError, KeyError, ValueError, TypeError) as exc:
        raise ConfigurationError(f"{path}: cannot read the job ({exc})") from exc


class JobStore:
    """The jobs of one project, below its state directory.

    Opening the store ends every job without an end. A command that still runs is
    stopped and its job is interrupted. A command that is gone ended while no server
    watched it: its job takes the result that `unseen` reads from the files of the
    command, or says that its end was not seen.

    Args:
        state_dir: The state directory of the project; the jobs live in ``jobs/`` there.
        unseen: Reads what the command of a job left, for a job whose end no server saw:
            an `Outcome` with the exit class of the result, or ``None`` if the files do
            not tell how the command ended.

    """

    def __init__(
        self, state_dir: Path, unseen: Callable[[Job], Outcome | None] | None = None
    ) -> None:
        self.directory = state_dir / "jobs"
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._lock = threading.Lock()
        self._current: Job | None = None
        self.on_work: Callable[[str], None] | None = None
        self.runner = Runner(self)
        for job in self.all():
            if job.running:
                stopped = self.runner.recover(job)
                self._close(job, self._left(job, stopped, unseen))

    @staticmethod
    def _left(
        job: Job, stopped: bool, unseen: Callable[[Job], Outcome | None] | None
    ) -> Outcome:
        """How a job ended that was recorded as running when the store opened. A job
        without a command ran in the server and stopped with it."""
        if not job.pid:
            return Outcome("interrupted", STOPPED)
        try:
            seen = unseen(job) if unseen else None
        except Exception:  # noqa: BLE001 - files that cannot be read tell nothing
            seen = None
        if stopped:
            return _stopped(Outcome("interrupted", STOPPED), seen)
        if seen is None:
            return Outcome("interrupted", UNSEEN, message=UNSEEN_MESSAGE)
        return replace(
            seen,
            summary=f"{seen.summary} (the command ended while no server ran)",
            message=f"{UNSEEN_MESSAGE} {seen.message}".strip(),
        )

    def _dir(self, job_id: str) -> Path | None:
        return self.directory / job_id if JOB_ID.fullmatch(job_id) else None

    def create(
        self,
        kind: str,
        title: str,
        inputs: Mapping[str, _Value],
        argv: Sequence[str] = (),
    ) -> Job:
        """Start the record of a job: its directory and ``job.toml`` without an end.
        `argv` is the command that an in-process job runs, if it runs one.

        A job of a kind that is not in `PASSIVE_KINDS` first calls `on_work` with its kind,
        so that whoever must not run beside a step (the agent pi, see `babregen_slm.pi`) is
        stopped before the job exists."""
        if kind not in PASSIVE_KINDS and self.on_work is not None:
            self.on_work(kind)
        now = datetime.now(UTC)
        job = Job(
            f"{now:%Y%m%dT%H%M%S}Z-{now.microsecond:06x}",
            kind,
            title,
            dict(inputs),
            stamp(now),
            argv=tuple(argv),
        )
        directory = self.directory / job.id
        directory.mkdir(mode=0o700)
        _write(directory / "job.toml", _dump(job))
        return job

    def record_process(self, job: Job, pid: int) -> Job:
        """Write the process id of the program that an in-process job started into its record,
        as the record of a long job holds it, and return the record. The group of the process
        has the same number: the program leads a group of its own (`Runner.spawn`). The
        command line is not recorded, so that the start of a server stops nothing by this
        record alone (the program has its own record, `babregen_slm.pi.record_process`).
        """
        recorded = replace(job, pid=pid)
        _write(self.directory / job.id / "job.toml", _dump(recorded))
        return recorded

    def _close(self, job: Job, outcome: Outcome) -> Job:
        finished = replace(
            job,
            ended=stamp(),
            exit_class=outcome.exit_class,
            files=outcome.files,
            summary=outcome.summary,
        )
        directory = self.directory / job.id
        _write(directory / "result.json", json.dumps(outcome.document(), indent=2))
        _write(directory / "job.toml", _dump(finished))
        return finished

    def finish(self, job: Job, outcome: Outcome) -> Job:
        """Write the end of a job and its result; return the finished record."""
        if outcome.exit_class not in EXIT_CLASSES[1:]:
            raise ValueError(f"unknown exit class {outcome.exit_class!r}")
        return self._close(job, outcome)

    def get(self, job_id: str) -> Job | None:
        """The job with this id; ``None`` if the id has no valid shape or no job exists."""
        directory = self._dir(job_id)
        if directory is None or not (directory / "job.toml").is_file():
            return None
        return _read(directory / "job.toml")

    def result(self, job_id: str) -> dict[str, Any] | None:
        """The content of ``result.json`` of a job; ``None`` if there is none or it is
        not readable."""
        directory = self._dir(job_id)
        if directory is None:
            return None
        try:
            document = json.loads((directory / "result.json").read_text("utf-8"))
        except (OSError, ValueError):
            return None
        return document if isinstance(document, dict) else None

    def all(self) -> list[Job]:
        """Every job, newest first. A record that cannot be read shows as a failed job."""
        jobs = []
        for path in sorted(self.directory.iterdir(), reverse=True):
            if not JOB_ID.fullmatch(path.name) or not path.is_dir():
                continue
            try:
                jobs.append(_read(path / "job.toml"))
            except ConfigurationError as exc:
                jobs.append(
                    Job(
                        path.name,
                        "unreadable",
                        "unreadable job record",
                        {},
                        "",
                        "-",
                        "failed",
                        (),
                        str(exc),
                    )
                )
        return jobs

    @contextmanager
    def quiet(self) -> Generator[bool]:
        """Hold the project still for the length of the block.

        Yields ``True`` if no action ran and none can begin until the block ends (a job
        that tries to begin is refused as `Busy`), and ``False`` if an action runs. A
        program that must not run beside a step (`babregen_slm.pi`) is started inside it.
        """
        got = self._lock.acquire(blocking=False)
        try:
            yield got
        finally:
            if got:
                self._lock.release()

    def current(self) -> Job | None:
        """The job that runs now, a long one first, if any."""
        long = self.runner.running()
        return long.job if long else self._current

    def run(
        self,
        kind: str,
        title: str,
        inputs: Mapping[str, _Value],
        work: Callable[..., Outcome],
        *,
        writes: bool = False,
        pass_job: bool = False,
        argv: Sequence[str] = (),
    ) -> Job:
        """Run `work` as a job in this thread, under the project lock.

        `argv` names the command that `work` runs, if it runs one, so that the record and
        the page of the job say which command it was; the command itself is run by `work`.

        An action that `writes` is refused while a long job runs, because it could change
        a file that the long job reads and `local` needs a clean tree; an action that only
        reads stays possible.

        With `pass_job` `work` is called with the record of the job, whose directory is
        ``<jobs>/<id>/``.

        A refusal of the input (`ConfigurationError`, `SpecError`, `ValueError`,
        `OSError`) ends the job as ``failed`` with its text. Any other exception is a
        crash: the job ends as ``failed`` and the traceback goes to ``error.log`` in the
        job directory.

        Raises:
            Busy: If another action runs, or a long job runs and `writes` is set; no job
                is made.
        """
        if not self._lock.acquire(blocking=False):
            running = self.current()
            raise Busy(
                "another action is running"
                + (f": {running.title}" if running else "")
                + ". Wait until it ends."
            )
        long = (
            self.runner.running()
        )  # asked after the lock, which a start holds while it spawns
        if writes and long:
            self._lock.release()
            raise Busy(
                f"a long job is running: {long.job.title}. A step that writes files "
                "waits until it ends.",
                long.job.id,
            )
        try:
            job = self.create(kind, title, inputs, argv)
            self._current = job
            try:
                outcome = work(job) if pass_job else work()
            except (ConfigurationError, SpecError, ValueError, OSError) as exc:
                outcome = Outcome("failed", str(exc), message=str(exc))
            except Exception as exc:  # noqa: BLE001 - a crash is a result of the job
                _write(self.directory / job.id / "error.log", traceback.format_exc())
                text = f"crash: {type(exc).__name__}: {exc}"
                outcome = Outcome("failed", text, message=text)
            return self.finish(job, outcome)
        finally:
            self._current = None
            self._lock.release()


STOPPED = "interrupted: the server stopped"
"""The summary of a job whose command the server stopped when it stopped itself."""

UNSEEN = "the end of this command was not seen: the server had stopped"
"""The summary of a job whose command ended while no server ran and left no result that
tells how."""

UNSEEN_MESSAGE = (
    "The server stopped while this command ran. The command went on and ended by "
    "itself, so the interface did not see its exit code."
)


def _stopped(base: Outcome, seen: Outcome | None) -> Outcome:
    """The outcome of a job that was stopped (`base` says by whom), with what its command
    left: the files, and the tables and the word of the command if it recorded its own
    end, as ``local`` does after an interrupt."""
    if seen is None:
        return base
    if not seen.recorded:
        return replace(base, files=seen.files)
    return replace(
        seen,
        exit_class=base.exit_class,
        summary=f"{base.summary}, recorded as {seen.summary}",
        recorded=False,
    )


@dataclass
class _Running:
    """A long job that this server started."""

    job: Job
    process: subprocess.Popen
    collect: Callable[[int], Outcome]
    results: bool = True
    cancelled: bool = False
    stopped: bool = False
    timed_out: float = 0.0
    done: threading.Event = field(default_factory=threading.Event)


_CLASS = {0: "ok", 1: "result"}
"""The exit class of a command of babregen by its exit code: 1 is a result of the tool
(survivors, a rejected candidate), anything but 0 and 1 fails the job; a signal interrupts
it. A command that is no command of babregen (an agent) fails with every code but 0."""


def _same_process(pid: int, argv: tuple[str, ...]) -> bool:
    """Whether `pid` is a process that runs exactly `argv`: a reused pid is not."""
    try:
        words = Path(f"/proc/{pid}/cmdline").read_bytes().decode().split("\0")[:-1]
        return tuple(words) == argv
    except OSError:
        pass
    done = subprocess.run(
        ["ps", "-o", "command=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode == 0 and done.stdout.strip() == " ".join(argv)


def _alive(pid: int) -> bool:
    """Whether a process with this id exists."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _kill_group(pid: int, sig: int) -> bool:
    """Send `sig` to the process group of `pid` (a job leads its own group); whether it was
    still there."""
    try:
        os.killpg(pid, sig)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _groups(pid: int) -> list[int]:
    """The process group of the job `pid` and the groups of all its descendants.

    A command may start a child in a session of its own (the evaluations of a mutant run
    so, to be stopped at their time limit), and a signal to the group of the job does not
    reach it: after the job is gone such a child would run on without the parent that
    limits it. The groups are read from ``ps`` before the first signal, because a child
    whose parent died no longer shows where it came from. The group of this server is
    never one of them.
    """
    done = subprocess.run(
        ["ps", "-axo", "pid=,ppid=,pgid="], capture_output=True, text=True, check=False
    )
    table = [
        tuple(int(x) for x in line.split())
        for line in done.stdout.splitlines()
        if len(line.split()) == 3 and all(x.lstrip("-").isdigit() for x in line.split())
    ]
    family, groups = {pid}, [pid]
    grown = True
    while grown:
        grown = False
        for child, parent, group in table:
            if parent in family and child not in family:
                family.add(child)
                grown = True
                if group not in groups:
                    groups.append(group)
    own = os.getpgrp()
    return [g for g in groups if g > 1 and g != own]


class Runner:
    """Long jobs: a subprocess with an argument list, no shell, no standard input, in its
    own process group, its output in ``stdout.log`` and ``stderr.log`` of the job directory.

    One long job runs per project. A thread waits for the process and ends the job: exit
    code 0 is ``ok``, 1 is a ``result``, any other code fails, a signal interrupts, and a
    stop that the person asked for is ``cancelled``.

    A stop sends the interrupt signal first, which is what Ctrl-C sends in a terminal: a
    command that records its own interruption (``local`` writes ``status = "aborted"``)
    does so. `patience` seconds later the terminate signal follows, and `grace` seconds
    after that the group is killed.
    """

    patience = 5.0
    grace = 5.0

    def __init__(self, store: JobStore) -> None:
        self.store = store
        self._running: _Running | None = None
        self._guard = threading.Lock()
        self._closing = False
        self._children: list[subprocess.Popen[bytes]] = []

    def running(self) -> _Running | None:
        """The long job that runs now, if any."""
        return self._running

    def start(
        self,
        kind: str,
        title: str,
        inputs: Mapping[str, _Value],
        argv: list[str],
        cwd: Path,
        collect: Callable[[int], Outcome],
        *,
        timeout: float | None = None,
        results: bool = True,
    ) -> Job:
        """Start `argv` as a job and return its record; the process runs on its own.

        Args:
            kind: The kind of the job.
            title: One line for the lists.
            inputs: The values behind the command line.
            argv: The program and its arguments; never a string for a shell.
            cwd: The working directory, the project root.
            collect: Called with the exit code when the process has ended normally; it
                reads the files that the command wrote and returns the tables, texts and
                files of the result. The exit class comes from the exit code.
            timeout: Seconds after which the process group is stopped and the job fails with
                that reason; ``None`` for no limit.
            results: Whether exit code 1 is a result of the tool, as for the commands of
                babregen. Without it every exit code but 0 fails the job.

        Raises:
            Busy: If another long job runs (the error names it) or an in-process action
                runs.
        """
        with self._guard:
            if self._closing:
                raise Busy("the server is stopping; no job starts.")
            if self._running:
                other = self._running.job
                raise Busy(f"a long job is running: {other.title}.", other.id)
            if not self.store._lock.acquire(blocking=False):
                raise Busy("another action is running. Wait until it ends.")
            try:
                job = self.store.create(kind, title, inputs)
                directory = self.store.directory / job.id
                logs: list[Any] = []
                try:
                    for name in ("stdout.log", "stderr.log"):
                        descriptor = os.open(
                            directory / name, os.O_WRONLY | os.O_CREAT, 0o600
                        )
                        logs.append(os.fdopen(descriptor, "wb"))
                    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
                    process = subprocess.Popen(
                        argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=logs[0],
                        stderr=logs[1], env=env, start_new_session=True,
                    )  # fmt: skip
                except (
                    OSError,
                    ValueError,
                ) as exc:  # no log, no program, a bad argument
                    return self.store.finish(
                        job, Outcome("failed", f"cannot start: {exc}")
                    )
                finally:
                    for log in logs:
                        log.close()
                job = replace(job, argv=tuple(argv), pid=process.pid)
                try:
                    _write(directory / "job.toml", _dump(job))
                except OSError as exc:  # a process that nobody records must not run on
                    _kill_group(process.pid, signal.SIGKILL)
                    process.wait()
                    return self.store.finish(
                        job, Outcome("failed", f"cannot record the job: {exc}")
                    )
                self._running = _Running(job, process, collect, results)
                threading.Thread(
                    target=self._watch, args=(self._running,), daemon=True
                ).start()
                if timeout:
                    threading.Thread(
                        target=self._limit, args=(self._running, timeout), daemon=True
                    ).start()
                return job
            finally:
                self.store._lock.release()

    def _limit(self, run: _Running, seconds: float) -> None:
        """Stop the job if it is still running after `seconds`."""
        if not run.done.wait(seconds):
            run.timed_out = seconds
            self._terminate(run)

    def _watch(self, run: _Running) -> None:
        try:
            self._end(run)
        finally:  # whatever happens to the record, the project is free again
            self._running = None
            run.done.set()

    def _end(self, run: _Running) -> None:
        code = run.process.wait()
        if run.cancelled or run.stopped or run.timed_out:
            _kill_group(run.job.pid, signal.SIGKILL)  # what is left of the group
        tail = self.tail(run.job.id, 3).strip().splitlines()
        last = tail[-1] if tail else ""
        try:
            if run.cancelled or run.stopped or run.timed_out or code < 0:
                if run.timed_out and not (run.cancelled or run.stopped):
                    limit = f"{run.timed_out:g}"
                    outcome = Outcome(
                        "failed", f"stopped after {limit} seconds: the time limit"
                    )
                elif run.cancelled:
                    outcome = Outcome("cancelled", "cancelled by the person")
                elif run.stopped:
                    outcome = Outcome("interrupted", STOPPED)
                else:
                    outcome = Outcome(
                        "interrupted", f"interrupted: killed by signal {-code}"
                    )
                outcome = _stopped(outcome, self._left(run, code))
            else:
                outcome = run.collect(code)
                kind = (
                    _CLASS.get(code, "failed") if run.results or not code else "failed"
                )
                if kind == "failed" and not outcome.recorded:
                    # the word of the collector is about files; the command did not end well
                    reason = last or f"exit code {code}"
                    if code == CRASH_CODE:
                        said = self.tail(run.job.id, 1, names=("stderr.log",)).strip()
                        reason = f"the command crashed: {said}".rstrip(": ")
                    outcome = replace(outcome, summary=reason)
                elif not outcome.summary:
                    outcome = replace(outcome, summary=last)
                outcome = replace(outcome, exit_class=kind, recorded=False)
        except Exception as exc:  # noqa: BLE001 - an unreadable result fails the job
            outcome = Outcome("failed", f"cannot read the result: {exc}")
        with self._guard:
            self.store._close(run.job, outcome)

    @staticmethod
    def _left(run: _Running, code: int) -> Outcome | None:
        """What a stopped job had written so far, as far as its collector sees it."""
        try:
            return run.collect(code)
        except Exception:  # noqa: BLE001 - a half-written result has nothing to list
            return None

    def cancel(self, job_id: str) -> bool:
        """Stop the long job `job_id`: interrupt its group, terminate it after `patience`
        seconds, kill it after `grace` more.

        Returns:
            bool: Whether `job_id` is the long job that runs now.
        """
        run = self._running
        if run is None or run.job.id != job_id:
            return False
        run.cancelled = True
        self._terminate(run)
        return True

    def _terminate(self, run: _Running) -> None:
        groups = _groups(run.job.pid)
        threading.Thread(target=self._stop_groups, args=(groups,), daemon=True).start()

    def _stop_groups(self, groups: list[int]) -> None:
        """Interrupt `groups`, terminate what is left after `patience` seconds and kill what
        is left after `grace` more. Each wait ends as soon as no group has a member."""
        for sig, wait in ((signal.SIGINT, self.patience), (signal.SIGTERM, self.grace)):
            for group in groups:
                _kill_group(group, sig)
            deadline = time.monotonic() + wait
            while time.monotonic() < deadline and any(
                _kill_group(group, 0) for group in groups
            ):
                time.sleep(0.05)
        for group in groups:
            _kill_group(group, signal.SIGKILL)

    def run_child(self, argv: list[str], cwd: Path, stream: Any, timeout: float) -> int:
        """Run `argv` to its end in a session of its own, its output written to `stream`, and
        return the exit code. For a command that runs inside an action of the server and is no
        long job (the test suite of the setup): `stop` ends it with the server.

        Raises:
            Busy: If the server is stopping.
            OSError: If the program cannot start.
            subprocess.TimeoutExpired: After `timeout` seconds; the group is killed first.
        """
        with self._guard:
            if self._closing:
                raise Busy("the server is stopping; no command starts.")
            process = subprocess.Popen(
                argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stream,
                stderr=subprocess.STDOUT, start_new_session=True,
            )  # fmt: skip
            self._children.append(process)
        try:
            return process.wait(timeout)
        except subprocess.TimeoutExpired:
            _kill_group(process.pid, signal.SIGKILL)
            process.wait()
            raise
        finally:
            with self._guard:
                self._children.remove(process)

    def spawn(
        self, argv: list[str], cwd: Path, env: Mapping[str, str], stderr: Any
    ) -> subprocess.Popen[bytes]:
        """Start `argv` as a child that talks: pipes for its standard input and output, in a
        session of its own, registered so that `stop` ends it with the server. The caller
        calls `release` when the child is gone.

        Raises:
            Busy: If the server is stopping.
            OSError: If the program cannot start.
        """
        with self._guard:
            if self._closing:
                raise Busy("the server is stopping; no command starts.")
            process = subprocess.Popen(
                argv, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=stderr, env=dict(env), start_new_session=True,
            )  # fmt: skip
            self._children.append(process)
        return process

    def release(self, process: subprocess.Popen[bytes]) -> None:
        """Forget a child that `spawn` started and that has ended."""
        with self._guard:
            if process in self._children:
                self._children.remove(process)

    def stop(self) -> None:
        """Stop what the server runs when it stops: later starts are refused, the commands of
        `run_child` get the terminate signal and, after a short wait, the kill signal, and
        the long job is stopped and recorded."""
        with self._guard:
            self._closing = True
            children = list(self._children)
        for child in children:
            _kill_group(child.pid, signal.SIGTERM)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and any(
            _kill_group(child.pid, 0) for child in children
        ):
            time.sleep(0.05)
        for child in children:
            _kill_group(child.pid, signal.SIGKILL)
        run = self._running
        if run is None:
            return
        run.stopped = True
        self._terminate(run)
        run.done.wait(self.patience + self.grace + 5)

    def recover(self, job: Job) -> bool:
        """For a job that was recorded as running when this server started: stop what it left,
        with the signals of a stop. Whether there was something to stop.

        If its pid still is that job (the same command line), its group and its descendants
        are stopped. If the leader is gone but its group still has members, they are stopped
        too: the system does not give a number that is the id of a live group to a new group,
        so such members are the ones of that job. A live process that merely reused the pid is
        left alone.
        """
        if job.pid <= 1:
            return False
        same = bool(job.argv) and _same_process(job.pid, job.argv)
        leaderless = not _alive(job.pid) and _kill_group(job.pid, 0)
        if not (same or leaderless):
            return False
        self._stop_groups(_groups(job.pid) if same else [job.pid])
        return True

    def tail(
        self,
        job_id: str,
        lines: int = 25,
        size: int = 8192,
        *,
        reveal: bool = False,
        names: tuple[str, ...] = ("stderr.log", "stdout.log"),
    ) -> str:
        """The last `lines` lines, at most `size` bytes of each log, of a job: the standard
        error first (``mutate`` reports its progress there), then the standard output.

        The log of a job of a kind in `HIDDEN_LOG_KINDS` (an agent that writes a proposal)
        is empty unless `reveal` is set: its output can hold the proposal, and the caller
        that sets `reveal` is the one place that knows the stage has passed.
        """
        directory = self.store._dir(job_id)
        text = ""
        if directory is None:
            return text
        known = self.store.get(job_id)
        if known is not None and known.kind in HIDDEN_LOG_KINDS and not reveal:
            return text
        for name in names:
            try:
                with (directory / name).open("rb") as handle:
                    handle.seek(0, os.SEEK_END)
                    handle.seek(max(0, handle.tell() - size))
                    chunk = handle.read().decode("utf-8", "replace")
            except OSError:
                continue
            text += "\n".join(chunk.splitlines()[-lines:]) + "\n"
        return text
