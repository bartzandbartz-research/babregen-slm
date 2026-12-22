# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The prose of a decision text as safe HTML (intents UIPRS-1 and UIPRS-2).

The function is pure. The page tests use the sample project of the freeze tests.
"""

from __future__ import annotations

import re

import pytest
from conftest import git
from freeze_project import PROTOCOL, add_templates, browsing, hash_the_model, main_of

from babregen_slm.ui import prose

pytestmark = pytest.mark.regen

LABELS = (
    "Freeze", "Units", "Controls", "Mutation analysis", "Gate", "Generator", "Setup",
    "Runs", "Reproduction", "Coding", "Limits", "Analysis", "Deviations and archive",
)  # fmt: skip


def thirteen() -> str:
    parts = [
        f"({n}) {label}: text of the clause {n}." for n, label in enumerate(LABELS, 1)
    ]
    parts[4] = (
        "(5) Gate: the proposals are written by the model of clause (6) through the "
        "driver. It says so."
    )
    return " ".join(parts)


def tags(html: str) -> set[str]:
    return set(re.findall(r"<(/?[a-zA-Z0-9]+)", html))


# --- UIPRS-1: the function ---------------------------------------------------------


def test_thirteen_clauses_give_thirteen_items_in_order_with_their_labels():
    out = str(prose.render(thirteen()))
    items = re.findall(r'<li value="(\d+)"><strong>([^<]*)</strong>', out)
    assert items == [(str(n), f"{label}:") for n, label in enumerate(LABELS, 1)]
    assert out.count('<ol class="clauses">') == 1 and out.count("<li ") == 13


def test_a_mention_of_a_clause_inside_a_sentence_does_not_split_it():
    out = str(prose.render(thirteen()))
    fifth = out.split('<li value="5">', 1)[1].split("</li>", 1)[0]
    assert "clause (6) through the driver" in fifth


@pytest.mark.parametrize(
    "source",
    [
        "(1) Freeze: a. (3) Units: b.",
        "(2) Freeze: a. (3) Units: b.",
        "(1) Freeze: only one clause.",
        "(1) Freeze: a. (1) Units: b.",
        "(1) Freeze: a. (3) Units: b. (2) Gate: c.",
    ],
)
def test_clause_numbers_that_are_not_one_to_n_give_no_list(source):
    out = str(prose.render(source))
    assert "<ol" not in out and out.startswith("<p>")


def test_text_before_the_first_clause_is_a_paragraph_above_the_list():
    out = str(prose.render("The intro.\n\n(1) Freeze: a. (2) Units: b."))
    assert out.index("<p>The intro.</p>") < out.index('<ol class="clauses">')


def test_blank_lines_separate_paragraphs_and_single_breaks_are_spaces():
    out = str(prose.render("one\ntwo\n\nthree"))
    assert out == "<p>one two</p><p>three</p>"


def test_the_empty_text_is_total():
    assert str(prose.render("")) == ""
    assert str(prose.render("  \n\n ")) == ""


def test_inline_markup_renders():
    out = str(prose.render("a **bold** b *it* c `code` d"))
    assert out == ("<p>a <strong>bold</strong> b <em>it</em> c <code>code</code> d</p>")


def test_inside_a_code_span_nothing_is_interpreted():
    out = str(prose.render("`a **b** *c* <i>`"))
    assert out == "<p><code>a **b** *c* &lt;i&gt;</code></p>"


@pytest.mark.parametrize(
    "source",
    [
        "--template qwen4 --top-p 0.8 --top-k 20",
        "the key model_sha256 and a_b_c",
        "a lone * star and 2 * 3 * 4",
        "an **unclosed marker",
        "an unclosed `tick",
        "a*b*c",
    ],
)
def test_options_names_and_unclosed_markers_stay_as_they_are(source):
    assert str(prose.render(source)) == f"<p>{source}</p>"


def test_the_text_is_escaped_and_only_six_tags_can_appear():
    nasty = '<script>alert(1)</script> & "q" <img src=x onerror=y> **<b>x</b>** `<a href="u">`'
    out = str(prose.render(f"(1) A: {nasty} (2) B: {nasty}\n\n{nasty}"))
    assert "<script" not in out and "<img" not in out and "<b>" not in out
    assert "&lt;script&gt;" in out and "&amp;" in out
    assert tags(out) <= {"p", "/p", "ol", "/ol", "li", "/li", "strong", "/strong",
                         "em", "/em", "code", "/code"}  # fmt: skip
    assert "href" not in out.replace("&lt;a href=", "")


def test_it_is_deterministic_and_fast_on_hostile_input():
    hostile = "*a " * 5000 + "`" * 3000 + "**" * 3000 + "(1) A: " * 2000
    assert str(prose.render(hostile)) == str(prose.render(hostile))


# --- UIPRS-2: the page -------------------------------------------------------------


@pytest.fixture
def clauses(git_repo):
    add_templates(git_repo, commit=False)
    path = git_repo / "templates" / "study" / "protocol.toml"
    body = thirteen().replace("clause (6) through", "clause (6) through")
    old = PROTOCOL.split('decision = """\n', 1)[1].split('"""', 1)[0]
    path.write_text(PROTOCOL.replace(old, body + "\n"), encoding="utf-8")
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-q", "-m", "the templates of the study")
    hash_the_model(git_repo)
    return git_repo


def test_the_freeze_page_shows_the_list_and_still_the_raw_text(clauses):
    with browsing(clauses) as web:
        page = web.get("/").body
    block = page.split('id="freeze"', 1)[1].split("</main>")[0]
    shown = block.split("The decision text that you approve", 1)[1].split(
        "</details>", 1
    )[0]
    assert shown.count("<li value=") == 13 and '<section class="prose">' in shown
    assert "<pre" not in shown
    assert "The page formats this text for reading." in shown
    record = block.split("<summary>The record as babregen writes it", 1)[1].split(
        "</details>", 1
    )[0]
    assert '<pre class="log">' in record and "(13) Deviations and archive:" in record
    assert "style=" not in main_of(page) and "<script" not in main_of(page)


def test_the_style_sheet_has_the_rules_and_the_page_stays_without_inline_style(clauses):
    with browsing(clauses) as web:
        css = web.get("/static/style.css").body
    assert ".prose" in css and "ol.clauses" in css and "attr(value)" in css


def test_a_mark_whose_partner_is_far_away_stays_a_character():
    """The search for the closing mark is bounded, so a long text of marks costs no
    quadratic time."""
    near = "*" + "a" * 100 + "*"
    far = "*" + "a" * 1000 + "*"
    assert prose.render(near) == "<p><em>" + "a" * 100 + "</em></p>"
    assert prose.render(far) == "<p>" + far + "</p>"
    assert str(prose.render("*a " * 20000)).count("<em>") == 0


def test_the_answer_of_a_model_is_shown_with_its_marks_and_lists_and_stays_escaped():
    from babregen_slm.ui.prose import render_answer

    text = (
        "## Next step\n**Press** *Run* now,\nthen wait.\n\n"
        "- the `plan` is frozen\n- <b>41</b> runs\n  follow\n\n1. first\n2. second\n"
        "**never closed"
    )
    shown = str(render_answer(text))
    assert "<p><strong>Next step</strong></p>" in shown
    assert "<p><strong>Press</strong> <em>Run</em> now, then wait.</p>" in shown
    assert (
        "<ul><li>the <code>plan</code> is frozen</li>"
        "<li>&lt;b&gt;41&lt;/b&gt; runs follow</li></ul>" in shown
    )
    assert "<ol><li>first</li><li>second **never closed</li></ol>" in shown
    assert "<b>" not in shown and render_answer(text) == render_answer(text)
