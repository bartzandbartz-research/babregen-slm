# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The served rating page arrives with the name of the person filled in.

The name is ``git config user.name`` of the project, the value of the row "person" of the
setup page. The page file has it, escaped, and the serve check compares the file with the
rebuild after ``strip_rater`` took the name out. Everything is a FIXTURE in a temporary
project.
"""

from __future__ import annotations

import re

import pytest
from babregen.review._engine import esc
from conftest import git
from test_regen_eval_ui_reviews_coding import RUNS, ok, project, start_in_browser
from test_ui_review_submit import digest_of, login, ready, sealed, submit
from ui_client import running
from ui_review_walk import press, wait_job

from babregen_slm.ui import review_pages

pytestmark = pytest.mark.regen

NAME = "A <b> & \"Q\" 'x'"
FIELD = re.compile(r'<input type="text" data-meta="[a-z_]+"( value="[^"]*")?>')


@pytest.fixture(autouse=True)
def config_home(tmp_path, monkeypatch):
    home = tmp_path / "config-home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


def fields(page: str) -> list[str]:
    """The values of the text fields of the bar of a page: ``None`` for an empty field."""
    return [m.group(1) for m in FIELD.finditer(page)]


def test_a_built_gate_page_carries_the_name_of_the_person_escaped(tmp_path):
    """The gate page that the job builds has the name of `git config user.name` in its field, escaped, and the page is served as the file is."""
    flow, _ = sealed(tmp_path)
    git(flow.outer, "config", "user.name", NAME)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        page = web.get(f"{address}gate-blind.html").body
    on_disk = (flow.dir / "gate-blind.html").read_text(encoding="utf-8")
    assert fields(on_disk) == [f' value="{esc(NAME)}"']
    assert NAME not in on_disk and esc(NAME) in on_disk
    assert page == review_pages.with_editor_links(on_disk, flow.root.resolve())


def test_a_built_coding_page_carries_the_name_of_the_person_escaped(tmp_path):
    """The coding page that the job builds has the name in each field of its bar, escaped."""
    made = project(tmp_path)
    git(made.root.parent, "config", "user.name", NAME)
    with running(made.root) as server:
        web = login(server)
        address = start_in_browser(web, made, RUNS)
        ok(wait_job(web, press(web, address, "page")))
    on_disk = (made.where / "coding-own.html").read_text(encoding="utf-8")
    assert fields(on_disk) and set(fields(on_disk)) == {f' value="{esc(NAME)}"'}
    assert NAME not in on_disk


def test_the_page_with_a_name_is_served_and_its_submission_is_taken_in(tmp_path):
    """The serve check compares the file with the rebuild without the name, and the page hash stays valid for the submission."""
    flow, _ = sealed(tmp_path)
    git(flow.outer, "config", "user.name", NAME)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        answers = flow.export("blind")
        served = web.get(f"{address}gate-blind.html")
        job = wait_job(web, submit(web, flow, address, "blind", answers))
    assert served.status == 200 and esc(NAME) in served.body
    assert job.kind == "review-submit" and job.exit_class == "ok", job.summary
    assert (flow.dir / "rating-blind.toml").read_bytes() == answers.read_bytes()
    assert digest_of(flow, "blind")


def test_a_page_that_was_altered_elsewhere_is_still_refused(tmp_path):
    """A page that differs in more than the name is a 409, also a file that is no UTF-8 text."""
    flow, _ = sealed(tmp_path)
    git(flow.outer, "config", "user.name", NAME)
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        path = flow.dir / "gate-blind.html"
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("</body>", "<!-- x --></body>"), encoding="utf-8")
        refused = web.get(f"{address}gate-blind.html")
        path.write_text(text.replace("<h1>", "<h1>Other ", 1), encoding="utf-8")
        other = web.get(f"{address}gate-blind.html")
        path.write_bytes(text.encode("utf-8") + b"\xff")
        broken = web.get(f"{address}gate-blind.html")
    assert refused.status == other.status == broken.status == 409
    assert "not the page that the records give" in refused.body


def test_without_a_user_name_the_field_is_empty_and_everything_works(
    tmp_path, monkeypatch
):
    """No `user.name`: the field has no value, and the page is served and submitted."""
    flow, _ = sealed(tmp_path)
    git(flow.outer, "config", "--unset", "user.name")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "no-global"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Fixed")
    with running(flow.root) as server:
        web = login(server)
        address = ready(web, flow)
        answers = flow.export("blind")
        job = wait_job(web, submit(web, flow, address, "blind", answers))
    on_disk = (flow.dir / "gate-blind.html").read_text(encoding="utf-8")
    assert fields(on_disk) == [None]
    assert job.exit_class == "ok", job.summary
