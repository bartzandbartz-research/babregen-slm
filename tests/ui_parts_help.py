# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""What the tests of the parts of a study share: the frozen study, a fresh copy of it with the
lean plan, and the helpers that read and press the page Study as a person does."""

from __future__ import annotations

import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from babregen import studyplan
from study_walk import (
    candidate_files,
    copy_frozen,
    files_that_no_command_writes,
    form_values,
    freeze,
    interface,
    lean_plan,
    plain_git,
    point_at_the_model,
    simple_model,
    text_of,
)


@pytest.fixture(scope="module")
def frozen(tmp_path_factory) -> Path:
    base = tmp_path_factory.mktemp("parts-frozen")
    freeze(base)
    return base


@pytest.fixture
def home(tmp_path, monkeypatch) -> Path:
    place = tmp_path / "config-home"
    place.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(place))
    return place


@pytest.fixture
def study(frozen, tmp_path, home) -> Path:
    """A fresh copy of the frozen study, with the lean plan: one control, two seeds."""
    root = copy_frozen(frozen, tmp_path / "work")
    lean_plan(root, studyplan.SETUP_FILES)
    return root


def candidates_only(root: Path) -> None:
    """The candidate of the control, which no command writes; the files of the setup are
    left for the press of Prepare."""
    candidate_files(root)


def outside_details(page: str) -> str:
    """The page without its folded part."""
    return re.sub(r"<details.*?</details>", "", page, flags=re.DOTALL)


def lead(web) -> str:
    """The one highlighted block of the page Study."""
    page = web.get("/study").body
    assert page.count('<div class="lead') == 1, page.count('<div class="lead')
    return page.split('<div class="lead', 1)[1].split("</div>", 1)[0]


def heading(web) -> str:
    return text_of(re.search(r"<h2>(.*?)</h2>", lead(web), re.DOTALL).group(1)).strip()


def press(web):
    """Press the one control of the page Study: the form of its highlighted block."""
    block = lead(web)
    action = re.search(r'<form method="post" action="([^"]+)"', block).group(1)
    return web.post(action, form_values(block))


def wait_chain(web, seconds: float = 400) -> None:
    """Wait until the chain of the server has ended, as the person waits on the page."""
    app = web.server.app
    end = time.monotonic() + seconds
    while app.chain is not None and time.monotonic() < end:
        time.sleep(0.1)
    assert app.chain is None, "the chain did not end"


def done(web) -> str:
    """Press and wait for the chain; the text of the page Study then."""
    reply = press(web)
    assert reply.status == 303 and reply.headers["location"] == "/study", reply.body[
        :300
    ]
    wait_chain(web)
    return text_of(web.get("/study").body)


def jobs(web) -> list[tuple[str, str]]:
    """The jobs that ran, oldest first, as kind and title."""
    return [(j.kind, j.title) for j in reversed(web.server.app.store.all())]


def count_calls(monkeypatch, owner, name: str) -> list[int]:
    calls: list[int] = []
    real = getattr(owner, name)

    def counted(*args, **kw):
        calls.append(1)
        return real(*args, **kw)

    monkeypatch.setattr(owner, name, counted)
    return calls


def _upstream(root: Path, tmp_path: Path) -> Path:
    """A bare repository as the upstream of the branch of the study."""
    bare = tmp_path / "upstream.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    plain_git(root, "remote", "add", "origin", str(bare))
    plain_git(root, "push", "-q", "-u", "origin", "study")
    return bare


@pytest.fixture(scope="module")
def machine_part(frozen, tmp_path_factory) -> Path:
    """The lean study after the press of Run: one copy, which the tests of Reproduce copy."""
    base = tmp_path_factory.mktemp("parts-machine")
    with pytest.MonkeyPatch.context() as patch:
        (base / "config-home").mkdir()
        patch.setenv("XDG_CONFIG_HOME", str(base / "config-home"))
        root = copy_frozen(frozen, base / "work")
        lean_plan(root, studyplan.SETUP_FILES)
        files_that_no_command_writes(root)
        with simple_model() as model, interface(root) as web:
            point_at_the_model(web, model.url)
            done(web)
            done(web)
            assert heading(web) == "Next: Reproduce"
    return root


@pytest.fixture
def reproducing(machine_part, tmp_path, home) -> tuple[Path, Path]:
    shutil.copytree(machine_part.parent.parent, tmp_path / "work", symlinks=True)
    root = tmp_path / "work" / "outer" / "demo"
    return root, _upstream(root, tmp_path)
