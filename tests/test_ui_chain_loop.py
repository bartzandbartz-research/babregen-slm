# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The loop of the chain with a fake study: one chain at a time, a stop that is never lost, and
no step that runs twice on a state that did not move.

    uv run pytest tests/test_ui_chain_loop.py
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from babregen_slm.ui import chain

pytestmark = pytest.mark.regen

STUDY_STATE = "babregen_slm.ui.state.study_state"


def _job(exit_class: str = "ok") -> SimpleNamespace:
    return SimpleNamespace(title="A step", summary="done", exit_class=exit_class)


def _now(part: int = 0, action: str = "setup", marker: int = 0):
    return SimpleNamespace(
        part=part, finished=False, closed=False, step="s", changed=0, pushing=False, rows=(),
        action=SimpleNamespace(state=action, title="t"), stages=(marker,),
    )  # fmt: skip


class _App(SimpleNamespace):
    """An app whose empty `chain` is slow to read, so that two presses that test it at once
    both see it empty unless the press guards the test."""

    _chain = None

    def _get(self):
        value = self._chain
        if value is None:
            time.sleep(0.05)
        return value

    def _set(self, value):
        self._chain = value

    chain = property(_get, _set)


def _app():
    return _App(
        project=None,
        store=SimpleNamespace(current=lambda: None, on_work=None),
        ended=None,
    )


def _wait_ended(app, seconds: float = 5.0) -> None:
    end = time.monotonic() + seconds
    while app._chain is not None and time.monotonic() < end:
        time.sleep(0.01)
    assert app._chain is None, "the chain did not end"


def test_two_presses_at_once_start_one_chain(monkeypatch):
    app = _app()
    gate = threading.Event()
    started = []

    def study_state(project, current):
        started.append(1)
        gate.wait(5)
        # no state: the chain ends

    monkeypatch.setattr(STUDY_STATE, study_state)
    barrier = threading.Barrier(2)
    answers: list[str] = []

    def pressing() -> None:
        barrier.wait()
        answers.append(chain.press(app, 0, lambda a, n: chain.Halt("x")))

    threads = [threading.Thread(target=pressing) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)
    gate.set()
    _wait_ended(app)
    assert sorted(answers) == ["", "The chain of Prepare runs already."]
    assert len(started) == 1


def test_a_stop_asked_while_the_chain_waits_starts_no_step(monkeypatch):
    app = _app()
    states = {"action": "running"}
    ran = []
    monkeypatch.setattr(STUDY_STATE, lambda project, current: _now(0, states["action"]))

    def advance(a, now):
        def run():
            ran.append(1)
            return _job()

        return chain.Step("one", "One", run)

    chain.press(app, 0, advance)
    end = time.monotonic() + 5
    while app._chain is None or app._chain.title != "waiting for the step that runs":
        assert time.monotonic() < end
        time.sleep(0.01)
    chain.stop_after(app)
    states["action"] = "setup"  # the other action ends
    _wait_ended(app)
    assert ran == []
    assert app.ended is not None and not app.ended.failed


def test_a_stop_pressed_after_the_test_of_a_step_is_not_lost(monkeypatch):
    app = _app()
    ran = []
    monkeypatch.setattr(STUDY_STATE, lambda p, c: _now(0, "setup", len(ran)))

    def advance(a, now):
        if len(ran) >= 5:
            return chain.Halt("enough")

        def run():
            ran.append(1)
            return _job()

        return chain.Step("s", "S", run)

    class Late(chain.Chain):
        """The person presses Stop right after the first test of the flag that follows a
        step."""

        flipped = False
        _stop = False

        @property
        def stopping(self):
            value = self._stop
            if self.ran and not self.flipped:
                self.flipped = True
                self._stop = True
            return value

        @stopping.setter
        def stopping(self, value):
            self._stop = value

    monkeypatch.setattr(chain, "Chain", Late)
    chain.press(app, 0, advance)
    _wait_ended(app)
    assert ran == [1]
    assert not app.ended.failed


def test_a_step_that_ends_ok_and_changes_nothing_is_not_run_twice(monkeypatch):
    app = _app()
    ran = []
    monkeypatch.setattr(STUDY_STATE, lambda p, c: _now(0, "setup", 7))

    def advance(a, now):
        def run():
            ran.append(1)
            return _job()

        return chain.Step("model", "write model-sha256.txt", run)

    chain.press(app, 0, advance)
    _wait_ended(app)
    assert ran == [1]
    assert app.ended.failed
    assert (
        "write model-sha256.txt ended without changing the study" in app.ended.sentence
    )
    assert app.ended.sentence.endswith("the part stops here.")


def test_a_step_that_moves_the_state_may_run_again(monkeypatch):
    app = _app()
    ran = []
    monkeypatch.setattr(STUDY_STATE, lambda p, c: _now(0, "runs", len(ran)))

    def advance(a, now):
        if len(ran) == 3:
            return chain.Halt("done")

        def run():
            ran.append(1)
            return _job()

        return chain.Step("runs", "run", run)

    chain.press(app, 0, advance)
    _wait_ended(app)
    assert len(ran) == 3 and not app.ended.failed
