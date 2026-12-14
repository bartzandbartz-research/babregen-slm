# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The seven parts of a study and the steps of each.

A person does a study in parts, and one press does a part: the page Study offers the press of
the current part, and the server takes the steps of that part one after the other. This module
is the fixed table that says which part a state of the guide belongs to, which steps a part
has, and the sentence that names what its press does, with the commit and the push that it ends
with. It decides nothing about a study: `babregen_slm.ui.guide` does, and
`babregen_slm.ui.state` asks this table which part the next action belongs to.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = [
    "CALIBRATE",
    "CODING",
    "GATE",
    "GATE_STEPS",
    "PARTS",
    "PREPARE",
    "REPORT",
    "REPRODUCE",
    "RUN",
    "Part",
    "coding_step",
    "part_of",
    "sentence",
    "step_of",
]


@dataclass(frozen=True)
class Part:
    """One part of a study.

    Attributes:
        name (str): The label of its press, such as ``Prepare``.
        steps (tuple[tuple[str, str], ...]): The steps in order, as key and title.
        says (str): What the press does, one sentence with the fields of `sentence`.
        fresh (int): How many of its first steps may be open while the part has not begun:
            from the step with this index on, the press reads "Continue".
        goes_on (tuple[tuple[tuple[str, ...], str], ...]): What a press does once the part
            has begun, for the keys that it applies to: a key is the step that is open, or
            for the part Run the state ``aborted``. The text has the fields of `sentence`
            and, for the part Gate, ``stage``.
    """

    name: str
    steps: tuple[tuple[str, str], ...]
    says: str
    fresh: int = 1
    goes_on: tuple[tuple[tuple[str, ...], str], ...] = ()


PARTS = (
    Part(
        "Prepare",
        (
            ("pytest", "run the tests and write pytest.log"),
            ("model", "hash the model file and write model-sha256.txt"),
        ),
        "runs the test suite with {tests} and writes pytest.log, hashes the model file and "
        "writes model-sha256.txt, and compares the hash with the hash of the plan. Nothing is "
        "committed: the files go into the commit of the reproduction.",
    ),
    Part(
        "Calibrate",
        (
            ("candidates", "write the candidates of the controls"),
            ("controls", "score the controls"),
            ("mutation", "run the mutation analysis"),
            ("canary", "run the canary"),
        ),
        "writes and scores the {controls}, runs the mutation analysis of the "
        "{units} and runs the canary. It stops at a control whose verdict is not the "
        "expected one. Nothing is committed.",
        fresh=2,
    ),
    Part(
        "Run",
        (("runs", "run the runs of the plan"),),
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
            ("rescore", "score every final candidate again"),
            ("home", "replace the home directory in the logs"),
            ("check", "check the records strictly"),
            ("commit", "commit the machine part"),
            ("push", "push the commit"),
        ),
        "scores every final candidate again, replaces the home directory in the logs, "
        "checks the records strictly, commits the {files} of the machine part on "
        "{branch} and pushes to {upstream}.",
    ),
    Part(
        "Gate",
        (
            ("prepare", "prepare the gate"),
            ("seal", "commit the seal"),
            ("push", "push the seal"),
            ("page", "build the blind page"),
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
            ("start", "start the coding"),
            ("own", "build the page of your own answers"),
            ("propose", "let the proposing agent write the proposals"),
            ("review", "let the checking agent review them"),
            ("check", "check every quotation"),
            ("final", "build the page of the final answers"),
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
            ("report", "write the report with its figures"),
            ("commit", "commit the report"),
            ("push", "push the commit"),
        ),
        "writes the report with its figures, commits the report files on {branch} and "
        "pushes to {upstream}.",
    ),
)
"""The parts of a study in order. The freeze comes before the first and is done on the setup
page."""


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
"""The index of the last part, Report."""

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
    that is built next) and ``tests`` (the command of the test suite, for the part Prepare).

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
