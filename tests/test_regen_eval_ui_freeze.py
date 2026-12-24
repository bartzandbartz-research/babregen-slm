# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The freeze of a study by presses on the setup page.

Each test is an evaluation of ``ui.freeze`` (intents UIFRZ-1 to UIFRZ-6). The project is the
sample project of babregen with the templates of the study written into it, a fake model
server and a git identity of the repository.
"""

from __future__ import annotations

import html as _html
import re
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from babregen import load_spec, new_decision, studyplan
from babregen._tools import ConfigurationError
from conftest import UNIT_NAME as UNIT
from conftest import git
from freeze_project import (
    COMMITTED,
    COPIED,
    HASH_FILE,
    MODEL,
    PLAN,
    PROTOCOL,
    RECORD,
    SHA,
    TAG,
    add_templates,
    branch_of,
    browsing,
    digest_of,
    hash_the_model,
    highlighted,
    job_of,
    main_of,
    optional,
    press,
    snapshot,
    strict_check,
    text,
)

from babregen_slm import lmstudio
from babregen_slm.lmstudio import DEFAULT_CONTEXT_LENGTH, EARLIER_CONTEXT_LENGTH
from babregen_slm.ui import config, freeze, freeze_pages, guide, routes
from babregen_slm.ui.improve import ImproveState
from babregen_slm.ui.improve_engine import Accepted

pytestmark = pytest.mark.regen

DECISION = f"regen/decisions/{RECORD}.toml"


@pytest.fixture
def project(git_repo):
    """The sample project with its templates committed and the hash of the model written."""
    add_templates(git_repo)
    hash_the_model(git_repo)
    return git_repo


def rows(page: str) -> dict[str, list[str]]:
    table = main_of(page).split("<table", 1)[1].split("</table>", 1)[0]
    found = {}
    for row in re.findall(r"<tr>(.*?)</tr>", table, re.DOTALL)[1:]:
        cells = [text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.DOTALL)]
        found[cells[0]] = cells
    return found


def commits(root: Path) -> int:
    return int(git(root, "rev-list", "--count", "HEAD"))


# --- UIFRZ-1: what the page offers ------------------------------------------------


def test_the_page_shows_the_whole_record_and_one_press_that_names_what_it_does(project):
    with browsing(project) as web:
        page = web.get("/").body
    shown = text(main_of(page))
    template = PROTOCOL.split('decision = """\n', 1)[1].split('"""', 1)[0]
    filled = text(
        template.replace("{model_sha256}", SHA)
        .replace("{model}", MODEL)
        .replace("{context_length}", str(DEFAULT_CONTEXT_LENGTH))
    )
    assert filled in shown, "the decision text is shown in full, placeholders filled"
    for word in (
        RECORD, TAG, "A study on the sample project", "The protocol is fixed",
        f"model SHA-256 {SHA}", "file:regen/decisions/why-add.toml", "approved by t",
        branch_of(project), "regen/ui.toml", "regen/decisions/my-study.toml",
        "babregen check --strict",
    ):  # fmt: skip
        assert word in shown, word
    for _, target in COPIED.values():
        assert target in shown, target
    assert f'model = "{MODEL}"' in _html.unescape(page)
    assert f'model_sha256 = "{SHA}"' in _html.unescape(page)
    assert "template-model" not in page and "0" * 64 not in page
    assert "temperature = 0.7" in _html.unescape(page)
    assert highlighted(page) == ["button Freeze the study as t"]
    assert re.search(r"<details open>\s*<summary>[^<]*decision", page)
    block = page.split('id="freeze"', 1)[1].split("</main>")[0]
    assert "style=" not in block and "<script" not in block and "onclick" not in block


def test_nothing_is_written_before_a_press(project):
    before = snapshot(project)
    head = git(project, "rev-parse", "HEAD")
    with browsing(project) as web:
        for _ in range(2):
            assert web.get("/").status == 200
            assert web.get("/study").status == 200
    assert snapshot(project) == before
    assert git(project, "rev-parse", "HEAD") == head and git(project, "tag") == ""


def test_without_templates_the_block_is_absent_and_the_terminal_way_is_named(git_repo):
    hash_the_model(git_repo)
    with browsing(git_repo) as web:
        page = web.get("/").body
        study = web.get("/study").body
    assert 'id="freeze"' not in page and "Freeze the study" not in page
    assert "terminal" in text(main_of(page)) and "sec-fw-freeze" in page
    assert "Freeze the study" not in study


def test_a_missing_git_name_offers_no_press_and_the_row_says_how(project):
    git(project, "config", "user.name", "")
    with browsing(project) as web:
        page = web.get("/").body
        refused = web.post("/freeze", {"digest": "0" * 64})
    assert "Freeze the study as" not in page
    assert "git config user.name" in text(main_of(page))
    assert refused.status == 409 and "user.name" in text(refused.body)
    assert git(project, "tag") == "" and not (project / DECISION).exists()


@pytest.mark.parametrize(
    ("loaded", "words"),
    [
        ((), "no model is loaded"),
        (((MODEL, 4096),), "context length"),
        (((MODEL, 65536), ("other", 65536)), "2 models loaded"),
    ],
)
def test_a_model_that_is_not_the_loaded_one_waits_and_no_press_is_offered(
    project, loaded, words
):
    with browsing(project, loaded) as web:
        page = web.get("/").body
    shown = text(main_of(page))
    assert "Freeze the study as" not in page and words in shown
    assert "The freeze waits for the model server" in shown
    assert 'name="digest"' not in page


def test_a_hash_that_is_not_computed_comes_first_and_the_press_waits_for_it(
    project, tmp_path, monkeypatch
):
    (project / HASH_FILE).unlink()
    home = tmp_path / "home"
    place = home / ".lmstudio" / "models" / "maker" / "repo"
    place.mkdir(parents=True)
    (place / "model-q4.gguf").write_bytes(b"model bytes")
    monkeypatch.setattr(routes, "model_files", lambda: lmstudio.model_files(home))
    with browsing(project) as web:
        page = web.get("/").body
        assert "Freeze the study as" not in page
        assert "waits for the hash" in text(main_of(page))
        assert highlighted(page) == [
            "button Hash the model file and write model-sha256.txt"
        ]
        chosen = re.search(r'name="file" value="([^"]+)"', page).group(1)
        done = job_of(web, web.post("/freeze/hash", {"file": chosen}))
        after = web.get("/").body
    import hashlib

    digest = hashlib.sha256(b"model bytes").hexdigest()
    assert (project / HASH_FILE).read_text() == f"{digest}  model-q4.gguf\n"
    assert "ok" in text(done)
    assert highlighted(after) == ["button Freeze the study as t"]
    assert digest in _html.unescape(after)


# --- UIFRZ-9: the context length of the plan ---------------------------------------

EARLIER = ((MODEL, EARLIER_CONTEXT_LENGTH),)


def context_block(page: str) -> str:
    return page.split('<section id="context-length">', 1)[1].split("</section>", 1)[0]


def test_the_page_proposes_the_context_length_of_a_new_study_and_says_what_it_means(
    project,
):
    assert DEFAULT_CONTEXT_LENGTH == 65536 and EARLIER_CONTEXT_LENGTH == 32768
    with browsing(project) as web:
        page = web.get("/").body
    block = context_block(page)
    said = text(block)
    assert "gets the context length 65536 tokens, the proposal for a new study" in said
    for words in (
        "The request and the reply of the model share the context length.",
        "gives a reasoning model room and costs memory and time",
        "not directly comparable with an older study",
        "To accept 65536, go on with the freeze below.",
    ):
        assert words in said, words
    assert 'name="context_length" inputmode="numeric" value="65536"' in block
    assert re.findall(r"<button[^>]*>(.*?)</button>", block) == [
        "Use this context length",
        "Use 32768, as studies before babregen 3.0",
    ]
    # the value of the template, 8192, is replaced in the plan and in the record
    # (a token or a hash of the page may hold the digits 8192 by chance)
    shown = _html.unescape(page)
    assert "context_length = 65536" in shown and "context_length = 8192" not in shown
    assert "context length 8192" not in shown
    assert "placeholder" not in said
    assert page.index('id="context-length"') < page.index('id="freeze"')
    assert highlighted(page) == ["button Freeze the study as t"]


def test_a_changed_context_length_reaches_the_plan_and_the_record(project):
    with browsing(project, EARLIER) as web:
        reply = web.post("/freeze/context", {"context_length": " 32768 "})
        assert (reply.status, reply.headers["location"]) == (303, "/#context-length")
        page = web.get("/").body
        said = text(context_block(page))
        assert "context length 32768 tokens, as studies before babregen 3.0" in said
        assert "Use 65536, the proposal for a new study" in said
        assert "context_length = 32768" in _html.unescape(page)
        done = job_of(web, press(web))
    assert "failed" not in done.split("<h1>")[1].split("</dl>")[0], text(done)[:500]
    assert studyplan.load_ui(project).plan.generator.context_length == 32768
    record = (project / DECISION).read_text(encoding="utf-8")
    assert "context length 32768" in " ".join(record.split())
    assert git(project, "status", "--porcelain", "--untracked-files=no") == ""


def test_any_positive_whole_number_is_taken(project):
    with browsing(project, ((MODEL, 12345),)) as web:
        assert web.post("/freeze/context", {"context_length": "12345"}).status == 303
        page = web.get("/").body
    assert "12345 tokens, the value that you entered" in text(context_block(page))
    assert "context_length = 12345" in _html.unescape(page)


@pytest.mark.parametrize("kept", [b"\xff\xfe", b"none\n", b"0\n"])
def test_a_kept_value_that_cannot_be_read_gives_the_proposal(project, kept):
    with browsing(project) as web:
        web.post("/freeze/context", {"context_length": "32768"})
        state = web.server.app.project.state_dir
        (state / freeze_pages.CONTEXT_FILE).write_bytes(kept)
        page = web.get("/").body
    assert "65536 tokens, the proposal for a new study" in text(context_block(page))


@pytest.mark.parametrize("entered", ["many", "", "0", "-5", "1.5", "65536 tokens", "٣"])
def test_a_value_that_is_no_positive_whole_number_is_refused_and_changes_nothing(
    project, entered
):
    with browsing(project) as web:
        before = digest_of(web.get("/").body)
        refused = web.post("/freeze/context", {"context_length": entered})
        after = web.get("/").body
    assert refused.status == 409
    assert "is no context length" in text(refused.body)
    assert "positive whole number" in text(refused.body)
    assert digest_of(after) == before and "65536 tokens" in text(context_block(after))


def test_a_model_loaded_with_another_context_length_gets_the_command_that_loads_it(
    project,
):
    with browsing(project, EARLIER) as web:
        page = web.get("/").body
    shown = text(main_of(page))
    assert "The freeze waits for the model server" in shown
    assert (
        f"{MODEL} is loaded with the context length 32768, and the plan of this page "
        f"gets 65536. Unload it with lms unload {MODEL} and load it again with "
        f"lms load {MODEL} --context-length 65536 --parallel 1. Or choose 32768"
    ) in shown
    assert 'name="digest"' not in page
    assert "Use 32768, as studies before babregen 3.0" in text(context_block(page))


def test_without_a_model_the_page_names_the_load_command_for_the_chosen_value(project):
    with browsing(project, ()) as web:
        web.post("/freeze/context", {"context_length": "32768"})
        shown = text(main_of(web.get("/").body))
    assert "lms load <model> --context-length 32768 --parallel 1" in shown


def test_a_template_without_the_placeholder_is_told_to_check_its_text(git_repo):
    add_templates(git_repo, commit=False)
    path = git_repo / "templates" / "study" / "protocol.toml"
    path.write_text(
        path.read_text().replace("{context_length}", "8192"), encoding="utf-8"
    )
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-q", "-m", "the templates of the study")
    hash_the_model(git_repo)
    with browsing(git_repo) as web:
        said = text(context_block(web.get("/").body))
    assert "does not hold the placeholder {context_length}" in said


def test_after_the_freeze_the_context_length_is_not_changed_by_a_press(project):
    with browsing(project) as web:
        job_of(web, press(web))
        page = web.get("/").body
        refused = web.post("/freeze/context", {"context_length": "32768"})
    assert 'id="context-length"' not in page
    assert refused.status == 409 and "before the freeze" in text(refused.body)
    assert studyplan.load_ui(project).plan.generator.context_length == 65536


# --- UIFRZ-2: the press --------------------------------------------------------------


def test_the_press_freezes_in_one_commit_with_an_annotated_tag(project):
    before = commits(project)
    with browsing(project) as web:
        done = job_of(web, press(web, tag="evil", path="../x", model="other"))
    assert "failed" not in done.split("<h1>")[1].split("</dl>")[0], text(done)[:500]
    assert commits(project) == before + 1
    assert git(project, "show", "--name-only", "--format=%s", "HEAD").splitlines() == [
        f"study: protocol {RECORD} and plan",
        "",
        *COMMITTED,
    ]
    assert git(project, "cat-file", "-t", TAG) == "tag"
    assert git(project, "rev-parse", f"{TAG}^{{commit}}") == git(
        project, "rev-parse", "HEAD"
    )
    assert git(project, "tag") == TAG
    assert git(project, "status", "--porcelain", "--untracked-files=no") == ""
    spec = load_spec(project)
    record = spec.decisions[RECORD]
    assert record.approved_by == "t" and list(record.assumes) == [
        f"model SHA-256 {SHA}"
    ]
    assert RECORD in spec.architecture.decisions
    ui = studyplan.load_ui(project)
    made = ui.plan.generator
    assert (ui.protocol, ui.study) == (RECORD, "study")
    assert (made.model, made.model_sha256) == (MODEL, SHA)
    assert (made.temperature, made.top_p, made.top_k, made.score_timeout) == (
        0.7,
        0.8,
        20,
        120,
    )
    assert made.context_length == DEFAULT_CONTEXT_LENGTH and made.template == "qwen4"
    for text_, target in COPIED.values():
        assert (project / target).read_text() == text_
    code, last = strict_check(project)
    assert code == 0 and last.endswith("0 errors, 0 warnings"), last


def test_a_press_with_another_state_than_the_preview_is_refused_and_writes_nothing(
    project,
):
    with browsing(project) as web:
        digest = digest_of(web.get("/").body)
    before = snapshot(project)
    with browsing(project, (("another-model", DEFAULT_CONTEXT_LENGTH),)) as other:
        refused = press(other, digest)
        page = other.get("/").body
    assert refused.status == 409
    assert "another-model" in text(refused.body) or "preview" in text(refused.body)
    assert snapshot(project) == before and git(project, "tag") == ""
    assert "another-model" in _html.unescape(page)
    with browsing(project) as web:
        assert press(web, "0" * 64).status == 409
    assert snapshot(project) == before


def plant_tag(root: Path) -> None:
    git(root, "tag", TAG)


def plant_record(root: Path) -> None:
    spec = load_spec(root)
    new_decision(
        spec, RECORD, title="Another record", driver="d", decision="x", approved_by="z"
    )


def plant_dirt(root: Path) -> None:
    path = root / "src" / "samplepkg" / "core" / "calc.py"
    path.write_text(path.read_text() + "\n# changed\n")


@pytest.mark.parametrize(
    ("plant", "words"),
    [
        (plant_tag, ["my-study-v1", "tag"]),
        (plant_record, [DECISION, "never overwritten"]),
        (plant_dirt, ["src/samplepkg/core/calc.py", "not committed"]),
    ],
)
def test_a_refusal_stops_before_anything_is_written_and_names_the_cause(
    project, plant, words
):
    with browsing(project) as web:
        digest = digest_of(web.get("/").body)
        plant(project)
        before = snapshot(project)
        head = git(project, "rev-parse", "HEAD")
        done = job_of(web, press(web, digest))
    said = text(done)
    assert "failed" in said
    for word in words:
        assert word in said, (word, said[:600])
    assert snapshot(project) == before and git(project, "rev-parse", "HEAD") == head
    assert not (project / "regen" / "ui.toml").exists()


def test_an_existing_different_copy_stops_the_press_and_names_the_file(project):
    target = project / COPIED["agents.toml"][1]
    with browsing(project) as web:
        digest = digest_of(web.get("/").body)
        target.write_text("format = 1\n# my own\n")
        page = web.get("/").body
        assert "regen/agents.toml exists and differs" in text(page)
        assert "Freeze the study as" not in page  # the page says why, with no press
        done = job_of(web, press(web, digest))
    assert "regen/agents.toml" in text(done) and "failed" in text(done)
    assert not (project / DECISION).exists() and git(project, "tag") == ""


def test_an_identical_copy_is_skipped(project):
    target = project / COPIED["agents.toml"][1]
    target.write_text(COPIED["agents.toml"][0])
    git(project, "add", ".")
    git(project, "commit", "-q", "-m", "the agents")
    with browsing(project) as web:
        done = job_of(web, press(web))
    assert "failed" not in done.split("<h1>")[1].split("</dl>")[0]
    assert git(project, "show", "--name-only", "--format=", "HEAD").splitlines() == [
        f for f in COMMITTED if f != "regen/agents.toml"
    ]


# --- UIFRZ-3: idempotence and failure in the middle ------------------------------------


def test_a_second_press_after_a_complete_freeze_changes_nothing(project):
    with browsing(project) as web:
        digest = digest_of(web.get("/").body)
        job_of(web, press(web, digest))
        before, head = snapshot(project), git(project, "rev-parse", "HEAD")
        tag = git(project, "rev-parse", TAG)
        again = job_of(web, press(web, digest))
    assert "already frozen" in text(again) and "failed" not in text(again)[:400]
    assert snapshot(project) == before
    assert (
        git(project, "rev-parse", "HEAD") == head
        and git(project, "rev-parse", TAG) == tag
    )
    assert commits(project) == 3


def test_a_press_after_a_failed_check_completes_once_the_defect_is_removed(project):
    defect = project / "regen" / "decisions" / "uncited.toml"
    with browsing(project) as web:
        digest = digest_of(web.get("/").body)
        new_decision(
            load_spec(project), "uncited", title="t", driver="d", decision="x",
            approved_by="a",
        )  # fmt: skip
        assert defect.is_file()
        head = git(project, "rev-parse", "HEAD")
        failed = job_of(web, press(web, digest))
        said = text(failed)
        assert "failed" in said and "babregen check --strict" in said
        assert "COMPACT" in said or "warning" in said
        for written in (DECISION, "regen/ui.toml", "regen/architecture.toml"):
            assert written in said, written
        assert git(project, "rev-parse", "HEAD") == head and git(project, "tag") == ""
        assert (project / DECISION).is_file()
        assert "Freeze the study as t" in web.get("/").body
        defect.unlink()
        done = job_of(web, press(web, digest))
    assert "failed" not in done.split("<h1>")[1].split("</dl>")[0], text(done)[:400]
    assert commits(project) == int(git(project, "rev-list", "--count", head)) + 1
    assert git(project, "cat-file", "-t", TAG) == "tag"
    assert strict_check(project)[0] == 0


def test_a_tag_that_is_missing_after_a_commit_is_set_on_that_commit(project):
    with browsing(project) as web:
        digest = digest_of(web.get("/").body)
        job_of(web, press(web, digest))
        git(project, "tag", "-d", TAG)
        job_of(web, press(web, digest))
    assert git(project, "cat-file", "-t", TAG) == "tag"
    assert git(project, "rev-parse", f"{TAG}^{{commit}}") == git(
        project, "rev-parse", "HEAD"
    )
    assert commits(project) == 3


# --- UIFRZ-4: a detached head --------------------------------------------------------


def test_a_detached_head_is_given_the_branch_study_and_then_the_freeze(project):
    first = git(project, "rev-parse", "HEAD")
    git(project, "checkout", "-q", "--detach")
    before = snapshot(project)
    with browsing(project) as web:
        page = web.get("/").body
        assert "Freeze the study as" not in page
        assert highlighted(page) == ["button Create the branch study"]
        assert "git switch -c study" in text(main_of(page))
        done = job_of(web, web.post("/freeze/branch", {"head": first}))
        assert snapshot(project) == before
        assert branch_of(project) == "study"
        assert "failed" not in done.split("<h1>")[1].split("</dl>")[0]
        after = web.get("/").body
        assert highlighted(after) == ["button Freeze the study as t"]
        job_of(web, press(web))
    assert git(project, "cat-file", "-t", TAG) == "tag"
    assert git(project, "rev-parse", "study") == git(project, "rev-parse", "HEAD")


def test_a_detached_head_is_no_red_state_of_the_row_project(project):
    """Study of 2026-12-14: a clone at a tag showed the red state ``missing`` with "check
    out a branch first" while the block below offered the branch. The freeze makes the
    branch, so the row says so; a head that no freeze can mend stays red."""
    git(project, "checkout", "-q", "--detach")
    with browsing(project) as web:
        row = rows(web.get("/").body)["project"]
    assert "by the freeze" in row[3] and "missing" not in row[3], row
    assert "The freeze below creates the branch study" in row[3]
    assert "check out a branch first" not in row[3]


def test_the_branch_press_needs_the_head_that_was_shown(project):
    git(project, "checkout", "-q", "--detach")
    with browsing(project) as web:
        done = job_of(web, web.post("/freeze/branch", {"head": "0" * 40}))
    assert "failed" in text(done)
    still = subprocess.run(
        ["git", "symbolic-ref", "-q", "HEAD"],
        cwd=project,
        capture_output=True,
        check=False,
    )
    assert still.returncode == 1  # the head is still detached


# --- UIFRZ-5: after the freeze --------------------------------------------------------


def test_after_the_freeze_the_rows_name_record_tag_and_commit_and_the_study_goes_on(
    project,
):
    with browsing(project) as web:
        job_of(web, press(web))
        page = web.get("/").body
        study = web.get("/study").body
    found = rows(page)
    protocol = next(c for n, c in found.items() if n == "protocol record")
    freeze_row = next(c for n, c in found.items() if n == "freeze tag")
    commit_id = git(project, "rev-parse", "--short=10", "HEAD")
    assert "ok" in protocol[3] and RECORD in protocol[1]
    assert "ok" in freeze_row[3] and TAG in freeze_row[1] and commit_id in freeze_row[1]
    assert "not found by the interface" not in page
    assert "Freeze the study as" not in page and 'id="freeze"' not in page
    assert 'name="protocol"' not in page  # frozen: no form of the two values
    assert "Freeze the study" not in study


def test_a_study_frozen_in_a_terminal_is_found_by_its_tag_and_every_tag_is_listed(
    project,
):
    spec = load_spec(project)
    new_decision(
        spec, "terminal-study", title="t", driver="d", decision="x", approved_by="a",
        cite=True,
    )  # fmt: skip
    studyplan.write_ui(
        project, studyplan.UiConfig(protocol="terminal-study", study="study")
    )
    git(project, "add", ".")
    git(project, "commit", "-q", "-m", "freeze")
    git(project, "tag", "frozen-a")
    git(project, "tag", "-a", "frozen-b", "-m", "b")
    git(project, "tag", "not-here", "HEAD~1")
    with browsing(project) as web:
        found = rows(web.get("/").body)
    row = found["freeze tag"]
    assert "ok" in row[3] and "frozen-a" in row[1] and "frozen-b" in row[1]
    assert "not-here" not in row[1]


def test_a_project_that_is_not_frozen_says_so_in_the_row(project):
    with browsing(project) as web:
        found = rows(web.get("/").body)
    row = found["freeze tag"]
    assert "missing" in row[3] and "not found by the interface" not in " ".join(row)


def test_the_study_page_leads_to_the_freeze_while_the_study_is_not_frozen(project):
    with browsing(project) as web:
        study = web.get("/study").body
    assert highlighted(study) == ["/#freeze"]
    assert "Freeze the study" in text(main_of(study))


def test_with_a_study_named_the_setup_page_still_leads_with_the_freeze(project):
    studyplan.write_ui(project, studyplan.UiConfig(study="study"))
    git(project, "add", ".")
    git(project, "commit", "-q", "-m", "the study directory")
    with browsing(project) as web:
        setup, study = web.get("/").body, web.get("/study").body
    assert highlighted(setup) == ["button Freeze the study as t"]
    assert highlighted(study) == ["/#freeze"]
    assert "Next: Freeze the study" in text(main_of(study))


def test_the_tags_of_a_record_are_those_of_the_commit_that_added_it(project):
    assert freeze.record_tags(project, "why-add")[0] == ()
    git(project, "tag", "first", "HEAD~1")
    git(project, "tag", "-a", "second", "-m", "s", "HEAD~1")
    git(project, "tag", "elsewhere", "HEAD")
    git(project, "tag", "later", "HEAD~1")
    tags, at = freeze.record_tags(project, "why-add")
    assert at == git(
        project,
        "log",
        "--diff-filter=A",
        "--format=%H",
        "--",
        "regen/decisions/why-add.toml",
    )
    assert tags == ("first", "later", "second")
    assert freeze.record_tags(project, "../x") == ((), "")
    assert freeze.templates_present(project)


# --- UIFRZ-6: the push of branch and tag ---------------------------------------------


@pytest.fixture
def upstream(project, tmp_path):
    bare = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    git(project, "remote", "add", "origin", str(bare))
    return bare


def pushed_refs(bare: Path) -> set[str]:
    out = subprocess.run(
        ["git", "--git-dir", str(bare), "for-each-ref", "--format=%(refname)"],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    return set(out.split())


def test_with_an_upstream_the_result_offers_the_push_of_branch_and_tag(
    project, upstream
):
    """The push is optional: the one highlighted control of the result is the link back to
    the study, whose page has the press of the next part, and the push is a quiet block
    below it."""
    branch = branch_of(project)
    git(project, "push", "-q", "-u", "origin", branch)
    with browsing(project) as web:
        done = job_of(web, press(web))
        label = f"Push the branch and the tag {TAG} to origin"
        assert highlighted(done) == ["/study"]
        assert highlighted(web.get("/study").body) == ["button Prepare"]
        assert "The study now: Next: Prepare." in text(done)
        assert label not in " ".join(highlighted(done))
        assert "Next: push the branch and the tag" not in text(done)
        quiet = optional(done)
        assert "Optional: push the branch and the tag" in text(quiet)
        assert f">{label}</button>" in quiet and "Nothing waits for it" in text(quiet)
        action = re.search(r'action="(/push/[^"]+)"', done).group(1)
        head = re.search(r'name="head" value="([0-9a-f]{40})"', done).group(1)
        result = web.get(web.post(action, {"head": head}).headers["location"]).body
    assert "failed" not in result.split("<h1>")[1].split("</dl>")[0], text(result)[:400]
    assert pushed_refs(upstream) == {f"refs/heads/{branch}", f"refs/tags/{TAG}"}
    held = subprocess.run(
        ["git", "--git-dir", str(upstream), "rev-parse", f"refs/heads/{branch}"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    assert held == git(project, "rev-parse", "HEAD")


def test_without_an_upstream_the_first_push_publishes_the_tag_too(project, upstream):
    branch = branch_of(project)
    with browsing(project) as web:
        done = job_of(web, press(web))
        label = f"Push the branch and the tag {TAG} to origin"
        assert highlighted(done) == ["/study"]
        assert highlighted(web.get("/study").body) == ["button Prepare"]
        assert "The study now: Next: Prepare." in text(done)
        assert label not in " ".join(highlighted(done))
        quiet = optional(done)
        assert "Optional: publish the branch" in text(quiet)
        assert f">{label}</button>" in quiet
        assert "Nothing waits for it" in text(quiet)
        assert "later commits of the parts are pushed too" in text(quiet)
        assert "goes on when" not in text(done) and "is the next action" not in text(
            done
        )
        action = re.search(r'action="(/push/[^"]+)"', done).group(1)
        fields = dict(re.findall(r'name="(head|url|first)" value="([^"]*)"', done))
        result = web.get(web.post(action, fields).headers["location"]).body
    assert "failed" not in result.split("<h1>")[1].split("</dl>")[0], text(result)[:400]
    assert pushed_refs(upstream) == {f"refs/heads/{branch}", f"refs/tags/{TAG}"}


def test_without_a_remote_the_result_goes_on_with_the_study(project):
    with browsing(project) as web:
        done = job_of(web, press(web))
    assert "Push the branch" not in done
    assert "Back to the study" in done


# --- blindness and the commit functions ---------------------------------------------------


def test_a_changed_file_below_a_review_directory_is_not_named(project):
    sealed = project / "regen" / "runs" / "study" / "gate" / "sealed"
    sealed.mkdir(parents=True)
    (sealed / "secret.toml").write_text("x = 1\n")
    git(project, "add", "-f", ".")
    git(project, "commit", "-q", "-m", "a sealed file")
    with browsing(project) as web:
        digest = digest_of(web.get("/").body)
        (sealed / "secret.toml").write_text("x = 2\n")
        page = text(web.get("/").body)
        said = text(job_of(web, press(web, digest)))
    for shown in (page, said):
        assert "not committed" in shown and "a file below a review directory" in shown
        assert "secret.toml" not in shown and "sealed/" not in shown
    assert "failed" in said and not (project / DECISION).exists()


def test_the_freeze_runs_only_git_and_babregen_with_argument_lists(
    project, monkeypatch
):
    calls: list[tuple] = []
    real = subprocess.run

    def spy(args, *a, **kw):
        calls.append((args, kw.get("shell", False)))
        return real(args, *a, **kw)

    monkeypatch.setattr(subprocess, "run", spy)
    with browsing(project) as web:
        job_of(web, press(web))
    assert calls and all(isinstance(args, list) and not shell for args, shell in calls)
    programs = {Path(args[0]).name for args, _ in calls}
    assert all(p == "git" or p.startswith("python") for p in programs), programs
    asked = [args for args, _ in calls if args[0] != "git"]
    assert asked and all(a[1:3] == ["-m", "babregen"] for a in asked), asked


def test_the_press_ignores_every_field_but_the_digest(project):
    with browsing(project) as web:
        digest = digest_of(web.get("/").body)
        reply = web.post("/freeze", {"digest": digest, "tag": "evil", "study": "../x"})
        job_of(web, reply)
    assert git(project, "tag") == TAG and not (project.parent / "x").exists()


def test_a_tag_that_fails_after_the_commit_says_the_commit_was_made_and_a_press_sets_it(
    project,
):
    """`git tag` fails because a tag named ``my-study-v1/x`` holds the place of the tag. The
    commit was made by then, so the page must not say that nothing was committed."""
    with browsing(project) as web:
        digest = digest_of(web.get("/").body)
        git(project, "tag", f"{TAG}/x")
        head = git(project, "rev-parse", "HEAD")
        failed = text(job_of(web, press(web, digest)))
        made = git(project, "rev-parse", "HEAD")
        assert made != head
        assert "Nothing was committed" not in failed, failed[:800]
        assert (
            f"The commit {made[:12]} was made, and the tag was not set. Press again: "
            "the press sets the tag on that commit." in failed
        ), failed[:800]
        before = commits(project)
        git(project, "tag", "-d", f"{TAG}/x")
        done = text(job_of(web, press(web, digest)))
    assert "froze the study" in done, done[:600]
    assert commits(project) == before and git(project, "rev-parse", "HEAD") == made
    assert git(project, "rev-parse", f"{TAG}^{{commit}}") == made


def test_a_frozen_study_shows_no_form_of_the_protocol_and_refuses_its_post(project):
    """The protocol record and the study directory are committed and tagged by the freeze:
    a later change is a deviation, not a form."""
    with browsing(project) as web:
        job_of(web, press(web, digest_of(web.get("/").body)))
        assert 'action="/project"' not in web.get("/").body
        ui = (project / "regen" / "ui.toml").read_bytes()
        reply = web.post("/project", {"protocol": RECORD, "study": "elsewhere"})
        assert reply.status == 409, reply.status
        said = text(reply.body)
        assert f"The study is frozen at the tag {TAG}" in said
        assert "A change is a deviation; write it down." in said
    assert (project / "regen" / "ui.toml").read_bytes() == ui
    assert git(project, "status", "--porcelain", "--untracked-files=no") == ""


def test_a_project_that_was_never_frozen_keeps_the_form_and_its_post(git_repo):
    with browsing(git_repo) as web:
        assert 'action="/project"' in web.get("/").body
        reply = web.post("/project", {"protocol": "why-add", "study": "study"})
        assert reply.status == 303


# --- the heading names the press that the block offers --------------------------------

STEPS = (
    "A step of the freeze: the branch, then the hash of the model file, then the "
    "freeze itself."
)


def test_the_heading_of_the_block_names_the_press_it_offers(project):
    git(project, "checkout", "-q", "--detach")
    with browsing(project) as web:
        page = web.get("/").body
        assert "<h2>Next: Create the branch study</h2>" in page
        assert STEPS in text(main_of(page))
        assert 'id="freeze"' in page
        web.post("/freeze/branch", {"head": git(project, "rev-parse", "HEAD")})
        after = web.get("/").body
    assert "<h2>Next: Freeze the study</h2>" in after
    assert "Next: Create the branch study" not in after
    assert STEPS in text(main_of(after))


def test_the_heading_of_the_hash_block_names_the_hash(project, tmp_path, monkeypatch):
    (project / HASH_FILE).unlink()
    place = tmp_path / "home" / ".lmstudio" / "models" / "maker" / "repo"
    place.mkdir(parents=True)
    (place / "model-q4.gguf").write_bytes(b"model bytes")
    monkeypatch.setattr(
        routes, "model_files", lambda: lmstudio.model_files(tmp_path / "home")
    )
    with browsing(project) as web:
        page = web.get("/").body
    assert "<h2>Next: Hash the model file</h2>" in page
    assert "Next: Freeze the study" not in page
    assert STEPS in text(main_of(page))


# --- UIFRZ-10: the study after a finished one -------------------------------------


@pytest.fixture
def after_one(project):
    """A frozen study whose evaluation is changed and committed after it, as an accepted
    suggestion is, and what the plan of the next study says of it."""
    with browsing(project) as web:
        job_of(web, press(web))
    path = project / "tests" / "test_regen_eval_calc.py"
    path.write_text(path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    git(project, "add", ".")  # with the hash file, as the part Prepare commits it
    git(project, "commit", "-q", "-m", "test: a suggestion")
    return project, studyplan.Follows("study", "study-improve")


def offer_next(root: Path, web, follows) -> freeze.Offer:
    machine = config.load_machine(web.server.app.project.state_dir)
    before = freeze.unfinished_next(root) or studyplan.load_ui(root)
    return freeze.look(
        root, machine.local.endpoint, DEFAULT_CONTEXT_LENGTH, (before, follows)
    )


def test_a_next_study_has_a_directory_a_record_and_a_tag_of_its_own(after_one):
    root, follows = after_one
    study = snapshot(root / "regen" / "runs" / "study")
    with browsing(root) as web:
        found = offer_next(root, web, follows)
        assert found.freeze is not None, found.why
        assert not git(root, "status", "--porcelain")  # the preview writes nothing
        done = freeze.run(root, found.freeze)
    assert done.exit_class == "ok", done.message
    ui = studyplan.load_ui(root)
    assert (ui.protocol, ui.study) == (f"{RECORD}-2", "study-2")
    assert ui.plan is not None and ui.plan.follows == follows
    assert ui.plan.generator is not None and ui.plan.generator.model_sha256 == SHA
    assert git(root, "tag", "--points-at", "HEAD") == f"{RECORD}-2-v1"
    assert git(root, "show", "--name-only", "--format=", "HEAD").split() == sorted(
        [
            f"regen/decisions/{RECORD}-2.toml",
            "regen/architecture.toml",
            "regen/runs/study-2/README.md",
            "regen/runs/study-2/deviations.toml",
            "regen/ui.toml",
        ]
    )
    said = " ".join(load_spec(root).decisions[f"{RECORD}-2"].decision.split())
    assert "follows regen/runs/study, after the accepted suggestions" in said
    assert snapshot(root / "regen" / "runs" / "study") == study
    template = freeze.read_template(root)
    third = freeze.next_template(root, template, ui, studyplan.Follows("study-2"))
    assert (third.id, third.study) == (f"{RECORD}-3", "study-3")


def test_a_next_study_whose_freeze_stopped_goes_on_with_the_same_names(after_one):
    """The check stops the freeze after the record and the plan are written. The guide then
    names the page of the next study, and a press there completes it."""
    root, follows = after_one
    broken = root / "src" / "samplepkg" / "core" / "bad.py"
    with browsing(root) as web:
        found = offer_next(root, web, follows)
        assert found.freeze is not None
        assert freeze.unfinished_next(root) is None
        broken.write_text("from samplepkg.app import main\n", encoding="utf-8")
        done = freeze.run(root, found.freeze)
        assert done.exit_class == "failed" and done.next[0]["href"] == "/study/next"
        left = freeze.unfinished_next(root)
        assert left is not None and left.study == "study-2"
        action = guide.freeze_action(root)
        assert action is not None and action.href == "/study/next"
        broken.unlink()
        again = offer_next(root, web, follows)
        assert again.freeze is not None, again.why
        assert again.freeze.template.id == f"{RECORD}-2"
        assert freeze.run(root, again.freeze).exit_class == "ok"
    assert freeze.unfinished_next(root) is None
    assert git(root, "tag", "--points-at", "HEAD") == f"{RECORD}-2-v1"


def test_a_next_study_asks_for_the_model_of_the_study_before(after_one):
    root, follows = after_one
    with browsing(root, loaded=(("another-model", DEFAULT_CONTEXT_LENGTH),)) as web:
        found = offer_next(root, web, follows)
        assert found.freeze is None and found.state == "model"
        assert "the study before was made with fake-model" in found.why
        page = text(web.get("/study/next").body)
        assert "is not finished, so no study can follow it yet" in page
        reply = web.post("/freeze", {"digest": "0" * 64, "next": "on"})
        assert reply.status == 409
    assert not git(root, "status", "--porcelain")


# --- UIFRZ-11: the units and the seeds of the study after a finished one ---------------

OTHER = "samplepkg.core.other"

TWO = (
    PLAN.replace(
        'units = ["samplepkg.core.calc"]', f'units = ["samplepkg.core.calc", "{OTHER}"]'
    )
    + f"""
[[plan.controls]]
name = "other-positive"
unit = "{OTHER}"
expected = "accepted"

[[plan.repetitions]]
unit = "samplepkg.core.calc"
seed = 1

[[plan.repetitions]]
unit = "{OTHER}"
seed = 2

[[plan.changes]]
name = "1-unit"
stale = ["{OTHER}"]
"""
)
"""The plan of the templates with a second unit, a control and a repetition of it, and a
change after the runs."""


def test_the_plan_of_a_next_study_keeps_the_chosen_units_and_gets_the_chosen_seeds():
    plan = studyplan.load_plan(TWO, "plan.toml")
    assert freeze.new_seeds(plan.seeds) == (4, 5, 6)
    assert freeze.new_seeds(tuple(range(1, 11))) == tuple(range(11, 21))
    assert freeze.new_seeds((3, 7)) == (8, 9) and freeze.new_seeds(()) == ()
    assert freeze.seed_words(tuple(range(11, 21))) == "11 to 20"
    assert freeze.seed_words((1, 2)) == "1, 2" and freeze.seed_words((1, 3, 4)) == (
        "1, 3, 4"
    )
    one = freeze.chosen_plan(plan, freeze.Choice((UNIT,), (4, 5, 6)))
    assert (one.units, one.seeds) == ((UNIT,), (4, 5, 6))
    assert [c.name for c in one.controls] == ["calc-positive", "calc-negative"]
    # the repetition of the chosen unit moves to the first new seed, the other one goes
    assert one.repetitions == ((UNIT, 4),) and one.planned == 4
    assert one.changes == () and one.generator == plan.generator
    same = freeze.chosen_plan(plan, freeze.Choice((OTHER,), plan.seeds))
    assert (same.units, same.repetitions) == ((OTHER,), ((OTHER, 2),))
    assert [c.name for c in same.controls] == ["other-positive"]
    # no choice, and a choice without a unit of the template, keep all units and seeds
    for choice in (freeze.Choice(), freeze.Choice(("samplepkg.none",))):
        whole = freeze.chosen_plan(plan, choice)
        assert (whole.units, whole.seeds) == (plan.units, plan.seeds)
        assert whole.repetitions == plan.repetitions and whole.changes == ()


def test_the_record_of_a_next_study_states_its_units_its_seeds_and_its_runs(after_one):
    root, follows = after_one
    ui = studyplan.load_ui(root)
    template = freeze.read_template(root)
    two = freeze.next_template(
        root, replace(template, plan=TWO), ui, follows,
        freeze.Choice((UNIT,), (4, 5, 6)),
    )  # fmt: skip
    assert two.offered == (UNIT, OTHER) and two.choice == freeze.Choice(
        (UNIT,), (4, 5, 6)
    )
    assert two.decision.endswith(
        f"The units of this study are {UNIT}. Its seeds are 4 to 6 for each unit, and "
        f"seed 4 of {UNIT} a second time, 4 runs. Where the text above names other "
        "units, other seeds or another number of runs, these hold. The controls and the "
        "mutation analysis are made for these units only. A unit that is not named here "
        "is not regenerated and is taken as it is in the project."
    )
    both = freeze.next_template(root, replace(template, plan=TWO), ui, follows)
    assert (
        f"are {UNIT} and {OTHER}. Its seeds are 1 to 3 for each unit, and seed 1 of "
        in (both.decision)
    )
    assert "8 runs" in both.decision
    with browsing(root) as web:
        machine = config.load_machine(web.server.app.project.state_dir)
        found = freeze.look(
            root, machine.local.endpoint, DEFAULT_CONTEXT_LENGTH, (ui, follows),
            freeze.Choice((), (4, 5, 6)),
        )  # fmt: skip
        assert found.freeze is not None, found.why
        done = freeze.run(root, found.freeze)
    assert done.exit_class == "ok", done.message  # babregen check --strict passed
    now = studyplan.load_ui(root)
    assert now.plan is not None and (now.plan.units, now.plan.seeds) == (
        (UNIT,),
        (4, 5, 6),
    )
    said = " ".join(load_spec(root).decisions[f"{RECORD}-2"].decision.split())
    assert f"The units of this study are {UNIT}. Its seeds are 4 to 6" in said
    assert f"{now.plan.planned} runs. Where the text above names other units" in said
    broken = replace(template, plan="[plan\n")
    with pytest.raises(ConfigurationError):
        freeze.next_template(root, broken, ui, follows)


def suggestion(item: str, unit: str) -> Accepted:
    return Accepted(item, "sentence", unit, "CALC-1", "test_add", (), "", "0001.patch")


@pytest.fixture
def next_page(after_one, monkeypatch):
    """The project of `after_one` as a finished study whose one applied suggestion
    touched the unit, so that the page of the next study is offered. The attribute
    ``improve`` of the result is the state of the suggestions that the pages see."""
    root, _ = after_one
    found = SimpleNamespace(
        root=root,
        improve=ImproveState(
            begun=True,
            # I2 is accepted and not applied
            accepted=(suggestion("I1", UNIT), suggestion("I2", OTHER)),
            commits=(("I1", "abc1234", "test: a suggestion"),),
        ),
    )
    real = freeze_pages.state.of_request

    def finished(request):
        return replace(real(request), finished=True, improve=found.improve)

    monkeypatch.setattr(freeze_pages.state, "of_request", finished)
    return found


def choice_block(page: str) -> str:
    return page.split('<section id="next-choice">', 1)[1].split("</section>", 1)[0]


def marked(block: str) -> list[str]:
    """The values of the boxes and of the choice that are marked."""
    return re.findall(r'value="([^"]+)" checked', block)


def press_next(web) -> str:
    digest = digest_of(web.get("/study/next").body)
    return job_of(web, web.post("/freeze", {"digest": digest, "next": "on"}))


def test_the_page_of_the_next_study_offers_its_units_and_new_seeds(next_page):
    """The unit of the applied suggestion and new seeds are marked. The page says what
    each choice means, and the preview holds what is marked before anything is written.
    """
    root = next_page.root
    with browsing(root) as web:
        page = web.get("/study/next").body
        block = choice_block(page)
        said = text(block)
        assert "<h2>The units and the seeds</h2>" in block
        assert marked(block) == [UNIT, "new"]
        assert "an applied suggestion of regen/runs/study-improve touched" in said
        assert "New seeds, 4 to 6" in said
        assert "The same seeds as the study before, 1 to 3" in said
        for words in (
            freeze_pages.UNCHOSEN,
            freeze_pages.NEW_MEANING,
            freeze_pages.SAME_MEANING,
        ):
            assert words in said
        assert "Use these units and seeds" in block
        assert "seeds = [4, 5, 6]" in _html.unescape(page)
        assert "Its seeds are 4 to 6 for each unit, 3 runs." in text(page)
        assert not git(root, "status", "--porcelain")

        reply = web.post("/study/next/choice", {"unit": [UNIT], "seeds": "same"})
        assert reply.status == 303
        assert reply.headers["location"] == "/study/next#next-choice"
        page = web.get("/study/next").body
        assert marked(choice_block(page)) == [UNIT, "same"]
        assert "The marked units are those that you chose." in text(choice_block(page))
        assert "seeds = [1, 2, 3]" in _html.unescape(page)
        assert "Its seeds are 1 to 3 for each unit, 3 runs." in text(page)
        assert not git(root, "status", "--porcelain")

        kept = web.server.app.project.state_dir / freeze_pages.CHOICE_FILE
        before = kept.read_text()
        for fields in (
            {"seeds": "new"},
            {"unit": [UNIT, OTHER], "seeds": "new"},
            {"unit": [UNIT], "seeds": "7 8 9"},
        ):
            refused = web.post("/study/next/choice", fields)
            assert refused.status == 409, fields
            assert "Nothing was changed." in text(refused.body)
        assert kept.read_text() == before

        done = press_next(web)
        assert "study: protocol my-study-2 and plan" in text(done), text(done)[:800]
    now = studyplan.load_ui(root)
    assert now.study == "study-2" and now.plan is not None
    assert now.plan.seeds == (1, 2, 3) and now.plan.units == (UNIT,)


def two_units(root: Path) -> None:
    """The plan of the templates names a second unit, which has no unit record."""
    (root / "templates" / "study" / "plan.toml").write_text(TWO, encoding="utf-8")
    git(root, "commit", "-q", "-am", "test: a second unit in the plan of the template")


def test_only_the_chosen_units_are_planned_and_a_repetition_moves_to_a_new_seed(
    next_page,
):
    """The template names two units. The unit of the applied suggestion is marked alone,
    and the plan holds its controls, its runs and its repetition only."""
    root = next_page.root
    two_units(root)
    with browsing(root) as web:
        page = web.get("/study/next").body
        assert re.findall(r'name="unit" value="([^"]+)"', page) == [UNIT, OTHER]
        assert marked(choice_block(page)) == [UNIT, "new"]
        said = text(page)
        assert (
            f"Its seeds are 4 to 6 for each unit, and seed 4 of {UNIT} a second time, "
            "4 runs."
        ) in said
        shown = _html.unescape(page).split("regen/ui.toml as it is written", 1)[1]
        shown = shown.split("</pre>", 1)[0]
        assert OTHER not in shown and "other-positive" not in shown
        assert "1-unit" not in shown

        # both units: the second one has no unit record, so no press is offered
        reply = web.post("/study/next/choice", {"unit": [OTHER, UNIT], "seeds": "new"})
        assert reply.status == 303
        page = web.get("/study/next").body
        assert marked(choice_block(page)) == [UNIT, OTHER, "new"]
        assert f"names the unit {OTHER}, which has no unit record" in text(page)
        assert 'name="digest"' not in page

        web.post("/study/next/choice", {"unit": [UNIT], "seeds": "new"})
        done = press_next(web)
        assert "study: protocol my-study-2 and plan" in text(done), text(done)[:800]
    plan = studyplan.load_ui(root).plan
    assert plan is not None and plan.units == (UNIT,) and plan.seeds == (4, 5, 6)
    assert [c.name for c in plan.controls] == ["calc-positive", "calc-negative"]
    assert plan.repetitions == ((UNIT, 4),) and plan.planned == 4
    assert plan.changes == ()


def test_without_a_touched_unit_all_units_are_marked_and_an_old_choice_is_not_used(
    next_page,
):
    root = next_page.root
    two_units(root)
    next_page.improve = replace(next_page.improve, commits=())
    with browsing(root) as web:
        kept = web.server.app.project.state_dir / freeze_pages.CHOICE_FILE
        for text_of_file in (
            '{"follows": "study-0", "units": ["samplepkg.core.calc"], "seeds": "same"}',
            "no json",
            '{"follows": "study", "units": "samplepkg.core.calc", "seeds": "same"}',
        ):
            kept.write_text(text_of_file)
            block = choice_block(web.get("/study/next").body)
            assert marked(block) == [UNIT, OTHER, "new"], text_of_file
            assert "All units are marked, because no applied suggestion" in text(block)


def test_a_freeze_of_a_next_study_that_stopped_goes_on_with_its_units_and_seeds(
    next_page,
):
    """The check stops the freeze after the plan is written. The page then shows what was
    written and takes no other choice, and the next press completes the freeze."""
    root = next_page.root
    broken = root / "src" / "samplepkg" / "core" / "bad.py"
    with browsing(root) as web:
        broken.write_text("from samplepkg.app import main\n", encoding="utf-8")
        press_next(web)
        left = freeze.unfinished_next(root)
        assert left is not None and left.plan is not None
        assert left.plan.seeds == (4, 5, 6)
        broken.unlink()
        page = web.get("/study/next").body
        block = choice_block(page)
        assert "<form" not in block
        assert (
            f"It goes on with the units and the seeds that it wrote: {UNIT}, with the "
            "seeds 4 to 6."
        ) in text(block)
        reply = web.post("/study/next/choice", {"unit": [UNIT], "seeds": "same"})
        assert reply.status == 409
        done = press_next(web)
        assert "study: protocol my-study-2 and plan" in text(done), text(done)[:800]
    assert freeze.unfinished_next(root) is None
    plan = studyplan.load_ui(root).plan
    assert plan is not None and plan.seeds == (4, 5, 6)
