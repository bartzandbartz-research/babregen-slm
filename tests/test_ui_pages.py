# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The pages of stage 1a: the setup page and the jobs."""

from __future__ import annotations

import re

import pytest
from babregen import studyplan
from conftest import git
from ui_client import Client, running

from babregen_slm.ui import html


@pytest.fixture
def live(git_repo):
    with running(git_repo) as srv:
        yield srv


@pytest.fixture
def client(live):
    browser = Client(live)
    browser.login()
    return browser


def job_of(reply) -> str:
    assert reply.status == 303, reply.body
    match = re.fullmatch(r"/jobs/(\d{8}T\d{6}Z-[0-9a-f]{6})", reply.headers["location"])
    assert match
    return match.group(1)


def test_the_setup_page_names_the_project_and_asks_for_no_choice_of_directories(
    client, git_repo
):
    studyplan.write_ui(git_repo, studyplan.UiConfig())
    page = client.get("/").body
    assert "<main>" in page and 'class="bar"' in page
    assert "pilot" not in page.lower() and 'type="checkbox"' not in page
    assert "samplepkg, 2 modules" in page and "regen/architecture.toml" in page


def test_the_setup_page_sets_the_protocol_and_the_study_directory(client, git_repo):
    studyplan.write_ui(git_repo, studyplan.UiConfig())
    page = client.get("/").body
    assert "<h2>Next: choose the protocol record and the study directory</h2>" in page
    assert '<option value="why-add">why-add</option>' in page  # a decision record
    # the default protocol is no record of this project: it is shown as what it is
    assert "regen-protocol (no such decision record yet)" in page
    # without a study the field offers the default name
    assert (
        'name="study" value="study"' in page and "No study directory is named" in page
    )
    reply = client.post("/project", {"protocol": "why-add", "study": "study"})
    job = client.get(f"/jobs/{job_of(reply)}").body
    assert studyplan.load_ui(git_repo) == studyplan.UiConfig(
        protocol="why-add", study="study"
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
    assert "Nothing was changed" in reply.body and 'href="/"' in reply.body
    assert not (git_repo / "regen" / "ui.toml").exists()


def test_a_job_page_has_the_title_of_its_action_and_a_way_back(client):
    reply = client.post("/project", {"protocol": "regen-protocol"})
    job = job_of(reply)
    page = client.get(f"/jobs/{job}").body
    assert "<h1>Set the protocol and the study directory</h1>" in page
    assert f"<dt>job</dt><dd>{job}</dd>" in page
    assert '<a href="/">Back to the setup page</a>' in page
    assert '<a href="/study">Back to the study</a>' in page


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


def test_the_setup_page_lists_the_modules_of_the_project_in_one_table(client, git_repo):
    studyplan.write_ui(git_repo, studyplan.UiConfig())
    git(git_repo, "add", "regen/ui.toml")
    git(git_repo, "commit", "-q", "-m", "ui")
    page = client.get("/").body
    assert "pilot" not in page.lower()
    modules = page.split("<summary>The modules of the project</summary>")[1]
    assert modules.count("<table") == 1  # one table for the project, a row per module
    assert page.count("<table") == 2  # and the table of what the interface found
    page = modules
    assert "samplepkg.core.calc" in page and "regen/units/core.calc.toml" in page
    assert "samplepkg.app.main" in page and ">none<" in page
    assert "/step/new-unit?module=samplepkg.app.main" in page
    assert 'target="_blank" rel="noopener"' in page
    assert "vscode://file" in page and "units/core.calc.toml" in page
    assert "not committed: 0" in client.get("/").body
    (git_repo / "regen" / "ui.toml").write_text("format = 1\nprotocol = 'ok'\n")
    assert "not committed: 1" in client.get("/").body


def test_the_jobs_page_lists_every_job_newest_first(client):
    first = job_of(client.post("/project", {"protocol": "why-add", "study": "one"}))
    second = job_of(client.post("/project", {"protocol": "why-add", "study": "two"}))
    page = client.get("/jobs").body
    assert page.index(second) < page.index(first)
    assert page.count('class="badge ok"') == 2
    assert f'href="/jobs/{first}"' in page


def test_the_page_of_an_unknown_job_is_404(client):
    assert client.get("/jobs/20260101T000000Z-abcdef").status == 404
    assert client.get("/jobs/nothing").status == 404


def test_a_broken_configuration_file_is_shown_with_its_name(client, git_repo):
    (git_repo / "regen" / "ui.toml").write_text("format = 1\nsurprise = 1\n")
    reply = client.get("/study")
    assert reply.status == 500
    assert "ui.toml" in reply.body and "unknown key" in reply.body


def test_every_dynamic_value_is_escaped(git_repo, tmp_path):
    hostile = '"><script>alert(1)</script>'
    made = studyplan.Generator(hostile, "ab" * 32, 4096, "qwen4", "off")
    studyplan.write_ui(
        git_repo,
        studyplan.UiConfig(
            protocol="regen-protocol",
            study="study",
            plan=studyplan.StudyPlan(generator=made),
        ),
    )
    with running(git_repo) as srv:
        browser = Client(srv)
        browser.login()
        page = browser.get("/step/local").body
        assert hostile not in page and "<script>alert" not in page
        assert "&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;" in page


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
