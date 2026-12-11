# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Fixtures and helpers for the tests of the long steps: a project in a subdirectory of its
repository, a browser on a server for it, and fixture files of reports and runs."""

from __future__ import annotations

import time
from pathlib import Path

from babregen import load_spec
from babregen.review import dump
from conftest import git
from gate_project import mutation_report

from babregen_slm.ui import steps

UNIT = "samplepkg.core.calc"
MODULE = "src/samplepkg/core/calc.py"


def job_id(reply) -> str:
    assert reply.status == 303, reply.body
    return reply.headers["location"].rsplit("/", 1)[1]


def finish(browser, job: str, seconds: float = 120):
    store = browser.server.app.store
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        done = store.get(job)
        if not done.running:
            return done
        time.sleep(0.1)
    raise AssertionError("the job did not end")


def context(sub, **more) -> steps.Context:
    return steps.Context(sub, load_spec(sub), ("samplepkg.core",), **more)


def values(step, **given):
    base = {f.name: "" for f in step.fields}
    base.update({f.name: False for f in step.fields if f.kind == "check"})
    return {**base, **given}


def fixture_report(
    sub,
    name="regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml",
    survivors=2,
    **change,
):
    data = (
        mutation_report(sub, survivors)
        | {"base": git(sub, "rev-parse", "HEAD")}
        | change
    )
    path = sub / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump("mutation", data), encoding="utf-8")
    return path


def run_toml(directory: Path, **top) -> None:
    directory.mkdir(parents=True)
    head = {
        "unit": "core.calc",
        "protocol": "score",
        "status": "completed",
        "accepted": False,
        "rule": "accept/1",
    } | top
    lines = [
        f"{k} = {v!r}".replace("True", "true")
        .replace("False", "false")
        .replace("'", '"')
        for k, v in head.items()
    ]
    lines += [
        "",
        "[[attempt]]",
        "n = 1",
        "wrote_module = true",
        "evaluations_passed = 3",
        "evaluations_failed = 1",
        "evaluations_errors = 0",
    ]
    lines += [
        "",
        "[final]",
        "attempt = 1",
        "unit_tests_passed = 2",
        "unit_tests_failed = 0",
        "unit_tests_errors = 0",
        "dependents_passed = 1",
        "dependents_failed = 0",
    ]
    (directory / "run.toml").write_text("\n".join(lines) + "\n")
    (directory / "candidate.py").write_text("x = 1\n")
