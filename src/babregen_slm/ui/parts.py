# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The eight parts of a study and the steps of each.

A person does a study in parts, and one press does a part: the page Study offers the press of
the current part, and the server takes the steps of that part one after the other. This module
is the fixed table that says which part a state of the guide belongs to, which steps a part
has, and the sentence that names what its press does, with the commit and the push that it ends
with. It decides nothing about a study: `babregen_slm.ui.guide` does, and
`babregen_slm.ui.state` asks this table which part the next action belongs to.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "CALIBRATE",
    "CHANGE",
    "CODING",
    "GATE",
    "GATE_STEPS",
    "KINDS",
    "PARTS",
    "PREPARE",
    "REPORT",
    "REPRODUCE",
    "RUN",
    "Part",
    "Step",
    "coding_step",
    "fill",
    "part_of",
    "sentence",
    "step",
    "step_of",
    "table",
]

KINDS = ("run", "git", "agent", "call")
"""How a step runs: ``run`` is a subprocess that the server starts (babregen, or the test
suite), ``git`` is git that the server runs, ``agent`` is the command of a role of
``regen/agents.toml``, and ``call`` is no subprocess: the server does the work in its own
process, and the words of the step are a plain description."""

PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")
"""A named place in the words of a command: ``{study}``, ``{unit}``."""


@dataclass(frozen=True)
class Step:
    """One step of a part, and the command that it runs.

    The words of a command are the argument list that the server runs, without the
    interpreter prefix of babregen (``python -m babregen --root ROOT``), which `babregen`
    stands for. A word holds named places such as ``{study}``. A word that is only a place
    takes a list of words (``{files}``). A word in brackets, such as ``[--seed {seed}]``, is
    left out if one of its places has no value. `fill` does this.

    Attributes:
        key (str): The key of the step in its part.
        title (str): What the step does, in words.
        commands (tuple[tuple[str, ...], ...]): The commands in the order in which the step
            runs them. Git commands that only read (``rev-parse``, ``log``) and the checks
            after a commit or a push are not listed. For a step of kind ``call`` there is one
            command of one word, the description.
        kind (str): One of `KINDS`.
    """

    key: str
    title: str
    commands: tuple[tuple[str, ...], ...]
    kind: str = "run"

    def __post_init__(self) -> None:
        if self.kind not in KINDS or not self.commands or not all(self.commands):
            raise ValueError(
                f"the step {self.key!r} needs a kind of KINDS and a command"
            )

    @property
    def command(self) -> str:
        """The commands as one text: the words of each joined by a blank, a word that holds
        a blank in single quotes, the commands joined by `` then ``. For a step of kind
        ``call`` the description."""
        if self.kind == "call":
            return " ".join(self.commands[0])
        return " then ".join(
            " ".join(f"'{w}'" if " " in w else w for w in words)
            for words in self.commands
        )


def _commit(message: str) -> tuple[tuple[str, ...], ...]:
    """The two git commands that commit the files `{files}` and nothing else."""
    return (
        ("git", "--literal-pathspecs", "add", "--", "{files}"),
        (
            "git",
            "--literal-pathspecs",
            "commit",
            "--only",
            "-m",
            message,
            "--",
            "{files}",
        ),
    )


_PUSH = (("git", "push", "--", "{remote}", "{head}:{ref}"),)
_LOCAL = (
    "babregen", "run", "{unit}", "{generator}", "--protocol", "{protocol}",
    "--endpoint", "{endpoint}", "[--attempts {attempts}]", "[--seed {seed}]",
)  # fmt: skip
_AGENT = (("{agent_command}",),)


@dataclass(frozen=True)
class Part:
    """One part of a study.

    Attributes:
        name (str): The label of its press, such as ``Prepare``.
        steps (tuple[Step, ...]): The steps in order, each with its key, its title and
            the command that it runs.
        says (str): What the press does, one sentence with the fields of `sentence`.
        fresh (int): How many of its first steps may be open while the part has not begun:
            from the step with this index on, the press reads "Continue".
        goes_on (tuple[tuple[tuple[str, ...], str], ...]): What a press does once the part
            has begun, for the keys that it applies to: a key is the step that is open, or
            for the part Run the state ``aborted``. The text has the fields of `sentence`
            and, for the part Gate, ``stage``.
    """

    name: str
    steps: tuple[Step, ...]
    says: str
    fresh: int = 1
    goes_on: tuple[tuple[tuple[str, ...], str], ...] = ()

    @property
    def keys(self) -> list[str]:
        """The keys of the steps in order."""
        return [one.key for one in self.steps]

    def title_of(self, key: str) -> str:
        """The title of the step `key`; ``""`` if the part has none of this key."""
        return next((one.title for one in self.steps if one.key == key), "")


PARTS = (
    Part(
        "Prepare",
        (
            Step(
                "pytest",
                "run the tests and write pytest.log",
                (("uv", "run", "pytest", "-q", "-p", "no:cacheprovider"),),
            ),
            Step(
                "model",
                "hash the model file and write model-sha256.txt",
                (
                    (
                        "the server hashes the model file with SHA-256 and writes model-sha256.txt",
                    ),
                ),
                "call",
            ),
        ),
        "runs the test suite with {tests} and writes pytest.log, hashes the model file and "
        "writes model-sha256.txt, and compares the hash with the hash of the plan. Nothing is "
        "committed: the files go into the commit of the reproduction.",
    ),
    Part(
        "Calibrate",
        (
            Step(
                "candidates",
                "write the candidates of the controls",
                (("the server writes the candidate files of the controls",),),
                "call",
            ),
            Step(
                "controls",
                "score the controls",
                (
                    (
                        "babregen",
                        "score",
                        "{unit}",
                        "{candidate}",
                        "--base",
                        "{base}",
                        "--out",
                        "{study}/controls/{control}",
                    ),
                ),
            ),
            Step(
                "mutation",
                "run the mutation analysis",
                (
                    (
                        "babregen",
                        "mutate",
                        "{unit}",
                        "--out",
                        "{study}/mutation/{stem}.toml",
                        "[--max {max}]",
                        "[--timeout {timeout}]",
                    ),
                ),
            ),
            Step(
                "canary",
                "run the canary",
                ((*_LOCAL, "--canary", "--out", "{study}/canary"),),
            ),
        ),
        "writes and scores the {controls}, runs the mutation analysis of the "
        "{units} and runs the canary. It stops at a control whose verdict is not the "
        "expected one. Nothing is committed.",
        fresh=2,
    ),
    Part(
        "Run",
        (
            Step(
                "runs",
                "run the runs of the plan",
                ((*_LOCAL, "--out", "{study}/{stem}-seed{seed}-try{k}"),),
            ),
        ),
        "starts the {runs} of the plan one after the other and counts them. It stops at "
        "the first run that does not complete. Nothing is committed.",
        goes_on=(
            (
                ("aborted",),
                (
                    "runs this seed again as a new attempt and then the runs that are left. "
                    "The aborted attempt stays in the records and is counted as aborted."
                ),
            ),
        ),
    ),
    Part(
        "Reproduce",
        (
            Step(
                "rescore",
                "score every final candidate again",
                (("babregen", "rescore", "{study}", "--out", "{study}/rescore"),),
            ),
            Step(
                "home",
                "replace the home directory in the logs",
                (("the server replaces the home directory in the logs of the study",),),
                "call",
            ),
            Step(
                "check",
                "check the records strictly",
                (("the server checks the records as babregen check --strict does",),),
                "call",
            ),
            Step(
                "commit",
                "commit the machine part",
                _commit(
                    "chore(regen): record the controls, the mutation analysis and the "
                    "runs of the study"
                ),
                "git",
            ),
            Step("push", "push the commit", _PUSH, "git"),
        ),
        "scores every final candidate again, replaces the home directory in the logs, "
        "checks the records strictly, commits the {files} of the machine part on "
        "{branch} and pushes to {upstream}.",
    ),
    Part(
        "Gate",
        (
            Step(
                "prepare",
                "prepare the gate",
                (
                    (
                        "babregen",
                        "gate",
                        "prepare",
                        "{study}/gate",
                        "{reports}",
                        "--",
                        "{proposer}",
                    ),
                ),
            ),
            Step("seal", "commit the seal", _commit("{message}"), "git"),
            Step("push", "push the seal", _PUSH, "git"),
            Step(
                "page",
                "build the blind page",
                (("the server builds the blind page of the gate from the records",),),
                "call",
            ),
        ),
        "prepares the gate with the proposer, commits the seal on {branch}, pushes to "
        "{upstream} and builds the blind page. It stops where the rating is yours.",
        goes_on=(
            (
                ("seal",),
                (
                    "commits the seal on {branch}, pushes to {upstream} and builds the page "
                    "of {stage}. It stops where the rating is yours."
                ),
            ),
            (
                ("push",),
                (
                    "pushes the seal to {upstream} and builds the page of {stage}. It stops "
                    "where the rating is yours."
                ),
            ),
            (
                ("page",),
                "builds the page of {stage}. It stops where the rating is yours.",
            ),
        ),
    ),
    Part(
        "Coding",
        (
            Step(
                "start",
                "start the coding",
                (
                    (
                        "the server starts the coding of the rejected runs, as babregen coding start does",
                    ),
                ),
                "call",
            ),
            Step(
                "own",
                "build the page of your own answers",
                (("the server builds the page of your own answers from the records",),),
                "call",
            ),
            Step(
                "propose",
                "let the proposing agent write the proposals",
                _AGENT,
                "agent",
            ),
            Step("review", "let the checking agent review them", _AGENT, "agent"),
            Step(
                "check",
                "check every quotation",
                (
                    (
                        "the server compares every quotation with its file, as babregen coding check does",
                    ),
                ),
                "call",
            ),
            Step(
                "final",
                "build the page of the final answers",
                (
                    (
                        "the server builds the page of the final answers from the records",
                    ),
                ),
                "call",
            ),
        ),
        "starts the coding of the rejected runs and builds the page of your own answers, "
        "where the press stops: the answers are yours, and no proposal exists yet. Once "
        "they are committed, a new press lets the agents of regen/agents.toml write and "
        "check the proposals, checks every quotation and builds the page of the final "
        "answers. Submitting a page takes its answers in, commits them on {branch} as "
        "'coding: own answers' or 'coding: final answers' and pushes to {upstream}.",
        goes_on=(
            (
                ("own",),
                (
                    "builds the page of your own answers, where the press stops: the answers "
                    "are yours, and no proposal exists yet."
                ),
            ),
            (
                ("propose", "review", "check", "final"),
                (
                    "lets the agents of regen/agents.toml write and check the proposals, "
                    "checks every quotation, and builds the page of the final answers. It "
                    "stops where the answers are yours."
                ),
            ),
        ),
    ),
    Part(
        "Report",
        (
            Step(
                "report",
                "write the report with its figures",
                (
                    (
                        "babregen",
                        "report",
                        "{study}",
                        "--html",
                        "--figures",
                        "{study}/figures",
                    ),
                ),
            ),
            Step(
                "commit",
                "commit the report",
                _commit("docs(study): write the report of the study"),
                "git",
            ),
            Step("push", "push the commit", _PUSH, "git"),
        ),
        "writes the report with its figures, commits the report files on {branch} and "
        "pushes to {upstream}.",
    ),
    Part(
        "Change",
        (
            Step(
                "apply",
                "make the change from its patch and commit it",
                (
                    ("git", "apply", "templates/study/changes/{change}.patch"),
                    *_commit(
                        "study: the change {change}, from "
                        "templates/study/changes/{change}.patch"
                    ),
                ),
                "git",
            ),
            Step(
                "stale",
                "store what babregen stale names after the change",
                (("babregen", "stale", "--order", "--format", "json"),),
            ),
            Step(
                "runs",
                "regenerate every unit that it names",
                ((*_LOCAL, "--out", "{study}/change/{change}/{stem}"),),
            ),
            Step(
                "home",
                "replace the home directory in the files of the change",
                (
                    (
                        "the server replaces the home directory in the files of the change",
                    ),
                ),
                "call",
            ),
            Step(
                "commit",
                "commit the folder of the change",
                _commit(
                    "study: change {change}, what was stale and the regenerated units"
                ),
                "git",
            ),
            Step("push", "push the commit", _PUSH, "git"),
            Step(
                "report",
                "write the report again",
                (
                    (
                        "babregen",
                        "report",
                        "{study}",
                        "--html",
                        "--figures",
                        "{study}/figures",
                    ),
                ),
            ),
            Step(
                "report-commit",
                "commit the report",
                _commit("docs(study): write the report of the study"),
                "git",
            ),
            Step("report-push", "push the commit", _PUSH, "git"),
        ),
        "takes the change {change} ({position} of {total}), which you made and committed: "
        "it stores what babregen stale names in {study}/change/{change}/stale.json, "
        "regenerates every unit that it names once with seed {seed}, commits the folder "
        "of the change on {branch} and pushes to {upstream}. It stops where the next "
        "change is yours. After the last change it writes the report again and commits "
        "it.",
        goes_on=(
            (
                ("apply",),
                (
                    "makes the change {change} ({position} of {total}) from its patch "
                    "templates/study/changes/{change}.patch and commits it. It then "
                    "stores what babregen stale names in "
                    "{study}/change/{change}/stale.json, regenerates every unit that it "
                    "names once with seed {seed}, commits the folder of the change on "
                    "{branch} and pushes to {upstream}. It goes on with every later "
                    "change that has a patch and stops where a change is yours. After "
                    "the last change it writes the report again and commits it."
                ),
            ),
            (
                ("runs", "home", "commit", "push"),
                (
                    "goes on with the change {change} ({position} of {total}): it "
                    "regenerates every unit that babregen stale named and has no run yet, "
                    "once with seed {seed}, commits the folder of the change on {branch} "
                    "and pushes to {upstream}. It stops where the next change is yours."
                ),
            ),
            (
                ("report", "report-commit", "report-push"),
                (
                    "writes the report of the study again, now with what babregen stale "
                    "named after each change, commits the report files on {branch} and "
                    "pushes to {upstream}."
                ),
            ),
        ),
        fresh=2,  # a change begins with its patch, or with the question to babregen stale
    ),
)
"""The parts of a study in order. The freeze comes before the first and is done on the setup
page. The part Change exists only if the plan names changes after the runs."""


def _index(name: str) -> int:
    return next(i for i, part in enumerate(PARTS) if part.name == name)


PREPARE = _index("Prepare")
"""The index in `PARTS` of the part Prepare; every part is found by its name, so that no other
module counts."""

CALIBRATE = _index("Calibrate")
"""The index of the part Calibrate."""

RUN = _index("Run")
"""The index of the part Run."""

REPRODUCE = _index("Reproduce")
"""The index of the part Reproduce."""

GATE = _index("Gate")
"""The index of the part Gate."""

CODING = _index("Coding")
"""The index of the part Coding."""

REPORT = _index("Report")
"""The index of the part Report, the last part of a study whose plan names no change."""

CHANGE = _index("Change")
"""The index of the part Change: the changes after the runs that the plan names. A state of
the guide never names it. `babregen_slm.ui.state` enters it once the report is published."""

_OF_STATE = {
    "setup": PREPARE,
    "setup-hash": PREPARE,
    "control-wrong": CALIBRATE,
    "done": REPORT,
    "gaps": REPORT,
}
_OF_STAGE = {
    "controls": CALIBRATE,
    "mutation analysis": CALIBRATE,
    "canary": CALIBRATE,
    "runs": RUN,
    "reproduction": REPRODUCE,
    "commit of the machine part": REPRODUCE,
    "gate": GATE,
    "coding": CODING,
}

_STEP_OF_STATE = {
    "candidate": "candidates",
    "controls": "controls",
    "mutation": "mutation",
    "canary": "canary",
    "canary-differs": "canary",
    "reproduction": "rescore",
    "home": "home",
    "commit": "commit",
    "gate-prepare": "prepare",
    "coding-start": "start",
    "done": "report",
    "gaps": "report",
}


GATE_STEPS = {
    "commit-seal": "seal",
    "push-seal": "push",
    "page": "page",
    "intake": "page",
}
"""The step of the part Gate that each next step of a gate directory is."""


def coding_step(stage: str, next_step: str) -> str:
    """The key of the step of the part Coding that a coding directory is in: the stage of
    `babregen.review.coding.status` and its next step.

    Until the own answers are committed the directory is in the step ``own``; after that
    the proposals decide: ``propose`` while none is written, ``check`` while they do not
    pass, and ``final`` from the page of the final answers on.
    """
    if stage in ("started", "own-page", "own-taken"):
        return "own"
    return {"propose": "propose", "check": "check"}.get(next_step, "final")


def part_of(state: str, stage: str, pushing: bool = False) -> int:
    """The index of the part that the next action belongs to; ``-1`` before the first part
    (the freeze) and for a state that no part owns.

    Args:
        state: The state of the action of the guide.
        stage: The name of the stage that is next (`babregen_slm.ui.status.Stage`); ``""`` if
            none is.
        pushing: Whether the commit of the machine part is made and not pushed: the
            reproduction ends with its push, so it is the part until the upstream holds it.
    """
    if state == "freeze":
        return -1
    if state in _OF_STATE:
        return _OF_STATE[state]
    index = _OF_STAGE.get(stage, REPORT if not stage else -1)
    return REPRODUCE if pushing and index > REPRODUCE else index


def step_of(state: str, missing: tuple[str, ...] = ()) -> str:
    """The key of the step of its part that the state of the guide is, ``""`` if none.
    `missing` are the files of the setup that are not there."""
    if state in ("setup", "setup-hash"):
        return "pytest" if "pytest.log" in missing else "model"
    if state in ("runs", "aborted", "repetition", "stopped"):
        return "runs"
    return _STEP_OF_STATE.get(state, "")


def sentence(index: int, key: str = "", **fields: object) -> str:
    """What the press of the part `index` does, as one sentence that begins with the name
    of the part. `fields` fill the counts and the names that the sentence holds: ``controls``,
    ``units``, ``runs``, ``files``, ``branch``, ``upstream``, ``stage`` (the stage of a gate
    that is built next), ``tests`` (the command of the test suite, for the part Prepare) and,
    for the part Change, ``change``, ``position``, ``total``, ``seed`` and ``study``.

    With `key`, the step that is open or the state ``aborted``, a part that has begun says
    what the press does from there (`Part.goes_on`), and the whole text of the part otherwise.
    """
    part = PARTS[index]
    says = next((text for keys, text in part.goes_on if key in keys), part.says)
    if not fields.get("upstream"):
        says = says.replace(
            "pushes to {upstream}", "does not push because {branch} has no upstream"
        )
    return f"{part.name}: {says.format(**fields)}"


def step(part: str, key: str) -> Step:
    """The step `key` of the part named `part`, such as ``step("Report", "report")``.

    Raises:
        KeyError: If the part has no such step.
    """
    found = next((p for p in PARTS if p.name == part), None)
    for one in found.steps if found is not None else ():
        if one.key == key:
            return one
    raise KeyError(f"no step {key!r} in the part {part!r}")


def fill(words: tuple[str, ...], **fields: object) -> tuple[str, ...]:
    """The words of a command with its named places filled.

    A word that is only a place, such as ``{files}``, takes a list or tuple of words in
    its place. A word in brackets, such as ``[--seed {seed}]``, becomes the words inside if
    every place in it has a value that is not empty, and nothing otherwise. Any other word
    has its places replaced by the text of the value.

    Args:
        words: The words of a command, as in `Step.commands`.
        **fields: The value of each place.

    Raises:
        KeyError: Naming the place that has no value.
    """
    out: list[str] = []
    for word in words:
        if word.startswith("[") and word.endswith("]"):
            names = PLACEHOLDER.findall(word)
            if all(fields.get(name) not in (None, "", ()) for name in names):
                out.extend(fill(tuple(word[1:-1].split(" ")), **fields))
        elif (alone := PLACEHOLDER.fullmatch(word)) and isinstance(
            listed := fields.get(alone.group(1)), (list, tuple)
        ):
            out.extend(str(x) for x in listed)
        else:
            out.append(PLACEHOLDER.sub(lambda m: str(fields[m.group(1)]), word))
    return tuple(out)


def table() -> list[dict[str, str]]:
    """One row for every step of every part, in the order of the study.

    Returns:
        list[dict[str, str]]: The rows with the keys ``part``, ``step`` (the key),
        ``title``, ``kind`` and ``command`` (`Step.command`, the places written as they
        stand in the words). Nothing is started: the rows are read from `PARTS`.
    """
    return [
        {
            "part": part.name,
            "step": one.key,
            "title": one.title,
            "kind": one.kind,
            "command": one.command,
        }
        for part in PARTS
        for one in part.steps
    ]
