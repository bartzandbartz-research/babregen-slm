# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The launch, the session, the lock and the port of the interface.

These tests come from the deep check of the browser path of 2026-12-05. They pin the way
into the interface: the launch from the launch file, a restart right after a stop, a
browser without the cookie while the server runs, and what the refusals say.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from urllib.parse import urlsplit

import pytest
from babregen import studyplan
from babregen._tools import ConfigurationError
from machine_file import write_machine
from ui_client import Client, running

from babregen_slm.cli import main as slm_main
from babregen_slm.ui import config, server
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


def launch_address(srv) -> str:
    parts = urlsplit(srv.launch_url)
    return f"{parts.path}?{parts.query}"


def test_an_unknown_address_keeps_the_header_and_leads_back_to_the_study(
    client, git_repo
):
    """A dead link ended on a page without the name of the project and without a way to
    the study (study of 2026-12-23)."""
    studyplan.write_ui(git_repo, studyplan.UiConfig(study="study"))
    reply = client.get("/update-seed1-try1/update-2.py")
    assert reply.status == 404 and "There is no such page." in reply.body
    assert f"babregen &middot; {git_repo.name}</strong>" in reply.body
    for address in ("/", "/study", "/jobs"):
        assert f'href="{address}"' in reply.body
    assert 'back to the <a href="/study">study</a>' in reply.body


# -- the first page after the launch file, in a browser that follows the rules


def test_the_launch_does_not_depend_on_a_strict_cookie_in_a_redirect(live):
    """The launch file is a ``file://`` page that forwards to ``/launch``. For a browser
    this is a navigation from another site, and so is the request that follows the 303.
    A cookie with ``SameSite=Strict`` is not sent with it (seen in Chrome 159: ``GET /``
    without the cookie, 403 "No session"). Right is a launch that works in this chain: a
    200 page that forwards by itself, or a cookie with ``SameSite=Lax``."""
    reply = Client(live).get(launch_address(live), cookie=False)
    cookie = reply.headers["set-cookie"]
    redirected = reply.status in (301, 302, 303, 307, 308)
    assert not (redirected and "SameSite=Strict" in cookie), (
        "the launch answers with a redirect and a Strict cookie: the browser follows "
        "the redirect without the cookie and shows 403"
    )
    assert "SameSite=Lax" in cookie and "HttpOnly" in cookie


# -- a restart right after a stop


def test_a_restart_right_after_a_stop_gets_the_port_again(git_repo):
    """Stop the server after it served one request and start it again at once, as a
    person does who was told "Start babregen-slm start again". The port is free: nothing
    listens. Right is a server; found is "port ... is not available (Address already in
    use). Stop what uses it", for as long as the closed connection waits in the system
    (30 s on macOS, 60 s on Linux)."""
    with running(git_repo) as first:
        port = first.port
        browser = Client(first)
        browser.login()
        assert browser.get("/").status == 200
    again = server.create_server(Project.open(git_repo), port)
    again.server_close()


def test_a_restart_gets_the_port_again_if_no_request_was_served(git_repo):
    """The control of the test above: without a served request the port is free at once."""
    with running(git_repo) as first:
        port = first.port
    server.create_server(Project.open(git_repo), port).server_close()


def test_two_servers_never_share_a_port(git_repo, tmp_path):
    """What ``allow_reuse_address = False`` wants to keep, and what must stay true after a
    fix of the restart: a port on which a server listens is refused."""
    with running(git_repo) as first:
        import socket

        with socket.socket() as second:
            second.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with pytest.raises(OSError):
                second.bind(("127.0.0.1", first.port))


# -- the launch address again, with a session


def test_the_used_launch_address_leads_a_browser_with_a_session_to_the_start_page(live):
    """A reload of the launch address, or the back button to it, in the browser that
    holds the session. Right is the start page (the session is valid). Found is 403 with
    "Start babregen-slm start again for a new one", which stops the long job for nothing.
    """
    address = launch_address(live)
    browser = Client(live)
    browser.login()
    reply = browser.get(address)
    assert reply.status in (200, 303), reply.body
    assert "Start babregen-slm start again" not in reply.body


# -- a browser without the cookie while the server runs


def test_the_refusal_without_a_session_names_a_way_that_still_exists(live, client):
    """The token was used, and this browser has no cookie (it was quit, or it is a second
    browser). The launch file is deleted on its first use and the token is valid once, so
    the refusal names what works now: a second ``babregen-slm start``."""
    assert live.launch_url is None
    reply = Client(live).get("/")
    assert reply.status == 403
    assert "launch file" not in reply.body, reply.body
    assert "babregen-slm start" in reply.body and "keeps running" in reply.body


def test_a_session_can_be_had_again_without_stopping_the_server(live, client):
    """A new launch address is valid once and gives a second browser its session. The
    first session stays valid, and the address before it is worth nothing."""
    assert live.launch_url is None
    unused = urlsplit(live.renew_launch())
    fresh = urlsplit(live.renew_launch())
    second = Client(live)
    stale = second.get(f"{unused.path}?{unused.query}", cookie=False)
    assert stale.status == 403
    reply = second.get(f"{fresh.path}?{fresh.query}", cookie=False)
    assert reply.status == 303
    second.cookie = reply.headers["set-cookie"].split(";")[0]
    assert second.get("/").status == 200
    assert client.get("/").status == 200
    assert Client(live).get(f"{fresh.path}?{fresh.query}", cookie=False).status == 403


def test_the_session_cookie_outlives_the_browser(live):
    """A long step runs for hours. A cookie without ``Max-Age`` or ``Expires`` is dropped
    when the browser quits (Safari always, Chrome and Firefox unless they restore the
    session)."""
    reply = Client(live).get(launch_address(live), cookie=False)
    cookie = reply.headers["set-cookie"].lower()
    assert "max-age" in cookie or "expires" in cookie, cookie


def test_a_second_tab_and_the_back_button_use_the_same_form_token(client):
    """Sound: the form token belongs to the session, not to a page, so a form of an older
    page or of another tab is still accepted."""
    first = client.token()
    client.get("/")
    assert client.token() == first
    reply = client.post("/project", {"token": first, "protocol": "regen-protocol"})
    assert reply.status == 303


def test_an_old_cookie_after_a_restart_is_refused_in_words(git_repo):
    """Sound, with a remark: the cookie of a server that was stopped is refused by the
    next one, and the text names the launch address, which exists again."""
    with running(git_repo) as first:
        old = Client(first)
        old.login()
        port, cookie = first.port, old.cookie
    # another port: the test of the restart above shows why the same one is not free
    with running(git_repo) as second:
        stale = Client(second)
        stale.cookie = cookie.replace(f"-{port}=", f"-{second.port}=")
        reply = stale.get("/")
        assert reply.status == 403 and "has no session" in reply.body
        assert second.launch_url is not None


def test_the_post_of_an_old_tab_after_a_restart_says_how_to_go_on(git_repo):
    """A form that was filled before the restart is sent after it. The refusal says that
    the typed values are not saved."""
    with running(git_repo) as second:
        stale = Client(second)
        stale.cookie = f"babregen-ui-{second.port}=old"
        reply = stale.post("/project", {"token": "old", "protocol": "regen-protocol"})
        assert reply.status == 403
        assert "has no session" in reply.body and "not saved" in reply.body


# -- the lock of a project


def test_a_second_server_of_the_project_says_how_to_reach_the_first(git_repo):
    """A second ``babregen-slm start`` for the project names the address of the first. Opened
    in a browser without the cookie, that address answers 403; the message does not say
    that only the browser of the first start gets in, nor which process to stop."""
    with running(git_repo) as first:
        Client(first).login()
        with pytest.raises(ConfigurationError) as caught:
            server.create_server(Project.open(git_repo), 0)
        text = str(caught.value)
        assert first.origin in text
        lock = (Project.open(git_repo).state_dir / "server.lock").read_text().split()
        assert lock[1] == str(os.getpid())
        assert lock[1] in text, "the process id is in the lock file but not in the text"


def test_a_killed_server_leaves_a_lock_that_the_next_start_takes(git_repo):
    """Sound: after ``kill -9`` the lock file stays, nobody holds it, the next start takes
    it."""
    code = "\n".join(
        [
            "import time",
            "from pathlib import Path",
            "from babregen_slm.ui.project import Project",
            "from babregen_slm.ui.server import create_server",
            f"s = create_server(Project.open(Path({str(git_repo)!r})), 0)",
            "print(s.port, flush=True)",
            "time.sleep(60)",
        ]
    )
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
    try:
        assert child.stdout is not None
        child.stdout.readline()
        with pytest.raises(ConfigurationError, match="already runs"):
            server.create_server(Project.open(git_repo), 0)
        os.kill(child.pid, signal.SIGKILL)
        child.wait(10)
    finally:
        if child.poll() is None:
            child.kill()
    lock = Project.open(git_repo).state_dir / "server.lock"
    assert lock.is_file()
    server.create_server(Project.open(git_repo), 0).server_close()


# -- the port of this run and the port of machine.toml


def test_a_port_that_differs_from_machine_toml_is_named(git_repo, capsys):
    """``--port`` against ``machine.toml``: the answers of a begun review page are kept by
    the browser for the address with the port of machine.toml. Right is one line that
    says so; found is nothing."""
    write_machine(Project.open(git_repo).state_dir, config.MachineConfig(9002))
    assert (
        slm_main(["--root", str(git_repo), "start", "--check", "--port", "9001"]) == 0
    )
    said = capsys.readouterr()
    assert "9001" in said.out
    assert "9002" in said.out + said.err, "nothing names the port of machine.toml"


def test_a_taken_port_message_warns_before_it_offers_another_port(git_repo):
    """The message of a taken port offers ``--port``. It is the one place where a person
    in the middle of a review page meets the choice, and it does not say that another
    port hides the answers that were begun. (Known finding 10: nor does it say how to
    find what uses the port.)"""
    import socket

    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        with pytest.raises(ConfigurationError) as caught:
            server.create_server(Project.open(git_repo), holder.getsockname()[1])
    text = str(caught.value)
    assert "--port" in text
    assert "review" in text or "answers" in text, text


def test_a_wrong_form_token_says_to_go_back_not_to_reload(client):
    """A form of a tab that was loaded from the server before its restart carries the
    token of the old session. The refusal says "Reload the page". The page that the
    browser shows then is the answer to the POST: a reload sends the same form with the
    same token again. Right is "go back, reload the form and send it again"."""
    reply = client.post("/project", {"token": "0" * 64, "protocol": "regen-protocol"})
    assert reply.status == 403
    text = reply.body.split('<p class="error">')[1].split("</p>")[0]
    assert "back" in text.lower(), text


SUBMIT = "/review/gate-0123456789/gate.html"
FORM = {"answers": "x", "page_sha256": "0" * 64}


@pytest.mark.parametrize(
    ("what", "kw", "status"),
    [
        ("cookie and own origin", {}, "past the gate"),
        ("no session", {"cookie": False}, 403),
        ("no origin", {"origin": False}, 403),
        ("another origin", {"headers": {"Origin": "http://evil.example"}}, 403),
        ("another site", {"headers": {"Sec-Fetch-Site": "cross-site"}}, 403),
        ("the same site only", {"headers": {"Sec-Fetch-Site": "same-site"}}, 403),
        (
            "a browser that says same-origin",
            {"headers": {"Sec-Fetch-Site": "same-origin"}},
            "past the gate",
        ),
    ],
)
def test_the_form_of_a_review_page_needs_the_cookie_and_the_own_origin_and_no_token(
    client, what, kw, status
):
    """The page of a review is served byte for byte and cannot carry the token of the session,
    so its form is guarded by the cookie and the origin alone. A request that passes the gate
    reaches the page function (here: no such directory, which is a 400 or 404, never a 403 for
    the token); every other refusal is a 403."""
    reply = client.post(SUBMIT, FORM, token=False, **kw)
    if status == "past the gate":
        assert reply.status in (400, 404), (what, reply.status)
    else:
        assert reply.status == status, (what, reply.status)


def test_every_other_post_still_needs_the_form_token(client):
    """Only the form of a review page goes without the token: the same request to another
    address of the review routes is refused for the token."""
    for path in (
        "/review/gate-0123456789/page",
        "/review/gate-0123456789/commit",
        "/review/gate-0123456789/push",
        "/project",
    ):
        reply = client.post(path, FORM, token=False)
        assert reply.status == 403, (path, reply.status)
    assert "form token" in client.post("/project", {}, token=False).body


@pytest.mark.parametrize("site", ["cross-site", "same-site", "none"])
def test_a_post_with_a_valid_token_from_another_site_is_refused(client, site):
    """Every POST with cookie, own origin and token is refused if the browser says that it
    does not come from this origin; a request without the header (an older client) stays
    allowed."""
    token = client.token()
    fields = {"token": token, "protocol": "regen-protocol"}
    reply = client.post("/project", fields, headers={"Sec-Fetch-Site": site})
    assert reply.status == 403, (site, reply.status)
    assert client.post("/project", fields).status == 303
    same = client.post("/project", fields, headers={"Sec-Fetch-Site": "same-origin"})
    assert same.status == 303
