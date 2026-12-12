# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Four findings of a look at the interface in a real browser.

A log of the test suite that ended with errors counted as a done setup, the buttons of the
coach looked like the one highlighted control, a push to a remote that holds a branch with
a name below the name of the branch showed git's raw message only, and the help of the
coach named the Downloads folder as the default way of an answers file.
"""

from __future__ import annotations

import dataclasses
import re
import shutil
import subprocess
import sys
import time
from html import unescape

import pytest
from babregen import studyplan
from babregen._tools import ConfigurationError
from conftest import git
from test_ui_review_submit import sealed
from test_ui_study_page import PLAN, candidates, named
from ui_client import Client, running
from ui_review_walk import address_of
from ui_study_help import STUDY, text_of

from babregen_slm import coach
from babregen_slm.ui import commit, guide, html, routes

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
