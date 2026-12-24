# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The overview: the state of every unit of the project and of the review directories."""

from __future__ import annotations

import dataclasses
import hashlib
import re
import shutil

import pytest
from babregen import load_spec, run_checks, studyfacts, studyplan
from babregen.review import _engine, gate, vocab
from conftest import GOOD_CALC, UNIT_FILE, edit, git
from gate_project import DIR, REPORT, UNIT, Flow, write_report
from ui_client import Client, running
from ui_longhelp import (
    MODULE,
    fixture_report,
    run_toml,
)
from ui_study_help import run

from babregen_slm.ui import status

pytestmark = pytest.mark.regen


def rows(spec, reviews=(), study="regen/runs/study"):
    found = studyfacts.find_results(spec.root)
    reviews = reviews or status.review_dirs(spec, found)
    return {r.module: r for r in status.project_rows(spec, reviews, found, study)}


def cells(row):
    return dict(zip(status.COLUMNS, row.cells, strict=True))


def test_a_unit_without_a_record_waits_for_new_unit(repo):
    row = rows(load_spec(repo))["samplepkg.app.main"]
    assert cells(row)["record"] == status.Cell("none", "result", "unit")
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
    flow = Flow(tmp_path)  # with a report in which 3 mutants survive
    row = rows(flow.spec)[UNIT]
    assert (
        cells(row)["mutation"].text.endswith(" of 4")
        and cells(row)["mutation"].kind == "result"
    )
    assert "prepare the gate for the 3 survivors of core.calc" in row.next
    assert row.go == ("gate-prepare",)
    write_report(
        flow.root, 0, "regen/runs/mutate/2026-01-02-core.calc-abcdef123456.toml"
    )
    assert cells(rows(flow.spec)[UNIT])["gate"] == status.Cell("none needed", "ok")


def test_a_gate_directory_shows_stage_next_step_and_the_reason_of_status(tmp_path):
    """From the stopped preparation to the committed rating: the stage, the words of the
    next step and the reason are those of `babregen.review.gate.status`. The preparation
    and the commit are to do, the rating waits for the person, and no fact says whether a
    mutant was drawn."""
    flow = Flow(tmp_path)
    spec = flow.spec
    seen = []

    def look(stage, step, label):
        (review,) = status.review_dirs(spec)
        truth = gate.status(spec, spec.root / review.path)
        assert (review.kind, review.stage) == ("gate", stage) == ("gate", truth.stage)
        assert review.next == status.REVIEWS["gate"].next(step)
        missing = (stage, step) == ("sealed", "prepare")
        # a missing page: the interface names its button, not the command of babregen
        assert review.blocked == (
            status.PAGE_MISSING.format(kind="gate", press="Prepare the gate")
            if missing
            else (truth.blocked or "")
        )
        assert "babregen gate" not in review.blocked + (review.raw.blocked or "")
        asked = "" if stage == "started" else " in 2 questions"
        assert review.facts == (f"3 survivors{asked}",)
        row = rows(spec, reviews=(review,))[UNIT]
        assert cells(row)["gate"].text == stage
        if step != "none":
            assert row.next == f"gate: {review.next}" and row.blocked == review.blocked
            assert (row.review, row.label) == (review.id, review.label)
        if review.blocked:
            assert review.label == label
        seen.append(step)

    flow.started()
    look("started", "prepare", "to do")
    flow.prepare(("I1",))
    look("sealed", "intake", "")
    (flow.dir / "gate.html").rename(flow.dir / "kept.html")
    look("sealed", "prepare", "to do")  # the page is written again by a new press
    (flow.dir / "kept.html").rename(flow.dir / "gate.html")
    gate.intake(spec, flow.dir, flow.export())
    look("rated", "commit", "to do")
    flow.commit_all()
    look("complete", "none", "")
    assert set(seen) == set(vocab.GATE_STEPS) - {"check"}


def test_the_setup_page_says_to_do_for_a_gate_that_is_not_sealed(tmp_path):
    flow = Flow(tmp_path)
    flow.started()
    studyplan.write_ui(flow.root, studyplan.UiConfig())
    with running(flow.root) as srv:
        browser = Client(srv)
        browser.login()
        page = browser.get("/").body
    assert "next: gate: prepare the gate" in page and "blocked: " not in page
    assert "This step is taken on the page of the gate." in page


def test_a_gate_of_another_version_says_why(tmp_path):
    flow = Flow(tmp_path)
    flow.started()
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
    """A manifest of the wrong shape, one that is no TOML, and a gate directory that an
    earlier babregen wrote: each is a row with the reason, and none stops the page."""
    flow = Flow(tmp_path)
    flow.started()
    kept = (flow.dir / "gate.toml").read_text()
    for text, stage in (
        ("format = 1\nsurprise = 1\n", status.NOT_READ),  # no vocabulary of this gate
        ("this is [not toml\n", "unreadable"),
    ):
        (flow.dir / "gate.toml").write_text(text)
        (review,) = status.review_dirs(flow.spec)
        assert review.stage == stage and review.blocked
    (flow.dir / "gate.toml").write_text(kept)
    (flow.dir / "rating-blind.toml").write_text("format = 1\n")
    (review,) = status.review_dirs(flow.spec)
    assert (
        review.stage == status.NOT_READ and _engine.old_gate(flow.dir) in review.blocked
    )
    assert review.raw is None


def test_a_gate_of_an_earlier_babregen_is_not_the_gate_of_a_unit_or_of_a_study(sub):
    """A finished gate of three stages, as babregen 0.36.0 left it in a study: the stage of
    the study says once that it is not read and offers nothing, and the row of its unit
    goes on as without it."""
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=2)
    old = sub / STUDY / "gate"
    old.mkdir()
    (old / "gate.toml").write_text(
        f'format = 1\nvocabulary = "gate/1"\n\n[[report]]\nunit = "{UNIT}"\n'
    )
    (old / "rating-blind.toml").write_text("format = 1\n")
    spec = load_spec(sub)
    found = studyfacts.find_results(sub, STUDY)
    (review,) = status.review_dirs(spec, found)
    assert (review.stage, review.units) == (status.NOT_READ, (UNIT,))
    stage = {s.name: s for s in status.study_stages(found, STUDY, (review,))}["gate"]
    assert stage.holds == f"not read: {_engine.old_gate(old)}" and not stage.action
    row = {r.module: r for r in status.project_rows(spec, (review,), found, STUDY)}[
        UNIT
    ]
    assert cells(row)["gate"].text == "none" and not row.review
    assert _engine.old_gate(old) not in row.next + row.blocked


def test_survivors_get_a_gate_only_in_a_study_that_has_none(tmp_path):
    """The preparation of a gate writes `<study>/gate` and nothing else. Without a study
    the row says that a gate needs one and offers no step; with a study that has a gate
    directory the row offers no second preparation, also when the gate is complete for
    another number of survivors than the newest report has."""
    flow = Flow(tmp_path)  # with a report in which 3 mutants survive
    row = rows(flow.spec, study="")[UNIT]
    assert row.next == (
        'name the study directory in the form "The protocol and the study directory" of '
        "this page: the gate for the 3 survivors of core.calc is made in a study"
    )
    assert not row.go and not row.review
    assert rows(flow.spec)[UNIT].go == ("gate-prepare",)
    flow.complete()
    flow.commit_all()
    write_report(
        flow.root, 2, "regen/runs/mutate/2026-01-02-core.calc-abcdef123456.toml"
    )
    row = rows(flow.spec, study="regen/runs")[
        UNIT
    ]  # the gate of the fixture is its gate
    assert cells(row)["gate"].text == "of another report"
    assert (row.next, row.go) == ("", ())
    assert "is complete for 3 survivors" in row.blocked
    # another study has no gate yet: its row offers the preparation, with the reason
    row = rows(flow.spec)[UNIT]
    assert row.next == "prepare the gate for the 2 survivors of core.calc"
    assert row.go == ("gate-prepare",) and "is complete for 3 survivors" in row.blocked


def test_the_words_cover_every_step_of_the_status_vocabularies():
    """The gate and the coding have the same steps, and each has words of its own for
    every one of them."""
    assert vocab.CODING_STEPS == vocab.GATE_STEPS
    words = {
        kind: [review.next(step) for step in vocab.GATE_STEPS]
        for kind, review in status.REVIEWS.items()
    }
    assert all(text and text[0].islower() for kind in words for text in words[kind])
    assert all(len(set(texts)) == len(texts) for texts in words.values())
    assert "the gate" in " ".join(words["gate"])
    assert "the coding" in " ".join(words["coding"])
    assert "coding" not in " ".join(words["gate"])


def test_nothing_below_sealed_is_entered(tmp_path):
    flow = Flow(tmp_path)
    flow.started()
    trap = flow.dir / "sealed" / "deep"
    trap.mkdir(parents=True, exist_ok=True)
    for name, text in (
        ("run", 'unit = "calc"'),
        ("gate", "format = 1"),
        ("coding", ""),
    ):
        (trap / f"{name}.toml").write_text(f"{text}\n")
    found = studyfacts.find_results(flow.root)
    assert (
        found.runs == []
        and found.codings == []
        and found.gates == [flow.dir.relative_to(flow.root).as_posix()]
    )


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
    # a coding.toml of an earlier babregen is not read, in the words of babregen
    (review,) = status.review_dirs(spec)
    assert (review.kind, review.stage) == ("coding", status.NOT_READ)
    assert review.blocked.endswith(f": {_engine.OLD_CODING}") and review.raw is None
    # one of this babregen that fails its format shows as unreadable
    (repo / "regen" / "runs" / "coding" / "d" / "coding.toml").write_text(
        f'vocabulary = "{vocab.CODING_VOCABULARY}"\n'
    )
    (review,) = status.review_dirs(spec)
    assert (review.kind, review.stage) == ("coding", "unreadable")


def test_the_setup_page_shows_the_table_the_reasons_and_the_review_directories(
    tmp_path,
):
    flow = Flow(tmp_path)
    studyplan.write_ui(flow.root, studyplan.UiConfig())
    flow.started()
    with running(flow.root) as srv:
        browser = Client(srv)
        browser.login()
        page = browser.get("/").body
    for column in status.COLUMNS:
        assert f"<th>{column}</th>" in page
    assert "next: gate: prepare the gate" in page
    assert "blocked: " not in page and "operator" not in page
    # the unit row itself links to the page of its gate, not only the table of directories
    assert re.search(
        r'gate <a [^>]*href="/review/gate-[0-9a-f]{10}/"[^>]*>open the gate</a>',
        page,
    )
    assert "<h2>Review directories</h2>" in page and DIR in page
    assert "3 survivors" in page and "sealed" not in page.replace("sealed/", "")
    assert re.search(r'href="/review/gate-[0-9a-f]{10}/' r'" target="_blank"', page)
    assert REPORT and git


def test_the_status_rows_say_whether_a_record_exists(repo):
    spec = load_spec(repo)
    app, core = status.project_rows(spec)
    assert (core.module, core.record) == (
        "samplepkg.core.calc",
        "regen/units/core.calc.toml",
    )
    assert core.has_record
    assert (app.module, app.has_record) == ("samplepkg.app.main", False)


# -- staleness and the buttons on the overview


def overview(browser) -> str:
    return browser.get("/").body


def test_the_setup_page_links_the_steps_it_proposes(browser):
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
    # The page links the step "Stale units", so the word alone proves nothing.
    assert "2 of 4" in page and "stale: " not in page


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
    # the table "What the interface found" names the root, which is the name of this test
    page = overview(browser).split("<summary>The modules of the project</summary>")[1]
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
    reply = browser.get("/")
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
    page = browser.get("/").body
    if base:
        assert "names a base that is not a commit id" in page
    else:
        assert "stale: " not in page.split("</table>")[0] or "uncommitted" in page


def test_a_base_that_the_repository_does_not_have_is_a_stale_report(browser, sub):
    raw_report(sub, base='"' + "ab" * 20 + '"')
    assert "which this repository does not have" in browser.get("/").body


@pytest.mark.parametrize(
    "module", ["../../outside.py", "/etc/passwd", "a/../../b.py", "", "x\\ny"]
)
def test_a_module_that_is_not_below_the_project_is_not_compared(browser, sub, module):
    raw_report(sub, module=f'"{module}"')
    page = browser.get("/").body
    assert "is not a path below the project" in page


def test_a_module_that_looks_like_an_option_is_only_a_path(browser, sub):
    victim = sub / "victim.txt"
    victim.write_text("keep me\n")
    raw_report(sub, module=f'"--output={victim}"')
    assert browser.get("/").status == 200
    assert victim.read_text() == "keep me\n"


def test_an_evaluation_that_leaves_the_project_is_not_compared(browser, sub):
    path = raw_report(sub)
    path.write_text(
        path.read_text().replace("tests/test_regen_eval_calc.py", "../../x.py")
    )
    assert "is not a path below the project" in browser.get("/").body


# -- one corrupt file does not stop the overview


def test_a_mutation_report_that_is_not_toml_is_listed_as_unreadable_and_the_rest_is_shown(
    browser, sub
):
    bad = sub / "regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"planted = [\n\xff\xfe")
    reply = browser.get("/")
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
    reply = browser.get("/")
    assert reply.status == 200 and "unreadable report" in reply.body


def test_a_run_record_that_is_not_toml_is_listed_and_the_setup_page_goes_on(
    browser, sub
):
    run = sub / "regen/runs/2026-01-01-calc-score-x"
    run.mkdir(parents=True)
    (run / "run.toml").write_text("unit = \n")
    reply = browser.get("/")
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
    (coding_dir / "coding.toml").write_text(
        f"vocabulary = '{vocab.CODING_VOCABULARY}'\nrun = 'x'\n"
    )
    reply = browser.get("/")
    assert reply.status == 200
    assert reply.body.count(">unreadable<") == reply.body.count(">not read<") == 1


def test_a_check_that_cannot_read_a_file_shows_in_the_row_and_the_page_goes_on(
    browser, sub, monkeypatch
):
    def broken(spec, unit):
        raise KeyError("inputs")

    monkeypatch.setattr(status, "check_unit", broken)
    reply = browser.get("/")
    assert (
        reply.status == 200
        and "check could not run for samplepkg.core.calc: KeyError" in reply.body
    )


def test_the_setup_page_has_one_stem_and_one_reader_for_toml():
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
    file for the editor; a gate leads to its page at every step."""

    def way(row):
        assert row.next and (row.go or row.review or row.where[0]), row.next
        return row

    flow = Flow(tmp_path)
    spec = flow.spec
    assert way(rows(spec)["samplepkg.app.main"]).go == ("unit",)
    with monkeypatch.context() as patched:
        patched.setattr(status, "check_unit", lambda spec, unit: {}["inputs"])
        assert way(rows(spec)[UNIT]).go == ("check",)
    assert way(rows(spec)[UNIT]).go == ("gate-prepare",)
    flow.started()
    seen = {}

    def look():
        (review,) = status.review_dirs(flow.spec)
        row = way(rows(flow.spec, reviews=(review,))[UNIT])
        assert row.review == review.id
        seen[review.raw.next_step] = row.review

    look()
    flow.prepare()
    look()
    gate.intake(flow.spec, flow.dir, flow.export())
    look()
    assert set(seen) == {"prepare", "intake", "commit"}
    assert len(set(seen.values())) == 1 and all(seen.values())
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
    row = {r.module: r for r in status.project_rows(spec, reviews, found, STUDY)}[UNIT]
    # the row shows the report of the study, in which 2 mutants survive; the study has a
    # gate directory, so the row offers no second preparation
    assert cells(row)["mutation"].text.endswith("of 4")
    assert "prepare the gate" not in row.next and "gate-prepare" not in row.go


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
    row = {r.module: r for r in status.project_rows(spec, reviews, found, STUDY)}[UNIT]
    # the row shows the newest report, and the stage says that the unit has three; a unit
    # is counted once, with the survivors of its newest report
    assert "prepare the gate for the 1 survivors" in row.next
    stages = {s.name: s for s in status.study_stages(found, STUDY)}
    assert stages["mutation analysis"].holds == (
        f"3 reports, 1 survivor ({UNIT} has 3 reports)"
    )


def test_the_tenth_row_of_the_runs_is_the_tenth_run(sub):
    """The order of the characters puts seed 10 before seed 2. The runs are listed in the
    order in which they started, and the rescored runs in the order of their names with
    digits as numbers, so the number of a row is the number of the run."""
    seeds = list(range(1, 11))
    for seed in seeds:
        name = f"core.calc-seed{seed}-try1"
        run(sub, name, seed, started=f"2026-01-01T00:{seed:02d}:00+00:00")
        run_toml(sub / STUDY / "rescore" / name, accepted=True)
    # a second try of seed 2 started after seed 10: it is the eleventh run
    run(sub, "core.calc-seed2-try2", 2, started="2026-01-01T00:30:00+00:00")
    rows = status.study_rows(studyfacts.find_results(sub, STUDY), STUDY)
    names = [f"core.calc-seed{seed}-try1" for seed in seeds]
    assert [r[1] for r in rows if r[0] == "run"] == [*names, "core.calc-seed2-try2"]
    assert [r[1] for r in rows if r[0] == "rescore"] == names


def test_the_page_study_lists_what_the_study_holds_and_links_its_steps(sub):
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
        bare = web.get("/").body
        assert "No study directory is named" in bare and "badge running" not in bare
        studyplan.write_ui(sub, studyplan.UiConfig(study="study"))
        page = web.get("/study").body
        git(sub.parent, "add", "-A")
        git(sub.parent, "commit", "-q", "-m", "the machine part")
        committed = web.get("/study").body
    assert "<h2>The stages of the study</h2>" in page
    assert 'href="/study/commit"' in page
    # the link of the stage that is next looks like a button, and the page opens with
    # the next action of the study
    assert (
        '<a href="/study/commit"' in page
        and 'class="go"' not in page.split("<details>")[1]
    )
    assert "<h2>Next: commit the machine part" in page
    # the gate commits by itself: it is offered after the commit of the machine part
    assert 'href="/step/gate-start"' not in page
    assert "It starts after the commit of the machine part" in page
    # the gate is prepared by one press: the row links the step, and no block for a terminal
    # tells a person to type a script
    assert 'href="/step/gate-start"' not in committed
    assert '<a href="/step/gate-prepare"' in committed or "Next: Gate" in committed
    assert (
        "operate_gate" not in committed and "Type this in a terminal" not in committed
    )
    assert "This step has no button" not in committed
    assert 'href="/study/commit"' not in committed
    assert 'href="/step/coding-prepare"' not in committed  # no run was rejected
    for address in ("score", "mutate", "run", "rescore"):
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
    assert first["canary"].href == "/step/run?canary=on"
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
    assert (
        closed["gate"].action == ""
    )  # the gate follows the commit of the machine part
    assert closed["gate"].holds.endswith(
        "It starts after the commit of the machine part"
    )
    # a rejected control is no run: nothing asks for a coding
    assert closed["coding"].holds == "none needed: no run was rejected"
    assert upcoming() == ["gate"]  # committed: the survivors come next
    assert (stages()["gate"].action, stages()["gate"].href) == (
        "prepare the gate",
        "/step/gate-prepare",
    )
    assert stages()["coding"].action == ""
    spec = load_spec(sub)
    with pytest.raises(gate.Failed):  # a preparation that stops at its proposer
        gate.prepare(
            spec,
            sub / STUDY / "gate",
            [sub / STUDY / "mutation" / "core.calc.toml"],
            ["/usr/bin/false"],
        )
    found = studyfacts.find_results(sub, STUDY)
    reviews = status.review_dirs(spec, found)
    opened = stages(reviews=reviews)["gate"]
    assert opened.action == "open the gate" and opened.href.startswith("/review/gate-")
    assert opened.holds == "started, next: prepare the gate"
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
        "prepare the coding",
    )
    assert asked.href == "/step/coding-prepare"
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
        "coding/sealed/proposals.toml",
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
        studyplan.write_ui(sub, studyplan.UiConfig(study="study"))
        git(sub, "add", "regen/ui.toml")
        git(sub, "commit", "-q", "-m", "name the study")
        study = web.get("/study").body
        assert 'href="/study/commit"' in study and "not committed: 6 files" in study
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
        bare = web.get("/").body
        studyplan.write_ui(sub, studyplan.UiConfig(study="study"))
        named = web.get("/").body
        stages = web.get("/study").body
    assert "next: run the mutation analysis of core.calc" in bare
    assert "next: run the mutation analysis" not in named
    assert 'colspan="7"' in bare  # the line of a unit spans the row
    assert '<span class="badge running">here</span>' in stages


def test_a_stage_says_none_needed_only_after_the_work_that_shows_it(sub):
    """The look: gate "none needed: no mutant survived" and coding "none needed: no run was
    rejected" stood in a study without a mutation report and without a run."""
    unit = "samplepkg.core.calc"
    plan = studyplan.StudyPlan(units=(unit,), seeds=(1, 2), mutate_timeout=10)

    def holds():
        found = studyfacts.find_results(sub, STUDY)
        stages = status.study_stages(found, STUDY, (), 0, plan, sub)
        return {s.name: s.holds for s in stages}

    first = holds()
    assert first["gate"] == "not known yet: the mutation analysis has not run"
    assert first["coding"] == "not known yet: no run has ended"
    fixture_report(sub, f"{STUDY}/mutation/core.calc.toml", survivors=0)
    second = holds()
    assert second["gate"] == "none needed: no mutant survived"
    assert second["coding"] == "not known yet: no run has ended"
    run(sub, "core.calc-seed1-try1", 1, protocol="why-add", accepted=True)
    third = holds()
    assert third["coding"] == "not known yet: 1 of 2 runs have ended"
    run(sub, "core.calc-seed2-try1", 2, protocol="why-add", accepted=True)
    assert holds()["coding"] == "none needed: no run was rejected"
    two = dataclasses.replace(plan, units=(unit, "samplepkg.core.other"))
    found = studyfacts.find_results(sub, STUDY)
    unit_missing = status.study_stages(found, STUDY, (), 0, two, sub)
    assert unit_missing[6].holds == "not known yet: 1 of 2 units have a mutation report"
