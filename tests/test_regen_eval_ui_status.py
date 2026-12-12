# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The overview: the state of every unit of the pilots and of the review directories."""

from __future__ import annotations

import hashlib
import re
import shutil

import pytest
from babregen import load_spec, run_checks, studyfacts, studyplan
from babregen.review import _engine, coding, gate, vocab
from conftest import GOOD_CALC, UNIT_FILE, edit, git
from gate_project import REPORT, UNIT, Flow, write_report
from ui_client import Client, running
from ui_longhelp import (
    MODULE,
    fixture_report,
    run_toml,
)
from ui_study_help import run

from babregen_slm.ui import html, status

pytestmark = pytest.mark.regen


def rows(spec, pilots=("samplepkg.core", "samplepkg.app"), reviews=()):
    found = studyfacts.find_results(spec.root)
    reviews = reviews or status.review_dirs(spec, found)
    out = status.pilot_status(spec, pilots, reviews, found)
    return {r.module: r for p in out for r in p.rows}


def cells(row):
    return dict(zip(status.COLUMNS, row.cells, strict=True))


def test_a_unit_without_a_record_waits_for_new_unit(repo):
    row = rows(load_spec(repo))["samplepkg.app.main"]
    assert cells(row)["record"] == status.Cell("none", "result", "new-unit")
    assert [c.text for c in row.cells[1:]] == ["waits"] * 6
    assert (
        row.next == "write the unit record of samplepkg.app.main" and not row.has_record
    )


def test_a_clean_unit_proposes_the_mutation_before_anything_else(repo):
    row = rows(load_spec(repo))[UNIT]
    c = cells(row)
    assert (c["record"].text, c["check"].text, c["deletion"].text) == (
        "ok",
        "ok",
        "regenerable",
    )
    assert c["mutation"] == status.Cell("not run", "", "mutate")
    assert c["run"] == status.Cell("not run", "", "score")
    assert row.next == "run the mutation analysis of core.calc" and row.go == (
        "mutate",
    )
    assert row.record == "regen/units/core.calc.toml" and not row.blocked
    assert c["check"].step == "check" and c["deletion"].step == "deletion-test"


def test_a_record_with_an_error_blocks_the_rest_with_its_reason(repo):
    edit(repo, UNIT_FILE, 'evaluations = ["test_add"]', 'evaluations = ["test_nope"]')
    row = rows(load_spec(repo))[UNIT]
    c = cells(row)
    assert c["check"].text == "1 errors" and c["check"].kind == "failed"
    assert [x.text for x in row.cells[2:]] == ["waits"] * 5
    assert re.fullmatch(
        r"check finds 1 errors in regen/units/core\.calc\.toml\. The first is at line \d+: "
        r"EVAL03 .*\. Fix it in VS Code, then run check\.",
        row.blocked,
    )
    assert row.where[0] == "regen/units/core.calc.toml" and row.where[1]


def test_an_undeclared_dependent_is_a_gap_that_blocks_with_its_reason(repo):
    (repo / "scripts").mkdir()
    (repo / "scripts" / "use_it.py").write_text("from samplepkg.core import calc\n")
    row = rows(load_spec(repo))[UNIT]
    assert cells(row)["check"].kind == "failed"
    assert "DELETE01" in row.blocked and "scripts/use_it.py" in row.blocked
    assert row.next == "fix the record" and row.where[0]


def test_a_mutation_report_that_is_found_is_shown_with_its_survivors(tmp_path):
    flow = Flow(tmp_path)
    write_report(
        flow.root, 3, "regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml"
    )
    row = rows(flow.spec)[UNIT]
    assert (
        cells(row)["mutation"].text.endswith(" of 4")
        and cells(row)["mutation"].kind == "result"
    )
    assert "start the gate for the 3 survivors of core.calc" in row.next
    assert row.go == ("gate-start",)
    write_report(
        flow.root, 0, "regen/runs/mutate/2026-01-02-core.calc-abcdef123456.toml"
    )
    assert cells(rows(flow.spec)[UNIT])["gate"] == status.Cell("none needed", "ok")


def test_a_gate_directory_shows_stage_next_step_and_the_reason_of_status(tmp_path):
    flow = Flow(tmp_path)
    write_report(
        flow.root, 3, "regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml"
    )
    flow.start()
    spec = flow.spec
    (review,) = status.review_dirs(spec)
    truth = gate.status(spec, spec.root / review.path)
    assert (review.kind, review.stage) == ("gate", "started") == ("gate", truth.stage)
    assert (
        review.next == status.GATE_NEXT["write-first"]
        and review.blocked == truth.blocked
    )
    assert review.blocked == "The first agent has not written its proposal yet."
    assert review.facts == (
        "3 survivors",
    )  # the number of drawn mutants waits for stage two
    row = rows(spec, reviews=(review,))[UNIT]
    assert cells(row)["gate"].text == "started"
    assert row.next == f"gate: {review.next}" and row.blocked == review.blocked
    assert (row.review, row.label) == (review.id, "waiting for")


def test_only_the_two_agent_steps_of_a_gate_wait_and_a_refusal_is_blocked(tmp_path):
    flow = Flow(tmp_path)
    write_report(
        flow.root, 3, "regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml"
    )
    flow.start()
    labels = {}

    def look():
        (review,) = status.review_dirs(flow.spec)
        assert rows(flow.spec, reviews=(review,))[UNIT].label == review.label
        labels[review.raw.next_step] = review.label

    look()
    flow.write_first()
    look()
    gate.assign(flow.spec, flow.dir)
    look()
    flow.write_second()
    look()
    gate.seal(flow.spec, flow.dir)
    look()
    waiting = {step for step, label in labels.items() if label == "waiting for"}
    assert waiting == {"write-first", "write-second"}
    # the commit that the reason asks for is the next step itself: it is to do, not blocked
    assert labels["commit-seal"] == "to do"
    studyplan.write_ui(
        flow.root, studyplan.UiConfig(("samplepkg.core", "samplepkg.app"))
    )
    with running(flow.root) as srv:
        browser = Client(srv)
        browser.login()
        page = browser.get("/overview").body
    assert "to do: " in page and "blocked: " not in page
    assert "This step is taken on the page of the gate." in page


def test_the_text_of_the_overview_is_the_text_of_the_status(tmp_path):
    flow = Flow(tmp_path)
    flow.start()
    flow.write_first()
    spec = flow.spec
    (review,) = status.review_dirs(spec)
    assert review.stage == "first-written" and review.blocked == ""
    assert review.next == status.GATE_NEXT["assign"]
    for sealed in (flow.dir / "sealed").iterdir():
        sealed.unlink()
    assert status.review_dirs(spec)[0].stage == "started"


def test_a_gate_of_another_version_says_why(tmp_path):
    flow = Flow(tmp_path)
    flow.start()
    gate_toml = flow.dir / "gate.toml"
    gate_toml.write_text(
        gate_toml.read_text().replace(
            re.search(r'babregen_version = "([^"]+)"', gate_toml.read_text()).group(1),
            "0.0.1",
        )
    )
    (review,) = status.review_dirs(flow.spec)
    assert review.stage == "other-version"
    assert review.blocked == gate.status(flow.spec, flow.root / review.path).blocked
    assert "use babregen 0.0.1" in review.blocked and review.label == "blocked"


def test_a_review_directory_that_cannot_be_read_is_shown_not_hidden(tmp_path):
    flow = Flow(tmp_path)
    flow.start()
    (flow.dir / "gate.toml").write_text("format = 1\nsurprise = 1\n")
    (review,) = status.review_dirs(flow.spec)
    assert review.stage == "unreadable" and review.blocked


def test_the_words_cover_every_step_of_the_status_vocabularies():
    assert set(status.GATE_NEXT) == set(vocab.GATE_STEPS)
    assert set(status.CODING_NEXT) == set(vocab.CODING_STEPS)
    assert all(
        text and text[0].islower()
        for text in (*status.GATE_NEXT.values(), *status.CODING_NEXT.values())
    )


def test_nothing_below_sealed_or_proposals_is_entered(tmp_path):
    flow = Flow(tmp_path)
    flow.start()
    for banned in ("sealed", "proposals"):
        trap = flow.dir / banned / "deep"
        trap.mkdir(parents=True, exist_ok=True)
        (trap / "run.toml").write_text('unit = "calc"\n')
        (trap / "gate.toml").write_text("format = 1\n")
    found = studyfacts.find_results(flow.root)
    assert found.runs == [] and found.gates == [
        flow.dir.relative_to(flow.root).as_posix()
    ]


def test_a_run_and_a_coding_directory_are_found_by_their_manifests(repo):
    (repo / "regen" / "runs" / "2026-01-01-calc-score-c").mkdir(parents=True)
    (repo / "regen" / "runs" / "2026-01-01-calc-score-c" / "run.toml").write_text(
        'unit = "core.calc"\nstatus = "completed"\naccepted = false\n'
    )
    (repo / "regen" / "runs" / "coding" / "d").mkdir(parents=True)
    (repo / "regen" / "runs" / "coding" / "d" / "coding.toml").write_text(
        "format = 1\n"
    )
    spec = load_spec(repo)
    assert cells(rows(spec)[UNIT])["run"] == status.Cell("rejected", "result")
    assert studyfacts.find_results(repo).codings == ["regen/runs/coding/d"]
    (review,) = status.review_dirs(
        spec
    )  # a coding.toml that fails its format shows as unreadable
    assert (review.kind, review.stage) == ("coding", "unreadable")
    assert coding and _engine


def test_the_overview_page_shows_the_table_the_reasons_and_the_review_directories(
    tmp_path,
):
    flow = Flow(tmp_path)
    studyplan.write_ui(
        flow.root, studyplan.UiConfig(("samplepkg.core", "samplepkg.app"))
    )
    write_report(
        flow.root, 3, "regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml"
    )
    flow.start()
    with running(flow.root) as srv:
        browser = Client(srv)
        browser.login()
        page = browser.get("/overview").body
    for column in status.COLUMNS:
        assert f"<th>{column}</th>" in page
    assert (
        "next: gate: waiting for the operator: the first agent writes its proposal"
        in page
    )
    assert "waiting for: The first agent has not written its proposal yet." in page
    assert "blocked: The first agent" not in page
    # the unit row itself links to the page of its gate, not only the table of directories
    assert re.search(
        r'proposal <a [^>]*href="/review/gate-[0-9a-f]{10}/"[^>]*>open the gate</a>',
        page,
    )
    assert "<h2>Review directories</h2>" in page and "regen/runs/gate" in page
    assert "3 survivors" in page and "sealed" not in page.replace("sealed/", "")
    assert re.search(r'href="/review/gate-[0-9a-f]{10}/' r'" target="_blank"', page)
    assert REPORT and git


def test_the_status_rows_say_whether_a_record_exists(repo):
    spec = load_spec(repo)
    core, app, gone = status.pilot_status(
        spec, ("samplepkg.core", "samplepkg.app", "samplepkg.gone")
    )
    assert [(r.module, r.record) for r in core.rows] == [
        ("samplepkg.core.calc", "regen/units/core.calc.toml")
    ]
    assert core.rows[0].has_record
    assert [r.has_record for r in app.rows] == [False]
    assert gone.problem and not gone.rows


# -- staleness and the buttons on the overview


def overview(browser) -> str:
    return browser.get("/overview").body


def test_the_overview_links_the_steps_it_proposes(browser):
    page = overview(browser)
    assert (
        "/step/mutate?unit=samplepkg.core.calc" in page
        and "/step/score?unit=samplepkg.core.calc" in page
    )
    assert "the button comes with a later stage" not in page
    assert "run the mutation analysis of core.calc" in page


def test_a_report_of_the_unchanged_module_is_current(browser, sub):
    fixture_report(sub)
    page = overview(browser)
    assert "2 of 4" in page and "stale" not in page


def test_a_changed_module_makes_the_report_stale_with_its_reason_and_proposes_the_rerun(
    browser, sub
):
    fixture_report(sub)
    (sub / MODULE).write_text(GOOD_CALC.replace("a + b", "b + a"))
    page = overview(browser)
    assert "stale: 2 of 4" in page
    assert (
        "The mutation report of 2026-01-01 was made from another calc.py. Run mutate again."
        in page
    )
    assert (
        "run the mutation analysis of core.calc again" in page
        and "/step/mutate?unit=samplepkg.core.calc" in page
    )


def test_a_report_of_a_dirty_tree_is_stale(browser, sub):
    fixture_report(sub, dirty=True)
    assert "made from a tree with uncommitted changes" in overview(browser)


def test_changed_evaluations_since_the_recorded_commit_make_the_report_stale(
    browser, sub
):
    fixture_report(sub)
    evaluation = sub / "tests" / "test_regen_eval_calc.py"
    evaluation.write_text(evaluation.read_text() + "\n# a change\n")
    page = overview(browser)
    assert "changed since the commit" in page and "stale: 2 of 4" in page


def test_a_run_is_stale_exactly_where_the_check_says_so_in_its_words(browser, sub):
    fixture_report(sub, survivors=0)
    run_toml(sub / "regen/runs/2026-01-01-calc-score-x")
    path = sub / "regen/runs/2026-01-01-calc-score-x/run.toml"
    path.write_text(
        path.read_text() + '\n[inputs]\nmodule_sha256 = "' + "0" * 64 + '"\n'
    )
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "a run")
    spec = load_spec(sub)
    finding = next(f for f in run_checks(spec) if f.id == "PROV09")
    page = overview(browser)
    assert "stale: rejected" in page and finding.message in page
    assert "judge or regenerate core.calc again" in page
    path.write_text(
        path.read_text().replace(
            "0" * 64, hashlib.sha256((sub / MODULE).read_bytes()).hexdigest()
        )
    )
    page = overview(browser)
    assert "stale" not in re.sub(r"<[^>]+>", " ", page), re.findall(
        r".{60}stale.{60}", page
    )


# -- nothing that a file of the project says becomes a git option or a path outside it


def raw_report(sub, **change):
    """A mutation report whose keys are written as they are: the file may say anything."""
    path = fixture_report(sub)
    text = path.read_text()
    for key, value in change.items():
        pattern, line = rf"^{key} = .*$", f"{key} = {value}"
        text = re.sub(pattern, lambda _m, line=line: line, text, flags=re.MULTILINE)
    path.write_text(text)
    return path


def test_a_hostile_base_never_reaches_git_as_an_option(browser, sub):
    victim = sub / "victim.txt"
    victim.write_text("keep me\n")
    raw_report(sub, base=f'"--output={victim}"')
    reply = browser.get("/overview")
    assert reply.status == 200
    assert victim.read_text() == "keep me\n"  # git did not truncate it
    assert "names a base that is not a commit id" in reply.body


@pytest.mark.parametrize(
    "base",
    [
        "main",
        "HEAD",
        "HEAD~1",
        "--all",
        "-q",
        "a" * 39,
        "A" * 40,
        "0" * 40 + "\\n--output=x",
        "",
    ],
)
def test_a_base_that_is_not_a_full_object_name_is_a_stale_report(browser, sub, base):
    raw_report(sub, base=f'"{base}"')
    page = browser.get("/overview").body
    if base:
        assert "names a base that is not a commit id" in page
    else:
        assert "stale: " not in page.split("</table>")[0] or "uncommitted" in page


def test_a_base_that_the_repository_does_not_have_is_a_stale_report(browser, sub):
    raw_report(sub, base='"' + "ab" * 20 + '"')
    assert "which this repository does not have" in browser.get("/overview").body


@pytest.mark.parametrize(
    "module", ["../../outside.py", "/etc/passwd", "a/../../b.py", "", "x\\ny"]
)
def test_a_module_that_is_not_below_the_project_is_not_compared(browser, sub, module):
    raw_report(sub, module=f'"{module}"')
    page = browser.get("/overview").body
    assert "is not a path below the project" in page


def test_a_module_that_looks_like_an_option_is_only_a_path(browser, sub):
    victim = sub / "victim.txt"
    victim.write_text("keep me\n")
    raw_report(sub, module=f'"--output={victim}"')
    assert browser.get("/overview").status == 200
    assert victim.read_text() == "keep me\n"


def test_an_evaluation_that_leaves_the_project_is_not_compared(browser, sub):
    path = raw_report(sub)
    path.write_text(
        path.read_text().replace("tests/test_regen_eval_calc.py", "../../x.py")
    )
    assert "is not a path below the project" in browser.get("/overview").body


# -- one corrupt file does not stop the overview


def test_a_mutation_report_that_is_not_toml_is_listed_as_unreadable_and_the_rest_is_shown(
    browser, sub
):
    bad = sub / "regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"planted = [\n\xff\xfe")
    reply = browser.get("/overview")
    assert reply.status == 200
    assert (
        "Files that cannot be read" in reply.body
        and "2026-01-01-core.calc-abcdef123456.toml" in reply.body
    )
    assert "samplepkg.core.calc" in reply.body  # the row is there


@pytest.mark.parametrize(
    "change", ['planted = "many"', "planted = -1", "killed = 99", "killed = true"]
)
def test_a_report_whose_numbers_are_wrong_shows_as_unreadable_in_its_row(
    browser, sub, change
):
    key = change.split(" =")[0]
    raw_report(sub, **{key: change.split("= ", 1)[1]})
    reply = browser.get("/overview")
    assert reply.status == 200 and "unreadable report" in reply.body


def test_a_run_record_that_is_not_toml_is_listed_and_the_overview_goes_on(browser, sub):
    run = sub / "regen/runs/2026-01-01-calc-score-x"
    run.mkdir(parents=True)
    (run / "run.toml").write_text("unit = \n")
    reply = browser.get("/overview")
    assert reply.status == 200 and "2026-01-01-calc-score-x/run.toml" in reply.body
    assert "Files that cannot be read" in reply.body


def test_a_review_manifest_of_the_wrong_shape_is_shown_unreadable_not_fatal(
    browser, sub
):
    gate_dir = sub / "regen/runs/gate/odd"
    gate_dir.mkdir(parents=True)
    (gate_dir / "gate.toml").write_text("format = 1\nreport = 5\n")
    coding_dir = sub / "regen/runs/coding/odd"
    coding_dir.mkdir(parents=True)
    (coding_dir / "coding.toml").write_text("run = 'x'\n")
    reply = browser.get("/overview")
    assert reply.status == 200 and reply.body.count(">unreadable<") == 2


def test_a_check_that_cannot_read_a_file_shows_in_the_row_and_the_page_goes_on(
    browser, sub, monkeypatch
):
    def broken(spec, unit):
        raise KeyError("inputs")

    monkeypatch.setattr(status, "check_unit", broken)
    reply = browser.get("/overview")
    assert (
        reply.status == 200
        and "check could not run for samplepkg.core.calc: KeyError" in reply.body
    )


def test_the_overview_has_one_stem_and_one_reader_for_toml():
    from babregen import studyfacts

    from babregen_slm.ui import project, results

    assert status.unit_stem is project.unit_stem
    assert results.read_toml is project.read_toml
    # the results of a study are read by the core, and the overview has no reader of its own
    assert status.read_found is studyfacts.read_found
    assert not hasattr(status, "read_toml") and not hasattr(status, "tomllib")


# -- every next step can be taken from its row


def test_every_next_step_of_a_row_has_a_way_to_take_it(tmp_path, monkeypatch):
    """A row that names a next step holds a step page, the page of its review directory or a
    file for the editor; a step of the operator of a gate says so and gives the command.
    """

    def way(row):
        assert row.next and (row.go or row.review or row.where[0]), row.next
        return row

    flow = Flow(tmp_path)
    spec = flow.spec
    assert way(rows(spec)["samplepkg.app.main"]).go == ("new-unit",)
    with monkeypatch.context() as patched:
        patched.setattr(status, "check_unit", lambda spec, unit: {}["inputs"])
        assert way(rows(spec)[UNIT]).go == ("check",)
    write_report(
        flow.root, 3, "regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml"
    )
    assert way(rows(spec)[UNIT]).go == ("gate-start",)
    flow.start()
    rel = flow.dir.relative_to(flow.root).as_posix()
    seen = {}

    def look():
        (review,) = status.review_dirs(flow.spec)
        row = way(rows(flow.spec, reviews=(review,))[UNIT])
        assert row.review == review.id
        assert status.waits_for_operator((review,)) == bool(row.hint)
        seen[review.raw.next_step] = (bool(row.hint), row.command)

    look()
    flow.write_first()
    look()
    gate.assign(flow.spec, flow.dir)
    look()
    flow.write_second()
    look()
    gate.seal(flow.spec, flow.dir)
    look()
    assert seen == {
        "write-first": (True, ""),
        "assign": (True, f"uv run babregen gate assign {rel}"),
        "write-second": (True, ""),
        "seal": (True, f"uv run babregen gate seal {rel}"),
        "commit-seal": (False, ""),
    }
    assert set(seen) - {"commit-seal"} == set(status.OPERATOR_STEPS)
    # a coding in progress is found from the row of its unit, as a gate is
    write_report(
        flow.root, 0, "regen/runs/mutate/2026-01-02-core.calc-abcdef123456.toml"
    )
    run_toml(flow.root / "regen" / "runs" / "2026-01-03-core.calc-score-c")
    coded = status.ReviewDir(
        "coding",
        "regen/runs/coding/c",
        ("core.calc",),
        "started",
        "build the next page",
    )
    row = way(rows(flow.spec, reviews=(coded,))[UNIT])
    assert row.next == "coding: build the next page" and row.review == coded.id


# -- a study directory: its reports are found, and the overview lists what it holds

STUDY = "regen/runs/study"
MACHINE = "commit of the machine part"


def test_the_reports_and_the_reviews_of_a_study_are_found_and_come_last(sub):
    outside = fixture_report(sub, survivors=1)
    inside = fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=2)
    fixture_report(sub, "regen/runs/zz/mutation/core.calc.toml")  # no study, no place
    names = [outside.relative_to(sub).as_posix(), inside.relative_to(sub).as_posix()]
    assert [rel for rel, _ in studyfacts.find_results(sub).mutations] == names[:1]
    found = studyfacts.find_results(sub, STUDY)
    assert [rel for rel, _ in found.mutations] == names
    for place in ("zz/gate", "study/gate", "zz/coding", "study/coding"):
        kind = place.rsplit("/", 1)[1]
        (sub / "regen" / "runs" / place).mkdir(parents=True)
        (sub / "regen" / "runs" / place / f"{kind}.toml").write_text("format = 1\n")
    found = studyfacts.find_results(sub, STUDY)
    assert found.gates == ["regen/runs/zz/gate", f"{STUDY}/gate"]
    assert found.codings == ["regen/runs/zz/coding", f"{STUDY}/coding"]
    spec = load_spec(sub)
    reviews = status.review_dirs(spec, found)
    row = {
        r.module: r
        for p in status.pilot_status(spec, ("samplepkg.core",), reviews, found)
        for r in p.rows
    }[UNIT]
    # the row shows the report of the study, in which 2 mutants survive
    assert cells(row)["mutation"].text.endswith("of 4")
    assert "start the gate for the 2 survivors" in row.next


def test_a_repeated_report_of_a_study_comes_after_the_one_that_it_repeats(sub):
    place = f"{STUDY}/mutation"
    fixture_report(sub, f"{place}/core.calc-r10.toml", survivors=1)
    fixture_report(sub, f"{place}/core.calc.toml", survivors=3)
    fixture_report(sub, f"{place}/core.calc-r2.toml", survivors=2)
    found = studyfacts.find_results(sub, STUDY)
    names = ["core.calc.toml", "core.calc-r2.toml", "core.calc-r10.toml"]
    assert [rel for rel, _ in found.mutations] == [f"{place}/{n}" for n in names]
    assert [row[1] for row in status.study_rows(found, STUDY)] == names
    spec = load_spec(sub)
    reviews = status.review_dirs(spec, found)
    row = {
        r.module: r
        for p in status.pilot_status(spec, ("samplepkg.core",), reviews, found)
        for r in p.rows
    }[UNIT]
    # the row shows the newest report, and the stage says that the unit has three; a unit
    # is counted once, with the survivors of its newest report
    assert "start the gate for the 1 survivors" in row.next
    stages = {s.name: s for s in status.study_stages(found, STUDY)}
    assert stages["mutation analysis"].holds == (
        f"3 reports, 1 survivor ({UNIT} has 3 reports)"
    )


def test_the_overview_lists_what_the_study_holds_and_links_its_steps(sub):
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=2)
    run_toml(sub / STUDY / "controls" / "calc-negative")
    run_toml(sub / STUDY / "canary", protocol="canary", accepted=True)
    run_toml(sub / STUDY / "core.calc-seed3-try1", protocol="why-add", accepted=True)
    run_toml(sub / STUDY / "by-hand")  # a score run in the place of the runs
    run_toml(sub / STUDY / "rescore" / "core.calc-seed3-try1", accepted=True)
    run_toml(sub / "regen" / "runs" / "2026-01-01-old")  # outside the study
    rows = status.study_rows(studyfacts.find_results(sub, STUDY), STUDY)
    assert [row[:2] for row in rows] == [
        ["control", "calc-negative"],
        ["mutation", "core.calc.toml"],
        ["canary", "canary"],
        ["run", "core.calc-seed3-try1"],
        ["rescore", "core.calc-seed3-try1"],
    ]
    assert rows[0][3] == "rejected" and rows[1][3] == "2 of 4 killed"
    with running(sub) as server:
        web = Client(server)
        web.login()
        bare = web.get("/overview").body
        assert "No study directory is named" in bare and "badge running" not in bare
        studyplan.write_ui(sub, studyplan.UiConfig(("samplepkg.core",), study="study"))
        page = web.get("/overview").body
        git(sub.parent, "add", "-A")
        git(sub.parent, "commit", "-q", "-m", "the machine part")
        committed = web.get("/overview").body
        (sub / STUDY / "operate_gate.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        git(sub.parent, "add", "-A")
        git(sub.parent, "commit", "-q", "-m", "the script of the operator")
        scripted = web.get("/overview").body
    # with the script of the operator the row shows its command and no link (decision D2)
    assert 'href="/step/gate-start"' not in scripted
    assert f"bash {STUDY}/operate_gate.sh {STUDY}/gate $PROPOSER" in scripted
    assert html.esc(status.OPERATOR_NOTE) in scripted
    # the command stands above the table as numbered steps, not squeezed into the row
    assert "This step has no button. You type it in a terminal." in scripted
    section = scripted[scripted.index(f"<h2>Study {STUDY}</h2>") :]
    assert section.index("<li>Open a second terminal.") < section.index("<table")
    assert "The block above this table has the lines." in scripted
    # and it says what the terminal shows at its end and what follows in the browser
    assert "<strong>After the terminal:</strong>" in scripted
    assert html.esc(status.AFTER_SCRIPT) in scripted
    assert f"<h2>Study {STUDY}</h2>" in page and "after the last run" in page
    assert 'href="/study/commit"' in page
    # the link of the stage that is next looks like a button, and the page opens with
    # the next action of the study
    assert '<a class="go" href="/study/commit"' in page
    assert "<h2>Next in the study: " in page
    # the gate commits by itself: it is offered after the commit of the machine part
    assert 'href="/step/gate-start"' not in page
    assert "It starts after the commit of the machine part" in page
    # an operator starts the gate: the row shows the command and no link (decision D2)
    assert 'href="/step/gate-start"' not in committed
    assert (
        f"uv run babregen gate start {STUDY}/gate {STUDY}/mutation/core.calc.toml"
        in committed
    )
    assert html.esc(status.START_NOTE) in committed
    assert 'href="/study/commit"' not in committed
    assert 'href="/step/coding-start"' not in committed  # no run was rejected
    for address in ("score", "mutate", "local", "rescore"):
        # the runs of this study are rescored: its machine part is closed
        assert f'href="/step/{address}"' not in page
    text = re.sub(r"<[^>]+>", " ", page)
    assert "core.calc-seed3-try1" in text and "2 of 4 killed" in text
    assert "1 of 1 run rescored" in text and "1 report, 2 survivors" in text


def test_the_stages_of_a_study_name_what_is_next(sub):
    def stages(changed=0, reviews=()):
        found = studyfacts.find_results(sub, STUDY)
        return {
            stage.name: stage
            for stage in status.study_stages(found, STUDY, reviews, changed)
        }

    def upcoming(**given):
        return [name for name, stage in stages(**given).items() if stage.next]

    first = stages()
    assert list(first) == [
        "controls",
        "mutation analysis",
        "canary",
        "runs",
        "reproduction",
        "commit of the machine part",
        "gate",
        "coding",
    ]
    assert upcoming() == ["controls"] and first["controls"].holds == "none scored"
    assert first["canary"].href == "/step/local?canary=on"
    assert first["reproduction"].action == ""  # nothing to rescore yet
    run_toml(sub / STUDY / "controls" / "calc-negative")
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True)
    assert upcoming() == ["mutation analysis"]
    assert stages()["controls"].holds == "2 scored: 1 accepted, 1 rejected"
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=2)
    assert upcoming() == ["canary"]
    assert stages()["mutation analysis"].holds == "1 report, 2 survivors"
    run_toml(sub / STUDY / "canary", protocol="canary", accepted=True)
    assert upcoming() == ["runs"] and stages()["canary"].action == ""
    run_toml(sub / STUDY / "core.calc-seed1-try1", protocol="why-add", accepted=True)
    run_toml(sub / STUDY / "core.calc-seed2-try1", protocol="why-add", status="aborted")
    now = stages(changed=9)
    assert upcoming(changed=9) == ["runs"]  # the next run, until the runs are rescored
    assert now["runs"].holds == "2 runs: 1 accepted, 1 aborted"
    assert now["reproduction"].action == "rescore after the last run"
    assert now[MACHINE].holds == "not committed: 9 files"
    assert now[MACHINE].action == ""  # a commit between two runs moves the base
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1", accepted=True)
    closed = stages(changed=9)
    assert upcoming(changed=9) == [MACHINE]
    assert closed[MACHINE].href == "/study/commit"
    for name in ("controls", "mutation analysis", "runs", "reproduction"):
        assert closed[name].action == "", name  # the machine part is closed
    # the aborted run has no verdict to reproduce
    assert closed["reproduction"].holds == "1 of 1 run rescored"
    assert closed["gate"].action == ""  # the gate commits by itself, after this commit
    assert closed["gate"].holds.endswith(
        "It starts after the commit of the machine part"
    )
    # a rejected control is no run: nothing asks for a coding
    assert closed["coding"].holds == "none needed: no run was rejected"
    assert upcoming() == ["gate"]  # committed: the survivors come next
    assert (stages()["gate"].action, stages()["gate"].href) == ("", "")
    assert stages()["gate"].command == (
        f"uv run babregen gate start {STUDY}/gate {STUDY}/mutation/core.calc.toml"
    )
    (sub / STUDY / status.OPERATOR_SCRIPT).write_text("#!/bin/sh\n", encoding="utf-8")
    found = studyfacts.find_results(sub, STUDY)
    scripted = {s.name: s for s in status.study_stages(found, STUDY, root=sub)}["gate"]
    assert scripted.next and (scripted.action, scripted.href) == ("", "")
    assert scripted.command == (
        f"bash {STUDY}/operate_gate.sh {STUDY}/gate $PROPOSER {STUDY}/mutation/core.calc.toml"
    )
    # the line that sets PROPOSER comes first, with the model of the settings
    assert status.operator_lines(scripted.command, "qwen4-35b-a3b") == (
        f"PROPOSER=qwen4-35b-a3b\n{scripted.command}"
    )
    assert status.operator_lines(scripted.command, "a model") == (
        f"PROPOSER='a model'\n{scripted.command}"
    )
    assert status.operator_lines(scripted.command) == f"PROPOSER=\n{scripted.command}"
    plain_start = f"uv run babregen gate start {STUDY}/gate x.toml"
    assert status.operator_lines(plain_start, "m") == plain_start
    (sub / STUDY / status.OPERATOR_SCRIPT).unlink()
    assert stages()["coding"].action == ""
    spec = load_spec(sub)
    gate.start(
        spec, sub / STUDY / "gate", [sub / STUDY / "mutation" / "core.calc.toml"]
    )
    found = studyfacts.find_results(sub, STUDY)
    reviews = status.review_dirs(spec, found)
    opened = stages(reviews=reviews)["gate"]
    assert opened.action == "open the gate" and opened.href.startswith("/review/gate-")
    assert opened.holds == f"started, next: {status.GATE_NEXT['write-first']}"
    run_toml(sub / STUDY / "core.calc-seed3-try1", protocol="why-add", accepted=False)
    # a run that came after the reproduction: the reproduction is open again and next
    late = stages(reviews=reviews)
    assert late["reproduction"].holds == "1 of 2 runs rescored"
    assert late["reproduction"].action == "rescore the runs that have no copy"
    assert upcoming(reviews=reviews) == ["reproduction"]
    assert late["coding"].holds == (
        "not started: 1 rejected run. It starts after the commit of the machine part"
    )
    run_toml(sub / STUDY / "rescore" / "core.calc-seed3-try1", accepted=False)
    asked = stages(reviews=reviews)["coding"]
    assert (asked.holds, asked.action) == (
        "not started: 1 rejected run",
        "start the coding",
    )
    assert upcoming(reviews=reviews) == ["gate"]


def test_the_stages_of_a_study_count_against_its_plan(sub):
    """With the table [plan] a stage is next until the plan is met, and a control against
    its expectation stops the study on the controls."""
    plan = studyplan.StudyPlan(
        (
            studyplan.Control("calc-positive", UNIT, "accepted"),
            studyplan.Control("calc_minus", UNIT, "rejected"),
        ),
        (UNIT, "samplepkg.app.main"), (1, 2), mutate_timeout=10,
    )  # fmt: skip

    def stages():
        found = studyfacts.find_results(sub, STUDY)
        got = status.study_stages(found, STUDY, plan=plan, root=sub)
        return {s.name: s for s in got}, [s.name for s in got if s.next]

    assert stages()[0]["runs"].holds == "none of 4"
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True)
    now, upcoming = stages()
    assert upcoming == ["controls"]  # one of two: the mark stays
    assert (
        now["controls"].holds == "1 of 2 scored: 1 accepted, each as the plan expects"
    )
    run_toml(sub / STUDY / "controls" / "calc_minus", accepted=True)
    now, upcoming = stages()
    assert upcoming == ["controls"] and now["controls"].action == ""
    assert now["controls"].holds == (
        "2 of 2 scored: 2 accepted. Stop: calc_minus is accepted, expected was rejected"
    )
    assert now["runs"].action == ""  # no run starts before this is understood
    shutil.rmtree(sub / STUDY / "controls" / "calc_minus")
    run_toml(sub / STUDY / "controls" / "calc_minus")
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=2)
    now, upcoming = stages()
    assert upcoming == ["mutation analysis"]  # one of two units
    assert now["mutation analysis"].holds == "1 report for 1 of 2 units, 2 survivors"
    assert now["controls"].action == ""  # every planned control is scored
    fixture_report(
        sub, f"{STUDY}/mutation/app.main.toml", survivors=0, unit="samplepkg.app.main"
    )
    run_toml(sub / STUDY / "canary", protocol="canary")
    (sub / STUDY / "core.calc-seed9-try1").mkdir()
    (sub / STUDY / "core.calc-seed9-try1" / "bundle.md").write_text("left\n")
    run_toml(sub / STUDY / "core.calc-seed1-try1", protocol="why-add", accepted=True)
    now, upcoming = stages()
    assert upcoming == ["runs"]
    assert now["runs"].holds == (
        "1 of 4 runs completed, 1 run: 1 accepted. 1 directory without a record, "
        "which is no result: core.calc-seed9-try1"
    )
    assert now["reproduction"].action == "rescore after the last run"


def test_a_repetition_of_the_plan_is_counted_as_a_run_of_its_own(sub):
    plan = studyplan.StudyPlan(
        (studyplan.Control("calc-positive", UNIT, "accepted"),),
        (UNIT,), (1, 2), repetitions=((UNIT, 1),),
    )  # fmt: skip

    def stages():
        found = studyfacts.find_results(sub, STUDY)
        facts = studyfacts.study_facts(found, STUDY, sub, plan)
        got = status.study_stages(found, STUDY, plan=plan, root=sub)
        gaps = status.study_gaps(found, STUDY, facts, plan)
        return {s.name: s for s in got}, [s.name for s in got if s.next], gaps, facts

    assert stages()[0]["runs"].holds == "none of 3"
    run_toml(sub / STUDY / "controls" / "calc-positive", accepted=True)
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=0)
    run_toml(sub / STUDY / "canary", protocol="canary")
    for seed in (1, 2):
        run(sub, f"core.calc-seed{seed}-try1", seed, accepted=True)
    now, upcoming, gaps, facts = stages()
    # both planned runs are completed, and the repetition is still a run to make
    assert upcoming == ["runs"] and now["runs"].action == "start a run"
    assert now["runs"].holds.startswith("2 of 3 runs completed, 2 runs")
    assert gaps == ["2 of 3 runs of the plan are completed"]
    assert facts.done == {("core.calc", "1"), ("core.calc", "2")} and not facts.repeated
    run(sub, "core.calc-seed1-again-try1", 1, accepted=True)
    now, upcoming, gaps, facts = stages()
    assert upcoming == ["reproduction"] and now["runs"].action == ""
    assert now["runs"].holds.startswith("3 of 3 runs completed, 3 runs")
    assert gaps == [] and facts.repeated == {("core.calc", "1")}


def test_the_changes_of_a_study_are_its_machine_part(sub):
    def touch(rel: str, text: str = "x\n") -> None:
        path = sub / STUDY / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    assert studyfacts.study_changes(sub, STUDY) == []
    for rel in (
        "controls/calc/run.toml",
        "mutation/core.calc.toml",
        "core.calc-seed1-try1/run.toml",
        "rescore/core.calc-seed1-try1/run.toml",
        "gate/gate.toml",
        "gate/sealed/first.toml",
        "coding/coding.toml",
        "coding/proposals/a.toml",
        "ignored.log",
    ):
        touch(rel)
    (sub / ".gitignore").write_text("*.log\n")
    (sub / STUDY / "link.toml").symlink_to(sub / STUDY / "mutation" / "core.calc.toml")
    (sub / "regen" / "runs" / "elsewhere.toml").write_text("x\n")
    machine = [
        f"{STUDY}/controls/calc/run.toml",
        f"{STUDY}/core.calc-seed1-try1/run.toml",
        f"{STUDY}/mutation/core.calc.toml",
        f"{STUDY}/rescore/core.calc-seed1-try1/run.toml",
    ]
    assert studyfacts.study_changes(sub, STUDY) == machine
    git(sub, "add", "--", *machine)
    git(sub, "commit", "-q", "-m", "the machine part")
    assert studyfacts.study_changes(sub, STUDY) == []
    touch("mutation/core.calc.toml", "changed\n")
    assert studyfacts.study_changes(sub, STUDY) == [f"{STUDY}/mutation/core.calc.toml"]


def test_the_gate_and_the_coding_of_a_study_wait_for_its_machine_part(sub):
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    assert studyfacts.reviews_wait(sub, STUDY) == ("runs", [])  # no run has a verdict
    run(sub, "core.calc-seed1-try1", 1, accepted=True, base=base)
    run(sub, "core.calc-seed2-try1", 2, accepted=False, base=base)
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1", accepted=True)
    assert studyfacts.reviews_wait(sub, STUDY) == ("runs", [])  # one copy of two
    run_toml(sub / STUDY / "rescore" / "core.calc-seed2-try1", accepted=False)
    waits, files = studyfacts.reviews_wait(sub, STUDY)
    assert waits == "commit" and files == studyfacts.study_changes(sub, STUDY)
    assert f"{STUDY}/rescore/core.calc-seed2-try1/run.toml" in files
    # what the gate and the coding write themselves is no file of the machine part
    (sub / STUDY / "gate").mkdir()
    (sub / STUDY / "gate" / "gate.toml").write_text("x = 1\n")
    git(sub, "add", "--", *files)
    git(sub, "commit", "-q", "-m", "the machine part")
    assert studyfacts.reviews_wait(sub, STUDY) == ("", [])
    late = sub / STUDY / "mutation" / "core.calc.toml"
    late.parent.mkdir()
    late.write_text("x = 1\n")  # a result that came after the commit
    assert studyfacts.reviews_wait(sub, STUDY) == (
        "commit",
        [f"{STUDY}/mutation/core.calc.toml"],
    )


def test_the_machine_part_of_a_study_is_committed_with_one_button(sub):
    run_toml(sub / STUDY / "controls" / "calc-negative")
    run_toml(sub / STUDY / "core.calc-seed1-try1", protocol="why-add", accepted=True)
    run_toml(sub / STUDY / "rescore" / "core.calc-seed1-try1", accepted=True)
    (sub / STUDY / "gate").mkdir()
    (sub / STUDY / "gate" / "gate.toml").write_text("x = 1\n")
    before = git(sub, "rev-parse", "HEAD")
    with running(sub) as server:
        web = Client(server)
        web.login()
        assert web.get("/study/commit").status == 400  # no study is named
        studyplan.write_ui(sub, studyplan.UiConfig(("samplepkg.core",), study="study"))
        git(sub, "add", "regen/ui.toml")
        git(sub, "commit", "-q", "-m", "name the study")
        overview = web.get("/overview").body
        assert (
            'href="/study/commit"' in overview and "not committed: 6 files" in overview
        )
        page = web.get("/study/commit").body
        assert "6 files of regen/runs/study are new or changed" in page
        assert "after the last run and after rescore" in page
        assert "gate.toml" not in page  # the gate commits by itself
        digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page).group(1)
        assert web.post("/study/commit", {"digest": "0" * 64}).status == 303
        job = web.post("/study/commit", {"digest": digest})
        assert job.status == 303
        done = web.get(job.headers["location"]).body
        again = web.get("/study/commit").body
        assert web.post("/study/commit", {"digest": digest}).status == 404
    assert "committed" in done and "is committed as it is" in again
    log = git(sub, "log", "--format=%s", f"{before}..HEAD").splitlines()
    assert log[0] == (
        "chore(regen): record the controls, the mutation analysis and the runs of the "
        "study"
    )
    assert len(log) == 2  # the wrong digest committed nothing
    held = git(sub, "show", "--name-only", "--format=", "HEAD").split()
    assert len(held) == 6 and all("/study/" in name for name in held)
    assert not [name for name in held if "/gate/" in name]


def test_with_a_study_its_table_and_not_the_unit_row_orders_the_steps(sub):
    with running(sub) as server:
        web = Client(server)
        web.login()
        bare = web.get("/overview").body
        studyplan.write_ui(sub, studyplan.UiConfig(("samplepkg.core",), study="study"))
        named = web.get("/overview").body
    assert "next: run the mutation analysis of core.calc" in bare
    assert "next: run the mutation analysis" not in named
    assert 'colspan="7"' in bare  # the line of a unit spans the row
    assert '<span class="badge running">here</span>' in named


def test_every_line_for_a_terminal_starts_with_uv_run():
    """The pages showed "babregen gate assign", which a shell outside the environment of
    the project does not find (study walk of 2026-12-11)."""
    from babregen_slm.ui import reviews

    for line in status.GATE_COMMANDS.values():
        assert line.startswith("uv run babregen ")
    for steps_of in reviews.WHO.values():
        for step in steps_of.values():
            for line in (step.command, step.then):
                assert not line.startswith("babregen "), line
