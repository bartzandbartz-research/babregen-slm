# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Durable evaluations of babregen_slm.suggest: only its public surface is used.

No test asks a model: a client with a fixed reply answers.
"""

from __future__ import annotations

import json

import pytest

from babregen_slm.lmstudio import ChatReply, LmStudioClient
from babregen_slm.suggest import (
    MAX_COUNT,
    MAX_SOURCE,
    SYSTEM_PROMPT,
    Draft,
    parse_reply,
    request_text,
    suggest_intent,
)

pytestmark = pytest.mark.regen

ONE = {"scope": "add", "invariant": "add(x, 0) == x", "reason": "zero is the identity"}
TWO = {"scope": "add", "invariant": "add(a, b) == add(b, a)", "reason": "order is free"}


class Fixed(LmStudioClient):
    """A client that answers with one text and keeps what it was sent."""

    def __init__(self, reply: str) -> None:
        super().__init__("http://127.0.0.1:1234")
        self.reply, self.sent = reply, []

    def chat(self, model, system, user, **_):
        self.sent.append((model, system, user))
        return ChatReply(content=self.reply, model=model, source="lmstudio")


def test_the_request_holds_the_module_the_invariants_and_the_number():
    """SUG-1: the model is sent the module, what the unit has and how many to give."""
    text = request_text(
        "pkg.calc", "def add(a, b):\n    return a + b\n", ["old one"], 2
    )
    assert "Module pkg.calc" in text and "def add(a, b):" in text
    assert "- old one" in text and "at most 2 intent items" in text
    assert "- none" in request_text("pkg.calc", "x = 1\n", [], 1)
    long = request_text("pkg.calc", "#" * (MAX_SOURCE + 50), [], 1)
    assert "#" * MAX_SOURCE in long and "#" * (MAX_SOURCE + 1) not in long
    assert f"first {MAX_SOURCE} characters" in long
    for count in (0, MAX_COUNT + 1):
        with pytest.raises(ValueError, match="from 1 to"):
            request_text("pkg.calc", "x = 1\n", [], count)


def test_a_reply_is_read_from_plain_json_and_from_text_around_it():
    """SUG-2: the array is found alone, in a fence and in a sentence."""
    array = json.dumps([ONE, TWO])
    for reply in (array, f"```json\n{array}\n```", f"Here you are: {array} Done."):
        drafts, dropped = parse_reply(reply, [], 5)
        assert drafts == (Draft(**ONE), Draft(**TWO)) and dropped == 0
    for reply in ("no array here", "{}", "[1, 2", '{"scope": "a"}'):
        assert parse_reply(reply, [], 5) == ((), 0)


def test_what_cannot_be_a_record_is_left_out_and_counted():
    """SUG-2: no object, a missing, empty or too long value, a known invariant, a repeat
    and more than was asked are left out, and each is counted."""
    known = dict(ONE, invariant="  ADD(x, 0)   ==  x ")
    reply = json.dumps(
        [
            "text",
            {"scope": "a", "invariant": "b"},
            dict(ONE, reason=" "),
            dict(ONE, reason=7),
            dict(ONE, invariant="x" * 601),
            known,
            TWO,
            TWO,
            dict(TWO, invariant="a third"),
        ]
    )
    drafts, dropped = parse_reply(reply, ["add(x, 0) == x"], 1)
    assert drafts == (Draft(**TWO),) and dropped == 8
    folded, _ = parse_reply(json.dumps([dict(ONE, reason="two\n  lines")]), [], 1)
    assert folded[0].reason == "two lines"


def test_the_model_is_asked_once_and_the_origin_names_it_and_the_request():
    """SUG-3: one request with the system prompt, and an origin that changes with it."""
    client = Fixed(json.dumps([ONE]))
    got = suggest_intent(client, "small-model", "pkg.calc", "x = 1\n", [], 2)
    assert got.drafts == (Draft(**ONE),) and got.dropped == 0
    ((model, system, user),) = client.sent
    assert (model, system) == ("small-model", SYSTEM_PROMPT)
    assert user == request_text("pkg.calc", "x = 1\n", [], 2)
    assert got.origin.startswith("model small-model, asked by babregen-slm ")
    assert "request sha256 " in got.origin
    other = suggest_intent(client, "small-model", "pkg.calc", "x = 2\n", [], 2)
    assert other.origin != got.origin


def test_a_reply_without_a_suggestion_and_a_missing_model_are_errors():
    """SUG-3: nothing readable is an error, never an empty success."""
    with pytest.raises(ValueError, match="gave no suggestion that can be read"):
        suggest_intent(Fixed("I cannot help."), "m", "pkg.calc", "x = 1\n", [])
    with pytest.raises(ValueError, match="no model is named"):
        suggest_intent(Fixed("[]"), "", "pkg.calc", "x = 1\n", [])


def test_the_mock_client_gives_a_fixed_suggestion_and_asks_nothing():
    """SUG-3: with the mock client no request is made."""
    client = LmStudioClient("http://127.0.0.1:1", mock=True)
    got = suggest_intent(client, "mock-model", "pkg.calc", "x = 1\n", [])
    assert (
        len(got.drafts) == 1 and "no model server was asked" in got.drafts[0].invariant
    )
