# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The server over a real socket: every rule of section 6 of ADR 0002, "The server"."""

from __future__ import annotations

import http.client
import socket
from urllib.parse import urlsplit

import pytest
from babregen._tools import ConfigurationError
from ui_client import Client, running

from babregen_slm.ui import html, server
from babregen_slm.ui.config import DEFAULT_ENDPOINT
from babregen_slm.ui.project import Project

POLICY_PARTS = [
    "default-src 'none'",
    "frame-ancestors 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "style-src 'self'",
    "script-src 'self'",
]


@pytest.fixture
def live(git_repo):
    with running(git_repo) as srv:
        yield srv


@pytest.fixture
def client(live):
    browser = Client(live)
    browser.login()
    return browser


def assert_hardened(reply):
    policy = reply.headers["content-security-policy"]
    for part in POLICY_PARTS:
        assert part in policy
    assert reply.headers["x-content-type-options"] == "nosniff"
    assert reply.headers["cache-control"] == "no-store"
    assert not [h for h in reply.headers if h.startswith("access-control-")]


# -- binding, launch token and session


def test_the_server_listens_on_the_loopback_address_only(live):
    assert live.server_address[0] == "127.0.0.1"
    assert live.host == f"127.0.0.1:{live.port}"


def test_a_taken_port_is_an_error_and_no_other_port_is_chosen(git_repo):
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        with pytest.raises(ConfigurationError, match=f"port {port} .* not available"):
            server.create_server(Project.open(git_repo), port)
    # the refused server gave its lock up again
    server.create_server(Project.open(git_repo), 0).server_close()


def test_the_launch_token_is_valid_once_and_sets_the_session_cookie(live):
    browser = Client(live)
    reply = browser.login()
    assert reply.headers["location"] == "/"
    cookie = reply.headers["set-cookie"]
    assert cookie.startswith(f"babregen-ui-{live.port}=")
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    assert live.launch_url is None
    assert browser.get("/").status == 200
    again = Client(live).get("/launch?token=" + "x" * 43, cookie=False)
    assert again.status == 403 and "set-cookie" not in again.headers
    assert_hardened(again)


def test_a_used_launch_token_is_refused(live):
    path = urlsplit(live.launch_url)
    address = f"{path.path}?{path.query}"
    first = Client(live).get(address, cookie=False)
    second = Client(live).get(address, cookie=False)
    assert (first.status, second.status) == (303, 403)
    assert "set-cookie" not in second.headers


@pytest.mark.parametrize(
    "query", ["", "?token=", "?token=wrong", "?token=%C3%A9", "?other=1"]
)
def test_a_wrong_launch_token_does_not_spend_the_right_one(live, query):
    assert Client(live).get("/launch" + query, cookie=False).status == 403
    assert live.launch_url is not None
    Client(live).login()


def test_no_page_is_served_without_a_session(live):
    anonymous = Client(live)
    for path in ("/", "/jobs", "/study", "/static/ui.js"):
        reply = anonymous.get(path)
        assert reply.status == 403, path
        assert_hardened(reply)


def test_a_forged_cookie_is_refused(live):
    forged = Client(live)
    forged.cookie = f"babregen-ui-{live.port}=forged"
    assert forged.get("/").status == 403


def test_the_cookie_of_another_port_does_not_count(live, client):
    other = Client(live)
    other.cookie = client.cookie.replace(f"-{live.port}=", f"-{live.port + 1}=")
    assert other.get("/").status == 403


# -- Host


@pytest.mark.parametrize(
    "host",
    ["evil.example", "localhost", "127.0.0.1", "127.0.0.1:1", "127.0.0.1:%PORT%x"],
)
def test_a_wrong_host_is_refused_also_with_a_session(live, client, host):
    reply = client.get("/", headers={"Host": host.replace("%PORT%", str(live.port))})
    assert reply.status == 400
    assert_hardened(reply)


def test_a_wrong_host_is_refused_on_the_launch_address_too(live):
    path = urlsplit(live.launch_url)
    reply = Client(live).get(
        f"{path.path}?{path.query}", headers={"Host": "evil.example"}, cookie=False
    )
    assert reply.status == 400
    assert live.launch_url is not None


def test_a_request_without_a_host_header_is_refused(live, client):
    with socket.create_connection(("127.0.0.1", live.port), timeout=5) as raw:
        raw.sendall(f"GET / HTTP/1.0\r\nCookie: {client.cookie}\r\n\r\n".encode())
        answer = raw.recv(65536).decode()
    assert answer.startswith("HTTP/1.0 400")


# -- Origin and token


def test_a_post_needs_the_own_origin(client):
    reply = client.post("/project", {"protocol": "regen-protocol"}, origin=False)
    assert reply.status == 403
    foreign = client.post(
        "/settings",
        {"protocol": "regen-protocol"},
        headers={"Origin": "http://evil.example"},
    )
    assert foreign.status == 403
    null = client.post(
        "/project", {"protocol": "regen-protocol"}, headers={"Origin": "null"}
    )
    assert null.status == 403
    assert_hardened(reply) and assert_hardened(foreign)


def test_a_post_needs_the_token_of_its_session(client, live):
    assert (
        client.post("/project", {"protocol": "regen-protocol"}, token=False).status
        == 403
    )
    assert (
        client.post(
            "/project", {"protocol": "regen-protocol", "token": "0" * 64}
        ).status
        == 403
    )
    assert (
        client.post(
            "/project", {"protocol": "regen-protocol", "token": "\u00e9"}
        ).status
        == 403
    )
    other = Client(live)  # no session: its own token cannot exist
    assert (
        other.post(
            "/project", {"protocol": "regen-protocol", "token": client.token()}
        ).status
        == 403
    )
    assert client.post("/project", {"protocol": "regen-protocol"}).status == 303


def test_a_post_needs_a_session_before_anything_else(live):
    reply = Client(live).post(
        "/project", {"protocol": "regen-protocol", "token": "x"}, cookie=False
    )
    assert reply.status == 403


def test_a_get_never_changes_anything(client, git_repo):
    client.get("/project")  # a route for POST only
    assert not (git_repo / "regen" / "ui.toml").exists()


# -- the route table


def test_an_unknown_path_is_404_and_a_wrong_method_is_405(client):
    assert client.get("/nope").status == 404
    reply = client.get("/project")
    assert reply.status == 405 and reply.headers["allow"] == "POST"
    assert client.post("/", {}).status == 405
    assert client.post("/nope", {}).status == 404


@pytest.mark.parametrize(
    "path",
    [
        "/../etc/passwd",
        "/static/../../pyproject.toml",
        "/static/%2e%2e/pyproject.toml",
        "/%2e%2e/%2e%2e/etc/passwd",
        "/jobs/../../x",
        "/jobs/%2e%2e",
        "/static/style.css/..",
        "/src/babregen/ui/server.py",
        "/pyproject.toml",
        "//etc/passwd",
        "/static/",
        "/jobs/",
    ],
)
def test_no_path_is_mapped_to_the_disk(client, path):
    reply = client.get(path)
    assert reply.status == 404, path
    assert "babregen" not in reply.body.lower() or "no such page" in reply.body.lower()
    assert "[project]" not in reply.body
    assert_hardened(reply)


def test_a_path_with_control_characters_or_non_ascii_is_refused(client, live):
    with socket.create_connection(("127.0.0.1", live.port), timeout=5) as raw:
        raw.sendall(
            f"GET /\x01 HTTP/1.0\r\nHost: {live.host}\r\nCookie: {client.cookie}\r\n\r\n".encode()
        )
        assert raw.recv(65536).decode().startswith("HTTP/1.0 400")
    reply = client.get("/%C3%A4")
    assert reply.status == 404


def test_other_methods_are_not_implemented_and_allow_no_origin(live, client):
    connection = http.client.HTTPConnection("127.0.0.1", live.port, timeout=5)
    connection.request(
        "OPTIONS",
        "/",
        headers={"Cookie": client.cookie, "Origin": "http://evil.example"},
    )
    answer = connection.getresponse()
    headers = {k.lower(): v for k, v in answer.getheaders()}
    assert answer.status == 501
    assert "content-security-policy" in headers
    assert not [h for h in headers if h.startswith("access-control-")]
    connection.close()


# -- policy header on every response


def test_every_response_carries_the_policy(client, live):
    start = client.get("/")
    replies = [
        start,
        client.get("/"),
        client.get("/jobs"),
        client.get("/study"),
        client.get("/static/style.css"),
        client.get("/static/ui.js"),
        client.get("/nope"),
        client.get("/jobs/20260101T000000Z-abcdef"),
        client.post("/project", {"protocol": "nope"}),
        client.post("/project", {"protocol": "regen-protocol"}),
        Client(live).get("/"),
    ]
    assert sorted({r.status for r in replies}) == [200, 303, 400, 403, 404]
    for reply in replies:
        assert_hardened(reply)


def test_the_content_types_are_fixed(client):
    assert client.get("/").headers["content-type"] == "text/html; charset=utf-8"
    assert (
        client.get("/static/style.css").headers["content-type"].startswith("text/css")
    )
    assert (
        client.get("/static/ui.js")
        .headers["content-type"]
        .startswith("text/javascript")
    )


def test_the_pages_carry_no_inline_script_style_or_foreign_resource(client):
    for path in ("/", "/jobs", "/study"):
        body = client.get(path).body
        assert "<style" not in body and ' style="' not in body
        assert "onclick" not in body and "javascript:" not in body
        assert body.count("<script") == 1 and '<script src="/static/ui.js">' in body
        # a page may name the address of the model server of this machine as text
        text = body.replace("http://www.w3.org", "").replace(DEFAULT_ENDPOINT, "")
        assert "http://" not in text or "vscode" in body


def test_the_script_never_touches_the_stored_answers_of_a_review_page():
    source = html.SCRIPT
    for word in (
        "localStorage",
        "sessionStorage",
        "babregen-review",
        "indexedDB",
        "fetch",
        "XMLHttpRequest",
    ):
        assert word not in source


# -- size and time limits


def test_a_body_larger_than_the_limit_is_refused(client):
    big = b"token=x&pad=" + b"a" * (server.MAX_BODY + 1000)
    reply = client.post("/project", body=big)
    assert reply.status == 413
    assert_hardened(reply)
    assert client.get("/").status == 200


def test_a_declared_size_over_the_limit_is_refused_without_the_body(client, live):
    reply = client.post(
        "/project",
        body=b"",
        headers={"Content-Length": str(server.MAX_BODY + 1)},
    )
    assert reply.status == 413


def test_a_body_without_a_length_or_with_chunks_is_refused(live, client):
    for extra in ("", "Transfer-Encoding: chunked\r\n"):
        with socket.create_connection(("127.0.0.1", live.port), timeout=5) as raw:
            raw.sendall(
                (
                    f"POST /project HTTP/1.0\r\nHost: {live.host}\r\nOrigin: {live.origin}\r\n"
                    f"Cookie: {client.cookie}\r\nContent-Type: application/x-www-form-urlencoded\r\n"
                    f"{extra}\r\n"
                ).encode()
            )
            assert raw.recv(65536).decode().startswith("HTTP/1.0 411")


def test_only_a_form_is_accepted(client):
    reply = client.post(
        "/project",
        body=b'{"token": "x"}',
        headers={"Content-Type": "application/json"},
    )
    assert reply.status == 415


def test_a_body_that_is_not_utf8_is_refused(client):
    assert client.post("/project", body=b"token=%ff&a=\xff\xfe").status == 400


def test_a_silent_connection_is_closed_after_the_time_limit(live, monkeypatch, client):
    monkeypatch.setattr(server.Handler, "timeout", 0.3)
    with socket.create_connection(("127.0.0.1", live.port), timeout=5) as raw:
        raw.sendall(b"POST /project HTTP/1.0\r\n")  # never finishes
        assert raw.recv(65536) == b""  # the server closed the connection
    assert client.get("/").status == 200  # and keeps serving


def test_a_slow_body_gets_408(live, client, monkeypatch):
    monkeypatch.setattr(server.Handler, "timeout", 0.3)
    with socket.create_connection(("127.0.0.1", live.port), timeout=5) as raw:
        raw.sendall(
            (
                f"POST /project HTTP/1.0\r\nHost: {live.host}\r\nOrigin: {live.origin}\r\n"
                f"Cookie: {client.cookie}\r\nContent-Type: application/x-www-form-urlencoded\r\n"
                "Content-Length: 50\r\n\r\ntoken="
            ).encode()
        )
        assert raw.recv(65536).decode().startswith("HTTP/1.0 408")


def test_the_server_prints_no_request(live, client, capsys):
    client.get("/")
    client.get("/nope")
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_a_crash_of_a_page_is_a_500_and_the_server_goes_on(
    live, client, monkeypatch, capsys
):
    def boom(request):
        raise RuntimeError("secret detail")

    from babregen_slm.ui import routes, web

    at = next(i for i, r in enumerate(routes.ROUTES) if r.pattern.pattern == "/jobs")
    route = routes.ROUTES[at]
    monkeypatch.setattr(
        routes,
        "ROUTES",
        (
            *routes.ROUTES[:at],
            web.Route("GET", route.pattern, boom),
            *routes.ROUTES[at + 1 :],
        ),
    )
    reply = client.get("/jobs")
    assert reply.status == 500
    assert "secret detail" not in reply.body and "RuntimeError" in reply.body
    assert_hardened(reply)
    assert client.get("/").status == 200
    assert "secret detail" in capsys.readouterr().err


# -- one deadline for the whole request


def dribble(live, client, head: bytes, pieces: bytes, gap: float, patience: float):
    """Send `head`, then `pieces` a byte at a time every `gap` seconds; return the seconds
    until the server ended the connection, or None if it did not within `patience`."""
    import time

    began = time.monotonic()
    with socket.create_connection(("127.0.0.1", live.port), timeout=5) as raw:
        raw.sendall(head)
        for byte in pieces:
            time.sleep(gap)
            try:
                raw.sendall(bytes([byte]))
                raw.settimeout(0.01)
                try:
                    raw.recv(65536)  # a refusal or the end of the connection
                    return time.monotonic() - began
                except TimeoutError:
                    pass
            except (BrokenPipeError, ConnectionResetError):
                return time.monotonic() - began
            if time.monotonic() - began > patience:
                return None
    return None


def test_a_client_that_sends_headers_slowly_is_cut_off_by_the_deadline_of_the_request(
    live, client, monkeypatch
):
    monkeypatch.setattr(
        server.Handler, "timeout", 1.0
    )  # each pause below stays under it
    head = f"GET / HTTP/1.0\r\nHost: {live.host}\r\nCookie: {client.cookie}\r\nX-Pad: ".encode()
    ended = dribble(live, client, head, b"a" * 40, 0.3, 6)
    assert ended is not None and ended < 2.5  # not 40 * 0.3 = 12 seconds
    assert client.get("/").status == 200  # and the server goes on


def test_a_client_that_sends_the_body_slowly_is_cut_off_by_the_deadline_of_the_request(
    live, client, monkeypatch
):
    monkeypatch.setattr(server.Handler, "timeout", 1.0)
    head = (
        f"POST /project HTTP/1.0\r\nHost: {live.host}\r\nOrigin: {live.origin}\r\n"
        f"Cookie: {client.cookie}\r\nContent-Type: application/x-www-form-urlencoded\r\n"
        "Content-Length: 60\r\n\r\n"
    ).encode()
    ended = dribble(live, client, head, b"a" * 60, 0.3, 6)
    assert ended is not None and ended < 2.5
    assert client.get("/").status == 200
