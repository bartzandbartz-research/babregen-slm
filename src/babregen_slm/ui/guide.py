# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The one next action of a study.

A study has many states and one right thing to do in each. `next_action` decides it from
what the study directory holds, the plan of ``regen/ui.toml`` (with its generator), the
endpoint of this machine and the job that runs, and returns an `Action`: what to do, who does it, where, the words
for the page, and a link or a command line. The page "Study" shows exactly this, so that a
person who is new to a study is led by the interface and not by a tutorial beside it.

The function decides nothing that `babregen_slm.ui.status` does not decide: the stage that is
next comes from `status.study_stages`, and the facts from `studyfacts.study_facts`. It adds the
detail that a table row cannot carry, such as which control, which unit and which seed.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import tempfile
import tomllib
from collections.abc import Collection
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlencode

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen import studyfacts
from babregen._tools import ConfigurationError
from babregen.spec import RegenSpec, module_path
from babregen.studyplan import Control, StudyPlan, UiConfig

from babregen_slm.preflight import generator_gap, scan_home_leaks, setup_hash_gap
from babregen_slm.ui import agents, freeze, html, status
from babregen_slm.ui.config import DEFAULT_ENDPOINT, MachineConfig
from babregen_slm.ui.jobs import Job
from babregen_slm.ui.project import unit_stem
from babregen_slm.ui.reviews import next_stage, rate_label

__all__ = [
    "FREEZE_HREF",
    "NO_PLAN",
    "WHO",
    "Action",
    "changed_files",
    "freeze_action",
    "next_action",
    "passed_only",
    "stale_log",
]

WHO = {
    "browser": "You act, in the browser.",
    "terminal": "You act, in a terminal, in the project root.",
    "wait": "Nobody acts: the step runs.",
    "nobody": "Nobody acts.",
}
"""Who takes the next action and where, as the page says it."""

BOUND = ("bundle.md", "run.toml", "sessions.jsonl")
"""The files of a result that a hash binds, with every candidate (``*.py``): a changed byte
in one of them breaks the chain of the study."""


def home_directory() -> str:
    """The home directory of whoever runs the interface, as a path."""
    return str(Path.home())


def _home(study: str, root: Path) -> Action | None:
    """The action that keeps the home directory out of the commit of the machine part.

    A log of pytest can hold the path of the home directory, and with it the name of the
    account. The page names the files and the two lines for a terminal. It changes no
    file itself.
    """
    hits = scan_home_leaks(root / study, home_directory())
    if not hits:
        return None
    bound = [h for h in hits if h.rsplit("/", 1)[-1] in BOUND or h.endswith(".py")]
    if bound:
        return Action(
            "home",
            "a file that a hash binds holds the home directory",
            "terminal",
            f"These files below {study} hold the path of your home directory and are "
            f"bound by a hash, so no line of them may change: {', '.join(bound)}. The "
            "commit of the machine part would publish the path with the archive. Decide "
            "in a terminal: enter a deviation and commit the files as they are, or "
            "repeat the study in a directory outside your home directory.",
            lead="Stop",
        )
    names = ", ".join(hits[:8]) + (
        f" and {len(hits) - 8} more" if len(hits) > 8 else ""
    )
    return Action(
        "home",
        f"replace the home directory in {len(hits)} file{'' if len(hits) == 1 else 's'}",
        "browser",
        f"These files below {study} hold the path of your home directory: {names}. "
        "They are logs and outputs of pytest, and no hash binds them. The commit of the "
        "machine part would publish the path with the archive. The next page lists the "
        "files, and its button writes the directory as /Users/USER in them.",
        "replace the home directory",
        "/study/home",
    )


REPLACED = "/Users/USER"
"""What stands in the place of the home directory in a log."""


def home_leaks(root: Path, study: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The files below the study directory that hold the path of the home directory: those
    that may be rewritten, and those that a hash binds."""
    hits = scan_home_leaks(root / study, home_directory())
    bound = tuple(h for h in hits if h.rsplit("/", 1)[-1] in BOUND or h.endswith(".py"))
    return tuple(h for h in hits if h not in bound), bound


def replace_home(
    root: Path, study: str, files: tuple[str, ...]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Write `REPLACED` in the place of the home directory in `files`, which
    `home_leaks` named. A file that a hash binds is refused. Only the home path changes:
    the line endings are read and written as they are, and a file is replaced in one step
    (a temporary file in its directory, then `os.replace`), so a stop leaves it whole.
    A symbolic link is not followed and not rewritten.

    Returns:
        tuple[tuple[str, ...], tuple[str, ...]]: The files that were changed, and the
            symbolic links that were skipped.
    """
    home, changed, skipped = home_directory(), [], []
    for name in files:
        if name.rsplit("/", 1)[-1] in BOUND or name.endswith(".py"):
            raise ValueError(f"{name} is bound by a hash and is not rewritten")
        path = root / study / name
        if path.is_symlink():
            skipped.append(name)
            continue
        with path.open(encoding="utf-8", newline="") as stream:
            text = stream.read()
        if home not in text:
            continue
        handle, scratch = tempfile.mkstemp(prefix=".home-", dir=path.parent)
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
                stream.write(text.replace(home, REPLACED))
            shutil.copymode(path, scratch)
            os.replace(scratch, path)
        except BaseException:
            Path(scratch).unlink(missing_ok=True)
            raise
        changed.append(name)
    return tuple(changed), tuple(skipped)


REPETITION = (
    (
        "a repetition that the protocol names is started before this step: open the form "
        "of a run"
    ),
    "/step/local",
)
"""The second link of the reproduction, as text and address, until the first copy exists."""

REPEATS = (
    "The plan names this run a second time: the protocol repeats one completed run, "
    'which shows whether a seed fixes the reply. The form opens with the tick "Repeat a '
    'completed run of this seed", and the directory of the run is named -again-try1. '
    "babregen report lists two completed runs of one unit and seed under its "
    "deviations: say in the write-up that the protocol plans this one."
)
"""What the page says of a repetition that the plan names."""

NO_PLAN = (
    "regen/ui.toml has no table [plan], so the interface does not know how many results "
    "the protocol asks for and cannot say which one is next. Take what the protocol "
    "record names."
)
"""What an action says where only the plan could name the unit, the seed or the control."""


@dataclass(frozen=True)
class Action:
    """The next action of a study.

    Attributes:
        state (str): The state of the study, a fixed word such as ``controls``.
        title (str): What to do, to follow the lead: "score the control x (2 of 7)".
        who (str): A key of `WHO`.
        text (str): One or two sentences for the page: why, what is expected, what a
            result means.
        label (str): The text of the link that takes the action; ``""`` if it has none.
        href (str): The address of that link.
        command (str): The command line for a terminal; ``""`` if the action has none.
        after (str): What follows a command that only a terminal takes: what the
            terminal shows at its end and what to do next; ``""`` if nothing is said.
        lead (str): How the heading of the block starts: ``Next``, ``Running``, ``Stop`` or
            ``Done``. ``Next`` is used for the one next action only.
        also (tuple[tuple[str, str], ...]): More links, as text and address, for a state
            that has two ways on.
        subject (str): What a stopped action is about.
        new_tab (bool): Whether the link opens in a tab of its own: the rating page, which a
            person rates while this page stays as it is.
        post (str): The address that a button of the page posts to, with the token only, in the
            place of the link: the build of a review page, which the page Study takes in one
            press; ``""`` if the action has no such button.
    """

    state: str
    title: str
    who: str
    text: str = ""
    label: str = ""
    href: str = ""
    command: str = ""
    lead: str = "Next"
    also: tuple[tuple[str, str], ...] = ()
    subject: str = ""
    after: str = ""
    post: str = ""
    new_tab: bool = False


def _step(name: str, **values: object) -> str:
    """The address of the form of a step with these values filled in."""
    given = {
        key: str(value) for key, value in values.items() if value not in (None, "")
    }
    return f"/step/{name}" + (f"?{urlencode(given)}" if given else "")


def _names(spec: RegenSpec, module: str) -> tuple[str, str]:
    """The two names under which a record can name a unit: the module and its stem."""
    try:
        return module, unit_stem(spec, module)
    except (KeyError, ValueError):
        return module, module


def _generator(root: Path, ui: UiConfig, spec: RegenSpec) -> Action | None:
    """The action that stops a run the plan cannot start: no table ``[plan.generator]``, a
    table that leaves a value open, or a protocol record that does not exist. ``None`` if a
    run may go on."""
    made = ui.plan.generator if ui.plan is not None else None
    gap = generator_gap(ui.plan)
    if gap:
        return Action(
            "generator",
            (
                "write the table [plan.generator] of regen/ui.toml"
                if made is None
                else "complete the table [plan.generator] of regen/ui.toml"
            ),
            "terminal",
            f"{gap} No page of the interface asks for these values: the plan is the "
            "only source, so that every run of the study is made with the generator "
            "that the protocol names.",
            command="babregen plan FILE",
            after="Then load this page again.",
            lead="Stop",
        )
    if ui.protocol not in spec.decisions:
        return Action(
            "protocol",
            "choose the protocol record of the study",
            "browser",
            f"regen/ui.toml names the protocol record {ui.protocol}, and regen/decisions/ "
            "holds no such record. Choose the record of the study on the setup page.",
            "open the setup page",
            "/",
        )
    return None


CANDIDATE_NOTE = (
    "The plan names no source for them, so no step of the interface writes them. The "
    "protocol record "
    "says what each file holds, and the listing of your study that makes these files "
    "is typed in a terminal, in the project root. The files need no commit. Then load "
    "this page again: it goes on with the control that is next."
)
"""What the page "Study" says when the candidate file of a control is not there and the
plan names no source for it."""

_STALE_LOG = (
    " (the log on disk does not end with passed tests only, so it counts as not there "
    "and the press writes it again)"
)
"""What the page says of a log of the test suite that is there and does not pass."""

KEPT_NOTE = "A file that is there is never replaced. The files need no commit."
"""What both pages say about a candidate that the interface makes."""

MADE_NOTE = f"The next page shows each file before it is written. {KEPT_NOTE}"
"""What the page "Study" says about candidates that the interface makes."""

SETUP_HREF = "/study/setup"
"""The page that writes the files of the setup with one button each."""


PASSED_ONLY = re.compile(
    r"=*\s*[1-9][0-9]* passed(?:, [1-9][0-9]* warnings?)? in [0-9]+(?:\.[0-9]+)?s"
    r"(?: \([0-9]+:[0-9]{2}:[0-9]{2}\))?\s*=*"
)
"""The last line of a log of pytest that counts nothing but passed tests, and warnings."""


def passed_only(text: str) -> bool:
    """Whether the last non-empty line of a log of pytest counts only passed tests.

    A failed, errored, skipped or expected-failed test, a run that collected nothing and a
    log without a summary line are not passed. Warnings do not count against the log.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return bool(lines) and PASSED_ONLY.fullmatch(lines[-1]) is not None


LOG = "pytest.log"
"""The file of the setup that holds the log of the test suite."""


def stale_log(root: Path, study: str, plan: StudyPlan | None) -> bool:
    """Whether the plan names a log of the test suite that is there and does not end with
    passed tests only: one that an older version or a hand wrote."""
    if plan is None or not study or LOG not in plan.setup:
        return False
    path = root / study / "setup" / LOG
    if not path.is_file():
        return False
    try:
        return not passed_only(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return True


def missing_setup(root: Path, study: str, plan: StudyPlan | None) -> tuple[str, ...]:
    """The files of the setup that the plan names and that are not there. A log of the
    test suite that does not end with passed tests only counts as not there."""
    if plan is None or not study:
        return ()
    stale = stale_log(root, study, plan)
    return tuple(
        n
        for n in plan.setup
        if not (root / study / "setup" / n).is_file() or (n == LOG and stale)
    )


def _setup(root: Path, study: str, plan: StudyPlan | None, facts) -> Action | None:
    """The files of the setup that the plan names and that are missing, while no run and
    no canary exists; a study that has begun cannot get them any more."""
    if plan is None or facts.canary or facts.tries:
        return None
    missing = list(missing_setup(root, study, plan))
    if not missing:
        return None
    files = ", ".join(f"{study}/setup/{n}" for n in missing)
    return Action(
        "setup",
        (
            f"write the setup file {missing[0]}"
            if len(missing) == 1
            else f"write the {len(missing)} files of the setup"
        ),
        "browser",
        f"Not there: {files}"
        + (_STALE_LOG if stale_log(root, study, plan) else "")
        + ". The hash of the model file is computed and the test suite "
        "runs on this machine before the first control. The interface compares the hash "
        "with the hash of the plan and stops the study if they differ. The log must end "
        "with a line that counts only passed tests. The files go into the commit of the "
        "machine part.",
        "write the files of the setup",
        SETUP_HREF,
    )


CANDIDATES_HREF = "/study/candidates"
"""The page that shows and writes the candidates of the controls with a source."""


def candidate_file(study: str, control: Control) -> str:
    """The file of the study directory that holds the candidate of `control`."""
    return f"{study}/controls/candidates/{control.name}.py"


def source_words(control: Control) -> str:
    """The source of the candidate of `control` in words."""
    if control.source == "docstring":
        return f"the docstring of {control.unit} alone, as HEAD holds the module"
    return f"the module of {control.unit} as HEAD holds it"


def missing_candidates(
    root: Path, study: str, plan: StudyPlan, scored: Collection[str] = ()
) -> list[Control]:
    """The controls of `plan` that have no result and no candidate file, in its order.

    Args:
        root: The project root.
        study: The study directory, relative to `root`.
        plan: The plan of the study.
        scored: The names of the controls that have a result.

    """
    return [
        c
        for c in plan.controls
        if c.name not in scored and not _candidate(root, study, c.name)
    ]


def candidate_text(root: Path, spec: RegenSpec, control: Control) -> str:
    """The text of the candidate that the source of `control` names.

    ``module`` is the module of the unit as ``git show HEAD:<file>`` prints it.
    ``docstring`` is the docstring of that module between two lines of three quotes,
    which is a file that defines nothing.

    Raises:
        ConfigurationError: If the control has no source, HEAD does not hold the module,
            or the module cannot be parsed or has no docstring.
    """
    if not control.source:
        raise ConfigurationError(f"the plan names no source for {control.name}")
    arch = spec.architecture
    rel = module_path(root, arch.source_dir, arch.package, control.unit)
    done = _git.run(root, "show", f"HEAD:./{rel}")
    if done.returncode != 0:
        raise ConfigurationError(
            f"control {control.name}: HEAD holds no file {rel}, the module of "
            f"{control.unit}"
        )
    if control.source == "module":
        return done.stdout
    try:
        doc = ast.get_docstring(ast.parse(done.stdout))
    except SyntaxError as exc:
        raise ConfigurationError(
            f"control {control.name}: {rel} at HEAD cannot be parsed: {exc.msg}"
        ) from exc
    if not doc:
        raise ConfigurationError(
            f"control {control.name}: {rel} at HEAD has no docstring"
        )
    return f'"""{doc}"""\n'


def write_candidates(
    root: Path, spec: RegenSpec, study: str, controls: list[Control]
) -> list[str]:
    """Write the candidate files of `controls` and return their paths.

    Every text is made before the first file is written, so a control that cannot be
    made leaves no file. A file that exists is never replaced.

    Raises:
        ConfigurationError: As `candidate_text`, or if a file exists.
    """
    texts = [
        (candidate_file(study, c), candidate_text(root, spec, c)) for c in controls
    ]
    for name, _ in texts:
        if (root / name).exists():
            raise ConfigurationError(f"{name} exists and is not replaced")
    for name, text in texts:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8", newline="") as handle:
            handle.write(text)
    return [name for name, _ in texts]


def _candidate(root: Path, study: str, name: str) -> str:
    """The candidate file of the control `name`: the file of the study directory, or the
    one tracked Python file of the project with this name; ``""`` if neither is there.
    """
    own = f"{study}/controls/candidates/{name}.py"
    if (root / own).is_file():
        return own
    done = _git.run(root, "ls-files", "-z", "--", f"{name}.py", f"*/{name}.py")
    tracked = [n for n in done.stdout.split("\0") if n] if done.returncode == 0 else []
    return tracked[0] if len(tracked) == 1 else ""


def _control(
    root: Path, study: str, plan: StudyPlan | None, facts: studyfacts.StudyFacts
) -> Action:
    if plan is None or not plan.controls:
        return Action(
            "controls",
            "score a control",
            "browser",
            f"A control is a candidate whose verdict is known beforehand. {NO_PLAN}",
            "score a control",
            _step("score", base="HEAD"),
        )
    position, control = next(
        (i, c) for i, c in enumerate(plan.controls, 1) if c.name not in facts.controls
    )
    count = f"{position} of {len(plan.controls)}"
    candidate = _candidate(root, study, control.name)
    if not candidate:
        missing = missing_candidates(root, study, plan, facts.controls)
        made = [c for c in missing if c.source]
        if made:
            packaged = sum(1 for c in plan.controls if c.source)
            total = len(plan.controls)
            rest = total - packaged
            if rest:
                where = (
                    f"{packaged} of the {total} controls are made from the package; the "
                    f"other {rest} {'comes' if rest == 1 else 'come'} with the project "
                    "as files. "
                )
            else:
                where = (
                    f"All {total} controls are made from the package. "
                    if total > 1
                    else "The control is made from the package. "
                )
            return Action(
                "candidate",
                (
                    f"make the candidate of the control {made[0].name}"
                    if len(made) == 1
                    else f"make the {len(made)} candidates of controls that are missing"
                ),
                "browser",
                f"{where}The plan says what the missing files are made from: "
                + ", ".join(
                    f"{candidate_file(study, c)} ({source_words(c)})" for c in made
                )
                + f". {MADE_NOTE}",
                "make the files",
                CANDIDATES_HREF,
            )
        files = ", ".join(candidate_file(study, c) for c in missing)
        if len(missing) == 1:
            title = f"write the candidate of the control {control.name} ({count})"
            what = f"The candidate of the control {control.name} is not there: "
        else:
            title = f"write the {len(missing)} candidates of controls that are missing"
            what = (
                f"The candidates of {len(missing)} controls of the plan are not there: "
            )
        return Action(
            "candidate", title, "terminal", f"{what}{files}. {CANDIDATE_NOTE}"
        )
    return Action(
        "controls",
        f"score the control {control.name} ({count})",
        "browser",
        f"Expected: {control.expected}. The form opens with the unit and the candidate "
        "of this control and judges against HEAD, as a study does. A control against "
        "its expectation stops the study.",
        f"score {control.name}",
        _step("score", unit=control.unit, candidate=candidate, base="HEAD"),
    )


def _mutation(
    spec: RegenSpec, plan: StudyPlan | None, facts: studyfacts.StudyFacts
) -> Action:
    if plan is None or not plan.units:
        return Action(
            "mutation",
            "run the mutation analysis of a unit",
            "browser",
            "The mutation analysis plants small faults in the module and counts those "
            f"that the evaluations do not catch. {NO_PLAN}",
            "mutate a unit",
            _step("mutate"),
        )
    position, unit = next(
        (i, u)
        for i, u in enumerate(plan.units, 1)
        if not set(_names(spec, u)) & set(facts.mutated)
    )
    limit = (
        f" Each evaluation run has {plan.mutate_timeout} seconds, as the plan says."
        if plan.mutate_timeout
        else ""
    )
    return Action(
        "mutation",
        f"run the mutation analysis of {unit} ({position} of {len(plan.units)})",
        "browser",
        "It plants small faults in the module and counts those that the evaluations do "
        f"not catch. A mutant that survives goes to the gate later.{limit}",
        f"mutate {unit}",
        _step("mutate", unit=unit),
    )


_CANARY = re.compile(r"^canary(?:-r([0-9]+))?$")


def _last_canary(root: Path, study: str) -> dict | None:
    """The table ``[generator]`` of the newest completed canary of the study: what a run
    of this machine really passes to the model server. ``None`` without such a table."""
    found = []
    try:
        for entry in (root / study).iterdir():
            name = _CANARY.match(entry.name)
            if name and (entry / "run.toml").is_file():
                found.append((int(name[1] or 1), entry / "run.toml"))
    except OSError:
        return None
    for _, path in sorted(found, reverse=True):
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("status") == "completed":
            table = data.get("generator")
            return table if isinstance(table, dict) else None
    return None


def _mode(recorded: object) -> str:
    """``off`` of ``off: empty think block prefilled``, as a run records its mode."""
    return str(recorded).split(":", 1)[0]


def _model(ui: UiConfig) -> str:
    """The model of the plan, ``""`` if it names none."""
    made = ui.plan.generator if ui.plan is not None else None
    return made.model if made is not None else ""


def _against_canary(
    machine: MachineConfig, generator: dict | None, plan: StudyPlan | None, begun: bool
) -> Action | None:
    """The action if the plan no longer names what the canary recorded; else ``None``.

    The plan is compared with the canary, so no page asks a person to compare values: a
    difference is shown, and an equal value is not.
    """
    if not generator:
        return None
    made = plan.generator if plan is not None else None
    if made is None:
        return None
    pairs = (
        ("model", generator.get("model"), made.model),
        ("hash of the model file", generator.get("model_sha256"), made.model_sha256),
        ("context length", generator.get("context_length"), made.context_length),
        ("template", generator.get("template"), made.template),
        ("reasoning", _mode(generator.get("reasoning", "")), made.reasoning),
        (
            "temperature",
            _number(generator.get("temperature")),
            _number(made.temperature),
        ),
        ("top-p", _number(generator.get("top_p")), _number(made.top_p)),
        ("top-k", _number(generator.get("top_k")), _number(made.top_k)),
        (
            "endpoint",
            generator.get("endpoint"),
            (machine.local.endpoint or DEFAULT_ENDPOINT) + "/v1/completions",
        ),
    )
    differs = [
        f"{name}: the canary has {then}, the plan has {now}"
        for name, then, now in pairs
        if then is not None and now not in (None, "") and str(then) != str(now)
    ]
    if not differs:
        return None
    said = "; ".join(differs) + "."
    if begun:
        return Action(
            "canary-differs",
            "the plan differs from the canary, and runs are made",
            "nobody",
            f"{said} The runs of a study are made with one generator. Set the plan "
            "back to the values of the canary, or write the change down as a "
            'deviation on the page "Coach" before a further run. Whether the runs go '
            "on with other values is a decision that the protocol record must name.",
            lead="Stop",
        )
    unit = plan.units[0] if plan and plan.units else ""
    return Action(
        "canary-differs",
        "run the canary again: the plan differs from the canary",
        "browser",
        f"{said} The canary shows what a run passes to the model server, so it is "
        "made with the values of the plan. Correct the plan if it is not what the "
        "protocol record names, then run the canary again.",
        "run the canary again",
        _step("local", canary="on", unit=unit),
    )


def _number(value: object) -> float | None:
    """A sampling value as a number, so that 20 and 20.0 are one value; None if open."""
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _recorded(generator: dict, protocol: str) -> str:
    """What the canary recorded, in words, for the block of the first run."""
    shown = (
        ("model", generator.get("model")),
        ("hash of the model file", generator.get("model_sha256")),
        ("context length", generator.get("context_length")),
        ("template", generator.get("template")),
        ("reasoning", _mode(generator.get("reasoning", "")) or None),
        ("temperature", generator.get("temperature")),
        ("top-p", generator.get("top_p")),
        ("top-k", generator.get("top_k")),
    )
    words = ", ".join(f"{name} {value}" for name, value in shown if value is not None)
    return (
        f"The canary recorded: {words}. Every run passes the same values. The "
        "interface compared the model, the hash, the context length, the template and "
        "the reasoning mode with [plan.generator] of regen/ui.toml and found no "
        "difference. A sampling value that the plan names (temperature, top-p, top-k) "
        "is compared in the same way and passed to every run. A sampling value that "
        "the plan leaves open is the default of babregen local, which the protocol "
        f"record {protocol} must name if it fixes another value."
    )


def _canary(plan: StudyPlan | None) -> Action:
    unit = plan.units[0] if plan and plan.units else ""
    return Action(
        "canary",
        "run the canary",
        "browser",
        "The canary shows that the model server answers as the plan says and that the "
        "model has no tool and no file. It judges no module and takes seconds. No run "
        "starts before a canary is completed.",
        "run the canary",
        _step("local", canary="on", unit=unit),
    )


STOP_WHY = {
    "model_mismatch": "The model server answered with another model than the plan "
    "names. Load the model of the protocol record alone, with its context length, and "
    "correct [plan.generator] of regen/ui.toml if it differs from the record.",
    "egress": "The run reached for the network, which the protocol forbids.",
    "internal": "The tool failed, not the model server and not the model.",
}
"""What a stop class says about its cause, for the block of the page."""


def _stopped(
    position: int, total: int, name: str, why: str, tries: int, allowed: int | None
) -> Action | None:
    """The block for a run that must not be tried again: a stop class, or the last try
    that the plan allows. The form of the step refuses the same, so the page offers no
    link to it."""
    if why in status.STOP_CLASSES:
        return Action(
            "stopped",
            f"run {position} of {total} was aborted with the class {why}",
            "nobody",
            f"{STOP_WHY[why]} This class is no reason for a second try: the run "
            f"directory {name} stays as it is and no further run starts. Write the "
            'cause down as a deviation on the page "Coach". Whether the runs go on is '
            "a decision that the protocol record must name.",
            lead="Stop",
            subject=name,
        )
    if allowed is not None and tries >= allowed:
        return Action(
            "stopped",
            f"run {position} of {total} used the {allowed} tries of the plan",
            "nobody",
            f"The last try, {name}, was aborted ({why}). The plan allows no further "
            "try of this unit and seed, so no run starts. Write down what happened "
            'as a deviation on the page "Coach". Whether the runs go on is a decision '
            "that the protocol record must name.",
            lead="Stop",
            subject=name,
        )
    return None


def _names_the_run(root: Path, study: str, name: str) -> str:
    """The id of a deviation of the study whose text names the run directory `name`;
    ``""`` if there is none or the file cannot be read."""
    try:
        data = tomllib.loads((root / study / "deviations.toml").read_text("utf-8"))
    except (OSError, ValueError):
        return ""
    for block in data.get("deviation", []):
        if isinstance(block, dict) and name in str(block.get("text", "")):
            return str(block.get("id", ""))
    return ""


END_RUNS = "end the runs here: score the completed runs again"
"""The button of a stopped study once a deviation names the run that stopped it."""


def _end_runs(
    action: Action, root: Path, study: str, facts: studyfacts.StudyFacts
) -> Action:
    """A stopped study may end its runs once a deviation names the run that stopped it:
    the completed runs are then scored again, and the report lists what is missing. The
    page decides nothing: the deviation is the person's, and so is the press."""
    if action.state != "stopped" or not action.subject:
        return action
    named = _names_the_run(root, study, action.subject)
    if not named:
        return replace(
            action,
            text=f"{action.text} Once a deviation names {action.subject}, this block "
            "offers to end the runs here.",
        )
    if not facts.verdicts or facts.closed:
        return action
    return replace(
        action,
        who="browser",
        text=f"{action.text} The deviation {named} names {action.subject}. The button "
        "ends the runs here: it scores the completed runs again, as the reproduction "
        "does, and starts no further run. babregen report lists the runs that are "
        "missing as deviations.",
        label=END_RUNS,
        href=_step("rescore"),
    )


def _run(
    spec: RegenSpec, plan: StudyPlan | None, facts: studyfacts.StudyFacts
) -> Action:
    rescore = (("rescore after the last run", _step("rescore")),)
    if plan is None or not plan.runs:
        return Action(
            "runs",
            "start a run",
            "browser",
            f"A run lets the model write the module of one unit with one seed. {NO_PLAN} "
            "After the last run of the protocol, score the runs again.",
            "start a run",
            _step("local"),
            also=rescore if facts.verdicts else (),
        )
    total = plan.planned
    for position, (unit, seed) in enumerate(plan.runs, 1):
        keys = [(name, str(seed)) for name in _names(spec, unit)]
        if any(key in facts.done for key in keys):
            continue
        tries = [
            t
            for key in keys
            for t in facts.tries.get(key, [])
            if studyfacts.AGAIN not in t[0]
        ]
        if tries:
            name, last = tries[-1]
            why = str(last.get("abort_class", "") or "no class is recorded")
            stopped = _stopped(position, total, name, why, len(tries), plan.tries)
            if stopped:
                return stopped
            return Action(
                "aborted",
                f"start run {position} of {total} again: {unit}, seed {seed}, "
                f"as try {len(tries) + 1}",
                "browser",
                f"The last try was aborted ({why}): the machine failed, not the model, "
                "so the run counts as no result and the same unit and seed are taken "
                "again.",
                f"start {unit}, seed {seed} again",
                _step("local", unit=unit, seed=seed),
            )
        return Action(
            "runs",
            f"start run {position} of {total}: {unit}, seed {seed}",
            "browser",
            "The form opens with this unit and seed and the attempts of the plan. One "
            "run takes minutes. Wait for its result before the next one.",
            f"start {unit}, seed {seed}",
            _step("local", unit=unit, seed=seed),
        )
    for position, (unit, seed) in enumerate(plan.repetitions, len(plan.runs) + 1):
        keys = [(name, str(seed)) for name in _names(spec, unit)]
        if any(key in facts.repeated for key in keys):
            continue
        again = [
            t
            for key in keys
            for t in facts.tries.get(key, [])
            if studyfacts.AGAIN in t[0]
        ]
        tries = len(again)
        if again:
            name, last = again[-1]
            why = str(last.get("abort_class", "") or "no class is recorded")
            stopped = _stopped(position, total, name, why, tries, plan.tries)
            if stopped:
                return stopped
        return Action(
            "repetition",
            f"start run {position} of {total}: the repetition of {unit}, seed {seed}"
            + (f", as try {tries + 1}" if tries else ""),
            "browser",
            REPEATS
            + (
                " The last try of the repetition was aborted, so it counts as no "
                "result and is taken again."
                if tries
                else ""
            ),
            f"repeat {unit}, seed {seed}",
            _step("local", unit=unit, seed=seed, again="on"),
        )
    return Action(  # every planned run is completed: the stage is left by the caller
        "runs", "score the runs again", "browser", "", "rescore", _step("rescore")
    )


def _prepare(root: Path, ui: UiConfig, holds: str, started: bool) -> Action:
    """The preparation of the gate: one press runs ``babregen gate prepare``, which starts
    the gate if it is not started, lets the proposer write the two proposals, draws the
    assignment and seals. It prints counts only, so the rater may press it. The press is
    a Stop that says what is missing, if the command of the role ``gate-propose`` cannot
    run: the file, the role, the model of the plan or the approval."""
    title = "prepare the gate again" if started else "prepare the gate"
    try:
        agents.command_of(root, agents.GATE_ROLE, {"model": _model(ui)})
    except agents.NotApproved as exc:
        # the sentence of the error says how to approve: stop the interface and start it
        # again, which a second terminal would not do
        return Action("gate-agent", title, "terminal", str(exc), lead="Stop")
    except ConfigurationError as exc:
        return Action("gate-agent", title, "terminal", str(exc), lead="Stop")
    now = (
        "The gate is started and not sealed: a step whose file exists is not repeated, "
        "so the press goes on where the last one stopped."
        if started
        else f"{holds.removeprefix('not started: ').capitalize()} of the study get a gate."
    )
    return Action(
        "gate-prepare",
        title,
        "browser",
        f"{now} One press starts the gate, lets the proposer of regen/agents.toml write the "
        "first proposals, draws the assignment, lets it write the second proposals and "
        "seals the gate. The log shows counts only, never a verdict or a reason, so you "
        "may press it and still rate. Do not open anything below gate/sealed/ before the "
        "last rating is taken in.",
        title,
        _step("gate-prepare"),
    )


def _review(
    kind: str,
    stage: status.Stage,
    reviews: tuple[status.ReviewDir, ...],
    study: str,
    root: Path,
    ui: UiConfig,
    spec: RegenSpec,
) -> Action:
    """The gate or the coding: its start, the rating of its stage, or the page of its
    directory."""
    mine = next((r for r in reviews if r.path == f"{study}/{kind}"), None)
    step = mine.raw.next_step if mine is not None and mine.raw is not None else ""
    if kind == "gate" and (mine is None or step in status.PREPARE_STEPS):
        return _prepare(root, ui, stage.holds, mine is not None)
    if mine is None:
        return Action(
            "coding-start",
            "start the coding of the rejected runs",
            "browser",
            f"{stage.holds.removeprefix('not started: ').capitalize()} of the study "
            "get a coding: you say for each why it was rejected, before you see what "
            "an agent proposes. A control is no run and is not coded here.",
            "start the coding",
            _step("coding-start"),
        )
    st = mine.raw
    stage_now = next_stage(spec, mine) if st is not None else ""
    if (
        st is not None
        and stage_now
        and st.next_step in ("page", "intake")
        and not st.blocked
    ):
        label = rate_label(mine, stage_now)
        building = st.next_step == "page"
        return Action(
            kind,
            label[:1].lower() + label[1:],
            "browser",
            (
                "The button builds the page of this stage from the records, and the result "
                "leads to it. "
                if building
                else "The page of this stage is built and waits for the answers. "
            )
            + "The directory page says, before the page is opened, what submitting the "
            "answers does.",
            label,
            f"/review/{mine.id}/",
            post=f"/review/{mine.id}/page" if building else "",
        )
    return Action(
        kind,
        f"the {kind}: {mine.next}",
        "browser",
        f"The {kind} is at the stage {mine.stage}. The page of its directory has the "
        "button of each step and says who acts.",
        f"open the {kind}",
        f"/review/{mine.id}/",
    )


FREEZE_HREF = "/#freeze"
"""The block of the freeze on the setup page."""


def freeze_action(root: Path) -> Action | None:
    """The action "Freeze the study", while the project has the templates of a study and no
    tag is on the commit that added the record of the template; ``None`` otherwise.

    The action links to the block of the setup page, whose one press does the freeze.
    """
    if not freeze.templates_present(root):
        return None
    try:
        template = freeze.read_template(root)
    except ConfigurationError:
        return None
    if freeze.record_tags(root, template.id)[0]:
        return None
    return Action(
        "freeze",
        "Freeze the study",
        "browser",
        f"The protocol of the study is frozen before its first run: the record "
        f"{template.id} and the plan are written from the templates, the records are "
        f"checked, and one commit and the tag {template.tag} fix them. The setup page shows "
        "the whole record and the one press that does it, and nothing is written before "
        "the press.",
        "open the freeze on the setup page",
        FREEZE_HREF,
    )


def changed_files(root: Path, study: str, inside: str | None = None) -> int:
    """How many files of the machine part of the study are not committed; ``0`` if git
    cannot say. `inside` is the path of the project inside its repository, if known."""
    try:
        return len(studyfacts.study_changes(root, study, inside))
    except ConfigurationError:
        return 0


def next_action(
    root: Path,
    spec: RegenSpec,
    ui: UiConfig,
    machine: MachineConfig,
    found: studyfacts.Results,
    reviews: tuple[status.ReviewDir, ...] = (),
    changed: int = 0,
    running: Job | None = None,
    stages: tuple[status.Stage, ...] | None = None,
) -> Action:
    """The next action of the study that ``regen/ui.toml`` names.

    Args:
        root: The project root.
        spec: The records of the project.
        ui: The tracked file of the interface; `ui.study_dir` names the study and
            `ui.plan.generator` the generator of the runs.
        machine: The settings of this machine: its endpoint.
        found: What lies below ``regen/runs/`` (`studyfacts.find_results` for the study).
        reviews: The gate and coding directories with their status.
        changed: How many files of the machine part are not committed.
        running: The job that runs, if one does.
        stages: The stages of the study if the caller has them (`status.study_stages`);
            made here otherwise.

    Returns:
        Action: What to do now. There is always exactly one.
    """
    study, plan = ui.study_dir, ui.plan
    if running is not None:
        return Action(
            "running",
            running.title,
            "wait",
            "One long step runs at a time. Its page shows the log and reloads itself. "
            "Cancel stops the step, and a run that is stopped is recorded as aborted.",
            "open the page of the step",
            f"/jobs/{running.id}",
            lead="Running",
        )
    if (frozen := freeze_action(root)) is not None:
        return frozen
    facts = studyfacts.study_facts(found, study, root, plan)
    gaps = status.study_gaps(found, study, facts, plan)
    unreadable = [gap for gap in gaps if "cannot be read" in gap]
    if unreadable:
        return Action(
            "unreadable",
            "a record of the study cannot be read",
            "terminal",
            f"{unreadable[0].capitalize()}. Correct or remove the file, say in the "
            "protocol what happened, and load this page again.",
            lead="Stop",
        )
    if facts.wrong:
        return Action(
            "control-wrong",
            f"the control {facts.wrong[0]}",
            "nobody",
            "A control whose verdict is known gave another one, so the judge or the "
            "evaluations do not do what the study assumes. No run starts before this "
            "is understood. Find the cause, and say in the protocol what happened "
            "before a result is removed.",
            lead="Stop",
        )
    wanted = _setup(root, study, plan, facts)
    if wanted is not None:
        return wanted
    if differs := setup_hash_gap(root, study, plan):
        return Action(
            "setup-hash",
            "the hash of the setup differs from the plan",
            "terminal",
            differs,
            lead="Stop",
        )
    if stages is None:
        stages = status.study_stages(found, study, reviews, changed, plan, root)
    upcoming = next((s for s in stages if s.next), None)
    machine_part = ("controls", "mutation analysis", "canary", "runs", "reproduction")
    if upcoming is not None and upcoming.name in machine_part:
        waits = (
            _generator(root, ui, spec) if upcoming.name in ("canary", "runs") else None
        )
        if waits is not None:
            return waits
    if upcoming is None:
        if gaps:
            return Action(
                "gaps",
                "the study is not whole",
                "browser",
                "No stage brings what is missing: "
                + "; ".join(gaps)
                + ". babregen report lists this as deviations. Say in the protocol "
                "what happened, then write the report.",
                "write the report",
                _step("report"),
                lead="Stop",
            )
        written = (
            f" {study}/REPORT.md is written. Its job has the button that commits it. "
            "A new press writes the report again, in the place of this one."
            if (root / study / "REPORT.md").is_file()
            else ""
        )
        return Action(
            "done",
            "every stage of the study is done",
            "browser",
            "Write the report. It reads the study directory and writes nothing into "
            f"it but {study}/REPORT.md and {study}/REPORT.html.{written}",
            "write the report",
            _step("report"),
            lead="Done",
        )
    if upcoming.name == "controls":
        return _control(root, study, plan, facts)
    if upcoming.name == "mutation analysis":
        return _mutation(spec, plan, facts)
    if upcoming.name == "canary":
        return _canary(plan)
    if upcoming.name == "runs":
        generator = _last_canary(root, study)
        begun = bool(facts.verdicts or facts.tries)
        differs = _against_canary(machine, generator, plan, begun)
        if differs is not None:
            return differs
        action = _end_runs(_run(spec, plan, facts), root, study, facts)
        if generator and not begun and action.state == "runs":
            action = replace(
                action, text=f"{action.text} {_recorded(generator, ui.protocol)}"
            )
        return action
    if upcoming.name == "reproduction":
        left = len(facts.verdicts) - len(facts.kept)
        return Action(
            "reproduction",
            (
                f"score the {html.counted(left, 'run')} again that have no copy yet"
                if facts.kept
                else "score every final candidate again"
            ),
            "browser",
            "The step judges the final candidate of every run a second time and keeps "
            "the copies below rescore/. It calls no model. A copy that differs from its "
            "run is a deviation. After this step the machine part takes no new result.",
            "rescore the runs",
            _step("rescore"),
            # a plan that names its repetitions has led to each of them already
            also=() if facts.begun or (plan and plan.repetitions) else (REPETITION,),
        )
    if upcoming.name == "commit of the machine part":
        leak = _home(study, root)
        if leak is not None:
            return leak
        return Action(
            "commit",
            f"commit the machine part, {changed} file{'' if changed == 1 else 's'}",
            "browser",
            "This is the one commit of the controls, the mutation reports, the canary, "
            "the runs and their copies. Run the check of the records first: it must "
            "find no error. The page of the commit lists every file before the press.",
            "commit the machine part",
            "/study/commit",
            also=(("check the records first", _step("check")),),
        )
    return _review(upcoming.name, upcoming, reviews, study, root, ui, spec)
