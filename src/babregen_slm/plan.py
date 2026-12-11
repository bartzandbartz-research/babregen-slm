"""Dynamic study-plan loader reading babregen's `regen/ui.toml` and `plan.toml`.

Keeps `babregen-slm` synchronized with the target study's declared controls,
units, seeds, repetitions, timeouts, and setup files instead of hardcoding
`mathregen` defaults once the project repository exists.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

from babregen_slm.session import StudySession


class ControlSpec(NamedTuple):
    """One planned control candidate and its expected acceptance verdict."""

    name: str
    unit: str
    source: str  # "module" | "docstring" | "" (custom candidate file)
    expected_accepted: bool


# Fallback controls matching mathregen protocol clause (3) when no ui.toml / plan.toml exists yet.
DEFAULT_CONTROLS: tuple[ControlSpec, ...] = (
    ControlSpec("fibonacci-positive", "fibonacci", "module", True),
    ControlSpec("fibonacci-negative", "fibonacci", "docstring", False),
    ControlSpec("primes-positive", "primes", "module", True),
    ControlSpec("primes-negative", "primes", "docstring", False),
    ControlSpec("fibonacci_doubling", "fibonacci", "candidates/fibonacci_doubling.py", True),
    ControlSpec("primes_sieve", "primes", "candidates/primes_sieve.py", True),
    ControlSpec("fibonacci_binet", "fibonacci", "candidates/fibonacci_binet.py", False),
)


@dataclass(frozen=True)
class ResolvedStudyPlan:
    """Resolved study plan loaded from `regen/ui.toml`, `plan.toml`, or session fallback."""

    controls: tuple[ControlSpec, ...]
    units: tuple[str, ...]
    seeds: tuple[int, ...]
    repetitions: tuple[tuple[str, int], ...]
    mutate_timeout: int
    max_tries: int
    setup_files: tuple[str, ...]
    source_path: Path | None = None

    @property
    def planned_run_count(self) -> int:
        return len(self.units) * len(self.seeds) + len(self.repetitions)


def _parse_plan_table(
    table: dict[str, Any],
    session: StudySession,
    source_path: Path,
) -> ResolvedStudyPlan:
    raw_controls = table.get("controls")
    controls: list[ControlSpec] = []
    if isinstance(raw_controls, list) and raw_controls:
        for item in raw_controls:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "")).strip()
            unit = str(item.get("unit", "")).strip()
            expected_raw = str(item.get("expected", "")).strip().lower()
            source = str(item.get("source", "")).strip()
            if not name or not unit or expected_raw not in ("accepted", "rejected"):
                continue
            controls.append(
                ControlSpec(
                    name=name,
                    unit=unit,
                    source=source,
                    expected_accepted=(expected_raw == "accepted"),
                )
            )

    raw_units = table.get("units")
    units = (
        tuple(str(u) for u in raw_units if str(u).strip())
        if isinstance(raw_units, list) and raw_units
        else tuple(session.units)
    )

    raw_seeds = table.get("seeds")
    seeds = (
        tuple(int(s) for s in raw_seeds)
        if isinstance(raw_seeds, list) and raw_seeds
        else tuple(range(session.seeds_start, session.seeds_end + 1))
    )

    raw_reps = table.get("repetitions")
    repetitions: list[tuple[str, int]] = []
    if isinstance(raw_reps, list):
        for item in raw_reps:
            if isinstance(item, dict) and "unit" in item and "seed" in item:
                repetitions.append((str(item["unit"]), int(item["seed"])))
    elif session.repeat_unit:
        repetitions.append((session.repeat_unit, session.repeat_seed))

    mutate_timeout = (
        int(table["mutate_timeout"])
        if isinstance(table.get("mutate_timeout"), int)
        and not isinstance(table.get("mutate_timeout"), bool)
        else session.mutate_timeout
    )
    max_tries = (
        int(table["tries"])
        if isinstance(table.get("tries"), int)
        and not isinstance(table.get("tries"), bool)
        else 3
    )

    raw_setup = table.get("setup")
    setup_files = (
        tuple(str(f) for f in raw_setup if str(f).strip())
        if isinstance(raw_setup, list) and raw_setup
        else ("model-sha256.txt", "pytest.log")
    )

    return ResolvedStudyPlan(
        controls=tuple(controls) if controls else DEFAULT_CONTROLS,
        units=units,
        seeds=seeds,
        repetitions=tuple(repetitions),
        mutate_timeout=mutate_timeout,
        max_tries=max(1, max_tries),
        setup_files=setup_files,
        source_path=source_path,
    )


def load_study_plan(session: StudySession) -> ResolvedStudyPlan:
    """Load the active study plan from `regen/ui.toml` or `templates/study/plan.toml`.

    Falls back cleanly to `session` parameters and `DEFAULT_CONTROLS` when the
    project has not been cloned or planned yet (Stages 1-2).
    """
    root = session.root_path
    for candidate in (
        root / "regen" / "ui.toml",
        root / "templates" / "study" / "plan.toml",
    ):
        if not candidate.is_file():
            continue
        try:
            data = tomllib.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError):
            continue
        plan_table = data.get("plan")
        if isinstance(plan_table, dict):
            return _parse_plan_table(plan_table, session, candidate)

    repetitions = (
        ((session.repeat_unit, session.repeat_seed),) if session.repeat_unit else ()
    )
    return ResolvedStudyPlan(
        controls=DEFAULT_CONTROLS,
        units=tuple(session.units),
        seeds=tuple(range(session.seeds_start, session.seeds_end + 1)),
        repetitions=repetitions,
        mutate_timeout=session.mutate_timeout,
        max_tries=3,
        setup_files=("model-sha256.txt", "pytest.log"),
        source_path=None,
    )


def resolve_control_candidate_path(
    session: StudySession,
    control: ControlSpec,
) -> str:
    """Resolve the candidate `.py` path relative to `project_root` for a control."""
    if control.source in ("module", "docstring"):
        return f"{session.study_dir}/controls/candidates/{control.name}.py"
    if control.source:
        return control.source
    # Custom control declared in ui.toml with empty source: check project candidates/
    custom = f"candidates/{control.name}.py"
    if (session.root_path / custom).is_file():
        return custom
    return f"{session.study_dir}/controls/candidates/{control.name}.py"
