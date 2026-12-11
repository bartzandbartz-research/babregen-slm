"""Tests for persistent SessionStore replacing fragile shell variables."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from babregen_slm.session import SessionStore, StudySession


class TestSessionStore(unittest.TestCase):
    def test_toml_roundtrip_and_gen_args(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp) / ".babregen-slm" / "session.toml")
            session = StudySession(
                project_root=str(Path(tmp) / "mathregen"),
                protocol="custom-study",
                freeze_tag="custom-v1",
            )
            session.model.generator = "qwen4-35b-a3b"
            session.model.sha256 = "a" * 64
            store.save(session)

            loaded = store.load()
            self.assertEqual(loaded.protocol, "custom-study")
            self.assertEqual(loaded.freeze_tag, "custom-v1")
            self.assertEqual(loaded.model.sha256, "a" * 64)
            # Coach defaults to generator to avoid extra RAM
            self.assertEqual(loaded.model.effective_coach, "qwen4-35b-a3b")

            gen = loaded.gen_args()
            self.assertIn("--template", gen)
            self.assertEqual(gen[gen.index("--template") + 1], "qwen4")
            self.assertEqual(gen[gen.index("--reasoning") + 1], "off")
            self.assertEqual(gen[gen.index("--context-length") + 1], "32768")

    def test_compute_and_cache_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            weights = Path(tmp) / "fake-model.gguf"
            weights.write_bytes(b"qwen4-weights-demo")
            expected = hashlib.sha256(b"qwen4-weights-demo").hexdigest()

            session = StudySession()
            session.model.model_file = str(weights)
            digest1 = session.compute_or_get_sha256()
            self.assertEqual(digest1, expected)
            self.assertTrue(session.model.has_valid_sha())

            # Cached call returns identical value without error
            digest2 = session.compute_or_get_sha256()
            self.assertEqual(digest2, expected)

    def test_read_recorded_sha256_from_study_setup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "mathregen"
            setup_dir = root / "regen" / "runs" / "study" / "setup"
            setup_dir.mkdir(parents=True)
            recorded = "f" * 64
            (setup_dir / "model-sha256.txt").write_text(
                f"{recorded}  Qwen4-35B-A3B-Q4_K_M.gguf\n", encoding="utf-8"
            )
            session = StudySession(project_root=str(root))
            self.assertEqual(session.read_recorded_sha256(), recorded)


if __name__ == "__main__":
    unittest.main()
