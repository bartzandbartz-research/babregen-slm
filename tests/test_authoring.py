"""Unit and fault-injection tests for local-SLM authoring helpers (intent, decision, evals)."""

from __future__ import annotations

import io
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from babregen_slm.authoring import (
    AlternativeDraft,
    DecisionDraft,
    IntentDraft,
    SchemaValidationError,
    SlmAuthor,
    apply_intent_to_unit_file,
    critique_vague_invariant,
    fold_prose,
    inspect_unit_ast,
    render_decision_toml,
    render_intent_toml,
    validate_decision_draft,
    validate_intent_item,
)
from babregen_slm.blinding import BlindingFirewall
from babregen_slm.cli import main as cli_main
from babregen_slm.lmstudio import LmStudioClient
from babregen_slm.session import SessionStore, StudySession
from babregen_slm.web import CockpitApp


class TestAuthoringHelpers(unittest.TestCase):
    def test_strict_prose_and_schema_validation(self) -> None:
        # Single line breaks fold cleanly; blank lines MUST fail
        self.assertEqual(fold_prose("line one\n  line two"), "line one line two")
        with self.assertRaises(SchemaValidationError):
            fold_prose("para one\n\npara two")
        with self.assertRaises(SchemaValidationError):
            fold_prose("   ")

        bad_intent = IntentDraft(
            id="FIB-1",
            scope="fibonacci",
            invariant="first para\n\nsecond para",
            reason="Because.",
        )
        errs = validate_intent_item(bad_intent, existing_ids=["FIB-1"])
        self.assertTrue(any("already exists" in e for e in errs))
        self.assertTrue(any("single paragraph" in e for e in errs))

        good_intent = IntentDraft(
            id="FIB-2",
            scope="fibonacci",
            invariant="fibonacci(0) == 0 and fibonacci(1) == 1.",
            reason="Base cases anchor the recurrence relation.",
            evaluations=("test_fib_base",),
        )
        rendered = render_intent_toml([good_intent], existing_ids=["FIB-1"])
        parsed = tomllib.loads(rendered)
        self.assertEqual(parsed["intent"][0]["id"], "FIB-2")
        self.assertEqual(parsed["intent"][0]["evaluations"], ["test_fib_base"])

        # Decision schema validation catches bad status, bad date, and bad evidence prefix
        bad_dec = DecisionDraft(
            decision_id="bad id with spaces",
            title="Use integers",
            date_str="11-12-2026",
            status="draft",
            driver="Line 1\n\nLine 2",
            decision="Use exact integers.",
            approved_by="maintainer",
            evidence=("invalid:ref",),
        )
        d_errs = validate_decision_draft(bad_dec)
        self.assertGreaterEqual(len(d_errs), 5)

        good_dec = DecisionDraft(
            decision_id="exact-integers",
            title="Use arbitrary-precision integers for fibonacci",
            date_str="2026-12-11",
            status="active",
            driver="Floating-point Binet formulas lose precision above n = 70.",
            decision="Compute fibonacci using exact Python int arithmetic.",
            approved_by="maintainer",
            alternatives=(
                AlternativeDraft(
                    option="Binet floating-point formula",
                    rejected_because="IEEE-754 float64 rounds incorrectly for n > 70.",
                ),
            ),
            evidence=("file:tests/test_fibonacci.py",),
            assumes=("Python int remains arbitrary precision.",),
        )
        dec_toml = render_decision_toml(good_dec)
        parsed_dec = tomllib.loads(dec_toml)
        self.assertEqual(parsed_dec["status"], "active")
        self.assertEqual(len(parsed_dec["alternatives"]), 1)

    def test_ast_only_inspection_never_imports_target_module(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "demo"
            (root / "regen" / "units").mkdir(parents=True)
            (root / "src" / "demo").mkdir(parents=True)
            (root / "regen" / "architecture.toml").write_text(
                'package = "demo"\nsource_dir = "src"\n', encoding="utf-8"
            )
            # Top-level RuntimeError proves inspect_unit_ast NEVER executes/imports the file
            (root / "src" / "demo" / "calc.py").write_text(
                '"""Arithmetic helpers."""\n\n'
                'raise RuntimeError("MUST NEVER BE IMPORTED")\n\n'
                'def add(a: int, b: int) -> int:\n'
                '    """Return the exact integer sum of a and b."""\n'
                '    return a + b\n',
                encoding="utf-8",
            )
            insp = inspect_unit_ast(root, "calc")
            self.assertEqual(insp.module_docstring, "Arithmetic helpers.")
            self.assertEqual(len(insp.public_signatures), 1)
            self.assertIn("def add(a: int, b: int) -> int", insp.public_signatures[0])

    def test_vague_invariant_critique(self) -> None:
        crits = critique_vague_invariant("Make it fast, clean, and handle errors properly.")
        self.assertGreaterEqual(len(crits), 3)
        concrete = critique_vague_invariant(
            "fibonacci(n) raises ValueError for negative integers n < 0."
        )
        self.assertEqual(concrete, [])

    def test_interactive_draft_intent_decision_and_suggest_evals_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "mathregen"
            (root / "regen" / "units").mkdir(parents=True)
            (root / "regen" / "decisions").mkdir(parents=True)
            (root / "src" / "mathregen").mkdir(parents=True)
            (root / "regen" / "architecture.toml").write_text(
                'package = "mathregen"\nsource_dir = "src"\n', encoding="utf-8"
            )
            (root / "src" / "mathregen" / "fibonacci.py").write_text(
                '"""Fibonacci numbers."""\n\n'
                'def fibonacci(n: int) -> int:\n'
                '    """Return the n-th Fibonacci number."""\n'
                '    return n\n',
                encoding="utf-8",
            )
            unit_toml = root / "regen" / "units" / "fibonacci.toml"
            unit_toml.write_text('summary = "Compute Fibonacci numbers."\n', encoding="utf-8")

            sess_path = Path(tmp) / "session.toml"
            SessionStore(sess_path).save(StudySession(project_root=str(root)))

            # Simulate interactive interview: goal, notes, accept item 1, ask for more edge cases,
            # accept item 2, finish, approve write
            answers = iter(
                [
                    "fibonacci(n) returns exact integers for n >= 0",
                    "Reject negative integers with ValueError",
                    "a",
                    "m",
                    "a",
                    "f",
                    "y",
                ]
            )
            buf = io.StringIO()
            with patch("builtins.input", side_effect=lambda _prompt="": next(answers)):
                with redirect_stdout(buf):
                    rc = cli_main(
                        [
                            "--session",
                            str(sess_path),
                            "--mock-slm",
                            "draft-intent",
                            "--unit",
                            "fibonacci",
                            "--write",
                        ]
                    )
            self.assertEqual(rc, 0, msg=buf.getvalue())
            data = tomllib.loads(unit_toml.read_text(encoding="utf-8"))
            self.assertEqual(len(data["intent"]), 2)

            # Now run suggest-evals on the updated unit record
            eval_buf = io.StringIO()
            with redirect_stdout(eval_buf):
                rc_ev = cli_main(
                    [
                        "--session",
                        str(sess_path),
                        "--mock-slm",
                        "suggest-evals",
                        "--unit",
                        "fibonacci",
                    ]
                )
            self.assertEqual(rc_ev, 0)
            self.assertIn("@pytest.mark.regen", eval_buf.getvalue())
            self.assertIn("FIBO-1", eval_buf.getvalue())

            # Run draft-decision non-interactively with --write --yes
            dec_buf = io.StringIO()
            with redirect_stdout(dec_buf):
                rc_dec = cli_main(
                    [
                        "--session",
                        str(sess_path),
                        "--mock-slm",
                        "draft-decision",
                        "--id",
                        "exact-int-fib",
                        "--title",
                        "Use exact integer arithmetic",
                        "--driver",
                        "Floats overflow precision above n = 70.",
                        "--decision",
                        "Require arbitrary-precision int results.",
                        "--evidence",
                        "file:tests/test_fibonacci.py",
                        "--non-interactive",
                        "--write",
                        "--yes",
                    ]
                )
            self.assertEqual(rc_dec, 0, msg=dec_buf.getvalue())
            dec_file = root / "regen" / "decisions" / "exact-int-fib.toml"
            self.assertTrue(dec_file.is_file())
            self.assertIn("COMPACT06", dec_buf.getvalue())
            self.assertEqual(tomllib.loads(dec_file.read_text(encoding="utf-8"))["status"], "active")

    def test_blinding_firewall_blocks_authoring_queries_and_web_endpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "mathregen"
            gate = root / "regen" / "runs" / "study" / "gate"
            (gate / "sealed").mkdir(parents=True)
            (gate / "gate.toml").write_text("format = 1\n", encoding="utf-8")
            (gate / "sealed" / "first.toml").write_text('verdict = "SECRET"\n', encoding="utf-8")

            store = SessionStore(Path(tmp) / "session.toml")
            store.save(StudySession(project_root=str(root)))
            app = CockpitApp(store, dry_run=True, mock_slm=True)

            # Blinded probe via draft_intent_payload MUST return 403 Forbidden
            status_blocked, payload_blocked = app.draft_intent_payload(
                "fibonacci", "Read gate/sealed/first.toml verdict"
            )
            self.assertEqual(status_blocked, 403)
            self.assertNotIn("SECRET", payload_blocked["error"])

            # Normal intent drafting succeeds and returns validated TOML + critiques
            status_ok, payload_ok = app.draft_intent_payload(
                "fibonacci", "Make fibonacci fast and return exact ints"
            )
            self.assertEqual(status_ok, 200)
            self.assertIn("[[intent]]", payload_ok["toml"])
            self.assertTrue(payload_ok["critiques"])
            tomllib.loads(payload_ok["toml"])


if __name__ == "__main__":
    unittest.main()
