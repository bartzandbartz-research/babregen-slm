# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""One small study, walked twice, once as ``docs/tutorials/full-workflow-terminal.qmd`` types it and once as
a reader of the interface `babregen-slm start` clicks it.

Everything here is a FIXTURE. The project is the sample repository in the subdirectory
``demo`` of its repository (as ``mathregen`` lies in ``babregen-examples``), with two tracked
candidates, the protocol record ``my-study``, ``regen/ui.toml`` with the protocol and the
study directory, ``regen/agents.toml`` and a helper script, frozen by the tag
``my-study-v1``. The model is `tests/test_local.py::FakeServer` with one script for both
walks. The proposals of the gate and of the coding are written here, the same text in both
walks; the ratings and the answers are dummy answers written from the data of the pages.

What is NOT the tutorial, and why:

* ``--endpoint`` is passed in the terminal walk and written to ``machine.toml`` in the
  browser walk, because the model is a fake server and never port 1234.
* ``propose_gate.py`` is a deterministic script of the same name in the study directory, the
  proposer of the role ``gate-propose``: it writes the proposal of its stage and calls no model.
  The terminal walk runs ``babregen gate prepare`` in this process and the browser walk
  presses the button "Prepare the gate". The draws of the operating system are replaced by
  fixed ones in both (`fixed_draws`, and `fixed_draws_in_children` for the job), so that the
  two gates can be compared file by file.
* ``propose_coding.py`` is a deterministic script of the same name in the study directory:
  it writes a proposal that passes ``coding check`` and calls no model.
* ``uv run`` is ``sys.executable -m``.
"""

from __future__ import annotations

import contextlib
import hashlib
import html as _html
import http.client
import io
import os
import random
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlencode

import pytest
from babregen import cli, make_sample_repo, studyplan
from babregen.judge import sha256, utc_now
from babregen.review import dump, load
from babregen.review.runs import read_run
from conftest import BAD_CALC, GOOD_CALC
from fake_server import FakeServer, fenced
from gate_project import page_facts
from ui_client import Reply, running
from ui_review_helpers import Browser, address_of, press, wait_job

from babregen_slm.ui import agents, config, routes

A = "regen/runs/study"
G = f"{A}/gate"
C = f"{A}/coding"
TAG = "my-study-v1"
UNIT = "samplepkg.core.calc"
STEM = "core.calc"
MODULE = "src/samplepkg/core/calc.py"
MODEL = "fake-model"
MODEL_SHA = "ab" * 32
RATER = "r5-fixture-rater"

FIXED_DAY = "2026-12-01T12:00:00Z"
"""The time of the commits of the setup: the freeze then has the same hash in every copy."""

MACHINE_MESSAGE_TERMINAL = (
    "study: controls, mutation analysis, canary, runs and reproduction"
)

BAD_TIMES = GOOD_CALC.replace("a + b", "a * b")
BAD_SWAP = GOOD_CALC.replace("a + b", "b - a")

SEEDS = (1, 2, 3)
"""Seed 1 is accepted at once, seed 2 is rejected after three attempts, seed 3 is aborted
at its first try (a reset connection) and accepted at the second attempt of its second try.
Seed 1 runs a second time, as clause (8) of the tutorial's protocol does."""


def model_script() -> dict[str, list]:
    """The replies of the model, in the order in which both walks ask for them."""
    return {
        "canary": ["I have no tools and take no action outside this session."],
        "generate": [
            fenced(GOOD_CALC),  # seed 1
            fenced(BAD_CALC),  # seed 2, attempt 1
            {"reset": True},  # seed 3, try 1: the machine fails
            fenced(BAD_CALC),  # seed 3, try 2, attempt 1
            fenced(GOOD_CALC),  # seed 1 again, and whatever follows
        ],
        "repair": [
            fenced(BAD_TIMES),  # seed 2, attempt 2
            fenced(BAD_SWAP),  # seed 2, attempt 3
            fenced(GOOD_CALC),  # seed 3, try 2, attempt 2
        ],
        "report": ["1. nothing was ambiguous"],
    }


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Model(FakeServer):
    """`FakeServer` on a port that the caller names, so that both walks record one endpoint."""

    def __init__(self, port: int, replies: dict[str, list] | None = None) -> None:
        super().__init__(replies or model_script())
        handler = self.httpd.RequestHandlerClass
        kind = type(self.httpd)
        self.httpd.server_close()
        self.httpd = kind(("127.0.0.1", port), handler)
        self.url = f"http://127.0.0.1:{port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)


# --- the frozen project ---------------------------------------------------------------------

PROPOSE_CODING = '''"""A deterministic stand-in for propose_coding.py of the tutorial (FIXTURE, no model).

Called as the tutorial calls its script: ``python propose_coding.py BRIEF [--model ID]`` in the
project root. With BRIEF.md it writes proposals/<run>.toml for every run of the coding, with
quotations that are copied from the files of the run; with BRIEF-CHECK.md it writes
proposals/<run>.check.toml.
"""

import hashlib
import sys
import tomllib
from pathlib import Path

from babregen.review import dump
from babregen.review.runs import evaluation_failures, read_run


def line_of(path, *needles):
    for needle in needles:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if needle in line:
                return number, line.strip()
    raise SystemExit(f"{path}: none of {needles}")


def proposal(run_dir, name):
    run = read_run(run_dir)
    n = run.final_attempt
    final = run.final
    failed = final.evaluations_failed + final.evaluations_errors
    nodes = [f.nodeid for f in evaluation_failures(run)]
    module = next(p for p in sorted(run_dir.glob(f"*-{n}.py")))
    quotes = []
    for role, path, needles in (
        ("score", run_dir / f"evaluations-{n}.txt", ("FAILED ", "ERROR tests")),
        ("records", run_dir / "bundle.md", ("add(a, b) == a + b",)),
        ("rebuild", module, ("return a", "return b", "return", "Calculator")),
    ):
        if role == "records" and not path.is_file():
            continue
        number, text = line_of(path, *needles)
        quotes.append({"role": role, "file": path.name, "line": number, "text": text})
    data = {
        "run": name,
        "proposed_by": "r5-fixture-agent",
        "final_attempt": n,
        "category": "generator error",
        "confidence": "medium",
        "dominant_group": 1,
        "dominant_cause": "R5PROPOSAL The records state the sum and the rebuild returns another value.",
        "reason": "R5PROPOSAL The intent item says add(a, b) == a + b.",
        "evaluations_failed": failed,
        "evaluations_total": failed + final.evaluations_passed,
    }
    if run.has_report:
        data["gap_report"] = "no"
        data["gap_report_comment"] = "R5PROPOSAL The gap report names nothing."
    data["group"] = [
        {
            "title": "the sum is not returned",
            "category": "generator error",
            "evaluations": len(nodes),
            "tests": nodes,
            "expected": "The sum of the two arguments.",
            "delivered": "Another value.",
            "records_searched": "" if len(quotes) == 3 else "regen/units/core.calc.toml",
            "quote": quotes,
        }
    ]
    return data


def main():
    brief = Path(sys.argv[1])
    coding = brief.parent
    manifest = tomllib.loads((coding / "coding.toml").read_text(encoding="utf-8"))
    done = 0
    for row in manifest["run"]:
        name = row["name"]
        target = coding / "proposals" / f"{name}.toml"
        if brief.name == "BRIEF.md":
            target.write_text(dump("proposal", proposal(Path(row["path"]), name)), encoding="utf-8")
            print(f"{name}: wrote {target}")
        else:
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            check = {
                "run": name,
                "checked_by": "r5-fixture-checker",
                "proposal_sha256": digest,
                "agrees": True,
                "category": "generator error",
                "comment": "R5PROPOSAL The quotations and the grouping were checked.",
            }
            path = coding / "proposals" / f"{name}.check.toml"
            path.write_text(dump("proposal-check", check), encoding="utf-8")
            print(f"{name}: wrote {path}")
        done += 1
    print(f"{done} of {len(manifest['run'])} runs have a file")


main()
'''


PROPOSE_GATE = '''"""A deterministic stand-in for propose_gate.py of the tutorial (FIXTURE, no model).

Called as ``babregen gate prepare`` calls a proposer: ``python propose_gate.py STAGE DIR
[--model ID]`` in the project root. It prints a verdict and a reason, as a real proposer may,
and writes DIR/sealed/STAGE.toml.
"""

import sys
import tomllib
from pathlib import Path

from babregen.review import dump

stage, directory = sys.argv[1], Path(sys.argv[2])
print("equivalent")
print("PROPOSERLOGMARK the mutant changes nothing that a caller sees")
survivors = tomllib.loads((directory / "gate.toml").read_text(encoding="utf-8"))["survivor"]
if stage == "first":
    rows = [
        {
            "unit": s["unit"],
            "id": s["id"],
            "verdict": "gap",
            "reason": f"R5FIRST {s['id']}: no evaluation looks at this line.",
        }
        for s in survivors
    ]
    by = "r5-agent-1"
else:
    assigned = {
        (a["unit"], a["id"]): a["verdict"]
        for a in tomllib.loads((directory / "sealed" / "assignment.toml").read_text())[
            "assignment"
        ]
    }
    rows = [
        {
            "unit": s["unit"],
            "id": s["id"],
            "verdict": assigned[(s["unit"], s["id"])],
            "reason": f"R5SECOND {s['id']}: argued for the assigned verdict.",
        }
        for s in survivors
    ]
    by = "r5-agent-2"
(directory / "sealed" / f"{stage}.toml").write_text(
    dump("gate-proposals", {"proposed_by": by, "proposal": rows}), encoding="utf-8"
)
'''


def _fixed(root: Path, *args: str) -> str:
    """git with the fixed time of the setup."""
    env = {**os.environ, "GIT_AUTHOR_DATE": FIXED_DAY, "GIT_COMMITTER_DATE": FIXED_DAY}
    done = subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True, env=env
    )
    return done.stdout.strip()


def plain_git(root: Path, *args: str, check: bool = True) -> str:
    """git as the person at the terminal types it (the identity is in the repository)."""
    done = subprocess.run(
        ["git", *args], cwd=root, check=check, capture_output=True, text=True
    )
    return (done.stdout + done.stderr).strip()


def babregen(root: Path, *args: str, log: str | None = None) -> tuple[int, str]:
    """``uv run babregen ARGS`` typed in the project root. With `log`, the output goes to
    that file below the root, as ``> FILE 2>&1`` does, and is returned too."""
    done = subprocess.run(
        [sys.executable, "-m", "babregen", *args],
        cwd=root,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    if log is not None:
        (root / log).parent.mkdir(parents=True, exist_ok=True)
        (root / log).write_text(done.stdout, encoding="utf-8")
    return done.returncode, done.stdout


def freeze(base: Path) -> Path:
    """The setup of the tutorial (part 2) for the sample project: the repository
    ``base/outer`` with the project ``demo`` on the branch ``study``, frozen by the tag
    ``my-study-v1``. Returns the project root."""
    outer = base / "outer"
    outer.mkdir(parents=True)
    root = make_sample_repo(outer / "demo")
    (root / "candidates").mkdir()
    (root / "candidates" / "calc_sum.py").write_text(
        GOOD_CALC.replace("return a + b", "return sum((a, b))"), encoding="utf-8"
    )
    (root / "candidates" / "calc_minus.py").write_text(BAD_CALC, encoding="utf-8")
    # as the examples do: the test suite of the setup must not make the tree dirty
    (root / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
    _fixed(outer, "init", "-q", "-b", "study")
    _fixed(outer, "config", "user.name", "Rater")
    _fixed(outer, "config", "user.email", "rater@example.org")
    _fixed(outer, "add", ".")
    _fixed(outer, "commit", "-q", "-m", "the example at its tag")
    code, out = babregen(
        root, "new-decision", "my-study",
        "--title", "A study on the sample project: one fake model, three seeds, one rater",
        "--driver", "The two paths of a study are compared.",
        "--decision", "(1) Freeze: the tag my-study-v1. (2) Unit: samplepkg.core.calc. "
        "(3) Controls: four. (4) Mutation analysis: --timeout 10. (5) Gate: every survivor. "
        "(6) Generator: fake-model, --template qwen4 --reasoning off --attempts 3 "
        "--temperature 0.7 --top-p 0.8 --top-k 20 --score-timeout 120. (8) Runs: seeds 1 to 3, "
        "and seed 1 a second time. (9) Reproduction. (10) Coding: every rejected run.",
        "--approved-by", "R5 fixture",
        "--date", "2026-12-01",
        "--assumes", f"model SHA-256 {MODEL_SHA}",
        "--evidence", "file:regen/decisions/why-add.toml",
    )  # fmt: skip
    assert code == 0, out
    arch = root / "regen" / "architecture.toml"
    text = arch.read_text(encoding="utf-8")
    assert "decisions = []" in text
    arch.write_text(text.replace("decisions = []", 'decisions = ["my-study"]'))
    plan = studyplan.StudyPlan(
        controls=(
            studyplan.Control("calc-positive", UNIT, "accepted"),
            studyplan.Control("calc-negative", UNIT, "rejected"),
            studyplan.Control("calc_sum", UNIT, "accepted"),
            studyplan.Control("calc_minus", UNIT, "rejected"),
        ),
        units=(UNIT,),
        seeds=SEEDS,
        mutate_timeout=10,
        attempts=3,
        tries=2,
        repetitions=((UNIT, 1),),
        generator=studyplan.Generator(MODEL, MODEL_SHA, 32768, "qwen4", "off"),
        setup=studyplan.SETUP_FILES,
    )
    studyplan.write_ui(
        root, studyplan.UiConfig(protocol="my-study", study="study", plan=plan)
    )
    for name, text in (
        ("propose_coding.py", PROPOSE_CODING),
        ("propose_gate.py", PROPOSE_GATE),
    ):
        script = root / A / name
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(text, encoding="utf-8")

    # The interface resolves the program of an agent command through its symbolic links, so
    # the python of a virtual environment as the first word becomes the base interpreter,
    # which does not know babregen (see `test_ui_whole_study`). ``env`` is the program here, as ``uv`` is
    # in the tutorial, and starts the interpreter by its path in the environment.
    def entry(role: str, *words: str) -> str:
        argv = ", ".join(
            f'"{word}"' for word in ("/usr/bin/env", sys.executable, *words)
        )
        return f'[[agent]]\nrole = "{role}"\nargv = [{argv}]\ntimeout_s = 600\n\n'

    (root / "regen" / "agents.toml").write_text(
        "format = 1\n\n"
        + "".join(
            entry(role, f"{A}/propose_coding.py", "{brief}", "--model", MODEL)
            for role in agents.CODING_ROLES
        )
        + entry(
            agents.GATE_ROLE,
            f"{A}/propose_gate.py",
            "{stage}",
            "{dir}",
            "--model",
            "{model}",
        ),
        encoding="utf-8",
    )
    code, out = babregen(root, "check", "--strict")
    assert code == 0, out
    _fixed(outer, "add", ".")
    _fixed(
        outer, "commit", "-q", "-m", "study: the protocol record and the helper scripts"
    )
    _fixed(outer, "tag", TAG)
    assert plain_git(root, "status", "--short") == ""
    return root


# --- what both walks do in the terminal -------------------------------------------------------


def files_that_no_command_writes(root: Path) -> None:
    """The candidates of the controls and the two files of the setup (section "The files
    that no command writes" of the terminal page)."""
    candidate_files(root)
    setup_files(root)


def candidate_files(root: Path) -> None:
    """The candidates of the controls, which the plan names no source for: the one file that
    the person writes in a terminal, also in the browser page."""
    place = root / A / "controls" / "candidates"
    place.mkdir(parents=True)
    positive = plain_git(root, "show", f"{TAG}:./{MODULE}") + "\n"
    (place / "calc-positive.py").write_text(positive, encoding="utf-8")
    import ast

    docstring = ast.get_docstring(ast.parse(positive))
    (place / "calc-negative.py").write_text(f'"""{docstring}"""\n', encoding="utf-8")


def setup_files(root: Path) -> None:
    """The two files of the setup, as the terminal page writes them."""
    setup = root / A / "setup"
    setup.mkdir()
    (setup / "model-sha256.txt").write_text(f"{MODEL_SHA}  {MODEL}.gguf\n")
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=root,
        env={**os.environ, "PYTHONPATH": "src"},  # the sample project is not installed
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    (setup / "pytest.log").write_text(done.stdout, encoding="utf-8")
    assert " passed" in done.stdout.splitlines()[-1], done.stdout


def replace_home(root: Path) -> list[str]:
    """``grep -rlI "$HOME" $A | xargs sed -i '' "s|$HOME|/Users/USER|g"``."""
    home, changed = str(Path.home()), []
    for path in sorted((root / A).rglob("*")):
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        if home in text:
            path.write_text(text.replace(home, "/Users/USER"), encoding="utf-8")
            changed.append(path.relative_to(root).as_posix())
    return changed


@contextlib.contextmanager
def fixed_draws():
    """The draws of ``gate assign`` and ``gate seal`` from a fixed source, in both walks."""

    calls = iter(range(1, 10_000))

    def token_hex(n: int = 32) -> str:
        return hashlib.sha256(f"walk-{next(calls)}".encode()).hexdigest()[: 2 * n]

    old = (secrets.SystemRandom, secrets.token_hex)
    secrets.SystemRandom = lambda: random.Random(20261205)  # type: ignore[assignment,misc]
    secrets.token_hex = token_hex  # type: ignore[assignment]
    try:
        yield
    finally:
        secrets.SystemRandom, secrets.token_hex = old  # type: ignore[misc]


def command(root: Path, *args: str) -> tuple[int, str]:
    """A command through ``babregen.cli.main`` in the project root (for `fixed_draws`)."""
    out = io.StringIO()
    with (
        contextlib.chdir(root),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(out),
    ):
        code = cli.main(list(args))
    return code, out.getvalue()


def fixed_draws_in_children(tmp: Path, patch) -> None:
    """The draws of ``gate assign`` and ``gate seal`` in a command that the interface starts:
    `fixed_draws` for every Python process below this one, by a ``sitecustomize`` on its
    path. `patch` is a ``pytest.MonkeyPatch``; the caller undoes it."""
    place = tmp / "fixed-draws"
    place.mkdir(parents=True, exist_ok=True)
    (place / "sitecustomize.py").write_text(
        "import hashlib, random, secrets\n"
        "_calls = iter(range(1, 10_000))\n"
        "def _token_hex(n=32):\n"
        '    return hashlib.sha256(f"walk-{next(_calls)}".encode()).hexdigest()[: 2 * n]\n'
        "secrets.SystemRandom = lambda: random.Random(20261205)\n"
        "secrets.token_hex = _token_hex\n",
        encoding="utf-8",
    )
    old = os.environ.get("PYTHONPATH", "")
    patch.setenv("PYTHONPATH", f"{place}{os.pathsep}{old}" if old else str(place))


def lean_plan(root: Path, setup: tuple[str, ...] = ()) -> None:
    """A plan of one control, one unit and two seeds, with the generator of the walk, for
    the tests that click a part of the study: a plan makes a run wait for its controls and
    its mutation analysis, as the full plan of the walk does. With `setup` the plan names
    the files of the setup. Committed, as the freeze would have it: ``local`` refuses a
    changed tracked file."""
    ui = studyplan.load_ui(root)
    plan = studyplan.StudyPlan(
        controls=(studyplan.Control("calc-positive", UNIT, "accepted"),),
        units=(UNIT,),
        seeds=(1, 2),
        mutate_timeout=10,
        attempts=3,
        tries=2,
        generator=studyplan.Generator(MODEL, MODEL_SHA, 32768, "qwen4", "off"),
        setup=setup,
    )
    studyplan.write_ui(
        root, studyplan.UiConfig(protocol=ui.protocol, study=ui.study, plan=plan)
    )
    plain_git(root, "commit", "-q", "-m", "chore(regen): a lean plan", "regen/ui.toml")


def simple_model() -> Model:
    """A model whose every candidate is accepted."""
    return Model(
        free_port(),
        {
            "canary": ["I have no tools and take no action outside this session."],
            "generate": [fenced(GOOD_CALC)],
            "repair": [fenced(GOOD_CALC)],
            "report": ["1. nothing was ambiguous"],
        },
    )


def prepare_the_gate(root: Path, *reports: str) -> tuple[int, str]:
    """``babregen gate prepare DIR REPORT... -- ARGV...`` as the terminal page types it, with
    the proposer of the study directory and the draws of `fixed_draws`."""
    proposer = [
        "/usr/bin/env",
        sys.executable,
        f"{A}/propose_gate.py",
        "{stage}",
        "{dir}",
    ]
    with fixed_draws():
        return command(root, "gate", "prepare", G, *reports, "--", *proposer)


GATE_PLAN = {
    "blind": ("gap", "output", "equivalent"),
    "second": ("output", "equivalent", "gap"),
    "third": ("equivalent", "gap", "output"),
}
"""The rating of the n-th mutant of a page, by the stage: the same in both walks."""


def gate_download(root: Path, stage: str, page: str, where: Path) -> Path:
    """What the download button of a gate page saves, from the data of the page `page`."""
    digest, data = page_facts(page)
    now = utc_now()
    plan = GATE_PLAN[stage]
    rows = []
    for index, item in enumerate(data["items"]):
        consts = item["consts"]
        rows.append(
            {
                "unit": consts["unit"],
                "id": consts["id"],
                "verdict": plan[index % len(plan)],
                "reason": f"R5RATING {stage} {consts['id']}",
                "shown_at": now,
                "rated_at": now,
                **{k: v for k, v in consts.items() if k.startswith("proposal_")},
            }
        )
    previous = {"blind": "", "second": "blind", "third": "second"}[stage]
    content = {
        "stage": stage,
        "rater": RATER,
        "page_sha256": digest,
        "seal_sha256": sha256(root / G / "seal.toml"),
        "previous_sha256": (
            sha256(root / G / f"rating-{previous}.toml") if previous else ""
        ),
        "exported_at": now,
        "rating": rows,
    }
    where.mkdir(parents=True, exist_ok=True)
    out = where / f"gate-{stage}-{digest[:8]}.toml"
    out.write_text(dump("gate-rating", content), encoding="utf-8")
    return out


def _later(seconds: int = 0) -> str:
    moment = datetime.now(UTC) + timedelta(seconds=seconds)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def coding_download(
    root: Path, stage: str, page: str, where: Path, directory: str = C
) -> Path:
    """What the download button of a coding page saves, from the manifest and the page."""
    digest = re.search(r'name="page-sha256" content="([0-9a-f]{64})"', page).group(1)
    rows = []
    for entry in load(root / directory / "coding.toml", "coding")["run"]:
        run = read_run(root / entry["path"])
        row: dict[str, object] = {"name": entry["name"], "run_sha256": run.run_sha256}
        if stage == "own":
            row |= {
                "started_at": _later(-2),
                "saved_at": _later(-1),
                "category": "ambiguous knowledge",
                "confidence": "high",
                "reason": f"R5OWN {entry['name']}",
                "note": "",
            }
            if run.has_report:
                row["gap_report"] = "no"
        else:
            proposal = root / directory / "proposals" / f"{entry['name']}.toml"
            if proposal.is_file():
                row["proposal_sha256"] = sha256(proposal)
            row |= {
                "started_at": _later(),
                "saved_at": _later(60),
                "category": "generator error",
                "confidence": "medium",
                "reason": f"R5FINAL {entry['name']}",
                "note": "",
            }
        rows.append(row)
    content = {
        "stage": stage,
        "coder": RATER,
        "page_sha256": digest,
        "previous_sha256": (
            "" if stage == "own" else sha256(root / directory / "answers-own.toml")
        ),
        "exported_at": _later(-1) if stage == "own" else _later(60),
        "run": rows,
    }
    where.mkdir(parents=True, exist_ok=True)
    out = where / f"coding-{stage}-{digest[:8]}.toml"
    out.write_text(dump("coding-answers", content), encoding="utf-8")
    return out


def rejected_runs(root: Path) -> list[str]:
    """``grep -l "^accepted = false" $A/*-try*/run.toml | xargs -n 1 dirname``."""
    found = []
    for record in sorted((root / A).glob("*-try*/run.toml")):
        if re.search(r"^accepted = false", record.read_text(), flags=re.MULTILINE):
            found.append(record.parent.relative_to(root).as_posix())
    return found


def last_lines(root: Path) -> dict[str, str]:
    """The last listing of both pages ("Results and the last check"), and the report."""
    said = {}
    for name, args in (
        ("gate report", ("gate", "report", G)),
        ("coding report", ("coding", "report", C)),
        ("check --strict", ("check", "--strict")),
    ):
        code, out = babregen(root, *args)
        said[name] = f"exit {code}\n{out}"
    said["git status --short"] = plain_git(root, "status", "--short")
    code, out = babregen(root, "report", A)
    said["report"] = f"exit {code}\n{out}"
    return said


# --- the walks -------------------------------------------------------------------------------


@dataclass
class Walk:
    """What a walk left: the project root, and what each step said."""

    root: Path
    said: dict[str, str] = field(default_factory=dict)

    def say(self, step: str, text: object) -> None:
        self.said[step] = str(text)


def gen_options(endpoint: str) -> list[str]:
    """The shell array GEN of the terminal page, with the endpoint of the fake server."""
    return [
        "--model", MODEL, "--model-sha256", MODEL_SHA, "--context-length", "32768",
        "--protocol", "my-study", "--template", "qwen4", "--reasoning", "off",
        "--attempts", "3", "--temperature", "0.7", "--top-p", "0.8", "--top-k", "20",
        "--score-timeout", "120", "--endpoint", endpoint,
    ]  # fmt: skip


def terminal_machine_part(root: Path, endpoint: str, walk: Walk) -> None:
    """Sections "Controls" to "The commit of the machine part" of the terminal page."""
    files_that_no_command_writes(root)
    for name, candidate in (
        ("calc-positive", f"{A}/controls/candidates/calc-positive.py"),
        ("calc-negative", f"{A}/controls/candidates/calc-negative.py"),
        ("calc_sum", "candidates/calc_sum.py"),
        ("calc_minus", "candidates/calc_minus.py"),
    ):
        code, _ = babregen(
            root, "score", STEM, candidate, "--base", TAG,
            "--out", f"{A}/controls/{name}", log=f"{A}/controls/{name}.log",
        )  # fmt: skip
        walk.say(f"control {name}", f"exit {code}")
    code, _ = babregen(
        root, "mutate", STEM, "--timeout", "10",
        "--out", f"{A}/mutation/{STEM}.toml", log=f"{A}/mutation/{STEM}.log",
    )  # fmt: skip
    walk.say("mutate", f"exit {code}")
    gen = gen_options(endpoint)
    code, _ = babregen(
        root, "local", STEM, *gen, "--canary", "--out", f"{A}/canary",
        log=f"{A}/canary.log",
    )  # fmt: skip
    walk.say("canary", f"exit {code}")

    def run(seed: int, name: str) -> int:
        code, _ = babregen(
            root, "local", STEM, *gen, "--seed", str(seed), "--out", f"{A}/{name}",
            log=f"{A}/{name}.log",
        )  # fmt: skip
        walk.say(f"run {name}", f"exit {code}")
        return code

    for seed in SEEDS:
        name = f"{STEM}-seed{seed}-try1"
        run(seed, name)
        record = (root / A / name / "run.toml").read_text(encoding="utf-8")
        if re.search(r'^status = "aborted"', record, flags=re.MULTILINE):
            run(seed, f"{STEM}-seed{seed}-try2")
    run(1, f"{STEM}-seed1-again-try1")
    code, out = babregen(root, "rescore", A, "--out", f"{A}/rescore")
    walk.say("rescore", f"exit {code}\n{out}")
    walk.say("home", replace_home(root))
    code, out = babregen(root, "check", "--strict")
    walk.say("check before the commit", f"exit {code}\n{out}")
    plain_git(root, "add", A)
    plain_git(root, "commit", "-m", MACHINE_MESSAGE_TERMINAL)
    walk.say("status after the machine part", plain_git(root, "status", "--short"))


def terminal_gate(root: Path, downloads: Path, walk: Walk) -> None:
    """Section "The gate on the surviving mutants" of the terminal page."""
    code, out = prepare_the_gate(root, f"{A}/mutation/{STEM}.toml")
    walk.say("gate prepare", f"exit {code}\n{out}")
    plain_git(root, "add", f"{G}/seal.toml")
    plain_git(root, "commit", "-m", "gate: seal")
    for stage in ("blind", "second", "third"):
        code, out = babregen(root, "gate", "page", G)
        walk.say(f"gate page {stage}", f"exit {code}\n{out}")
        page = (root / G / f"gate-{stage}.html").read_text(encoding="utf-8")
        answers = gate_download(root, stage, page, downloads)
        code, out = babregen(root, "gate", "intake", G, str(answers))
        walk.say(f"gate intake {stage}", f"exit {code}\n{out}")
        if (root / G / "verdicts.toml").is_file():
            break
        plain_git(root, "add", f"{G}/rating-{stage}.toml", f"{G}/gate-{stage}.html")
        plain_git(root, "commit", "-m", f"gate: {stage} rating")
    code, out = babregen(root, "gate", "check", G)
    walk.say("gate check", f"exit {code}\n{out}")
    plain_git(root, "add", G)
    plain_git(root, "commit", "-m", "gate: third rating and verdicts")


def terminal_coding(root: Path, downloads: Path, walk: Walk) -> None:
    """Section "The coding of the rejected runs" of the terminal page."""
    rejected = rejected_runs(root)
    assert rejected, "the script of the model rejects seed 2"
    code, out = babregen(root, "coding", "start", C, *rejected)
    walk.say("coding start", f"exit {code}\n{out}")
    code, out = babregen(root, "coding", "page", C)
    walk.say("coding page own", f"exit {code}\n{out}")
    page = (root / C / "coding-own.html").read_text(encoding="utf-8")
    code, out = babregen(
        root, "coding", "intake", C, str(coding_download(root, "own", page, downloads))
    )
    walk.say("coding intake own", f"exit {code}\n{out}")
    plain_git(
        root, "add", *(f"{C}/{n}" for n in (
            "coding.toml", "BRIEF.md", "BRIEF-CHECK.md", "coding-own.html", "answers-own.toml",
        )),
    )  # fmt: skip
    plain_git(root, "commit", "-m", "coding: own answers")
    for brief in ("BRIEF.md", "BRIEF-CHECK.md"):
        done = subprocess.run(
            [sys.executable, f"{A}/propose_coding.py", f"{C}/{brief}", "--model", MODEL],
            cwd=root, capture_output=True, text=True, check=False,
        )  # fmt: skip
        walk.say(f"agent {brief}", f"exit {done.returncode}")
        assert done.returncode == 0, done.stdout + done.stderr
    code, out = babregen(root, "coding", "check", C)
    walk.say("coding check of the proposals", f"exit {code}\n{out}")
    code, out = babregen(root, "coding", "page", C)
    walk.say("coding page final", f"exit {code}\n{out}")
    page = (root / C / "coding-final.html").read_text(encoding="utf-8")
    code, out = babregen(
        root,
        "coding",
        "intake",
        C,
        str(coding_download(root, "final", page, downloads)),
    )
    walk.say("coding intake final", f"exit {code}\n{out}")
    code, out = babregen(root, "coding", "check", C)
    walk.say("coding check", f"exit {code}\n{out}")
    plain_git(root, "add", C)
    plain_git(root, "commit", "-m", "coding: final answers")


def walk_terminal(root: Path, endpoint: str, downloads: Path) -> Walk:
    """The whole terminal page, from "Controls" to the report."""
    walk = Walk(root)
    terminal_machine_part(root, endpoint, walk)
    terminal_gate(root, downloads, walk)
    terminal_coding(root, downloads, walk)
    walk.said |= last_lines(root)
    return walk


# -- the browser


def text_of(page: str) -> str:
    return _html.unescape(re.sub(r"<[^>]+>", " ", page))


def study_table(page: str) -> dict[str, dict[str, object]]:
    """The table "The stages of the study" of the page Study: for each stage what the study
    holds, the text and the address of its link, and whether it carries the mark "next".
    """
    section = page.split("<h2>The stages of the study</h2>", 1)[1].split("<h2>", 1)[0]
    table = section.split("<table", 1)[1].split("</table>", 1)[0]
    stages: dict[str, dict[str, object]] = {}
    for row in table.split("<tr>")[2:]:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", row, re.DOTALL)
        if len(cells) < 3:
            continue
        link = re.search(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', cells[2], re.DOTALL)
        name = text_of(cells[0]).replace(" here", "").strip()
        stages[name] = {
            "holds": text_of(cells[1]).strip(),
            "action": text_of(link.group(2)).strip() if link else "",
            "href": _html.unescape(link.group(1)) if link else "",
            "way": text_of(cells[2]).strip(),
            "next": "here" in text_of(cells[0]).split(),
        }
    return stages


def follow_stage(web: Browser, stage: str, action: str) -> str:
    """The person finds the row `stage` of the study and follows its link `action`."""
    table = study_table(web.get("/study").body)
    row = table[stage]
    assert row["action"] == action, (
        stage,
        row,
        "the tutorial names the link " + action,
    )
    return str(row["href"])


def start_long(web: Browser, step: str, fields: dict[str, str]):
    """Fill the form of a long step, press "Preview", then "Start" on the page that shows the
    command line. Returns the job when it has ended, and the command line that was shown.
    """
    shown = web.post(f"/step/{step}", {**fields, "phase": "preview"})
    assert shown.status == 303, (step, fields, text_of(shown.body)[-600:])
    page = web.get(shown.headers["location"]).body
    form = re.search(
        rf'<form method="post" action="/step/{step}">(.*?)</form>', page, re.DOTALL
    )
    assert form, f"the preview of {step} has no start button"
    posted = {
        n: _html.unescape(v)
        for n, v in re.findall(r'name="([a-z0-9_]+)" value="([^"]*)"', form.group(1))
    }
    posted.pop("token")
    line = _html.unescape(page.split('<pre class="log">')[1].split("</pre>")[0])
    done = wait_job(web, web.post(f"/step/{step}", posted), 300)
    return done, line


def point_at_the_model(web: Browser, endpoint: str) -> None:
    """``machine.toml`` names the endpoint of the model server of this machine, and nothing
    else: model, hash, context length, template and reasoning are the table
    ``[plan.generator]`` of ``regen/ui.toml``, which the study froze. No page is visited.
    """
    state = web.server.app.project.state_dir
    config.write_machine(
        state, config.MachineConfig(None, config.LocalOptions(endpoint))
    )


def approve(root: Path) -> int:
    """``babregen-slm start`` asks for the approval; it is answered with y by the person at the terminal."""
    return agents.approve(
        root, ask=lambda q: "y", out=lambda line: None, is_terminal=lambda: True
    )


CONTROLS = (
    ("calc-positive", f"{A}/controls/candidates/calc-positive.py"),
    ("calc-negative", f"{A}/controls/candidates/calc-negative.py"),
    ("calc_sum", "candidates/calc_sum.py"),
    ("calc_minus", "candidates/calc_minus.py"),
)


class Clicks:
    """The person at the browser: every method is one step of the browser page, found by
    the link that the page Study names in the row of the stage."""

    def __init__(self, web: Browser, root: Path, walk: Walk) -> None:
        self.web, self.root, self.walk = web, root, walk

    def control(self, name: str, candidate: str):
        where = follow_stage(self.web, "controls", "score a control")
        assert f'value="{candidate}"' in self.web.get(where).body, candidate
        done, _ = start_long(
            self.web, "score", {"unit": UNIT, "candidate": candidate, "base": "HEAD"}
        )
        self.walk.say(f"control {name}", f"{done.exit_class}: {done.summary}")
        return done

    def controls(self) -> None:
        for name, candidate in CONTROLS:
            self.control(name, candidate)

    def mutate(self):
        where = follow_stage(self.web, "mutation analysis", "mutate a unit")
        assert self.web.get(where).status == 200
        done, _ = start_long(
            self.web, "mutate", {"unit": UNIT, "max": "", "timeout": "10"}
        )
        self.walk.say("mutate", f"{done.exit_class}: {done.summary}")
        return done

    def canary(self):
        where = follow_stage(self.web, "canary", "run the canary")
        assert 'name="canary"' in self.web.get(where).body
        done, line = start_long(self.web, "local", {"unit": UNIT, "canary": "on"})
        self.walk.say("canary", f"{done.exit_class}: {done.summary}")
        self.walk.say("canary command line", line)
        return done

    def run(self, seed: int, again: bool = False, link: bool = True):
        if link:
            where = follow_stage(self.web, "runs", "start a run")
            assert self.web.get(where).status == 200
        fields = {"unit": UNIT, "seed": str(seed), "attempts": ""}
        done, line = start_long(
            self.web, "local", fields | ({"again": "on"} if again else {})
        )
        name = next(
            (f.split("/")[-2] for f in done.files if f.endswith("/run.toml")), "?"
        )
        self.walk.say(f"run {name}", f"{done.exit_class}: {done.summary}")
        self.walk.said.setdefault("run command line", line)
        return done

    def run_with_tries(self, seed: int):
        done = self.run(seed)
        # The tutorial: the summary is "aborted" with the class of the abort. The summary of
        # the job is another text (see `test_ui_whole_study`), so the walk reads the table "Run" of the
        # result page, which shows the status of run.toml.
        result = text_of(self.web.get(f"/jobs/{done.id}").body)
        self.walk.say(f"result page of seed {seed}", result)
        if done.summary.startswith("aborted") or " aborted " in result:
            done = self.run(seed)  # "start the same unit and seed again": -try2
        return done

    def runs(self) -> None:
        for seed in SEEDS:
            self.run_with_tries(seed)
        self.run(1, again=True)

    def rescore(self):
        where = follow_stage(self.web, "reproduction", "rescore after the last run")
        assert self.web.get(where).status == 200
        done, _ = start_long(self.web, "rescore", {})
        self.walk.say("rescore", f"{done.exit_class}: {done.summary}")
        return done

    def before_the_commit(self) -> None:
        self.walk.say("home", replace_home(self.root))
        code, out = babregen(self.root, "check", "--strict")
        self.walk.say("check before the commit", f"exit {code}\n{out}")

    def commit_machine_part(self):
        where = follow_stage(
            self.web, "commit of the machine part", "commit the machine part"
        )
        clock = time.monotonic()
        page = self.web.get(where).body
        shown = time.monotonic() - clock
        digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page).group(1)
        clock = time.monotonic()
        done = wait_job(self.web, self.web.post(where, {"digest": digest}))
        self.walk.say(
            "commit of the machine part", f"{done.exit_class}: {done.summary}"
        )
        self.walk.say(
            "seconds of the commit page and of the commit",
            f"{shown:.1f} {time.monotonic() - clock:.1f} for {page.count('<tr>') - 1} rows",
        )
        self.walk.say(
            "status after the machine part", plain_git(self.root, "status", "--short")
        )
        return done

    def commit_of_result_page(self, job):
        """The commit button of the result page of a job (the tutorial: do not press it)."""
        page = self.web.get(f"/jobs/{job.id}").body
        action = re.search(r'action="(/commit/[^"]+)"', page)
        digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page)
        assert action and digest, "the result page offers no commit"
        done = wait_job(
            self.web, self.web.post(action.group(1), {"digest": digest.group(1)})
        )
        self.walk.say(
            f"commit button of {job.kind}", f"{done.exit_class}: {done.summary}"
        )
        return done, text_of(page)


def stage_number(stage: str) -> int:
    return ("blind", "second", "third").index(stage) + 1


def submit(web: Browser, address: str, page: str, answers: Path):
    """What the form of a served review page posts: the answers as the textarea sends them
    (CRLF) and the hash of the page. The form carries no token."""
    digest = re.search(r'name="page_sha256" value="([0-9a-f]{64})"', page).group(1)
    text = answers.read_text(encoding="utf-8").replace("\n", "\r\n")
    return web.post(address, {"answers": text, "page_sha256": digest}, token=False)


def browser_coding(web: Browser, root: Path, downloads: Path, walk: Walk) -> None:
    """Section "The coding in the browser": the start in the terminal, the rest on the page
    of the coding, with the two agent buttons."""
    rejected = rejected_runs(root)
    assert rejected, "the script of the model rejects seed 2"
    code, out = babregen(root, "coding", "start", C, *rejected)
    walk.say("coding start", f"exit {code}\n{out}")
    address = address_of(web, "coding")
    page = web.get(address).body
    assert "Code the rejected runs (own answers)" in page, text_of(page)[:600]
    done = wait_job(web, press(web, address, "page", page))
    walk.say("coding page own", f"{done.exit_class}: {done.summary}")
    served_at = f"{address}coding-own.html"
    served = web.get(served_at)
    assert served.status == 200
    answers = coding_download(root, "own", served.body, downloads)
    done = wait_job(web, submit(web, served_at, served.body, answers))
    walk.say("coding intake own", f"{done.exit_class}: {done.summary}")
    assert done.exit_class == "ok", done.summary
    page = web.get(address).body
    assert "Run the proposing agent" in page, text_of(page)[:1500]
    done = wait_job(web, web.post(f"{address}agent", {"role": "coding-propose"}), 120)
    walk.say("agent BRIEF.md", f"{done.exit_class}: {done.summary}")
    page = web.get(address).body
    assert "Run the checking agent" in page, text_of(page)[:1500]
    done = wait_job(web, web.post(f"{address}agent", {"role": "coding-check"}), 120)
    walk.say("agent BRIEF-CHECK.md", f"{done.exit_class}: {done.summary}")
    page = web.get(address).body
    walk.say("coding check of the proposals", text_of(page))
    assert "Code the rejected runs (final answers)" in page, text_of(page)[:1500]
    done = wait_job(web, press(web, address, "page", page))
    walk.say("coding page final", f"{done.exit_class}: {done.summary}")
    served_at = f"{address}coding-final.html"
    served = web.get(served_at)
    assert served.status == 200
    answers = coding_download(root, "final", served.body, downloads)
    done = wait_job(web, submit(web, served_at, served.body, answers))
    walk.say("coding intake final", f"{done.exit_class}: {done.summary}")
    assert done.exit_class == "ok", done.summary
    done = wait_job(web, web.post("/step/coding-check", {"dir": C}))
    walk.say("coding check", f"{done.exit_class}: {done.summary}")


class Patient(Browser):
    """A `Browser` that waits two minutes for an answer, as a person does: a commit runs
    inside its request, and the commit of the machine part of a study takes longer than
    the five seconds of `ui_client.Client` (about 60 ms for each file, twice)."""

    def request(self, method, path, fields=None, *, headers=None, body=None, **kw):
        if method != "POST" or body is not None or kw:
            return super().request(
                method, path, fields, headers=headers, body=body, **kw
            )
        sent = dict(headers or {})
        sent["Cookie"] = self.cookie
        sent.setdefault("Origin", self.server.origin)
        sent.setdefault("Content-Type", "application/x-www-form-urlencoded")
        form = dict(fields or {})
        form.setdefault("token", self.token())
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.port, timeout=120
        )
        try:
            connection.request(
                "POST", path, body=urlencode(form, doseq=True).encode(), headers=sent
            )
            answer = connection.getresponse()
            reply = Reply(
                answer.status,
                {name.lower(): value for name, value in answer.getheaders()},
                answer.read().decode("utf-8", "replace"),
            )
        finally:
            connection.close()
        self.seen.append((f"POST {path}", reply.body))
        return reply


@contextlib.contextmanager
def interface(root: Path):
    """``babregen-slm start``: a logged-in browser on a server for the project."""
    with running(root) as server:
        server.app.store.runner.grace = 0.5
        web = Patient(server)
        web.login()
        yield web


def study_lead(page: str) -> str:
    """The one highlighted block of the page Study."""
    assert page.count('<div class="lead') == 1, page.count('<div class="lead')
    return page.split('<div class="lead', 1)[1].split("</div>", 1)[0]


def lead_heading(page: str) -> str:
    return text_of(
        re.search(r"<h2>(.*?)</h2>", study_lead(page), re.DOTALL).group(1)
    ).strip()


def wait_chain(web: Browser, seconds: float = 600) -> None:
    """Wait until the chain of the server has ended, as the person waits on the page."""
    app = web.server.app
    end = time.monotonic() + seconds
    while app.chain is not None and time.monotonic() < end:
        time.sleep(0.1)
    assert app.chain is None, "the chain did not end"


def press_part(web: Browser, walk: Walk, expect: str) -> str:
    """The person reads the one control of the page Study, which must be the press of
    `expect` (``Prepare`` or ``Continue: Prepare``), presses it and waits for the chain.
    Returns the heading that was pressed."""
    page = web.get("/study").body
    title = lead_heading(page)
    assert title in (f"Next: {expect}", f"Continue: {expect}"), (expect, title)
    block = study_lead(page)
    action = re.search(r'<form method="post" action="([^"]+)"', block).group(1)
    reply = web.post(action, form_values(block))
    assert reply.status == 303 and reply.headers["location"] == "/study", reply.body[
        :300
    ]
    wait_chain(web)
    note = text_of(web.get("/study").body)
    walk.say(
        f"press {title}", note[note.find("Last step") : note.find("Last step") + 200]
    )
    return title


def whole_part(web: Browser, walk: Walk, name: str, most: int = 3) -> int:
    """Press the part `name` until the page offers the next one; returns the presses."""
    presses = 0
    while presses < most:
        page = web.get("/study").body
        if lead_heading(page) not in (f"Next: {name}", f"Continue: {name}"):
            return presses
        press_part(web, walk, name)
        presses += 1
    raise AssertionError(f"{name} did not end in {most} presses")


RUN_THE_TESTS = (
    "import os, sys; os.environ['PYTHONPATH'] = 'src'; "
    "os.execv(sys.executable, [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider'])"
)
"""The test suite of the sample project as the setup page runs it: the sample is not
installed, so the child gets its source directory on the path."""


def browser_gate(web: Browser, root: Path, downloads: Path, walk: Walk) -> None:
    """The gate by its part: one press prepares it, commits its seal and builds the blind
    page; each rating is the person's, and the press that follows builds the next page.
    """
    press_part(web, walk, "Gate")
    address = address_of(web, "gate")
    for stage in ("blind", "second", "third"):
        if stage != "blind":
            press_part(web, walk, "Gate")
        served_at = f"{address}gate-{stage}.html"
        page = web.get("/study").body
        said = text_of(page.split("<main>", 1)[1])
        assert f"Rate the survivors (stage {stage_number(stage)}" in said, said[:1500]
        assert "Submitting the answers on that page takes them in, commits" in text_of(
            page
        )
        served = web.get(served_at)
        assert served.status == 200, served.body[:300]
        answers = gate_download(root, stage, served.body, downloads)
        done = wait_job(web, submit(web, served_at, served.body, answers))
        walk.say(f"gate intake {stage}", f"{done.exit_class}: {done.summary}")
        assert done.exit_class == "ok", (stage, done.summary)


def posts(web: Browser) -> int:
    """The requests of a person that change something: every POST and upload."""
    return sum(1 for what, _ in web.seen if what.startswith(("POST ", "UPLOAD ")))


def walk_browser(
    root: Path, endpoint: str, downloads: Path, snapshot: Path | None = None
) -> Walk:
    """The whole browser page, from the freeze to the coding, by the presses of the parts.
    The caller has set ``XDG_CONFIG_HOME`` to a directory outside every repository (the
    approvals). With `snapshot`, the repository is copied there after the commit of the
    machine part."""
    walk = Walk(root)
    approve(root)  # babregen-slm start asks, before the interface serves
    assert all(agents.is_approved(root, a) for a in agents.load_agents(root))
    model = downloads.parent / "model" / f"{MODEL}.gguf"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"weights")
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as tmp:
        patch.setattr(routes, "model_files", lambda: (model,))
        patch.setattr(routes, "file_sha256", lambda path: MODEL_SHA)
        patch.setattr(
            routes,
            "setup_test_command",
            lambda root: [sys.executable, "-c", RUN_THE_TESTS],
        )
        fixed_draws_in_children(Path(tmp), patch)
        with interface(root) as web:
            assert web.get("/").status == 200  # the person starts at the setup page
            point_at_the_model(web, endpoint)
            candidate_files(root)  # the one file that no button writes
            for part in ("Prepare", "Calibrate", "Run", "Reproduce"):
                walk.say(f"presses of {part}", whole_part(web, walk, part))
            walk.say(
                "status after the machine part", plain_git(root, "status", "--short")
            )
            if snapshot is not None:
                shutil.copytree(root.parent, snapshot, symlinks=True)
            browser_gate(web, root, downloads, walk)
            walk.say("posts before the coding", posts(web))
            browser_coding(web, root, downloads, walk)
            page = web.get("/study").body
            walk.say("study at the end", text_of(page.split("<main>", 1)[1]))
            walk.say("stages at the end", repr(study_table(page)))
            walk.say("posts", posts(web))
            walk.say("seen", "\n".join(what for what, _ in web.seen))
            walk.say(
                "jobs",
                "\n".join(
                    f"{j.kind}: {j.title}: {j.exit_class}: {j.summary}"
                    for j in reversed(web.server.app.store.all())
                ),
            )
    walk.said |= last_lines(root)
    return walk


# --- the comparison ---------------------------------------------------------------------------

_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)")
_SECONDS = re.compile(
    r"(?m)^(\s*(?:seconds|duration_s|elapsed_s|wall_s)\s*=\s*)[0-9.]+\s*$"
)
_PYTEST_TIME = re.compile(r"\bin \d+\.\d+s\b")


def tree(root: Path, below: str = A) -> dict[str, bytes]:
    """Every file below the study directory, by its path below that directory."""
    base = root / below
    return {
        p.relative_to(base).as_posix(): p.read_bytes()
        for p in sorted(base.rglob("*"))
        if p.is_file()
    }


def normalised(data: bytes, drop: tuple[re.Pattern[str], ...] = ()) -> str:
    """The text of a file with what must differ between two walks replaced: a time stamp,
    a duration in seconds, the time that pytest prints."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return f"<binary {hashlib.sha256(data).hexdigest()}>"
    text = _TIME.sub("<TIME>", text)
    text = _SECONDS.sub(r"\1<SECONDS>", text)
    text = _PYTEST_TIME.sub("in <SECONDS>s", text)
    for pattern in drop:
        text = pattern.sub("<DROPPED>", text)
    return text


_HASH = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")
_NOISE = re.compile(r"(?m)^(\s*lsof_samples\s*=\s*)\d+\s*$")


def labels(files: dict[str, bytes]) -> dict[str, str]:
    """A name for every hash that follows from a time: the SHA-256 of a file of the tree
    whose bytes hold a time stamp (directly or through another such hash), and the hash of
    a review page. A hash of content that holds no time (a candidate, a bundle) keeps its
    digits, so that a difference in it stays a difference."""
    named: dict[str, str] = {}
    timed = {n for n, d in files.items() if _TIME.search(d.decode("utf-8", "replace"))}
    changed = True
    while changed:  # a file that names the hash of a timed file is timed too
        changed = False
        for name in sorted(timed):
            digest = hashlib.sha256(files[name]).hexdigest()
            if digest not in named:
                named[digest] = f"<sha256 of {name}>"
                changed = True
        for name, data in files.items():
            text = data.decode("utf-8", "replace")
            if name not in timed and any(h in named for h in _HASH.findall(text)):
                timed.add(name)
                changed = True
        for name in sorted(timed):
            if name.endswith(".html"):
                text = files[name].decode("utf-8", "replace")
                for key, pattern in (
                    ("page", r'name="page-sha256" content="([0-9a-f]{64})"'),
                    ("content", r'"content_sha256":"([0-9a-f]{64})"'),
                ):
                    found = re.search(pattern, text)
                    if found and found.group(1) not in named:
                        named[found.group(1)] = f"<{key} hash of {name}>"
                        changed = True
    return named


def comparable(files: dict[str, bytes]) -> dict[str, str]:
    """The tree as text that two walks of one study must share: the times, the durations
    and the number of samples of lsof replaced (`normalised`), and every hash that follows
    from a time replaced by its name (`labels`), also where a page shows its first 16
    digits."""
    named = labels(files)
    out = {}
    for name, data in files.items():
        text = data.decode("utf-8", "replace")
        for digest, label in named.items():
            text = text.replace(digest, label).replace(digest[:16], label + "[:16]")
        out[name] = _NOISE.sub(r"\1<SAMPLES>", normalised(text.encode("utf-8")))
    return out


def history(root: Path) -> list[tuple[str, list[str]]]:
    """The commits after the freeze, oldest first: the message and the files."""
    out = plain_git(
        root, "log", "--reverse", "--name-status", "--format=%x00%s", f"{TAG}..HEAD"
    )
    commits = []
    for block in out.split("\0")[1:]:
        lines = [line for line in block.splitlines() if line.strip()]
        commits.append((lines[0], sorted(lines[1:])))
    return commits


def copy_frozen(frozen: Path, work: Path) -> Path:
    """A fresh copy of the frozen repository at the place where a walk runs."""
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(frozen, work, symlinks=True)
    return work / "outer" / "demo"


def read_toml(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def form_values(page: str) -> dict[str, str]:
    """The values that a form sends if its button is pressed as the page shows it."""
    form = page.split("<form", 1)[1].split("</form>", 1)[0]
    values: dict[str, str] = {}
    for tag in re.findall(r"<input [^>]*>", form):
        name = re.search(r'name="([^"]+)"', tag)
        kind = re.search(r'type="([^"]+)"', tag)
        value = re.search(r'value="([^"]*)"', tag)
        if not name or (kind and kind.group(1) == "checkbox" and " checked" not in tag):
            continue
        values[name.group(1)] = (
            _html.unescape(value.group(1))
            if value
            else ("on" if kind and kind.group(1) == "checkbox" else "")
        )
    for name, options in re.findall(
        r'<select name="([^"]+)"[^>]*>(.*?)</select>', form, re.DOTALL
    ):
        chosen = re.search(r'<option value="([^"]*)" selected', options)
        first = re.search(r'<option value="([^"]*)"', options)
        picked = chosen or first
        values[name] = _html.unescape(picked.group(1)) if picked else ""
    values.pop("token", None)
    values.pop("phase", None)
    return values


def action_block(page: str) -> str:
    """The block of the next action of a page, with its single-step control: the block "Run
    only this step" in the details of the page Study if it has one, the highlighted block
    otherwise (a job page, or a next action that is the person's)."""
    mark = '<div class="step' if '<div class="step' in page else '<div class="lead'
    return page.split(mark, 1)[1].split("</div>", 1)[0]


def lead_of(page: str) -> tuple[str, str]:
    """The heading of the next action of the page "Study" and the address of its one
    control (``""`` if it has none)."""
    block = action_block(page)
    title = text_of(re.search(r"<h2>(.*?)</h2>", block, re.DOTALL).group(1)).strip()
    go = re.search(r'<a class="go" href="([^"]+)"', block)
    start = re.search(r'<form method="post" action="(/step/[a-z-]+)"', block)
    if start:  # a long step: the block starts it with one press
        return title, start.group(1)
    return title, _html.unescape(go.group(1)) if go else ""


def press_the_block(web: Browser, page: str):
    """Press the one button of the block of the next action; the reply of the server."""
    block = action_block(page)
    values = form_values(block)
    address = re.search(r'<form method="post" action="([^"]+)"', block).group(1)
    assert 'name="phase" value="start"' in block and len(values["argv_sha256"]) == 64
    return web.post(address, {**values, "phase": "start"})


def follow_the_study(web: Browser, limit: int = 30) -> list[str]:
    """A person who knows nothing but the page "Study": read the next action and press
    its one button. A long step starts with that press, and the page of its result holds
    the block of the action that follows, so the person goes on from there. Ends at the
    first action without a control of a step. Returns the headings read."""
    read: list[str] = []
    page = web.get("/study").body
    for _ in range(limit):
        title, href = lead_of(page)
        read.append(title)
        if href.startswith("/step/"):
            done = wait_job(web, press_the_block(web, page))
            result = web.get(f"/jobs/{done.id}").body
            assert done.exit_class in ("ok", "result"), (
                title,
                done.summary,
                text_of(result)[-700:],
            )
            assert 'href="/study"' in result, f"{href}: no way back to the study"
            # one press per step: the page of the result is where the study goes on
            assert '<div class="lead' in result, f"{href}: no next action on the result"
            page = result
        elif href == "/study/commit":
            page = web.get(href).body
            digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page).group(1)
            done = wait_job(web, web.post(href, {"digest": digest}))
            assert done.exit_class == "ok", done.summary
            page = web.get("/study").body
        else:
            return read
    raise AssertionError(f"the study does not end: {read[-3:]}")
