# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Durable evaluations of the unit babregen_slm.ui.jobs (regen/units/ui.jobs.toml).

The job store: records below the git directory, the project lock and the interruption
after a restart. They bind to the public contract and build every file below a temporary
directory.
"""

from __future__ import annotations

import json
import stat
import threading
import tomllib

import pytest
from babregen._tools import ConfigurationError

from babregen_slm.ui.jobs import JOB_ID, Busy, JobStore, Outcome

pytestmark = pytest.mark.regen


def test_a_job_has_an_id_a_directory_and_two_files(tmp_path):
    store = JobStore(tmp_path)
    job = store.run(
        "demo",
        "A demo",
        {"names": ["a", "b"], "n": 3, "flag": True, "text": 'q"uote'},
        lambda: Outcome("ok", "done", message="hello", files=("regen/x.toml",)),
    )
    assert JOB_ID.fullmatch(job.id)
    directory = tmp_path / "jobs" / job.id
    record = tomllib.loads((directory / "job.toml").read_text())
    assert record["kind"] == "demo"
    assert record["exit_class"] == "ok"
    assert record["files"] == ["regen/x.toml"]
    assert record["inputs"] == {
        "names": ["a", "b"],
        "n": 3,
        "flag": True,
        "text": 'q"uote',
    }
    assert record["started"] and record["ended"]
    assert json.loads((directory / "result.json").read_text())["message"] == "hello"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert store.get(job.id) == job
    assert store.result(job.id)["message"] == "hello"


def test_ids_sort_by_time_and_the_list_is_newest_first(tmp_path):
    store = JobStore(tmp_path)
    first = store.run("a", "a", {}, Outcome)
    second = store.run("b", "b", {}, Outcome)
    assert [j.id for j in store.all()] == sorted([first.id, second.id], reverse=True)


@pytest.mark.parametrize("bad", ["", "..", "../x", "20260101T000000Z-zzzzzz", "x" * 40])
def test_an_id_that_is_not_an_id_finds_nothing(tmp_path, bad):
    store = JobStore(tmp_path)
    assert store.get(bad) is None
    assert store.result(bad) is None


def test_a_refusal_and_a_crash_end_the_job_as_failed(tmp_path):
    store = JobStore(tmp_path)

    def refuse():
        raise ConfigurationError("not allowed")

    def crash():
        raise KeyError("boom")

    refused = store.run("a", "a", {}, refuse)
    crashed = store.run("b", "b", {}, crash)
    assert (refused.exit_class, refused.summary) == ("failed", "not allowed")
    assert crashed.exit_class == "failed"
    assert crashed.summary.startswith("crash: KeyError")
    assert "KeyError" in (tmp_path / "jobs" / crashed.id / "error.log").read_text()
    assert store.current() is None


def test_a_result_of_the_tool_is_not_a_failure(tmp_path):
    job = JobStore(tmp_path).run("a", "a", {}, lambda: Outcome("result", "2 survivors"))
    assert job.exit_class == "result"


def test_an_unknown_exit_class_is_a_bug(tmp_path):
    store = JobStore(tmp_path)
    with pytest.raises(ValueError, match="exit class"):
        store.run("a", "a", {}, lambda: Outcome("fine"))  # not a failure of the work
    assert store.current() is None


def test_a_second_action_is_refused_while_one_runs(tmp_path):
    store = JobStore(tmp_path)
    inside, release = threading.Event(), threading.Event()

    def slow():
        inside.set()
        release.wait(5)
        return Outcome()

    worker = threading.Thread(target=lambda: store.run("a", "Slow action", {}, slow))
    worker.start()
    assert inside.wait(5)
    assert store.current().title == "Slow action"
    with pytest.raises(Busy, match="another action is running: Slow action"):
        store.run("b", "b", {}, Outcome)
    release.set()
    worker.join(5)
    assert store.current() is None
    assert len(store.all()) == 1  # the refused action made no job
    assert store.run("b", "b", {}, Outcome).exit_class == "ok"


def test_a_job_without_an_end_is_interrupted_after_a_restart(tmp_path):
    store = JobStore(tmp_path)
    open_job = store.create("a", "Left open", {})
    assert store.get(open_job.id).running
    again = JobStore(tmp_path)
    ended = again.get(open_job.id)
    assert not ended.running
    assert ended.exit_class == "interrupted"
    assert ended.summary == "interrupted: the server stopped"


def test_an_unreadable_record_shows_as_a_failed_job(tmp_path):
    store = JobStore(tmp_path)
    job = store.run("a", "a", {}, Outcome)
    (tmp_path / "jobs" / job.id / "job.toml").write_text("format = 9\n")
    (shown,) = store.all()
    assert (shown.id, shown.exit_class) == (job.id, "failed")
    with pytest.raises(ConfigurationError, match="cannot read the job"):
        store.get(job.id)
