# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The gate is prepared by one press: the step "Prepare the gate" of the page Study.

The step runs ``babregen gate prepare DIR REPORT... -- ARGV...`` as a job, with the proposer of
the role ``gate-propose`` of ``regen/agents.toml``. The proposer here is a fake script that
writes the proposal file of its pass and prints a verdict word and a reason, as a real one may. The
rater may press the button because the command prints counts only, and so every test looks at
what no page may show: the verdict word, the reason and the content of the log that babregen
keeps below ``sealed/``. Everything is a FIXTURE.
"""

from __future__ import annotations

import re
import shlex
import sys
import textwrap
from html import unescape
from pathlib import Path

import pytest
from babregen import studyplan
from babregen.review.vocab import VERDICTS, names
from conftest import git
from study_walk import action_block, form_values, press_the_block
from test_ui_study_stage_links import machine_part
from ui_client import running
from ui_review_helpers import Browser, wait_job
from ui_study_help import STUDY, text_of

from babregen_slm.ui import agents, commit, routes, steps

pytestmark = pytest.mark.regen

MODEL = "fake-model"
REASON = "REASONMARK the mutant changes nothing that a caller sees"
WORDS = names(VERDICTS)
REPORT = f"{STUDY}/mutation/core.calc.toml"
GATE = f"{STUDY}/gate"

PROPOSER = textwrap.dedent("""
    import sys
    import tomllib
    from pathlib import Path

    from babregen.review import dump

    name, directory, flag, model = sys.argv[1:]
    assert flag == "--model" and model == "fake-model", sys.argv
    print("equivalent")
    print("REASONMARK the mutant changes nothing that a caller sees")
    print("ERRMARK", file=sys.stderr)
    where = Path(directory)
    if name == "honest":
        rows = tomllib.loads((where / "gate.toml").read_text())["survivor"]
        rows = [{"unit": s["unit"], "id": s["id"], "verdict": "gap"} for s in rows]
    else:
        rows = tomllib.loads((where / "sealed" / "draw.toml").read_text())["drawn"]
    rows = [{**row, "reason": f"{name} reason {row['id']}."} for row in rows]
    target = {"honest": "proposals", "planted": "planted"}[name]
    (where / "sealed" / f"{target}.toml").write_text(
        dump("gate-proposals", {"proposed_by": "fake", "proposal": rows}), encoding="utf-8"
    )
    """)

SCRIPT = "regen/propose_gate.py"


def argv_words() -> list[str]:
    return [sys.executable, SCRIPT, "{pass}", "{dir}", "--model", "{model}"]


def write_entry(root: Path) -> None:
    """``regen/agents.toml`` with the proposer of the gate."""
    words = ", ".join(f'"{w}"' for w in argv_words())
    (root / "regen" / "agents.toml").write_text(
        f'format = 1\n\n[[agent]]\nrole = "gate-propose"\nargv = [{words}]\ntimeout_s = 120\n',
        encoding="utf-8",
    )


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    """The configuration directory of the user (the approvals), outside every repository."""
    place = tmp_path / "config-home"
    place.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(place))
    return place


def approve(root: Path) -> None:
    agents.approve(
        root, ask=lambda q: "y", out=lambda t: None, is_terminal=lambda: True
    )


@pytest.fixture
def study(sub, home):
    """A study whose machine part is committed, with two survivors, a plan that names the
    model, the fake proposer and its entry in ``regen/agents.toml``. Nothing is approved.
    """
    machine_part(sub)
    (sub / SCRIPT).write_text(PROPOSER, encoding="utf-8")
    write_entry(sub)
    ui = studyplan.load_ui(sub)
    plan = studyplan.StudyPlan(
        generator=studyplan.Generator(MODEL, "0" * 64, 4096, "chatml", "off")
    )
    studyplan.write_ui(
        sub, studyplan.UiConfig(protocol=ui.protocol, study=ui.study, plan=plan)
    )
    git(sub, "add", "-A")
    git(sub, "commit", "-q", "-m", "the plan and the proposer")
    return sub


@pytest.fixture
def web(study):
    with running(study) as server:
        server.app.store.runner.grace = 0.5
        who = Browser(server)
        who.login()
        yield who


def lead(page: str) -> str:
    """The block of the next action of the page Study: the single step in its details."""
    return action_block(page)


def expected_command(root: Path) -> str:
    return shlex.join(
        [
            sys.executable, "-m", "babregen", "--root", str(root),
            "gate", "prepare", GATE, REPORT, "--rater", commit.repository(root).person,
            "--", sys.executable, SCRIPT, "{pass}", "{dir}", "--model", MODEL,
        ]
    )  # fmt: skip


def every_page(web: Browser, job_id: str) -> dict[str, str]:
    """The answer of every address of the interface that reads a file or shows a job."""
    gate = re.search(r'href="(/review/gate-[0-9a-f]{10}/)"', web.get("/").body)
    routes_ = ["/", "/study", "/jobs", f"/jobs/{job_id}", "/study/setup"]
    if gate:
        routes_ += [gate[1], f"/step/gate-check?dir={GATE}"]
    return {route: web.get(route).body for route in routes_}


# --- a: one highlighted control, and the command that it runs -------------------------


def test_the_page_study_offers_prepare_the_gate_as_its_one_control(study, web, home):
    approve(study)
    page = web.get("/study").body
    block = lead(page)
    assert "<h2>Next: prepare the gate</h2>" in block
    assert block.count("<form") == 1 and 'class="go"' not in block
    assert "Prepare the gate</button>" in block
    shown = re.search(r'<pre class="log">(.*?)</pre>', block, re.DOTALL)[1]
    shown = re.sub(
        r'<a href="vscode://[^>]*>(.*?)</a>', r"\1", shown
    )  # a file of the command is a link
    assert unescape(shown) == expected_command(study)
    # {pass} and {dir} are left for babregen, {model} is the model of the plan
    assert "{pass}" in shown and "{dir}" in shown and "{model}" not in shown
    assert "operate_gate" not in page and "Type this in a terminal" not in page
    assert "You type it in a terminal" not in page


def test_the_model_of_the_plan_fills_every_role_that_names_it(study, home):
    write_entry(study)
    approve(study)
    gate_argv = agents.command_of(study, agents.GATE_ROLE, {"model": MODEL})[1]
    assert gate_argv[-1] == MODEL and "{pass}" in gate_argv and "{dir}" in gate_argv
    (study / "regen" / "agents.toml").write_text(
        'format = 1\n\n[[agent]]\nrole = "coding-propose"\n'
        f'argv = ["{sys.executable}", "{{pass}}", "--model", "{{model}}"]\ntimeout_s = 5\n',
        encoding="utf-8",
    )
    (agent,) = agents.load_agents(study)
    assert agents.expand(agent, {"model": "m"})[1:] == ["{pass}", "--model", "m"]
    with pytest.raises(Exception, match=r"names \{model\}, and there is no value"):
        agents.expand(agent, {})


def test_a_model_that_the_plan_does_not_name_stops_the_preparation(study, web, home):
    approve(study)
    ui = studyplan.load_ui(study)
    studyplan.write_ui(study, studyplan.UiConfig(protocol=ui.protocol, study=ui.study))
    git(study, "add", "-A")
    git(study, "commit", "-q", "-m", "no plan")
    block = lead(web.get("/study").body)
    assert "<h2>Stop: prepare the gate</h2>" in block
    assert "the plan names no model" in text_of(block)


# --- b: the press seals the gate and no page shows what the proposer printed ---------------


def test_the_press_seals_the_gate_and_no_page_shows_a_verdict_a_reason_or_the_log(
    study, web, home
):
    approve(study)
    before = every_page(web, "none")
    page = web.get("/study").body
    done = wait_job(web, press_the_block(web, page))
    assert done.exit_class == "ok", done.summary
    assert (study / GATE / "seal.toml").is_file()
    assert (study / GATE / "gate.html").is_file()  # the one press builds the page too
    after = every_page(web, done.id)
    log = (study / GATE / "sealed" / "propose.log").read_text(encoding="utf-8")
    assert "REASONMARK" in log and "equivalent" in log
    job = after[f"/jobs/{done.id}"]
    # the job page shows the counts that babregen printed, and the next action
    assert "sealed: 1 question for 2 survivors; log in" in job and "page: " in job
    # the last line of babregen names a command of the terminal, and it is left out
    assert "babregen gate intake" not in job and "next: open the page" not in job
    # the rating is the next action, and the result leads to the page of the gate
    assert "The study now: Next: rate the survivors." in text_of(job)
    address = re.search(r'href="(/review/gate-[0-9a-f]{10}/gate\.html)"', job)[1]
    assert web.get(address).status == 200
    assert "commit seal.toml" not in job
    seen = [body for _, body in web.seen] + list(after.values())
    for body in seen:
        assert "REASONMARK" not in body and "ERRMARK" not in body
        assert log not in body and "ERRMARK" not in body
    for route, body in after.items():
        for word in WORDS:
            # a word that a page held before the press is no leak of the proposer
            if re.search(rf"\b{word}\b", body) and route in before:
                assert re.search(rf"\b{word}\b", before[route]), (route, word)
            elif route.startswith("/jobs/"):
                assert not re.search(rf"\b{word}\b", body), (route, word)
    # no file below sealed/ is listed on the job page, with or without a link
    assert "sealed/" not in text_of(job).replace("sealed/propose", "")
    assert "propose.log" in job  # babregen names the path of the log, never its content
    assert "Files written" not in job
    # and nothing that the interface wrote for the job holds the proposer's text
    state = Path(web.server.app.project.state_dir)
    for path in state.rglob("*"):
        if path.is_file():
            assert "REASONMARK" not in path.read_bytes().decode("utf-8", "replace")


def test_the_log_of_the_proposer_is_not_served_by_any_route(study, web, home):
    approve(study)
    done = wait_job(web, press_the_block(web, web.get("/study").body))
    assert done.exit_class == "ok", done.summary
    for name in ("propose.log", "draw.toml", "proposals.toml", "planted.toml"):
        for path in (
            f"/{GATE}/sealed/{name}",
            f"/static/{name}",
            f"/review/{name}",
            f"/review/gate-0000000000/sealed/{name}",
            f"/jobs/{done.id}/{name}",
        ):
            reply = web.get(path)
            assert reply.status in (400, 404, 405), (path, reply.status)
            assert "REASONMARK" not in reply.body


@pytest.mark.parametrize("kind", ["gate", "coding"])
def test_the_collector_lists_no_file_and_reads_none_of_the_directory(study, kind):
    from babregen_slm.ui import results

    page = f"/review/{kind}-0000000000/{kind}.html"
    rate = {"gate": "Rate the survivors", "coding": "Code the rejected runs"}[kind]
    collect = results.collect_prepare(kind, rate, f"{STUDY}/{kind}", page)
    ok, failed = collect(0), collect(1)
    assert ok.files == () and failed.files == () and not ok.tables and not ok.texts
    assert ok.summary == f"the {kind} is sealed and its page is built"
    assert ok.next[0]["href"] == page and ok.next[0]["text"] == rate
    assert "sealed/" in failed.message and "is not shown here" in failed.message


# --- c: no role, an unapproved role ---------------------------------------------------


def test_without_the_role_the_action_is_a_stop_that_names_the_file_and_the_role(
    study, web
):
    (study / "regen" / "agents.toml").unlink()
    block = lead(web.get("/study").body)
    assert "<h2>Stop: prepare the gate</h2>" in block and "<form" not in block
    said = text_of(block)
    assert "regen/agents.toml does not exist for the role gate-propose" in said
    (study / "regen" / "agents.toml").write_text("format = 1\n", encoding="utf-8")
    said = text_of(lead(web.get("/study").body))
    assert "regen/agents.toml has no entry for the role gate-propose" in said
    # the step itself refuses in the same words
    reply = web.post("/step/gate-prepare", {"phase": "preview"})
    assert reply.status == 400
    assert "regen/agents.toml has no entry for the role gate-propose" in text_of(
        reply.body
    )
    assert not (study / GATE).exists()


def test_an_unapproved_entry_is_a_stop_with_the_command_that_approves_it(
    study, web, home
):
    block = lead(web.get("/study").body)
    assert "<h2>Stop: prepare the gate</h2>" in block and "<form" not in block
    said = text_of(block)
    assert "The command for gate-propose in regen/agents.toml is not approved" in said
    assert agents.RESTART_SENTENCE in said and "babregen-slm start" in block
    assert "second terminal" not in said and "Leave the terminal" not in said
    reply = web.post("/step/gate-prepare", {"phase": "start", "argv_sha256": "0" * 64})
    assert reply.status == 400 and "is not approved" in text_of(reply.body)
    assert not (study / GATE).exists()
    # an entry that was approved and then changed is not approved any more
    approve(study)
    assert "<h2>Next: prepare the gate</h2>" in lead(web.get("/study").body)
    (study / SCRIPT).write_text(PROPOSER + "\n# changed\n", encoding="utf-8")
    assert "<h2>Stop: prepare the gate</h2>" in lead(web.get("/study").body)


# --- d: a second press changes nothing -----------------------------------------------


def test_a_second_press_on_a_sealed_gate_changes_nothing(study, web, home):
    approve(study)
    page = web.get("/study").body
    sent = digest(web)  # the button sends this hash of its command line
    first = wait_job(web, press_the_block(web, page))
    assert first.exit_class == "ok", first.summary
    sealed = (study / GATE / "seal.toml").read_bytes()
    files = sorted(p.relative_to(study).as_posix() for p in (study / GATE).rglob("*"))
    again = wait_job(
        web, web.post("/step/gate-prepare", {"phase": "start", "argv_sha256": sent})
    )
    assert again.exit_class == "ok", again.summary
    assert (study / GATE / "seal.toml").read_bytes() == sealed
    assert (
        sorted(p.relative_to(study).as_posix() for p in (study / GATE).rglob("*"))
        == files
    )
    assert "is sealed already" in web.get(f"/jobs/{again.id}").body
    block = lead(web.get("/study").body)
    assert "<h2>Next: rate the survivors</h2>" in block
    assert "<h2>Next: prepare the gate" not in web.get("/study").body


def digest(web: Browser) -> str:
    """The hash of the command line that the page Study shows, as its button sends it."""
    return form_values(lead(web.get("/study").body))["argv_sha256"]


# --- an interrupted or failed preparation ---------------------------------------------


def test_a_failed_preparation_is_offered_again_with_the_message_of_babregen(
    study, web, home
):
    (study / SCRIPT).write_text(
        PROPOSER.replace('print("equivalent")', "sys.exit(3)"), encoding="utf-8"
    )
    git(study, "add", "-A")
    git(study, "commit", "-q", "-m", "a proposer that fails")
    approve(study)
    done = wait_job(web, press_the_block(web, web.get("/study").body))
    assert done.exit_class == "failed"
    job = web.get(f"/jobs/{done.id}").body
    assert "the proposer did not deliver" in job
    assert "propose.log" in job and "REASONMARK" not in job
    assert (study / GATE / "gate.toml").is_file() and not (
        study / GATE / "seal.toml"
    ).exists()
    # the study offers the press again, and the job page leads back to it
    study_page = web.get("/study").body
    assert "<h2>Next: prepare the gate again</h2>" in lead(study_page)
    assert "what is made already is not made again" in text_of(lead(study_page))
    # the job page names the part, not a step of it
    assert "The study now: Next: Gate." in text_of(job)
    # a proposer that works takes the gate on at its proposals, without a second start
    (study / SCRIPT).write_text(PROPOSER, encoding="utf-8")
    git(study, "add", "-A")
    git(study, "commit", "-q", "-m", "a proposer that works")
    approve(study)
    done = wait_job(web, press_the_block(web, web.get("/study").body))
    assert done.exit_class == "ok", done.summary
    assert (study / GATE / "seal.toml").is_file()


# --- e: nothing of the operator is left ------------------------------------------------


def test_no_page_names_the_script_or_the_block_for_a_terminal_and_no_operator_route_exists(
    study, web, home
):
    approve(study)
    done = wait_job(web, press_the_block(web, web.get("/study").body))
    pages = every_page(web, done.id)
    pages["/step/gate-prepare"] = web.get("/step/gate-prepare").body
    for route, body in pages.items():
        assert "operate_gate" not in body, route
        assert "Type this in a terminal" not in body, route
        assert "An operator" not in body and "an operator" not in body, route
    for path in ("/study/operator", "/operator", "/operate_gate.sh"):
        for method in ("GET", "POST"):
            assert routes.resolve(method, path) is None, path
    assert "operator" not in steps.STEPS and web.get("/step/operator").status == 404
    assert not [r for r in routes.ROUTES if "operat" in r.pattern.pattern]
    assert routes.resolve("POST", "/review/gate-0123456789/operator") is None
    assert not any(hasattr(__import__("babregen_slm.ui.status", fromlist=["x"]), n) for n in (
        "operator_lines", "GATE_COMMANDS", "waits_for_operator", "OPERATOR_SCRIPT"
    ))  # fmt: skip


def test_a_page_that_went_missing_is_written_again_by_a_new_press(study, web, home):
    """The gate is sealed and its page file is gone: the page Study offers the preparation
    again, and the press writes the page that is missing and nothing else."""
    approve(study)
    done = wait_job(web, press_the_block(web, web.get("/study").body))
    assert done.exit_class == "ok", done.summary
    sealed = (study / GATE / "seal.toml").read_bytes()
    (study / GATE / "gate.html").unlink()
    page = web.get("/study").body
    assert "<h2>Next: prepare the gate again</h2>" in lead(page)
    again = wait_job(web, press_the_block(web, page))
    assert again.exit_class == "ok", again.summary
    assert (study / GATE / "gate.html").is_file()
    assert (study / GATE / "seal.toml").read_bytes() == sealed
    assert "<h2>Next: rate the survivors</h2>" in lead(web.get("/study").body)


def test_a_program_that_vanishes_after_the_check_is_a_refusal_not_the_word_none(
    study, home, monkeypatch
):
    approve(study)
    gone = []
    real = agents.require

    def require_then_vanish(root, role):
        found = real(root, role)  # the approval is checked while the program is there
        gone.append(1)
        return found

    monkeypatch.setattr(agents, "require", require_then_vanish)
    monkeypatch.setattr(
        agents, "program_as_found", lambda root, name: None if gone else Path(name)
    )
    with pytest.raises(agents.NotApproved) as raised:
        agents.command_of(study, agents.GATE_ROLE, {"model": MODEL})
    assert "None" not in str(raised.value)
    assert "cannot be found" in str(raised.value)
    assert "gate-propose" in str(raised.value)


def test_a_value_that_begins_with_a_dash_is_refused_and_named(study):
    placeholder = "{model}"
    (study / "regen" / "agents.toml").write_text(
        'format = 1\n\n[[agent]]\nrole = "coding-propose"\n'
        f'argv = ["{sys.executable}", "run", "{placeholder}"]\ntimeout_s = 5\n',
        encoding="utf-8",
    )
    (agent,) = agents.load_agents(study)
    values = {"model": "--evil"}
    with pytest.raises(Exception) as raised:
        agents.expand(agent, values)
    assert '"--evil"' in str(raised.value) and placeholder in str(raised.value)
    values[placeholder[1:-1]] = "fine"
    assert agents.expand(agent, values)[-1] == "fine"
