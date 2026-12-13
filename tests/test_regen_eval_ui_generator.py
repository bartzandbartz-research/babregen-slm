# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Evaluations of the interface against its two configuration files: the generator of a
run is the table ``[plan.generator]`` of ``regen/ui.toml`` and no setting of a machine,
and a damaged file does not take the pages down.

``machine.toml`` holds the port and the endpoint of the model server and nothing else.
There is no settings page: the plan names the model, its hash, the context length, the
template and the reasoning mode, and the interface compares what it can compare.
"""

from __future__ import annotations

import dataclasses
import re
import shlex
from html import unescape

import pytest
from babregen import studyplan
from conftest import git
from machine_file import write_machine
from ui_client import Client, running
from ui_longhelp import fixture_report
from ui_study_help import STUDY, UNIT, run_toml

from babregen_slm.ui import config, routes
from babregen_slm.ui.project import Project

pytestmark = pytest.mark.regen

GENERATOR = studyplan.Generator("plan-model", "ab" * 32, 8192, "qwen4", "off")
PLAN = studyplan.StudyPlan(
    controls=(
        studyplan.Control("calc-positive", UNIT, "accepted"),
        studyplan.Control("calc-negative", UNIT, "rejected"),
    ),
    units=(UNIT,), seeds=(1, 2), mutate_timeout=10, attempts=2, tries=3,
    generator=GENERATOR,
)  # fmt: skip


@pytest.fixture
def live(git_repo):
    with running(git_repo) as srv:
        yield srv


@pytest.fixture
def client(live):
    browser = Client(live)
    browser.login()
    return browser


def main_text(body: str) -> str:
    inner = body.split("<main>")[1] if "<main>" in body else body
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", inner)).strip()


def study_of(sub, plan: studyplan.StudyPlan | None, protocol: str = "why-add") -> None:
    """Name the study and its plan in regen/ui.toml, committed as a study freezes it."""
    studyplan.write_ui(
        sub, studyplan.UiConfig(protocol=protocol, study="study", plan=plan)
    )
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "plan")


def after_the_mutation_analysis(sub) -> None:
    """The study as the owner left it: controls and mutation report done, canary next."""
    base = {"commit": git(sub, "rev-parse", "HEAD")}
    place = sub / STUDY / "controls" / "candidates"
    place.mkdir(parents=True)
    for name, accepted in (("calc-positive", True), ("calc-negative", False)):
        (place / f"{name}.py").write_text("def add(a, b):\n    return a + b\n")
        run_toml(sub / STUDY / "controls" / name, accepted=accepted, base=base)
    fixture_report(sub, f"{STUDY}/mutation/{UNIT.split('.', 1)[1]}.toml", survivors=2)


def shown_command(web, step: str, fields: dict[str, str]) -> list[str]:
    """Preview a long step, as the form does, and return the command line that the page
    shows before the button."""
    reply = web.post(f"/step/{step}", {**fields, "phase": "preview"})
    assert reply.status == 303, main_text(reply.body)
    page = web.get(reply.headers["location"]).body
    return shlex.split(unescape(page.split('<pre class="log">')[1].split("</pre>")[0]))


# -- the generator of a run is the plan


def test_the_argv_of_a_study_run_carries_the_generator_of_the_plan_with_an_empty_machine_toml(
    sub,
):
    """The study of 2026-12-11 stopped after the mutation analysis: model, hash, context
    length, template and reasoning stood in the plan, and the interface asked for them on
    a settings page. Now the argv of the canary and of a run is built from the plan
    alone, with a machine.toml that names nothing."""
    study_of(sub, PLAN)
    after_the_mutation_analysis(sub)
    write_machine(Project.open(sub).state_dir, config.MachineConfig())
    with running(sub) as server:
        web = Client(server)
        web.login()
        canary = shown_command(web, "local", {"unit": UNIT, "canary": "on"})
        # a run needs a completed canary and takes its attempts from the plan
        run_toml(sub / STUDY / "canary", protocol="canary")
        run = shown_command(web, "local", {"unit": UNIT, "seed": "1"})
    for argv in (canary, run):
        for option, value in (
            ("--model", "plan-model"),
            ("--model-sha256", "ab" * 32),
            ("--context-length", "8192"),
            ("--template", "qwen4"),
            ("--reasoning", "off"),
            ("--protocol", "why-add"),
            ("--endpoint", config.DEFAULT_ENDPOINT),
        ):
            assert argv[argv.index(option) + 1] == value, (option, argv)
    assert "--canary" in canary and "--attempts" not in canary
    assert run[run.index("--attempts") + 1] == "2"  # the attempts of the plan


SAMPLING = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "score_timeout": 120}


@pytest.mark.parametrize(
    "named, expected",
    [(SAMPLING, ["0.7", "0.8", "20", "120"]), ({}, [None, None, None, None])],
    ids=["named", "open"],
)
def test_every_value_that_the_generator_of_the_plan_names_is_passed_to_local(
    sub, named, expected
):
    """Clause (6) of a protocol record fixes the sampling and the time limit of a scoring
    call. A plan that names them passes them to every run, and a plan that leaves them
    open passes none, so the defaults of ``babregen local`` hold. The list is built by
    babregen (`Generator.options`), so a value that babregen adds is passed as well."""
    generator = dataclasses.replace(GENERATOR, **named)
    study_of(sub, dataclasses.replace(PLAN, generator=generator))
    after_the_mutation_analysis(sub)
    with running(sub) as server:
        web = Client(server)
        web.login()
        argv = shown_command(web, "local", {"unit": UNIT, "canary": "on"})
    options = ("--temperature", "--top-p", "--top-k", "--score-timeout")
    found = [argv[argv.index(o) + 1] if o in argv else None for o in options]
    assert found == expected, argv
    every = generator.options()
    at = argv.index(every[0])
    assert argv[at : at + len(every)] == every


# -- no page asks for the values of the plan


def test_there_is_no_settings_page_and_no_page_links_to_one(sub):
    for method in ("GET", "POST"):
        for path in ("/settings", "/settings/hash", "/settings/"):
            assert routes.resolve(method, path) is None, (method, path)
    study_of(sub, PLAN)
    with running(sub) as server:
        web = Client(server)
        web.login()
        for address in (
            "/", "/study", "/jobs", "/step/local", "/step/check",
            "/study/setup", "/coach",
        ):  # fmt: skip
            reply = web.get(address)
            assert "/settings" not in reply.body, address
            assert "Settings" not in main_text(reply.body), address
        assert web.get("/settings").status == 404
        assert web.post("/settings", {"model": "m"}).status == 404


def test_a_setup_hash_that_differs_from_the_plan_stops_the_next_action_and_the_run(sub):
    """The hash that the setup computed was compared by eye with the protocol record.
    The interface compares it with the plan and names both values and both sources."""
    study_of(sub, PLAN)
    after_the_mutation_analysis(sub)
    other = "cd" * 32
    setup = sub / STUDY / "setup"
    setup.mkdir(parents=True)
    (setup / "model-sha256.txt").write_text(f"{other}  model.gguf\n")
    with running(sub) as server:
        web = Client(server)
        web.login()
        said = main_text(web.get("/study").body)
        refused = web.post(
            "/step/local", {"unit": UNIT, "canary": "on", "phase": "preview"}
        )
        form = main_text(web.get("/step/local").body)
    for text in (said, form, main_text(refused.body)):
        assert other in text and "ab" * 32 in text, text
        assert f"{STUDY}/setup/model-sha256.txt" in text
        assert "[plan.generator] of regen/ui.toml" in text
    assert "the hash of the setup differs from the plan" in said
    assert refused.status == 400 and "cannot start yet" in form


def test_without_the_table_generator_the_next_action_names_the_table_and_the_command(
    sub,
):
    """A project whose regen/ui.toml has no [plan.generator] cannot start a run from the
    interface, and no old machine setting stands in."""
    bare = dataclasses.replace(PLAN, generator=None)
    study_of(sub, bare)
    after_the_mutation_analysis(sub)
    write_machine(Project.open(sub).state_dir, config.MachineConfig())
    with running(sub) as server:
        web = Client(server)
        web.login()
        study = web.get("/study").body
        form = web.get("/step/local").body
        refused = web.post(
            "/step/local", {"unit": UNIT, "canary": "on", "phase": "preview"}
        )
    lead = main_text(study.split('<div class="lead', 1)[1].split("</div>", 1)[0])
    assert "write the table [plan.generator] of regen/ui.toml" in lead
    assert "regen/ui.toml has no table [plan.generator]" in lead
    assert "babregen plan FILE" in lead and "/settings" not in study
    assert "cannot start yet" in form and "babregen plan FILE" in form
    assert "<button" not in form.split("</main>")[0]
    assert refused.status == 400 and "no table [plan.generator]" in refused.body


# -- machine.toml holds the port and the endpoint


def test_a_machine_toml_with_the_old_generator_keys_stops_the_start_with_a_message(
    git_repo, capsys
):
    """The old file is refused when the server starts, with the file and the lines to
    delete. It is no crash: the command ends with code 2 and says what to do."""
    from babregen_slm.cli import main as slm_main

    state = Project.open(git_repo).state_dir
    state.mkdir(parents=True)
    (state / "machine.toml").write_text(
        "format = 1\n[local]\nmodel = 'm'\ntemplate = 'qwen4'\n"
        "endpoint = 'http://127.0.0.1:1234'\n"
    )
    assert slm_main(["--root", str(git_repo), "start", "--check"]) == 2
    err = capsys.readouterr().err
    assert "machine.toml" in err and "model, template" in err
    assert "[plan.generator]" in err and "Delete these lines" in err


# -- a damaged file while the server runs

DAMAGE = {
    "an unknown key": "format = 1\nzzz = 1\n",
    "half a line": "format = 1\nlines = [\n",
    "an empty file": "",
}


@pytest.mark.parametrize("what", list(DAMAGE))
def test_a_damaged_ui_toml_leaves_the_pages_that_do_not_read_it(client, git_repo, what):
    """One wrong character in ``regen/ui.toml`` must not turn every page into "500": the
    list of the jobs and the page of a job that runs (with its cancel button) do not
    read the file."""
    (git_repo / "regen" / "ui.toml").write_text(DAMAGE[what])
    reply = client.get("/jobs")
    assert reply.status == 200, main_text(reply.body)


def test_the_page_of_a_damaged_file_says_what_to_do(client, git_repo):
    """The text of the 500: the path and the reason, and the sentence that says to
    correct the file in an editor and to reload."""
    (git_repo / "regen" / "ui.toml").write_text(DAMAGE["an unknown key"])
    reply = client.get("/")
    text = main_text(reply.body)
    assert "ui.toml" in text and "unknown key 'zzz'" in reply.body.replace(
        "&#x27;", "'"
    )
    assert "reload" in text.lower(), text


def test_a_damaged_machine_toml_stops_only_the_step_that_reads_it(client, git_repo):
    """Only ``local`` reads the endpoint of the machine, and every step page loads it:
    with a damaged file ``check`` is "500" too. The page names the file."""
    state = Project.open(git_repo).state_dir
    config.machine_path(state).write_text(DAMAGE["an unknown key"])
    reply = client.get("/step/local")
    assert reply.status == 400 and "machine.toml" in reply.body
    assert "settings page" not in reply.body
    reply = client.get("/step/check")
    assert reply.status == 200, main_text(reply.body)


# -- a file that was written by hand


def test_a_save_without_a_change_leaves_a_hand_written_ui_toml_as_it_is(
    client, git_repo
):
    """``regen/ui.toml`` is tracked, and the setup of a study writes its keys in an editor.
    The button of the form of the study on the start page, pressed with the values as
    they are, would write the file anew in the form of the interface: a comment or
    another layout is gone, the tree is dirty, and ``local`` refuses a changed tracked
    file. Right is no write if nothing changes."""
    path = git_repo / "regen" / "ui.toml"
    path.write_text(
        "# the study of 2026-12\n"
        'format = 1\nstudy = "study"\n\n'
        'protocol = "why-add"  # frozen\n'
    )
    git(git_repo, "add", "regen/ui.toml")
    git(git_repo, "commit", "-q", "-m", "ui")
    assert studyplan.load_ui(git_repo).study == "study"
    assert (
        client.post("/project", {"protocol": "why-add", "study": "study"}).status == 303
    )
    assert git(git_repo, "status", "--short") == "", path.read_text()


# -- the study directory


def test_a_study_cannot_take_a_reserved_directory_by_its_case(tmp_path):
    """``gate``, ``mutate``, ``coding``, ``context`` and ``schemas`` cannot be the study
    directory. On a file system that ignores case (the default of macOS) ``Gate`` is the
    same directory, and it is accepted."""
    probe = tmp_path / "Probe"
    probe.mkdir()
    if not (tmp_path / "probe").exists():
        pytest.skip("this file system tells Gate from gate")
    with pytest.raises(ValueError):
        studyplan.UiConfig(study="Gate")
