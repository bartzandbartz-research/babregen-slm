"""Deterministic 11-stage workflow state machine for babregen full studies.

Mirrors the exact stage sequence of full-workflow-setup.qmd and
full-workflow-terminal.qmd, inspecting disk and git state to compute:
- The status of all 11 stages (done / current / pending / blocked)
- The exact next deterministic action with safe `CommandSpec` previews
- Resumable batch planning for Stage 7 (41 runs, abort-only retries, never
  repeating completed runs, hard stop on internal/egress/model_mismatch)
- Conditional Stage 10 coding vs. practice-coding routing
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

from babregen_slm.blinding import BlindingFirewall
from babregen_slm.executor import CommandSpec
from babregen_slm.invariants import STOP_ABORT_CLASSES, check_freeze_readiness
from babregen_slm.plan import (
    DEFAULT_CONTROLS,
    ResolvedStudyPlan,
    load_study_plan,
    resolve_control_candidate_path,
)
from babregen_slm.session import StudySession

__all__ = [
    "DEFAULT_CONTROLS",
    "NextAction",
    "RunSlot",
    "StageSummary",
    "WorkflowEngine",
    "command_uses_lmstudio",
    "inspect_controls",
    "inspect_mutations",
    "inspect_run_slots",
]


def command_uses_lmstudio(spec: CommandSpec) -> bool:
    """Return True if `spec` invokes LM Studio (generator or proposer, `--parallel 1`)."""
    joined = " ".join(spec.argv)
    if "babregen local" in joined:
        return True
    if any(
        token.endswith(("operate_gate.sh", "propose_gate.py", "propose_coding.py"))
        for token in spec.argv
    ):
        return True
    return "--summary-model" in spec.argv


@dataclass(frozen=True)
class StageSummary:
    """High-level status of one of the 11 tutorial stages."""

    number: int
    stage_id: str
    title: str
    status: str  # "done" | "current" | "pending" | "blocked" | "optional"
    detail: str
    role: str  # "M" | "O" | "P" | "G" | "J"


@dataclass(frozen=True)
class NextAction:
    """The single deterministic next step recommended by the WorkflowEngine."""

    stage_number: int
    stage_id: str
    title: str
    role: str
    explanation: str
    commands: tuple[CommandSpec, ...] = ()
    blockers: tuple[str, ...] = ()
    human_browser_step: bool = False
    blinded: bool = False


@dataclass(frozen=True)
class RunSlot:
    """State of one planned regeneration run (unit, seed, optional repeat)."""

    unit: str
    seed: int
    is_repeat: bool = False
    completed: bool = False
    accepted: bool | None = None
    aborted_tries: int = 0
    last_abort_class: str = ""

    @property
    def base_name(self) -> str:
        suffix = "-again" if self.is_repeat else ""
        return f"{self.unit}-seed{self.seed}{suffix}"

    @property
    def next_try_name(self) -> str:
        return f"{self.base_name}-try{self.aborted_tries + 1}"


def _read_toml_safe(path: Path) -> dict | None:
    if not path.is_file():
        return None
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return None


def _git_tag_exists(root: Path, tag: str) -> bool:
    if not root.is_dir():
        return False
    res = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    return res.returncode == 0


_POST_MACHINE_PREFIXES = (
    "gate/",
    "coding/",
    "practice/",
    "figures/",
    "REPORT.md",
    "REPORT.html",
)


def _git_has_uncommitted_machine_part(root: Path, study_rel: str) -> bool:
    """Return True if any machine-part file under `study_rel` is uncommitted.

    Excludes post-machine stages (`gate/`, `coding/`, `practice/`, `REPORT.*`,
    `figures/`) so Stage 9-11 files never falsely revert the engine to Stage 8.
    """
    if not root.is_dir():
        return False
    res = subprocess.run(
        ["git", "status", "--porcelain", "-uall", "--", study_rel],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return False
    prefix = study_rel.rstrip("/") + "/"
    for line in res.stdout.splitlines():
        if not line.strip():
            continue
        # Porcelain format: "XY path" (or "XY old -> new")
        raw_path = line[3:].strip().strip('"')
        if " -> " in raw_path:
            raw_path = raw_path.split(" -> ", 1)[1].strip('"')
        idx = raw_path.find(prefix)
        if idx < 0:
            continue
        sub = raw_path[idx + len(prefix) :]
        if any(sub == p or sub.startswith(p) for p in _POST_MACHINE_PREFIXES):
            continue
        return True
    return False


def inspect_run_slots(
    session: StudySession,
    plan: ResolvedStudyPlan | None = None,
) -> list[RunSlot]:
    """Inspect all planned runs (from `regen/ui.toml` / `plan.toml` or session fallback).

    Enforces protocol clause (8):
    - Completed runs are NEVER repeated.
    - Aborted runs may be retried up to `plan.max_tries` unless abort_class is a hard stop.
    """
    active_plan = plan if plan is not None else load_study_plan(session)
    study_dir = session.study_path
    planned: list[tuple[str, int, bool]] = []
    for unit in active_plan.units:
        for seed in active_plan.seeds:
            planned.append((unit, seed, False))
    for rep_unit, rep_seed in active_plan.repetitions:
        planned.append((rep_unit, rep_seed, True))

    slots: list[RunSlot] = []
    for unit, seed, is_repeat in planned:
        base = f"{unit}-seed{seed}{'-again' if is_repeat else ''}"
        completed = False
        accepted: bool | None = None
        aborted_tries = 0
        last_abort_class = ""
        if study_dir.is_dir():
            for try_idx in range(1, active_plan.max_tries + 1):
                run_toml = study_dir / f"{base}-try{try_idx}" / "run.toml"
                data = _read_toml_safe(run_toml)
                if data is None:
                    continue
                status = str(data.get("status", ""))
                if status == "completed":
                    completed = True
                    accepted = bool(data.get("accepted"))
                    break
                if status == "aborted":
                    aborted_tries = try_idx
                    last_abort_class = str(data.get("abort_class", ""))
        slots.append(
            RunSlot(
                unit=unit,
                seed=seed,
                is_repeat=is_repeat,
                completed=completed,
                accepted=accepted,
                aborted_tries=aborted_tries,
                last_abort_class=last_abort_class,
            )
        )
    return slots


def inspect_controls(
    session: StudySession,
    plan: ResolvedStudyPlan | None = None,
) -> tuple[list[str], list[str], list[str]]:
    """Return (passed_names, missing_names, wrong_verdict_names) for planned controls."""
    active_plan = plan if plan is not None else load_study_plan(session)
    passed: list[str] = []
    missing: list[str] = []
    wrong: list[str] = []
    controls_dir = session.study_path / "controls"
    for ctrl in active_plan.controls:
        data = _read_toml_safe(controls_dir / ctrl.name / "run.toml")
        if data is None:
            missing.append(ctrl.name)
        elif bool(data.get("accepted")) == ctrl.expected_accepted:
            passed.append(ctrl.name)
        else:
            wrong.append(ctrl.name)
    return passed, missing, wrong


def inspect_mutations(
    session: StudySession,
    plan: ResolvedStudyPlan | None = None,
) -> tuple[list[str], list[str], list[Path]]:
    """Return (done_units, missing_units, reports_with_survivors)."""
    active_plan = plan if plan is not None else load_study_plan(session)
    done: list[str] = []
    missing: list[str] = []
    with_survivors: list[Path] = []
    mut_dir = session.study_path / "mutation"
    for unit in active_plan.units:
        report = mut_dir / f"{unit}.toml"
        data = _read_toml_safe(report)
        if data is None:
            missing.append(unit)
        else:
            done.append(unit)
            planted = int(data.get("planted", 0))
            killed = int(data.get("killed", 0))
            if planted > killed:
                with_survivors.append(report)
    return done, missing, with_survivors


class WorkflowEngine:
    """Computes full 11-stage study status and exact next actions."""

    def __init__(self, session: StudySession) -> None:
        self.session = session
        self.firewall = BlindingFirewall(session.gate_path)

    def _stage_checks(self) -> dict[str, bool]:
        s = self.session
        root = s.root_path
        study = s.study_path
        plan = load_study_plan(s)

        cloned = (root / "pyproject.toml").is_file() and (root / "regen").is_dir()
        scripts_ok = all(
            (study / name).is_file()
            for name in ("operate_gate.sh", "propose_gate.py", "propose_coding.py")
        )
        protocol_ok = (root / "regen" / "decisions" / f"{s.protocol}.toml").is_file()
        frozen = cloned and scripts_ok and protocol_ok and _git_tag_exists(root, s.freeze_tag)

        passed_ctrls, missing_ctrls, wrong_ctrls = inspect_controls(s, plan)
        controls_done = bool(frozen and not missing_ctrls and not wrong_ctrls)

        done_muts, missing_muts, survivor_reports = inspect_mutations(s, plan)
        mutation_done = bool(controls_done and not missing_muts)

        canary_data = _read_toml_safe(study / "canary" / "run.toml")
        setup_ok = all((study / "setup" / fname).is_file() for fname in plan.setup_files)
        canary_done = bool(
            mutation_done
            and setup_ok
            and canary_data is not None
            and canary_data.get("status") == "completed"
        )

        slots = inspect_run_slots(s, plan)
        runs_done = bool(canary_done and slots and all(sl.completed for sl in slots))

        rescore_dir = study / "rescore"
        rescored_count = (
            sum(
                1
                for sl in slots
                if any(
                    (rescore_dir / f"{sl.base_name}-try{k}" / "run.toml").is_file()
                    for k in range(1, plan.max_tries + 1)
                )
            )
            if rescore_dir.is_dir()
            else 0
        )
        rescore_done = bool(runs_done and rescored_count == len(slots))
        machine_committed = bool(
            rescore_done and not _git_has_uncommitted_machine_part(root, s.study_dir)
        )

        gate_needed = bool(survivor_reports)
        gate_done = bool(
            mutation_done and ((not gate_needed) or (s.gate_path / "verdicts.toml").is_file())
        )

        coding_rel, is_practice = s.resolve_coding_rel()
        coding_dir = root / coding_rel
        practice_started = is_practice and (coding_dir / "coding.toml").is_file()
        coding_optional = bool(is_practice and not s.practice_coding and not practice_started)
        coding_done = (coding_dir / "answers-final.toml").is_file()

        report_done = (study / "REPORT.md").is_file() and (study / "REPORT.html").is_file()

        return {
            "cloned": cloned,
            "frozen": frozen,
            "controls_done": controls_done,
            "wrong_controls": bool(wrong_ctrls),
            "mutation_done": mutation_done,
            "canary_done": canary_done,
            "runs_done": runs_done,
            "rescore_done": rescore_done,
            "machine_committed": machine_committed,
            "gate_needed": gate_needed,
            "gate_done": gate_done,
            "coding_optional": coding_optional,
            "coding_done": coding_done,
            "report_done": report_done,
        }

    def stages(self) -> list[StageSummary]:
        """Return all 11 stages with live status."""
        s = self.session
        plan = load_study_plan(s)
        flags = self._stage_checks()
        passed_ctrls, missing_ctrls, wrong_ctrls = inspect_controls(s, plan)
        done_muts, _missing_muts, survivor_reports = inspect_mutations(s, plan)
        slots = inspect_run_slots(s, plan)
        completed_runs = sum(1 for sl in slots if sl.completed)
        aborted_stop = [
            sl for sl in slots if not sl.completed and sl.last_abort_class in STOP_ABORT_CLASSES
        ]
        coding_rel, is_practice = s.resolve_coding_rel()

        coding_detail = (
            "0 rejected runs — study coding validly 'not done' (enable --practice-coding to practice)"
            if flags["coding_optional"]
            else f"Dir `{coding_rel}` " + ("complete" if flags["coding_done"] else "pending")
        )

        raw_specs: list[tuple[int, str, str, bool, bool, bool, str, str]] = [
            (
                1,
                "setup-clone",
                "Tools, model & clone",
                flags["cloned"],
                False,
                False,
                "M",
                f"Project at {s.root_path}" if flags["cloned"] else "Clone mathregen at pinned tag & check tools/model",
            ),
            (
                2,
                "freeze",
                "Helper scripts, protocol & freeze",
                flags["frozen"],
                False,
                False,
                "M / J",
                f"Frozen at tag `{s.freeze_tag}`" if flags["frozen"] else "Copy helper scripts, create protocol record, tag freeze",
            ),
            (
                3,
                "drafts",
                "Drafts of records (optional)",
                flags["frozen"],
                False,
                True,
                "M",
                "Optional `new-unit --dry-run` comparison",
            ),
            (
                4,
                "controls",
                f"Controls ({len(plan.controls)} known verdicts)",
                flags["controls_done"],
                bool(wrong_ctrls),
                False,
                "M / J",
                (
                    f"BLOCKED: unexpected control verdict(s): {', '.join(wrong_ctrls)}"
                    if wrong_ctrls
                    else f"{len(passed_ctrls)}/{len(plan.controls)} controls passed"
                ),
            ),
            (
                5,
                "mutation",
                "Mutation analysis",
                flags["mutation_done"],
                False,
                False,
                "J",
                f"{len(done_muts)}/{len(plan.units)} units mutated ({len(survivor_reports)} with survivors)",
            ),
            (
                6,
                "canary",
                "Setup files & canary",
                flags["canary_done"],
                False,
                False,
                "M / G",
                "Canary confinement verified" if flags["canary_done"] else "Write setup files & run confinement canary",
            ),
            (
                7,
                "runs",
                f"Regeneration runs ({len(slots)} planned)",
                flags["runs_done"],
                bool(aborted_stop),
                False,
                "G / J",
                (
                    f"STOP: non-retryable abort_class in {aborted_stop[0].base_name} ({aborted_stop[0].last_abort_class})"
                    if aborted_stop
                    else f"{completed_runs}/{len(slots)} runs completed"
                ),
            ),
            (
                8,
                "reproduction",
                "Rescore & commit machine part",
                flags["machine_committed"],
                False,
                False,
                "J / M",
                (
                    "Rescored & committed"
                    if flags["machine_committed"]
                    else ("Rescored; awaiting $HOME scrub & commit" if flags["rescore_done"] else "Reproduce verdicts via `babregen rescore`")
                ),
            ),
            (
                9,
                "gate",
                "Mutation gate (blinded)",
                flags["gate_done"],
                False,
                False,
                "O / P / M",
                (
                    "Pending Stage 5 mutation analysis"
                    if not flags["mutation_done"]
                    else (
                        "No surviving mutants (skipped)"
                        if not flags["gate_needed"]
                        else (
                            "Gate complete (`verdicts.toml` written)"
                            if flags["gate_done"]
                            else ("BLINDED — gate in progress" if self.firewall.is_gate_blinded() else "Start operator script & rate survivors blind")
                        )
                    )
                ),
            ),
            (
                10,
                "coding",
                "Coding of rejected runs" + (" (optional practice)" if is_practice else ""),
                flags["coding_done"],
                False,
                flags["coding_optional"],
                "M / P",
                coding_detail,
            ),
            (
                11,
                "results",
                "Results & final report",
                flags["report_done"],
                False,
                False,
                "M",
                "REPORT.md & REPORT.html generated" if flags["report_done"] else "Generate REPORT.md/HTML/figures & commit",
            ),
        ]

        summaries: list[StageSummary] = []
        found_current = False
        for num, sid, title, done, blocked, is_opt, role, detail in raw_specs:
            if is_opt:
                status = "optional"
            elif blocked:
                status = "blocked"
                found_current = True
            elif done:
                status = "done"
            elif not found_current:
                status = "current"
                found_current = True
            else:
                status = "pending"
            summaries.append(
                StageSummary(
                    number=num,
                    stage_id=sid,
                    title=title,
                    status=status,
                    detail=detail,
                    role=role,
                )
            )
        return summaries

    def next_action(self) -> NextAction:
        """Compute the exact next deterministic action and its CommandSpecs."""
        s = self.session
        flags = self._stage_checks()
        plan = load_study_plan(s)

        if not flags["cloned"]:
            return self._next_stage_1_clone()
        if not flags["frozen"]:
            return self._next_stage_2_freeze()

        ctrl_action = self._next_stage_4_controls(plan)
        if ctrl_action is not None:
            return ctrl_action

        _done_muts, missing_muts, survivor_reports = inspect_mutations(s, plan)
        if missing_muts:
            return self._next_stage_5_mutation(plan, missing_muts)
        if not flags["canary_done"]:
            return self._next_stage_6_canary(plan)

        slots = inspect_run_slots(s, plan)
        if any(not sl.completed for sl in slots):
            return self._next_stage_7_runs(plan, slots)
        if not flags["rescore_done"]:
            return self._next_stage_8_rescore()
        if not flags["machine_committed"]:
            return self._next_stage_8_commit()
        if flags["gate_needed"] and not flags["gate_done"]:
            return self._next_stage_9_gate(survivor_reports)
        if not flags["coding_done"] and not flags["coding_optional"]:
            return self._next_stage_10_coding()
        if not flags["report_done"]:
            return self._next_stage_11_report(flags)
        return self._next_done()

    def _next_stage_1_clone(self) -> NextAction:
        s = self.session
        root = s.root_path
        parent = root.parent.parent
        clone_dir = root.parent
        return NextAction(
            stage_number=1,
            stage_id="setup-clone",
            title="Clone babregen-examples at pinned tag & create study environment",
            role="M",
            explanation=(
                f"Clones `{s.examples_repo}` at tag `{s.examples_tag}`, creates branch "
                f"`{s.branch}`, and runs `uv sync` + `babregen check --strict`."
            ),
            commands=(
                CommandSpec(
                    argv=(
                        "git",
                        "clone",
                        "--branch",
                        s.examples_tag,
                        s.examples_repo,
                        str(clone_dir),
                    ),
                    cwd=parent if parent.exists() else Path.home(),
                    description=f"Clone examples repo at tag {s.examples_tag}",
                ),
                CommandSpec(
                    argv=("git", "switch", "-c", s.branch),
                    cwd=root,
                    description=f"Create local study branch `{s.branch}`",
                ),
                CommandSpec(
                    argv=("uv", "sync"),
                    cwd=root,
                    description="Install pinned Python & babregen environment",
                ),
                CommandSpec(
                    argv=("uv", "run", "babregen", "check", "--strict"),
                    cwd=root,
                    description="Run initial static check",
                    mutates_state=False,
                ),
            ),
        )

    def _next_stage_2_freeze(self) -> NextAction:
        s = self.session
        root = s.root_path
        freeze_checks = check_freeze_readiness(s)
        blockers = tuple(
            f"{c.check_id}: {c.summary} ({c.remediation})"
            for c in freeze_checks
            if c.status == "fail"
        )
        return NextAction(
            stage_number=2,
            stage_id="freeze",
            title="Copy helper scripts, write protocol record & freeze tag",
            role="M / J",
            explanation=(
                "Copies `operate_gate.sh`, `propose_gate.py`, `propose_coding.py`, and "
                "`agents.toml`, writes the cited protocol record (`--cite` avoids COMPACT06), "
                "writes `regen/ui.toml` via `babregen plan`, verifies `check --strict`, "
                f"and commits + tags `{s.freeze_tag}`."
            ),
            blockers=blockers,
            commands=(
                CommandSpec(
                    argv=(
                        "uv",
                        "run",
                        "babregen",
                        "plan",
                        "templates/study/plan.toml",
                        "--protocol",
                        s.protocol,
                        "--study",
                        Path(s.study_dir).name,
                    ),
                    cwd=root,
                    description="Write study plan into regen/ui.toml",
                ),
                CommandSpec(
                    argv=("uv", "run", "babregen", "check", "--strict"),
                    cwd=root,
                    description="Verify 0 errors and 0 warnings before freeze",
                    mutates_state=False,
                ),
                CommandSpec(
                    argv=(
                        "git",
                        "add",
                        "regen/architecture.toml",
                        "regen/ui.toml",
                        f"regen/decisions/{s.protocol}.toml",
                        "regen/agents.toml",
                        s.study_dir,
                    ),
                    cwd=root,
                    description="Stage protocol record, UI plan, and helper scripts",
                ),
                CommandSpec(
                    argv=(
                        "git",
                        "commit",
                        "-m",
                        "study: the protocol record and the helper scripts",
                    ),
                    cwd=root,
                    description="Commit frozen protocol and helper scripts",
                ),
                CommandSpec(
                    argv=("git", "tag", s.freeze_tag),
                    cwd=root,
                    description=f"Tag frozen base commit as `{s.freeze_tag}`",
                ),
            ),
        )

    def _next_stage_4_controls(self, plan: ResolvedStudyPlan) -> NextAction | None:
        s = self.session
        root = s.root_path
        _passed_ctrls, missing_ctrls, wrong_ctrls = inspect_controls(s, plan)
        if wrong_ctrls:
            return NextAction(
                stage_number=4,
                stage_id="controls",
                title=f"STOP: Control verdict mismatch ({', '.join(wrong_ctrls)})",
                role="J",
                explanation=(
                    "A control candidate produced an unexpected verdict. Per protocol clause (3), "
                    "no model run may start until the discrepancy is investigated."
                ),
                blockers=tuple(
                    f"Control `{name}` did not match expected verdict. Inspect `{s.study_dir}/controls/{name}.log`."
                    for name in wrong_ctrls
                ),
            )
        if not missing_ctrls:
            return None
        cmds = [
            CommandSpec(
                argv=(
                    "uv",
                    "run",
                    "babregen",
                    "score",
                    ctrl.unit,
                    resolve_control_candidate_path(s, ctrl),
                    "--base",
                    s.freeze_tag,
                    "--out",
                    f"{s.study_dir}/controls/{ctrl.name}",
                ),
                cwd=root,
                description=f"Score control `{ctrl.name}` (expect {'accept' if ctrl.expected_accepted else 'reject'})",
                log_file=s.study_path / "controls" / f"{ctrl.name}.log",
                allowed_exit_codes=(0,) if ctrl.expected_accepted else (1,),
            )
            for ctrl in plan.controls
            if ctrl.name in missing_ctrls
        ]
        return NextAction(
            stage_number=4,
            stage_id="controls",
            title=f"Score remaining {len(missing_ctrls)} control(s)",
            role="M / J",
            explanation=(
                "Verifies the acceptance rule on this machine with known-good and known-bad "
                f"candidates against `{s.freeze_tag}` before any model runs."
            ),
            commands=tuple(cmds),
        )

    def _next_stage_5_mutation(
        self, plan: ResolvedStudyPlan, missing_muts: list[str]
    ) -> NextAction:
        s = self.session
        root = s.root_path
        cmds = [
            CommandSpec(
                argv=(
                    "uv",
                    "run",
                    "babregen",
                    "mutate",
                    unit,
                    "--timeout",
                    str(plan.mutate_timeout),
                    "--out",
                    f"{s.study_dir}/mutation/{unit}.toml",
                ),
                cwd=root,
                description=f"Mutate unit `{unit}` (exit 0 or 1 are both valid results)",
                log_file=s.study_path / "mutation" / f"{unit}.log",
                allowed_exit_codes=(0, 1),
            )
            for unit in missing_muts
        ]
        return NextAction(
            stage_number=5,
            stage_id="mutation",
            title=f"Run mutation analysis for {', '.join(missing_muts)}",
            role="J",
            explanation=(
                "Plants small faults in each unit to grade the durable evaluations. "
                "Exit code 1 simply means surviving mutants were found (they go to Stage 9)."
            ),
            commands=tuple(cmds),
        )

    def _next_stage_6_canary(self, plan: ResolvedStudyPlan) -> NextAction:
        s = self.session
        root = s.root_path
        stage6_blockers: list[str] = []
        stage6_cmds: list[CommandSpec] = []
        sha_file = s.study_path / "setup" / "model-sha256.txt"
        if "model-sha256.txt" in plan.setup_files and not sha_file.is_file():
            if not s.model.has_valid_sha():
                stage6_blockers.append(
                    "Model SHA-256 is not recorded in session.toml yet. "
                    "Run `babregen-slm init --compute-sha` (or `--sha256 <64-hex>`)."
                )
            else:
                model_basename = Path(s.model.model_file).name or s.model.generator
                sha_line = f"{s.model.sha256.lower()}  {model_basename}\n"
                stage6_cmds.append(
                    CommandSpec(
                        argv=(
                            sys.executable,
                            "-c",
                            (
                                "import pathlib, sys; p = pathlib.Path(sys.argv[1]); "
                                "p.parent.mkdir(parents=True, exist_ok=True); "
                                "p.write_text(sys.argv[2], encoding='utf-8')"
                            ),
                            str(sha_file),
                            sha_line,
                        ),
                        cwd=root,
                        description="Write setup/model-sha256.txt from cached session SHA-256",
                    )
                )
        if (
            "pytest.log" in plan.setup_files
            and not (s.study_path / "setup" / "pytest.log").is_file()
        ):
            stage6_cmds.append(
                CommandSpec(
                    argv=("uv", "run", "pytest", "-q", "-p", "no:cacheprovider"),
                    cwd=root,
                    description="Run baseline test suite and save setup/pytest.log",
                    log_file=s.study_path / "setup" / "pytest.log",
                )
            )
        stage6_cmds.append(
            CommandSpec(
                argv=(
                    "uv",
                    "run",
                    "babregen",
                    "local",
                    plan.units[0],
                    *s.gen_args(),
                    "--canary",
                    "--out",
                    f"{s.study_dir}/canary",
                ),
                cwd=root,
                description="Run confinement canary against local LM Studio server",
                log_file=s.study_path / "canary.log",
            )
        )
        return NextAction(
            stage_number=6,
            stage_id="canary",
            title="Write setup records & run confinement canary",
            role="M / G",
            explanation=(
                "Records `setup/model-sha256.txt` and `setup/pytest.log`, then runs "
                "`babregen local --canary` to verify the model is isolated and toolless."
            ),
            blockers=tuple(stage6_blockers),
            commands=tuple(stage6_cmds),
        )

    def _next_stage_7_runs(
        self, plan: ResolvedStudyPlan, slots: list[RunSlot]
    ) -> NextAction:
        s = self.session
        root = s.root_path
        pending_slots = [sl for sl in slots if not sl.completed]
        stop_slots = [
            sl for sl in pending_slots if sl.last_abort_class in STOP_ABORT_CLASSES
        ]
        if stop_slots:
            sl = stop_slots[0]
            return NextAction(
                stage_number=7,
                stage_id="runs",
                title=f"STOP: Non-retryable abort in `{sl.base_name}` ({sl.last_abort_class})",
                role="G / J",
                explanation=(
                    "Abort classes `internal`, `egress`, and `model_mismatch` must NOT be "
                    "retried automatically because driver, isolation, or model identity failed."
                ),
                blockers=(
                    f"Inspect `{s.study_dir}/{sl.base_name}-try{sl.aborted_tries}/run.toml` "
                    f"for abort_class `{sl.last_abort_class}`.",
                ),
            )
        exhausted = [sl for sl in pending_slots if sl.aborted_tries >= plan.max_tries]
        if exhausted:
            return NextAction(
                stage_number=7,
                stage_id="runs",
                title=f"STOP: `{exhausted[0].base_name}` reached max {plan.max_tries} aborted tries",
                role="M",
                explanation=(
                    f"Protocol clause (8) caps retries of an aborted run at {plan.max_tries} tries. "
                    "Record a deviation in `deviations.toml` before proceeding."
                ),
                blockers=(f"{exhausted[0].base_name} exhausted {plan.max_tries} tries.",),
            )

        cmds = [
            CommandSpec(
                argv=(
                    "uv",
                    "run",
                    "babregen",
                    "local",
                    sl.unit,
                    *s.gen_args(),
                    "--seed",
                    str(sl.seed),
                    "--out",
                    f"{s.study_dir}/{sl.next_try_name}",
                ),
                cwd=root,
                description=(
                    f"Run `{sl.next_try_name}`"
                    + (" (retry after abort)" if sl.aborted_tries else "")
                ),
                log_file=s.study_path / f"{sl.next_try_name}.log",
                allowed_exit_codes=(0, 1),
            )
            for sl in pending_slots
        ]
        return NextAction(
            stage_number=7,
            stage_id="runs",
            title=f"Execute {len(pending_slots)} remaining regeneration run(s)",
            role="G / J",
            explanation=(
                "Resumable batch queue: completed runs are skipped automatically and never "
                "repeated; only retryable aborted runs advance to `-try2`/`-try3`. "
                "Use `babregen-slm run --limit N` to run a smaller batch."
            ),
            commands=tuple(cmds),
        )

    def _next_stage_8_rescore(self) -> NextAction:
        s = self.session
        root = s.root_path
        return NextAction(
            stage_number=8,
            stage_id="reproduction",
            title="Reproduce all run verdicts with `babregen rescore`",
            role="J",
            explanation=(
                "Re-scores every final candidate against the frozen commit without invoking "
                "the model. Must show 0 differing verdicts."
            ),
            commands=(
                CommandSpec(
                    argv=(
                        "uv",
                        "run",
                        "babregen",
                        "rescore",
                        s.study_dir,
                        "--out",
                        f"{s.study_dir}/rescore",
                    ),
                    cwd=root,
                    description="Reproduce all completed run verdicts",
                ),
            ),
        )

    def _next_stage_8_commit(self) -> NextAction:
        s = self.session
        root = s.root_path
        return NextAction(
            stage_number=8,
            stage_id="reproduction",
            title="Scrub $HOME from logs, verify check --strict, and commit machine part",
            role="M",
            explanation=(
                "Run `babregen-slm scrub-home` to sanitize pytest logs without touching "
                "hash-bound files (`run.toml`, `bundle.md`, `sessions.jsonl`), then commit "
                "the machine archive before starting the gate."
            ),
            commands=(
                CommandSpec(
                    argv=("uv", "run", "babregen", "check", "--strict"),
                    cwd=root,
                    description="Static check must pass with 0 errors/warnings",
                    mutates_state=False,
                ),
                CommandSpec(
                    argv=("git", "add", s.study_dir),
                    cwd=root,
                    description="Stage entire machine-part study archive",
                ),
                CommandSpec(
                    argv=(
                        "git",
                        "commit",
                        "-m",
                        "study: controls, mutation analysis, canary, runs and reproduction",
                    ),
                    cwd=root,
                    description="Commit machine part before gate and coding",
                ),
            ),
        )

    def _next_stage_9_gate(self, survivor_reports: list[Path]) -> NextAction:
        s = self.session
        root = s.root_path
        gate = s.gate_path
        rel_reports = tuple(str(p.relative_to(root)) for p in survivor_reports)
        if not (gate / "seal.toml").is_file():
            return NextAction(
                stage_number=9,
                stage_id="gate",
                title="Run gate operator script (`operate_gate.sh`) and commit seal",
                role="O / P",
                explanation=(
                    "Starts the gate, generates both independent proposals in fresh sessions, "
                    "draws planted assignments, and writes `seal.toml` WITHOUT revealing any "
                    "verdict or reason. Blinding firewall locks `gate/sealed/`."
                ),
                blinded=True,
                commands=(
                    CommandSpec(
                        argv=(
                            "bash",
                            f"{s.study_dir}/operate_gate.sh",
                            s.gate_rel,
                            s.model.proposer,
                            *rel_reports,
                        ),
                        cwd=root,
                        description="Run blinded gate operator script",
                    ),
                    CommandSpec(
                        argv=("git", "add", f"{s.gate_rel}/seal.toml"),
                        cwd=root,
                        description="Stage gate seal before building first review page",
                    ),
                    CommandSpec(
                        argv=("git", "commit", "-m", "gate: seal"),
                        cwd=root,
                        description="Commit gate seal",
                    ),
                ),
            )

        # Determine which rating page is next without EVER touching sealed/
        if not (gate / "rating-blind.toml").is_file():
            stage_name = "blind"
        elif not (gate / "rating-second.toml").is_file():
            stage_name = "second"
        else:
            stage_name = "third"
        page_file = f"{s.gate_rel}/gate-{stage_name}.html"
        return NextAction(
            stage_number=9,
            stage_id="gate",
            title=f"Gate rating ({stage_name} stage): build page, rate in browser, intake & commit",
            role="M",
            explanation=(
                f"Builds `{page_file}` for human rating in the browser. After downloading "
                f"`gate-{stage_name}-<hash8>.toml`, locate it with `babregen-slm find-intake`, "
                "intake it with `babregen gate intake`, and commit before generating the next page. "
                "`gate/sealed/` stays strictly blocked."
            ),
            human_browser_step=True,
            blinded=True,
            commands=(
                CommandSpec(
                    argv=("uv", "run", "babregen", "gate", "page", s.gate_rel),
                    cwd=root,
                    description=f"Generate gate {stage_name} HTML review page",
                ),
                CommandSpec(
                    argv=("uv", "run", "babregen", "gate", "check", s.gate_rel),
                    cwd=root,
                    description="Verify current gate stage & integrity",
                    mutates_state=False,
                ),
            ),
        )

    def _next_stage_10_coding(self) -> NextAction:
        s = self.session
        root = s.root_path
        coding_rel, is_practice = s.resolve_coding_rel()
        coding_dir = root / coding_rel
        rejected = s.rejected_run_dirs()
        if not (coding_dir / "coding.toml").is_file():
            targets = (
                tuple(rejected)
                if rejected
                else (f"{s.study_dir}/controls/fibonacci_binet",)
            )
            note = (
                f"{len(rejected)} rejected run(s) will be coded in `{coding_rel}`."
                if rejected
                else (
                    "0 runs were rejected — study coding is validly 'not done'. "
                    f"Optional practice coding starts in `{coding_rel}` on `fibonacci_binet` "
                    "so it stays cleanly separated from study results."
                )
            )
            return NextAction(
                stage_number=10,
                stage_id="coding",
                title="Start coding" + (" (practice on fibonacci_binet)" if is_practice else ""),
                role="M",
                explanation=note,
                commands=(
                    CommandSpec(
                        argv=("uv", "run", "babregen", "coding", "start", coding_rel, *targets),
                        cwd=root,
                        description="Initialize coding directory and briefs",
                    ),
                    CommandSpec(
                        argv=("uv", "run", "babregen", "coding", "page", coding_rel),
                        cwd=root,
                        description="Generate own-answers review page",
                    ),
                ),
            )
        if not (coding_dir / "answers-own.toml").is_file():
            return NextAction(
                stage_number=10,
                stage_id="coding",
                title="Rate own coding answers in browser, intake & commit",
                role="M",
                explanation=(
                    f"Open `{coding_rel}/coding-own.html`, save your own categories before "
                    "running the proposer, download the TOML, intake, and commit."
                ),
                human_browser_step=True,
                commands=(
                    CommandSpec(
                        argv=("uv", "run", "babregen", "coding", "page", coding_rel),
                        cwd=root,
                        description="Ensure coding-own.html is built",
                    ),
                ),
            )
        if not (coding_dir / "proposals").is_dir():
            return NextAction(
                stage_number=10,
                stage_id="coding",
                title="Generate & verify coding proposals with local proposer",
                role="P / J",
                explanation=(
                    "Runs `propose_coding.py` for BRIEF.md and BRIEF-CHECK.md, then checks "
                    "every quotation line-by-line with `babregen coding check`."
                ),
                commands=(
                    CommandSpec(
                        argv=(
                            "uv",
                            "run",
                            "python",
                            f"{s.study_dir}/propose_coding.py",
                            f"{coding_rel}/BRIEF.md",
                            "--model",
                            s.model.proposer,
                        ),
                        cwd=root,
                        description="Write coding proposals (BRIEF.md)",
                    ),
                    CommandSpec(
                        argv=(
                            "uv",
                            "run",
                            "python",
                            f"{s.study_dir}/propose_coding.py",
                            f"{coding_rel}/BRIEF-CHECK.md",
                            "--model",
                            s.model.proposer,
                        ),
                        cwd=root,
                        description="Independently check coding proposals (BRIEF-CHECK.md)",
                    ),
                    CommandSpec(
                        argv=("uv", "run", "babregen", "coding", "check", coding_rel),
                        cwd=root,
                        description="Verify proposal quotes against archived files",
                        mutates_state=False,
                    ),
                ),
            )
        return NextAction(
            stage_number=10,
            stage_id="coding",
            title="Complete final coding answers in browser, intake & commit",
            role="M",
            explanation=(
                f"Build `{coding_rel}/coding-final.html`, finalize categories alongside "
                "proposals, intake, run `coding check`, and commit."
            ),
            human_browser_step=True,
            commands=(
                CommandSpec(
                    argv=("uv", "run", "babregen", "coding", "page", coding_rel),
                    cwd=root,
                    description="Generate coding-final.html review page",
                ),
                CommandSpec(
                    argv=("uv", "run", "babregen", "coding", "check", coding_rel),
                    cwd=root,
                    description="Verify final coding integrity",
                    mutates_state=False,
                ),
            ),
        )

    def _next_stage_11_report(self, flags: dict[str, bool]) -> NextAction:
        s = self.session
        root = s.root_path
        coding_rel, _ = s.resolve_coding_rel()
        stage11_cmds: list[CommandSpec] = []
        if flags["gate_needed"]:
            stage11_cmds.append(
                CommandSpec(
                    argv=("uv", "run", "babregen", "gate", "report", s.gate_rel),
                    cwd=root,
                    description="Print mutation gate report",
                    mutates_state=False,
                )
            )
        if (root / coding_rel / "answers-final.toml").is_file():
            stage11_cmds.append(
                CommandSpec(
                    argv=("uv", "run", "babregen", "coding", "report", coding_rel),
                    cwd=root,
                    description="Print coding report",
                    mutates_state=False,
                )
            )
        stage11_cmds.extend(
            [
                CommandSpec(
                    argv=(
                        "uv",
                        "run",
                        "babregen",
                        "report",
                        s.study_dir,
                        "--html",
                        "--figures",
                        f"{s.study_dir}/figures",
                    ),
                    cwd=root,
                    description="Generate REPORT.md, REPORT.html, and charts",
                ),
                CommandSpec(
                    argv=(
                        "git",
                        "add",
                        f"{s.study_dir}/REPORT.md",
                        f"{s.study_dir}/REPORT.html",
                        f"{s.study_dir}/figures",
                    ),
                    cwd=root,
                    description="Stage generated report and figures",
                ),
                CommandSpec(
                    argv=("git", "commit", "-m", "study: the report and its figures"),
                    cwd=root,
                    description="Commit study report",
                ),
            ]
        )
        return NextAction(
            stage_number=11,
            stage_id="results",
            title="Generate final study report, charts & commit archive",
            role="M",
            explanation=(
                "Builds deterministic REPORT.md, REPORT.html, and SVG/PDF figures, "
                "runs final checks, and commits the completed report."
            ),
            commands=tuple(stage11_cmds),
        )

    def _next_done(self) -> NextAction:
        s = self.session
        return NextAction(
            stage_number=11,
            stage_id="done",
            title="Study complete",
            role="M",
            explanation=(
                f"All stages are complete and `{s.study_dir}/REPORT.html` is generated. "
                "You may optionally generate an LLM narrative summary with "
                "`--summary-model` or push the archive branch."
            ),
        )
