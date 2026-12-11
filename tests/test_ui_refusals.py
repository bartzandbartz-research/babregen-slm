# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: the helpers that build a page
(`babregen_slm.ui.html`, `babregen_slm.ui.web`) and what the server prints.
"""

from __future__ import annotations

import socket
import struct
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

import pytest
from ui_client import Client, running

from babregen_slm.ui import html
from babregen_slm.ui.project import plain


@pytest.fixture
def live(git_repo):
    with running(git_repo) as srv:
        yield srv


@pytest.fixture
def client(live):
    browser = Client(live)
    browser.login()
    return browser


# -- the editor link


@pytest.mark.parametrize(
    "name",
    [
        "plain.toml",
        "with space.toml",
        "hash#1.toml",
        "question?.toml",
        "percent%20.toml",
        "quote\"'.toml",
        "<b>&amp;.toml",
        "ümlaut-名前.toml",
        "semi;colon.toml",
        "plus+and&.toml",
    ],
)
def test_an_editor_link_names_the_file_whatever_its_name(tmp_path, name):
    """Sound: the address is quoted for a URL and escaped for HTML, and it leads back to
    the same absolute path."""
    path = tmp_path / "dir with space" / name
    made = html.editor_link(path, 12, text=name)
    href = made.split('href="')[1].split('"')[0]
    assert "<" not in href and '"' not in href and " " not in href
    import html as std

    address = urlsplit(std.unescape(href))
    assert address.scheme == "vscode" and address.netloc == "file"
    assert not address.query and not address.fragment
    assert unquote(address.path) == f"{path.resolve().as_posix()}:12"
    assert made.count("<a ") == 1 and made.endswith("</a>")


def test_an_editor_link_of_a_name_that_ends_like_a_line_number(tmp_path):
    """A remark, not a finding of weight: a file ``notes:7`` without a line gives the
    address ``.../notes:7``, which an editor reads as line 7 of ``notes``. No file of a
    project has such a name."""
    made = html.editor_link(tmp_path / "notes:7")
    assert made.split('href="')[1].split('"')[0].endswith("/notes:7")


# -- the link helper


@pytest.mark.parametrize(
    "href", ["/\t/evil.example/x", "/\n/evil.example/x", "/\r/e.example"]
)
def test_a_link_never_leaves_the_server_also_with_a_tab_in_it(href):
    """`html.link` shows as plain text what starts with ``//`` or ``/\\``. A browser drops
    tabs and line ends from an address before it reads it, so ``/<tab>/evil.example`` is
    ``//evil.example``: a link to another site. The addresses come from ``result.json``
    of a job (``next``), which the server wrote itself, so this needs a changed file
    below the git directory; the helper should refuse it all the same."""
    made = html.link(href, "t")
    assert "<a " not in made, made


# -- the pages of a refusal


def test_the_page_of_a_refusal_of_the_server_has_no_links_that_are_refused_too(live):
    """Without a session every page is the bare refusal, with the top bar: "Start",
    "Overview", "History", "Settings". Each of the four answers the same refusal. Right is a
    refusal without links that cannot work."""
    reply = Client(live).get("/overview")
    assert reply.status == 403
    assert 'href="/overview"' not in reply.body, "the refusal links what it refuses"


def test_plain_cuts_the_place_of_the_project_from_a_message(tmp_path):
    """Sound: `plain` shows a message of the engine without the path of this machine."""
    root = tmp_path / "p"
    root.mkdir()
    text = plain(f"{root}/regen/x.toml: bad; see {root}", root)
    assert text == "regen/x.toml: bad; see ."


def test_the_refusal_of_a_damaged_file_names_it_below_the_project(client, git_repo):
    """The text of a 500 for ``regen/ui.toml`` holds the absolute path of this machine;
    every other message of the interface goes through `plain` (see above) and names the
    file below the project."""
    (git_repo / "regen" / "ui.toml").write_text("format = 1\nzzz = 1\n")
    reply = client.get("/overview")
    assert str(git_repo.resolve()) not in reply.body and str(git_repo) not in reply.body


# -- what the server prints


def reset_after(request: bytes, port: int) -> None:
    """Send `request` and reset the connection at once, as a browser does that leaves a
    page while it loads."""
    raw = socket.create_connection(("127.0.0.1", port), timeout=5)
    raw.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    raw.sendall(request)
    raw.close()


def test_a_connection_that_the_browser_drops_prints_no_traceback(live, client, capsys):
    """The server prints nothing about a request ("the launch address holds the token").
    A connection that is reset before the answer is written ends in a traceback on the
    terminal ("Exception occurred during processing of request"), twice for one
    request: the page that reloads itself every three seconds while a job runs, a tab
    that is closed, a click on the next link. Right is silence."""
    request = (
        f"GET /overview HTTP/1.1\r\nHost: {live.host}\r\nCookie: {client.cookie}\r\n\r\n"
    ).encode()
    for _ in range(20):
        reset_after(request, live.port)
    time.sleep(1.0)
    assert client.get("/overview").status == 200  # the server goes on
    printed = capsys.readouterr().err
    assert "Traceback" not in printed, printed[-900:]


def test_a_browser_that_closes_politely_prints_nothing(live, client, capsys):
    """Sound: a connection that is closed after the first byte of the answer prints
    nothing."""
    request = (
        f"GET /overview HTTP/1.1\r\nHost: {live.host}\r\nCookie: {client.cookie}\r\n\r\n"
    ).encode()
    for _ in range(20):
        raw = socket.create_connection(("127.0.0.1", live.port), timeout=5)
        raw.sendall(request)
        raw.recv(1)  # the answer has begun
        raw.close()
    time.sleep(1.0)
    assert client.get("/overview").status == 200
    assert "Traceback" not in capsys.readouterr().err


def test_the_launch_file_is_private_and_gone_after_its_use(git_repo, monkeypatch):
    """Sound: the file with the token is readable by the user only and is deleted on the
    first use and when the server stops."""
    import stat
    import threading
    import webbrowser

    from babregen_slm import ui
    from babregen_slm.ui.project import Project

    monkeypatch.setattr(webbrowser, "open", lambda url: True)
    launch = Project.open(git_repo).state_dir / "launch.html"
    seen: dict[str, object] = {}

    def ready(server):
        seen["mode"] = stat.S_IMODE(launch.stat().st_mode)
        Client(server)  # no request: the token stays unused
        threading.Thread(target=server.shutdown).start()

    ui.serve(git_repo, 0, True, ready=ready)
    assert seen["mode"] == 0o600
    assert not launch.exists()
    assert not Path(str(launch) + ".tmp").exists()
