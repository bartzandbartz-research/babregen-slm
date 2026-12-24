# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The freeze of a study: what one press writes, and the steps of that press.

Before the first run of a study its protocol is frozen: the files of the study are copied
from ``templates/study/``, the protocol record and the plan are written, the records are
checked, and one commit and one tag fix the state. The tutorial of babregen does this in a
terminal. Here the setup page offers it as presses, and nothing is written before a press.

`look` reads the project, git, the model server and the templates and says what the page may
offer, for the context length that the person chose: a `Freeze` with everything that the press would write (the record as babregen would
write it, the plan, the files, the commit and the tag) and its `digest`, which the press
carries back. `run` is the job of the press. Its steps are fixed and use only babregen and
git with argument lists: copy the files, write the record with `babregen.new_decision`, write
``regen/ui.toml`` with `babregen.studyplan.write_ui`, ``babregen check --strict``, one commit
and one annotated tag. A step whose result exists already and is identical is skipped, so a
press after a failure goes on where it stopped, and a press after a whole freeze changes
nothing. No push is made here: `publish` is the second press.

A study after a finished one goes the same way with another template: `next_template` gives
the names of the next study and its table ``[plan.follows]``, and `look` and `run` take it.
The person chooses its units and its seeds (`Choice`): `chosen_plan` makes the plan of the
template smaller, and the closing clause of the record states the choice. Its freeze
replaces the plan of the finished study in ``regen/ui.toml`` and leaves the files
of that study as they are.

The templates are read at fixed names only. No path comes from a request, and no file below
a review directory is read or named.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath

from babregen import load_spec, new_decision, studyplan
from babregen._tools import ConfigurationError
from babregen.checks import run_checks
from babregen.spec import SpecError

from babregen_slm.lmstudio import (
    DEFAULT_CONTEXT_LENGTH,
    LmStudioClient,
    LmStudioError,
    NoLoadedList,
    load_command,
)
from babregen_slm.preflight import NOT_OPENED, generator_gap, setup_hash
from babregen_slm.ui import commit
from babregen_slm.ui.jobs import Outcome

__all__ = [
    "BACK_LEAD",
    "BRANCH",
    "CHECK_TIMEOUT",
    "COPIES",
    "NEXT_HREF",
    "STUDY",
    "Choice",
    "Freeze",
    "Offer",
    "Template",
    "already",
    "chosen_plan",
    "create_branch",
    "look",
    "new_seeds",
    "next_template",
    "publish",
    "read_template",
    "record_tags",
    "run",
    "seed_words",
    "tag_commit",
    "templates_present",
    "unfinished_next",
    "write_model_hash",
]

STUDY = "study"
"""The study directory that the freeze names in ``regen/ui.toml``: the default of the
interface and the name of the tutorial."""

BRANCH = "study"
"""The branch that the press "Create the branch study" makes: ``git switch -c study``."""

TEMPLATES = ("templates", "study")
"""The folder of the templates below the project root."""

COPIES = (
    ("README.md", "regen/runs/{study}/README.md"),
    ("deviations.toml", "regen/runs/{study}/deviations.toml"),
    ("propose_gate.py", "regen/runs/{study}/propose_gate.py"),
    ("propose_coding.py", "regen/runs/{study}/propose_coding.py"),
    ("propose_improve.py", "regen/runs/{study}/propose_improve.py"),
    ("agents.toml", "regen/agents.toml"),
)
"""The files that the tutorial copies, from the folder of the templates to their places.
Only a file that exists in the folder is copied."""

BACK_LEAD = "The freeze block of the setup page goes on from here."
"""What the result of a press of the freeze block says beside its one link back."""

CHECK_TIMEOUT = 600
"""Seconds that ``babregen check --strict`` may take."""

NEXT_HREF = "/study/next"
"""The page that shows the freeze of the study after a finished one."""

NEXT_COPIES = ("README.md", "deviations.toml")
"""The files of `COPIES` that a next study gets. The scripts of the proposers stay those that
``regen/agents.toml`` names."""

STALE_CHECKS = ("PROV08", "PROV09")
"""The warnings that the freeze of a next study allows: a unit is stale. The study was
finished before the records changed, and the runs of the next study rebuild its units."""

_KEYS = {
    "format": int,
    "id": str,
    "tag": str,
    "title": str,
    "driver": str,
    "assumes": list,
    "evidence": list,
    "cite": bool,
    "decision": str,
}
_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_HIDDEN = "(a file below a review directory)"


@dataclass(frozen=True)
class Choice:
    """What the person chose for a study after a finished one.

    Attributes:
        units (tuple[str, ...]): The units of the plan; of the units of the template only
            these stay. Empty, or without a unit of the template, for all of them.
        seeds (tuple[int, ...]): The seeds of the plan; empty for those of the template.
    """

    units: tuple[str, ...] = ()
    seeds: tuple[int, ...] = ()


def new_seeds(seeds: tuple[int, ...]) -> tuple[int, ...]:
    """The next block of the same size after the largest of `seeds`: 11 to 20 after 1 to
    10. Empty if `seeds` is empty."""
    return tuple(range(max(seeds) + 1, max(seeds) + 1 + len(seeds))) if seeds else ()


def seed_words(seeds: tuple[int, ...]) -> str:
    """Seeds as a text names them: ``1 to 10`` for a block without a gap, else a list."""
    if len(seeds) > 2 and seeds == tuple(range(seeds[0], seeds[0] + len(seeds))):
        return f"{seeds[0]} to {seeds[-1]}"
    return ", ".join(str(seed) for seed in seeds)


def chosen_plan(plan: studyplan.StudyPlan, choice: Choice) -> studyplan.StudyPlan:
    """The plan of a template for the study after a finished one, with the units and the
    seeds of `choice`.

    A control stays if its unit is chosen. A repetition stays if its unit is chosen, and
    one whose seed is not among the seeds moves to the first seed. The changes after the
    runs are left out: they were made after the study before.
    """
    units = tuple(u for u in plan.units if u in choice.units) or plan.units
    seeds = choice.seeds or plan.seeds
    again = dict.fromkeys(
        (unit, seed if seed in seeds else seeds[0])
        for unit, seed in plan.repetitions
        if unit in units
    )
    return replace(
        plan,
        units=units,
        seeds=seeds,
        controls=tuple(c for c in plan.controls if c.unit in units),
        repetitions=tuple(again),
        changes=(),
    )


@dataclass(frozen=True)
class Template:
    """``templates/study/protocol.toml`` and ``plan.toml``, as read.

    Attributes:
        id (str): The id of the record, which is the name of its file.
        tag (str): The tag of the freeze.
        title (str): What was decided, in one line.
        driver (str): What forced the decision.
        assumes (tuple[str, ...]): The conditions, with the placeholders still in them.
        evidence (tuple[str, ...]): The references of the record.
        cite (bool): Whether the record is cited in ``regen/architecture.toml``.
        decision (str): The clauses, with the placeholders ``{model}`` and
            ``{model_sha256}`` still in them.
        plan (str): The text of ``plan.toml``.
        copies (tuple[tuple[str, str], ...]): Each file to copy, as its name in the folder
            and its place below the project root; only files that exist.
        study (str): The study directory below ``regen/runs/``.
        follows (studyplan.Follows | None): For a study after a finished one, what its plan
            says of that one; ``None`` for the first study.
        choice (Choice | None): For a study after a finished one, its units and seeds as
            the plan gets them; ``None`` for the first study.
        offered (tuple[str, ...]): For a study after a finished one, the units of the plan
            of the template, among which the person chooses.
    """

    id: str
    tag: str
    title: str
    driver: str
    assumes: tuple[str, ...]
    evidence: tuple[str, ...]
    cite: bool
    decision: str
    plan: str
    copies: tuple[tuple[str, str], ...]
    study: str = STUDY
    follows: studyplan.Follows | None = None
    choice: Choice | None = None
    offered: tuple[str, ...] = ()

    @property
    def back(self) -> str:
        """The page that shows the freeze of this study."""
        return NEXT_HREF if self.follows else "/#freeze"


@dataclass(frozen=True)
class Freeze:
    """Everything that the press writes, as the page shows it before the press.

    Attributes:
        template (Template): What the templates say.
        approver (str): ``git config user.name``: the person who presses.
        model (str): The model that the model server has loaded.
        sha256 (str): The hash of its file, from the setup of the study.
        hash_name (str): The name of the model file that the setup wrote beside the hash.
        branch (str): The branch of the commit.
        upstream (str | None): Its upstream.
        decided_on (date): The date of the record: today, or that of a record that exists.
        decision (str): The decision text with the placeholders filled in.
        assumes (tuple[str, ...]): The assumptions with the placeholders filled in.
        record_text (str): The record exactly as babregen writes it.
        config (studyplan.UiConfig): ``regen/ui.toml`` as it will be written.
        ui_text (str): Its text.
        generator_text (str): The table ``[plan.generator]`` of that text.
        files (tuple[str, ...]): The files of the one commit, sorted.
        copies (tuple[tuple[str, str, bytes], ...]): Each copy as the name in the templates,
            the target and the bytes.
        message (str): The message of the commit.
        digest (str): One hash over the record text, the plan text, the files with the hash
            of each copy, the branch, the tag and the approver. The press carries it back.
    """

    template: Template
    approver: str
    model: str
    sha256: str
    hash_name: str
    branch: str
    upstream: str | None
    decided_on: date
    decision: str
    assumes: tuple[str, ...]
    record_text: str
    config: studyplan.UiConfig
    ui_text: str
    generator_text: str
    files: tuple[str, ...]
    copies: tuple[tuple[str, str, bytes], ...]
    message: str
    digest: str

    @property
    def record(self) -> str:
        return f"regen/decisions/{self.template.id}.toml"


@dataclass(frozen=True)
class Offer:
    """What the setup page may offer for the freeze.

    Attributes:
        state (str): ``absent`` (no templates), ``broken`` (the templates cannot be used),
            ``frozen``, ``person`` (git has no name), ``detached``, ``git`` (git cannot be
            used), ``model`` (the model server does not give one model), ``hash`` (the hash
            is not computed), ``blocked`` (something stops the press) or ``ready``.
        why (str): The sentence that names the cause; ``""`` for ``absent`` and ``ready``.
        template (Template | None): The templates, if they could be read.
        freeze (Freeze | None): What the press writes; set for ``blocked`` and ``ready``.
        tags (tuple[str, ...]): For ``frozen``, the tags of the commit of the record.
        commit (str): For ``frozen``, that commit; for ``detached``, the head.
        model (str): The loaded model, if the server gave one.
        context (int): Its context length.
        wanted (int): The context length that the person chose for the plan; 0 in a state
            that comes before the model server is asked.
    """

    state: str
    why: str = ""
    template: Template | None = None
    freeze: Freeze | None = None
    tags: tuple[str, ...] = ()
    commit: str = ""
    model: str = ""
    context: int = 0
    wanted: int = 0

    @property
    def pending(self) -> bool:
        """Whether the freeze is still to be done in this project: it has templates, and no
        tag is on the commit of the record. Then the freeze writes the protocol record,
        the study directory and the plan, and the setup page names them as it will write
        them."""
        return self.state not in ("absent", "frozen")


# --- the templates -----------------------------------------------------------------


def _template_file(root: Path, name: str) -> Path:
    return root.joinpath(*TEMPLATES, name)


def templates_present(root: Path) -> bool:
    """Whether the project has ``templates/study/protocol.toml`` and ``plan.toml``."""
    return all(
        _template_file(root, n).is_file() for n in ("protocol.toml", "plan.toml")
    )


def _read(root: Path, name: str) -> bytes:
    path = _template_file(root, name)
    if path.is_symlink() or not path.is_file():
        raise ConfigurationError(f"templates/study/{name} is not a file")
    return path.read_bytes()


def read_template(root: Path) -> Template:
    """Read ``protocol.toml`` and ``plan.toml`` of the templates, strictly.

    Raises:
        ConfigurationError: If a file is missing or not UTF-8 TOML, ``protocol.toml`` has
            another key than the nine of the format 1 or a value of another type, or the
            tag is not a name that git takes.
    """
    name = "templates/study/protocol.toml"
    try:
        data = tomllib.loads(_read(root, "protocol.toml").decode("utf-8"))
        plan = _read(root, "plan.toml").decode("utf-8")
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigurationError(f"{name} or plan.toml cannot be read: {exc}") from exc
    unknown = sorted(set(data) - set(_KEYS))
    absent = sorted(set(_KEYS) - set(data))
    if unknown or absent:
        raise ConfigurationError(
            f"{name}: " + "; ".join(
                part for part in (
                    f"unknown keys {', '.join(unknown)}" if unknown else "",
                    f"missing keys {', '.join(absent)}" if absent else "",
                ) if part
            )
        )  # fmt: skip
    for key, kind in _KEYS.items():
        if type(data[key]) is not kind:
            raise ConfigurationError(f"{name}: {key} must be a {kind.__name__}")
    if data["format"] != 1:
        raise ConfigurationError(f"{name}: format must be 1")
    for key in ("assumes", "evidence"):
        if not all(isinstance(x, str) and x for x in data[key]):
            raise ConfigurationError(f"{name}: {key} must be a list of texts")
    if not _TAG.fullmatch(data["tag"]):
        raise ConfigurationError(f"{name}: {data['tag']!r} is not a tag name")
    if not all(data[k].strip() for k in ("id", "title", "driver", "decision")):
        raise ConfigurationError(f"{name}: id, title, driver and decision are needed")
    copies = tuple(
        (source, target.format(study=STUDY))
        for source, target in COPIES
        if _template_file(root, source).is_file()
    )
    return Template(
        data["id"], data["tag"], data["title"], data["driver"], tuple(data["assumes"]),
        tuple(data["evidence"]), data["cite"], data["decision"], plan, copies,
    )  # fmt: skip


NEXT_CLAUSE = (
    "This study follows regen/runs/{before}{applied}. Its directory is regen/runs/{study} "
    "and its tag is {tag}, and where the text above names "
    "another directory or tag, these hold. The proposers are the commands that "
    "regen/agents.toml names. No change of the records is made after the runs. The files of "
    "regen/runs/{before} do not change."
)
"""What the protocol of a next study adds to the decision text of the template."""

CHOICE_CLAUSE = (
    "The units of this study are {units}. Its seeds are {seeds} for each unit{again}, "
    "{runs}. Where the text above names other units, other seeds or another number of "
    "runs, these hold. The controls and the mutation analysis are made for these units "
    "only. A unit that is not named here is not regenerated and is taken as it is in the "
    "project."
)
"""What the protocol of a next study says of its units and seeds, after `NEXT_CLAUSE`."""


def _choice_clause(plan: studyplan.StudyPlan) -> str:
    """`CHOICE_CLAUSE` for the plan that the person chose."""
    again = "".join(
        f", and seed {seed} of {unit} a second time" for unit, seed in plan.repetitions
    )
    runs = "1 run" if plan.planned == 1 else f"{plan.planned} runs"
    return CHOICE_CLAUSE.format(
        units=" and ".join(plan.units), seeds=seed_words(plan.seeds), again=again,
        runs=runs,
    )  # fmt: skip


def next_template(
    root: Path,
    template: Template,
    ui: studyplan.UiConfig,
    follows: studyplan.Follows,
    choice: Choice | None = None,
) -> Template:
    """The template of the study after the one that `follows` names.

    Its names have the first number from 2 on that is free: the directory ``study-2``, the
    record ``<id>-2`` and the tag of the template with the id replaced. A number is taken
    if its tag, its record or a file of its directory is in git. The one exception is a
    freeze that stopped before its tag: ``regen/ui.toml``, `ui`, names its record then.

    The closing clause of its decision text states the units, the seeds and the number of
    runs that `choice` gives (`chosen_plan`).

    Raises:
        ConfigurationError: If the plan of the template cannot be read.
    """
    whole = studyplan.load_plan(template.plan, "templates/study/plan.toml")
    plan = chosen_plan(whole, choice or Choice())
    number = 1
    while True:
        number += 1
        study, name = f"{STUDY}-{number}", f"{template.id}-{number}"
        tag = (
            template.tag.replace(template.id, name)
            if template.id in template.tag
            else f"{template.tag}-{number}"
        )
        held = commit.git_text(
            root,
            "ls-files",
            "--",
            f"regen/runs/{study}",
            f"regen/decisions/{name}.toml",
        )
        if not tag_commit(root, tag) and (not held or ui.protocol == name):
            break
    clause = NEXT_CLAUSE.format(
        before=follows.study, study=study, tag=tag,
        applied=(
            f", after the accepted suggestions of regen/runs/{follows.improve} were applied"
            if follows.improve
            else ""
        ),
    )  # fmt: skip
    return replace(
        template,
        id=name,
        tag=tag,
        title=f"{template.title} (study {number})",
        decision=f"{template.decision.rstrip()} {clause} {_choice_clause(plan)}",
        copies=tuple(
            (source, f"regen/runs/{study}/{source}")
            for source, _ in template.copies
            if source in NEXT_COPIES
        ),
        study=study,
        follows=follows,
        choice=Choice(plan.units, plan.seeds),
        offered=whole.units,
    )


def unfinished_next(root: Path) -> studyplan.UiConfig | None:
    """``regen/ui.toml`` if it names a study after another one whose freeze stopped before
    its tag; ``None`` otherwise."""
    try:
        ui = studyplan.load_ui(root)
    except ConfigurationError:
        return None
    if ui.plan is None or ui.plan.follows is None or record_tags(root, ui.protocol)[0]:
        return None
    return ui


def _fill(text: str, model: str, sha256: str, context: int) -> str:
    """The placeholders of a template text replaced; the text is no format string."""
    return (
        text.replace("{model_sha256}", sha256)
        .replace("{model}", model)
        .replace("{context_length}", str(context))
    )


# --- git ----------------------------------------------------------------------------


def _clean(rel: str) -> str:
    """A path for a message: a file below a review directory is never named."""
    return _HIDDEN if set(PurePosixPath(rel).parts) & set(NOT_OPENED) else rel


def _head(root: Path) -> str:
    return commit.git_text(root, "rev-parse", "-q", "--verify", "HEAD") or ""


def _detached(root: Path) -> bool:
    """Whether the head is a commit that no branch holds as its tip."""
    done = commit.run_git(root, "symbolic-ref", "-q", "HEAD")
    return done.returncode == 1 and bool(_head(root))


def tag_commit(root: Path, tag: str) -> str:
    """The commit that `tag` points at; ``""`` if there is no such tag."""
    return (
        commit.git_text(
            root, "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}"
        )
        or ""
    )


def record_tags(root: Path, record_id: str) -> tuple[tuple[str, ...], str]:
    """The tags that point at the commit that added ``regen/decisions/<record_id>.toml``.

    A study that was frozen in a terminal is found this way: the interface has no key for
    the tag in ``regen/ui.toml``. Annotated and lightweight tags are both listed.

    Returns:
        tuple[tuple[str, ...], str]: The tags, sorted, and that commit; ``((), "")`` if
            the file was never added or git cannot say.
    """
    if not re.fullmatch(r"[A-Za-z0-9._-]+", record_id):
        return (), ""
    rel = f"regen/decisions/{record_id}.toml"
    added = commit.git_text(root, "log", "--diff-filter=A", "--format=%H", "--", rel)
    if not added:
        return (), ""
    sha = added.splitlines()[-1]
    named = commit.git_text(root, "tag", "--points-at", sha) or ""
    return tuple(sorted(named.split())), sha


def _dirty(root: Path, allowed: set[str]) -> list[str]:
    """The tracked files that differ from the head, staged or not, except `allowed`."""
    done = commit.run_git(
        root, "diff", "--name-only", "-z", "--relative", "HEAD", "--", "."
    )
    if done.returncode != 0:
        return []
    return sorted({p for p in done.stdout.split("\0") if p and p not in allowed})


def _tracked_and_clean(root: Path, rel: str) -> bool:
    """Whether `rel` is tracked and equal to the head."""
    known = commit.run_git(root, "ls-files", "--error-unmatch", "--", rel)
    if known.returncode != 0:
        return False
    return commit.run_git(root, "diff", "--quiet", "HEAD", "--", rel).returncode == 0


# --- the preview ---------------------------------------------------------------------


def _decided_on(root: Path, record: str) -> date:
    """The date of a record that exists, so that the same press later writes the same
    text; today (UTC) otherwise."""
    try:
        data = tomllib.loads((root / record).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return datetime.now(UTC).date()
    found = data.get("date")
    return found if isinstance(found, date) else datetime.now(UTC).date()


def _probe(spec, base: str) -> str:
    """An id that no record has, for the dry run that gives the text of the record."""
    name, n = f"{base}-preview", 1
    while name in spec.decisions:
        n += 1
        name = f"{base}-preview-{n}"
    return name


def _generator_table(ui_text: str) -> str:
    lines, inside = [], False
    for line in ui_text.splitlines():
        if line.strip() == "[plan.generator]":
            inside = True
        elif inside and (not line.strip() or line.startswith("[")):
            break
        if inside:
            lines.append(line)
    return "\n".join(lines) + "\n"


def _build(
    root: Path,
    template: Template,
    approver: str,
    model: str,
    sha256: str,
    hash_name: str,
    context: int,
    branch: str,
    upstream: str | None,
) -> Freeze:
    """What the press would write. Raises `ConfigurationError` or `SpecError` if the
    templates and the project do not give a valid record and plan."""
    spec = load_spec(root)
    plan = studyplan.load_plan(template.plan, "templates/study/plan.toml")
    made = plan.generator
    if made is None:
        raise ConfigurationError(
            "templates/study/plan.toml has no table [plan.generator]"
        )
    plan = replace(
        plan,
        generator=replace(
            made, model=model, model_sha256=sha256, context_length=context
        ),
    )
    if template.follows is not None:
        plan = replace(
            chosen_plan(plan, template.choice or Choice()), follows=template.follows
        )
    if gap := generator_gap(plan):
        raise ConfigurationError(f"templates/study/plan.toml: {gap}")
    for unit in dict.fromkeys([*plan.units, *(c.unit for c in plan.controls)]):
        if unit not in spec.units:
            raise ConfigurationError(
                f"templates/study/plan.toml names the unit {unit}, which has no unit record"
            )
    config = studyplan.UiConfig(protocol=template.id, study=template.study, plan=plan)
    ui_text = studyplan.dump_ui(config)
    decision = _fill(template.decision, model, sha256, context)
    assumes = tuple(_fill(a, model, sha256, context) for a in template.assumes)
    record = f"regen/decisions/{template.id}.toml"
    when = _decided_on(root, record)
    written = new_decision(
        spec, _probe(spec, template.id), title=template.title, driver=template.driver,
        decision=decision, approved_by=approver, decided_on=when,
        evidence=template.evidence, assumes=assumes, cite=False, dry_run=True,
    )  # fmt: skip
    copies = tuple(
        (source, target, _read(root, source)) for source, target in template.copies
    )
    files = sorted(
        {
            *(target for _, target, _ in copies),
            record,
            "regen/ui.toml",
            *(["regen/architecture.toml"] if template.cite else []),
        }
    )
    message = f"study: protocol {template.id} and plan"
    seen = "\n".join(
        [
            written.text,
            ui_text,
            *(f"{t}\0{hashlib.sha256(b).hexdigest()}" for _, t, b in copies),
            *files,
            branch,
            template.tag,
            approver,
            message,
        ]
    )
    return Freeze(
        template, approver, model, sha256, hash_name, branch, upstream, when, decision,
        assumes, written.text, config, ui_text, _generator_table(ui_text), tuple(files),
        copies, message, hashlib.sha256(seen.encode("utf-8")).hexdigest(),
    )  # fmt: skip


def _model(endpoint: str, wanted: int) -> tuple[str, int, str]:
    """The one model that the server has loaded, its context length, and why the freeze
    cannot name it (``""`` if it can): there is not one model, or it is loaded with another
    context length than `wanted`, the one that the person chose."""
    client = LmStudioClient(endpoint, timeout=3.0)
    try:
        loaded = client.loaded_models()
    except NoLoadedList:
        return (
            "",
            0,
            (
                f"The model server at {endpoint} cannot say which model is loaded, so the "
                "freeze cannot name it."
            ),
        )
    except (LmStudioError, ValueError) as exc:
        return "", 0, f"The model server at {endpoint} did not answer: {exc}"
    if not loaded:
        return (
            "",
            0,
            (
                f"The model server at {endpoint} has no model loaded. Load the model of the "
                f"study alone with the chosen context length: "
                f"{load_command('<model>', wanted)}"
            ),
        )
    if len(loaded) > 1:
        names = ", ".join(n for n, _ in loaded)
        return (
            "",
            0,
            (
                f"The model server has {len(loaded)} models loaded ({names}). Unload all but "
                "the model of the study: a run must not share the server."
            ),
        )
    name, length = loaded[0]
    if length != wanted:
        return (
            name,
            length,
            (
                f"{name} is loaded with the context length {length}, and the plan of this "
                f"page gets {wanted}. Unload it with lms unload {name} and load it again "
                f"with {load_command(name, wanted)}. Or choose {length} in the block "
                '"The context length" above.'
            ),
        )
    return name, length, ""


def start_problem(root: Path, fz: Freeze) -> str:
    """The first sentence that stops the press before it writes anything, or ``""``.

    The press is stopped by a head that is no branch, another name of the person, a tag
    that exists and is not the tag of this freeze, a tracked file that is changed outside the
    files of the freeze, a file or a record that exists and differs, and a plan that exists
    and differs.
    """
    repo = commit.repository(root)
    if not repo.branch:
        return repo.problem
    if repo.person != fz.approver:
        return "git config user.name is not the name that the page showed."
    tag, record = fz.template.tag, fz.record
    if tag_commit(root, tag):
        tags, _ = record_tags(root, fz.template.id)
        if tag not in tags:
            return (
                f"The tag {tag} exists already and does not point at the commit that holds "
                f"{record}. A tag is never moved or replaced, so nothing was written. "
                "Choose another tag in the template, or remove the tag in a terminal."
            )
        return ""
    dirty = _dirty(root, set(fz.files))
    if dirty:
        shown = [_clean(p) for p in dirty]
        return (
            f"{len(dirty)} tracked {'file is' if len(dirty) == 1 else 'files are'} not "
            f"committed outside the files of the freeze: {', '.join(shown[:10])}"
            f"{' and more' if len(shown) > 10 else ''}. "
            "Commit or restore them first, because the freeze commit must hold only its "
            "own files. Nothing was written."
        )
    for _, target, data in fz.copies:
        path = root / target
        if path.is_file() and path.read_bytes() != data:
            return (
                f"{target} exists and differs from the template. The freeze never "
                "overwrites a file. Nothing was written. Remove the file or make it "
                "equal to the template."
            )
    path = root / record
    if path.is_file() and path.read_text(encoding="utf-8") != fz.record_text:
        return (
            f"{record} exists and differs from the record on the page. A record is never "
            "overwritten. Nothing was written."
        )
    ui = root / "regen" / "ui.toml"
    if ui.is_file() and not studyplan.ui_unchanged(root, fz.config):
        try:
            had = studyplan.load_ui(root)
        except ConfigurationError as exc:
            return f"regen/ui.toml cannot be read: {exc}"
        before = fz.template.follows
        replaced = (
            before is not None
            and had.study == before.study
            and _tracked_and_clean(root, "regen/ui.toml")
        )
        if had.plan is not None and not replaced:
            return (
                "regen/ui.toml holds a plan that differs from the plan on the page. The "
                "freeze never overwrites a plan. Nothing was written."
            )
    return ""


def look(
    root: Path,
    endpoint: str,
    context: int = DEFAULT_CONTEXT_LENGTH,
    before: tuple[studyplan.UiConfig, studyplan.Follows] | None = None,
    choice: Choice | None = None,
) -> Offer:
    """What the setup page offers: reads the project, git and the model server, writes
    nothing and loads no model.

    Args:
        root: The project root.
        endpoint: The address of the model server (`machine.toml`, or the default).
        context: The context length that the person chose for the plan; the proposal for
            a new study if left out. It replaces the value of the plan template.
        before: For a study after a finished one, the ``regen/ui.toml`` that names that
            study and what the new plan says of it. The model is then the one of the
            finished study with its hash, so that the two can be compared.
        choice: For a study after a finished one, the units and the seeds that the person
            chose; the plan of the template if left out.
    """
    if not templates_present(root):
        return Offer("absent")
    try:
        template = read_template(root)
    except ConfigurationError as exc:
        return Offer("broken", str(exc))
    if before is not None:
        try:
            template = next_template(root, template, *before, choice)
        except ConfigurationError as exc:
            return Offer("broken", str(exc), template)
    tags, at = record_tags(root, template.id)
    if tags:
        return Offer("frozen", template=template, tags=tags, commit=at)
    repo = commit.repository(root)
    if not repo.person:
        return Offer(
            "person",
            "git has no name for you. Set it with git config user.name in a terminal: "
            "it is the approver of the record.",
            template,
        )
    if not repo.branch:
        if _detached(root):
            return Offer(
                "detached",
                "The head is detached, as in a clone at a tag. The freeze goes on a "
                f"branch: git switch -c {BRANCH}.",
                template,
                commit=_head(root),
            )
        return Offer("git", repo.problem, template)
    try:
        studyplan.load_plan(template.plan, "templates/study/plan.toml")
    except ConfigurationError as exc:
        return Offer("broken", str(exc), template)
    model, loaded, why = _model(endpoint, context)
    if why:
        return Offer(
            "model", why, template, model=model, context=loaded, wanted=context
        )
    made = before[0].plan.generator if before and before[0].plan else None
    if made is not None and model != made.model:
        return Offer(
            "model",
            f"{model} is loaded, and the study before was made with {made.model}. Load that "
            f"model: {load_command(made.model, context)}",
            template, model=model, context=loaded, wanted=context,
        )  # fmt: skip
    study_dir = f"regen/runs/{template.study}"
    sha256 = made.model_sha256 if made is not None else setup_hash(root, study_dir)
    if not sha256:
        return Offer(
            "hash",
            "The hash of the model file is not computed yet.",
            template,
            model=model,
            context=loaded,
            wanted=context,
        )
    named = ""
    try:
        parts = (root / study_dir / "setup" / "model-sha256.txt").read_text().split()
        named = parts[1] if len(parts) > 1 else ""
    except OSError:
        pass
    try:
        fz = _build(
            root,
            template,
            repo.person,
            model,
            sha256,
            named,
            context,
            repo.branch,
            repo.upstream,
        )
    except (ConfigurationError, SpecError, ValueError) as exc:
        return Offer(
            "broken", str(exc), template, model=model, context=loaded, wanted=context
        )
    found = Offer(
        "ready", "", template, fz, model=model, context=loaded, wanted=context
    )
    if problem := start_problem(root, fz):
        return replace(found, state="blocked", why=problem)
    return found


# --- the steps -----------------------------------------------------------------------


def _check(root: Path, stale: bool = False) -> tuple[int, str]:
    """``babregen check --strict`` of the project, with its lines. With `stale` the code is
    0 as well if nothing but `STALE_CHECKS` was found."""
    command = [
        sys.executable,
        "-m",
        "babregen",
        "--root",
        str(root),
        "check",
        "--strict",
    ]
    try:
        done = subprocess.run(
            command, cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=CHECK_TIMEOUT, check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 2, f"babregen check --strict did not end: {exc}"
    code = done.returncode
    if code == 1 and stale:
        found = run_checks(load_spec(root))
        code = int(any(one.id not in STALE_CHECKS for one in found))
    return code, (done.stdout + done.stderr).strip()


def _written(root: Path, files: tuple[str, ...]) -> list[str]:
    """The files of the freeze that differ from the head now: what a stopped press left in
    the working tree."""
    return [f for f in files if (root / f).exists() and not _tracked_and_clean(root, f)]


def _stop(
    root: Path, fz: Freeze, step: str, reason: str, head_before: str, lines: str = ""
) -> Outcome:
    """The failed `Outcome` of a press that stopped at `step`; `head_before` is the head at
    the start of the press, which tells whether a commit was made meanwhile."""
    left = _written(root, fz.files)
    kept = (
        f"{step}: {reason}. The files that the earlier steps wrote stay in the working "
        f"tree: {', '.join(left) if left else 'none'}. "
    )
    now = _head(root)
    if now != head_before:
        tagged = tag_commit(root, fz.template.tag)
        said = kept + (
            f"The commit {now[:12]} was made, and the tag was not set. Press again: the "
            "press sets the tag on that commit."
            if not tagged
            else f"The commit {now[:12]} was made, and the tag {fz.template.tag} is on "
            f"{tagged[:12]}. Tag the commit in a terminal."
        )
    else:
        said = kept + (
            "Nothing was committed"
            f"{' and no tag was set' if not tag_commit(root, fz.template.tag) else ''}. "
            "Put the cause right and press again: a step whose result is there and equal "
            "is skipped."
        )
    texts = ({"title": "babregen check --strict", "text": lines},) if lines else ()
    return Outcome(
        "failed", f"the freeze stopped at: {step}", message=said, files=tuple(left),
        texts=texts, next=({"text": "Back to the freeze", "href": fz.template.back},),
    )  # fmt: skip


def already(root: Path, template: Template) -> Outcome:
    """The result of a press on a study that is frozen: nothing is written or committed."""
    tags, at = record_tags(root, template.id)
    return Outcome(
        "ok", f"already frozen: {template.id}, tag {', '.join(tags) or template.tag}",
        message=f"The commit {at[:12]} holds regen/decisions/{template.id}.toml and has "
        f"the tag {', '.join(tags)}. Nothing was written and nothing was committed.",
        next=({"text": "Back to the study", "href": "/study"},),
    )  # fmt: skip


def run(root: Path, fz: Freeze) -> Outcome:
    """The press: copy, write the record, write the plan, check, commit, tag.

    Args:
        root: The project root.
        fz: What the page showed (`look`); the caller has compared its digest with the one
            of the request.

    Returns:
        Outcome: ``ok`` with the files of the commit, or ``failed`` with the step, the
            reason and the files that are left in the working tree. Nothing is pushed.
    """
    tag, record = fz.template.tag, fz.record
    head_before = _head(root)
    if problem := start_problem(root, fz):
        return Outcome(
            "failed", "the freeze did not start", message=problem,
            next=({"text": "Back to the freeze", "href": fz.template.back},),
        )  # fmt: skip
    if tag in record_tags(root, fz.template.id)[0]:
        return already(root, fz.template)
    try:
        for _, target, data in fz.copies:
            path = root / target
            if path.is_file():
                continue  # identical: start_problem refused a different one
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
    except OSError as exc:
        return _stop(
            root, fz, "copy the template files", str(exc).rstrip("."), head_before
        )
    if not (root / record).is_file():
        try:
            done = new_decision(
                load_spec(root), fz.template.id, title=fz.template.title,
                driver=fz.template.driver, decision=fz.decision,
                approved_by=fz.approver, decided_on=fz.decided_on,
                evidence=fz.template.evidence, assumes=fz.assumes, cite=fz.template.cite,
            )  # fmt: skip
        except (SpecError, OSError, ValueError) as exc:
            return _stop(
                root, fz, "write the record", str(exc).rstrip("."), head_before
            )
        if done.text != fz.record_text:
            return _stop(
                root, fz, "write the record",
                "babregen wrote another text than the page showed", head_before,
            )  # fmt: skip
    try:
        studyplan.write_ui(root, fz.config)
    except (ConfigurationError, OSError) as exc:
        return _stop(root, fz, "write regen/ui.toml", str(exc).rstrip("."), head_before)
    code, lines = _check(root, stale=fz.template.follows is not None)
    if code != 0:
        return _stop(
            root, fz, "babregen check --strict",
            f"it ended with the code {code}, with an error or a warning", head_before,
            lines,
        )  # fmt: skip
    pending = [f for f in fz.files if not _tracked_and_clean(root, f)]
    try:
        if pending:
            plan = commit.plan_files(root, pending, fz.message)
            commit.run_plan(root, plan, plan.digest)
        elif _head(root) != record_tags(root, fz.template.id)[1]:
            raise ConfigurationError(
                f"the head is not the commit that holds {record}, so the tag is not set "
                "on it; tag that commit in a terminal"
            )
        made = commit.run_git(root, "tag", "-a", tag, "-m", fz.template.title)
        if made.returncode != 0:
            raise ConfigurationError(
                f"git tag failed: {(made.stdout + made.stderr).strip()[-400:]}"
            )
        if tag_commit(root, tag) != _head(root):
            raise ConfigurationError(
                f"the tag {tag} is not on the commit that was made"
            )
    except ConfigurationError as exc:
        return _stop(
            root, fz, "commit and tag", str(exc).rstrip("."), head_before, lines
        )
    return Outcome(
        "ok", f"froze the study: {fz.template.id}, tag {tag}",
        message=f"{fz.message} ({_head(root)[:12]}) on {fz.branch}, and the annotated tag "
        f"{tag} on that commit. babregen check --strict found 0 errors and "
        + (
            "no warning but that units are stale, which the runs of this study rebuild. "
            if STALE_CHECKS[0] in lines or STALE_CHECKS[1] in lines
            else "0 warnings. "
        )
        +        "Nothing was pushed.",
        files=fz.files, texts=({"title": "babregen check --strict", "text": lines},),
        next=({"text": "Back to the study", "href": "/study"},),
    )  # fmt: skip


def create_branch(root: Path, offered_head: str) -> Outcome:
    """``git switch -c study`` for a detached head, at the head that the page showed.
    Nothing else is written.

    A refusal ends as a failed `Outcome` whose link leads back to the freeze: the head is
    not the detached head that the page showed, or git refuses (the branch exists already).
    """
    back = ({"text": "Back to the freeze", "href": "/#freeze", "lead": BACK_LEAD},)

    def refused(reason: str) -> Outcome:
        return Outcome("failed", reason, message=reason, next=back)

    if not _detached(root) or _head(root) != offered_head:
        return refused(
            "The head is not the detached head that the page showed; reload the page."
        )
    done = commit.run_git(root, "switch", "-c", BRANCH)
    if done.returncode != 0:
        return refused(
            f"git switch -c {BRANCH} failed: {(done.stdout + done.stderr).strip()[-400:]}"
        )
    if (commit.git_text(root, "symbolic-ref", "--short", "HEAD") or "") != BRANCH:
        return refused(f"{BRANCH} is not the current branch after the switch")
    return Outcome(
        "ok", f"now on the branch {BRANCH}",
        message=f"git switch -c {BRANCH} made the branch at {offered_head[:12]}. "
        "Nothing else was written.",
        next=back,
    )  # fmt: skip


def publish(
    root: Path, offered_head: str, tag: str, first: tuple[str, str] | None
) -> Outcome:
    """Push the branch, then the tag, never forced.

    Args:
        root: The project root.
        offered_head: The head that the page showed.
        tag: The tag of the freeze (`Template.tag`).
        first: ``(head, url)`` of the first push of a branch without an upstream, or
            ``None`` for a branch that has one.

    Raises:
        ConfigurationError: With the reason, if the tag is not on this clone, the branch
            push is refused or the remote does not hold the tag afterwards.
    """
    if not tag_commit(root, tag):
        raise ConfigurationError(f"There is no tag {tag} in this clone.")
    if first is None:
        plan = commit.plan_push(root)
        remote = plan.remote
        if plan.count:
            commit.run_push(root, offered_head)
    else:
        remote = commit.plan_first_push(root).remote
        commit.run_first_push(root, first[0], first[1])
    done = commit.run_git(
        root, "push", "--", remote, f"refs/tags/{tag}:refs/tags/{tag}",
        timeout=commit.PUSH_TIMEOUT,
    )  # fmt: skip
    if done.returncode != 0:
        said = commit.explain_refusal(done.stdout + done.stderr, remote, tag)
        raise ConfigurationError(
            f"git push of the tag {tag} was refused or failed: "
            f"{(done.stdout + done.stderr).strip()[-400:]}. "
            + (said + " " if said else "")
            + "The branch was pushed. The tag is never forced."
        )
    held = commit.run_git(
        root, "ls-remote", "--tags", "--", remote, f"refs/tags/{tag}",
        timeout=commit.PUSH_TIMEOUT,
    )  # fmt: skip
    if held.returncode != 0 or not held.stdout.strip():
        raise ConfigurationError(f"{remote} does not hold the tag {tag} after the push")
    return Outcome(
        "ok", f"pushed the branch and the tag {tag} to {remote}",
        message=f"{remote} holds the branch at {_head(root)[:12]} and the tag {tag}.",
        next=({"text": "Back to the study", "href": "/study"},),
    )  # fmt: skip


def write_model_hash(
    digest: str,
    path: Path,
    target: Path,
    rel: str,
    planned: str,
    back: tuple[dict[str, str], ...],
    retry: tuple[dict[str, str], ...],
) -> Outcome:
    """Write ``"<digest>  <name of path>"`` to `target`, a file that does not exist yet,
    where `digest` is the SHA-256 of the model file `path`. With a `planned` hash that
    differs, nothing is written. Both presses that hash a model file end here."""
    if planned and digest != planned:
        return Outcome(
            "failed",
            "the hash of the file differs from the plan",
            message=f"The SHA-256 of {path.parent.name}/{path.name} is {digest}. "
            f"The plan names {planned} in [plan.generator] of regen/ui.toml. "
            "Nothing was written. Choose the file of the model that the study "
            "names, or correct the hash of the plan with babregen plan FILE.",
            next=retry,
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as stream:
        stream.write(f"{digest}  {path.name}\n")
    return Outcome(
        "ok",
        f"{rel} written",
        message=f"{rel} holds the hash {digest} and the name {path.name}. "
        "Nothing was committed.",
        next=back,
    )
