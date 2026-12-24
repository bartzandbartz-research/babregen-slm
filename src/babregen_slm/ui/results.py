# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The results of the long commands, read from the files that the commands wrote.

A long job runs ``mutate``, ``score``, ``run`` or ``rescore`` as a subprocess. When it has ended, the
functions here read what the command wrote below ``regen/runs/``, the mutation report or
``run.toml``, and make the tables, the texts and the list of files of the result page from
those files; nothing is taken from the terminal output. The page Study finds the same files
again after a restart of the server, so the job record is not the only place of a result.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from babregen_slm.ui.jobs import Job, Outcome
from babregen_slm.ui.project import by_number, read_toml

__all__ = [
    "MAX_DIFFS",
    "MAX_FILES",
    "collect_local",
    "collect_mutate",
    "collect_prepare",
    "collect_rescore",
    "collect_score",
    "free_path",
    "run_dirs",
    "unseen",
]

MAX_FILES = 200
"""The most files of one run that a job lists for its commit button. A run with more lists
none and says how many there are; nothing is cut silently."""

MAX_DIFFS = 20
"""How many survivors of a mutation report are shown with their diff."""

_NOT_RUNS = ("mutate", "gate", "coding", "context", "schemas")


def free_path(directory: Path, stem: str, suffix: str) -> Path:
    """A path in `directory` that does not exist: ``stem+suffix``, else ``stem-r2+suffix``,
    ``-r3``, so that a repeated run never overwrites an earlier one."""
    path, k = directory / f"{stem}{suffix}", 2
    while path.exists():
        path, k = directory / f"{stem}-r{k}{suffix}", k + 1
    return path


def _files_below(root: Path, directory: Path) -> list[str]:
    """Every file below `directory`, as paths below the project; a ``sealed``
    directory is not entered."""
    found: list[str] = []
    for here, dirs, files in os.walk(directory):
        dirs[:] = sorted(d for d in dirs if d != "sealed")
        found += [
            (Path(here) / name).relative_to(root).as_posix() for name in sorted(files)
        ]
    return found


def collect_mutate(root: Path, out: str) -> Callable[[int], Outcome]:
    """The collector of a ``mutate`` job that was told to write the report `out`."""

    def collect(code: int) -> Outcome:
        path = root / out
        if not path.is_file():
            return Outcome(message="The command wrote no report.")
        data = read_toml(path)
        planted, killed = int(data["planted"]), int(data["killed"])
        survivors = [m for m in data.get("mutant", []) if not m.get("killed")]
        facts = [[
            data["unit"], data["module"], planted, killed, len(survivors),
            "yes" if data.get("dirty") else "no", str(data.get("base", ""))[:12],
        ]]  # fmt: skip
        tables = [
            {
                "title": "Mutation report",
                "headers": [
                    "unit",
                    "module",
                    "planted",
                    "killed",
                    "survivors",
                    "dirty",
                    "base",
                ],
                "rows": facts,
            }
        ]
        texts = []
        if survivors:
            rows = [
                [
                    m["id"],
                    m["line"],
                    m["operator"],
                    f"{m['original']} -> {m['mutated']}",
                ]
                for m in survivors
            ]
            tables.append(
                {
                    "title": "Survivors",
                    "headers": ["id", "line", "operator", "change"],
                    "rows": rows,
                }
            )
            texts = [
                {
                    "title": f"{m['id']} at line {m['line']}",
                    "text": str(m.get("diff", "")),
                }
                for m in survivors[:MAX_DIFFS]
            ]
        return Outcome(
            summary=f"{killed} of {planted} mutants killed",
            message=f"The report is {out}.",
            tables=tuple(tables),
            texts=tuple(texts),
            files=(out,),
        )

    return collect


def _run_tables(data: dict) -> tuple[dict, ...]:
    head = [
        [
            data.get("unit", ""), data.get("protocol", ""), data.get("status", ""),
            str(data.get("accepted", "")), data.get("rule", ""),
            data.get("abort_class", ""), data.get("abort_reason", ""),
        ]
    ]  # fmt: skip
    tables = [
        {
            "title": "Run",
            "headers": [
                "unit",
                "protocol",
                "status",
                "accepted",
                "rule",
                "abort class",
                "abort reason",
            ],
            "rows": head,
        }
    ]
    # The skipped count exists from babregen 0.17.0 on, whose rule accept/2 rejects a run for
    # it: without the column such a run is rejected with no visible reason. A run record of an
    # older release has no such key, and its cell stays empty.
    attempts = [
        [a.get("n"), a.get("wrote_module"), a.get("evaluations_passed", ""),
         a.get("evaluations_failed", ""), a.get("evaluations_errors", ""),
         a.get("evaluations_skipped", "")]
        for a in data.get("attempt", [])
    ]  # fmt: skip
    if attempts:
        tables.append(
            {
                "title": "Attempts",
                "headers": [
                    "attempt",
                    "wrote a module",
                    "evaluations passed",
                    "failed",
                    "errors",
                    "skipped",
                ],
                "rows": attempts,
            }
        )
    generator = data.get("generator")
    if isinstance(generator, dict):
        keys = ("model", "template", "reasoning", "context_length", "temperature",
                "top_p", "top_k", "seed")  # fmt: skip
        tables.append(
            {
                "title": "Generator, as the run recorded it",
                "headers": [k.replace("_", " ") for k in keys],
                "rows": [[generator.get(k, "") for k in keys]],
            }
        )
    canary = data.get("canary")
    if isinstance(canary, dict):
        listed = lambda value: ", ".join(str(x) for x in value) or "none"
        remotes = data.get("egress", {}).get("remotes", [])
        tables.append(
            {
                "title": "Canary: what the driver recorded",
                "headers": ["tools offered", "files after the session", "remotes"],
                "rows": [
                    [
                        listed(canary.get("tools_offered", [])),
                        listed(canary.get("files_after", [])),
                        listed(remotes),
                    ]
                ],
            }
        )
    final = data.get("final")
    if final:
        keys = ("attempt", "unit_tests_passed", "unit_tests_failed", "unit_tests_errors",
                "unit_tests_skipped", "dependents_passed", "dependents_failed")  # fmt: skip
        tables.append(
            {
                "title": "Final module",
                "headers": list(keys),
                "rows": [[final.get(k, "") for k in keys]],
            }
        )
    return tuple(tables)


def _run_outcome(root: Path, directories: list[str]) -> Outcome:
    if not directories:
        return Outcome(message="The command wrote no run directory.")
    first = root / directories[0] / "run.toml"
    data = read_toml(first) if first.is_file() else {}
    aborted = data.get("status") == "aborted"
    message = "The run is " + ", ".join(directories) + "."
    if aborted:
        summary = f"aborted: {data.get('abort_class', '')}"
        message += " " + ABORTED
    elif "accepted" in data:
        summary = "accepted" if data["accepted"] else "rejected"
    elif data:
        summary = str(data.get("status", "finished"))
    else:
        # no word of the collector: the job says how the command ended
        summary = ""
        message = f"The directory {directories[0]} has no run.toml. {NO_RECORD}"
    files, message = _listed(root, directories, message)
    return Outcome(
        summary=summary,
        message=message,
        tables=_run_tables(data) if data else (),
        files=files,
        recorded=aborted,
    )


ABORTED = (
    "It is recorded as aborted: the session failed, which is no verdict on the model. "
    "The abort class says why. A new run of the same unit and seed is the next try."
)
"""What the result page says below an aborted run."""

NO_RECORD = (
    "The command ended before it recorded a run, so neither the page Study nor babregen "
    "report counts this directory."
)
"""What the result page says of a run directory without ``run.toml``."""


def unseen(root: Path, job: Job) -> Outcome | None:
    """The result of a job whose command ended while no server ran, read from the files
    that the command was told to write. The exit code is not known, so only a result that
    names its own verdict is taken: the record of a run (``score``, ``run``) and a
    mutation report. ``None`` for every other job and for a result that is not there."""
    out = job.inputs.get("out")
    if not isinstance(out, str) or not out:
        return None
    if job.kind in ("score", "run"):
        if not (root / out / "run.toml").is_file():
            return None
        outcome = _run_outcome(root, [out])
        kind = {"accepted": "ok", "rejected": "result"}.get(outcome.summary, "failed")
        return replace(outcome, exit_class=kind)
    if job.kind == "mutate":
        if not (root / out).is_file():
            return None
        outcome = collect_mutate(root, out)(0)
        survivors = any(t.get("title") == "Survivors" for t in outcome.tables)
        return replace(outcome, exit_class="result" if survivors else "ok")
    return None


def _listed(
    root: Path, directories: list[str], message: str
) -> tuple[tuple[str, ...], str]:
    """The files below `directories` for the commit button, and `message` with a sentence
    added if there are more than `MAX_FILES`: then none is listed."""
    files = [f for d in directories for f in _files_below(root, root / d)]
    if len(files) > MAX_FILES:
        # No silent cut: a list that leaves files out would let one commit take part of a run.
        message += (
            f" It wrote {len(files)} files, more than the {MAX_FILES} that the commit button "
            "of one job handles, so none is listed and there is no button. Commit them "
            "in a terminal."
        )
        files = []
    return tuple(files), message


def collect_report(root: Path, study: str) -> Callable[[int], Outcome]:
    """The collector of a ``report`` job for the study directory `study`: the report as
    Markdown and as one HTML page, and the files of the charts below ``figures/``, for
    the commit button of the job."""

    def collect(code: int) -> Outcome:
        files = tuple(
            f"{study}/{name}"
            for name in ("REPORT.html", "REPORT.md")
            if (root / study / name).is_file()
        ) + tuple(
            f"{study}/figures/{path.name}"
            for path in sorted((root / study / "figures").glob("*"))
            if path.is_file()
        )
        if code != 0 or not files:
            return Outcome(message="The command wrote no report.")
        return Outcome(
            summary="report written",
            message=f"The report is {study}/REPORT.md, and {study}/REPORT.html holds "
            "it as one page with the charts. Open the page in a browser from the "
            "directory. The button below commits both files and the figures.",
            files=files,
        )

    return collect


def collect_prepare(
    kind: str, rate: str, out: str, page: str
) -> Callable[[int], Outcome]:
    """The collector of a ``gate prepare`` or ``coding prepare`` job for the directory
    `out`, whose page the interface serves at the address `page`; `rate` is the words of
    the action of the person.

    It reads nothing: the counts are in the log of the job, which babregen wrote and which
    holds counts only, and the directory below ``sealed/`` is never opened or listed. No file
    is listed for a commit button either, because the submission of the page commits the
    directory in one commit.
    """

    def collect(code: int) -> Outcome:
        if code == 0:
            opens = {
                "text": rate,
                "href": page,
                "lead": "The page opens in a tab of its own, and this tab stays as it is. "
                "Answer there, and press Submit the answers at the end of the page: the "
                f"one submission takes the answers in and commits the {kind}.",
                "new_tab": True,
            }
            return Outcome(
                summary=f"the {kind} is sealed and its page is built",
                message=f"The {kind} {out} is sealed and its page is built. The log above "
                "shows the counts and nothing else. The next action is yours: "
                f"{rate[:1].lower()}{rate[1:]} on the page, in the browser. No command of "
                "a terminal is needed.",
                next=(opens,),
            )
        return Outcome(
            message=f"The preparation of {out} did not end. What is made already is not "
            "made again, so a new press goes on where it stopped. The log of the "
            "proposer is kept below sealed/ in the directory and is not shown here: it "
            "can hold an answer and a reason.",
        )

    return collect


def collect_score(root: Path, out: str) -> Callable[[int], Outcome]:
    """The collector of a ``score`` job that was told to write the run directory `out`."""
    return lambda code: _run_outcome(
        root, [out] if (root / out / "run.toml").is_file() else []
    )


def run_dirs(root: Path) -> set[str]:
    """The directories directly below ``regen/runs/`` that are no fixed place of another
    kind of result: the run directories, also one that a stopped command left without a
    ``run.toml``."""
    base = root / "regen" / "runs"
    if not base.is_dir():
        return set()
    return {
        p.relative_to(root).as_posix()
        for p in base.iterdir()
        if p.is_dir() and p.name not in _NOT_RUNS
    }


def collect_local(
    root: Path, before: set[str], out: str = ""
) -> Callable[[int], Outcome]:
    """The collector of a ``run`` job: the run directory `out` that it was told to write,
    or without one the run directories that are new since `before`."""
    if out:
        return lambda code: _run_outcome(root, [out] if (root / out).is_dir() else [])
    return lambda code: _run_outcome(
        root, sorted(run_dirs(root) - before, key=by_number)
    )


def collect_rescore(root: Path, study: str, out: str) -> Callable[[int], Outcome]:
    """The collector of a ``rescore`` job that was told to keep the rescored runs of the
    study directory `study` below `out`: one row for each rescored run, with the verdict
    that the run recorded and the verdict of its rescored copy, in the order of the names
    of the runs with digits as numbers. Whether every run is
    reproduced is the exit code of the command, which also compares the counts."""

    def verdict(path: Path) -> str:
        data = read_toml(path) if path.is_file() else {}
        return {True: "accepted", False: "rejected"}.get(data.get("accepted"), "none")

    def collect(code: int) -> Outcome:
        kept = sorted((root / out).glob("*/run.toml"), key=by_number)
        if not kept:
            return Outcome(message="The command kept no rescored run.")
        rows = [
            [
                path.parent.name,
                verdict(root / study / path.parent.name / "run.toml"),
                verdict(path),
            ]
            for path in kept
        ]
        said = {0: "every run is reproduced", 1: "at least one run differs"}
        files, message = _listed(root, [out], f"The rescored runs are below {out}.")
        return Outcome(
            summary=f"runs rescored: {len(rows)}, {said.get(code, 'the command failed')}",
            message=message,
            tables=(
                {
                    "title": "Rescored runs",
                    "headers": ["run", "recorded", "rescored"],
                    "rows": rows,
                },
            ),
            files=files,
        )

    return collect
