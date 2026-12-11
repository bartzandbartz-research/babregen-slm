# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A project for the tests of ``babregen coding``: a git repository with a rejected run.

Everything here is a FIXTURE. The run is a copy of ``tests/fixtures/review/
fibonacci-score-binet`` whose base commit is a real commit of the temporary repository,
so that quotes of ``tests/`` and ``src/`` files can be read at that commit. The rater is
always ``fixture-rater``; the proposals are written by the tests.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from babregen import make_sample_repo
from babregen.judge import sha256
from babregen.review import coding, dump
from babregen.review.runs import evaluation_failures, read_run
from conftest import git, write
from review_data import FIXTURES, T0, T1, T3

RUN_NAME = "fibonacci-score-binet"
EVAL_FILE = "tests/test_regen_eval_fibonacci.py"
EVAL_TEXT = "".join(f"# line {n}\n" for n in range(1, 21)) + (
    "def test_a_large_value_is_an_exact_int():\n"
    "    assert fibonacci(100) == 354224848179261915075\n"
)


@dataclass
class Project:
    """A project root, the copied run directory and the commit the run names as base."""

    root: Path
    run: Path
    base: str

    @property
    def coding(self) -> Path:
        return self.root / "regen" / "runs" / "study" / "coding"

    def commit(self, *names: str) -> None:
        """Commit files of the review directory, one commit for all of them."""
        for name in names:
            git(self.root, "add", f"regen/runs/study/coding/{name}")
        git(self.root, "commit", "-q", "-m", "step")

    def lines(self, name: str) -> list[str]:
        return (self.run / name).read_text(encoding="utf-8").splitlines()

    def line_of(self, name: str, needle: str) -> int:
        """The number of the first line of a run file that contains `needle`."""
        for number, line in enumerate(self.lines(name), 1):
            if needle in line:
                return number
        raise AssertionError(f"{needle!r} not in {name}")

    def copy_run(self, name: str) -> Path:
        """A second copy of the run under another name."""
        target = self.run.parent / name
        shutil.copytree(self.run, target)
        return target


def make_project(tmp_path: Path) -> Project:
    """A committed repository with the evaluation file and a run that names its commit."""
    root = make_sample_repo(tmp_path / "proj")
    write(root, EVAL_FILE, EVAL_TEXT)
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "base")
    base = git(root, "rev-parse", "HEAD")
    run = root / "regen" / "runs" / "study" / RUN_NAME
    shutil.copytree(FIXTURES / RUN_NAME, run)
    record = (run / "run.toml").read_text(encoding="utf-8")
    old = "044b1390883b0d58c385dacd9295c4eaad594b20"
    (run / "run.toml").write_text(record.replace(old, base), encoding="utf-8")
    return Project(root, run, base)


def valid_proposal(project: Project) -> dict:
    """A proposal that passes `check` for the fixture run (all quotes are real lines)."""
    run = read_run(project.run)
    nodes = [f.nodeid for f in evaluation_failures(run)]
    assert len(nodes) == 5
    score = "evaluations-1.txt"
    return {
        "run": RUN_NAME,
        "proposed_by": "fixture-agent",
        "final_attempt": 1,
        "category": "generator error",
        "confidence": "medium",
        "dominant_group": 2,
        "dominant_cause": "The records demand a TypeError for a float or a bool index.",
        "reason": "The records say it in a decision, and the rebuild does not do it.",
        "evaluations_failed": 5,
        "evaluations_total": 10,
        "group": [
            {
                "title": "floats are inexact",
                "category": "generator error",
                "evaluations": 2,
                "tests": nodes[:2],
                "expected": "Exact integers for every index.",
                "delivered": "A float result that is inexact from n = 71.",
                "records_searched": "",
                "quote": [
                    {
                        "role": "score",
                        "file": score,
                        "line": project.line_of(score, "py:26: assert"),
                        "text": "tests/test_regen_eval_fibonacci.py:26: assert "
                        "354224848179263111168 == 354224848179261915075",
                    },
                    {
                        "role": "records",
                        "file": "bundle.md",
                        "line": project.line_of("bundle.md", "no floating-point"),
                        "text": "- convention: arguments and results are Python ints; "
                        "no floating-point arithmetic",
                    },
                    {
                        "role": "rebuild",
                        "file": "fibonacci-1.py",
                        "line": project.line_of("fibonacci-1.py", "PHI = "),
                        "text": "PHI = (1 + 5**0.5) / 2",
                    },
                    {
                        "role": "evaluation",
                        "file": EVAL_FILE,
                        "line": 22,
                        "text": "    assert fibonacci(100) == 354224848179261915075",
                    },
                ],
            },
            {
                "title": "float and bool indices are not refused",
                "category": "generator error",
                "evaluations": 3,
                "tests": nodes[2:],
                "expected": "A TypeError for an index that is not an int.",
                "delivered": "The closed formula accepts floats and bools.",
                "records_searched": "",
                "quote": [
                    {
                        "role": "records",
                        "file": "bundle.md",
                        "line": project.line_of("bundle.md", "refuse everything else"),
                        "text": "refuse everything else with TypeError",
                    },
                    {
                        "role": "score",
                        "file": score,
                        "line": project.line_of(
                            score,
                            "FAILED tests/test_regen_eval_fibonacci.py::test_a_bool",
                        ),
                        "text": "FAILED tests/test_regen_eval_fibonacci.py::"
                        "test_a_bool_index_raises_type_error",
                    },
                    {
                        "role": "rebuild",
                        "file": "fibonacci-1.py",
                        "line": project.line_of("fibonacci-1.py", "if n < 0"),
                        "text": "if n < 0:",
                    },
                ],
            },
        ],
    }


def valid_second(project: Project, proposal_sha256: str, agrees: bool = True) -> dict:
    return {
        "run": RUN_NAME,
        "checked_by": "fixture-checker",
        "proposal_sha256": proposal_sha256,
        "agrees": agrees,
        "category": "generator error" if agrees else "missing knowledge",
        "comment": "Checked the quotes and the grouping.",
    }


def write_proposal(
    project: Project, data: dict | None = None, name: str = RUN_NAME
) -> Path:
    path = project.coding / "proposals" / f"{name}.toml"
    path.write_text(dump("proposal", data or valid_proposal(project)), encoding="utf-8")
    return path


def later(seconds: int = 0) -> str:
    """A time stamp `seconds` from now: the final answers are given after the commit."""
    moment = datetime.now(UTC) + timedelta(seconds=seconds)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def page_hash(project: Project, stage: str) -> str:
    """The hash of the page of a stage; the page is built first if it is not there."""
    path = project.coding / f"coding-{stage}.html"
    if not path.exists():
        done, problems = coding.page(project.root, project.coding)
        assert problems == [] and done is not None and done.stage == stage
    text = path.read_text(encoding="utf-8")
    return re.search(r'name="page-sha256" content="([0-9a-f]{64})"', text).group(1)


def own_answers(project: Project, page_sha256: str, **row) -> dict:
    """The own answers of the fixture run; ``row`` overrides keys of the run table."""
    table = {
        "name": RUN_NAME,
        "run_sha256": read_run(project.run).run_sha256,
        "started_at": T0,
        "saved_at": T1,
        "category": "ambiguous knowledge",
        "confidence": "high",
        "gap_report": "",
        "reason": "fixture reason",
        "note": "",
    }
    table.update(row)
    return {
        "stage": "own",
        "coder": "fixture-rater",
        "page_sha256": page_sha256,
        "previous_sha256": "",
        "exported_at": T3,
        "run": [table],
    }


def final_answers(
    project: Project, page_sha256: str, previous: str, proposal: str, **row
) -> dict:
    """The final answers of the fixture run, given 60 seconds after the commit."""
    table = {
        "name": RUN_NAME,
        "run_sha256": read_run(project.run).run_sha256,
        "proposal_sha256": proposal,
        "started_at": later(),
        "saved_at": later(60),
        "category": "generator error",
        "confidence": "medium",
        "reason": "fixture change",
        "note": "",
    }
    table.update(row)
    return {
        "stage": "final",
        "coder": "fixture-rater",
        "page_sha256": page_sha256,
        "previous_sha256": previous,
        "exported_at": later(60),
        "run": [table],
    }


def download(tmp_path: Path, data: dict) -> Path:
    """Write what a page would download."""
    path = tmp_path / f"coding-{data['stage']}-download.toml"
    path.write_text(dump("coding-answers", data), encoding="utf-8")
    return path


def take_in_own(project: Project, tmp_path: Path, **row) -> Path:
    """The first page, the own answers, the intake and the commit."""
    data = own_answers(project, page_hash(project, "own"), **row)
    problems, taken = coding.intake(
        project.root, project.coding, download(tmp_path, data)
    )
    assert problems == [] and taken is not None
    project.commit("answers-own.toml")
    return taken.path


def take_in_final(project: Project, tmp_path: Path, proposal: Path, **row):
    """The second page, the final answers and the intake (not committed)."""
    own = project.coding / "answers-own.toml"
    data = final_answers(
        project,
        page_hash(project, "final"),
        sha256(own),
        sha256(proposal),
        **row,
    )
    return coding.intake(project.root, project.coding, download(tmp_path, data))
