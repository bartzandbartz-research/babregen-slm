# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What the interface found: the values of the setup page, each with its source and its state.

A `Finding` is one row of the table "What the interface found": the name of a value in plain
words, the value, where it comes from and whether it is ``ok``, ``missing`` or ``differs``
(with one sentence when it is not ok). `findings` builds the rows from functions that exist
already: the version check of `babregen_slm.preflight`, the git facts of
`babregen_slm.ui.commit`, the modules of `babregen_slm.ui.project`, the plan of
`babregen.studyplan`, the question to the model server (`babregen_slm.preflight.ready`) and
the model files of `babregen_slm.lmstudio`. Nothing here writes, loads a model or computes a
hash: the hash of a model file is shown only where the setup of the study has written it. A
value that cannot be read is a row with the state ``missing`` and the reason, never an
exception.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from babregen import studyplan
from babregen._tools import ConfigurationError

from babregen_slm.lmstudio import LmStudioClient, LmStudioError, NoLoadedList
from babregen_slm.preflight import (
    MINIMUM_BABREGEN,
    UnsupportedBabregen,
    generator_gap,
    pinned_babregen,
    ready,
    require_babregen,
    require_pinned_babregen,
    setup_hash,
    setup_hash_gap,
)
from babregen_slm.ui import commit, config, freeze, guide
from babregen_slm.ui.jobs import Job
from babregen_slm.ui.project import Loaded, plain, project_modules
from babregen_slm.ui.web import App, not_committed

__all__ = ["STATES", "Finding", "findings", "read_machine", "read_ui"]

STATES = ("ok", "missing", "differs")
"""The states of a value."""

ASK_TIMEOUT = 3.0
"""Seconds that the question to the model server may take."""


@dataclass(frozen=True)
class Finding:
    """One row of the table "What the interface found".

    Attributes:
        name (str): The value in plain words.
        value (str): The value; lines are shown one below the other.
        source (str): Where it comes from: a file below the project, a command, or "the
            model server".
        state (str): One of `STATES`.
        why (str): One plain sentence if the state is not ``ok``.
        detail (str): More lines for a closed ``details``; ``""`` if none.
        detail_title (str): The summary of that ``details``.
        link (tuple[str, str] | None): The text and the address of a link that helps.
    """

    name: str
    value: str
    source: str
    state: str
    why: str = ""
    detail: str = ""
    detail_title: str = ""
    link: tuple[str, str] | None = None


def read_ui(root: Path) -> tuple[studyplan.UiConfig, str]:
    """``regen/ui.toml`` of the project, and why it could not be read: the defaults and
    the reason if the file is damaged."""
    try:
        return studyplan.load_ui(root), ""
    except ConfigurationError as exc:
        return studyplan.UiConfig(), plain(exc, root)


def read_machine(app: App) -> tuple[config.MachineConfig, str]:
    """``machine.toml`` of this clone, and why it could not be read: the defaults and the
    reason if the file is damaged."""
    project = app.project
    try:
        return config.load_machine(project.state_dir), ""
    except ConfigurationError as exc:
        return config.MachineConfig(), plain(exc, project.root, project.state_dir)


def _some(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _babregen(root: Path) -> Finding:
    source = "the installed package, uv.lock"
    try:
        version = require_babregen()
    except UnsupportedBabregen as exc:
        return Finding("babregen", "not usable", source, "missing", str(exc))
    floor = ".".join(map(str, MINIMUM_BABREGEN))
    pinned = pinned_babregen(root)
    value = f"{version}, the first supported version is {floor}"
    if pinned is not None:
        value += f"\nuv.lock pins {pinned}"
    try:
        require_pinned_babregen(root)
    except UnsupportedBabregen as exc:
        return Finding("babregen", value, source, "differs", str(exc))
    return Finding("babregen", value, source, "ok")


def _project(app: App, repo: commit.Repository) -> Finding:
    root, source = app.project.root, "git"
    if not repo.branch:
        return Finding("project", str(root), source, "missing", repo.problem)
    changed = not_committed(app)
    upstream = f"upstream {repo.upstream}" if repo.upstream else "no upstream"
    head = f"{root}\nbranch {repo.branch}"
    if changed == "0":
        value = f"{head}, the working tree is clean, {upstream}"
        return Finding("project", value, source, "ok")
    if not changed.isdigit():
        value = f"{head}, {upstream}"
        return Finding(
            "project", value, source, "missing", "git cannot say what is not committed."
        )
    count = _some(int(changed), "file is", "files are")
    value = f"{head}, {count} not committed, {upstream}"
    why = "A study is made from a committed tree. Commit what the steps wrote."
    return Finding("project", value, source, "differs", why)


def _person(repo: commit.Repository) -> Finding:
    source = "git config user.name"
    name = repo.person
    if name:
        return Finding("person", name, source, "ok")
    return Finding(
        "person",
        "no name",
        source,
        "missing",
        "The name is the approver of the protocol record and the name of the rater. "
        "Set it with git config user.name in a terminal.",
    )


def _package(root: Path, loaded: Loaded) -> Finding:
    source = "regen/architecture.toml"
    if loaded.spec is None:
        return Finding(
            "package under study",
            "none",
            source,
            "missing",
            plain(loaded.problem, root),
        )
    package = loaded.spec.architecture.package
    modules = project_modules(loaded.spec)
    value = f"{package}, {_some(len(modules), 'module', 'modules')}"
    if not modules:
        why = (
            f"The package directory of {package} holds no module that can be recorded."
        )
        return Finding("package under study", value, source, "missing", why)
    return Finding(
        "package under study",
        value,
        source,
        "ok",
        detail=", ".join(modules),
        detail_title="The names of the modules",
    )


def _protocol(root: Path, ui: studyplan.UiConfig, problem: str) -> Finding:
    if problem:
        return Finding(
            "protocol record", "unknown", "regen/ui.toml", "missing", problem
        )
    rel = f"regen/decisions/{ui.protocol}.toml"
    source = f"regen/ui.toml, {rel}"
    if (root / rel).is_file():
        return Finding("protocol record", ui.protocol, source, "ok")
    link = (
        ("Freeze the study", guide.FREEZE_HREF)
        if guide.freeze_action(root) is not None
        else ("Write the record", "/step/new-decision")
    )
    return Finding(
        "protocol record",
        ui.protocol,
        source,
        "missing",
        f"{rel} does not exist.",
        link=link,
    )


def _study(root: Path, ui: studyplan.UiConfig, problem: str) -> Finding:
    source = "regen/ui.toml"
    if problem:
        return Finding("study directory", "unknown", source, "missing", problem)
    if not ui.study:
        return Finding(
            "study directory",
            "none named",
            source,
            "missing",
            "regen/ui.toml names no study directory. Choose one below.",
        )
    if (root / ui.study_dir).is_dir():
        return Finding("study directory", ui.study_dir, source, "ok")
    return Finding(
        "study directory",
        ui.study_dir,
        source,
        "missing",
        f"{ui.study_dir} does not exist yet. The first step of the study makes it.",
    )


def _plan(ui: studyplan.UiConfig, problem: str) -> Finding:
    source = "regen/ui.toml"
    if problem:
        return Finding("plan", "unknown", source, "missing", problem)
    plan = ui.plan
    if plan is None:
        return Finding("plan", "none", source, "missing", guide.NO_PLAN)
    value = (
        f"The plan has {_some(len(plan.controls), 'control', 'controls')}, "
        f"{_some(len(plan.units), 'unit', 'units')} and "
        f"{_some(len(plan.seeds), 'seed', 'seeds')}. It asks for "
        f"{_some(plan.planned, 'completed run', 'completed runs')}."
    )
    words = {
        "detail": "\n".join(studyplan.plan_words(plan)),
        "detail_title": "The plan in words",
    }
    if gap := generator_gap(plan):
        return Finding("plan", value, source, "missing", gap, **words)
    return Finding("plan", value, source, "ok", **words)


def _server(
    ui: studyplan.UiConfig, machine: config.MachineConfig, problem: str
) -> Finding:
    name = "model server"
    if problem:
        return Finding(name, "unknown", "machine.toml", "missing", problem)
    endpoint = machine.local.endpoint or config.DEFAULT_ENDPOINT
    named = "machine.toml" if machine.local.endpoint else "the default endpoint"
    source = f"the model server, address from {named}"
    again = ("Check again", "/")
    client = LmStudioClient(endpoint, timeout=ASK_TIMEOUT)
    try:
        try:
            loaded = client.loaded_models()
            seen = (
                ", ".join(f"{m}, context length {n}" for m, n in loaded)
                or "no model is loaded"
            )
        except NoLoadedList:
            seen = "offers " + (", ".join(client.list_models()) or "no model")
    except (LmStudioError, ValueError) as exc:
        why = f"The model server at {endpoint} did not answer: {exc}"
        return Finding(name, endpoint, source, "missing", why, link=again)
    value = f"{endpoint}\n{seen}"
    made = ui.plan.generator if ui.plan is not None else None
    if made is None or generator_gap(ui.plan):
        return Finding(name, value, source, "ok")  # nothing in the plan to compare
    against = ready(made.model, int(made.context_length or 0), endpoint, client)
    if against:
        return Finding(name, value, source, "differs", " ".join(against), link=again)
    return Finding(name, value, source, "ok")


def _model_file(
    root: Path,
    ui: studyplan.UiConfig,
    files: tuple[Path, ...],
    computing: Job | None,
) -> Finding:
    source = "~/.lmstudio/models, regen/ui.toml, the setup of the study"
    made = ui.plan.generator if ui.plan is not None else None
    named = ", ".join(f"{p.parent.name}/{p.name}" for p in files)
    lines = [f"files: {named or 'none'}"]
    lines.append(
        f"the plan names {made.model_sha256 if made and made.model_sha256 else 'no hash'}"
    )
    wrote = setup_hash(root, ui.study_dir) if ui.study else ""
    if wrote:
        lines.append(f"the setup wrote {wrote}")
    elif computing is not None:
        lines.append("the hash is being computed")
    else:
        lines.append("hash of the file: not computed yet")
    value = "\n".join(lines)
    if setup_hash_gap(root, ui.study_dir, ui.plan):
        why = (
            "The hash that the setup wrote is not the hash of the plan. The page "
            "Study says what to do."
        )
        return Finding("model file and hash", value, source, "differs", why)
    if not files:
        why = "LM Studio holds no model file under ~/.lmstudio/models."
        return Finding("model file and hash", value, source, "missing", why)
    if wrote:
        return Finding("model file and hash", value, source, "ok")
    if computing is not None:
        return Finding(
            "model file and hash",
            value,
            source,
            "missing",
            "The setup step is computing the hash now.",
            link=("Open the job", f"/jobs/{computing.id}"),
        )
    why = (
        "The setup step of the study computes the hash. It reads the whole file, "
        "which takes a while, so this page does not."
    )
    link = ("Open the setup of the study", guide.SETUP_HREF) if ui.study else None
    return Finding("model file and hash", value, source, "missing", why, link=link)


def _freeze(root: Path, ui: studyplan.UiConfig, problem: str) -> Finding:
    name, source = "freeze tag", "git tag, the commit that added the record"
    if problem:
        return Finding(name, "unknown", "regen/ui.toml", "missing", problem)
    rel = f"regen/decisions/{ui.protocol}.toml"
    tags, at = freeze.record_tags(root, ui.protocol)
    if tags:
        value = "\n".join([*tags, f"at the commit {at[:10]}, which added {rel}"])
        return Finding(name, value, source, "ok")
    link = (
        ("Freeze the study", guide.FREEZE_HREF)
        if guide.freeze_action(root) is not None
        else None
    )
    why = f"No tag points at the commit that added {rel}. " + (
        "The block of the freeze below makes the tag."
        if link
        else "Set the tag after the commit of the record, in a terminal: "
        "git tag -a NAME -m TITLE."
    )
    return Finding(name, "no tag found", source, "missing", why, link=link)


def findings(
    app: App,
    loaded: Loaded,
    files: tuple[Path, ...] = (),
    computing: Job | None = None,
) -> tuple[Finding, ...]:
    """The rows of the table "What the interface found", in the order of a study.

    Args:
        app: The project and its jobs.
        loaded: The records of the project, or the reason that they did not load.
        files: The model files of this machine (`babregen_slm.lmstudio.model_files`).
        computing: The job that computes the hash of a model file, if one runs.

    Returns:
        tuple[Finding, ...]: One row for each value; the model server is asked once.
    """
    root = app.project.root
    ui, ui_problem = read_ui(root)
    machine, machine_problem = read_machine(app)
    repo = commit.repository(root)
    return (
        _babregen(root),
        _project(app, repo),
        _person(repo),
        _package(root, loaded),
        _protocol(root, ui, ui_problem),
        _study(root, ui, ui_problem),
        _plan(ui, ui_problem),
        _server(ui, machine, machine_problem),
        _model_file(root, ui, files, computing),
        _freeze(root, ui, ui_problem),
    )
