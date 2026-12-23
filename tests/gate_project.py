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
from dataclasses import replace
from pathlib import Path

from babregen import load_spec, make_sample_repo
from babregen.judge import utc_now
from babregen.mutation import generate_mutants
from babregen.review import _sealed, dump, gate
from conftest import git

RATER = "fixture-rater"
UNIT = "samplepkg.core.calc"
MODULE = "src/samplepkg/core/calc.py"
REPORT = "regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml"
DIR = "regen/runs/gate"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def mutation_report(root: Path, survivors: int = 3) -> dict:
    """The data of a mutation file in which the last `survivors` of 4 mutants survived.
    With 5 survivors the last mutant stands twice, as M004 and as M005."""
    source = (root / MODULE).read_text(encoding="utf-8")
    mutants = generate_mutants(source)
    mutants += [replace(mutants[-1], id="M005")] * (survivors > len(mutants))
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
        default, *own = honest.split(",")
        verdict = dict(pair.split("=") for pair in own)
        rows = [
            {"unit": s["unit"], "id": s["id"], "verdict": verdict.get(s["id"], default)}
            for s in gate["survivor"]
        ]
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
"""A proposer of the tests: it writes the file of its pass. Its third argument names the
honest verdict, and after it the survivors with another one, as ``gap,M004=output``; the
planted proposals have the verdicts of the draw."""

PLACES = {"M001": "P1", "M002": "P1", "M003": "P2", "M004": "P2", "M005": "P2"}
"""The places of the mutants of the sample module: the ``return`` of each function. With
three survivors ``add`` holds M002, and ``_helper`` holds M003 and M004."""


def items_of(honest: str, survivors: int = 3) -> tuple[dict[str, str], list[list[str]]]:
    """The honest verdict of each item of a gate, and the items of one place: survivors
    of one place with one honest verdict are one item, numbered as they come."""
    default, *own = honest.split(",")
    verdict = dict(pair.split("=") for pair in own)
    found: dict[tuple[str, str], str] = {}
    for ident in list(PLACES)[: max(4, survivors)][-survivors:]:
        key = (PLACES[ident], verdict.get(ident, default))
        found.setdefault(key, f"I{len(found) + 1}")
    places = sorted({place for place, _ in found})
    return (
        {name: word for (_, word), name in found.items()},
        [[n for (p, _), n in found.items() if p == place] for place in places],
    )


def seed_for(honest: str, drawn: Sequence[str], survivors: int = 3) -> str:
    """A seed whose draw holds exactly the items `drawn`, for the honest verdicts as the
    proposer takes them."""
    verdicts, together = items_of(honest, survivors)
    for number in range(200_000):
        seed = f"{number:064x}"
        if set(gate.draw(seed, verdicts, together=together)) == set(drawn):
            return seed
    raise AssertionError("no seed found")


class Flow:
    """One gate in a temporary repository, driven step by step."""

    def __init__(self, tmp_path: Path, survivors: int = 3) -> None:
        self.tmp = tmp_path
        self.survivors = survivors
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
        """Prepare the gate; the items `drawn` get planted proposals. With the honest
        verdict ``gap`` for all, the items are I1 (M002) and I2 (M003 and M004)."""
        seed, fresh = seed_for(honest, drawn, self.survivors), _sealed.new_seed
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
        apart: dict[str, str] | None = None,
        **tweak: object,
    ) -> Path:
        """What the page exports, written from the data of the built page: the verdict
        of each item (``output`` if `verdicts` does not name it) and the exceptions
        `apart`, by the id of the survivor."""
        digest, data = page_facts(self.page())
        now = utc_now()
        shown_at, rated_at = times or (now, now)
        rows = []
        for item in data["items"]:
            consts = item["consts"]
            own = [
                {"unit": consts["unit"], "id": part, "verdict": (apart or {})[part]}
                for part in item["parts"]
                if part in (apart or {})
            ]
            rows.append(
                {
                    "item": consts["item"],
                    "verdict": (verdicts or {}).get(consts["item"], "output"),
                    "reason": f"RATING-{consts['item']} fixture reason",
                    "shown_at": shown_at,
                    "rated_at": rated_at,
                    "proposal": consts["proposal"],
                    **({"except": own} if own else {}),
                }
            )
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
