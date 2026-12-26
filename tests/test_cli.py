# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The command line: three commands, and a problem is one line and exit code 2."""

from __future__ import annotations

import io
import subprocess
import sys

import pytest
from ui_client import running

from babregen_slm.cli import build_parser, main


def test_the_commands_are_the_interface_and_the_coach():
    choices = build_parser()._subparsers._group_actions[0].choices
    assert list(choices) == [
        "start",
        "ask",
        "diagnose",
        "suggest",
        "live",
        "export-otel",
    ]


@pytest.mark.parametrize(
    "command",
    [
        "web",
        "preflight",
        "draft-deviation",
        "draft-intent",
        "draft-decision",
        "suggest-evals",
    ],
)
def test_the_removed_commands_are_gone_without_an_alias(command, capsys):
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
    monkeypatch.setitem(sys.modules, "babregen.commands.improve", None)
    assert main(["--root", str(git_repo), "start", "--check"]) == 2
    assert "This package needs babregen >=3.1.0,<4" in capsys.readouterr().err


def test_babregen_4_is_answered_with_one_line_although_its_modules_are_gone():
    # a process of its own: the check runs while the command line is imported
    code = (
        "import importlib.metadata as m, sys\n"
        "m.version = lambda name: '4.0.0'\n"
        "sys.modules['babregen.review'] = None\n"
        "import babregen_slm.cli\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=False
    )
    assert done.returncode == 2
    assert done.stderr.startswith("babregen-slm: babregen 4.0.0 is installed.")
    assert len(done.stderr.strip().splitlines()) == 1


def test_diagnose_opens_nothing_below_sealed(git_repo, capsys):
    for kind in ("gate", "coding"):
        path = git_repo / "regen/runs/study" / kind / "sealed" / "proposals.toml"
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


def test_the_coach_of_the_terminal_steps_back_while_the_interface_runs(
    git_repo, capsys
):
    with running(git_repo):
        assert main(["--root", str(git_repo), "ask", "x", "--mock-model"]) == 2
        assert "the interface of this project runs" in capsys.readouterr().err
    assert main(["--root", str(git_repo), "ask", "x", "--mock-model"]) == 0


def test_the_interface_does_not_start_with_another_babregen_than_the_pin(
    git_repo, capsys
):
    (git_repo / "uv.lock").write_text(
        'version = 1\n\n[[package]]\nname = "babregen"\nversion = "0.0.1"\n'
    )
    assert main(["--root", str(git_repo), "start", "--check"]) == 2
    err = capsys.readouterr().err
    assert "pins babregen 0.0.1" in err and "uv run babregen-slm start" in err


def test_the_coach_of_the_terminal_gives_excerpts_and_lists_their_sources(
    git_repo, capsys
):
    argv = ["--root", str(git_repo), "ask", "what does gate prepare do", "--mock-model"]
    assert main(argv) == 0
    out = capsys.readouterr().out
    assert out.startswith("[mock / ") and "[Excerpt 1] " in out
    assert "From:\n- babregen gate prepare --help" in out


def test_suggest_prints_and_writes_only_suggestion_records(git_repo, capsys):
    from babregen import load_spec
    from babregen.context import build_context

    unit = "samplepkg.core.calc"
    record = (git_repo / "regen/units/core.calc.toml").read_bytes()
    bundle = build_context(load_spec(git_repo), unit)
    assert main(["--root", str(git_repo), "suggest", "core.calc", "--mock-model"]) == 0
    out = capsys.readouterr().out
    assert (
        "1 suggestions for samplepkg.core.calc" in out and "nothing is written" in out
    )
    assert not (git_repo / "regen/suggestions").exists()
    call = ["--root", str(git_repo), "suggest", "core.calc", "--mock-model", "--write"]
    assert main(call) == 0
    assert "wrote regen/suggestions/" in capsys.readouterr().out
    spec = load_spec(git_repo)
    (made,) = spec.suggestions.values()
    assert made.status == "suggested" and made.origin.startswith("model mock-model")
    # no intent item is written, and the bundle of the unit is the same
    assert (git_repo / "regen/units/core.calc.toml").read_bytes() == record
    assert build_context(spec, unit) == bundle
    assert main(["--root", str(git_repo), "suggest", "core.calc", "--count", "9"]) == 2
