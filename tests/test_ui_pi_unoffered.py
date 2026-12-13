# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Where there is no OS sandbox, pi is not offered at all.

The sandbox is the boundary of pi, and it exists on macOS only for now. These tests run on
every system: they make `babregen_slm.pi.sandbox` answer ``none``, as it does on Linux, and
check that the section of the page says why in one sentence, offers no form, and starts nothing.
"""

from __future__ import annotations

import fake_pi
import pytest
from ui_client import Client, running

from babregen_slm import pi
from babregen_slm.ui import coach_pages

pytestmark = pytest.mark.regen


@pytest.fixture
def web(sub, tmp_path, monkeypatch):
    exe = fake_pi.install(tmp_path / "bin", log=True)
    monkeypatch.setattr(pi, "find", lambda: str(exe))
    monkeypatch.setattr(pi, "sandbox", lambda: "none")
    monkeypatch.setattr(
        coach_pages,
        "local_model",
        lambda p: ("fake-model", "http://127.0.0.1:1234", None),
    )
    with running(sub) as server:
        who = Client(server)
        who.login()
        yield who


def test_without_a_sandbox_the_section_says_so_in_one_sentence_and_has_no_form(web):
    body = web.get("/coach").body
    assert "Let the coach propose changes" in body
    assert "need the sandbox of macOS for now" in body
    assert body.count("sandbox of macOS") == 1
    assert "/coach/propose" not in body and "Ask for a proposal" not in body
    assert "npm install" not in body  # no reason to install what could not be used


def test_without_a_sandbox_a_request_is_refused_and_nothing_is_started(web, tmp_path):
    reply = web.post("/coach/propose", {"request": "add a file"})
    assert reply.status == 409 and "sandbox of macOS" in reply.body
    assert [j for j in web.server.app.store.all() if j.kind == "pi"] == []
    assert web.server.app.pi is None or web.server.app.pi.session is None


def test_without_a_sandbox_no_start_line_and_no_session_exist(tmp_path, monkeypatch):
    monkeypatch.setattr(pi, "sandbox", lambda: "none")
    with pytest.raises(pi.Refused, match="sandbox of macOS"):
        pi.start_line(
            "/usr/bin/pi",
            tmp_path,
            "m",
            tmp_path / "p",
            "(version 1)\n(deny file-write*)\n",
        )
    with pytest.raises(pi.Refused):
        pi.Session.start(
            lambda *a: None,
            [pi.SANDBOX_EXEC, "-p", "(version 1)\n(deny file-write*)\n", "pi"],
            tmp_path,
            {},
            None,
            lambda p: None,
        )
