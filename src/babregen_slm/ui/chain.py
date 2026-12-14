# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The chain: the steps of one part of a study follow one another on the server.

One press starts the chain of a part. A thread of the server asks the state of the study what
is next, lets the caller run that step to its end, and asks again, until the part is complete,
a step ends otherwise than the part expects, the next action is the person's, or the person
presses "Stop after this step". The chain never crosses into the next part. It lives in the
server: a closed tab changes nothing, and a restarted server has none, so the page offers the
press of the part again, which takes up at the first step that is still open.

The module knows no step. The caller passes `advance`, which turns the state into the next
`Step` or into a `Halt`, and the same loop serves every part and the chain of the runs.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from babregen_slm.ui import parts, state
from babregen_slm.ui.jobs import Job
from babregen_slm.ui.web import App

__all__ = [
    "Chain",
    "Ended",
    "Halt",
    "Step",
    "press",
    "stop_after",
]


@dataclass
class Chain:
    """A chain that runs.

    Attributes:
        part (int): The index of the part, in `babregen_slm.ui.parts.PARTS`.
        key (str): The key of the step that runs now, in the steps of the part.
        title (str): What that step does, in words; ``""`` between two steps.
        stopping (bool): Whether the person asked to end the chain after the running step.
        last (str): The end of the step before, in one line; ``""`` before the first.
        ran (list[str]): The keys of the steps that this chain has run, in order. A caller
            that must not repeat a step whose file may stay absent (an agent that wrote
            nothing) reads it.
    """

    part: int
    key: str = ""
    title: str = ""
    stopping: bool = False
    last: str = ""
    ran: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Ended:
    """How the last chain ended, for the page Study.

    Attributes:
        part (int): The part that the chain took.
        sentence (str): What stopped it, in one sentence; ``""`` if the part is complete.
        failed (bool): Whether a step failed or deviated, as against a stop by request or a
            step that is the person's.
        at (str): The state of the guide at which it stopped.
        last (str): The end of the last step that ran, in one line.
    """

    part: int
    sentence: str
    failed: bool = False
    at: str = ""
    last: str = ""


@dataclass(frozen=True)
class Step:
    """The next step of a chain: what it is and how it runs.

    Attributes:
        key (str): The key of the step in its part.
        title (str): What it does, in words, for the line of the page.
        run (Callable[[], Job]): Runs it to its end and returns the ended job.
        accept (tuple[str, ...]): The exit classes with which the chain goes on. A rejected
            candidate is a ``result`` and is no failure of a run or a score. Any other end stops.
    """

    key: str
    title: str
    run: Callable[[], Job]
    accept: tuple[str, ...] = ("ok",)


@dataclass(frozen=True)
class Halt:
    """The chain ends here: a step that is the person's, or what cannot start."""

    sentence: str
    failed: bool = False
    at: str = ""


Advance = Callable[[App, "state.StudyState"], "Step | Halt"]

WAIT = 0.2
"""Seconds between two looks at the project while another action runs."""

_PRESS = threading.Lock()
"""Held while `press` tests and sets `App.chain`, so that two presses start one chain."""


def _fingerprint(now: state.StudyState) -> tuple[object, ...]:
    """What the state of the study says about its progress: if a step ends and this is the
    same, the step changed nothing that the state looks at."""
    return (
        now.part, now.step, now.action.state, now.action.title, now.stages, now.rows,
        now.changed, now.pushing,
    )  # fmt: skip


def press(app: App, part: int, advance: Advance) -> str:
    """Start the chain of `part`; returns the reason if none was started."""
    with _PRESS:
        if (running := app.chain) is not None:
            return f"The chain of {parts.PARTS[running.part].name} runs already."
        chain = Chain(part)
        app.chain, app.ended = chain, None
    if app.store.on_work is not None:
        app.store.on_work("chain")  # whoever must not run beside a step is stopped now
    threading.Thread(target=_loop, args=(app, chain, advance), daemon=True).start()
    return ""


def stop_after(app: App) -> None:
    """End the chain after the step that runs now."""
    if app.chain is not None:
        app.chain.stopping = True


def _how(job: Job) -> str:
    """How a step ended, for the sentence of the page: ``failed (the reason)``, and for a run
    that ended with the summary ``aborted: network``, ``aborted (network)``: it is the machine
    that failed, and the run is recorded as aborted."""
    abort = job.summary.removeprefix("aborted: ")
    if abort != job.summary:
        return f"aborted ({abort})"
    return f"{job.exit_class} ({job.summary})"


def _loop(app: App, chain: Chain, advance: Advance) -> None:
    name = parts.PARTS[chain.part].name
    ended = Ended(chain.part, "")
    last: tuple[str, tuple[object, ...]] | None = None

    def end(sentence: str, failed: bool = False, at: str = "") -> Ended:
        return Ended(chain.part, sentence, failed, at, chain.last)

    try:
        while True:
            if chain.stopping:
                ended = end(f"{name} stopped, as you asked.")
                break
            now = state.study_state(app.project, app.store.current())
            if now is None:
                ended = end("The records of the project do not load.", True)
            elif now.part != chain.part or now.finished:
                ended = end("")
            elif now.action.state == "running":
                chain.title = "waiting for the step that runs"
                threading.Event().wait(WAIT)
                continue
            elif isinstance(got := advance(app, now), Halt):
                ended = end(got.sentence, got.failed, got.at)
            elif (got.key, _fingerprint(now)) == last:
                ended = end(
                    f"{got.title} ended without changing the study; the part stops here.",
                    True,
                    now.action.state,
                )
            else:
                chain.key, chain.title = got.key, got.title
                last = (got.key, _fingerprint(now))
                job = got.run()
                chain.ran.append(got.key)
                chain.title = ""
                chain.last = f"{job.title}, {job.summary or job.exit_class}."
                if job.exit_class not in got.accept:
                    ended = end(
                        f"{job.title} ended {_how(job)}, so nothing after it has run.",
                        True,
                        now.action.state,
                    )
                elif chain.stopping:
                    ended = end(f"{name} stopped after {job.title}, as you asked.")
                else:
                    continue
            break
    except Exception as exc:  # noqa: BLE001 - a crash ends the chain and is shown
        ended = end(f"{name} stopped: {type(exc).__name__}: {exc}", True)
    finally:
        app.chain, app.ended = None, ended
