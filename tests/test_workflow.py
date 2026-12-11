"""End-to-end 11-stage WorkflowEngine state-machine tests on a real temp git repo."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from babregen_slm.executor import CommandSpec
from babregen_slm.plan import load_study_plan
from babregen_slm.session import StudySession
from babregen_slm.workflow import (
    DEFAULT_CONTROLS,
    WorkflowEngine,
    command_uses_lmstudio,
)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )


class TestWorkflowEngine(unittest.TestCase):
    def _init_study_repo(self, root: Path) -> StudySession:
        root.mkdir(parents=True)
        _git(root, "init", "-b", "study")
        _git(root, "config", "user.name", "Test User")
        _git(root, "config", "user.email", "test@example.org")
        (root / "pyproject.toml").write_text('[project]\nname = "mathregen"\n', encoding="utf-8")
        (root / "regen" / "decisions").mkdir(parents=True)
        (root / "src").mkdir()
        (root / "tests").mkdir()

        session = StudySession(
            project_root=str(root),
            units=["fibonacci", "primes"],
            seeds_start=1,
            seeds_end=2,
            repeat_unit="",
        )
        session.model.sha256 = "b" * 64
        return session

    def test_progression_from_preclone_through_all_stages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "mathregen"
            # Stage 1: Before clone exists
            pre_session = StudySession(project_root=str(root))
            act1 = WorkflowEngine(pre_session).next_action()
            self.assertEqual(act1.stage_number, 1)
            self.assertEqual(act1.stage_id, "setup-clone")

            # Stage 2: Cloned but not frozen yet (missing SHA triggers blocker)
            session = self._init_study_repo(root)
            session.model.sha256 = ""
            act2_blocked = WorkflowEngine(session).next_action()
            self.assertEqual(act2_blocked.stage_number, 2)
            self.assertTrue(act2_blocked.blockers)

            # Complete freeze: scripts, protocol, commit, tag
            session.model.sha256 = "b" * 64
            study = session.study_path
            study.mkdir(parents=True)
            for script in ("operate_gate.sh", "propose_gate.py", "propose_coding.py"):
                (study / script).write_text("# helper\n", encoding="utf-8")
            (root / "regen" / "decisions" / "my-study.toml").write_text("format = 1\n", encoding="utf-8")
            _git(root, "add", ".")
            _git(root, "commit", "-m", "study: freeze")
            _git(root, "tag", session.freeze_tag)

            # Stage 4: Controls — inject a wrong verdict first -> MUST hard stop
            wrong_dir = study / "controls" / "fibonacci-positive"
            wrong_dir.mkdir(parents=True)
            (wrong_dir / "run.toml").write_text("accepted = false\n", encoding="utf-8")
            act4_stop = WorkflowEngine(session).next_action()
            self.assertEqual(act4_stop.stage_number, 4)
            self.assertIn("STOP", act4_stop.title)
            self.assertTrue(act4_stop.blockers)

            # Fix all 7 controls to expected verdicts -> moves to Stage 5
            for name, _u, _src, expected in DEFAULT_CONTROLS:
                cdir = study / "controls" / name
                cdir.mkdir(parents=True, exist_ok=True)
                (cdir / "run.toml").write_text(
                    f"accepted = {'true' if expected else 'false'}\n", encoding="utf-8"
                )
            act5 = WorkflowEngine(session).next_action()
            self.assertEqual(act5.stage_number, 5)
            self.assertEqual(act5.stage_id, "mutation")

            # Complete Stage 5 mutation (primes has 3 survivors -> gate needed)
            mut_dir = study / "mutation"
            mut_dir.mkdir(parents=True)
            (mut_dir / "fibonacci.toml").write_text("planted = 11\nkilled = 11\n", encoding="utf-8")
            (mut_dir / "primes.toml").write_text("planted = 31\nkilled = 28\n", encoding="utf-8")
            # Stage 6 includes deterministic model-sha256.txt writer before canary
            act6 = WorkflowEngine(session).next_action()
            self.assertEqual(act6.stage_number, 6)
            self.assertEqual(act6.stage_id, "canary")
            self.assertTrue(any("model-sha256.txt" in c.description for c in act6.commands))

            # Complete Stage 6 setup + canary
            (study / "setup").mkdir(parents=True)
            (study / "setup" / "model-sha256.txt").write_text("b" * 64 + "\n", encoding="utf-8")
            (study / "setup" / "pytest.log").write_text("26 passed\n", encoding="utf-8")
            (study / "canary").mkdir(parents=True)
            (study / "canary" / "run.toml").write_text('status = "completed"\n', encoding="utf-8")

            # Stage 7: Runs — completed run never repeated; retryable abort schedules -try2;
            # non-retryable abort_class ("egress") triggers HARD STOP
            (study / "fibonacci-seed1-try1").mkdir()
            (study / "fibonacci-seed1-try1" / "run.toml").write_text(
                'status = "completed"\naccepted = true\n', encoding="utf-8"
            )
            (study / "fibonacci-seed2-try1").mkdir()
            (study / "fibonacci-seed2-try1" / "run.toml").write_text(
                'status = "aborted"\nabort_class = "timeout"\n', encoding="utf-8"
            )
            act7 = WorkflowEngine(session).next_action()
            self.assertEqual(act7.stage_number, 7)
            displays = [c.display for c in act7.commands]
            self.assertFalse(any("fibonacci-seed1" in d for d in displays))
            self.assertTrue(any("fibonacci-seed2-try2" in d for d in displays))

            # Inject non-retryable abort_class = "egress" -> hard stop
            (study / "primes-seed1-try1").mkdir()
            (study / "primes-seed1-try1" / "run.toml").write_text(
                'status = "aborted"\nabort_class = "egress"\n', encoding="utf-8"
            )
            act7_stop = WorkflowEngine(session).next_action()
            self.assertIn("STOP", act7_stop.title)
            self.assertTrue(act7_stop.blockers)

            # Complete all 4 planned runs (all accepted -> 0 rejected -> practice coding later)
            for name in ("fibonacci-seed2-try2", "primes-seed1-try1", "primes-seed2-try1"):
                d = study / name
                d.mkdir(exist_ok=True)
                (d / "run.toml").write_text('status = "completed"\naccepted = true\n', encoding="utf-8")

            # Stage 8: Rescore then machine commit
            act8_rescore = WorkflowEngine(session).next_action()
            self.assertEqual(act8_rescore.stage_number, 8)
            self.assertIn("rescore", act8_rescore.title.lower())
            for name in (
                "fibonacci-seed1-try1",
                "fibonacci-seed2-try2",
                "primes-seed1-try1",
                "primes-seed2-try1",
            ):
                rd = study / "rescore" / name
                rd.mkdir(parents=True)
                (rd / "run.toml").write_text('status = "completed"\naccepted = true\n', encoding="utf-8")
            act8_commit = WorkflowEngine(session).next_action()
            self.assertEqual(act8_commit.stage_number, 8)
            self.assertIn("commit", act8_commit.title.lower())

            _git(root, "add", session.study_dir)
            _git(root, "commit", "-m", "study: machine part")

            # Stage 9: Gate (blinded!)
            act9 = WorkflowEngine(session).next_action()
            self.assertEqual(act9.stage_number, 9)
            self.assertTrue(act9.blinded)
            self.assertIn("operate_gate.sh", act9.commands[0].display)

            # Finish gate
            session.gate_path.mkdir(parents=True)
            (session.gate_path / "verdicts.toml").write_text("format = 1\n", encoding="utf-8")

            # Stage 10: 0 rejected runs + practice_coding=False -> Stage 10 is optional,
            # allowing Stage 11 directly without blocking
            stages_after_gate = {st.stage_id: st for st in WorkflowEngine(session).stages()}
            self.assertEqual(stages_after_gate["coding"].status, "optional")
            act11_skip = WorkflowEngine(session).next_action()
            self.assertEqual(act11_skip.stage_number, 11)
            self.assertFalse(any("coding report" in c.display for c in act11_skip.commands))

            # Opt-in practice_coding=True -> routes to Stage 10 practice/coding on fibonacci_binet
            session.practice_coding = True
            act10 = WorkflowEngine(session).next_action()
            self.assertEqual(act10.stage_number, 10)
            self.assertIn("practice", act10.title.lower())
            self.assertIn("practice/coding", act10.commands[0].display)
            self.assertIn("fibonacci_binet", act10.commands[0].display)

            # Finish practice coding -> Stage 11 report (now includes coding report)
            pcode = study / "practice" / "coding"
            pcode.mkdir(parents=True)
            (pcode / "answers-final.toml").write_text("format = 1\n", encoding="utf-8")
            act11 = WorkflowEngine(session).next_action()
            self.assertEqual(act11.stage_number, 11)
            self.assertIn("report", act11.title.lower())
            self.assertTrue(any("coding report" in c.display for c in act11.commands))

            # Finish report -> Done
            (study / "REPORT.md").write_text("# Report\n", encoding="utf-8")
            (study / "REPORT.html").write_text("<html></html>\n", encoding="utf-8")
            act_done = WorkflowEngine(session).next_action()
            self.assertEqual(act_done.stage_id, "done")

    def test_dynamic_plan_loading_from_ui_toml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "custompkg"
            session = self._init_study_repo(root)
            ui_toml = (
                "format = 1\n"
                'pilots = ["custompkg"]\n'
                'protocol = "my-study"\n'
                'study = "study"\n\n'
                "[plan]\n"
                'units = ["gcd"]\n'
                "seeds = [10, 20]\n"
                "mutate_timeout = 25\n"
                "tries = 2\n"
                'setup = ["model-sha256.txt"]\n\n'
                "[[plan.controls]]\n"
                'name = "gcd-positive"\n'
                'unit = "gcd"\n'
                'expected = "accepted"\n'
                'source = "module"\n\n'
                "[[plan.repetitions]]\n"
                'unit = "gcd"\n'
                "seed = 10\n"
            )
            (root / "regen" / "ui.toml").write_text(ui_toml, encoding="utf-8")

            plan = load_study_plan(session)
            self.assertEqual(plan.source_path, (root / "regen" / "ui.toml").resolve())
            self.assertEqual(plan.units, ("gcd",))
            self.assertEqual(plan.seeds, (10, 20))
            self.assertEqual(plan.repetitions, (("gcd", 10),))
            self.assertEqual(plan.mutate_timeout, 25)
            self.assertEqual(plan.max_tries, 2)
            self.assertEqual(plan.planned_run_count, 3)
            self.assertEqual(len(plan.controls), 1)
            self.assertEqual(plan.controls[0].name, "gcd-positive")

    def test_command_uses_lmstudio_detection(self) -> None:
        cwd = Path("/tmp")
        self.assertTrue(
            command_uses_lmstudio(
                CommandSpec(("uv", "run", "babregen", "local", "fibonacci"), cwd, "run")
            )
        )
        self.assertTrue(
            command_uses_lmstudio(
                CommandSpec(("bash", "regen/runs/study/operate_gate.sh"), cwd, "gate")
            )
        )
        self.assertTrue(
            command_uses_lmstudio(
                CommandSpec(("uv", "run", "python", "regen/runs/study/propose_coding.py"), cwd, "code")
            )
        )
        self.assertFalse(
            command_uses_lmstudio(
                CommandSpec(("uv", "run", "babregen", "check", "--strict"), cwd, "check")
            )
        )


if __name__ == "__main__":
    unittest.main()
