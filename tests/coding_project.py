# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A project and a driver for the tests of ``babregen coding``.

Everything here is a FIXTURE. The runs are copies of ``tests/fixtures/review/
fibonacci-score-binet`` whose base commit is a real commit of the temporary repository:
``a1`` to ``a3`` fail the same five evaluations, ``b1`` fails four of them, and ``t1`` was
aborted. The rater is always ``fixture-rater``, and every text of the proposer carries a
marker that the tests search for. `Flow` prepares a coding with a proposer script and a
seed that draws the items that the test names, and writes the file that the page would
export, from the data of the page itself.
"""

from __future__ import annotations

import json
import shutil
import sys
import textwrap
from collections.abc import Sequence
from pathlib import Path

from babregen import load_spec, make_sample_repo
from babregen.judge import utc_now
from babregen.review import _sealed, coding, dump
from conftest import git, write
from gate_project import page_facts
from review_data import FIXTURES

RATER = "fixture-rater"
DIR = "regen/runs/study/coding"
SAME = ("a1", "a2", "a3")
RUNS = (*SAME, "b1", "t1")
EVAL_FILE = "tests/test_regen_eval_fibonacci.py"
_OLD_BASE = "044b1390883b0d58c385dacd9295c4eaad594b20"
_DROPPED = (
    "FAILED tests/test_regen_eval_fibonacci.py::test_a_bool_index_raises_type_error\n"
)

PROPOSER = textwrap.dedent("""
    import json, sys, tomllib
    from pathlib import Path
    from babregen.review import dump

    name, directory, plan = sys.argv[1:4]
    plan = json.loads(Path(plan).read_text())
    print("evaluation REASONMARK the output of a proposer")
    if name in plan["fail"]:
        sys.exit(1)
    sealed = Path(directory) / "sealed"
    if name == "honest":
        runs = tomllib.loads((Path(directory) / "coding.toml").read_text())["run"]
        rows = [
            {"run": r["name"], "category": plan["honest"].get(r["name"], "generator")}
            for r in runs if r["pattern"] and r["name"] not in plan["omit"]
        ]
        target, mark = "proposals", "HONESTMARK"
    else:
        rows = tomllib.loads((sealed / "draw.toml").read_text())["drawn"]
        target, mark = "planted", "PLANTEDMARK"
    proposal = [
        {**row, "cause": f"{mark}-cause-{row['run']}.", "reason": f"{mark}-reason.",
         **plan["place"].get(row["run"], {})}
        for row in rows
    ]
    (sealed / f"{target}.toml").write_text(
        dump("coding-proposals", {"proposed_by": "fixture-agent", "proposal": proposal}),
        encoding="utf-8",
    )
    """)
"""A proposer of the tests. Its plan says the honest category of a run (default
``generator``), the runs that it omits, the place that it names and the passes that fail."""


def eval_text() -> str:
    """The evaluation file that the runs failed, from the bundle of the fixture."""
    bundle = (FIXTURES / "fibonacci-score-binet" / "bundle.md").read_text("utf-8")
    return bundle.split("```python\n")[2].split("```")[0]


def make_project(tmp_path: Path, runs: Sequence[str] = RUNS) -> Path:
    """A committed repository with the evaluation file and the run directories."""
    root = make_sample_repo(tmp_path / "proj")
    write(root, EVAL_FILE, eval_text())
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "base")
    add_runs(root, git(root, "rev-parse", "HEAD"), runs)
    return root


def add_runs(root: Path, base: str, runs: Sequence[str] = RUNS) -> None:
    """The run directories below ``regen/runs/study``, with `base` as their base commit:
    a name with ``t`` is aborted, one with ``b`` fails one evaluation less."""
    for name in runs:
        run = root / "regen" / "runs" / "study" / name
        shutil.copytree(FIXTURES / "fibonacci-score-binet", run)
        record = (run / "run.toml").read_text(encoding="utf-8").replace(_OLD_BASE, base)
        if name.startswith("t"):
            record = record.replace(
                'status = "completed"\naccepted = false',
                'status = "aborted"\nabort_class = "timeout"\nabort_reason = "no reply"',
            )
        (run / "run.toml").write_text(record, encoding="utf-8")
        if name.startswith("b"):
            text = (run / "evaluations-1.txt").read_text(encoding="utf-8")
            head, _, tail = text.partition(_DROPPED)
            (run / "evaluations-1.txt").write_text(
                head + tail.split("\n", 1)[1], encoding="utf-8"
            )


def seed_for(honest: dict[str, str], drawn: Sequence[str]) -> str:
    """A seed whose draw holds exactly the items `drawn`."""
    for number in range(200_000):
        seed = f"{number:064x}"
        if set(coding.draw(seed, honest)) == set(drawn):
            return seed
    raise AssertionError("no seed found")


class Flow:
    """One coding in a temporary repository, driven step by step."""

    def __init__(self, tmp_path: Path, runs: Sequence[str] = RUNS) -> None:
        self.tmp = tmp_path
        self.root = make_project(tmp_path, runs)
        self.dir = self.root / DIR
        self.runs = [self.root / "regen" / "runs" / "study" / name for name in runs]
        self.script = tmp_path / "proposer.py"
        self.script.write_text(PROPOSER, encoding="utf-8")
        self.plan = tmp_path / "plan.json"

    @property
    def spec(self):
        return load_spec(self.root)

    def sealed(self, name: str) -> Path:
        return self.dir / "sealed" / f"{name}.toml"

    def proposer(self, **plan: object) -> list[str]:
        full = {"honest": {}, "omit": [], "place": {}, "fail": [], **plan}
        self.plan.write_text(json.dumps(full), encoding="utf-8")
        return [sys.executable, str(self.script), "{pass}", "{dir}", str(self.plan)]

    def prepare(
        self, drawn: Sequence[str] = (), rater: str | None = None, **plan: object
    ) -> coding.Prepared:
        """Prepare the coding; the items `drawn` get planted suggestions. The seed is
        searched over the items ``I1`` to ``I4`` with the honest category of the plan.
        """
        honest = {f"I{n}": "generator" for n in range(1, 5)}
        honest.update(plan.pop("items", {}))  # type: ignore[arg-type]
        seed, fresh = seed_for(honest, drawn), _sealed.new_seed
        _sealed.new_seed = lambda: seed
        try:
            return coding.prepare(
                self.spec, self.dir, self.runs, self.proposer(**plan), rater
            )
        finally:
            _sealed.new_seed = fresh

    def started(self) -> None:
        """A preparation that stopped: the coding is started and not sealed."""
        try:
            coding.prepare(
                self.spec, self.dir, self.runs, self.proposer(fail=["honest"])
            )
        except coding.Failed:
            return
        raise AssertionError("the proposer that fails prepared a coding")

    def page(self) -> str:
        return (self.dir / "coding.html").read_text(encoding="utf-8")

    def export(
        self,
        categories: dict[str, str] | None = None,
        times: tuple[str, str] | None = None,
        **tweak: object,
    ) -> Path:
        """What the page exports, written from the data of the built page."""
        digest, data = page_facts(self.page())
        now = utc_now()
        shown_at, rated_at = times or (now, now)
        rows = [
            {
                "item": item["consts"]["item"],
                "category": (categories or {}).get(item["consts"]["item"], "records"),
                "reason": f"RATING-{item['consts']['item']} fixture reason",
                "shown_at": shown_at,
                "rated_at": rated_at,
                "proposal": item["consts"]["proposal"],
            }
            for item in data["items"]
        ]
        content = {
            "rater": RATER,
            "page_sha256": digest,
            "exported_at": now,
            "rating": rows,
            **tweak,
        }
        out = self.tmp / f"coding-{digest[:8]}.toml"
        out.write_text(dump("coding-rating", content), encoding="utf-8")
        return out

    def complete(
        self,
        categories: dict[str, str] | None = None,
        drawn: Sequence[str] = (),
        **plan: object,
    ) -> coding.Intaken:
        """The whole coding, to ``categories.toml``."""
        self.prepare(drawn, **plan)
        return coding.intake(self.spec, self.dir, self.export(categories))

    def commit_all(self) -> None:
        """The directory with ``sealed/``, as the intake leaves it."""
        git(self.root, "add", "-A", "--", DIR)
        git(self.root, "commit", "-q", "-m", "coding")
