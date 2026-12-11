# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The workflow through the interface, step by step: does every "next" lead somewhere?

The overview names a next step for every unit. A person at the browser can go on only if that
line offers a way to take the step: a link, a form, or the exact command for a terminal. These
tests walk the states of a unit and of a gate and look at that line, compare the steps of the
interface with the commands of the tutorial ``docs/tutorials/step-by-step.qmd``, and take one
unit from the start page to a complete gate.

Eight of these tests failed against 0.3.1: the row of a gate that waits for the operator said
neither "terminal" nor the command, the overview did not reload while it waited, a coding in
progress had no link in the row of its unit, and two next lines had their link only in the
cell above. A helper that cannot reach the state a test needs raises `Precondition`.

Everything here is a FIXTURE in a temporary project; the proposals and ratings are dummy
data. The operator steps of a gate run exactly the commands that the page of the gate prints.
"""

from __future__ import annotations

import html as _html
import re
import shlex
from contextlib import chdir, contextmanager
from pathlib import Path

import pytest
from babregen import cli, studyfacts, studyplan
from babregen.review import gate
from conftest import UNIT_FILE, core_docs, edit, git
from ui_client import running
from ui_longhelp import MODULE, UNIT, finish, fixture_report, job_id, run_toml
from ui_review_helpers import Browser, SubFlow, address_of, give, press, wait_job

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
    reply = browser.get("/overview")
    need(reply.status == 200, f"the overview answers {reply.status}")
    return reply.body


@pytest.fixture
def flow(tmp_path):
    return SubFlow(tmp_path)


@pytest.fixture
def web(flow):
    with site(flow.root) as who:
        yield who


def start_gate(web: Browser, flow: SubFlow) -> str:
    """The person starts the gate from a committed mutation report; the address of its page."""
    done = wait_job(
        web, web.post("/step/gate-start", {"reports": flow.mutation_report()})
    )
    need(done.exit_class == "ok", done.summary)
    flow.dir = flow.root / done.files[0].rsplit("/", 1)[0]
    return address_of(web, "gate")


def printed_command(page: str, word: str) -> list[str]:
    """The arguments of the ``babregen gate <word> DIR`` line that a gate page prints."""
    found = re.search(
        rf'<pre class="log">uv run (babregen gate {word} [^<]+)</pre>', page
    )
    need(found, f"the page of the gate prints no command for {word}")
    return shlex.split(_html.unescape(found.group(1)))[1:]


def operator_runs(flow: SubFlow, page: str, word: str) -> None:
    """The operator copies the command from the page into a terminal in the project root."""
    with chdir(flow.root):
        code = cli.main(printed_command(page, word))
    need(code == 0, f"babregen gate {word} ended with code {code}")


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


def test_survivors_without_a_gate_are_sent_to_gate_start_by_a_link(flow, web):
    fixture_report(flow.root, survivors=2)
    line = next_line(overview(web))
    assert "start the gate for the 2 survivors of core.calc" in text_of(line)
    assert f"/step/gate-start?unit={UNIT}" in links(line)


def test_a_unit_without_survivors_is_sent_to_score_and_local_by_links(flow, web):
    fixture_report(flow.root, survivors=0)
    line = next_line(overview(web))
    assert "judge a candidate or regenerate core.calc" in text_of(line)
    assert {f"/step/score?unit={UNIT}", f"/step/local?unit={UNIT}"} <= set(links(line))


def test_a_rejected_run_is_sent_to_coding_start_by_a_link(flow, web):
    fixture_report(flow.root, survivors=0)
    run_toml(flow.root / "regen" / "runs" / "2026-01-02-core.calc-score-c")
    line = next_line(overview(web))
    assert "code the failure of the rejected run" in text_of(line)
    assert f"/step/coding-start?unit={UNIT}" in links(line)


def test_a_unit_without_a_record_is_sent_to_new_unit_in_its_next_line(flow):
    studyplan.write_ui(
        flow.root, studyplan.UiConfig(("samplepkg.core", "samplepkg.app"))
    )
    with site(flow.root) as web:
        page = overview(web)
    row = status.pilot_status(flow.spec, ("samplepkg.app",))[0].rows[0]
    need(not row.has_record, "the sample package app has a record now")
    line = next_line(page, row.module)
    need("write the unit record" in text_of(line), text_of(line))
    need("/step/new-unit" in page, "the cell of the record no longer links new-unit")
    assert any(h.startswith("/step/new-unit") for h in links(line)), text_of(line)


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
        status.CODING_NEXT["page"],
    )  # fmt: skip
    (pilot,) = status.pilot_status(flow.spec, ("samplepkg.core",), (review,), found)
    row = pilot.rows[0]
    need(row.next == "coding: build the next page", f"the row says: {row.next!r}")
    need(next_line(page), "the overview shows no next line for the unit")
    # the row as the overview renders it
    from babregen_slm.ui import routes

    rendered = routes.unit_rows(flow.root, row)
    cell = str(rendered[1][1])
    assert f"/review/{review.id}/" in links(cell), text_of(cell)


# -- the gate on the overview, operator step by operator step


def test_the_overview_follows_the_gate_after_each_operator_step(flow, web):
    """What the interface shows changes with each step that the operator takes in a terminal,
    on a plain reload, and every line links the page of the gate."""
    address = start_gate(web, flow)
    seen = []

    def look(step: str) -> None:
        line = next_line(overview(web))
        seen.append(text_of(line))
        assert f"next: gate: {status.GATE_NEXT[step]}" in text_of(line), step
        assert address in links(line), step

    look("write-first")
    flow.write_first()
    look("assign")
    operator_runs(flow, web.get(address).body, "assign")
    look("write-second")
    flow.write_second()
    look("seal")
    operator_runs(flow, web.get(address).body, "seal")
    look("commit-seal")
    assert len(set(seen)) == 5


@pytest.mark.parametrize("step", ["write-first", "write-second"])
def test_a_row_that_waits_for_an_agent_says_that_the_step_is_taken_in_a_terminal(
    flow, web, step
):
    """This is the line that stopped the owner at mathregen.primes in 0.3.1: it said "waiting
    for the operator" and "open the gate", and not that somebody has to act in a terminal.
    """
    address = start_gate(web, flow)
    if step == "write-second":
        flow.write_first()
        operator_runs(flow, web.get(address).body, "assign")
    line = next_line(overview(web))
    need(status.GATE_NEXT[step] in text_of(line), text_of(line))
    need("waiting for:" in text_of(line), text_of(line))
    need(address in links(line), "the row no longer links the page of the gate")
    assert "terminal" in text_of(line), text_of(line)


@pytest.mark.parametrize("word", ["assign", "seal"])
def test_a_row_that_waits_for_a_command_shows_the_command_with_its_directory(
    flow, web, word
):
    address = start_gate(web, flow)
    flow.write_first()
    if word == "seal":
        operator_runs(flow, web.get(address).body, "assign")
        flow.write_second()
    command = " ".join(
        ["uv", "run", "babregen", *printed_command(web.get(address).body, word)]
    )
    need(command.endswith(flow.dir.relative_to(flow.root).as_posix()), command)
    line = next_line(overview(web))
    need(status.GATE_NEXT[word] in text_of(line), text_of(line))
    assert command in text_of(line), text_of(line)


def test_the_overview_reloads_itself_while_a_gate_waits_for_the_operator(flow, web):
    """The operator changes the state without a request, so the overview, where the person
    usually is, looks again by itself, as the page of the gate does."""
    address = start_gate(web, flow)
    need('data-refresh="5"' in web.get(address).body, "the gate page does not reload")
    assert re.search(r'<body data-refresh="[1-9]', overview(web))


def test_a_seal_that_cannot_be_pushed_does_not_end_the_gate(flow, web):
    """A push is asked for only while the branch has an upstream. Who cannot push there is
    offered a new branch without an upstream, and there the next step is the blind page.
    """
    flow.upstream()
    address = start_gate(web, flow)
    flow.write_first()
    operator_runs(flow, web.get(address).body, "assign")
    flow.write_second()
    operator_runs(flow, web.get(address).body, "seal")
    page = web.get(address).body
    assert "A push is needed only if the branch has an upstream" in page
    done = wait_job(web, press(web, address, "commit", page))
    need(done.exit_class == "ok", done.summary)
    page = web.get(address).body
    assert "<h2>Next: push the commit of seal.toml" in page
    assert "continue on a new branch without one" in page
    assert "Continue without a push" in page and "main-unpushed" in page
    before = git(flow.outer, "rev-parse", "HEAD")
    done = wait_job(web, press(web, address, "branch", page))
    assert done.exit_class == "ok", done.summary
    assert git(flow.outer, "symbolic-ref", "--short", "HEAD").strip() == "main-unpushed"
    assert git(flow.outer, "rev-parse", "HEAD") == before
    assert git(flow.outer, "rev-parse", "main") == before  # the old branch is unchanged
    assert web.get(f"/jobs/{done.id}").status == 200
    page = web.get(address).body
    assert "Continue without a push" not in page
    assert "push the commit of seal.toml" not in page
    assert "Build the blind page" in page
    done = wait_job(web, press(web, address, "page", page))
    assert done.exit_class == "ok", done.summary
    assert "pushed = false" in (flow.dir / "gate-blind.html").read_text(
        encoding="utf-8"
    )


def test_the_page_of_a_waiting_gate_holds_everything_the_operator_needs(flow, web):
    """The page behind "open the gate" has the rest: the prompt for the
    agent, the file it writes and the command that follows, each with the directory."""
    address = start_gate(web, flow)
    rel = flow.dir.relative_to(flow.root).as_posix()
    page = web.get(address).body
    assert f"Follow {rel}/BRIEF-first.md exactly." in page
    assert f"<code>{rel}/sealed/first.toml</code>" in page
    assert printed_command(page, "assign") == ["gate", "assign", rel]
    assert "terminal" in page


# -- the interface against the tutorial


def _tutorial_calls() -> list[tuple[str, list[str]]]:
    """Every command that the tutorial runs, with the options it passes: found as the first
    command name in a quoted argument list, with the quoted ``--options`` up to the next.
    """
    commands = set(cli.build_parser()._subparsers._group_actions[0].choices)
    text = tutorial()
    calls: list[tuple[str, list[str]]] = []
    for token in re.findall(r'"((?:--)?[a-z][a-z-]*)"', text):
        if token in commands:
            calls.append((token, []))
        elif token.startswith("--") and calls:
            calls[-1][1].append(token)
    return calls


def _summary_commands() -> set[str]:
    """The commands of the summary table of the tutorial (``babregen NAME`` in backticks)."""
    text = tutorial().split("## Summary")[1]
    return set(re.findall(r"`babregen ([a-z-]+)", text))


def test_the_tutorial_is_read_as_expected():
    """A guard for the two tests below: if the tutorial is rewritten so that the parser finds
    nothing, they must not pass on an empty list."""
    ran = {name for name, _ in _tutorial_calls()}
    assert {"check", "new-unit", "mutate", "score", "add-intent"} <= ran
    assert len(_summary_commands()) >= 12


def test_every_command_of_the_tutorial_is_a_step_of_the_interface():
    wanted = _summary_commands() | {name for name, _ in _tutorial_calls()}
    assert wanted - set(steps.STEPS) == set()


OTHER_WAY = {
    ("add-consumer", "--dry-run"): "a writer always shows a preview before it writes",
    ("new-decision", "--dry-run"): "a writer always shows a preview before it writes",
    ("add-intent", "--dry-run"): "a writer always shows a preview before it writes",
    ("check", "--format"): "the findings are shown as a table; JSON is for scripts",
    (
        "score",
        "--out",
    ): "the interface names the run directory and never overwrites one",
    ("local", "--help"): "the form shows the options",
}
"""Options of the tutorial that have no field, each with the way the interface covers it."""

RENAMED = {
    ("add-intent", "--evaluation"): "evaluations",
    ("add-intent", "--decision"): "decisions",
    ("new-decision", "--approved-by"): "approved_by",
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


# -- one unit from the start page to a complete gate (slow: a real mutation analysis)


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


def commit_from_job(browser: Browser, job: str) -> None:
    """Press the commit button on the page of a job."""
    page = browser.get(f"/jobs/{job}").body
    action = re.search(r'action="(/commit/[^"]+)"', page)
    digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page)
    assert action and digest, "the page of the job offers no commit"
    done = finish(
        browser, job_id(browser.post(action.group(1), {"digest": digest.group(1)}))
    )
    assert done.exit_class == "ok", done.summary


def follow(line: str, start: str) -> str:
    """The one link of a next line that starts with `start`: the person clicks it."""
    found = [h for h in links(line) if h.startswith(start)]
    assert len(found) == 1, (start, text_of(line))
    return found[0]


@pytest.mark.slow
def test_one_unit_from_the_start_page_to_a_complete_gate(flow):
    """Every step is found from what the interface shows: the next line of the overview, the
    buttons of the pages, and for the operator the prompt and the commands that the page of
    the gate prints. Nothing is known from outside but the dummy proposals and ratings.
    """
    flow.upstream()
    git(flow.root, "rm", "-q", "regen/ui.toml")
    git(flow.root, "commit", "-q", "-m", "no pilots chosen yet")
    git(flow.root, "push", "-q")
    with site(flow.root) as web:
        # the start page: choose the pilot, commit the choice
        assert "samplepkg.core" in web.get("/").body
        assert "No pilot is chosen yet" in web.get("/overview").body
        chosen = web.post("/pilots", {"pilot": "samplepkg.core"})
        done = wait_job(web, chosen)
        assert done.exit_class == "ok", done.summary
        commit_from_job(web, done.id)
        # the overview sends the unit to the mutation analysis
        line = next_line(overview(web))
        step = follow(line, "/step/mutate")
        assert web.get(step).status == 200
        mutated = finish(web, start_long(web, "mutate", {"unit": UNIT}))
        assert mutated.exit_class in ("ok", "result"), mutated.summary
        report = mutated.files[0]
        commit_from_job(web, mutated.id)
        # survivors: the overview sends the unit to gate start, whose form lists the report
        line = next_line(overview(web))
        assert "start the gate for the" in text_of(line), text_of(line)
        form = web.get(follow(line, "/step/gate-start")).body
        assert f'value="{report}"' in form
        started = wait_job(web, web.post("/step/gate-start", {"reports": report}))
        assert started.exit_class == "ok", started.summary
        flow.dir = flow.root / started.files[0].rsplit("/", 1)[0]
        rel = flow.dir.relative_to(flow.root).as_posix()
        # the overview sends the unit to the page of its gate
        address = follow(next_line(overview(web)), "/review/gate-")
        # the operator: first agent, assign, second agent, seal, as the page says
        page = web.get(address).body
        assert f"Follow {rel}/BRIEF-first.md exactly." in page
        flow.write_first()
        operator_runs(flow, web.get(address).body, "assign")
        page = web.get(address).body
        assert f"Follow {rel}/BRIEF-second.md exactly." in page
        flow.write_second()
        operator_runs(flow, web.get(address).body, "seal")
        # the rater: commit and push the seal, then page, rating, intake and commit per stage
        for action in ("commit", "push"):
            done = wait_job(web, press(web, address, action))
            assert done.exit_class == "ok", (action, done.summary)
        stages = []
        for stage in ("blind", "second", "third"):
            page = web.get(address).body
            if f"Build the {stage} page" not in page:
                break
            stages.append(stage)
            done = wait_job(web, press(web, address, "page", page))
            assert done.exit_class == "ok", (stage, done.summary)
            assert web.get(f"{address}gate-{stage}.html").status == 200
            taken = wait_job(web, give(web, address, flow.export(stage)))
            assert taken.exit_class == "ok", (stage, taken.summary)
            done = wait_job(web, press(web, address, "commit"))
            assert done.exit_class == "ok", (stage, done.summary)
        assert len(stages) >= 2, stages
        # complete: on the page of the gate, in its check and on the overview
        assert "Nothing: the gate is complete." in web.get(address).body
        checked = wait_job(web, web.post("/step/gate-check", {"dir": rel}))
        assert checked.exit_class == "ok", checked.summary
        assert not gate.check(flow.spec, flow.dir).problems
        page = overview(web)
        line = next_line(page)
        assert "judge a candidate or regenerate core.calc" in text_of(line)
        assert follow(line, "/step/score") and follow(line, "/step/local")
        assert git(flow.root, "status", "--porcelain") == ""
