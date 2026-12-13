# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The chain of a part: one press runs the steps of Prepare, Calibrate, Run and Reproduce, and
it ends at a failure, a deviation, a step of the person and when it is asked to.

    uv run pytest tests/test_regen_eval_ui_chain.py
"""

# ruff: noqa: F401, F811 - the fixtures of ui_parts_help are imported to be found
from __future__ import annotations

import re
import shutil

import pytest
from conftest import BAD_CALC, break_sample_repo, git_available
from study_walk import (
    MODEL_SHA,
    A,
    files_that_no_command_writes,
    form_values,
    interface,
    plain_git,
    point_at_the_model,
    simple_model,
    text_of,
)
from ui_parts_help import (
    candidates_only,
    done,
    frozen,
    heading,
    home,
    jobs,
    lead,
    machine_part,
    press,
    reproducing,
    study,
    wait_chain,
)

from babregen_slm.ui import routes

pytestmark = [
    pytest.mark.regen,
    pytest.mark.slow,
    pytest.mark.skipif(shutil.which("lsof") is None, reason="lsof missing"),
    pytest.mark.skipif(not git_available(), reason="git is not installed"),
]


def test_prepare_writes_both_setup_files_with_one_press_and_ends_at_calibrate(
    study, tmp_path, monkeypatch
):
    import sys

    candidates_only(study)
    model = tmp_path / "m" / "q.gguf"
    model.parent.mkdir()
    model.write_bytes(b"weights")
    monkeypatch.setattr(routes, "model_files", lambda: (model,))
    monkeypatch.setattr(routes, "file_sha256", lambda path: MODEL_SHA)
    monkeypatch.setattr(
        routes,
        "setup_test_command",
        lambda root: [sys.executable, "-c", "print('2 passed in 0.01s')"],
    )
    with interface(study) as web:
        text = done(web)
        place = study / A / "setup"
        assert (place / "pytest.log").read_text() == "2 passed in 0.01s\n"
        assert (place / "model-sha256.txt").read_text() == f"{MODEL_SHA}  q.gguf\n"
        assert heading(web) == "Next: Calibrate"
        assert "Prepare &#10003;" in web.get("/study").body
        assert "Last part: Prepare, finished." in text
        assert "Last step:" not in text
        assert [k for k, _ in jobs(web)] == ["setup", "setup"]
        first = web.server.app.store.all()[-1]
        assert first.inputs["part"] == 1 and first.inputs["step"] == "pytest"
        page = web.get(f"/jobs/{first.id}").body
        assert "Part 1 of 7: Prepare, step 1 of 2" in text_of(page)
        assert 'href="/study"' in page


def test_a_hash_that_differs_from_the_plan_stops_prepare_after_the_log(
    study, tmp_path, monkeypatch
):
    import sys

    candidates_only(study)
    model = tmp_path / "m" / "q.gguf"
    model.parent.mkdir()
    model.write_bytes(b"weights")
    monkeypatch.setattr(routes, "model_files", lambda: (model,))
    monkeypatch.setattr(routes, "file_sha256", lambda path: "0" * 64)
    monkeypatch.setattr(
        routes,
        "setup_test_command",
        lambda root: [sys.executable, "-c", "print('2 passed in 0.01s')"],
    )
    with interface(study) as web:
        text = done(web)
        assert (study / A / "setup" / "pytest.log").is_file()
        assert not (study / A / "setup" / "model-sha256.txt").exists()
        assert "ended failed (the hash of the file differs from the plan)" in text
        assert "Last part:" not in text  # a part that stopped names its step
        assert "Last step: write model-sha256.txt" in text
        assert heading(web) == "Continue: Prepare"


def test_calibrate_scores_the_controls_runs_the_mutation_and_the_canary_in_order(study):
    files_that_no_command_writes(study)
    with simple_model() as model, interface(study) as web:
        point_at_the_model(web, model.url)
        text = done(web)
        kinds = [k for k, _ in jobs(web)]
        assert kinds == ["score", "mutate", "local"], jobs(web)
        assert heading(web) == "Next: Run"
        assert "Calibrate &#10003;" in web.get("/study").body
        assert "Last part: Calibrate, finished." in text
        assert (study / A / "controls" / "calc-positive").is_dir()


def test_a_control_with_the_wrong_verdict_stops_calibrate_and_nothing_later_runs(study):
    files_that_no_command_writes(study)
    (study / A / "controls" / "candidates" / "calc-positive.py").write_text(BAD_CALC)
    with simple_model() as model, interface(study) as web:
        point_at_the_model(web, model.url)
        text = done(web)
        assert [k for k, _ in jobs(web)] == ["score"]
        assert not (study / A / "mutation").exists()
        assert not (study / A / "canary").exists()
        block = text_of(lead(web))
        assert "Stop: the control calc-positive" in block
        assert "Calibrate stopped at: the control calc-positive" in text
        assert text.count("Calibrate stopped at:") == 1
        assert lead(web).count("<form") == 0  # a Stop of the guide is the person's


def test_stop_after_this_step_ends_a_chain_and_a_restart_offers_the_part_again(study):
    files_that_no_command_writes(study)
    with simple_model() as model:
        with interface(study) as web:
            point_at_the_model(web, model.url)
            done(web)  # Calibrate
            assert heading(web) == "Next: Run"
            assert "Prepare" in text_of(web.get("/study").body)
            press(web)
            running = web.get("/study").body
            assert "Running: Run" in running and '<body data-refresh="5">' in running
            stop = web.post("/study/chain", form_values(lead(web)))
            assert stop.status == 303
            wait_chain(web)
            text = text_of(web.get("/study").body)
            assert "Run stopped after Run 1 of 2" in text
            assert re.search(r"Run: 1 of 2", text)
            assert heading(web) == "Continue: Run"
        with interface(study) as web:  # a restart: no chain is on
            assert web.server.app.chain is None
            assert heading(web) == "Continue: Run"
            before = len(jobs(web))
            text = done(web)
            assert "Run &#10003;" in web.get("/study").body
            assert [k for k, _ in jobs(web)[before:]] == ["local"]
            assert "Last part: Run, finished." in text
            assert heading(web) == "Next: Reproduce"


def test_reproduce_scores_again_commits_once_and_pushes_from_one_press(reproducing):
    root, bare = reproducing
    before = plain_git(root, "rev-list", "--count", "HEAD")
    with interface(root) as web:
        said = text_of(lead(web))
        assert "Reproduce: scores every final candidate again" in said
        assert "commits the" in said and "files of the machine part on study" in said
        assert "pushes to origin/study" in said
        asked = len(jobs(web))
        text = done(web)
        kinds = [k for k, _ in jobs(web)[asked:]]
        assert kinds == ["rescore", "check", "commit", "push"], kinds
        assert plain_git(root, "rev-list", "--count", "HEAD") == str(int(before) + 1)
        assert plain_git(root, "log", "-1", "--format=%s") == routes.STUDY_MESSAGE
        assert plain_git(root, "status", "--short") == ""
        head = plain_git(root, "rev-parse", "HEAD")
        assert (
            plain_git(bare.parent, "--git-dir", str(bare), "rev-parse", "study") == head
        )
        assert "Reproduce &#10003;" in web.get("/study").body
        assert heading(web) == "Stop: prepare the gate"  # the agents are not approved
        assert "Last part: Reproduce, finished." in text


def test_a_strict_check_with_a_finding_stops_reproduce_before_the_commit(reproducing):
    root, _bare = reproducing
    head = plain_git(root, "rev-parse", "HEAD")
    break_sample_repo(root)  # a forbidden import: an error of the check
    with interface(root) as web:
        asked = len(jobs(web))
        text = done(web)
        assert [k for k, _ in jobs(web)[asked:]] == ["rescore", "check"]
        assert plain_git(root, "rev-parse", "HEAD") == head
        assert "Check the records strictly ended result" in text
        assert "so nothing after it has run" in text
        assert heading(web) == "Continue: Reproduce"


def test_an_unexpected_file_stops_reproduce_before_the_commit_and_names_it(reproducing):
    root, _bare = reproducing
    head = plain_git(root, "rev-parse", "HEAD")
    (root / A / "notes.txt").write_text("not a result\n")
    with interface(root) as web:
        text = done(web)
        assert plain_git(root, "rev-parse", "HEAD") == head
        assert "Reproduce stopped before the commit" in text
        assert f"{A}/notes.txt" in text
        assert 'href="/study/commit"' in web.get("/study").body
        listed = text_of(web.get("/study/commit").body)
        assert f"{A}/notes.txt" in listed
