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

from babregen_slm import __version__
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
from babregen_slm.ui import agents, commit, config, freeze, guide
from babregen_slm.ui.jobs import Job
from babregen_slm.ui.project import Loaded, plain, project_modules
from babregen_slm.ui.web import App, uncommitted

__all__ = ["BY_THE_FREEZE", "Finding", "findings", "read_machine", "read_ui"]

BY_THE_FREEZE = "by the freeze"
"""The state of a value that is not there yet and that the block of the freeze below writes:
neither missing nor wrong."""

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
        state (str): ``ok``, ``missing``, ``differs`` or `BY_THE_FREEZE`.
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


def _interface() -> Finding:
    """The version of babregen-slm, the package of this interface."""
    return Finding("babregen-slm", __version__, "the installed package", "ok")


def _written_by_setup(
    app: App, ui: studyplan.UiConfig, changed: list[tuple[str, str]]
) -> int:
    """How many files are not committed, if every one of them is a file of the setup of the
    study (the hash of the model file, the log of the tests) that is new: the files that
    the interface writes before the commit of the reproduction. ``0`` if there is any other
    change. `changed` is `uncommitted`."""
    study = ui.study_dir if ui.study else f"regen/runs/{freeze.STUDY}"
    own = {f"{app.project.prefix}{study}/setup/{n}" for n in studyplan.SETUP_FILES}
    if changed and all(state == "??" and path in own for state, path in changed):
        return len(changed)
    return 0


def _project(
    app: App,
    repo: commit.Repository,
    ui: studyplan.UiConfig,
    freezing: freeze.Offer | None = None,
) -> Finding:
    root, source = app.project.root, "git"
    if not repo.branch:
        if freezing is not None and freezing.state == "detached":
            # a clone at a tag, as `start --example` leaves it: the freeze below makes the
            # branch, so nothing is wrong yet
            return Finding(
                "project",
                f"{root}\ndetached head",
                source,
                BY_THE_FREEZE,
                f"The head is detached, as in a clone at a tag. The freeze below creates "
                f"the branch {freeze.BRANCH}.",
            )
        return Finding("project", str(root), source, "missing", repo.problem)
    changed = uncommitted(app)
    upstream = f"upstream {repo.upstream}" if repo.upstream else "no upstream"
    head = f"{root}\nbranch {repo.branch}"
    if changed is None:
        value = f"{head}, {upstream}"
        return Finding(
            "project", value, source, "missing", "git cannot say what is not committed."
        )
    if not changed:
        value = f"{head}, the working tree is clean, {upstream}"
        return Finding("project", value, source, "ok")
    if setup := _written_by_setup(app, ui, changed):
        files = _some(setup, "file of the setup is", "files of the setup are")
        goes = "it goes" if setup == 1 else "they go"
        value = (
            f"{head}, {files} not committed yet ({goes} into the commit of the "
            f"reproduction), {upstream}"
        )
        return Finding("project", value, source, "ok")
    count = _some(len(changed), "file is", "files are")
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


def _protocol(
    root: Path,
    ui: studyplan.UiConfig,
    problem: str,
    freezing: freeze.Offer | None = None,
) -> Finding:
    if problem:
        return Finding(
            "protocol record", "unknown", "regen/ui.toml", "missing", problem
        )
    if freezing is not None and freezing.pending and freezing.template is not None:
        # the record that the freeze writes, whatever older record regen/ui.toml names
        return Finding(
            "protocol record",
            freezing.template.id,
            "templates/study/protocol.toml",
            BY_THE_FREEZE,
            "The freeze below writes it with babregen add decision.",
        )
    rel = f"regen/decisions/{ui.protocol}.toml"
    source = f"regen/ui.toml, {rel}"
    if (root / rel).is_file():
        return Finding("protocol record", ui.protocol, source, "ok")
    link = (
        ("Freeze the study", guide.FREEZE_HREF)
        if guide.freeze_action(root) is not None
        else ("Write the record", "/step/add-decision")
    )
    return Finding(
        "protocol record",
        ui.protocol,
        source,
        "missing",
        f"{rel} does not exist.",
        link=link,
    )


def _study(
    root: Path,
    ui: studyplan.UiConfig,
    problem: str,
    freezing: freeze.Offer | None = None,
) -> Finding:
    source = "regen/ui.toml"
    if problem:
        return Finding("study directory", "unknown", source, "missing", problem)
    if (
        freezing is not None
        and freezing.pending
        and freezing.template is not None
        and not (ui.study and (root / ui.study_dir).is_dir())
    ):
        return Finding(
            "study directory",
            f"regen/runs/{freeze.STUDY}/",
            "templates/study/plan.toml",
            BY_THE_FREEZE,
            "The freeze below names it in regen/ui.toml.",
        )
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


def _plan(
    ui: studyplan.UiConfig, problem: str, freezing: freeze.Offer | None = None
) -> Finding:
    source = "regen/ui.toml"
    if problem:
        return Finding("plan", "unknown", source, "missing", problem)
    plan = ui.plan
    if (
        plan is None
        and freezing is not None
        and freezing.pending
        and freezing.template is not None
    ):
        return Finding(
            "plan",
            "the plan of templates/study/plan.toml",
            "templates/study/plan.toml",
            BY_THE_FREEZE,
            "The freeze below writes it into regen/ui.toml.",
        )
    if plan is None:
        return Finding("plan", "none", source, "missing", guide.NO_PLAN)
    value = (
        f"The plan has {_some(len(plan.controls), 'control', 'controls')}, "
        f"{_some(len(plan.units), 'unit', 'units')} and "
        f"{_some(len(plan.seeds), 'seed', 'seeds')}. It asks for "
        f"{_some(plan.planned, 'completed run', 'completed runs')}."
    )
    detail = "\n".join(studyplan.plan_words(plan))
    title = "The plan in words"
    if gap := generator_gap(plan):
        return Finding(
            "plan", value, source, "missing", gap, detail=detail, detail_title=title
        )
    return Finding("plan", value, source, "ok", detail=detail, detail_title=title)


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
    freezing: freeze.Offer | None = None,
) -> Finding:
    source = "~/.lmstudio/models, regen/ui.toml, the setup of the study"
    # the study directory of the file: the one that the plan names, or the one that the
    # freeze writes, as the block of the freeze reads it
    study = ui.study_dir if ui.study else f"regen/runs/{freeze.STUDY}"
    made = ui.plan.generator if ui.plan is not None else None
    named = ", ".join(f"{p.parent.name}/{p.name}" for p in files)
    lines = [f"files: {named or 'none'}"]
    lines.append(
        f"the plan names {made.model_sha256 if made and made.model_sha256 else 'no hash'}"
    )
    wrote = setup_hash(root, study)
    if wrote:
        lines.append(f"the setup wrote {wrote}")
    elif computing is not None:
        lines.append("the hash is being computed")
    else:
        lines.append("hash of the file: not computed yet")
    value = "\n".join(lines)
    if setup_hash_gap(root, study, ui.plan):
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
    reads = "It reads the whole file, which takes a while, so this page does not."
    if freezing is not None and freezing.pending:
        link = ("Go to the freeze", guide.FREEZE_HREF)
        why = f"The block of the freeze below computes it. {reads}"
    else:
        link = ("Open the setup of the study", guide.SETUP_HREF) if ui.study else None
        why = f"The setup step of the study computes the hash. {reads}"
    return Finding("model file and hash", value, source, "missing", why, link=link)


def _freeze(
    root: Path,
    ui: studyplan.UiConfig,
    problem: str,
    freezing: freeze.Offer | None = None,
) -> Finding:
    name, source = "freeze tag", "git tag, the commit that added the record"
    if problem:
        return Finding(name, "unknown", "regen/ui.toml", "missing", problem)
    rel = f"regen/decisions/{ui.protocol}.toml"
    tags, at = freeze.record_tags(root, ui.protocol)
    if not tags and freezing is not None and freezing.pending and freezing.template:
        # the record that the freeze writes, as long as the freeze is to be done
        rel = f"regen/decisions/{freezing.template.id}.toml"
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


def _agents(root: Path) -> Finding | None:
    """The row "agents": the commands of ``regen/agents.toml`` and whether they are approved
    on this machine. ``None`` if the project has no such file or it holds no command. The page never asks, writes or
    shows the words of a command: an approval is given on the terminal that starts the
    interface."""
    name, source = "agents", "regen/agents.toml, the approvals of this machine"
    if not agents.agents_path(root).is_file():
        return None
    try:
        loaded = agents.load_agents(root)
        waiting = agents.unapproved(root)
    except ConfigurationError as exc:
        return Finding(name, "unknown", source, "missing", plain(exc, root))
    if not loaded:
        return None  # a file without a command has nothing to approve
    roles = ", ".join(a.role for a in loaded)
    value = f"{_some(len(loaded), 'command', 'commands')} of regen/agents.toml\n{roles}"
    if waiting:
        return Finding(name, value, source, "missing", agents.RESTART_SENTENCE)
    lost = [a.role for a in loaded if agents.resolve_program(root, a.argv[0]) is None]
    if lost:
        why = f"The program of {', '.join(lost)} does not resolve, so it cannot be approved."
        return Finding(name, value, source, "missing", why)
    return Finding(name, value, source, "ok", "approved")


def findings(
    app: App,
    loaded: Loaded,
    files: tuple[Path, ...] = (),
    computing: Job | None = None,
    freezing: freeze.Offer | None = None,
) -> tuple[Finding, ...]:
    """The rows of the table "What the interface found", in the order of a study.

    Args:
        app: The project and its jobs.
        loaded: The records of the project, or the reason that they did not load.
        files: The model files of this machine (`babregen_slm.lmstudio.model_files`).
        computing: The job that computes the hash of a model file, if one runs.
        freezing: What the block of the freeze offers (`babregen_slm.ui.freeze.look`). While
            the freeze is still to be done, the rows of the protocol record, the study
            directory and the plan say that the freeze writes them, and the hash of the
            model file is read where the freeze reads it.

    Returns:
        tuple[Finding, ...]: One row for each value, the row "agents" only if the project
            has a ``regen/agents.toml``; the model server is asked once.
    """
    root = app.project.root
    ui, ui_problem = read_ui(root)
    machine, machine_problem = read_machine(app)
    repo = commit.repository(root)
    rows = (
        _babregen(root),
        _interface(),
        _project(app, repo, ui, freezing),
        _person(repo),
        _package(root, loaded),
        _protocol(root, ui, ui_problem, freezing),
        _study(root, ui, ui_problem, freezing),
        _plan(ui, ui_problem, freezing),
        _server(ui, machine, machine_problem),
        _model_file(root, ui, files, computing, freezing),
        _freeze(root, ui, ui_problem, freezing),
        _agents(root),
    )
    return tuple(row for row in rows if row is not None)
