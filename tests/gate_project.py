# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A project and a driver for the tests of ``babregen gate``.

Everything here is a FIXTURE. The project is the sample repository as a git repository
with a mutation file of format 1 (the mutants are the real ones of ``generate_mutants``,
the verdicts of the evaluations are chosen by the test); the rater is always
``fixture-rater`` and every proposal text carries a marker that the tests search for.
`Flow` drives the stages and writes the files that the page would export, from the data of
the page itself.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from babregen import load_spec, make_sample_repo
from babregen.judge import utc_now
from babregen.mutation import generate_mutants
from babregen.review import dump, gate, load
from conftest import git

RATER = "fixture-rater"
UNIT = "samplepkg.core.calc"
MODULE = "src/samplepkg/core/calc.py"
REPORT = "regen/runs/mutation/calc.toml"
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


class Flow:
    """One gate session in a temporary repository, driven step by step."""

    def __init__(self, tmp_path: Path, survivors: int = 3) -> None:
        self.tmp = tmp_path
        self.root = make_project(tmp_path, survivors)
        self.dir = self.root / DIR
        self.survivors = survivors

    @property
    def spec(self):
        return load_spec(self.root)

    def sealed(self, name: str) -> Path:
        return self.dir / "sealed" / f"{name}.toml"

    def commit(self, *names: str, message: str = "step") -> None:
        """Commit files of the review directory (``-f``: ``sealed/`` is ignored)."""
        for name in names:
            git(self.root, "add", "-f", f"{DIR}/{name}")
        git(self.root, "commit", "-q", "-m", message)

    def start(self) -> gate.Started:
        return gate.start(self.spec, self.dir, [self.root / REPORT])

    def names(self) -> list[tuple[str, str]]:
        return [
            (s["unit"], s["id"])
            for s in load(self.dir / "gate.toml", "gate")["survivor"]
        ]

    def write_first(self, verdict: str = "gap") -> None:
        rows = [
            {
                "unit": u,
                "id": i,
                "verdict": verdict,
                "reason": f"FIRSTMARK-{i} honest reason.",
            }
            for u, i in self.names()
        ]
        self.sealed("first").write_text(
            dump(
                "gate-proposals", {"proposed_by": "fixture-agent-1", "proposal": rows}
            ),
            encoding="utf-8",
        )

    def write_second(self) -> None:
        assigned = {
            (a["unit"], a["id"]): a["verdict"]
            for a in load(self.sealed("assignment"), "gate-assignment")["assignment"]
        }
        rows = [
            {
                "unit": u,
                "id": i,
                "verdict": assigned[(u, i)],
                "reason": f"SECONDMARK-{i} argued reason.",
            }
            for u, i in self.names()
        ]
        self.sealed("second").write_text(
            dump(
                "gate-proposals", {"proposed_by": "fixture-agent-2", "proposal": rows}
            ),
            encoding="utf-8",
        )

    def sealed_session(self) -> None:
        """Everything up to a committed seal."""
        self.start()
        self.commit(
            "gate.toml",
            "BRIEF-first.md",
            "BRIEF-second.md",
            ".gitignore",
            message="start",
        )
        self.write_first()
        gate.assign(self.spec, self.dir)
        self.write_second()
        gate.seal(self.spec, self.dir)
        self.commit("seal.toml", message="seal")

    def page(self, stage: str | None = None) -> gate.Paged:
        done = gate.page(self.spec, self.dir)
        assert stage is None or done.stage == stage
        return done

    def export(
        self,
        stage: str,
        verdicts: dict[str, str] | None = None,
        times: tuple[str, str] | None = None,
        **tweak: object,
    ) -> Path:
        """What the page exports, written from the data of the built page."""
        html_text = (self.dir / f"gate-{stage}.html").read_text(encoding="utf-8")
        digest, data = page_facts(html_text)
        now = utc_now()
        shown_at, rated_at = times or (now, now)
        rows = []
        for item in data["items"]:
            consts = item["consts"]
            verdict = (verdicts or {}).get(consts["id"], "output")
            rows.append(
                {
                    "unit": consts["unit"],
                    "id": consts["id"],
                    "verdict": verdict,
                    "reason": f"RATING-{stage}-{consts['id']} fixture reason",
                    "shown_at": shown_at,
                    "rated_at": rated_at,
                    **{k: v for k, v in consts.items() if k.startswith("proposal_")},
                }
            )
        previous = {"blind": "", "second": "blind", "third": "second"}[stage]
        content = {
            "stage": stage,
            "rater": RATER,
            "page_sha256": digest,
            "seal_sha256": sha(self.dir / "seal.toml"),
            "previous_sha256": (
                sha(self.dir / f"rating-{previous}.toml") if previous else ""
            ),
            "exported_at": now,
            "rating": rows,
            **tweak,
        }
        out = self.tmp / f"gate-{stage}-{digest[:8]}.toml"
        out.write_text(dump("gate-rating", content), encoding="utf-8")
        return out

    def stage(self, stage: str, verdicts: dict[str, str] | None = None) -> None:
        """Page, rating, intake and commit of one stage."""
        self.page(stage)
        gate.intake(self.spec, self.dir, self.export(stage, verdicts))
        if (self.dir / "verdicts.toml").exists():
            return
        self.commit(f"rating-{stage}.toml", message=f"rating {stage}")

    def complete(self, verdicts: dict[str, str] | None = None) -> None:
        """The whole session, to ``verdicts.toml``."""
        self.sealed_session()
        for stage in ("blind", "second", "third"):
            if (self.dir / "verdicts.toml").exists():
                break
            self.stage(stage, verdicts)

    def commit_all(self) -> None:
        """After the last stage: ``sealed/``, the pages and the verdicts, with the ratings."""
        git(self.root, "add", "-A", "--", DIR)
        git(self.root, "commit", "-q", "-m", "complete")

    def drawn(self) -> list[str]:
        key = load(self.sealed("key"), "gate-key")
        return [d["id"] for d in key.get("drawn_mutant", ())]
