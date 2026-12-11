# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: the settings of a machine
(``machine.toml``) and of a project (``regen/ui.toml``): what the form accepts, and what a
damaged file does to the pages.
"""

from __future__ import annotations

import re

import pytest
from babregen import studyplan
from babregen._tools import ConfigurationError
from babregen.drivers import local as driver
from ui_client import Client, running

from babregen_slm.ui import config
from babregen_slm.ui.project import Project

pytestmark = pytest.mark.regen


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


# -- R1-9: the endpoint of the settings and the endpoint of the driver

ENDPOINTS = [
    "http://127.0.0.1:1234/v1",  # the base address that the clients of such servers take
    "https://127.0.0.1:1234",
    "http://localhost:1234/v1/completions",
    "http://user@127.0.0.1:1234",
    "http://127.0.0.1:99999",
    "http://127.0.0.1:abc",
    "http://127.0.0.1:1234?x=1",
    "http://127.0.0.1:0",
]


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_the_settings_refuse_an_endpoint_that_local_refuses(endpoint):
    """The driver takes ``http://<local host>[:<port>][/]`` and nothing else
    (`drivers.local._address`). The settings accept more, save it, and say "The step
    local has the values that it needs from this page"; the step then fails when it
    runs. Right is the same rule in both places, so that the mistake is caught before it
    is written."""
    with pytest.raises(ConfigurationError):
        driver._address(endpoint)  # the driver refuses it
    with pytest.raises(ConfigurationError):
        config.machine_from_fields({"endpoint": endpoint})


@pytest.mark.parametrize(
    "endpoint",
    ["http://127.0.0.1:1234", "http://localhost:1234/", "http://[::1]:1234"],
)
def test_the_settings_accept_what_local_accepts(endpoint):
    """Sound."""
    driver._address(endpoint)
    assert config.machine_from_fields({"endpoint": endpoint}).local.endpoint == endpoint


def test_the_settings_page_shows_a_refused_endpoint_before_the_run(client):
    """The same over the pages: the endpoint with ``/v1`` is saved without a word."""
    reply = client.post(
        "/settings",
        {
            "model": "m",
            "model_sha256": "a" * 64,
            "context_length": "32768",
            "endpoint": "http://127.0.0.1:1234/v1",
        },
    )
    assert reply.status == 400, f"saved: {reply.headers.get('location')}"


# -- the fields, one by one: sound


@pytest.mark.parametrize(
    "fields, said",
    [
        ({"port": "0"}, "port must be a number from 1 to 65535"),
        ({"port": "65536"}, "port must be a number from 1 to 65535"),
        ({"port": "8765.0"}, "port must be a whole number"),
        ({"port": "-1"}, "port must be a whole number"),
        ({"port": "٨٧٦٥"}, "port must be a whole number"),
        ({"model": "-m"}, "model must not start with a dash"),
        ({"model_sha256": "a" * 63}, "model_sha256 must be 64 hexadecimal digits"),
        ({"model_sha256": "g" * 64}, "model_sha256 must be 64 hexadecimal digits"),
        ({"context_length": "0"}, "context_length must be a positive integer"),
        ({"context_length": "32,768"}, "context_length must be a whole number"),
        ({"context_length": "3e4"}, "context_length must be a whole number"),
        ({"endpoint": "http://example.org:1234"}, "endpoint must be"),
        ({"endpoint": "ftp://127.0.0.1"}, "endpoint must be"),
        ({"endpoint": "http://127.0.0.1@example.org"}, "endpoint must be"),
        ({"template": "llama"}, "template must be one of"),
        ({"reasoning": "yes"}, "reasoning must be one of"),
    ],
)
def test_a_wrong_value_is_refused_with_the_field_and_nothing_is_written(
    client, git_repo, fields, said
):
    """Sound: each refusal names the field, and the file is not written."""
    reply = client.post("/settings", fields)
    assert reply.status == 400
    assert said in main_text(reply.body)
    assert "Nothing was changed" in reply.body
    assert not config.machine_path(Project.open(git_repo).state_dir).exists()


def test_the_values_come_back_as_typed_and_spaces_are_cut(client, git_repo):
    """Sound."""
    reply = client.post(
        "/settings",
        {
            "model": "  qwen/qwen3 coder  ",
            "context_length": " 032768 ",
            "port": " 8819 ",
        },
    )
    assert reply.status == 303
    machine = config.load_machine(Project.open(git_repo).state_dir)
    assert machine.local.model == "qwen/qwen3 coder"
    assert machine.local.context_length == 32768 and machine.port == 8819


def test_a_refused_form_keeps_what_was_typed(client):
    """One wrong field of seven: the answer is a page with the reason and "the back
    button of the browser returns to the page you came from". The form itself is not
    shown again with the values, so the six right values depend on the browser putting
    them back into a page that is fetched anew (the pages are ``no-store``)."""
    typed = {
        "model": "qwen4-35b-a3b",
        "model_sha256": "a" * 63,
        "context_length": "32768",
    }
    reply = client.post("/settings", typed)
    assert reply.status == 400
    assert 'value="qwen4-35b-a3b"' in reply.body, "the refusal has no form"


# -- R1-10: the words for what local misses


def test_the_missing_values_have_the_same_names_on_both_pages(client):
    """The settings page says "Missing: Model, Model SHA-256, Context length", the page
    of the step says "model in the settings of this machine", "model_sha256 ...",
    "context_length ...". Goal (ii): the same words for the same thing."""
    settings = main_text(client.get("/settings").body)
    step = main_text(client.get("/step/local").body)
    assert "Missing: Model, Model SHA-256, Context length." in settings
    assert "This step cannot start yet." in step and "settings page" in step
    for label in ("Model SHA-256", "Context length"):
        assert label in step, step[:400]


def test_the_settings_say_where_a_value_comes_from(client):
    """Known finding 9: three values are typed by hand. The page says "64 hexadecimal
    digits" and "The context length the model was loaded with", not where to read them
    (the tutorial does: ``echo $SHA``, ``lms ps``) and not that the protocol record fixes
    them."""
    page = main_text(client.get("/settings").body)
    assert (
        "shasum" in page or "protocol record names" in page.split("Template")[0]
    ), page


# -- the study of 2026-12-11: the three needed values were typed by hand


def _field(page: str, name: str) -> str:
    return re.search(rf'name="{name}" value="([^"]*)"', page)[1]


def test_the_settings_propose_what_the_machine_can_read_and_save_nothing(
    client, git_repo, monkeypatch
):
    """The page said "Missing: Model, Model SHA-256, Context length" and left the person
    to find three values that the machine holds: the model server names the loaded model
    and its context length, and the setup of the study wrote the hash of the model file.
    """
    from babregen_slm.ui import routes

    digest = "ab" * 32
    studyplan.write_ui(git_repo, studyplan.UiConfig(study="study"))
    setup = git_repo / "regen" / "runs" / "study" / "setup"
    setup.mkdir(parents=True)
    (setup / "model-sha256.txt").write_text(f"{digest}  model.gguf\n", encoding="utf-8")
    monkeypatch.setattr(routes, "loaded_models", lambda endpoint, mock: [("m-1", 4096)])

    page = client.get("/settings").body
    assert _field(page, "model") == "m-1"
    assert _field(page, "context_length") == "4096"
    assert _field(page, "model_sha256") == digest
    text = main_text(page)
    assert "Missing: Model, Model SHA-256, Context length, Template, Reasoning." in text
    assert "proposed value for: Model, Model SHA-256, Context length." in text
    assert "Nothing is saved yet" in text
    assert "regen/runs/study/setup/model-sha256.txt" in text
    assert text.count("Proposed and not saved yet") == 3
    # nothing was written: the values are saved by the person only
    assert config.load_machine(Project.open(git_repo).state_dir).local.model is None


def test_one_button_takes_the_values_that_the_page_read(client, git_repo, monkeypatch):
    """The proposals stood in seven text fields, and nothing said in one place which
    value was saved, which was read and which was still open (study of 2026-12-11)."""
    from babregen_slm.ui import routes

    digest = "cd" * 32
    studyplan.write_ui(git_repo, studyplan.UiConfig(study="study"))
    setup = git_repo / "regen" / "runs" / "study" / "setup"
    setup.mkdir(parents=True)
    (setup / "model-sha256.txt").write_text(f"{digest}  model.gguf\n", encoding="utf-8")
    monkeypatch.setattr(routes, "loaded_models", lambda endpoint, mock: [("m-1", 4096)])

    page = client.get("/settings").body
    main = page.split("<main>")[1].split("</main>")[0]
    table = main.split("<table", 1)[1].split("</table>")[0]
    cut = [
        [
            re.sub(r"<[^>]+>", "", c).strip()
            for c in re.findall(r"<td[^>]*>(.*?)</td>", r)
        ]
        for r in table.split("<tr>")[2:]
    ]
    rows = {cells[0]: cells[1:] for cells in cut}
    assert rows["Model"] == [
        "m-1",
        "read, not saved: the one model that the model server has loaded",
    ]
    assert rows["Model SHA-256"][0] == digest
    assert rows["Context length"][0] == "4096"
    assert rows["Port of the server"] == [str(config.DEFAULT_PORT), "the default"]
    assert rows["Endpoint"] == [config.DEFAULT_ENDPOINT, "the default of local"]
    assert rows["Template"] == [
        "",
        "not set: choose it below, as the record of the study names it",
    ]
    assert main.index("<table") < main.index(">Use these values</button>")
    first = main.split(">Use these values</button>")[0].rsplit("<form", 1)[1]
    sent = dict(
        re.findall(r'<input type="hidden" name="([a-z_0-9]+)" value="([^"]*)"', first)
    )
    del sent["token"]
    assert sent["model"] == "m-1" and sent["template"] == ""
    saved = client.post("/settings", sent)
    assert saved.status == 303
    local = config.load_machine(Project.open(git_repo).state_dir).local
    assert (local.model, local.context_length, local.model_sha256) == (
        "m-1",
        4096,
        digest,
    )
    # nothing is left to take: the button is gone, the table says saved
    after = client.get("/settings").body.split("<main>")[1].split("</main>")[0]
    assert ">Use these values</button>" not in after
    assert "saved" in after.split("<table", 1)[1].split("</table>")[0]


def test_the_hash_of_a_model_file_is_made_by_a_button_and_saved(
    client, git_repo, tmp_path, monkeypatch
):
    """The hash was made with shasum in a terminal and pasted into the field."""
    import hashlib

    from babregen_slm.ui import routes

    one, two = tmp_path / "pub" / "m" / "a.gguf", tmp_path / "pub" / "m" / "b.gguf"
    one.parent.mkdir(parents=True)
    one.write_bytes(b"weights of a")
    two.write_bytes(b"weights of b")
    assert "/settings/hash" not in client.get("/settings").body  # no file, no button
    monkeypatch.setattr(routes, "model_files", lambda: (one, two))
    page = client.get("/settings").body
    assert f'<input type="radio" name="file" value="{one}"' in page
    assert ">Hash the chosen file and save its SHA-256</button>" in page
    # only a file of the list is hashed, never a path that the request names
    other = tmp_path / "secret.txt"
    other.write_text("x")
    assert client.post("/settings/hash", {"file": str(other)}).status == 400
    assert client.post("/settings/hash", {}).status == 400
    sent = client.post("/settings/hash", {"file": str(two)})
    assert sent.status == 303
    local = config.load_machine(Project.open(git_repo).state_dir).local
    assert local.model_sha256 == hashlib.sha256(b"weights of b").hexdigest()
    result = client.get(sent.headers["location"]).body
    assert "b.gguf" in result and local.model_sha256 in result
    # a saved hash is not replaced without a word: the chooser is gone
    assert "/settings/hash" not in client.get("/settings").body


def test_the_plan_of_the_study_proposes_the_generator_and_a_saved_value_is_compared(
    client, git_repo, monkeypatch
):
    """Template and reasoning mode were chosen from two lists by reading clause (6)."""
    from babregen_slm.ui import routes

    digest = "ef" * 32
    made = studyplan.Generator("m-plan", digest, 8192, "qwen4", "off")
    studyplan.write_ui(
        git_repo,
        studyplan.UiConfig(study="study", plan=studyplan.StudyPlan(generator=made)),
    )
    # the model server has another model loaded: the plan of the study is what counts
    monkeypatch.setattr(routes, "loaded_models", lambda endpoint, mock: [("m-1", 4096)])
    page = client.get("/settings").body
    for name, value in (
        ("model", "m-plan"),
        ("model_sha256", digest),
        ("context_length", "8192"),
    ):
        assert _field(page, name) == value
    main = page.split("<main>")[1].split("</main>")[0]
    first = main.split(">Use these values</button>")[0].rsplit("<form", 1)[1]
    sent = dict(
        re.findall(r'<input type="hidden" name="([a-z_0-9]+)" value="([^"]*)"', first)
    )
    del sent["token"]
    assert (sent["template"], sent["reasoning"]) == ("qwen4", "off")
    table = main.split("<table", 1)[1].split("</table>")[0]
    assert table.count("read, not saved: the plan of the study names it") == 5
    assert client.post("/settings", sent).status == 303
    local = config.load_machine(Project.open(git_repo).state_dir).local
    assert (local.model, local.template, local.reasoning) == ("m-plan", "qwen4", "off")
    after = main_text(client.get("/settings").body)
    assert "differs" not in after and "Missing" not in after
    # a saved value that differs from the plan is said, and never replaced
    client.post("/settings", {**sent, "template": "chatml"})
    after = main_text(client.get("/settings").body)
    assert (
        "saved, and it differs from the plan of the study, which names qwen4" in after
    )


def test_the_settings_propose_no_model_if_the_choice_is_not_clear(
    client, git_repo, monkeypatch
):
    from babregen_slm.ui import routes

    monkeypatch.setattr(
        routes, "loaded_models", lambda endpoint, mock: [("m-1", 4096), ("m-2", 8192)]
    )
    page = client.get("/settings").body
    assert _field(page, "model") == "" and _field(page, "context_length") == ""
    assert "Proposed and not saved yet" not in page


def test_a_saved_value_is_not_replaced_by_a_proposal(client, git_repo, monkeypatch):
    from babregen_slm.ui import routes

    monkeypatch.setattr(routes, "loaded_models", lambda endpoint, mock: [("m-1", 4096)])
    client.post("/settings", {"model": "other", "context_length": "100"})
    page = client.get("/settings").body
    assert _field(page, "model") == "other"
    assert _field(page, "context_length") == "100"
    assert "the model server" not in main_text(page).split("Model SHA-256")[0]


def test_the_settings_of_a_study_miss_the_template_and_the_reasoning_mode(
    client, git_repo
):
    assert "Missing: Model, Model SHA-256, Context length." in main_text(
        client.get("/settings").body
    )
    studyplan.write_ui(git_repo, studyplan.UiConfig(study="study"))
    page = main_text(client.get("/settings").body)
    assert "Missing: Model, Model SHA-256, Context length, Template, Reasoning." in page
    assert "the record of the study names" in page


# -- R1-11: a damaged file while the server runs

DAMAGE = {
    "an unknown key": "format = 1\nzzz = 1\n",
    "half a line": "format = 1\npilots = [\n",
    "an empty file": "",
}


@pytest.mark.parametrize("what", list(DAMAGE))
@pytest.mark.parametrize("page", ["/jobs", "/settings"])
def test_a_damaged_ui_toml_leaves_the_pages_that_do_not_read_it(
    client, git_repo, what, page
):
    """``regen/ui.toml`` is read for the counter "pilots" of the top bar, so one wrong
    character in it turns every page into "500": the list of the jobs, the settings, the
    page of a job that runs (with its cancel button). Right is the page, with the
    problem of the file in place of the counter."""
    (git_repo / "regen" / "ui.toml").write_text(DAMAGE[what])
    reply = client.get(page)
    assert reply.status == 200, main_text(reply.body)


def test_the_page_of_a_damaged_file_says_what_to_do(client, git_repo):
    """The text of the 500: the path and the reason. It has the title "500", an empty
    top bar whose four links all answer the same, and no sentence that says to correct
    the file in an editor and to reload. (`web.unreadable` has that sentence for the
    records.)"""
    (git_repo / "regen" / "ui.toml").write_text(DAMAGE["an unknown key"])
    reply = client.get("/overview")
    text = main_text(reply.body)
    assert "ui.toml" in text and "unknown key 'zzz'" in reply.body.replace(
        "&#x27;", "'"
    )
    assert "reload" in text.lower(), text


@pytest.mark.parametrize("what", list(DAMAGE))
def test_a_damaged_machine_toml_is_shown_on_the_settings_page(client, git_repo, what):
    """``machine.toml`` lives below the git directory, where no editor of the project
    shows it; the settings page is its one editor, and with a damaged file that page is
    "500". Right is the page with the reason and the form, whose save writes the file
    anew."""
    state = Project.open(git_repo).state_dir
    config.machine_path(state).write_text(DAMAGE[what])
    reply = client.get("/settings")
    assert reply.status == 200 and "<form" in reply.body, main_text(reply.body)


def test_a_damaged_machine_toml_stops_only_the_step_that_reads_it(client, git_repo):
    """Only ``local`` reads the options of the machine, and every step page loads them:
    with a damaged file ``check`` is "500" too."""
    state = Project.open(git_repo).state_dir
    config.machine_path(state).write_text(DAMAGE["an unknown key"])
    assert client.get("/step/local").status in (400, 500)
    reply = client.get("/step/check")
    assert reply.status == 200, main_text(reply.body)


def test_a_save_repairs_a_damaged_machine_toml(client, git_repo):
    """Sound, but out of reach: the POST of the form replaces the damaged file. The form
    is on the page that answers 500."""
    state = Project.open(git_repo).state_dir
    token = client.token()  # read from the settings page while it still answers
    config.machine_path(state).write_text(DAMAGE["half a line"])
    assert client.post("/settings", {"model": "m", "token": token}).status == 303
    assert config.load_machine(state).local.model == "m"


# -- a file that was written by hand


def test_a_save_without_a_change_leaves_a_hand_written_ui_toml_as_it_is(
    client, git_repo
):
    """``regen/ui.toml`` is tracked, and the setup of a study writes two of its keys in an
    editor. The first button of the start page is "Save and continue". Pressed with the
    ticks as they are, it writes the file anew in the form of the interface: a comment or
    another layout is gone, the tree is dirty, and ``local`` refuses a changed tracked
    file. Right is no write if nothing changes."""
    from conftest import git as run_git

    path = git_repo / "regen" / "ui.toml"
    path.write_text(
        "# the study of 2026-12\n"
        'format = 1\npilots = ["samplepkg.core"]\n\n'
        'protocol = "why-add"  # frozen\n'
    )
    run_git(git_repo, "add", "regen/ui.toml")
    run_git(git_repo, "commit", "-q", "-m", "ui")
    assert studyplan.load_ui(git_repo).pilots == ("samplepkg.core",)
    assert client.post("/pilots", {"pilot": "samplepkg.core"}).status == 303
    assert run_git(git_repo, "status", "--short") == "", path.read_text()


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
