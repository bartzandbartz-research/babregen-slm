"""Fault-injection tests for InvariantGuard, lms ps parser, $HOME scrubber, and Downloads matcher."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from babregen_slm.blinding import BlindingFirewall
from babregen_slm.invariants import (
    InvariantGuard,
    check_babregen_version_output,
    check_freeze_readiness,
    check_lms_loaded,
    check_remote_collisions,
    find_matching_download,
    scrub_home_leaks,
)
from babregen_slm.session import StudySession


class TestInvariantsFaultInjection(unittest.TestCase):
    def test_freeze_blocks_empty_model_and_invalid_sha(self) -> None:
        session = StudySession()
        session.model.generator = ""
        session.model.sha256 = "not-a-sha"
        session.model.template = "qwen4"
        session.model.reasoning = "on"

        checks = {c.check_id: c for c in check_freeze_readiness(session)}
        self.assertEqual(checks["FREEZE_MODEL_EMPTY"].status, "fail")
        self.assertEqual(checks["FREEZE_SHA_INVALID"].status, "fail")
        self.assertEqual(checks["QWEN4_REASONING_MODE"].status, "fail")

    def test_lms_ps_detects_duplicate_copy_and_context_mismatch(self) -> None:
        session = StudySession()
        session.model.generator = "qwen4-35b-a3b"
        session.model.context_length = 32768
        session.model.parallel = 1

        ps_dup = (
            "IDENTIFIER          CONTEXT  PARALLEL  STATUS\n"
            "qwen4-35b-a3b       32768    1         IDLE\n"
            "qwen4-35b-a3b:2     32768    1         IDLE\n"
        )
        checks = {c.check_id: c for c in check_lms_loaded(session, ps_dup)}
        self.assertIn("LMS_DUPLICATE", checks)
        self.assertEqual(checks["LMS_DUPLICATE"].command, ("lms", "unload", "qwen4-35b-a3b:2"))

        ps_bad_ctx = (
            "IDENTIFIER          CONTEXT  PARALLEL  STATUS\n"
            "qwen4-35b-a3b       4096     2         IDLE\n"
        )
        checks2 = {c.check_id: c for c in check_lms_loaded(session, ps_bad_ctx)}
        self.assertIn("LMS_CONTEXT_MISMATCH", checks2)
        self.assertIn("LMS_PARALLEL_MISMATCH", checks2)

        ps_ok = (
            "IDENTIFIER          CONTEXT  PARALLEL  STATUS\n"
            "qwen4-35b-a3b       32768    1         IDLE\n"
        )
        checks3 = {c.check_id: c for c in check_lms_loaded(session, ps_ok)}
        self.assertIn("LMS_MODEL_READY", checks3)

    def test_lms_ps_handles_spaces_in_size_column_and_empty_cells(self) -> None:
        session = StudySession()
        session.model.generator = "qwen4-35b-a3b"
        session.model.context_length = 32768
        session.model.parallel = 1

        # Exact output format from LM Studio CLI (`36.98 GB` has an internal space, TTL is blank)
        ps_real = (
            "\n"
            "IDENTIFIER       MODEL            STATUS    SIZE        CONTEXT    PARALLEL    DEVICE    TTL\n"
            "qwen4-35b-a3b    qwen4-35b-a3b    IDLE      36.98 GB    32768      1           Local        \n"
        )
        checks = {c.check_id: c for c in check_lms_loaded(session, ps_real)}
        self.assertIn("LMS_MODEL_READY", checks)
        self.assertNotIn("LMS_PARALLEL_MISMATCH", checks)
        self.assertNotIn("LMS_CONTEXT_MISMATCH", checks)
        self.assertIn("context=32768, parallel=1", checks["LMS_MODEL_READY"].summary)

        # Also catches a real parallel mismatch in the 8-column layout
        ps_real_bad_par = (
            "IDENTIFIER       MODEL            STATUS    SIZE        CONTEXT    PARALLEL    DEVICE    TTL\n"
            "qwen4-35b-a3b    qwen4-35b-a3b    IDLE      36.98 GB    32768      4           Local        \n"
        )
        checks_bad = {c.check_id: c for c in check_lms_loaded(session, ps_real_bad_par)}
        self.assertIn("LMS_PARALLEL_MISMATCH", checks_bad)
        self.assertIn("parallel=4", checks_bad["LMS_PARALLEL_MISMATCH"].summary)

        # Handles an empty middle cell (SIZE blank) without shifting columns
        ps_empty_size = (
            "IDENTIFIER       MODEL            STATUS    SIZE        CONTEXT    PARALLEL    DEVICE    TTL\n"
            "qwen4-35b-a3b    qwen4-35b-a3b    IDLE                  32768      1           Local        \n"
        )
        checks_empty = {c.check_id: c for c in check_lms_loaded(session, ps_empty_size)}
        self.assertIn("LMS_MODEL_READY", checks_empty)

    def test_home_scrubber_protects_hash_bound_and_blinded_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "study"
            run_dir = archive / "fibonacci-seed1-try1"
            gate_sealed = archive / "gate" / "sealed"
            run_dir.mkdir(parents=True)
            gate_sealed.mkdir(parents=True)
            (archive / "gate" / "gate.toml").write_text("format = 1\n", encoding="utf-8")

            fake_home = "/Users/alice_secret"
            log_file = archive / "canary.log"
            log_file.write_text(f"Traceback in {fake_home}/project\n", encoding="utf-8")
            hash_bound = run_dir / "run.toml"
            hash_bound.write_text(f'note = "{fake_home}"\n', encoding="utf-8")
            candidate_py = run_dir / "fibonacci-1.py"
            candidate_py.write_text(f'# {fake_home}\n', encoding="utf-8")
            sealed_file = gate_sealed / "first.toml"
            sealed_file.write_text(f'reason = "{fake_home}"\n', encoding="utf-8")

            fw = BlindingFirewall(archive / "gate")
            modified, protected = scrub_home_leaks(
                archive, home_str=fake_home, firewall=fw, dry_run=False
            )

            self.assertEqual(modified, [log_file])
            self.assertIn("/Users/USER/project", log_file.read_text(encoding="utf-8"))
            self.assertNotIn(fake_home, log_file.read_text(encoding="utf-8"))
            # Hash-bound files MUST remain untouched
            self.assertEqual(set(protected), {hash_bound, candidate_py})
            self.assertIn(fake_home, hash_bound.read_text(encoding="utf-8"))
            # Blinded sealed file MUST NOT be modified or even reported
            self.assertIn(fake_home, sealed_file.read_text(encoding="utf-8"))

    def test_downloads_matcher_selects_exact_hash8_among_stale_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dl = Path(tmp)
            old = dl / "gate-blind-1111aaaa.toml"
            new = dl / "gate-blind-9999ffff.toml"
            old.write_text("old", encoding="utf-8")
            new.write_text("new", encoding="utf-8")
            os.utime(old, (1000, 1000))
            os.utime(new, (2000, 2000))

            matched, all_cands = find_matching_download(
                dl, "gate-blind", expected_hash8="1111aaaa"
            )
            self.assertEqual(matched, old)
            self.assertEqual(len(all_cands), 2)

    def test_babregen_version_contract_checks(self) -> None:
        ok = check_babregen_version_output("babregen 0.11.1\n", 0)
        self.assertEqual(ok.check_id, "BABREGEN_VERSION_OK")
        self.assertEqual(ok.status, "ok")

        too_old = check_babregen_version_output("babregen 0.10.4\n", 0)
        self.assertEqual(too_old.check_id, "BABREGEN_VERSION_MISMATCH")
        self.assertEqual(too_old.status, "fail")

        too_new = check_babregen_version_output("babregen 0.12.0\n", 0)
        self.assertEqual(too_new.check_id, "BABREGEN_VERSION_MISMATCH")
        self.assertEqual(too_new.status, "fail")

        missing = check_babregen_version_output("command not found", 127)
        self.assertEqual(missing.check_id, "BABREGEN_MISSING")
        self.assertEqual(missing.status, "fail")

        unknown = check_babregen_version_output("babregen dev-snapshot", 0)
        self.assertEqual(unknown.check_id, "BABREGEN_VERSION_UNKNOWN")
        self.assertEqual(unknown.status, "warn")

    def test_wrong_working_directory_and_dirty_git_tree_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "mathregen"
            regen_dir = root / "regen"
            regen_dir.mkdir(parents=True)
            (root / "pyproject.toml").write_text('[project]\nname = "mathregen"\n', encoding="utf-8")
            (root / "src").mkdir()
            (root / "tests").mkdir()

            # Pointing session at regen/ instead of mathregen root MUST fail
            wrong_session = StudySession(project_root=str(regen_dir))
            wrong_checks = {c.check_id: c for c in InvariantGuard(wrong_session).check_project_directory()}
            self.assertIn("PROJECT_LAYOUT_INVALID", wrong_checks)
            self.assertEqual(wrong_checks["PROJECT_LAYOUT_INVALID"].status, "fail")

            # Real root passes layout check, and dirty tracked file triggers GIT_TRACKED_DIRTY
            subprocess.run(["git", "init", "-b", "study"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "config", "user.email", "t@example.org"], cwd=str(root), check=True, capture_output=True)
            (root / "src" / "mod.py").write_text("x = 1\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=str(root), check=True, capture_output=True)
            subprocess.run(["git", "commit", "-m", "init"], cwd=str(root), check=True, capture_output=True)

            good_session = StudySession(project_root=str(root))
            guard = InvariantGuard(good_session)
            self.assertEqual(guard.check_project_directory()[0].check_id, "PROJECT_LAYOUT_OK")
            clean_git = {c.check_id: c for c in guard.check_git_state()}
            self.assertIn("GIT_TRACKED_CLEAN", clean_git)

            # Mutate tracked file -> must fail GIT_TRACKED_DIRTY
            (root / "src" / "mod.py").write_text("x = 2\n", encoding="utf-8")
            dirty_git = {c.check_id: c for c in guard.check_git_state()}
            self.assertIn("GIT_TRACKED_DIRTY", dirty_git)
            self.assertEqual(dirty_git["GIT_TRACKED_DIRTY"].status, "fail")

    def test_remote_publish_collision_detection(self) -> None:
        ls_out = (
            "1111111111111111111111111111111111111111\trefs/heads/archive/study-v3\n"
            "2222222222222222222222222222222222222222\trefs/tags/mathregen-study-v3\n"
        )
        colliding = {
            c.check_id: c
            for c in check_remote_collisions(
                "git@example.org:study.git",
                "archive/study-v3",
                "mathregen-study-v3",
                ls_out,
            )
        }
        self.assertEqual(colliding["PUBLISH_BRANCH_COLLISION"].status, "fail")
        self.assertEqual(colliding["PUBLISH_TAG_COLLISION"].status, "fail")

        clear = {
            c.check_id: c
            for c in check_remote_collisions(
                "git@example.org:study.git",
                "archive/study-v4",
                "mathregen-study-v4",
                ls_out,
            )
        }
        self.assertEqual(clear["PUBLISH_BRANCH_CLEAR"].status, "ok")
        self.assertEqual(clear["PUBLISH_TAG_CLEAR"].status, "ok")


if __name__ == "__main__":
    unittest.main()
