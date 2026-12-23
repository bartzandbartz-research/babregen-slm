# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A project and a driver for the tests of ``babregen gate``.

Everything here is a FIXTURE. The project is the sample repository as a git repository
with a mutation file of format 1 (the mutants are the real ones of ``generate_mutants``,
the verdicts of the evaluations are chosen by the test); the rater is always
``fixture-rater`` and every proposal text carries a marker that the tests search for.
`Flow` prepares a gate with a proposer script and a seed that draws the mutants that the
test names, and writes the file that the page would export, from the data of the page
itself.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import textwrap
from collections.abc import Sequence
from pathlib import Path

from babregen import load_spec, make_sample_repo
from babregen.judge import utc_now
from babregen.mutation import generate_mutants
from babregen.review import _sealed, dump, gate, load
from conftest import git

RATER = "fixture-rater"
UNIT = "samplepkg.core.calc"
MODULE = "src/samplepkg/core/calc.py"
REPORT = "regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml"
DIR = "regen/runs/gate"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def mutation_report(root: Path, survivors: int = 3) -> dict:
    """The data of a mutation file in which the last `survivors` of 4 mutants survived."""
    source = (root / MODULE).read_text(encoding="utf-8")
    mutants = generate_mutants(source)
    rows = [
        {
            "id": m.id,
            "line": m.line,
            "end_line": m.end_line,
            "operator": m.operator,
            "original": m.original,
            "mutated": m.mutated,
            "diff": m.diff,
            "killed": index < len(mutants) - survivors,
            "detail": "1 failed" if index < len(mutants) - survivors else "survived",
        }
        for index, m in enumerate(mutants)
    ]
    return {
        "unit": UNIT,
        "module": MODULE,
        "module_sha256": hashlib.sha256(source.encode("utf-8")).hexdigest(),
        "babregen_version": "0.2.0",
        "base": (
            git(root, "rev-parse", "HEAD") if (root / ".git").exists() else "0" * 40
        ),
        "dirty": False,
        "python": "3.14.0",
        "pytest": "9.0.0",
        "packages_sha256": "0" * 64,
        "timeout_s": 120.0,
        "evaluations": ["tests/test_regen_eval_calc.py"],
        "baseline_passed": 1,
        "planted": len(mutants),
        "killed": len(mutants) - survivors,
        "mutant": rows,
    }


def make_project(tmp_path: Path, survivors: int = 3) -> Path:
    """The sample repository, committed, with a mutation file of format 1 committed too."""
    root = make_sample_repo(tmp_path / "repo")
    git(root, "init", "-q")
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", "init")
    write_report(root, survivors)
    return root


def write_report(root: Path, survivors: int = 3, name: str = REPORT) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dump("mutation", mutation_report(root, survivors)), encoding="utf-8"
    )
    git(root, "add", name)
    git(root, "commit", "-q", "-m", f"add {name}")
    return path


def page_facts(html_text: str) -> tuple[str, dict]:
    """The page hash and the data block of a page."""
    digest = re.search(r'name="page-sha256" content="([0-9a-f]{64})"', html_text)[1]
    data = re.search(
        r'<script type="application/json" id="data">(.*?)</script>', html_text
    )[1]
    return digest, json.loads(data)


PROPOSER = textwrap.dedent("""
    import sys, tomllib
    from pathlib import Path
    from babregen.review import dump

    name, directory, honest = sys.argv[1:4]
    print("equivalent REASONMARK the output of a proposer")
    sealed = Path(directory) / "sealed"
    if name == "honest":
        gate = tomllib.loads((Path(directory) / "gate.toml").read_text())
        rows = [{"unit": s["unit"], "id": s["id"], "verdict": honest} for s in gate["survivor"]]
        target, mark = "proposals", "HONESTMARK"
    else:
        rows = tomllib.loads((sealed / "draw.toml").read_text())["drawn"]
        target, mark = "planted", "PLANTEDMARK"
    proposal = [{**row, "reason": f"{mark}-{row['id']} fixture reason."} for row in rows]
    (sealed / f"{target}.toml").write_text(
        dump("gate-proposals", {"proposed_by": "fixture-agent", "proposal": proposal}),
        encoding="utf-8",
    )
    """)
"""A proposer of the tests: it writes the file of its pass, with one verdict for the
honest proposals and the verdicts of the draw for the planted ones."""


def seed_for(honest: dict[str, str], drawn: Sequence[str]) -> str:
    """A seed whose draw holds exactly the mutants with the ids `drawn`."""
    want = {name for name in honest if name.split(":")[1] in drawn}
    for number in range(200_000):
        seed = f"{number:064x}"
        if set(gate.draw(seed, honest)) == want:
            return seed
    raise AssertionError("no seed found")


class Flow:
    """One gate in a temporary repository, driven step by step."""

    def __init__(self, tmp_path: Path, survivors: int = 3) -> None:
        self.tmp = tmp_path
        self.root = make_project(tmp_path, survivors)
        self.dir = self.root / DIR
        self.script = tmp_path / "proposer.py"
        self.script.write_text(PROPOSER, encoding="utf-8")

    report_rel = REPORT
    """The mutation report that the gate is made from, below the project root."""

    @property
    def spec(self):
        return load_spec(self.root)

    def sealed(self, name: str) -> Path:
        return self.dir / "sealed" / f"{name}.toml"

    def proposer(self, honest: str = "gap") -> list[str]:
        return [sys.executable, str(self.script), "{pass}", "{dir}", honest]

    def prepare(
        self, drawn: Sequence[str] = (), honest: str = "gap", rater: str | None = None
    ) -> gate.Prepared:
        """Prepare the gate; the mutants with the ids `drawn` get a planted proposal."""
        report = load(self.root / self.report_rel, "mutation")
        names = {
            f"{UNIT}:{m['id']}": honest for m in report["mutant"] if not m["killed"]
        }
        seed, fresh = seed_for(names, drawn), _sealed.new_seed
        _sealed.new_seed = lambda: seed
        try:
            return gate.prepare(
                self.spec,
                self.dir,
                [self.root / self.report_rel],
                self.proposer(honest),
                rater,
            )
        finally:
            _sealed.new_seed = fresh

    def started(self) -> None:
        """A preparation that stopped: the gate is started and not sealed."""
        try:
            gate.prepare(
                self.spec, self.dir, [self.root / self.report_rel], ["/usr/bin/false"]
            )
        except gate.Failed:
            return
        raise AssertionError("the proposer that fails prepared a gate")

    def page(self) -> str:
        return (self.dir / "gate.html").read_text(encoding="utf-8")

    def export(
        self,
        verdicts: dict[str, str] | None = None,
        times: tuple[str, str] | None = None,
        **tweak: object,
    ) -> Path:
        """What the page exports, written from the data of the built page."""
        digest, data = page_facts(self.page())
        now = utc_now()
        shown_at, rated_at = times or (now, now)
        rows = [
            {
                "unit": item["consts"]["unit"],
                "id": item["consts"]["id"],
                "verdict": (verdicts or {}).get(item["consts"]["id"], "output"),
                "reason": f"RATING-{item['consts']['id']} fixture reason",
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
        out = self.tmp / f"gate-{digest[:8]}.toml"
        out.write_text(dump("gate-rating", content), encoding="utf-8")
        return out

    def complete(
        self, verdicts: dict[str, str] | None = None, drawn: Sequence[str] = ()
    ) -> gate.Intaken:
        """The whole gate, to ``verdicts.toml``."""
        self.prepare(drawn)
        return gate.intake(self.spec, self.dir, self.export(verdicts))

    def commit_all(self) -> None:
        """The directory with ``sealed/``, as the intake leaves it."""
        git(self.root, "add", "-A", "--", DIR)
        git(self.root, "commit", "-q", "-m", "gate")
