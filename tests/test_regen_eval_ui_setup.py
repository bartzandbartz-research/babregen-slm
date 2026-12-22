# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The setup page at ``/``: what the interface found, the one next action and the two values
that a person chooses. The page replaces the pages Start and Overview.

Each test is an evaluation of ``ui.routes`` (intent UIRTE-10 and UIRTE-11).
"""

from __future__ import annotations

import re
import socket
import subprocess
import sys
from pathlib import Path

import pytest
from babregen import studyplan
from babregen.spec import toml_string
from conftest import git
from fake_server import FakeServer
from machine_file import write_machine
from ui_client import Client, running

from babregen_slm import lmstudio
from babregen_slm.ui import (
    agents,
    coach_pages,
    config,
    html,
    parts,
    routes,
    state,
    steps,
)

pytestmark = pytest.mark.regen

MODEL = "fake-model"
SHA = "ab" * 32
UNIT = "samplepkg.core.calc"


def plan(model: str = MODEL, length: int = 8192, sha: str = SHA) -> studyplan.UiConfig:
    made = studyplan.Generator(model, sha, length, "qwen4", "off")
    return studyplan.UiConfig(
        protocol="why-add",
        study="study",
        plan=studyplan.StudyPlan(units=("core.calc",), seeds=(1, 2), generator=made),
    )


def endpoint_of(web: Client, url: str) -> None:
    state = web.server.app.project.state_dir
    write_machine(state, config.MachineConfig(None, config.LocalOptions(url)))


def dead_endpoint() -> str:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


@pytest.fixture
def browser(git_repo):
    studyplan.write_ui(git_repo, plan())
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-q", "-m", "ui")
    with running(git_repo) as server:
        web = Client(server)
        web.login()
        yield web


def main_of(page: str) -> str:
    return page.split("<main>", 1)[1].split("</main>", 1)[0]


def table_rows(page: str) -> dict[str, list[str]]:
    """The first table of the page: the name of a row -> its cells as text."""
    page = re.sub(
        r'<a href="vscode://[^>]*>(.*?)</a>', r"\1", page
    )  # a file link is text
    table = main_of(page).split("<table", 1)[1].split("</table>", 1)[0]
    rows = {}
    for row in re.findall(r"<tr>(.*?)</tr>", table, re.DOTALL)[1:]:
        cells = [
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).strip()
            for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.DOTALL)
        ]
        rows[cells[0]] = cells
    return rows


def test_the_page_shows_the_loaded_model_and_asks_for_no_generator(browser):
    with FakeServer({}, loaded=((MODEL, 8192),)) as model:
        endpoint_of(browser, model.url)
        reply = browser.get("/")
    assert reply.status == 200
    assert "<h1>Setup</h1>" in reply.body
    rows = table_rows(reply.body)
    server = next(cells for name, cells in rows.items() if "model server" in name)
    assert MODEL in server[1] and "8192" in server[1]
    assert "the model server" in server[2] and "ok" in server[3]
    names = re.findall(
        r'<(?:input|select|textarea)[^>]*name="([^"]+)"', main_of(reply.body)
    )
    # the press of the next part has its own hidden fields; the fields of the person are two
    assert sorted(set(names) - {"part", "seen"}) == [
        "protocol",
        "study",
        "token",
    ], names


def test_a_model_that_differs_from_the_plan_is_said_in_one_sentence(browser):
    with FakeServer({}, loaded=(("another-model", 4096),)) as model:
        endpoint_of(browser, model.url)
        rows = table_rows(browser.get("/").body)
    server = next(cells for name, cells in rows.items() if "model server" in name)
    assert "differs" in server[3] and f"the plan names {MODEL}" in server[3]


def test_a_model_server_that_is_down_is_no_error_of_the_page(browser):
    endpoint_of(browser, dead_endpoint())
    reply = browser.get("/")
    assert reply.status == 200
    server = next(c for n, c in table_rows(reply.body).items() if "model server" in n)
    assert "missing" in server[3] and "did not answer" in server[3]
    assert '<a href="/">Check again</a>' in reply.body
    assert "Traceback" not in reply.body


def test_a_projector_is_never_listed_as_a_model_file(browser, tmp_path, monkeypatch):
    models = tmp_path / "home" / ".lmstudio" / "models" / "maker" / "repo"
    models.mkdir(parents=True)
    (models / "mmproj-model-f16.gguf").write_bytes(b"x")
    (models / "model-q4.gguf").write_bytes(b"x")
    home = tmp_path / "home"
    assert [p.name for p in lmstudio.model_files(home)] == ["model-q4.gguf"]
    monkeypatch.setattr(routes, "model_files", lambda: lmstudio.model_files(home))
    page = browser.get("/").body
    assert "model-q4.gguf" in page and "mmproj" not in page


def highlighted(page: str) -> list[str]:
    """The controls that look like the one button of the page: a link of the class go and
    a button inside the block of the next action."""
    found = re.findall(r'<a class="go" href="([^"]+)"', main_of(page))
    for block in main_of(page).split('<div class="lead')[1:]:
        inside = block.split("</div>")[0]
        found += [
            f"button {b}" for b in re.findall(r"<button[^>]*>(.*?)</button>", inside)
        ]
    return found


def test_the_page_has_one_highlighted_control_and_it_is_the_next_action(browser):
    page = browser.get("/").body
    study = browser.get("/study").body
    controls = highlighted(page)
    assert len(controls) == 1, controls
    first = study.split("<h2>The stages of the study</h2>")[0]
    assert controls == highlighted("<main>" + first.split("<main>", 1)[1] + "</main>")
    # the page Study shows the same block first
    title = re.search(r'<div class="lead[^"]*"><h2>(.*?)</h2>', study).group(1)
    assert title in page


def test_without_a_study_the_one_highlighted_control_names_the_study(git_repo):
    studyplan.write_ui(git_repo, studyplan.UiConfig())
    with running(git_repo) as server:
        web = Client(server)
        web.login()
        page = web.get("/").body
    assert len(highlighted(page)) == 1
    assert 'name="study" value="study"' in page  # the default of the field
    assert "the only values a person chooses" in page
    # the note of the field says what each step does without a study, as the steps do it
    note = re.sub(r"\s+", " ", page)
    assert (
        "Empty: no study. The steps score, mutate and local and the start of a coding "
        "then choose a dated name below regen/runs/, and rescore, the gate and the "
        "report are not offered: they need a study. No study directory is named."
    ) in note
    assert "each step chooses a dated name" not in note
    context = steps.Context(git_repo, None)
    for name in ("rescore", "gate-prepare", "report"):
        assert steps.STEPS[name].blockers(context), name
    for name in ("score", "mutate", "coding-start"):
        assert not steps.STEPS[name].blockers, name


def test_the_modules_are_in_a_closed_details_at_the_bottom(browser):
    page = main_of(browser.get("/").body)
    assert "<details><summary>The modules of the project</summary>" in page
    assert (
        "<details open"
        not in page.split("The modules of the project")[0].split("<h2>")[-1]
    )
    inside = page.split("The modules of the project", 1)[1]
    assert UNIT in inside and "regen/units/core.calc.toml" in inside
    assert (
        "regen/units/core.calc.toml" not in page.split("The modules of the project")[0]
    )


def test_there_is_no_overview_and_no_link_to_it(browser, git_repo):
    assert routes.resolve("GET", "/overview") is None
    assert browser.get("/overview").status == 404
    assert "/overview" not in [address for address, _ in html.NAV]
    for address in ("/", "/study", "/jobs", "/study/commit", "/step/check"):
        body = browser.get(address).body
        assert "/overview" not in body, address
        assert "Overview" not in body and ">Start<" not in body, address
    nav = browser.get("/").body.split('<nav class="nav">')[1].split("</nav>")[0]
    assert re.findall(r">([^<]+)</a>", nav) == ["Setup", "Study", "History"]


@pytest.fixture
def clone(git_repo, tmp_path):
    bare = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    git(git_repo, "branch", "-M", "main")
    git(git_repo, "remote", "add", "origin", str(bare))
    git(git_repo, "push", "-q", "-u", "origin", "main")
    return git_repo


def test_the_result_page_of_a_push_links_to_the_study(clone):
    studyplan.write_ui(clone, studyplan.UiConfig(study="study"))
    with running(clone) as server:
        web = Client(server)
        web.login()
        made = web.post("/project", {"protocol": "why-add", "study": "study"})
        job = web.get(made.headers["location"]).body
        action = re.search(r'action="(/commit/[^"]+)"', job).group(1)
        digest = re.search(r'name="digest" value="([0-9a-f]{64})"', job).group(1)
        done = web.get(web.post(action, {"digest": digest}).headers["location"]).body
        head = re.search(r'name="head" value="([0-9a-f]{40})"', done).group(1)
        push = re.search(r'action="(/push/[^"]+)"', done).group(1)
        pushed = web.get(web.post(push, {"head": head}).headers["location"]).body
    assert "Push" in pushed
    assert 'href="/study"' in pushed and "Back to the study" in pushed
    assert "/overview" not in pushed and "/overview" not in done


def snapshot(*roots: Path) -> dict[str, bytes]:
    out = {}
    for root in roots:
        for path in sorted(root.rglob("*")):
            if path.is_file() and ".git/objects" not in path.as_posix():
                out[path.as_posix()] = path.read_bytes()
    return out


def test_a_get_of_the_page_writes_nothing(browser, git_repo):
    state = browser.server.app.project.state_dir
    browser.get("/")  # the session and the first state files
    before = snapshot(git_repo, state)
    for _ in range(2):
        assert browser.get("/").status == 200
    assert snapshot(git_repo, state) == before


def test_the_page_computes_no_hash_by_itself(browser, monkeypatch, tmp_path):
    home = tmp_path / "home"
    place = home / ".lmstudio" / "models" / "maker" / "repo"
    place.mkdir(parents=True)
    (place / "model-q4.gguf").write_bytes(b"x")
    monkeypatch.setattr(routes, "model_files", lambda: lmstudio.model_files(home))

    def never(path):
        raise AssertionError("the page hashed a file")

    monkeypatch.setattr(lmstudio, "file_sha256", never)
    monkeypatch.setattr(routes, "file_sha256", never)
    page = browser.get("/").body
    assert "not computed yet" in page and 'href="/study/setup"' in page


def test_a_setup_hash_that_differs_is_shown_as_differing(browser, git_repo):
    setup = git_repo / "regen" / "runs" / "study" / "setup"
    setup.mkdir(parents=True)
    (setup / "model-sha256.txt").write_text("cd" * 32 + "  model.gguf\n")
    rows = table_rows(browser.get("/").body)
    row = next(c for n, c in rows.items() if "model file" in n)
    assert "differs" in row[3] and "cd" * 32 in row[1]


def test_a_value_that_cannot_be_read_is_a_row_and_no_error_page(git_repo):
    (git_repo / "regen" / "ui.toml").write_text("format = 1\nsurprise = 1\n")
    with running(git_repo) as server:
        web = Client(server)
        web.login()
        reply = web.get("/")
    assert reply.status == 200
    row = next(c for n, c in table_rows(reply.body).items() if "protocol" in n)
    assert "missing" in row[3] and "ui.toml" in row[3]


def test_the_rows_are_in_the_order_of_the_study(browser):
    names = list(table_rows(browser.get("/").body))
    words = ("babregen", "project", "person", "package", "protocol", "study dir", "plan",
             "model server", "model file", "freeze")  # fmt: skip
    found = [next(i for i, n in enumerate(names) if w in n.lower()) for w in words]
    assert found == sorted(found), names
    freeze = table_rows(browser.get("/").body)[names[-1]]
    assert "no tag found" in freeze[1] and "missing" in freeze[3]


def test_the_table_shows_the_version_of_the_interface_below_that_of_babregen(browser):
    """The setup page named the version of babregen and not that of the interface, so a
    person could not say which interface a report was about (study of 2026-12-22)."""
    import babregen

    from babregen_slm import __version__

    rows = table_rows(browser.get("/").body)
    assert list(rows)[:2] == ["babregen", "babregen-slm"]
    assert rows["babregen"][1].startswith(babregen.__version__)
    assert rows["babregen-slm"][1:] == [__version__, "the installed package", "ok"]


def test_the_coach_is_told_the_action_that_the_setup_page_shows(browser):
    """The panel of the coach stands beside the page, and its situation is the next action
    of the study, the block that the page shows first."""
    page = browser.get("/").body
    project = browser.server.app.project
    told = coach_pages.situation_of(project, busy=False)
    action = state.study_state(project).action
    assert (told.lead, told.title) == (action.lead, action.title)
    assert f"{action.lead}: {parts.PARTS[state.study_state(project).part].name}" in page
    assert 'name="page" value="/"' in page.split("<aside", 1)[1]


def test_a_page_with_a_field_is_not_reloaded_for_the_coach(browser):
    """The coach answers in the panel and the page reloads until it has: a reload of the
    setup page would empty the study directory that a person is typing."""
    browser.server.app.mock_model = True  # the fixed answer: no model server is asked
    reply = browser.post("/coach/explain", {"page": "/"})
    assert reply.status == 303 and reply.headers["location"] == "/#coach"
    page = browser.get("/").body
    assert '<body data-refresh="0">' in page


# -- the row "agents": the approvals of the commands of regen/agents.toml


def write_agents(root: Path, *roles: str) -> None:
    argv = [sys.executable, "-c", "pass"]
    entries = "".join(
        f'\n[[agent]]\nrole = "{role}"\nargv = ['
        + ", ".join(toml_string(a) for a in argv)
        + "]\ntimeout_s = 60\n"
        for role in roles
    )
    (root / "regen" / "agents.toml").write_text(
        "format = 1\n" + entries, encoding="utf-8"
    )


@pytest.fixture
def approvals(tmp_path, monkeypatch):
    home = tmp_path / "config-home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


def agents_row(web: Client) -> list[str] | None:
    return table_rows(web.get("/").body).get("agents")


def test_a_project_without_agents_toml_has_no_row_agents(browser, approvals):
    assert agents_row(browser) is None


def test_the_row_agents_waits_for_the_approval_and_then_says_it_was_given(
    browser, git_repo, approvals
):
    write_agents(git_repo, "gate-propose", "coding-propose")
    row = agents_row(browser)
    assert row is not None
    assert "2 commands of regen/agents.toml" in row[1]
    assert "gate-propose" in row[1] and "coding-propose" in row[1]
    assert row[2] == "regen/agents.toml, the approvals of this machine"
    assert "missing" in row[3] and agents.RESTART_SENTENCE in row[3]
    agents.approve(
        git_repo, ask=lambda q: "y", out=lambda s: None, is_terminal=lambda: True
    )
    row = agents_row(browser)
    assert row[3] == "ok approved"


def test_a_file_without_a_command_has_no_row_agents(browser, git_repo, approvals):
    write_agents(git_repo)
    assert agents_row(browser) is None


def test_the_row_agents_for_a_file_that_does_not_load_gives_the_reason(
    browser, git_repo, approvals
):
    (git_repo / "regen" / "agents.toml").write_text("format = 1\nsurprise = 1\n")
    row = agents_row(browser)
    assert "missing" in row[3] and "agents.toml" in row[3]
    assert "surprise" in row[3] or "unknown" in row[3]


def _project(tmp_path):
    (tmp_path / "regen" / "gate" / "sealed").mkdir(parents=True)
    (tmp_path / "regen" / "ui.toml").write_text("")
    (tmp_path / "regen" / "gate" / "sealed" / "p.toml").write_text("")
    (tmp_path / "uv.lock").write_text("")
    (tmp_path.parent / "outside.txt").write_text("")
    return tmp_path.resolve()


def test_a_named_file_of_the_project_is_a_link_and_a_line_is_kept(tmp_path):
    root = _project(tmp_path)
    page = html.with_file_links(
        f"<p>See regen/ui.toml. Or uv.lock:7, or <code>{root}/uv.lock</code>.</p>", root
    )
    assert f'<a href="vscode://file{root}/regen/ui.toml">regen/ui.toml</a>. Or' in page
    assert f'<a href="vscode://file{root}/uv.lock:7">uv.lock:7</a>' in page
    assert (
        f'<code><a href="vscode://file{root}/uv.lock">{root}/uv.lock</a></code>' in page
    )


def test_what_is_no_file_of_the_project_or_is_sealed_stays_plain_text(tmp_path):
    root = _project(tmp_path)
    text = (
        "<p>regen/later.toml, regen, 0.35.0, ../outside.txt, "
        f"{root.parent}/outside.txt, regen/gate/sealed/p.toml</p>"
    )
    assert html.with_file_links(text, root) == text


def test_links_fields_buttons_and_attributes_are_not_touched(tmp_path):
    root = _project(tmp_path)
    text = (
        '<p title="uv.lock"><a href="/x">uv.lock</a></p><textarea>uv.lock</textarea>'
        "<button>uv.lock</button><summary>uv.lock</summary><script>uv.lock</script>"
    )
    assert html.with_file_links(text, root) == text


def test_a_served_page_links_the_files_of_the_project_that_it_names(browser):
    endpoint_of(browser, dead_endpoint())
    body = browser.get("/").body
    assert re.search(
        r'<a href="vscode://file[^"]*/regen/architecture\.toml">'
        r"regen/architecture\.toml</a>",
        body,
    )
