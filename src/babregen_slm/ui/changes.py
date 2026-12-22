# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The changes after the runs: where the part Change of a study is.

The plan of a study can name changes of the records that are made after the report is
written (``[[plan.changes]]`` of ``regen/ui.toml``), each with the units that it must make
stale. A person makes a change and commits it. The press of the part Change then stores what
``babregen stale`` names in ``<study>/change/<name>/stale.json``, regenerates every unit that
it names once, commits the folder of the change and pushes. After the last change the report
is written again, so that it states what the tool named.

A project can hold a change as a patch, ``templates/study/changes/<name>.patch``. The press
then makes the change itself: it applies the patch and commits the files that the patch
names, and goes on as after a commit of a person. `patch_problem` says why a patch is not
applied. The change is then the person's, as a change without a patch is.

`change_state` reads the plan, the folders and git and says which step is open and whose it
is. It writes nothing. `apply_work`, `stale_work` and `plan_regeneration` are the three steps that this
module runs, with the words of the table of `babregen_slm.ui.parts`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen import studyfacts
from babregen._tools import ConfigurationError
from babregen.spec import RegenSpec, SpecError, resolve_unit
from babregen.studyplan import Change, StudyPlan, UiConfig, load_ui

from babregen_slm.preflight import generator_gap
from babregen_slm.ui import commit, freeze, guide, html, parts, results, steps
from babregen_slm.ui.config import DEFAULT_ENDPOINT
from babregen_slm.ui.jobs import Outcome
from babregen_slm.ui.project import below_project, read_toml, unit_stem

__all__ = [
    "CHANGES",
    "PATCHES",
    "STALE_FILE",
    "ChangeState",
    "apply_message",
    "apply_work",
    "change_state",
    "machine_changes",
    "message",
    "named_units",
    "patch_files",
    "patch_of",
    "patch_problem",
    "plan_regeneration",
    "report_changes",
    "seed_of",
    "stale_command",
    "stale_work",
]

CHANGES = "change"
"""The directory of a study that holds the changes after the runs, one directory each, as
``babregen report`` reads it."""

STALE_FILE = "stale.json"
"""The file of a change that holds the output of ``babregen stale --order --format json``."""

PATCHES = "templates/study/changes"
"""The directory of a project that holds the changes after the runs as patches, one file
``<name>.patch`` for a change of the plan: the output of ``git diff`` in the project."""

STALE_TIMEOUT = 300
"""Seconds that ``babregen stale`` may take."""


@dataclass(frozen=True)
class ChangeState:
    """Where the changes after the runs are.

    Attributes:
        step (str): The key of the step of the part Change that is open; ``edit`` if the
            change is the person's to make and commit, ``apply`` if the press makes it
            from its patch, ``stop`` if a person must decide,
            and ``""`` if every change is made and the report is written again, committed
            and pushed.
        action (guide.Action): The action of that step, for the page Study.
        name (str): The change that is open; ``""`` once every change is made.
        position (int): Its place among the changes of the plan, from 1.
        total (int): How many changes the plan names.
        unit (str): The unit that the step ``runs`` regenerates next.
        expected (tuple[str, ...]): The units that the plan expects to be stale.
        files (tuple[str, ...]): The files that the commit of the open change takes.
        begun (bool): Whether a change of the plan has its ``stale.json``.
    """

    step: str
    action: guide.Action
    name: str = ""
    position: int = 0
    total: int = 0
    unit: str = ""
    expected: tuple[str, ...] = ()
    files: tuple[str, ...] = ()
    begun: bool = False


def machine_changes(root: Path, study: str, inside: str | None = None) -> list[str]:
    """The files of the machine part of the study that are not committed: what
    `babregen.studyfacts.study_changes` lists, without the files below ``change/``. The
    changes after the runs are no part of the machine part. The part Change commits them.

    Raises:
        ConfigurationError: If git fails.
    """
    below = f"{study}/{CHANGES}/"
    return [
        name
        for name in studyfacts.study_changes(root, study, inside)
        if not name.startswith(below)
    ]


def _folder_changes(root: Path, study: str, name: str, inside: str | None) -> list[str]:
    """The files of the folder of the change `name` that are not committed."""
    below = f"{study}/{CHANGES}/{name}/"
    return [
        file
        for file in studyfacts.study_changes(root, study, inside)
        if file.startswith(below)
    ]


def report_changes(root: Path, study: str, inside: str | None = None) -> list[str]:
    """The files of the report that are new, changed or removed and not committed:
    ``REPORT.md``, ``REPORT.html`` and the files below ``figures/``. A report that is
    written again leaves a chart that did not change as it is, and it removes the file of a
    chart that it no longer draws. The commit of the report takes exactly these files.

    Raises:
        ConfigurationError: If git fails.
    """
    where = _git.prefix(root) if inside is None else inside
    places = [f"{study}/REPORT.md", f"{study}/REPORT.html", f"{study}/figures"]
    return sorted(
        {
            listed[len(where) :]
            for _state, listed in _git.status_entries(root, places)
            if listed.startswith(where)
        }
    )


def message(name: str) -> str:
    """The message of the commit of the folder of the change `name`, from the table of the
    parts."""
    words = parts.step("Change", "commit").commands[1]
    return parts.fill(words, change=name, files=())[5]


def seed_of(plan: StudyPlan) -> int:
    """The seed of a regeneration after a change: the first seed of the plan, and 1 if the
    plan names none."""
    return plan.seeds[0] if plan.seeds else 1


def _babregen(root: Path, words: tuple[str, ...]) -> list[str]:
    """The argument list of a command of the table: the interpreter in the place of the
    word ``babregen``."""
    return [sys.executable, "-m", "babregen", "--root", str(root), *words[1:]]


def stale_command(root: Path) -> list[str]:
    """The command of the step ``stale``, from the table of the parts."""
    return _babregen(root, parts.fill(parts.step("Change", "stale").commands[0]))


def apply_message(name: str) -> str:
    """The message of the commit of the change `name` that the press makes from its patch,
    from the table of the parts."""
    words = parts.step("Change", "apply").commands[2]
    return parts.fill(words, change=name, files=())[5]


def patch_of(root: Path, name: str) -> str:
    """The path of the patch of the change `name` below the project; ``""`` if the project
    holds no such file."""
    rel = f"{PATCHES}/{name}.patch"
    return rel if (root / rel).is_file() else ""


def _apply(root: Path, inside: str | None, *words: str):  # type: ignore[no-untyped-def]
    """``git apply`` with `words`, the paths of the patch read below the project."""
    where = _git.prefix(root) if inside is None else inside
    place = (f"--directory={where}",) if where else ()
    return commit.run_git(root, "apply", *place, *words)


def patch_files(root: Path, name: str, inside: str | None = None) -> list[str]:
    """The files that the patch of the change `name` adds, changes or removes, as paths
    below the project, sorted.

    Raises:
        ConfigurationError: If the project holds no patch of that name, or git cannot
            read it.
    """
    rel = patch_of(root, name)
    if not rel:
        raise ConfigurationError(f"{PATCHES}/{name}.patch is not a file")
    where = _git.prefix(root) if inside is None else inside
    done = _apply(root, inside, "--numstat", "-z", rel)
    if done.returncode != 0:
        raise ConfigurationError(f"git cannot read {rel}: {done.stderr.strip()}")
    found = set()
    for row in done.stdout.split("\0"):
        listed = row.split("\t", 2)[-1] if row.count("\t") >= 2 else ""
        if listed:
            found.add(
                listed[len(where) :] if listed.startswith(where) else f"../{listed}"
            )
    return sorted(found)


def patch_problem(root: Path, study: str, name: str, inside: str | None = None) -> str:
    """Why the press does not make the change `name` from its patch, as one sentence;
    ``""`` if it does.

    The patch must be a clean, tracked file identical to the one at the tagged freeze
    of the current protocol. It must name at least one file, and only
    files below the project that lie outside the study directory and outside
    ``templates/``. It must move and copy no file, and it must apply to the files as they
    are. A project without the patch has no problem and no press: the caller asks
    `patch_of` first.
    """
    rel = patch_of(root, name)
    if not rel:
        return f"The project holds no file {PATCHES}/{name}.patch."
    if (root / rel).is_symlink():
        return f"{rel} is a symbolic link, so its contents cannot be verified at the freeze."
    tracked = commit.run_git(
        root, "--literal-pathspecs", "ls-files", "--error-unmatch", "--", rel
    )
    if tracked.returncode != 0:
        return f"{rel} is not committed: a patch of a change is a file of the frozen state."
    if any(True for _ in _git.status_entries(root, [rel])):
        return f"{rel} differs from its committed state."
    try:
        protocol = load_ui(root).protocol
        tags, frozen = freeze.record_tags(root, protocol)
        if not tags:
            return f"No freeze tag was found for protocol {protocol}."
        diff = commit.run_git(
            root, "--literal-pathspecs", "diff", "--quiet", frozen, "HEAD", "--", rel
        )
        if diff.returncode != 0:
            return (
                f"{rel} could not be matched to the patch at the freeze of {protocol}."
            )
        text = (root / rel).read_text(encoding="utf-8")
        files = patch_files(root, name, inside)
    except (OSError, ValueError, ConfigurationError) as exc:
        return f"{rel} cannot be read as a patch: {exc}"
    if not files:
        return f"{rel} names no file."
    if any(
        line.startswith(("rename from ", "copy from ")) for line in text.splitlines()
    ):
        return f"{rel} moves or copies a file, which the press does not do."
    for file in files:
        if not below_project(file):
            return f"{rel} names {file}, which is no path below the project."
        if file == study or file.startswith((f"{study}/", "templates/")):
            return (
                f"{rel} names {file}: a change touches neither the study directory "
                "nor the templates."
            )
    checked = _apply(root, inside, "--check", rel)
    if checked.returncode != 0:
        said = checked.stderr.strip().splitlines()
        return f"{rel} does not apply to the files as they are: {' '.join(said[:2])}"
    return ""


def _outside(root: Path, study: str, inside: str | None) -> list[str]:
    """The files below the project and outside the study directory that git lists as new,
    changed or removed: a change that is not committed yet."""
    where = _git.prefix(root) if inside is None else inside
    found = []
    for _state, listed in _git.status_entries(root, ["."]):
        if not listed.startswith(where):
            continue
        rel = listed[len(where) :]
        if rel != study and not rel.startswith(f"{study}/"):
            found.append(rel)
    return sorted(found)


def _last(root: Path, *paths: str) -> str:
    """The newest commit of the head that touches one of `paths`; ``""`` if none does."""
    return commit.git_text(root, "rev-list", "-1", "HEAD", "--", *paths) or ""


def _since(root: Path, base: str) -> int:
    """How many commits the head holds after `base`; ``0`` if git cannot say."""
    counted = commit.git_text(root, "rev-list", "--count", f"{base}..HEAD") or ""
    return int(counted) if counted.isdigit() else 0


def _unpushed(root: Path) -> int:
    """How many commits the upstream lacks; ``0`` without an upstream."""
    try:
        return commit.plan_push(root).count
    except ConfigurationError:
        return 0


def named_units(path: Path) -> list[str]:
    """The units that a ``stale.json`` names as stale, in its order.

    Raises:
        ConfigurationError: If the file is not the output of ``babregen stale``.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigurationError(f"{path.name} cannot be read: {exc}") from exc
    stale = data.get("stale") if isinstance(data, dict) else None
    if not isinstance(stale, list) or not all(
        isinstance(e, dict) and isinstance(e.get("unit"), str) for e in stale
    ):
        raise ConfigurationError(
            f"{path.name} is not the output of babregen stale --format json"
        )
    return [e["unit"] for e in stale]


def _stem(spec: RegenSpec, unit: str) -> str:
    """The name of the run directory of `unit` in the folder of a change."""
    try:
        return unit_stem(spec, resolve_unit(spec, unit).name)
    except (KeyError, ValueError, SpecError):
        return unit.rsplit(".", 1)[-1]


def _deviation_names(root: Path, study: str, place: str) -> str:
    """The id of a deviation of the study whose text names `place`; ``""`` if none does."""
    try:
        blocks = studyfacts.read_deviations(root / study / studyfacts.DEVIATIONS)
    except (ConfigurationError, OSError, ValueError):
        return ""
    for block in blocks:
        if place in str(block.get("text", "")):
            return str(block.get("id", ""))
    return ""


def _series(names: tuple[str, ...] | list[str]) -> str:
    return ", ".join(names) if names else "no unit"


def _stop(title: str, text: str) -> guide.Action:
    return guide.Action("change-stop", title, "terminal", text, lead="Stop")


def _edit(
    change: Change, count: str, dirty: list[str], problem: str = ""
) -> guide.Action:
    if dirty:
        shown = ", ".join(dirty[:8]) + (
            f" and {len(dirty) - 8} more" if len(dirty) > 8 else ""
        )
        return guide.Action(
            "change-edit",
            f"commit the change {change.name} ({count})",
            "terminal",
            f"These files are new or changed and not committed: {shown}. Commit them in "
            "a terminal and load this page again: babregen stale is asked after the "
            "commit of the change, so that every regenerated unit names that commit as "
            "its base.",
        )
    return guide.Action(
        "change-edit",
        f"make the change {change.name} and commit it ({count})",
        "terminal",
        (
            f"The press does not make the change {change.name} from its patch. "
            f"{problem} "
            if problem
            else ""
        )
        + f"The change {change.name} is yours: make it in the records of the project as "
        "the protocol record says, commit it in a terminal in one commit, and load this "
        "page again. The plan expects that babregen stale then names "
        f"{_series(change.stale)}.",
    )


def _apply_action(root: Path, change: Change, count: str, rel: str, inside) -> guide.Action:  # type: ignore[no-untyped-def]
    files = patch_files(root, change.name, inside)
    return guide.Action(
        "change-apply",
        f"make the change {change.name} from its patch ({count})",
        "browser",
        f"The project holds the change as {rel}. The press applies the patch, commits "
        f"{html.counted(len(files), 'file')} ({', '.join(files)}) and asks babregen "
        f"stale. The plan expects that it then names {_series(change.stale)}.",
    )


def _report_state(
    root: Path, study: str, inside: str | None, pending: int, common: dict[str, Any]
) -> ChangeState:
    """The state once every change is made: the report is written again, committed and
    pushed."""
    files = tuple(report_changes(root, study, inside))
    if files:
        return ChangeState(
            "report-commit",
            guide.Action(
                "change-report-commit",
                "commit the report that was written again",
                "browser",
                "The report holds what babregen stale named after each change. The "
                "press commits the report files that changed.",
            ),
            files=files,
            **common,
        )
    report = _last(root, f"{study}/REPORT.md")
    changed = _last(root, f"{study}/{CHANGES}")
    after = commit.run_git(root, "merge-base", "--is-ancestor", changed, report)
    written = bool(report and changed and report != changed and after.returncode == 0)
    if not written:
        return ChangeState(
            "report",
            guide.Action(
                "change-report",
                "write the report again",
                "browser",
                "Every change of the plan is made. The report of the study is written "
                "once more, so that it states what babregen stale named and which "
                "regenerated candidates were accepted.",
                "write the report",
                "/step/report",
            ),
            **common,
        )
    if pending:
        return ChangeState(
            "report-push",
            guide.Action(
                "change-report-push",
                "push the report",
                "browser",
                "The report with the changes is committed and not pushed.",
            ),
            **common,
        )
    return ChangeState(
        "",
        guide.Action(
            "change-done",
            "every change of the plan is made",
            "nobody",
            "The report states what babregen stale named after each change.",
            lead="Done",
        ),
        **common,
    )


def change_state(
    root: Path, spec: RegenSpec, ui: UiConfig, inside: str | None = None
) -> ChangeState | None:
    """Where the changes after the runs of the study are; ``None`` if the plan names no
    change or the project names no study.

    The changes are taken in the order of the plan. A change without ``stale.json`` is
    the person's until a commit follows the last commit of the report or of a change, and
    until no file outside the study directory waits for a commit. A change with
    ``stale.json`` is open until every unit that the file names has a run directory with a
    record, and until the files of its folder are committed. A regeneration that was
    aborted stops the part until a deviation names its directory. After the last change
    the report is written again, committed and pushed.

    Raises:
        ConfigurationError: If git fails.
    """
    plan, study = ui.plan, ui.study_dir
    if plan is None or not plan.changes or not study:
        return None
    base = root / study / CHANGES
    total = len(plan.changes)
    begun = any((base / c.name / STALE_FILE).is_file() for c in plan.changes)
    pending = _unpushed(root)
    for position, change in enumerate(plan.changes, 1):
        folder = base / change.name
        place = f"{study}/{CHANGES}/{change.name}"
        count = f"{position} of {total}"
        common: dict[str, Any] = {
            "name": change.name, "position": position, "total": total,
            "expected": change.stale, "begun": begun,
        }  # fmt: skip
        if not (folder / STALE_FILE).is_file():
            dirty = _outside(root, study, inside)
            moved = _since(
                root, _last(root, f"{study}/REPORT.md", f"{study}/{CHANGES}")
            )
            if not dirty and not moved and pending:
                return ChangeState(
                    "push",
                    guide.Action(
                        "change-push",
                        "push the commit of the last change",
                        "browser",
                        "The folder of the last change is committed and not pushed.",
                    ),
                    **common,
                )
            if dirty or not moved:
                rel = "" if dirty else patch_of(root, change.name)
                problem = patch_problem(root, study, change.name, inside) if rel else ""
                if rel and not problem:
                    return ChangeState(
                        "apply",
                        _apply_action(root, change, count, rel, inside),
                        files=tuple(patch_files(root, change.name, inside)),
                        **common,
                    )
                return ChangeState(
                    "edit", _edit(change, count, dirty, problem), **common
                )
            return ChangeState(
                "stale",
                guide.Action(
                    "change-stale",
                    f"ask babregen stale after the change {change.name} ({count})",
                    "browser",
                    f"A commit follows the last commit of the study. The press stores "
                    f"what babregen stale names in {place}/{STALE_FILE} and regenerates "
                    f"every unit that it names. The plan expects {_series(change.stale)}.",
                ),
                **common,
            )
        try:
            named = named_units(folder / STALE_FILE)
        except ConfigurationError as exc:
            return ChangeState(
                "stop",
                _stop(
                    f"the file {STALE_FILE} of the change {change.name} cannot be used",
                    f"{place}/{exc}. Remove the file in a terminal and say in the "
                    "deviations what happened. The press then asks babregen stale again.",
                ),
                **common,
            )
        for unit in named:
            stem = _stem(spec, unit)
            run = folder / stem
            record = run / "run.toml"
            if not record.is_file():
                if run.is_dir() and any(run.iterdir()):
                    return ChangeState(
                        "stop",
                        _stop(
                            f"the run directory {stem} of the change {change.name} "
                            "holds no record",
                            f"{place}/{stem} holds files but no run.toml: a command "
                            "that was killed left it. It is no result. Remove it in a "
                            "terminal, then load this page again.",
                        ),
                        **common,
                    )
                return ChangeState(
                    "runs",
                    guide.Action(
                        "change-runs",
                        f"regenerate {unit} after the change {change.name} ({count})",
                        "browser",
                        f"babregen stale named {_series(named)}. Every unit that it "
                        f"names is regenerated once with seed {seed_of(plan)}, into "
                        f"{place}/.",
                    ),
                    unit=unit,
                    **common,
                )
            try:
                data = read_toml(record)
            except (OSError, ValueError):
                data = {}
            if data.get("status") != "completed" and not _deviation_names(
                root, study, f"{CHANGES}/{change.name}/{stem}"
            ):
                why = str(data.get("abort_class", "") or "no class is recorded")
                return ChangeState(
                    "stop",
                    _stop(
                        f"the regeneration of {unit} after the change {change.name} "
                        "was aborted",
                        f"{place}/{stem} was aborted ({why}). The protocol regenerates "
                        "a stale unit once, so no second run starts. Write down what "
                        'happened as a deviation on the page "Coach". Once a deviation '
                        f"names {CHANGES}/{change.name}/{stem}, the part goes on.",
                    ),
                    **common,
                )
        files = tuple(_folder_changes(root, study, change.name, inside))
        if files:
            below = f"{CHANGES}/{change.name}/"
            free, bound = guide.home_leaks(root, study)
            bound = tuple(n for n in bound if n.startswith(below))
            free = tuple(n for n in free if n.startswith(below))
            if bound:
                return ChangeState(
                    "stop",
                    _stop(
                        "a file of the change that a hash binds holds the home directory",
                        f"These files below {study} hold the path of your home "
                        f"directory and are bound by a hash: {', '.join(bound)}. The "
                        "commit of the change would publish the path. Decide in a "
                        "terminal: enter a deviation and commit the files as they are, "
                        "or repeat the change in a directory outside your home directory.",
                    ),
                    **common,
                )
            if free:
                return ChangeState(
                    "home",
                    guide.Action(
                        "change-home",
                        f"replace the home directory in {html.counted(len(free), 'file')} "
                        f"of the change {change.name}",
                        "browser",
                        "Logs of the regenerated units hold the path of your home "
                        "directory, and no hash binds them.",
                    ),
                    files=free,
                    **common,
                )
            return ChangeState(
                "commit",
                guide.Action(
                    "change-commit",
                    f"commit the folder of the change {change.name}, "
                    f"{html.counted(len(files), 'file')}",
                    "browser",
                    f"The folder {place}/ holds what babregen stale named and the "
                    "regenerated units.",
                ),
                files=files,
                **common,
            )
    return _report_state(
        root, study, inside, pending,
        {"total": total, "position": total, "begun": begun},
    )  # fmt: skip


def _rollback_patch(
    root: Path, inside: str | None, rel: str, files: list[str], before: str
) -> str:
    """Undo an uncommitted patch only while HEAD is still the original commit."""
    try:
        if commit.git_text(root, "rev-parse", "--verify", "HEAD") != before:
            return "HEAD changed or could not be verified. No rollback was attempted."
        reverse = _apply(root, inside, "-R", rel)
        if reverse.returncode:
            return f"Patch rollback failed: {reverse.stderr.strip()}"
        reset = commit.run_git(root, "--literal-pathspecs", "reset", "-q", "--", *files)
        if reset.returncode:
            return f"Index rollback failed: {reset.stderr.strip()}"
        if _git.status_entries(root, files):
            return "Patch rollback failed: the affected files still have changes."
    except ConfigurationError as exc:
        return f"Patch rollback failed: {exc}"
    return "The patch was reversed and its files were unstaged."


def apply_work(
    root: Path, study: str, change: Change, inside: str | None = None
) -> tuple[dict[str, str], Callable[[], Outcome]]:
    """The inputs and the work of the job that makes `change` from its patch: the patch is
    applied, and the files that it names are committed and nothing else.

    The work asks `patch_problem` again and refuses with its sentence. It refuses while a
    file outside the study directory waits for a commit. If git refuses the commit, try
    to reverse the patch. A commit that fails verification stays as git left it.
    """
    rel = f"{PATCHES}/{change.name}.patch"

    def work() -> Outcome:
        if problem := patch_problem(root, study, change.name, inside):
            return Outcome("failed", "the patch is not applied", message=problem)
        if dirty := _outside(root, study, inside):
            return Outcome(
                "failed",
                "the patch is not applied",
                message=f"These files wait for a commit: {', '.join(dirty[:8])}.",
            )
        files = patch_files(root, change.name, inside)
        before = commit.git_text(root, "rev-parse", "--verify", "HEAD")
        if not before:
            return Outcome(
                "failed", "the patch is not applied", message="Cannot verify HEAD."
            )
        done = _apply(root, inside, rel)
        if done.returncode != 0:
            return Outcome(
                "failed", f"git apply failed for {rel}", message=done.stderr.strip()
            )
        try:
            plan = commit.plan_files(root, files, apply_message(change.name))
            made = commit.run_plan(root, plan, plan.digest)
        except (ConfigurationError, OSError) as exc:
            made = Outcome(
                "failed", "the commit of the change failed", message=str(exc)
            )
        if made.exit_class != "ok":
            rollback = _rollback_patch(root, inside, rel, files, before)
            return Outcome("failed", made.summary, message=f"{made.message} {rollback}")
        return Outcome(
            "ok",
            f"change {change.name}: {html.counted(len(files), 'file')} committed",
            message=f"The patch {rel} is applied and committed: {', '.join(files)}.",
            files=tuple(files),
        )

    return {"change": change.name, "patch": rel}, work


def stale_work(
    root: Path, study: str, change: Change
) -> tuple[dict[str, str], Callable[[], Outcome]]:
    """The inputs and the work of the job that asks ``babregen stale`` after `change` and
    stores its output, byte for byte, as ``<study>/change/<name>/stale.json``.

    The work refuses a file that exists. It judges nothing: a list that differs from what
    the plan expects is a result of the study, which the report states.
    """
    place = f"{study}/{CHANGES}/{change.name}/{STALE_FILE}"
    argv = stale_command(root)

    def work() -> Outcome:
        target = root / place
        if target.exists():
            return Outcome(
                "failed", f"{place} exists", message="A file that is there is kept."
            )
        try:
            done = subprocess.run(
                argv, cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
                timeout=STALE_TIMEOUT, check=False,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            return Outcome(
                "failed", f"babregen stale stopped after {STALE_TIMEOUT} seconds"
            )
        if done.returncode != 0:
            said = done.stderr.decode("utf-8", errors="replace").strip()[-2000:]
            return Outcome(
                "failed", "babregen stale failed", message=said or "It printed nothing."
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as handle:
            handle.write(done.stdout)
        try:
            named = named_units(target)
        except ConfigurationError as exc:
            return Outcome("failed", str(exc))
        agrees = sorted(named) == sorted(change.stale)
        return Outcome(
            "ok",
            f"stale: {_series(named)}",
            message=(
                f"babregen stale named {_series(named)}, as the plan expects."
                if agrees
                else f"babregen stale named {_series(named)}, and the plan expects "
                f"{_series(change.stale)}. The study goes on with what the tool named. "
                "babregen report lists the difference as a deviation."
            ),
            files=(place,),
        )

    return {"change": change.name, "out": place}, work


def plan_regeneration(c: steps.Context, change: str, unit: str) -> steps.Plan:
    """What the regeneration of `unit` after the change named `change` runs: ``babregen
    run`` with the generator, the protocol record and the attempts of the plan, the first
    seed of the plan, and the run directory ``<study>/change/<change>/<unit>``.

    Raises:
        ValueError: If the plan names no generator, or the run directory exists.
    """
    if gap := generator_gap(c.plan):
        raise ValueError(gap)
    plan, made = c.plan, c.generator
    assert plan is not None and made is not None  # `generator_gap` found them
    stem = _stem(c.records, unit)
    out = f"{c.study}/{CHANGES}/{change}/{stem}"
    if (c.root / out).exists() and any((c.root / out).iterdir()):
        raise ValueError(f"{out} exists: a stale unit is regenerated once")
    words = parts.fill(
        parts.step("Change", "runs").commands[0],
        unit=unit, generator=made.options(), protocol=c.protocol,
        endpoint=c.machine.local.endpoint or DEFAULT_ENDPOINT,
        attempts=plan.attempts or "", seed=seed_of(plan), study=c.study,
        change=change, stem=stem,
    )  # fmt: skip
    before = results.run_dirs(c.root)
    return steps.Plan(
        tuple(_babregen(c.root, words)),
        out,
        lambda: results.collect_local(c.root, before, out),
    )
