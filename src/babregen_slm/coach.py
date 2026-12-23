# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The coach: a small local language model that explains the next action of a study.

The coach runs no command, chooses no option and writes no file. It is told the
`Situation` of the study, which is the text of the page "Study" of the interface, excerpts
of the documentation of babregen and babregen-slm (`babregen_slm.corpus`, a fixed file of
package data that holds no study data), and one question or one piece of output that the
person gives it. It answers from a fixed list of known failures (`TROUBLE_KB`) when the
model cannot be asked.

The blinding of a gate rests on what the coach is given, not on a filter of words. A
`Situation` is built from the status functions of babregen, which open nothing below
``sealed/``, and the coach opens no file. While a gate or a coding is blinded, or a
step runs, command output is not passed to the model: `SlmCoach.diagnose` then answers from
the fixed list alone. `SlmCoach.ask` then searches no excerpt either.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from babregen_slm.corpus import Chunk, search
from babregen_slm.lmstudio import (
    DEFAULT_CONTEXT_LENGTH,
    EXCERPT_MARK,
    ChatReply,
    LmStudioClient,
    LmStudioError,
)

__all__ = [
    "ANSWER_TOKENS",
    "CHARS_PER_TOKEN",
    "CONTEXT_TOKENS",
    "EXCERPT_CHARS",
    "FRAME",
    "PROMPT_CHARS",
    "SYSTEM_PROMPT",
    "TROUBLE_KB",
    "Answer",
    "DeviationDraft",
    "Situation",
    "SlmCoach",
    "TroubleRule",
    "compose",
    "match_deterministic_kb",
    "sources_line",
]

SYSTEM_PROMPT = """\
You are a concise, accurate local assistant that guides a person through a study with the
command line tool babregen.

Rules:
1. You run no command and edit no file. The checks of babregen decide, not you.
2. You know nothing of the sealed proposals of a gate or a coding and do not guess at them.
3. Answer in under 180 words, concretely, and only from the study state, the known
   failures and the excerpts of the documentation that you are given. Do not invent
   options of a command.
4. If the excerpts do not answer the question, say "I do not know" and say what is
   missing. Do not fill the gap from memory.
5. Name the page or the command that you took the answer from.
6. For an error, state the likely cause and the exact safe step that recovers from it.
"""

CONTEXT_TOKENS = 8192
"""The context of the model that the coach is made for, in tokens."""

CHARS_PER_TOKEN = 3
"""How many characters one token is assumed to hold. English prose has about four, and a
command line, a path or a table has fewer, so three leaves a margin. No tokenizer is
used: the budget is counted in characters."""

ANSWER_TOKENS = 768
"""The room kept free for the answer, in tokens: the ``max_tokens`` of the model call."""

TEMPLATE_TOKENS = 256
"""The room kept free for the chat template and the marks of the roles, in tokens."""

PROMPT_CHARS = (CONTEXT_TOKENS - ANSWER_TOKENS - TEMPLATE_TOKENS) * CHARS_PER_TOKEN
"""The characters of the system text and the prompt together: 21504."""

EXCERPT_CHARS = 6000
"""The most characters of the excerpts, about five chunks: more than that drowns a small
model. Less is used if the situation and the question leave less room."""

FRAME = 120
"""The characters of the headings that `compose` adds around the parts of the prompt."""

MAX_OUTPUT = 2500
"""How many characters of command output the model is given, counted from the end."""


@dataclass(frozen=True)
class Situation:
    """What the coach is told about a study: the words of the page "Study".

    Attributes:
        project (str): The name of the project directory.
        study (str): The study directory below the project root; ``""`` without a study.
        protocol (str): The id of the protocol record.
        lead (str): The lead of the next action, such as ``Next`` or ``Stop``.
        title (str): What to do next.
        who (str): Who does it, in the words of the page.
        text (str): Why, and what is expected.
        command (str): The command line of the action; ``""`` if it has none.
        blinded (bool): Whether the answers of a gate or of a coding of the project are not
            yet taken in.
        busy (bool): Whether a step runs, which may hold the model server.
        blinded_by (tuple[str, ...]): What is blinded, ``gate`` and ``coding``; read only
            if `blinded` is set.
        finished (bool | None): Whether the study is finished; ``None`` without a study.
        upstream (str | None): The upstream of the branch, ``""`` if the branch has none;
            ``None`` if the coach is not told.
    """

    project: str = ""
    study: str = ""
    protocol: str = ""
    lead: str = "Next"
    title: str = ""
    who: str = ""
    text: str = ""
    command: str = ""
    blinded: bool = False
    busy: bool = False
    blinded_by: tuple[str, ...] = ("gate",)
    finished: bool | None = None
    upstream: str | None = None

    @property
    def what(self) -> str:
        """What is blinded, in words: ``a gate``, ``a coding`` or ``a gate and a coding``."""
        return " and ".join(f"a {kind}" for kind in self.blinded_by)

    def step_back(self) -> str:
        """Why the coach and pi do not act now, as a sentence; ``""`` if they may.

        This is the one place that says it: the coach answers from the fixed list alone, and
        pi is not offered, while the records do not load (the blinding is then unknown), a
        gate or a coding is blinded, or a step runs and holds the model server.
        """
        if self.lead == "Stop":
            return "The records of the project do not load, so it is not known whether a gate or a coding is blinded."
        if self.blinded:
            return (
                f"{self.what.capitalize()} is blinded until its answers are taken in."
            )
        if self.busy:
            return "A step runs. The model server serves one request at a time."
        return ""

    def lines(self) -> str:
        """The situation as the lines that the model reads."""
        out = [
            f"Project: {self.project}",
            f"Study directory: {self.study or 'none'} | protocol record: {self.protocol}",
            f"{self.lead}: {self.title}",
        ]
        if self.finished is not None:
            out.append(
                "The study is finished: no step of it remains."
                if self.finished
                else "The study is not finished: steps of it remain."
            )
        if self.upstream is not None:
            out.append(
                f"Upstream of the branch: {self.upstream}, so a commit can be pushed."
                if self.upstream
                else "The branch has no upstream: nothing is pushed."
            )
        if self.who:
            out.append(f"Who acts: {self.who}")
        if self.text:
            out.append(f"On the page: {self.text}")
        if self.command:
            out.append(f"Command of the page: {self.command}")
        if self.blinded:
            out.append(
                f"{self.what.capitalize()} is blinded: its proposals and answers are "
                "sealed or unknown to you."
            )
        return "\n".join(out)


@dataclass(frozen=True)
class Answer(ChatReply):
    """The reply of the coach to a question, with the excerpts that the model was given.

    Attributes:
        excerpts (tuple[Chunk, ...]): The chunks of the documentation in the
            prompt. ``content`` ends with the list of their sources, made from these
            and not from the text of the model.
    """

    excerpts: tuple[Chunk, ...] = ()


def sources_line(excerpts: tuple[Chunk, ...]) -> str:
    """The sources of the excerpts as the lines under an answer, each source once."""
    labels = list(dict.fromkeys(chunk.label for chunk in excerpts))
    if not labels:
        return "From: no page of the documentation matched the question."
    return "From:\n" + "\n".join(f"- {label}" for label in labels)


def _excerpt_text(excerpts: tuple[Chunk, ...]) -> str:
    if not excerpts:
        return "No page of the documentation matches the question."
    return "\n\n".join(
        f"{EXCERPT_MARK}{n}] {chunk.label}\n{chunk.text}"
        for n, chunk in enumerate(excerpts, 1)
    )


def compose(
    question: str,
    situation: Situation,
    hits: list[TroubleRule] | None = None,
    *,
    of_step: bool = False,
) -> tuple[str, tuple[Chunk, ...]]:
    """The prompt of a question, and the excerpts in it: the situation, the known
    failures that match, the excerpts, then the question.

    The excerpts are cut to what is left of `PROMPT_CHARS` after the system text, the
    situation, the known failures and the question, and to `EXCERPT_CHARS`. The question
    and the situation are never cut. The search takes the question and the words of the
    next action, so that "what does this step do?" finds the section of the step.

    With `of_step` the question is the fixed one of the button "Explain this step". Its
    words name no step and are the same at every step, so the search takes the words of
    the next action alone: the excerpts are those of the step, not those of the coach.

    This searches the corpus. The caller must not call it while a gate is blinded or a
    step runs.
    """
    hits = match_deterministic_kb(question) if hits is None else hits
    head = f"Study state:\n{situation.lines()}{_known(hits, 2)}"
    tail = f"Question:\n{question.strip()}"
    room = PROMPT_CHARS - len(SYSTEM_PROMPT) - len(head) - len(tail) - FRAME
    budget = min(EXCERPT_CHARS, room)
    asked = (_words(situation), "") if of_step else (question, _words(situation))
    excerpts = search(*asked, budget) if budget > 0 else ()
    prompt = (
        f"{head}\n\nExcerpts of the documentation:\n{_excerpt_text(excerpts)}\n\n{tail}"
    )
    return prompt, excerpts


def _words(situation: Situation) -> str:
    """The words of the next action that the search adds to the question."""
    return f"{situation.title} {situation.command}"


@dataclass(frozen=True)
class DeviationDraft:
    """A draft of one entry of ``deviations.toml``.

    Attributes:
        block (str): The TOML block, with the words of the person and nothing else.
        suggestion (str): A wording that the model proposes; ``""`` if it was not asked
            or gave none. It is never part of `block`: the person copies it or not.
    """

    block: str
    suggestion: str = ""


@dataclass(frozen=True)
class TroubleRule:
    rule_id: str
    pattern: re.Pattern[str]
    cause: str
    fix: str


# The fixed list of known failures, from the sections on trouble of the two workflow
# tutorials of babregen (full-workflow-setup.qmd, full-workflow-terminal.qmd).
TROUBLE_KB: tuple[TroubleRule, ...] = (
    TroubleRule(
        "COMPACT06",
        re.compile(r"COMPACT06|no intent item references this decision", re.IGNORECASE),
        "`babregen add decision` was run without `--cite`, so `regen/architecture.toml` does not cite the protocol record.",
        "Before the freeze commit: remove the decision file and re-run `babregen add decision` with `--cite`. After the freeze: add the decision ID to `regen/architecture.toml`, run `babregen check --strict`, and make a dedicated citation commit without moving the freeze tag.",
    ),
    TroubleRule(
        "LMS_DUPLICATE",
        re.compile(r":2\b|loaded twice|second lms load", re.IGNORECASE),
        "`lms load` never replaces an already-loaded model; calling it twice loads a duplicate (`<model>:2`) consuming another ~36 GB RAM.",
        'Run `lms ps` to inspect identifiers and unload the duplicate with `lms unload "<model>:2"`.',
    ),
    TroubleRule(
        "WRONG_CWD",
        re.compile(
            r"regen/regen|pathspec.*did not match|templates/study.*No such file",
            re.IGNORECASE,
        ),
        "A git or file command was run from inside `regen/` or the parent repo instead of the package root (`.../mathregen`).",
        "Run the command in the project root, the directory that holds `pyproject.toml`, `regen/`, `src/` and `tests/`. The steps of the interface run there.",
    ),
    TroubleRule(
        "DIRTY_TREE",
        re.compile(
            r"dirty working tree|changed file|uncommitted|refuses a working tree",
            re.IGNORECASE,
        ),
        "`babregen run` refuses to run when tracked files differ from HEAD (only untracked files under `regen/runs/` are allowed between freeze and the machine commit).",
        "Run `git status --short`. Restore accidental edits to tracked files with `git restore <file>` rather than committing mid-study.",
    ),
    TroubleRule(
        "QWEN4_REASONING",
        re.compile(
            r"template qwen4.*reasoning|empty think block|no_module", re.IGNORECASE
        ),
        "`--template qwen4` requires `--reasoning off` because LM Studio omits closing `</think>` tags in completions.",
        'Keep `template = "qwen4"` and `reasoning = "off"` in `[plan.generator]` of regen/ui.toml.',
    ),
    TroubleRule(
        "OLD_BABREGEN",
        re.compile(
            r"invalid choice: 'qwen4'|invalid choice: 'plan'|needs babregen|No module named 'babregen\.study",
            re.IGNORECASE,
        ),
        "The `babregen` of the project is older than the study or this package needs, often because `uv sync` was skipped after a checkout.",
        "Run `uv sync` in the project root and check `uv run babregen --version` against the version that the setup of the study names.",
    ),
    TroubleRule(
        "MACHINE_NOT_COMMITTED",
        re.compile(r"machine part is not committed|not all reproduced", re.IGNORECASE),
        "`gate prepare` and `coding prepare` require all runs to be rescored (`babregen rescore`) and the machine archive committed first.",
        "Run `babregen rescore` for every run, then `babregen check --strict`, and commit the study directory, as the page Study of the interface or the tutorial names it.",
    ),
    TroubleRule(
        "NO_REJECTED_RUNS",
        re.compile(r"give at least one run directory|was rejected", re.IGNORECASE),
        "No regeneration run was rejected (`accepted = false`), so the study has no real coding to perform.",
        "This is a valid study result (`babregen report` prints 'not done' for coding). Optionally run a practice coding in `regen/runs/study/practice/coding` on `controls/fibonacci_binet`.",
    ),
    TroubleRule(
        "INTAKE_GLOB_OR_ORDER",
        re.compile(
            r"unrecognized arguments|out of order|is taken in once|cannot find.*toml",
            re.IGNORECASE,
        ),
        "The answers were not taken in: the page of a gate or a coding was submitted a second time (each is taken in once), or, in the fallback without the interface (download and take in a file), several old `*.toml` files in `~/Downloads` matched or the file belongs to another page.",
        "Run `babregen gate check <gate_dir>` (or `coding check`) to see how far the directory has come, then open the review page that waits from the interface and press Submit the answers. Only in the fallback without the interface, take in the single newest downloaded `.toml` that matches the hash of the page.",
    ),
    TroubleRule(
        "LMS_SERVER_DOWN",
        re.compile(
            r"server does not answer|Connection refused|not offered by the server",
            re.IGNORECASE,
        ),
        "LM Studio's local HTTP server (`127.0.0.1:1234`) is not running or the expected model is not loaded.",
        "Run `lms server start` and verify `lms ps` shows your model with the context length "
        f"of the plan ({DEFAULT_CONTEXT_LENGTH} for a new study) and parallel 1.",
    ),
    TroubleRule(
        "PUBLISH_COLLISION",
        re.compile(
            r"already exists|fetch first|Could not read from remote repository",
            re.IGNORECASE,
        ),
        "Either the publish remote URL is wrong/unwritable, or `ARCHIVE`/`PUBLISHED_TAG` collides with an existing study archive on the server.",
        "Check `git ls-remote <url> 'refs/heads/archive/*' 'refs/tags/mathregen-study-*'` and pick the next unused version number. Never force-push.",
    ),
    TroubleRule(
        "PROV08",
        re.compile(r"PROV08", re.IGNORECASE),
        "`PROV08` warns that a unit's intent record or docstring changed after archived runs were produced.",
        "Changes to records are hypotheses tested in a *new* study with a new protocol record and freeze tag; do not overwrite or re-tag an archived study.",
    ),
)


def match_deterministic_kb(text: str) -> list[TroubleRule]:
    """Return all deterministic troubleshooting rules matching `text`."""
    return [rule for rule in TROUBLE_KB if rule.pattern.search(text)]


class SlmCoach:
    """The coach of one project.

    Args:
        client: The client of the local model server.
        model: The identifier of the model; ``None`` if the plan names none, and the
            coach then answers from the fixed list alone.
    """

    def __init__(self, client: LmStudioClient, model: str | None) -> None:
        self.client = client
        self.model = model

    def ask(
        self, question: str, situation: Situation, *, of_step: bool = False
    ) -> ChatReply:
        """Answer a question of the person from the situation of the study and from
        excerpts of the documentation. With `of_step` the question is the fixed one about
        the next action, and the excerpts are searched with the words of that action
        (`compose`).

        While a gate or a coding is blinded, a step runs, or the plan names no model, the corpus is
        not searched and the model is not asked. An answer of the model ends with the
        sources of the excerpts.

        Returns:
            ChatReply: An `Answer` if the model answered, else the fixed answer.
        """
        hits = match_deterministic_kb(question)
        if situation.blinded:
            # the coach cannot know what a person copied into a question
            return _fallback(
                hits,
                situation,
                f"{situation.what} is blinded, so no question is passed to the model",
            )
        silent = self._unasked(hits, situation)
        if silent is not None:
            return silent
        prompt, excerpts = compose(question, situation, hits, of_step=of_step)
        reply = self._send(prompt, hits, situation)
        if reply.source == "fallback":
            return reply
        return Answer(
            f"{reply.content}\n\n{sources_line(excerpts)}",
            reply.model,
            reply.source,
            reply.prompt_tokens,
            reply.completion_tokens,
            excerpts,
        )

    def diagnose(self, output: str, situation: Situation) -> ChatReply:
        """Explain a failed command from its output.

        While a gate or a coding is blinded the output is not passed to the model: the fixed list
        answers alone.
        """
        tail = output[-MAX_OUTPUT:]
        hits = match_deterministic_kb(tail)
        if situation.blinded:
            return _fallback(
                hits,
                situation,
                f"{situation.what} is blinded, so command output is not passed to the model",
            )
        prompt = (
            f"Study state:\n{situation.lines()}{_known(hits, 3)}\n\n"
            f"Output of the failed command (the end of it):\n```\n{tail}\n```\n\n"
            "State the cause and the exact safe step that recovers from it."
        )
        silent = self._unasked(hits, situation)
        return silent if silent is not None else self._send(prompt, hits, situation)

    def draft_deviation(
        self, clause: int, what_happened: str, next_id: str = "D1", polish: bool = True
    ) -> DeviationDraft:
        """Draft one entry of ``deviations.toml`` from the words of the person.

        The block holds the words of the person. A wording of the model is returned
        beside it and never inside it, so that no text of a model enters a record unseen.
        """
        own = " ".join(what_happened.split())
        if not own:
            raise ValueError("say what happened: the text of a deviation is not empty")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", next_id):
            raise ValueError(f"{next_id!r} is not an id of a deviation")
        block = (
            "[[deviation]]\n"
            f'id = "{next_id}"\n'
            f"clause = {int(clause)}\n"
            f"text = {_toml(own)}\n"
        )
        suggestion = ""
        if polish and self.model:
            try:
                reply = self.client.chat(
                    self.model,
                    "You edit notes on deviations of a scientific study into concise, "
                    "neutral prose. Return the sentences only.",
                    f"Rewrite in one or two objective sentences for clause ({clause}):"
                    f"\n\n{own}",
                    temperature=0.1,
                    max_tokens=160,
                )
                suggestion = " ".join(reply.content.strip().strip('"').split())
            except LmStudioError:
                suggestion = ""
        return DeviationDraft(block, suggestion)

    def _unasked(
        self, hits: list[TroubleRule], situation: Situation
    ) -> ChatReply | None:
        """The fixed answer if the model is not to be asked, else ``None``."""
        if not self.model:
            return _fallback(hits, situation, "the plan names no model")
        if situation.busy:
            return _fallback(
                hits, situation, "a step runs, and the model server serves one request"
            )
        return None

    def _send(
        self, prompt: str, hits: list[TroubleRule], situation: Situation
    ) -> ChatReply:
        try:
            return self.client.chat(self.model or "", SYSTEM_PROMPT, prompt)
        except LmStudioError as exc:
            return _fallback(hits, situation, str(exc))


def _toml(text: str) -> str:
    """`text` as a basic TOML string on one line."""
    out = text.replace("\\", "\\\\").replace('"', '\\"')
    out = "".join(c if c >= " " and c != "\x7f" else f"\\u{ord(c):04x}" for c in out)
    return f'"{out}"'


def _known(hits: list[TroubleRule], most: int) -> str:
    if not hits:
        return ""
    return "\n\nKnown failures that match:\n" + "\n".join(
        f"- [{rule.rule_id}] Cause: {rule.cause} Fix: {rule.fix}"
        for rule in hits[:most]
    )


def _fallback(hits: list[TroubleRule], situation: Situation, reason: str) -> ChatReply:
    """The answer without a model: the known failures that match, else the next action."""
    lines = [f"[The model was not asked: {reason}.]", ""]
    if hits:
        for rule in hits[:3]:
            lines += [
                f"Known failure {rule.rule_id}:",
                f"  Cause: {rule.cause}",
                f"  Fix:   {rule.fix}",
                "",
            ]
    else:
        lines.append(f"{situation.lead}: {situation.title}")
        if situation.text:
            lines.append(situation.text)
        if situation.command:
            lines.append(f"Command of the page: {situation.command}")
    return ChatReply("\n".join(lines).strip(), "fixed-list", "fallback")
