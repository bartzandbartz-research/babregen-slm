# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Suggested intent items: the local model reads one module and suggests what must hold.

A suggestion is no intent item. This module asks the model and reads its reply. It
writes nothing: the caller hands every suggestion to ``babregen.write.add_suggestion``,
which creates a suggestion record outside the regeneration bundle. A person accepts one
suggestion at a time with ``babregen add intent UNIT --suggestion ID``.

The model is given the source of one module and the intent items that the unit has. It
is given no file of a study and no evaluation file.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from babregen_slm import __version__
from babregen_slm.lmstudio import LmStudioClient

__all__ = [
    "MAX_COUNT",
    "MAX_SOURCE",
    "SYSTEM_PROMPT",
    "Draft",
    "Suggested",
    "parse_reply",
    "request_text",
    "suggest_intent",
]

MAX_COUNT = 5
"""The most suggestions of one request."""

MAX_SOURCE = 12_000
"""The most characters of the module that the model is given. A longer module is cut."""

MAX_FIELD = 600
"""The most characters of one prose value of a suggestion; a longer one is dropped."""

SYSTEM_PROMPT = (
    "You read one Python module and suggest intent items for it. An intent item states "
    "what must remain true for the callers of the module, whatever the implementation. "
    "It has three parts. scope: the function or the situation it is about. invariant: "
    "what must remain true, as a statement that a test can check. reason: why a caller "
    "depends on it. Do not retell the code line by line. Do not repeat an item that the "
    "unit already has. Reply with a JSON array and nothing else. Each element is an "
    'object with the string keys "scope", "invariant" and "reason". Each value is one '
    "or two plain sentences."
)
"""What the model is told before the module."""


@dataclass(frozen=True)
class Draft:
    """One suggested intent item, as the model gave it.

    Attributes:
        scope: Where the suggested requirement applies.
        invariant: What must remain true, as suggested.
        reason: Why the invariant matters, as suggested.
    """

    scope: str
    invariant: str
    reason: str


@dataclass(frozen=True)
class Suggested:
    """The readable suggestions of one reply and where they come from.

    Attributes:
        origin: The model, this package with its version and the hash of the request:
            the value of ``origin`` of every suggestion record of this reply.
        drafts: The suggestions that could be read, at most the number that was asked.
        dropped: How many elements of the reply were left out: no object, a missing or
            too long value, or the invariant of an item that the unit has.
    """

    origin: str
    drafts: tuple[Draft, ...]
    dropped: int


def request_text(
    unit: str, source: str, existing: tuple[str, ...] | list[str], count: int
) -> str:
    """The request that the model is sent for one unit.

    Args:
        unit: The dotted module name of the unit.
        source: The source of the module. More than `MAX_SOURCE` characters are cut.
        existing: The invariants of the intent items that the unit has.
        count: How many suggestions are asked for, from 1 to `MAX_COUNT`.

    Returns:
        str: The module, the invariants that exist and the number of suggestions.

    Raises:
        ValueError: If `count` is outside 1 to `MAX_COUNT`.

    Examples:
        ```{python}
        from babregen_slm.suggest import request_text

        text = request_text("pkg.calc", "def add(a, b):\\n    return a + b\\n", [], 2)
        print(text)
        ```
    """
    if not 1 <= count <= MAX_COUNT:
        raise ValueError(f"the number of suggestions is from 1 to {MAX_COUNT}")
    cut = len(source) > MAX_SOURCE
    shown = source[:MAX_SOURCE]
    note = (
        f"\n(The module is longer. These are its first {MAX_SOURCE} characters.)"
        if cut
        else ""
    )
    have = "\n".join(f"- {' '.join(text.split())}" for text in existing) or "- none"
    return (
        f"Module {unit}:\n\n```python\n{shown.rstrip()}\n```{note}\n\n"
        f"Invariants that the unit already has:\n{have}\n\n"
        f"Suggest at most {count} intent items as a JSON array."
    )


def _array(reply: str) -> list:
    """The JSON array of a reply; the model may have put text or a fence around it."""
    text = reply.strip()
    try:
        found = json.loads(text)
    except json.JSONDecodeError:
        inner = re.search(r"\[.*\]", text, re.DOTALL)
        if inner is None:
            return []
        try:
            found = json.loads(inner.group(0))
        except json.JSONDecodeError:
            return []
    return found if isinstance(found, list) else []


def _plain(value: object) -> str:
    """`value` on one line, or ``""`` if it is no text that a record can hold."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    if any(ord(c) < 32 or ord(c) == 127 for c in text) or len(text) > MAX_FIELD:
        return ""
    return text


def parse_reply(
    reply: str, existing: tuple[str, ...] | list[str], count: int
) -> tuple[tuple[Draft, ...], int]:
    """Read the suggestions of a reply.

    Args:
        reply: What the model answered.
        existing: The invariants of the intent items that the unit has.
        count: The most suggestions to keep.

    Returns:
        tuple[tuple[Draft, ...], int]: The suggestions that could be read, and how many
            elements were left out. An element is left out if it is no object, if a
            value is missing, empty, no text or longer than `MAX_FIELD`, if its invariant
            is one that the unit has or one that the reply gave before, or if `count`
            suggestions are kept already.

    Examples:
        ```{python}
        from babregen_slm.suggest import parse_reply

        reply = '[{"scope": "add", "invariant": "add(x, 0) == x", "reason": "identity"}]'
        drafts, dropped = parse_reply(reply, [], 3)
        print(drafts[0].invariant, dropped)
        ```
    """
    seen = {" ".join(text.split()).casefold() for text in existing}
    drafts: list[Draft] = []
    dropped = 0
    for element in _array(reply):
        if not isinstance(element, dict):
            dropped += 1
            continue
        scope, invariant, reason = (
            _plain(element.get(key)) for key in ("scope", "invariant", "reason")
        )
        key = invariant.casefold()
        if not (scope and invariant and reason) or key in seen or len(drafts) >= count:
            dropped += 1
            continue
        seen.add(key)
        drafts.append(Draft(scope, invariant, reason))
    return tuple(drafts), dropped


def _mock_reply(unit: str) -> str:
    """The fixed reply of the mock client: one suggestion that names the unit."""
    return json.dumps(
        [
            {
                "scope": f"the public functions of {unit}",
                "invariant": "A fixed text: no model server was asked.",
                "reason": "The mock model shows the path of a suggestion and knows "
                "nothing about the module.",
            }
        ]
    )


def suggest_intent(
    client: LmStudioClient,
    model: str,
    unit: str,
    source: str,
    existing: tuple[str, ...] | list[str],
    count: int = 3,
) -> Suggested:
    """Ask the local model for intent items of one unit and read its reply.

    Nothing is written. The caller hands each suggestion to
    ``babregen.write.add_suggestion`` with the origin that is returned.

    Args:
        client: The client of the model server on this machine.
        model: The model to ask.
        unit: The dotted module name of the unit.
        source: The source of the module.
        existing: The invariants of the intent items that the unit has.
        count: How many suggestions are asked for, from 1 to `MAX_COUNT`.

    Returns:
        Suggested: The origin, the suggestions that could be read and the number of
            elements that were left out.

    Raises:
        ValueError: If no model is named, `count` is out of range, or the reply holds no
            suggestion that can be read.
        LmStudioError: If the model server does not answer.

    Examples:
        ```{python}
        from babregen_slm.lmstudio import LmStudioClient
        from babregen_slm.suggest import suggest_intent

        client = LmStudioClient("http://127.0.0.1:1234", mock=True)
        got = suggest_intent(client, "mock-model", "pkg.calc", "def add(a, b): ...", [])
        print(got.origin.split(",")[0])
        print(got.drafts[0].scope)
        ```
    """
    if not model:
        raise ValueError(
            "no model is named: the plan of the study names the model that suggests "
            "(regen/ui.toml, table [plan.generator])"
        )
    request = request_text(unit, source, existing, count)
    digest = hashlib.sha256(f"{SYSTEM_PROMPT}\n{request}".encode()).hexdigest()
    if client.mock:
        reply = _mock_reply(unit)
    else:
        reply = client.chat(
            model, SYSTEM_PROMPT, request, temperature=0.2, max_tokens=900
        ).content
    drafts, dropped = parse_reply(reply, existing, count)
    if not drafts:
        raise ValueError(
            f"the model {model} gave no suggestion that can be read: the reply holds no "
            "JSON array of objects with scope, invariant and reason. Ask again, or write "
            "the intent item yourself"
        )
    origin = (
        f"model {model}, asked by babregen-slm {__version__}, "
        f"request sha256 {digest[:16]}"
    )
    return Suggested(origin, drafts, dropped)
