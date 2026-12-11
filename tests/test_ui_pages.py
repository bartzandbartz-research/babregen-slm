# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The pages of stage 1a: start, pilots, overview, jobs and settings."""

from __future__ import annotations

import re
import stat
import tomllib

import pytest
from babregen import studyplan
from conftest import git
from ui_client import Client, running

from babregen_slm.ui import config, html
from babregen_slm.ui.project import Project


@pytest.fixture
def live(git_repo):
    with running(git_repo) as srv:
        yield srv


@pytest.fixture
def client(live):
    browser = Client(live)
    browser.login()
    return browser


def boxes(page: str) -> list[tuple[str, bool]]:
    """The check boxes of a page: value and whether it is ticked."""
    return [
        (m.group(1), "checked" in m.group(0))
        for m in re.finditer(
            r'<input type="checkbox" name="pilot" value="([^"]*)"[^>]*>', page
        )
    ]


def job_of(reply) -> str:
    assert reply.status == 303, reply.body
    match = re.fullmatch(r"/jobs/(\d{8}T\d{6}Z-[0-9a-f]{6})", reply.headers["location"])
    assert match
    return match.group(1)


def test_the_start_page_lists_the_package_directories_and_ticks_nothing(client):
    page = client.get("/").body
    assert boxes(page) == [
        ("samplepkg", False),
        ("samplepkg.app", False),
        ("samplepkg.core", False),
    ]
    assert "<main>" in page and 'class="bar"' in page
    assert "pilots: 0 chosen" in page
    assert "samplepkg.core" in page and "src/samplepkg/core" in page
    assert "1 unit records" in page
    assert "Save and continue" in page


def test_a_post_of_pilots_makes_a_job_that_writes_ui_toml(client, git_repo):
    reply = client.post("/pilots", {"pilot": ["samplepkg.core", "samplepkg"]})
    job_id = job_of(reply)
    saved = tomllib.loads((git_repo / "regen" / "ui.toml").read_text())
    assert saved == {
        "format": 1,
        "pilots": ["samplepkg", "samplepkg.core"],
        "protocol": "regen-protocol",
    }
    page = client.get(f"/jobs/{job_id}").body
    assert "regen/ui.toml" in page and "untracked" in page
    assert 'href="/overview"' in page and "pilots" in page
    record = Project.open(git_repo).state_dir / "jobs" / job_id / "job.toml"
    assert tomllib.loads(record.read_text())["files"] == ["regen/ui.toml"]
    # the file is outside the tree that git reports as the state of the project's jobs
    assert "pilots: 2 chosen" in client.get("/").body
    assert [v for v, ticked in boxes(client.get("/").body) if ticked] == [
        "samplepkg",
        "samplepkg.core",
    ]


def test_the_chosen_protocol_is_kept_when_the_pilots_change(client, git_repo):
    studyplan.write_ui(git_repo, studyplan.UiConfig(("samplepkg",), "my-protocol"))
    job_of(client.post("/pilots", {"pilot": "samplepkg.core"}))
    assert studyplan.load_ui(git_repo) == studyplan.UiConfig(
        ("samplepkg.core",), "my-protocol"
    )


def test_the_study_directory_is_kept_when_the_pilots_change(client, git_repo):
    studyplan.write_ui(
        git_repo, studyplan.UiConfig(("samplepkg",), "my-protocol", "study")
    )
    job_of(client.post("/pilots", {"pilot": "samplepkg.core"}))
    assert studyplan.load_ui(git_repo) == studyplan.UiConfig(
        ("samplepkg.core",), "my-protocol", "study"
    )


def test_the_start_page_sets_the_protocol_and_the_study_directory(client, git_repo):
    studyplan.write_ui(git_repo, studyplan.UiConfig(("samplepkg.core",)))
    page = client.get("/").body
    assert "<h2>The protocol and the study directory</h2>" in page
    assert '<option value="why-add">why-add</option>' in page  # a decision record
    # the default protocol is no record of this project: it is shown as what it is
    assert "regen-protocol (no such decision record yet)" in page
    assert 'name="study" value=""' in page and "No study directory is named" in page
    reply = client.post("/project", {"protocol": "why-add", "study": "study"})
    job = client.get(f"/jobs/{job_of(reply)}").body
    assert studyplan.load_ui(git_repo) == studyplan.UiConfig(
        ("samplepkg.core",), "why-add", "study"
    )
    assert "<h1>Set the protocol and the study directory</h1>" in job
    assert "set the protocol and the study directory of the interface" in job
    page = client.get("/").body
    assert '<option value="why-add" selected>' in page and "no such" not in page
    assert 'name="study" value="study"' in page
    assert "regen/runs/study does not exist yet" in page
    (git_repo / "regen" / "runs" / "study").mkdir(parents=True)
    assert "regen/runs/study exists." in client.get("/").body
    job_of(client.post("/project", {"protocol": "why-add", "study": ""}))
    assert studyplan.load_ui(git_repo).study == ""  # an empty field: no study


@pytest.mark.parametrize(
    "fields",
    [
        {"protocol": "nope", "study": "study"},  # no decision record
        {"protocol": "why-add", "study": "gate"},  # a place of the interface
        {"protocol": "why-add", "study": "../elsewhere"},
        {"protocol": "why-add", "study": "a b"},
        {"protocol": "", "study": "study"},
    ],
)
def test_the_form_of_the_study_refuses_what_is_no_record_and_no_name(
    client, git_repo, fields
):
    reply = client.post("/project", fields)
    assert reply.status == 400
    assert "Nothing was changed" in reply.body and 'href="/overview"' in reply.body
    assert not (git_repo / "regen" / "ui.toml").exists()


def test_the_settings_say_what_local_still_needs(client):
    page = client.get("/settings").body
    assert "The step local cannot start yet" in page
    assert "Missing: Model, Model SHA-256, Context length." in page
    assert f'placeholder="{config.DEFAULT_PORT}"' in page
    for name in (*config.TEMPLATES, *config.REASONING):
        assert f'<option value="{name}">{name}</option>' in page
    assert page.count("the default of local</option>") == 2


def test_a_job_page_has_the_title_of_its_action_and_a_way_back(client):
    reply = client.post("/settings", {"port": "9100"})
    job = job_of(reply)
    page = client.get(f"/jobs/{job}").body
    assert "<h1>Save the settings of this machine</h1>" in page
    assert f"<dt>job</dt><dd>{job}</dd>" in page
    assert '<a href="/settings">Back to the settings</a>' in page
    assert page.count('<a href="/overview">Back to the overview</a>') == 1


def test_a_list_and_a_wide_cell_are_built_from_escaped_values():
    listed = html.select("kind", [("a", "A & B"), ("b", "B")], "b")
    assert listed == (
        '<select name="kind"><option value="a">A &amp; B</option>'
        '<option value="b" selected>B</option></select>'
    )
    assert '<option value="">choose</option>' in html.select("kind", [("a", "A")])
    free = html.select("kind", [("a", "A")], "a", "the default", optional=True)
    assert '<option value="">the default</option>' in free and "selected>A<" in free
    assert "selected" not in html.select("kind", [("a", "A")], "<x>")
    table = html.table(["one", "two", "three"], [["1", html.Wide("the <b>rest</b>")]])
    assert '<td>1</td><td colspan="2">the <b>rest</b></td>' in table


def test_a_pilot_must_be_one_that_the_server_listed(client, git_repo):
    for posted in (
        {"pilot": "samplepkg.nope"},
        {"pilot": "../../etc"},
        {"pilot": ["samplepkg", "src/samplepkg/core"]},
        {"pilot": "samplepkg.core.calc"},
    ):
        reply = client.post("/pilots", posted)
        assert reply.status == 400, posted
    assert client.post("/pilots", {}).status == 400
    assert not (git_repo / "regen" / "ui.toml").exists()
    assert "No action has run yet" in client.get("/jobs").body


def test_the_overview_lists_the_pilots_with_their_modules(client, git_repo):
    assert "No pilot is chosen yet" in client.get("/overview").body
    job_of(client.post("/pilots", {"pilot": ["samplepkg.core", "samplepkg.app"]}))
    page = client.get("/overview").body
    assert "Pilot samplepkg.core" in page and "Pilot samplepkg.app" in page
    assert "samplepkg.core.calc" in page and "regen/units/core.calc.toml" in page
    assert "samplepkg.app.main" in page and ">none<" in page
    assert "/step/new-unit?module=samplepkg.app.main" in page
    assert 'target="_blank" rel="noopener"' in page
    assert "vscode://file" in page and "units/core.calc.toml" in page
    assert "not committed: 1" in page  # regen/ui.toml was written and is not committed
    git(git_repo, "add", "regen/ui.toml")
    git(git_repo, "commit", "-q", "-m", "pilots")
    assert "not committed: 0" in client.get("/overview").body


def test_the_overview_says_so_for_a_pilot_that_is_gone(client, git_repo):
    studyplan.write_ui(git_repo, studyplan.UiConfig(("samplepkg.gone",)))
    page = client.get("/overview").body
    assert "Pilot samplepkg.gone" in page and "was not found" in page


def test_the_jobs_page_lists_every_job_newest_first(client):
    first = job_of(client.post("/pilots", {"pilot": "samplepkg"}))
    second = job_of(client.post("/pilots", {"pilot": "samplepkg.core"}))
    page = client.get("/jobs").body
    assert page.index(second) < page.index(first)
    assert page.count('class="badge ok"') == 2
    assert f'href="/jobs/{first}"' in page


def test_the_page_of_an_unknown_job_is_404(client):
    assert client.get("/jobs/20260101T000000Z-abcdef").status == 404
    assert client.get("/jobs/nothing").status == 404


def test_the_settings_are_written_below_the_git_directory(client, git_repo, live):
    shown = client.get("/settings").body
    assert 'name="port" value=""' in shown
    reply = client.post(
        "/settings",
        {
            "port": "9100",
            "model": "qwen/qwen3-coder-30b",
            "model_sha256": "ab" * 32,
            "context_length": "32768",
            "endpoint": "http://127.0.0.1:1234",
            "template": "qwen4",
            "reasoning": "off",
        },
    )
    job_of(reply)
    state = Project.open(git_repo).state_dir
    saved = config.load_machine(state)
    assert saved.port == 9100 and saved.local.context_length == 32768
    assert (saved.local.template, saved.local.reasoning) == ("qwen4", "off")
    page = client.get("/settings").body
    assert '<option value="qwen4" selected>' in page  # a list, not a free text
    assert '<option value="off" selected>' in page and "has the values" in page
    assert stat.S_IMODE((state / "machine.toml").stat().st_mode) == 0o600
    assert 'name="port" value="9100"' in client.get("/settings").body
    assert git(git_repo, "status", "--porcelain") == ""  # never makes the tree dirty
    job = client.get(reply.headers["location"]).body
    assert "never" not in job and "machine.toml was written" in job


@pytest.mark.parametrize(
    "fields",
    [
        {"port": "99999"},
        {"port": "x"},
        {"model_sha256": "abc"},
        {"endpoint": "http://example.org:1234"},
        {"context_length": "0"},
        {"template": "gpt"},
        {"reasoning": "maybe"},
    ],
)
def test_the_settings_refuse_a_value_out_of_range(client, git_repo, fields):
    reply = client.post("/settings", fields)
    assert reply.status == 400
    assert not (Project.open(git_repo).state_dir / "machine.toml").exists()


def test_a_broken_configuration_file_is_shown_with_its_name(client, git_repo):
    (git_repo / "regen" / "ui.toml").write_text("format = 1\nsurprise = 1\n")
    reply = client.get("/overview")
    assert reply.status == 500
    assert "ui.toml" in reply.body and "unknown key" in reply.body


def test_every_dynamic_value_is_escaped(git_repo, tmp_path):
    hostile = '"><script>alert(1)</script>'
    state = Project.open(git_repo).state_dir
    config.write_machine(
        state, config.MachineConfig(None, config.LocalOptions(model=hostile))
    )
    (git_repo / "regen" / "ui.toml").write_text(
        "format = 1\npilots = []\nprotocol = 'ok'\n"
    )
    with running(git_repo) as srv:
        browser = Client(srv)
        browser.login()
        page = browser.get("/settings").body
        assert hostile not in page and "<script>alert" not in page
        assert "&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;" in page
        # a job that holds the value in its inputs shows it escaped too
        job_id = job_of(browser.post("/settings", {"model": hostile}))
        listing = browser.get(f"/jobs/{job_id}").body
        assert "<script>alert" not in listing and "&lt;script&gt;" in listing


def test_a_hostile_directory_name_is_escaped_in_the_bar(tmp_path):
    from babregen import make_sample_repo

    root = make_sample_repo(tmp_path / "<b>&x")
    git(root, "init", "-q")
    with running(root) as srv:
        browser = Client(srv)
        browser.login()
        page = browser.get("/").body
        assert "<b>&x" not in page and "&lt;b&gt;&amp;x" in page


def test_the_helpers_escape_what_they_are_given():
    assert html.esc('<a href="x">&') == "&lt;a href=&quot;x&quot;&gt;&amp;"
    assert "<script>" not in html.table(["<h>"], [["<script>"], [html.badge("<i>")]])
    assert html.link("//evil.example/x", "<t>") == "&lt;t&gt;"
    assert html.link("javascript:alert(1)", "t") == "t"
    assert html.link("/ok?a=1&b=2", "t") == '<a href="/ok?a=1&amp;b=2">t</a>'
    assert "<i>" not in html.badge("<i>", "<i>")
    assert (
        html.page(title="<t>", project="<p>", counters=[("<l>", "<v>")], body="").count(
            "<t>"
        )
        == 0
    )


def test_a_link_to_another_site_is_never_made_and_ids_are_ascii_digits():
    from babregen_slm.ui.jobs import JOB_ID

    for bad in (
        "/\\evil.example",
        "//evil.example",
        "https://evil.example",
        "javascript:x",
    ):
        assert html.link(bad, "t") == "t", bad
    assert JOB_ID.fullmatch("20260101T000000Z-000001")
    assert not JOB_ID.fullmatch(
        "２０２６0101T000000Z-000001"
    )  # fullwidth digits are no digits here
