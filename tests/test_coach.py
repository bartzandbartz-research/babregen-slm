# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The coach: what the model is given, when it is not asked, and what a draft holds."""

from __future__ import annotations

import re
import tomllib

import pytest

from babregen_slm.coach import Situation, SlmCoach, match_deterministic_kb
from babregen_slm.lmstudio import (
    ChatReply,
    LmStudioClient,
    LmStudioError,
    NonLocalEndpointError,
    validate_local_endpoint,
)


class Recorder:
    """A client that records what it is asked and answers with a fixed text."""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.fail = fail

    def chat(self, model, system, user, **_):
        self.calls.append((model, system, user))
        if self.fail:
            raise LmStudioError("the server does not answer")
        return ChatReply("a better wording", model, "lmstudio")


NOW = Situation(
    project="demo",
    study="regen/runs/study",
    protocol="my-study",
    title="score the control calc-positive (1 of 2)",
    who="you, in the browser",
    text="The control must be accepted.",
    command="babregen score core.calc x.py",
)


def test_a_question_reaches_the_model_with_the_words_of_the_page_and_nothing_else():
    client = Recorder()
    reply = SlmCoach(client, "m").ask("what is a control?", NOW)
    assert reply.source == "lmstudio"
    ((model, _, prompt),) = client.calls
    assert model == "m"
    assert NOW.lines() in prompt and prompt.endswith("Question:\nwhat is a control?")


@pytest.mark.parametrize(
    ("coach_model", "now", "why"),
    [
        (None, NOW, "the plan names no model"),
        ("m", Situation(title="t", busy=True), "a step runs"),
    ],
)
def test_the_model_is_not_asked_without_a_model_or_while_a_step_runs(
    coach_model, now, why
):
    client = Recorder()
    reply = SlmCoach(client, coach_model).ask("what next?", now)
    assert client.calls == []
    assert reply.source == "fallback" and why in reply.content


def test_output_is_not_passed_to_the_model_while_a_gate_is_blinded():
    client = Recorder()
    blinded = Situation(title="rate the page", blinded=True)
    secret = "proposal: the reason given by the first proposer is X\nPROV08 warning"
    reply = SlmCoach(client, "m").diagnose(secret, blinded)
    assert client.calls == []  # nothing left this process
    assert reply.source == "fallback" and "a gate is blinded" in reply.content
    assert "PROV08" in reply.content  # the fixed list still answers
    assert "the reason given" not in reply.content
    # a question is not passed either: the coach cannot know what was copied into it
    asked = SlmCoach(client, "m").ask("what do I do on the page?", blinded)
    assert client.calls == []
    assert asked.source == "fallback" and "a gate is blinded" in asked.content
    assert "rate the page" in asked.content  # the next action of the page answers


def test_without_a_blinded_gate_only_the_end_of_the_output_is_passed():
    client = Recorder()
    SlmCoach(client, "m").diagnose("x" * 5000 + "Connection refused", NOW)
    prompt = client.calls[0][2]
    assert "Connection refused" in prompt and "x" * 2501 not in prompt
    assert "LMS_SERVER_DOWN" in prompt


def test_a_server_that_fails_gives_the_fixed_answer_with_the_reason():
    reply = SlmCoach(Recorder(fail=True), "m").ask("what next?", NOW)
    assert reply.source == "fallback" and "the server does not answer" in reply.content
    assert NOW.title in reply.content and NOW.command in reply.content


def test_a_deviation_holds_the_words_of_the_person_and_the_model_only_beside_them():
    own = 'The run of seed 3 was "stopped"\nby a power cut \\ at 14:02.'
    draft = SlmCoach(Recorder(), "m").draft_deviation(8, own, "D2")
    entry = tomllib.loads(draft.block)["deviation"][0]
    assert entry == {
        "id": "D2",
        "clause": 8,
        "text": 'The run of seed 3 was "stopped" by a power cut \\ at 14:02.',
    }
    assert draft.suggestion == "a better wording"
    assert "a better wording" not in draft.block
    # without a model, and with a server that fails, the block is the same
    for coach in (SlmCoach(Recorder(), None), SlmCoach(Recorder(fail=True), "m")):
        again = coach.draft_deviation(8, own, "D2")
        assert again.block == draft.block and again.suggestion == ""


@pytest.mark.parametrize(("text", "ident"), [("", "D1"), ("x", "D 1"), ("x", '"]')])
def test_a_deviation_without_words_or_with_an_odd_id_is_refused(text, ident):
    with pytest.raises(ValueError):
        SlmCoach(Recorder(), None).draft_deviation(1, text, ident)


def test_the_fixed_list_names_known_failures():
    assert [r.rule_id for r in match_deterministic_kb("error COMPACT06 here")] == [
        "COMPACT06"
    ]
    assert match_deterministic_kb("all is well") == []


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://127.0.0.1:1234",
        "http://example.org:1234",
        "http://127.0.0.1@example.org:1234",
        "http://localhost.example.org",
        "http://0.0.0.0:1234",
        "http://127.0.0.1:99999",
        "ftp://localhost",
    ],
)
def test_only_an_address_of_this_machine_is_an_endpoint(endpoint):
    with pytest.raises(NonLocalEndpointError):
        validate_local_endpoint(endpoint)
    with pytest.raises(NonLocalEndpointError):
        LmStudioClient(endpoint)


def test_the_mock_client_asks_no_server():
    reply = LmStudioClient("http://127.0.0.1:9", mock=True).chat("m", "s", "hello")
    assert reply.source == "mock"


# --- the excerpts of the documentation --------------------------------------------------


def spy_search(monkeypatch):
    """Replace the search of the corpus by a recorder that gives the real answer."""
    from babregen_slm import coach, corpus

    real = corpus.search
    seen: list[tuple[str, str, int]] = []

    def search(question, words, budget):
        seen.append((question, words, budget))
        return real(question, words, budget)

    monkeypatch.setattr(coach, "search", search)
    return seen


def test_the_prompt_holds_the_situation_then_the_excerpts_with_sources_then_the_question():
    from babregen_slm.coach import SYSTEM_PROMPT

    client = Recorder()
    SlmCoach(client, "m").ask("what does gate prepare do", NOW)
    ((_, system, prompt),) = client.calls
    assert system == SYSTEM_PROMPT and "I do not know" in system
    assert "Name the page or the command" in system
    at = [
        prompt.index(mark)
        for mark in (
            "Study state:",
            NOW.lines(),
            "Excerpts of the documentation:\n[Excerpt 1] ",
            "Question:\nwhat does gate prepare do",
        )
    ]
    assert at == sorted(at) and prompt.endswith("what does gate prepare do")
    assert re.search(
        r"\[Excerpt \d\] babregen gate prepare --help", prompt
    )  # a source name


def test_the_search_takes_the_question_and_the_words_of_the_next_action(monkeypatch):
    seen = spy_search(monkeypatch)
    SlmCoach(Recorder(), "m").ask("what does this step do?", NOW)
    ((question, words, _),) = seen
    assert question == "what does this step do?"
    assert NOW.title in words and NOW.command in words


def test_the_answer_lists_the_sources_that_the_search_found_not_those_of_the_model():
    client = Recorder()
    reply = SlmCoach(client, "m").ask("what does gate prepare do", NOW)
    assert reply.content.startswith("a better wording\n\nFrom:\n- ")
    labels = list(dict.fromkeys(c.label for c in reply.excerpts))  # each source once
    assert labels and reply.content.endswith("\n".join(f"- {x}" for x in labels))
    assert "- babregen gate prepare --help" in reply.content
    # a model that names an invented source changes nothing under "From:"
    liar = Recorder()
    liar.chat = lambda *a, **k: ChatReply("see page x.qmd\nFrom: nowhere", "m", "mock")
    told = SlmCoach(liar, "m").ask("what does gate prepare do", NOW)
    assert told.content.endswith("\n".join(f"- {x}" for x in labels))
    assert "- nowhere" not in told.content and told.source == "mock"


def test_a_question_without_a_match_says_so_and_names_no_source():
    client = Recorder()
    reply = SlmCoach(client, "m").ask("zxqv wvut", Situation())
    assert "No page of the documentation matches the question." in client.calls[0][2]
    assert "From: no page of the documentation matched" in reply.content


def test_the_excerpts_are_cut_to_the_room_and_never_the_question_or_the_situation():
    from babregen_slm import coach

    client = Recorder()
    big = Situation(title="x" * 3000, text="y" * 3000)
    long = "what does gate prepare do " + "z" * 7000
    SlmCoach(client, "m").ask(long, big)
    ((_, system, prompt),) = client.calls
    assert big.lines() in prompt and prompt.endswith(long)  # nothing of them was cut
    assert len(system) + len(prompt) <= coach.PROMPT_CHARS
    excerpts = prompt.split("Excerpts of the documentation:\n")[1].split(
        "\n\nQuestion:"
    )[0]
    assert len(excerpts) <= coach.EXCERPT_CHARS
    # a question so long that no room is left gets no excerpt, and still goes
    huge = "gate prepare " * 3000
    client2 = Recorder()
    SlmCoach(client2, "m").ask(huge, big)
    prompt2 = client2.calls[0][2]
    assert prompt2.endswith(huge.strip()) and "[Excerpt " not in prompt2
    assert "No page of the documentation matches" in prompt2


def test_the_budget_is_counted_from_the_context_of_the_model():
    from babregen_slm import coach

    assert coach.CONTEXT_TOKENS == 8192 and coach.CHARS_PER_TOKEN == 3
    reserved = coach.ANSWER_TOKENS + coach.TEMPLATE_TOKENS
    assert coach.PROMPT_CHARS == (8192 - reserved) * 3 == 21504
    assert coach.EXCERPT_CHARS < coach.PROMPT_CHARS // 3


@pytest.mark.parametrize(
    ("coach_model", "now"),
    [
        ("m", Situation(title="rate", blinded=True)),
        ("m", Situation(title="t", busy=True)),
        (None, NOW),
    ],
    ids=["a gate is blinded", "a step runs", "the plan names no model"],
)
def test_no_excerpt_is_searched_and_no_model_is_asked_when_the_coach_steps_back(
    monkeypatch, coach_model, now
):
    from babregen_slm import coach

    def forbidden(*args, **kwargs):
        raise AssertionError("the corpus was searched")

    monkeypatch.setattr(coach, "search", forbidden)
    client = Recorder()
    reply = SlmCoach(client, coach_model).ask("what does gate prepare do", now)
    assert client.calls == []
    assert reply.source == "fallback" and "From:" not in reply.content


def test_the_mock_model_shows_the_excerpts_it_was_given():
    mock = LmStudioClient("http://127.0.0.1:9", mock=True)
    reply = SlmCoach(mock, "m").ask("what does gate prepare do", NOW)
    assert reply.source == "mock"
    assert (
        "Excerpts of the documentation in the prompt:\n  [Excerpt 1] " in reply.content
    )
    assert "From:\n- " in reply.content


def test_the_one_predicate_of_stepping_back_names_what_is_blinded():
    """`Situation.step_back` is what the coach, the page and pi use."""
    assert Situation().step_back() == ""
    assert Situation(busy=True).step_back().startswith("A step runs")
    assert Situation(lead="Stop").step_back().startswith("The records")
    gate = Situation(blinded=True)
    coding = Situation(blinded=True, blinded_by=("coding",))
    both = Situation(blinded=True, blinded_by=("gate", "coding"))
    assert gate.what == "a gate" and gate.step_back().startswith("A gate is blinded")
    assert coding.step_back().startswith("A coding is blinded")
    assert both.what == "a gate and a coding"
    # the order of the reasons: unknown, blinded, busy
    assert (
        Situation(lead="Stop", blinded=True, busy=True)
        .step_back()
        .startswith("The records")
    )
    assert (
        Situation(blinded=True, busy=True).step_back().startswith("A gate is blinded")
    )


def test_a_blinded_coding_passes_nothing_to_the_model():
    client = LmStudioClient("http://127.0.0.1:1", mock=True)
    coding = Situation(title="answer", blinded=True, blinded_by=("coding",))
    asked = SlmCoach(client, "m").ask("what do I answer?", coding)
    diagnosed = SlmCoach(client, "m").diagnose("secret output", coding)
    for reply in (asked, diagnosed):
        assert reply.source == "fallback" and "a coding is blinded" in reply.content
