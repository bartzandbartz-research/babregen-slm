# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The part Improve: the suggestions after a finished study.

Each test is an evaluation of ``ui.improve`` (intents UIIMP-1 to UIIMP-4) on the sample
project with the files of a study written by hand. The whole way, from the press that
prepares to the freeze of the next study, is walked in ``test_ui_whole_study``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from babregen import studyplan
from babregen.review import gate
from conftest import git

from babregen_slm.ui import agents, improve, status

pytestmark = pytest.mark.regen

A = "regen/runs/study"
I = f"{A}-improve"
AGENTS = (
    'format = 1\n\n[[agent]]\nrole = "improve-propose"\n'
    'argv = ["git", "{pass}", "{dir}", "{model}"]\ntimeout_s = 60\n'
)


def commit(root: Path, message: str) -> str:
    git(root, "add", ".")
    git(root, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD")


def write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def verdicts(root: Path, *words: str) -> None:
    rows = "".join(
        f'[[verdict]]\nunit = "u"\nid = "M{n}"\nverdict = "{word}"\n'
        for n, word in enumerate(words)
    )
    write(root, f"{A}/gate/verdicts.toml", rows)


@pytest.fixture
def root(git_repo, tmp_path, monkeypatch) -> Path:
    """The sample project with a study that found two gaps, and an approved proposer."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config-home"))
    verdicts(git_repo, "gap", "output", "gap")
    write(git_repo, f"{A}/REPORT.md", "# The study\n")
    write(git_repo, "regen/agents.toml", AGENTS)
    commit(git_repo, "study")
    agents.approve(
        git_repo, ask=lambda q: "y", out=lambda line: None, is_terminal=lambda: True
    )
    return git_repo


PLAN = studyplan.StudyPlan(
    controls=(),
    units=("samplepkg.core.calc",),
    seeds=(1,),
    generator=studyplan.Generator("fake-model", "ab" * 32, 32768, "qwen4", "off"),
)
UI = studyplan.UiConfig(protocol="my-study", study="study", plan=PLAN)


def look(root: Path, *reviewed, unpushed: int = 0) -> improve.ImproveState:
    return improve.improve_state(root, UI, tuple(reviewed), lambda: unpushed)


def directory(stage: str, step: str) -> status.ReviewDir:
    """The directory of the suggestions at the stage `stage`."""
    raw = gate.ReviewStatus(stage=stage, next_step=step, blocked=None, version="")
    return status.ReviewDir(
        kind="improve", path=I, units=("u",), stage=stage,
        next=status.REVIEWS["improve"].next(step), raw=raw,
    )  # fmt: skip


def answered(root: Path) -> None:
    """The committed decisions: two suggestions accepted and one refused."""
    rows = ""
    for item, patch in (("I1", "2-b.patch"), ("I2", "1-a.patch"), ("I3", "")):
        rows += (
            f'[[suggestion]]\nitem = "{item}"\nkind = "evaluation"\nunit = "u"\n'
            f'intent = "C-1"\nfunction = "test_{item}"\nkills = ["M0"]\nreason = "r"\n'
            f'patch = "{"patches/" + patch if patch else ""}"\n'
        )
    write(root, f"{I}/decisions.toml", rows)
    commit(root, "improve(u): rating")


def test_the_press_is_offered_for_gaps_and_for_evaluations_that_fail_first(root):
    assert improve.findings(root, A) == (2, 0)
    found = look(root)
    assert (found.step, found.begun, found.open, found.note) == (
        "prepare",
        False,
        False,
        "",
    )
    assert found.action is not None and "found 2 gaps" in found.action.text
    verdicts(root, "output")
    line = "| R1 | high | [`test_a`](x.py#L8) fails in 2 of 4 first candidates | a |\n"
    write(root, f"{A}/REPORT.md", line + line + line.replace("test_a", "test_b"))
    assert improve.findings(root, A) == (0, 2)
    found = look(root)
    assert found.action is not None
    assert "found 2 evaluations that first candidates fail" in found.action.text


def test_a_study_that_found_nothing_says_so_and_offers_no_press(root):
    verdicts(root, "output", "equivalent")
    found = look(root)
    assert found.note.startswith("There is nothing to suggest for")
    assert found.action is None and not found.step and not found.open


@pytest.mark.parametrize("script", [False, True])
def test_a_project_without_a_proposer_gets_a_sentence_that_says_what_is_missing(
    root, script
):
    (root / "regen" / "agents.toml").write_text("format = 1\n", encoding="utf-8")
    if script:
        write(root, improve.PROPOSER, "")
    found = look(root)
    assert "no entry with the role improve-propose" in found.note
    assert (improve.PROPOSER in found.note) is not script
    assert found.action is None and not found.open


def test_a_proposer_that_is_not_approved_is_a_stop_that_offers_no_press(root):
    path = root / "regen" / "agents.toml"
    path.write_text(AGENTS.replace("60", "61"), encoding="utf-8")
    found = look(root)
    assert found.action is not None and found.action.lead == "Stop"
    assert "approve" in found.action.text and not found.step and not found.begun


def test_sealed_suggestions_wait_for_the_person_and_keep_the_part_open(root):
    found = look(root, directory("sealed", "intake"))
    assert found.begun and found.open and not found.step
    assert found.action is not None and found.action.href.startswith("/review/improve-")


def test_the_accepted_suggestions_are_applied_once_each_in_the_order_of_the_patches(
    root,
):
    answered(root)
    done = directory("complete", "none")
    found = look(root, done)
    assert [row.item for row in found.accepted] == ["I2", "I1"]
    assert found.step == "apply" and found.waiting == found.accepted
    write(root, "a.txt", "a\n")
    text = "test: add test_I2 for u C-1\n\nSuggestion I2 of {}, written by m.\n"
    commit(root, text.format("regen/runs/other-improve"))  # another study
    assert look(root, done).commits == ()
    write(root, "b.txt", "b\n")
    commit(root, text.format(I))
    found = look(root, done)
    assert [item for item, _, _ in found.commits] == ["I2"]
    assert [row.item for row in found.waiting] == ["I1"] and found.step == "apply"
    write(root, "c.txt", "c\n")
    commit(root, text.format(I).replace("I2", "I1"))
    assert look(root, done, unpushed=1).step == "push"
    found = look(root, done)
    assert found.begun and not found.open and found.action is None


def test_a_file_that_is_not_committed_stops_the_apply_and_is_named(root):
    answered(root)
    write(root, "notes.txt", "mine\n")
    assert improve.open_files(root) == ["notes.txt"]
    found = look(root, directory("complete", "none"))
    assert found.action is not None and found.action.lead == "Stop"
    assert "notes.txt" in found.action.text and not found.step and found.open


def test_the_next_study_names_the_suggestions_only_if_one_was_applied(root):
    refused = improve.ImproveState(begun=True)
    assert improve.follows(UI, refused) == studyplan.Follows("study", "")
    applied = improve.ImproveState(begun=True, commits=(("I1", "abc", "test: a"),))
    assert improve.follows(UI, applied) == studyplan.Follows("study", "study-improve")
