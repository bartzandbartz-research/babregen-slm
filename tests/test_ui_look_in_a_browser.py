# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Findings of looks at the interface in a real browser.

The first four are those of one look; the last twelve are those of the walk of the setup
page, the freeze and the first part of the study on 2026-12-13 (see the section at the
end of the file).

A log of the test suite that ended with errors counted as a done setup, the buttons of the
coach looked like the one highlighted control, a push to a remote that holds a branch with
a name below the name of the branch showed git's raw message only, and the help of the
coach named the Downloads folder as the default way of an answers file.
"""

# ruff: noqa: PLC0414 - the fixtures of the whole study are imported to be found
from __future__ import annotations

import dataclasses
import hashlib
import re
import shlex
import shutil
import subprocess
import sys
import time
from html import unescape

import freeze_project as fp
import pytest
from babregen import studyplan
from babregen._tools import ConfigurationError
from conftest import git
from test_regen_eval_ui_freeze import rows
from test_start import bare as bare
from test_start import config_home as config_home
from test_start import notice, templates_with_agents, three_pages
from test_ui_review_submit import sealed
from test_ui_study_page import PLAN, candidates, named
from test_ui_whole_study import coding_part as coding_part
from test_ui_whole_study import frozen as frozen
from test_ui_whole_study import home as home
from test_ui_whole_study import walks as walks
from test_ui_whole_study import with_upstream
from ui_client import Client, running
from ui_review_walk import address_of
from ui_study_help import STUDY, UNIT, text_of

from babregen_slm import coach, lmstudio
from babregen_slm.ui import agents, commit, guide, html, routes

TAILS = [
    ("26 passed in 0.01s", True),
    ("26 passed, 2 warnings in 0.3s", True),
    ("1 passed, 1 warning in 0.3s", True),
    ("============ 3 passed in 0.02s ============", True),
    ("26 passed in 12.30s (0:00:12)", True),
    ("some line\n\n26 passed in 0.01s\n\n", True),
    ("1 failed, 25 passed in 0.1s", False),
    ("4 errors in 0.04s", False),
    ("no tests ran in 0.00s", False),
    ("25 passed, 1 xfailed in 0.1s", False),
    ("25 passed, 1 error in 0.1s", False),
    ("26 passed in 0.01s\nsegmentation fault", False),
    ("", False),
    ("   \n\n", False),
]


@pytest.mark.parametrize(("text", "expected"), TAILS)
def test_only_a_log_that_counts_nothing_but_passed_tests_passes(text, expected):
    assert guide.passed_only(text) is expected


def test_the_tails_are_what_pytest_prints(tmp_path):
    """The strings above are the real last lines of pytest, so a change of its format
    shows here."""
    (tmp_path / "test_ok.py").write_text("def test_a():\n    pass\n")
    (tmp_path / "test_bad.py").write_text("def test_b():\n    assert 0\n")

    def last(*names):
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *names],
            cwd=tmp_path, capture_output=True, text=True, check=False,
        )  # fmt: skip
        return done.stdout

    assert guide.passed_only(last("test_ok.py"))
    assert not guide.passed_only(last("test_ok.py", "test_bad.py"))
    assert not guide.passed_only(last("no_such_file.py"))


GOOD = "..\n2 passed in 0.01s\n"
BAD = "ERROR collecting\n4 errors in 0.04s\n"


def command_of(output: str, code: int = 0):
    script = f"import sys; sys.stdout.write({output!r}); sys.exit({code})"
    return lambda root: [sys.executable, "-c", script]


def study(sub):
    named(sub, dataclasses.replace(PLAN, setup=("pytest.log",)))
    candidates(sub)
    return sub / STUDY / "setup"


def wait_for(web, reply):
    job = reply.headers["location"].rsplit("/", 1)[1]
    store = web.server.app.store
    for _ in range(400):
        if not store.get(job).running:
            return store.get(job)
        time.sleep(0.05)
    raise AssertionError("the job did not end")


@pytest.mark.parametrize(
    ("output", "code"),
    [(BAD, 1), ("1 failed, 25 passed in 0.1s\n", 1), ("26 passed in 0.1s\nboom\n", 0),
     ("1 failed, 25 passed in 0.1s\n", 0), ("26 passed in 0.1s\n", 1)],
)  # fmt: skip
def test_a_log_that_does_not_pass_is_never_written_to_the_place_of_the_setup(
    sub, monkeypatch, output, code
):
    """The look: the log ended with "4 errors in 0.04s" and the page showed Prepare as
    done and offered Calibrate."""
    place = study(sub)
    monkeypatch.setattr(routes, "setup_test_command", command_of(output, code))
    with running(sub) as server:
        web = Client(server)
        web.login()
        job = wait_for(web, web.post("/study/setup", {"name": "pytest.log"}))
        assert job.exit_class == "failed"
        assert not (place / "pytest.log").exists()
        shown = web.get(f"/jobs/{job.id}").body
        assert output.strip().splitlines()[-1] in shown  # the tail of the log
        assert "does not pass" in text_of(shown)
        study_page = text_of(web.get("/study").body)
        assert "The test suite does not pass, so no run may start." in study_page
        assert ">Run the tests again</button>" in web.get("/study").body


def test_a_log_that_passes_is_moved_to_the_place_of_the_setup(sub, monkeypatch):
    place = study(sub)
    monkeypatch.setattr(routes, "setup_test_command", command_of(GOOD))
    with running(sub) as server:
        web = Client(server)
        web.login()
        job = wait_for(web, web.post("/study/setup", {"name": "pytest.log"}))
        assert job.exit_class == "ok"
        assert (place / "pytest.log").read_text() == GOOD
        assert 'class="badge' in web.get(f"/jobs/{job.id}").body


def test_a_log_on_disk_that_does_not_pass_counts_as_not_there(sub, monkeypatch):
    """A log of an older version or a hand-written one: the guide and the parts count it
    as missing, the page says why, and the press writes it again. A good log is kept."""
    place = study(sub)
    place.mkdir(parents=True)
    (place / "pytest.log").write_text(BAD)
    plan = studyplan.load_ui(sub).plan
    assert guide.missing_setup(sub, "regen/runs/study", plan) == ("pytest.log",)
    assert guide.stale_log(sub, "regen/runs/study", plan)
    monkeypatch.setattr(routes, "setup_test_command", command_of(GOOD))
    with running(sub) as server:
        web = Client(server)
        web.login()
        said = text_of(web.get("/study").body)
        assert "does not end with passed tests only" in said
        assert "Prepare" in said
        assert "does not end with passed tests only" in text_of(
            web.get("/study/setup").body
        )
        job = wait_for(web, web.post("/study/setup", {"name": "pytest.log"}))
        assert job.exit_class == "ok"
        assert (place / "pytest.log").read_text() == GOOD
        assert not guide.stale_log(sub, "regen/runs/study", plan)
        # a good log is never replaced
        assert web.post("/study/setup", {"name": "pytest.log"}).status == 409
        assert (place / "pytest.log").read_text() == GOOD


def test_a_failing_run_of_the_tests_leaves_a_bad_log_in_place_untouched(
    sub, monkeypatch
):
    place = study(sub)
    place.mkdir(parents=True)
    (place / "pytest.log").write_text(BAD)
    monkeypatch.setattr(routes, "setup_test_command", command_of("1 failed in 1s\n", 1))
    with running(sub) as server:
        web = Client(server)
        web.login()
        job = wait_for(web, web.post("/study/setup", {"name": "pytest.log"}))
        assert job.exit_class == "failed"
        assert (place / "pytest.log").read_text() == BAD


def test_the_tests_run_in_the_environment_of_the_project(tmp_path, monkeypatch):
    """The look: the project was not installed for the interpreter of the interface. The
    tutorial runs ``uv run pytest`` in the project root, and so does the page when uv and
    a project file are there."""
    uv = ["uv", "run", "pytest", "-q", "-p", "no:cacheprovider"]
    plain = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    monkeypatch.setattr(
        shutil, "which", lambda name: "/bin/uv" if name == "uv" else None
    )
    assert routes.setup_test_command(tmp_path) == plain  # no project file
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    assert routes.setup_test_command(tmp_path) == uv
    (tmp_path / "pyproject.toml").unlink()
    (tmp_path / "uv.lock").write_text("")
    assert routes.setup_test_command(tmp_path) == uv
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert routes.setup_test_command(tmp_path) == plain  # no uv on the path


def test_the_page_names_the_interpreter_of_the_tests(sub, monkeypatch):
    real = shutil.which
    study(sub)
    (sub / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    with running(sub) as server:
        web = Client(server)
        web.login()
        monkeypatch.setattr(
            shutil, "which", lambda name: "/bin/uv" if name == "uv" else real(name)
        )
        with_uv = text_of(web.get("/study/setup").body)
        assert "uv run pytest" in with_uv
        assert "in the environment of the project" in with_uv
        monkeypatch.setattr(
            shutil, "which", lambda name: None if name == "uv" else real(name)
        )
        without = text_of(web.get("/study/setup").body)
        assert "with the Python that runs this interface" in without
        assert "uv run" not in without


# -- the one highlighted control


def leads(body: str) -> list[str]:
    return re.findall(r'<div class="lead[^"]*".*?</div>', body, re.DOTALL)


def highlighted(body: str) -> int:
    """The elements that carry the highlight: a link of class go and a button in a lead."""
    inside = sum(block.count("<button") for block in leads(body))
    return inside + len(re.findall(r'<a class="go"', body))


def test_the_stylesheet_fills_only_the_highlighted_control(sub):
    with running(sub) as server:
        web = Client(server)
        web.login()
        css = web.get("/static/style.css").body
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    filled = [s.strip() for s, d in rules if "background:#1f3a5f" in d.replace(" ", "")]
    for selector in filled:
        for part in selector.split(","):
            part = part.strip()
            if "button" in part and part != "button":
                assert part in (".lead form button", "button.go"), part
    # the rule of every button is the quiet one: the last rule for it is outlined, not filled
    last = [d for s, d in rules if s.strip() == "button"][-1].replace(" ", "")
    assert "background:#fff" in last and "background:#1f3a5f" not in last
    assert 'style="' not in html.page(title="t", project="p", counters=[], body="")


def test_every_page_has_exactly_one_highlighted_control(sub, tmp_path, monkeypatch):
    study(sub)
    monkeypatch.setattr(routes, "setup_test_command", command_of(BAD, 1))
    with running(sub) as server:
        web = Client(server)
        web.login()
        job = wait_for(web, web.post("/study/setup", {"name": "pytest.log"}))
        pages = {
            "study": web.get("/study").body,
            "setup page": web.get("/study/setup").body,
            "job": web.get(f"/jobs/{job.id}").body,
        }
    for name, body in pages.items():
        assert highlighted(body) == 1, (name, highlighted(body))
        assert 'style="' not in body, name
    # the coach has buttons that are not highlighted
    assert '<aside id="coach"' in pages["study"]
    assert "<button" in pages["study"].split('<aside id="coach"')[1]


def test_the_pages_with_the_notice_of_the_agents_have_exactly_one_highlighted_control(
    git_repo, bare, config_home
):
    """The notice of the commands that wait is a note: it is no filled button and no stop,
    on the push result, the setup page and the page Study, before and after the approval.
    """
    templates_with_agents(git_repo)
    with fp.browsing(git_repo) as web:
        done = fp.job_of(web, fp.press(web))
        seen = three_pages(web, done)
        for name, body in seen.items():
            assert notice(1) in fp.text(fp.main_of(body)), name
        agents.approve(
            git_repo, ask=lambda q: "y", out=lambda s: None, is_terminal=lambda: True
        )
        for name, body in {
            "setup": web.get("/").body,
            "study": web.get("/study").body,
        }.items():
            seen[f"approved {name}"] = body
            assert agents.RESTART_SENTENCE not in fp.text(body), name
    for name, body in seen.items():
        assert highlighted(body) == 1, (name, highlighted(body))
        assert 'style="' not in body, name
        assert not re.search(r"<script(?![^>]*src=)", body), name
        assert 'class="lead stop"' not in body, name


def test_a_review_directory_page_has_exactly_one_highlighted_control(tmp_path):
    flow, _ = sealed(tmp_path)
    with running(flow.root) as server:
        web = Client(server)
        web.login()
        body = web.get(address_of(web, "gate")).body
    assert highlighted(body) == 1, highlighted(body)
    assert 'style="' not in body


# -- a push that git refuses


@pytest.fixture(autouse=True)
def isolated_git(monkeypatch, tmp_path):
    empty = tmp_path / "empty.gitconfig"
    empty.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def clone(git_repo, tmp_path):
    """The sample project with an identity and a bare remote that holds ``study/v1``."""
    bare = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    subprocess.run(["git", "checkout", "-q", "-B", "main"], cwd=git_repo, check=True)
    git(git_repo, "config", "user.name", "Rater")
    git(git_repo, "config", "user.email", "rater@example.org")
    git(git_repo, "remote", "add", "origin", str(bare))
    git(git_repo, "push", "-q", "-u", "origin", "main")
    git(git_repo, "push", "-q", "origin", "main:refs/heads/study/v1")
    return git_repo


NAME_CONFLICT_REMOTE = (
    "remote: error: cannot lock ref 'refs/heads/study': 'refs/heads/study/v1' exists; "
    "cannot create 'refs/heads/study'\n ! [remote rejected] study -> study "
    "(refname conflict)"
)
NAME_CONFLICT_LOCAL = (
    "error: update_ref failed for ref 'refs/remotes/origin/study': "
    "'refs/remotes/origin/study/v1' exists; cannot create 'refs/remotes/origin/study'"
)


@pytest.mark.parametrize("stderr", [NAME_CONFLICT_REMOTE, NAME_CONFLICT_LOCAL])
def test_the_refusal_for_a_name_conflict_is_recognised_in_both_forms(stderr):
    said = commit.explain_refusal(stderr, "origin", "study")
    assert said == (
        'The remote origin already has a branch whose name begins with "study/" '
        '(study/v1), so git cannot create "study" there. Rename your branch '
        "(git branch -m <new>), or remove or rename the other branch on the remote. "
        "The commit is kept."
    )
    assert commit.explain_refusal(stderr, "origin", "other") == ""


@pytest.mark.parametrize(
    "stderr",
    [
        "remote: Permission to me/x.git denied to someone.\nfatal: unable to access",
        "ERROR: You are not allowed to push code to this project.",
        "remote: error: GH006: Protected branch update failed for refs/heads/main.",
        "fatal: The requested URL returned error: 403",
        "git@host: Permission denied (publickey).",
    ],
)
def test_the_refusal_for_a_missing_right_is_recognised(stderr):
    assert commit.explain_refusal(stderr, "origin", "main") == (
        "This account may not push to origin. The tutorial publishes to a repository "
        "of your own (a remote named publish)."
    )
    assert commit.explain_refusal("fatal: something else", "origin", "main") == ""
    assert commit.explain_refusal("error 14030 of 4031", "origin", "main") == ""


def test_the_first_push_with_a_name_conflict_adds_one_sentence_and_keeps_the_commit(
    clone,
):
    git(clone, "checkout", "-q", "-b", "study")
    git(clone, "commit", "-q", "--allow-empty", "-m", "work")
    head = git(clone, "rev-parse", "HEAD")
    plan = commit.plan_first_push(clone)
    with pytest.raises(ConfigurationError) as refused:
        commit.run_first_push(clone, plan.head, plan.url)
    shown = str(refused.value)
    assert "refname conflict" in shown  # the raw message of git stays
    assert shown.count('begins with "study/"') == 1
    assert (
        git(clone, "rev-parse", "HEAD") == head
        and git(clone, "log", "-1", "--format=%s") == "work"
    )


def test_a_push_to_the_upstream_adds_the_sentence_for_a_refusal(clone, tmp_path):
    git(clone, "commit", "-q", "--allow-empty", "-m", "work")
    plan = commit.plan_push(clone)
    hook = tmp_path / "upstream.git" / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'remote: HTTP 403 forbidden' >&2\nexit 1\n")
    hook.chmod(0o755)
    with pytest.raises(ConfigurationError) as refused:
        commit.run_push(clone, plan.head)
    assert "HTTP 403 forbidden" in str(refused.value)
    assert "This account may not push to origin." in str(refused.value)
    assert git(clone, "log", "-1", "--format=%s") == "work"


def test_the_page_of_a_refused_first_push_shows_the_sentence_and_one_control(clone):
    git(clone, "checkout", "-q", "-b", "study")
    with running(clone) as server:
        web = Client(server)
        web.login()
        page = web.get(
            web.post("/project", {"protocol": "why-add"}).headers["location"]
        ).body
        action = re.search(r'action="(/commit/[^"]+)"', page).group(1)
        digest = re.search(r'name="digest" value="([0-9a-f]{64})"', page).group(1)
        made = web.post(action, {"digest": digest})
        page = web.get(made.headers["location"]).body
        fields = dict(
            re.findall(
                r'<input type="hidden" name="(first|head|url)" value="([^"]*)"', page
            )
        )
        sent = web.post(f"/push/{made.headers['location'].rsplit('/', 1)[1]}", fields)
        job = wait_for(web, sent)
        assert job.exit_class == "failed"
        shown = web.get(f"/jobs/{job.id}").body
    assert 'begins with "study/"' in unescape(text_of(shown))
    assert shown.count('action="/push/') == 1
    assert git(clone, "log", "-1", "--format=%s").startswith("chore(regen)")


# -- the help of the coach


def test_the_help_for_a_failed_intake_names_the_submit_as_the_default():
    rule = next(r for r in coach.TROUBLE_KB if r.rule_id == "INTAKE_GLOB_OR_ORDER")
    said = rule.cause + " " + rule.fix
    assert "Submit the answers" in said
    assert rule.cause.index("submitted") < rule.cause.index("Downloads")
    assert rule.cause.index("fallback") < rule.cause.index("Downloads")
    assert "without the interface" in said.lower()
    assert "Either multiple old" not in said


# -- the walk of 2026-12-13: the setup page, the freeze and the first part of the study


def a_model_file(tmp_path, monkeypatch) -> str:
    """One model file below a home directory that the page lists; its SHA-256."""
    place = tmp_path / "home" / ".lmstudio" / "models" / "maker" / "repo"
    place.mkdir(parents=True)
    (place / "model-q4.gguf").write_bytes(b"model bytes")
    monkeypatch.setattr(
        routes, "model_files", lambda: lmstudio.model_files(tmp_path / "home")
    )
    return hashlib.sha256(b"model bytes").hexdigest()


def test_a_press_of_the_freeze_block_that_ends_ok_leads_back_to_the_setup_page(
    git_repo, tmp_path, monkeypatch
):
    """The look: the result of "Create the branch study" and of the hash press held two
    plain links and nothing else. A press that ends ok now leads back to the setup page,
    which says what the press did; a press that fails stays on its page; the job stays in
    History."""
    fp.add_templates(git_repo)
    first = git(git_repo, "rev-parse", "HEAD")
    git(git_repo, "checkout", "-q", "--detach")
    digest = a_model_file(tmp_path, monkeypatch)
    with fp.browsing(git_repo) as web:
        refused = web.post("/freeze/branch", {"head": "0" * 40})
        stays = web.get(refused.headers["location"])
        assert stays.status == 200 and "failed" in fp.text(stays.body)
        assert "Last press" not in fp.text(web.get("/").body)

        made = web.post("/freeze/branch", {"head": first})
        led = web.get(made.headers["location"])
        assert (led.status, led.headers["location"]) == (303, "/")
        setup = web.get("/").body
        assert "Last press: now on the branch study." in fp.text(setup)
        chosen = re.search(r'name="file" value="([^"]+)"', setup).group(1)

        hashed = web.post("/freeze/hash", {"file": chosen})
        led = web.get(hashed.headers["location"])
        assert (led.status, led.headers["location"]) == (303, "/")
        said = fp.text(web.get("/").body)
        assert (
            "Last press: regen/runs/study/setup/model-sha256.txt written, "
            f"hash {digest[:8]}…" in said
        )
        assert "now on the branch study" not in said  # the last press only

        # the job is in History and can be opened there
        listed = web.get("/jobs").body
        address = hashed.headers["location"]
        assert f'href="{address}?stay=1"' in listed
        record = web.get(f"{address}?stay=1")
        assert record.status == 200 and "written" in fp.text(record.body)

        # the press of the freeze itself is no press of this kind
        fp.job_of(web, fp.press(web))
        assert "Last press" not in fp.text(web.get("/").body)


def test_the_model_row_reads_the_hash_file_that_the_freeze_block_reads(
    git_repo, tmp_path, monkeypatch
):
    """The look: the row said "not computed yet" and pointed to the setup step of the study
    after the hash file was written, because the study was not named yet."""
    fp.add_templates(git_repo)
    a_model_file(tmp_path, monkeypatch)
    with fp.browsing(git_repo) as web:
        before = rows(web.get("/").body)["model file and hash"]
        assert "not computed yet" in before[1]
        assert "The block of the freeze below computes it" in before[3]
        assert "setup step of the study" not in before[3]
        fp.hash_the_model(git_repo)
        after = rows(web.get("/").body)["model file and hash"]
    assert fp.SHA in after[1] and "not computed yet" not in after[1]
    assert after[3].startswith("ok")


def test_files_of_the_setup_that_the_interface_wrote_are_no_wrong_alarm(git_repo):
    """The look: the row "project" said "differs: a study is made from a committed tree"
    with the hash file as the only change."""
    fp.add_templates(git_repo)
    fp.hash_the_model(git_repo)  # an untracked file of the setup
    with fp.browsing(git_repo) as web:
        row = rows(web.get("/").body)["project"]
        assert "1 file of the setup is not committed yet" in row[1]
        assert "it goes into the commit of the reproduction" in row[1]
        assert row[3].startswith("ok") and "Commit what the steps wrote" not in row[3]
        (git_repo / "notes.txt").write_text("a file of the person\n")
        other = rows(web.get("/").body)["project"]
        assert "2 files are not committed" in other[1]
        assert (
            other[3].startswith("differs") and "Commit what the steps wrote" in other[3]
        )


def test_the_log_of_the_tests_in_a_project_below_a_repository_is_no_alarm_either(sub):
    named(sub)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "the study")
    place = sub / STUDY / "setup"
    place.mkdir(parents=True)
    (place / "pytest.log").write_text(GOOD)
    with running(sub) as server:
        web = Client(server)
        web.login()
        row = rows(web.get("/").body)["project"]
        assert row[3].startswith("ok") and "1 file of the setup" in row[1]
        (place / "notes.txt").write_text("not a file of the setup\n")
        assert rows(web.get("/").body)["project"][3].startswith("differs")


def test_before_the_freeze_the_page_names_one_record_and_has_no_second_chooser(
    git_repo,
):
    """The look: the table and the selector named the old record of the template while the
    freeze block wrote my-study."""
    old = studyplan.UiConfig().protocol
    fp.add_templates(git_repo)
    fp.hash_the_model(git_repo)
    with fp.browsing(git_repo) as web:
        page = web.get("/").body
        shown = fp.text(fp.main_of(page))
        assert "The protocol and the study directory" not in shown
        assert 'name="protocol"' not in page and 'name="study"' not in page
        assert old not in page
        found = rows(page)
        assert found["protocol record"][1] == fp.RECORD
        assert found["protocol record"][3].startswith("by the freeze")
        assert found["study directory"][1] == "regen/runs/study/"
        assert found["study directory"][3].startswith("by the freeze")
        assert found["plan"][3].startswith("by the freeze")
        assert highlighted(page) == 1
        fp.job_of(web, fp.press(web))
        after = web.get("/").body
        # frozen: the two values are part of the freeze, so no form is offered again
        assert "The protocol and the study directory" not in fp.text(fp.main_of(after))
        assert 'name="protocol"' not in after
        assert rows(after)["protocol record"][1] == fp.RECORD
        assert rows(after)["protocol record"][3].startswith("ok")
        assert rows(after)["study directory"][1] == "regen/runs/study"
        assert rows(after)["study directory"][3].startswith("ok")


def test_before_the_freeze_the_row_of_the_record_names_the_record_that_the_freeze_writes(
    git_repo,
):
    """The look: the project names an older record in regen/ui.toml that exists, the
    templates name another. The row of the record named the old one, ok, two rows above the
    row of the tag that named the record of the freeze."""
    old = "regen-protocol-qwen4-0-11"
    shutil.copy(
        git_repo / "regen/decisions/why-add.toml",
        git_repo / f"regen/decisions/{old}.toml",
    )
    unit = (
        git_repo / "regen/units/core.calc.toml"
    )  # a record that no unit cites is a warning
    unit.write_text(
        unit.read_text().replace('["why-add"]', f'["why-add", "{old}"]'),
        encoding="utf-8",
    )
    studyplan.write_ui(git_repo, studyplan.UiConfig(protocol=old))
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-q", "-m", "an older record")
    fp.add_templates(git_repo)
    fp.hash_the_model(git_repo)
    with fp.browsing(git_repo) as web:
        page = web.get("/").body
        found = rows(page)
        assert found["protocol record"][1] == fp.RECORD
        assert found["protocol record"][2] == "templates/study/protocol.toml"
        assert found["protocol record"][3].startswith("by the freeze")
        assert "The freeze below writes it with babregen add decision." in (
            found["protocol record"][3]
        )
        assert old not in fp.text(page)
        assert f"regen/decisions/{fp.RECORD}.toml" in found["freeze tag"][3]
        fp.job_of(web, fp.press(web))
        after = rows(web.get("/").body)["protocol record"]
        assert after[1] == fp.RECORD and after[3].startswith("ok")


def test_the_result_of_the_freeze_names_the_next_part_and_leads_back(
    git_repo,
):
    fp.add_templates(git_repo)
    fp.hash_the_model(git_repo)
    with fp.browsing(git_repo) as web:
        done = fp.job_of(web, fp.press(web))
    main = fp.main_of(done)
    # the parts and the press are on the page Study: the result says what is next
    assert '<ol class="steps parts">' not in main and '<ol class="steps">' not in main
    assert "The study now: Next: Prepare." in fp.text(main)
    assert "Back to the study. Next: Prepare" in fp.text(main)
    assert highlighted(done) == 1 and '<a class="go" href="/study">' in main


def test_the_result_of_a_setup_file_names_the_next_part_and_leads_back(
    sub, monkeypatch
):
    study(sub)
    monkeypatch.setattr(routes, "setup_test_command", command_of(GOOD))
    with running(sub) as server:
        web = Client(server)
        web.login()
        job = wait_for(web, web.post("/study/setup", {"name": "pytest.log"}))
        body = web.get(f"/jobs/{job.id}").body
    main = body.split("</main>")[0]
    assert '<ol class="steps parts">' not in main and '<ol class="steps">' not in main
    assert "The study now: Next: Calibrate." in text_of(main)
    assert "Back to the study. Next: Calibrate" in text_of(main)
    assert highlighted(body) == 1 and '<a class="go" href="/study">' in main


def test_a_finished_part_is_named_and_a_part_that_stopped_names_its_step(
    sub, monkeypatch
):
    study(sub)
    monkeypatch.setattr(routes, "setup_test_command", command_of(GOOD))
    with running(sub) as server:
        web = Client(server)
        web.login()
        first = web.get("/study").body
        action = re.search(r'action="(/study/part)"', first)
        fields = dict(
            re.findall(
                r'<input type="hidden" name="(part|seen)" value="([^"]*)"', first
            )
        )
        assert action
        web.post("/study/part", fields)
        for _ in range(400):
            if server.app.chain is None:
                break
            time.sleep(0.05)
        said = text_of(web.get("/study").body)
    assert "Last part: Prepare, finished." in said
    assert "Last step:" not in said


def test_the_details_hold_no_second_line_of_steps_and_keep_the_single_steps(sub):
    named(sub)
    candidates(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        body = web.get("/study").body
    assert '<ol class="steps parts">' in body
    assert '<ol class="steps">' not in body
    details = body.split("<details><summary>Details</summary>")[1]
    assert "<h2>Run only this step</h2>" in details
    assert "<h2>The stages of the study</h2>" in details
    assert highlighted(body) == 1


def test_the_controls_that_come_as_files_are_told_apart_from_those_of_the_package(sub):
    module = sub / "src" / "samplepkg" / "core" / "calc.py"
    module.write_text('"""Sums."""\n\n\ndef add(a, b):\n    return a + b\n')
    controls = (
        studyplan.Control("calc-positive", UNIT, "accepted", "module"),
        studyplan.Control("calc-negative", UNIT, "rejected", "docstring"),
        studyplan.Control("calc-by-hand", UNIT, "rejected"),
    )
    plan = dataclasses.replace(PLAN, controls=controls)
    named(sub, plan)
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "docs: say what the module is")
    with running(sub) as server:
        web = Client(server)
        web.login()
        said = text_of(web.get("/study").body)
        assert (
            "2 of the 3 controls are made from the package; the other 1 comes with the "
            "project as files." in said
        )
    named(sub, dataclasses.replace(PLAN, controls=controls[:2]))
    with running(sub) as server:
        web = Client(server)
        web.login()
        assert "All 2 controls are made from the package." in text_of(
            web.get("/study").body
        )


def test_the_record_of_the_test_run_names_its_command(sub, monkeypatch):
    """The look: the job record of the step that writes pytest.log had ``argv = []``."""
    study(sub)
    command = [sys.executable, "-c", "print('2 passed in 0.01s')"]
    monkeypatch.setattr(routes, "setup_test_command", lambda root: command)
    with running(sub) as server:
        web = Client(server)
        web.login()
        job = wait_for(web, web.post("/study/setup", {"name": "pytest.log"}))
        assert list(job.argv) == command
        assert list(server.app.store.get(job.id).argv) == command  # job.toml holds it
        shown = web.get(f"/jobs/{job.id}").body
    assert "<h2>Command</h2>" in shown and shlex.join(command) in unescape(shown)
    assert "<h2>Log</h2>" not in shown  # the server ran it: no log of a process


def test_the_sentence_of_prepare_names_the_test_command(sub, monkeypatch):
    real = shutil.which
    study(sub)
    (sub / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    with running(sub) as server:
        web = Client(server)
        web.login()
        monkeypatch.setattr(
            shutil, "which", lambda name: "/bin/uv" if name == "uv" else real(name)
        )
        assert "runs the test suite with uv run pytest …" in text_of(
            web.get("/study").body
        )


def test_the_block_of_the_hash_says_once_that_the_hash_is_not_computed(
    git_repo, tmp_path, monkeypatch
):
    fp.add_templates(git_repo)
    a_model_file(tmp_path, monkeypatch)
    with fp.browsing(git_repo) as web:
        page = web.get("/").body
    shown = fp.text(fp.main_of(page))
    assert shown.count("not computed yet") == 2  # the row of the table and the block
    block = shown.split("Next: Hash the model file")[1]
    assert block.count("not computed yet") == 1
    assert (
        "The freeze waits for the hash of its file, which is not computed yet." in block
    )
    assert "The freeze waits for the hash of its file: The hash" not in block


def test_every_page_of_the_walk_has_exactly_one_highlighted_control(
    git_repo, tmp_path, monkeypatch
):
    fp.add_templates(git_repo)
    a_model_file(tmp_path, monkeypatch)
    first = git(git_repo, "rev-parse", "HEAD")
    git(git_repo, "checkout", "-q", "--detach")
    seen = {}
    with fp.browsing(git_repo) as web:
        seen["detached"] = web.get("/").body
        made = web.post("/freeze/branch", {"head": first})
        seen["branch job"] = web.get(f"{made.headers['location']}?stay=1").body
        seen["refused branch"] = web.get(
            web.post("/freeze/branch", {"head": "0" * 40}).headers["location"]
        ).body
        seen["hash"] = web.get("/").body
        chosen = re.search(r'name="file" value="([^"]+)"', seen["hash"]).group(1)
        hashed = web.post("/freeze/hash", {"file": chosen})
        seen["hash job"] = web.get(f"{hashed.headers['location']}?stay=1").body
        seen["ready"] = web.get("/").body
        seen["study before"] = web.get("/study").body
        seen["freeze job"] = fp.job_of(web, fp.press(web))
        seen["study after"] = web.get("/study").body
        seen["setup after"] = web.get("/").body
        seen["history"] = web.get("/jobs").body
    for name, body in seen.items():
        if name == "history":
            assert highlighted(body) == 0, name
            continue
        assert highlighted(body) == 1, (name, highlighted(body))
        assert 'style="' not in body, name
        assert not re.search(r"<script(?![^>]*src=)", body), name


@pytest.mark.slow
def test_every_page_of_the_coding_has_exactly_one_highlighted_control(
    coding_part, tmp_path
):
    """The page Study, the directory of the coding and the pages of the jobs, at every state
    of the part Coding: before it starts, at the own answers, at the press that goes on, at
    the final answers, and after the last submission when the report is next. Each has one
    filled button or link, no style attribute and no inline script."""
    from study_walk import Walk, coding_download, interface, press_part, submit
    from ui_review_walk import wait_job

    root = coding_part
    with_upstream(root, tmp_path)
    seen: dict[str, str] = {}

    def look(web, name: str, *routes_: str) -> None:
        for route in routes_:
            seen[f"{name}: {route}"] = web.get(route).body

    def jobs_of(web, name: str, asked: int) -> None:
        for job in web.server.app.store.all()[
            : len(web.server.app.store.all()) - asked
        ]:
            look(web, f"{name}, {job.kind}", f"/jobs/{job.id}?stay=1")

    def answer(web, stage: str) -> None:
        address = address_of(web, "coding")
        served_at = f"{address}coding-{stage}.html"
        served = web.get(served_at)
        answers = coding_download(root, stage, served.body, tmp_path / "downloads")
        done = wait_job(web, submit(web, served_at, served.body, answers))
        assert done.exit_class == "ok", done.summary
        look(web, f"submitted {stage}", f"/jobs/{done.id}?stay=1")

    with interface(root) as web:
        asked = len(web.server.app.store.all())
        look(web, "before", "/study", "/")
        walk = Walk(root)
        press_part(web, walk, "Coding")
        address = address_of(web, "coding")
        look(web, "own answers", "/study", address)
        jobs_of(web, "own answers", asked)
        answer(web, "own")
        asked = len(web.server.app.store.all())
        look(web, "own committed", "/study", address)
        press_part(web, walk, "Coding")
        look(web, "final answers", "/study", address)
        jobs_of(web, "final answers", asked)
        answer(web, "final")
        look(web, "done", "/study", address)
    for name, body in seen.items():
        assert highlighted(body) == 1, (name, highlighted(body))
        assert 'style="' not in body, name
        assert not re.search(r"<script(?![^>]*src=)", body), name
