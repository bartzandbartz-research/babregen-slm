# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The command line: a problem is one line and exit code 2, and nothing is written
without a yes."""

from __future__ import annotations

import io

import pytest
from ui_client import running

from babregen_slm.cli import build_parser, main


def test_the_commands_are_the_interface_the_coach_and_the_drafts():
    choices = build_parser()._subparsers._group_actions[0].choices
    assert list(choices) == [
        "start",
        "ask",
        "diagnose",
        "draft-deviation",
        "draft-intent",
        "draft-decision",
        "suggest-evals",
    ]


@pytest.mark.parametrize("command", ["web", "preflight"])
def test_web_and_preflight_are_gone_without_an_alias(command, capsys):
    with pytest.raises(SystemExit) as stopped:
        main([command])
    assert stopped.value.code == 2
    assert "invalid choice" in capsys.readouterr().err


def test_the_coach_answers_in_a_terminal_without_a_model(git_repo, capsys):
    assert main(["--root", str(git_repo), "ask", "what next?", "--mock-model"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(("[mock / ", "[fallback / "))


@pytest.mark.parametrize(
    "argv",
    [
        ["ask", "what next?"],
        ["diagnose", "no-such-file.log"],
        ["start", "--check"],
        ["draft-intent", "../x", "--goal", "g"],
    ],
)
def test_a_problem_is_one_line_with_exit_code_2_and_no_traceback(
    tmp_path, capsys, argv
):
    # a directory that is no git repository and holds no records
    assert main(["--root", str(tmp_path), *argv]) == 2
    err = capsys.readouterr().err
    assert err.startswith("babregen-slm: ") and "Traceback" not in err
    assert len(err.strip().splitlines()) == 1


def test_a_babregen_that_is_too_old_stops_every_command(git_repo, capsys, monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "babregen.studyfacts", None)
    assert main(["--root", str(git_repo), "start", "--check"]) == 2
    assert "This package needs babregen >=0.15.0" in capsys.readouterr().err


def test_diagnose_opens_nothing_below_sealed_or_proposals(git_repo, capsys):
    for folder in ("sealed", "proposals"):
        path = git_repo / "regen/runs/gate" / folder / "first.toml"
        path.parent.mkdir(parents=True)
        path.write_text("SECRETMARK\n")
        assert (
            main(["--root", str(git_repo), "diagnose", str(path), "--mock-model"]) == 2
        )
        out, err = capsys.readouterr()
        assert "which no command of this package opens" in err
        assert "SECRETMARK" not in out + err


def test_diagnose_reads_a_file_or_standard_input(git_repo, capsys, monkeypatch):
    log = git_repo / "failed.log"
    log.write_text("error COMPACT06 no intent item references this decision\n")
    assert main(["--root", str(git_repo), "diagnose", str(log), "--mock-model"]) == 0
    assert capsys.readouterr().out.startswith("[")
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    assert main(["--root", str(git_repo), "diagnose", "--mock-model"]) == 2
    assert "there is no output to explain" in capsys.readouterr().err


def test_a_deviation_is_printed_and_nothing_is_written(git_repo, capsys):
    before = sorted(p for p in git_repo.rglob("*") if ".git" not in p.parts)
    argv = [
        "draft-deviation",
        "--clause",
        "8",
        "--text",
        "A power cut.",
        "--mock-model",
    ]
    assert main(["--root", str(git_repo), *argv]) == 0
    out = capsys.readouterr().out
    assert 'text = "A power cut."' in out and "Nothing was written" in out
    assert sorted(p for p in git_repo.rglob("*") if ".git" not in p.parts) == before


def test_a_record_is_written_only_after_a_yes(git_repo, capsys, monkeypatch):
    argv = [
        "--root", str(git_repo), "draft-decision", "a-new-one",
        "--title", "A title", "--driver", "What forced it.",
        "--decision", "What was decided.", "--approved-by", "tester", "--mock-model",
    ]  # fmt: skip
    target = git_repo / "regen/decisions/a-new-one.toml"
    assert main(argv) == 0 and not target.exists()  # a draft alone writes nothing
    assert main([*argv, "--dry-run"]) == 0 and not target.exists()
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))  # no terminal: no yes
    assert main([*argv, "--write"]) == 2 and not target.exists()
    assert "only after a yes on a terminal" in capsys.readouterr().err
    assert main([*argv, "--write", "--yes"]) == 0 and target.is_file()
    first = target.read_bytes()
    assert main([*argv, "--write", "--yes"]) == 2  # it exists: babregen refuses
    assert target.read_bytes() == first


def test_the_coach_of_the_terminal_steps_back_while_the_interface_runs(
    git_repo, capsys
):
    with running(git_repo):
        assert main(["--root", str(git_repo), "ask", "x", "--mock-model"]) == 2
        assert "the interface of this project runs" in capsys.readouterr().err
    assert main(["--root", str(git_repo), "ask", "x", "--mock-model"]) == 0


def test_a_draft_that_a_model_worded_is_not_written_on_yes_alone(
    git_repo, capsys, monkeypatch
):
    from babregen_slm import cli

    made = cli.SlmAuthor.suggest_decision_draft

    def by_model(self, *args, **kwargs):
        draft, _, _ = made(self, *args, **kwargs)
        return draft, "lmstudio", "m"

    monkeypatch.setattr(cli.SlmAuthor, "suggest_decision_draft", by_model)
    monkeypatch.setattr("sys.stdin", io.StringIO("y\n"))  # no terminal
    argv = [
        "--root", str(git_repo), "draft-decision", "worded",
        "--title", "A title", "--driver", "What forced it.",
        "--decision", "What was decided.", "--approved-by", "tester", "--mock-model",
        "--write", "--yes",
    ]  # fmt: skip
    assert main(argv) == 2
    assert "the model worded" in capsys.readouterr().err
    assert not (git_repo / "regen/decisions/worded.toml").exists()


def test_the_interface_does_not_start_with_another_babregen_than_the_pin(
    git_repo, capsys
):
    (git_repo / "uv.lock").write_text(
        'version = 1\n\n[[package]]\nname = "babregen"\nversion = "0.0.1"\n'
    )
    assert main(["--root", str(git_repo), "start", "--check"]) == 2
    err = capsys.readouterr().err
    assert "pins babregen 0.0.1" in err and "uv run babregen-slm start" in err
