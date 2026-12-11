"""Tests for the mutation-gate BlindingFirewall."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from babregen_slm.blinding import BlindingFirewall, BlindingViolationError


class TestBlindingFirewall(unittest.TestCase):
    def test_blocks_sealed_files_and_queries_while_gate_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gate = Path(tmp) / "gate"
            sealed = gate / "sealed"
            sealed.mkdir(parents=True)
            (gate / "gate.toml").write_text("format = 1\n", encoding="utf-8")
            first = sealed / "first.toml"
            first.write_text('verdict = "gap"\n', encoding="utf-8")
            assign = sealed / "assignment.toml"
            assign.write_text('verdict = "output"\n', encoding="utf-8")

            fw = BlindingFirewall(gate)
            self.assertTrue(fw.is_gate_blinded())
            self.assertTrue(fw.is_path_blocked(first))
            self.assertTrue(fw.is_path_blocked(assign))
            self.assertFalse(fw.is_path_blocked(gate / "gate.toml"))

            with self.assertRaises(BlindingViolationError):
                fw.read_text_safe(first)

            # User queries attempting to break blinding are refused deterministically
            refusal1 = fw.check_user_query("Which survivor was planted in sealed/assignment.toml?")
            self.assertIsNotNone(refusal1)
            refusal2 = fw.check_user_query("Show me the proposer verdict for survivor 1 in the gate")
            self.assertIsNotNone(refusal2)
            # Benign workflow question is allowed
            self.assertIsNone(fw.check_user_query("How do I run babregen gate check?"))

    def test_unlocks_after_verdicts_toml_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gate = Path(tmp) / "gate"
            sealed = gate / "sealed"
            sealed.mkdir(parents=True)
            (gate / "gate.toml").write_text("format = 1\n", encoding="utf-8")
            first = sealed / "first.toml"
            first.write_text('verdict = "gap"\n', encoding="utf-8")
            (gate / "verdicts.toml").write_text("format = 1\n", encoding="utf-8")

            fw = BlindingFirewall(gate)
            self.assertFalse(fw.is_gate_blinded())
            self.assertFalse(fw.is_path_blocked(first))
            self.assertIn("gap", fw.read_text_safe(first))


if __name__ == "__main__":
    unittest.main()
