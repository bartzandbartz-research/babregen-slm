# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The workflow through the interface, step by step: does every "next" lead somewhere?

The overview names a next step for every unit. A person at the browser can go on only if that
line offers a way to take the step: a link, a form, or the exact command for a terminal. These
tests walk the states of a unit and of a gate and look at that line, compare the steps of the
interface with the commands of the tutorial ``docs/tutorials/step-by-step.qmd``, and take one
unit from the start page to a complete gate.

Eight of these tests failed against 0.3.1: the row of a gate that waits said neither
"terminal" nor the command, the overview did not reload while it waited, a coding in
progress had no link in the row of its unit, and two next lines had their link only in the
cell above. A helper that cannot reach the state a test needs raises `Precondition`.

Everything here is a FIXTURE in a temporary project; the proposals and ratings are dummy
data. A gate is prepared as the button "Prepare the gate" of the page Study does it, by
``babregen gate prepare`` (here through its function); no page of the gate prints a command.
"""

from __future__ import annotations

import html as _html
import re
from contextlib import contextmanager
from pathlib import Path

import pytest
from babregen import cli, studyfacts, studyplan
from babregen.review import gate
from conftest import UNIT_FILE, core_docs, edit, git
from ui_client import running
from ui_longhelp import MODULE, UNIT, finish, fixture_report, job_id, run_toml
from ui_review_helpers import Browser, SubFlow, address_of

from babregen_slm.ui import status, steps

TUTORIAL = core_docs() / "tutorials" / "step-by-step.qmd"
STEM = "core.calc"


def tutorial() -> str:
    """The step-by-step tutorial of babregen, which the interface is compared with. The
    page is a file of the repository of babregen, so the comparison runs only beside a
    checkout of it."""
    if not TUTORIAL.is_file():
        pytest.skip(f"no checkout of babregen with its tutorial: {TUTORIAL}")
    return TUTORIAL.read_text(encoding="utf-8")


class Precondition(Exception):
    """A state that a test needs was not reached: a failure of the test, never an xfail."""


def need(condition: object, message: str) -> None:
    if not condition:
        raise Precondition(message)


# -- helpers: a browser, and the "next" line of a unit on the overview


@contextmanager
def site(root: Path):
    """A logged-in browser on a server for the project at `root`."""
    with running(root) as server:
        server.app.store.runner.grace = 0.5
        who = Browser(server)
        who.login()
        yield who


def next_line(page: str, module: str = UNIT) -> str:
    """The cell under the row of `module` that starts with ``next:``, as HTML; ``""`` if the
    unit has none."""
    rows = page.split("<tr>")
    for index, row in enumerate(rows):
        first = row.split("</td>")[0]
        if re.sub(r"<[^>]+>", "", first) != module:
            continue
        below = rows[index + 1] if index + 1 < len(rows) else ""
        # the line spans the columns after the first
        found = re.match(r'<td></td><td colspan="7">(next: .*?)</td>', below, re.DOTALL)
        return found.group(1) if found else ""
    raise Precondition(f"the overview has no row for {module}")


def text_of(cell: str) -> str:
    return _html.unescape(re.sub(r"<[^>]+>", " ", cell))


def links(cell: str) -> list[str]:
    return [_html.unescape(h) for h in re.findall(r'<a [^>]*href="([^"]+)"', cell)]


def offers_a_way(cell: str) -> bool:
    """Whether a next line can be acted on: a link, a form, or a command to copy."""
    return bool(links(cell)) or "<form" in cell or "<code>" in cell or "<pre" in cell


def overview(browser: Browser) -> str:
    reply = browser.get("/")
    need(reply.status == 200, f"the overview answers {reply.status}")
    return reply.body


@pytest.fixture
def flow(tmp_path):
    return SubFlow(tmp_path)


@pytest.fixture
def web(flow):
    with site(flow.root) as who:
        yield who


# -- the steps that the overview proposes for a unit


def test_a_fresh_unit_is_sent_to_the_mutation_analysis_by_a_link(flow, web):
    line = next_line(overview(web))
    assert "run the mutation analysis of core.calc" in text_of(line)
    assert f"/step/mutate?unit={UNIT}" in links(line)


def test_a_record_with_an_error_is_sent_to_the_file_and_line_in_the_editor(flow):
    edit(
        flow.root,
        UNIT_FILE,
        'evaluations = ["test_add"]',
        'evaluations = ["test_nope"]',
    )
    with site(flow.root) as web:
        line = next_line(overview(web))
    assert "fix the record" in text_of(line) and "EVAL03" in text_of(line)
    assert any(h.startswith("vscode://file/") and UNIT_FILE in h for h in links(line))


def test_survivors_without_a_study_are_told_that_a_gate_needs_one(flow, web):
    fixture_report(flow.root, survivors=2)
    line = next_line(overview(web))
    assert "the gate for the 2 survivors of core.calc is made in a study" in text_of(
        line
    )
    assert not links(line)  # the step that would refuse is not offered


def test_a_unit_without_survivors_is_sent_to_score_and_local_by_links(flow, web):
    fixture_report(flow.root, survivors=0)
    line = next_line(overview(web))
    assert "judge a candidate or regenerate core.calc" in text_of(line)
    assert {f"/step/score?unit={UNIT}", f"/step/run?unit={UNIT}"} <= set(links(line))


def test_a_rejected_run_without_a_study_is_told_that_a_coding_needs_one(flow, web):
    fixture_report(flow.root, survivors=0)
    run_toml(flow.root / "regen" / "runs" / "2026-01-02-core.calc-score-c")
    line = next_line(overview(web))
    assert "the coding of the rejected runs of core.calc is made in a study" in text_of(
        line
    )
    assert not links(line)  # the step that would refuse is not offered


def test_a_unit_without_a_record_is_sent_to_new_unit_in_its_next_line(flow):
    studyplan.write_ui(flow.root, studyplan.UiConfig())
    with site(flow.root) as web:
        page = overview(web)
    row = {r.module: r for r in status.project_rows(flow.spec)}["samplepkg.app.main"]
    need(not row.has_record, "the sample package app has a record now")
    line = next_line(page, row.module)
    need("write the unit record" in text_of(line), text_of(line))
    need("/step/unit" in page, "the cell of the record no longer links new-unit")
    assert any(h.startswith("/step/unit") for h in links(line)), text_of(line)


def test_a_check_that_cannot_run_is_sent_to_the_check_in_its_next_line(
    flow, web, monkeypatch
):
    def broken(spec, unit):
        raise KeyError("inputs")

    monkeypatch.setattr(status, "check_unit", broken)
    line = next_line(overview(web))
    need("fix the file the check cannot read" in text_of(line), text_of(line))
    assert offers_a_way(line), text_of(line)


def test_a_coding_in_progress_is_linked_from_the_row_of_its_unit(flow, web):
    """As a gate is: not only in the table of the review directories at the foot of the page."""
    fixture_report(flow.root, survivors=0)
    run = "regen/runs/2026-01-02-core.calc-score-c"
    run_toml(flow.root / run)
    page = overview(web)
    found = studyfacts.find_results(flow.root)
    review = status.ReviewDir(
        "coding", "regen/runs/coding/2026-01-03", (STEM,), "started",
        status.REVIEWS["coding"].next("prepare"),
    )  # fmt: skip
    row = {r.module: r for r in status.project_rows(flow.spec, (review,), found)}[UNIT]
    need(row.next == "coding: prepare the coding", f"the row says: {row.next!r}")
    need(next_line(page), "the overview shows no next line for the unit")
    # the row as the overview renders it
    from babregen_slm.ui import routes

    rendered = routes.unit_rows(flow.root, row)
    cell = str(rendered[1][1])
    assert f"/review/{review.id}/" in links(cell), text_of(cell)


# -- the gate on the overview, step by step


def test_the_setup_page_follows_the_gate_from_its_start_to_its_commit(flow, web):
    """What the interface shows changes with each step of the gate, on a plain reload, and
    every line links the page of the gate."""
    flow.started()
    address = address_of(web, "gate")
    seen = []

    def look(step: str) -> None:
        line = next_line(overview(web))
        seen.append(text_of(line))
        assert f"next: gate: {status.REVIEWS['gate'].next(step)}" in text_of(line), step
        assert address in links(line), step

    look("prepare")
    flow.prepare()
    look("intake")
    gate.intake(flow.spec, flow.dir, flow.export())
    look("commit")
    assert len(set(seen)) == 3


def test_a_row_of_an_unsealed_gate_says_to_prepare_it_and_links_its_page(flow, web):
    """The row says that the gate is prepared, and it names no terminal and no operator."""
    flow.started()
    line = next_line(overview(web))
    need("This step is taken on the page of the gate." in text_of(line), text_of(line))
    need(address_of(web, "gate") in links(line), "the row does not link the gate")
    assert "next: gate: prepare the gate" in text_of(line)
    assert "terminal" not in text_of(line) and "operator" not in text_of(line)


def test_no_page_reloads_itself_for_a_gate_that_is_not_sealed(flow, web):
    """Nobody changes the state of the gate between two requests: the button of the page
    Study prepares it, and its job page reloads while it runs. The page of the gate and the
    setup page stay still (the page Study: test_regen_eval_ui_study_pages).
    """
    flow.started()
    address = address_of(web, "gate")
    need('data-refresh="0"' in web.get(address).body, "the gate page reloads itself")
    need('<body data-refresh="0"' in overview(web), "the setup page reloads itself")


# -- the interface against the tutorial


KINDS = {
    ("add", "decision"): "add-decision",
    ("add", "intent"): "add-intent",
    ("add", "consumer"): "add-consumer",
    ("add", "deviation"): "add-deviation",
    ("help", "example"): "example",
    ("help", "schema"): "schema",
}
"""A command with a kind, and the step of the interface that runs it."""


def _tutorial_calls() -> list[tuple[str, list[str]]]:
    """Every command that the tutorial runs, with the options it passes: found as the first
    command name in a quoted argument list, with the quoted ``--options`` up to the next.
    A command with kinds is one step of the interface for each kind: ``add intent`` is the
    step ``add-intent``, and ``help example`` is the step ``example``.
    """
    commands = set(cli.build_parser()._subparsers._group_actions[0].choices)
    text = tutorial()
    calls: list[tuple[str, list[str]]] = []
    # A quoted part of a path (``root / "runs" / name``) is no command: babregen 0.30.0 has
    # the command ``runs``, and the tutorial names the directory of that name.
    for token in re.findall(r'(?<!/ )"((?:--)?[a-z][a-z-]*)"', text):
        if calls and (calls[-1][0], token) in KINDS and not calls[-1][1]:
            calls[-1] = (KINDS[calls[-1][0], token], [])
        elif token in commands:
            calls.append((token, []))
        elif token in ("--version", "--root"):  # options of babregen, not of a command
            continue
        elif token.startswith("--") and calls:
            calls[-1][1].append(token)
    return calls


def _summary_commands() -> set[str]:
    """The commands of the summary table of the tutorial (``babregen NAME`` in backticks),
    each as the step of the interface: a command with kinds is one step for each kind.
    """
    text = tutorial().split("## Summary")[1]
    found = re.findall(r"`babregen ([a-z-]+)(?: ([a-z]+))?", text)
    return {KINDS.get((name, kind), name) for name, kind in found}


def test_the_tutorial_is_read_as_expected():
    """A guard for the two tests below: if the tutorial is rewritten so that the parser finds
    nothing, they must not pass on an empty list."""
    ran = {name for name, _ in _tutorial_calls()}
    assert {"check", "unit", "mutate", "score", "add-intent"} <= ran
    assert len(_summary_commands()) >= 12


def test_every_command_of_the_tutorial_is_a_step_of_the_interface():
    wanted = _summary_commands() | {name for name, _ in _tutorial_calls()}
    assert wanted - set(steps.STEPS) == set()


OTHER_WAY = {
    ("add-consumer", "--dry-run"): "a writer always shows a preview before it writes",
    ("add-decision", "--dry-run"): "a writer always shows a preview before it writes",
    ("add-intent", "--dry-run"): "a writer always shows a preview before it writes",
    ("check", "--format"): "the findings are shown as a table; JSON is for scripts",
    ("check", "--compact"): "the step Compaction lists the candidates",
    ("check", "--measures"): "the step Measures shows the table",
    ("why", "--bundle"): "the step Context shows the bundle",
    (
        "score",
        "--out",
    ): "the interface names the run directory and never overwrites one",
    ("run", "--help"): "the form shows the options",
}
"""Options of the tutorial that have no field, each with the way the interface covers it."""

RENAMED = {
    ("add-intent", "--evaluation"): "evaluations",
    ("add-intent", "--decision"): "decisions",
    ("add-decision", "--approved-by"): "approved_by",
}
"""Options whose field has another name."""


def test_every_option_the_tutorial_passes_has_a_field_or_a_stated_other_way():
    missing = []
    for name, options in _tutorial_calls():
        fields = (
            {f.name for f in steps.STEPS[name].fields} if name in steps.STEPS else set()
        )
        for option in options:
            field = RENAMED.get((name, option), option[2:].replace("-", "_"))
            if field not in fields and (name, option) not in OTHER_WAY:
                missing.append(f"{name} {option}")
    assert sorted(set(missing)) == []


def test_an_archived_candidate_can_be_chosen_to_be_judged_again(flow):
    """The tutorial judges a candidate again that lies in the archive of a run."""
    archived = "regen/runs/2026-01-02-core.calc-local/calc-1.py"
    (flow.root / archived).parent.mkdir(parents=True)
    (flow.root / archived).write_text((flow.root / MODULE).read_text())
    git(flow.root, "add", archived)
    git(flow.root, "commit", "-q", "-m", "an archived candidate")
    with site(flow.root) as web:
        form = web.get(f"/step/score?unit={UNIT}").body
    assert f'value="{archived}"' in form


# -- one unit from the start page to its gate (slow: a real mutation analysis)


def start_long(browser: Browser, step: str, fields: dict) -> str:
    """Preview a long step, then press the start button of the follow-up form."""
    shown = browser.post(f"/step/{step}", {**fields, "phase": "preview"})
    need(shown.status == 303, shown.body[:300])
    page = browser.get(shown.headers["location"]).body
    form = re.search(
        rf'<form method="post" action="/step/{step}">(.*?)</form>', page, re.DOTALL
    )
    need(form, f"the preview of {step} has no start button")
    posted = {
        n: _html.unescape(v)
        for n, v in re.findall(r'name="([a-z0-9_]+)" value="([^"]*)"', form.group(1))
    }
    posted.pop("token")
    return job_id(browser.post(f"/step/{step}", posted))


@pytest.mark.slow
def test_one_unit_from_the_start_page_to_its_gate(tmp_path):
    """Every step is found from what the interface shows: the next line of the overview
    sends the unit to the mutation analysis and, with survivors, to the preparation of the
    gate, which is a step of a study."""
    flow = SubFlow(tmp_path)
    git(flow.root, "rm", "-q", "regen/ui.toml")
    git(flow.root, "commit", "-q", "-m", "no regen/ui.toml yet")
    with site(flow.root) as web:
        # the project has no regen/ui.toml: the overview lists its modules all the same
        assert "samplepkg.core" in web.get("/").body
        line = next_line(overview(web))
        (step,) = [h for h in links(line) if h.startswith("/step/mutate")]
        assert web.get(step).status == 200
        mutated = finish(web, start_long(web, "mutate", {"unit": UNIT}))
        assert mutated.exit_class in ("ok", "result"), mutated.summary
        line = next_line(overview(web))
        assert "is made in a study" in text_of(line), text_of(line)
        assert not [h for h in links(line) if h.startswith("/step/gate-prepare")]
