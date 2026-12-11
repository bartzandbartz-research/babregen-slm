# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The drafts of records: babregen writes them, an existing record is never replaced, and
the records of a study with results take no new item."""

from __future__ import annotations

import pytest
from babregen import load_spec
from babregen.spec import SpecError
from ui_study_help import name_the_study, run

from babregen_slm import authoring
from babregen_slm.authoring import DecisionDraft, IntentDraft
from babregen_slm.lmstudio import LmStudioClient

ITEM = IntentDraft(
    id="",
    scope="add",
    invariant="add returns the sum of its two arguments for all integers.",
    reason="A regenerated module that rounds or truncates would pass a weak test.",
)


def decision(ident: str) -> DecisionDraft:
    return DecisionDraft(
        decision_id=ident,
        title="A title",
        date_str="2026-12-11",
        status="active",
        driver="What forced it.",
        decision="What was decided.",
        approved_by="tester",
    )


def snapshot(root):
    return {p: p.read_bytes() for p in (root / "regen").rglob("*") if p.is_file()}


@pytest.mark.parametrize(
    "unit", ["../x", "a/b", "core..calc", "", "core.calc.py/..", "/etc"]
)
def test_a_unit_is_a_dotted_name_and_never_a_path(repo, unit):
    with pytest.raises(ValueError, match="is not a unit"):
        authoring.inspect_unit_ast(repo, unit)


def test_the_module_is_parsed_and_never_imported(repo):
    marker = repo / "imported.txt"
    module = repo / "src/samplepkg/core/calc.py"
    module.write_text(
        module.read_text() + f"\nopen({str(marker)!r}, 'w').write('x')\n",
    )
    found = authoring.inspect_unit_ast(repo, "core.calc")
    assert found.module_path == module and found.public_signatures
    assert not marker.exists()


def test_a_decision_record_that_exists_is_never_replaced(repo):
    spec = load_spec(repo)
    existing = min(spec.decisions)
    before = snapshot(repo)
    with pytest.raises(SpecError):
        authoring.write_decision(spec, decision(existing))
    assert snapshot(repo) == before
    for odd in ("../escape", "a/b", ""):
        with pytest.raises(SpecError):
            authoring.write_decision(spec, decision(odd))
    assert snapshot(repo) == before
    assert not (repo / "regen" / "escape.toml").exists()


def test_a_new_decision_and_a_new_item_are_written_by_babregen(repo):
    spec = load_spec(repo)
    before = snapshot(repo)
    dry = authoring.write_decision(spec, decision("a-new-one"), dry_run=True)
    assert not dry.written and snapshot(repo) == before
    done = authoring.write_decision(spec, decision("a-new-one"))
    assert done.created and done.path == repo / "regen/decisions/a-new-one.toml"
    (wrote,) = authoring.write_intents(load_spec(repo), "core.calc", [ITEM])
    assert wrote.written and "add returns the sum" in wrote.path.read_text()
    load_spec(repo)  # the records still load


def test_an_item_with_an_unknown_evaluation_is_refused_by_babregen(repo):
    before = snapshot(repo)
    bad = IntentDraft(
        "", "add", ITEM.invariant, ITEM.reason, evaluations=("test_no_such_test",)
    )
    with pytest.raises(SpecError, match="test_no_such_test"):
        authoring.write_intents(load_spec(repo), "core.calc", [bad])
    assert snapshot(repo) == before


def test_the_records_of_a_study_with_results_take_no_new_item(sub):
    name_the_study(sub)
    spec = load_spec(sub)
    assert authoring.frozen(spec) == ""
    run(sub, "core.calc-seed1-try1", 1, accepted=True)
    assert "frozen with the first result" in authoring.frozen(spec)
    before = snapshot(sub)
    with pytest.raises(SpecError, match="no intent item is written"):
        authoring.write_intents(spec, "core.calc", [ITEM])
    with pytest.raises(SpecError, match="no intent item is written"):
        authoring.write_intents(spec, "core.calc", [ITEM], dry_run=True)
    assert snapshot(sub) == before


def test_the_author_drafts_without_a_model_server(repo):
    author = authoring.SlmAuthor(LmStudioClient(mock=True), None)
    found = authoring.inspect_unit_ast(repo, "core.calc")
    items, source, _ = author.suggest_intent_items(
        "core.calc", "keep the sum exact", inspection=found
    )
    assert items and source == "mock"
    text = authoring.render_intent_toml(items, existing_ids=found.existing_intent_ids)
    assert "[[intent]]" in text
