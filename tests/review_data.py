# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Fixture data for the review tests: valid content of every file kind.

Everything here is a FIXTURE. The rater is always ``fixture-rater``; no value is the
rating of a real person.
"""

from __future__ import annotations

from pathlib import Path

RATER = "fixture-rater"
FIXTURES = Path(__file__).parent / "fixtures" / "review"
T0, T1, T2, T3 = (f"2026-01-01T10:0{n}:00Z" for n in range(4))
H = {c: c * 64 for c in "abcdef"}
COMMIT = "0" * 40

_QUOTE = {"role": "records", "file": "bundle.md", "line": 12, "text": 'say "x"\ttab'}
_SURVIVOR_KEYS = ("unit", "id")

DATA: dict[str, dict] = {
    "coding": {
        "babregen_version": "0.2.0",
        "created": T0,
        "vocabulary": "coding/1",
        "run": [
            {
                "name": "fibonacci-score-binet",
                "path": "regen/runs/study/fibonacci-score-binet",
                "run_sha256": H["a"],
                "protocol": "score",
                "unit": "fibonacci",
                "base": COMMIT,
                "final_attempt": 1,
                "has_report": False,
            },
            {
                "name": "second-run",
                "path": "regen/runs/study/second-run",
                "run_sha256": H["b"],
                "protocol": "regeneration",
                "unit": "calc",
                "base": COMMIT,
                "has_report": True,
            },
        ],
    },
    "proposal": {
        "run": "fibonacci-score-binet",
        "proposed_by": "fixture-agent",
        "final_attempt": 1,
        "category": "generator error",
        "confidence": "medium",
        "dominant_group": 1,
        "dominant_cause": "float arithmetic is inexact from n = 71",
        "reason": "The records say exact ints; the rebuild uses floats.",
        "evaluations_failed": 5,
        "evaluations_total": 10,
        "quote": [_QUOTE],
        "group": [
            {
                "title": "floats",
                "category": "generator error",
                "evaluations": 2,
                "tests": ["tests/t.py::a", "tests/t.py::b"],
                "expected": "exact int",
                "delivered": "float",
                "records_searched": "",
                "quote": [_QUOTE, {**_QUOTE, "role": "rebuild"}],
            }
        ],
    },
    "proposal-check": {
        "run": "fibonacci-score-binet",
        "checked_by": "fixture-agent",
        "proposal_sha256": H["c"],
        "agrees": False,
        "category": "missing knowledge",
        "comment": "The records are silent.",
    },
    "coding-answers": {
        "stage": "final",
        "coder": RATER,
        "page_sha256": H["d"],
        "previous_sha256": H["e"],
        "exported_at": T3,
        "run": [
            {
                "name": "fibonacci-score-binet",
                "run_sha256": H["a"],
                "proposal_sha256": H["c"],
                "started_at": T1,
                "saved_at": T2,
                "category": "missing knowledge",
                "confidence": "low",
                "reason": "changed my mind",
                "note": "",
            }
        ],
    },
    "mutation": {
        "unit": "mathregen.primes",
        "module": "src/mathregen/primes.py",
        "module_sha256": H["a"],
        "babregen_version": "0.2.0",
        "base": COMMIT,
        "dirty": False,
        "python": "3.14.2",
        "pytest": "9.2.0",
        "packages_sha256": H["b"],
        "timeout_s": 120.0,
        "evaluations": ["tests/test_regen_eval_primes.py"],
        "baseline_passed": 10,
        "planted": 2,
        "killed": 1,
        "mutant": [
            {
                "id": "M001",
                "line": 8,
                "end_line": 8,
                "operator": "compare",
                "original": "k < 2",
                "mutated": "k <= 2",
                "killed": True,
                "detail": "3 failed",
                "diff": "--- original\n+++ M001\n@@ -8 +8 @@\n-    if k < 2:\n+    if k <= 2:\n",
            },
            {
                "id": "M003",
                "line": 9,
                "end_line": 9,
                "operator": "return",
                "original": "return False",
                "mutated": "return None",
                "killed": False,
                "detail": "",
                "diff": "--- original\n+++ M003\n@@ -9 +9 @@\n-        return False\n+        return None\n",
            },
        ],
    },
    "gate": {
        "babregen_version": "0.2.0",
        "created": T0,
        "vocabulary": "gate/1",
        "drawn_rule": "0 if n == 1 else max(1, (n + 5) // 10)",
        "report": [
            {
                "path": "regen/runs/mutation/primes.toml",
                "sha256": H["a"],
                "unit": "mathregen.primes",
                "base": COMMIT,
                "planted": 31,
                "killed": 28,
            }
        ],
        "survivor": [
            {
                "unit": "mathregen.primes",
                "id": "M003",
                "module": "src/mathregen/primes.py",
                "line": 9,
                "end_line": 9,
                "operator": "return",
                "original": "return False",
                "mutated": "return None",
                "diff": "-x\n+y\n",
                "excerpt": "   6  def f():\n>  9      return None\n",
            }
        ],
    },
    "gate-proposals": {
        "proposed_by": "fixture-agent",
        "proposal": [
            {
                "unit": "mathregen.primes",
                "id": "M003",
                "verdict": "equivalent",
                "reason": "The caller tests truth only.",
            }
        ],
    },
    "gate-assignment": {
        "salt": H["e"],
        "assignment": [{"unit": "mathregen.primes", "id": "M003", "verdict": "gap"}],
    },
    "gate-shown": {
        "salt": H["f"],
        "proposal": [
            {
                "unit": "mathregen.primes",
                "id": "M003",
                "verdict": "gap",
                "reason": "No evaluation checks the type of the result.",
            }
        ],
    },
    "gate-key": {
        "salt": H["a"],
        "survivors": 3,
        "drawn_mutant": [
            {
                "unit": "mathregen.primes",
                "id": "M003",
                "shown_verdict": "gap",
                "shown_reason": "r1",
                "honest_verdict": "equivalent",
                "honest_reason": "r2",
            }
        ],
    },
    "gate-seal": {
        "sealed_at": T1,
        "gate_sha256": H["a"],
        "survivors": 3,
        "drawn": 1,
        "key_sha256": H["b"],
        "shown_sha256": H["c"],
        "first_sha256": H["d"],
        "second_sha256": H["e"],
        "assignment_sha256": H["f"],
    },
    "gate-rating": {
        "stage": "third",
        "rater": RATER,
        "page_sha256": H["a"],
        "seal_sha256": H["b"],
        "previous_sha256": H["c"],
        "exported_at": T3,
        "rating": [
            {
                "unit": "mathregen.primes",
                "id": "M003",
                "verdict": "output",
                "reason": "fixture reason",
                "shown_at": T0,
                "rated_at": T1,
                "proposal_shown": "gap",
                "proposal_honest": "equivalent",
            }
        ],
    },
    "gate-verdicts": {
        "rater": RATER,
        "written_at": T3,
        "verdict": [
            {
                "unit": "mathregen.primes",
                "id": "M003",
                "verdict": "output",
                "reason": "fixture reason",
                "drawn": True,
            }
        ],
    },
}


def refuse_reads(monkeypatch, *folders: str) -> None:
    """Make every read of a file below a folder with one of these names an error.

    The status of a review directory may test that such a file exists, but never read it.
    """
    import builtins
    import io
    import os
    from pathlib import Path

    real = io.open

    def guarded(file, *args, **kwargs):
        if isinstance(file, str | os.PathLike) and set(Path(file).parts) & set(folders):
            raise AssertionError(f"{file}: read, but the status must not read it")
        return real(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", guarded)
    monkeypatch.setattr(builtins, "open", guarded)
