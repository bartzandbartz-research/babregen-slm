# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: the parser of the upload, with
bodies in the shape that browsers send them (the encoding of the HTML standard: in a file
name only ``"``, CR and LF are escaped, as ``%22``, ``%0D`` and ``%0A``; everything else is
sent as UTF-8 as it is).
"""

from __future__ import annotations

import os

import pytest
from ui_client import Client, running

from babregen_slm.ui import multipart

CHROME = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
FIREFOX = "----geckoformboundary3f2a1b0c9d8e7f6a5b4c3d2e1f0a9b8c"
FIREFOX_OLD = "---------------------------735323031399963166993862150"
TOKEN = "ab" * 32


def body(
    boundary: str,
    data: bytes,
    filename: str = "gate-answers-1a2b3c4d.toml",
    kind: str = "application/octet-stream",
    token_first: bool = True,
) -> bytes:
    token = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="token"\r\n\r\n{TOKEN}\r\n'
    ).encode()
    answers = (
        (
            f"--{boundary}\r\nContent-Disposition: form-data; "
            f'name="answers"; filename="{filename}"\r\nContent-Type: {kind}\r\n\r\n'
        ).encode()
        + data
        + b"\r\n"
    )
    parts = token + answers if token_first else answers + token
    return parts + f"--{boundary}--\r\n".encode()


def kind_of(boundary: str) -> str:
    return f"multipart/form-data; boundary={boundary}"


TOML = b'format = 1\npage_sha256 = "' + b"ab" * 32 + b'"\n\n[[answer]]\nid = "M003"\n'

CONTENTS = {
    "toml": TOML,
    "no newline at the end": TOML.rstrip(b"\n"),
    "crlf lines": TOML.replace(b"\n", b"\r\n"),
    "ends with crlf crlf": TOML + b"\r\n\r\n",
    "ends with cr": TOML + b"\r",
    "one byte": b"x",
    "nul bytes": b"\x00\x01\x02" + TOML + b"\x00",
    "not utf-8": "Begründung = 'ä'\n".encode("latin-1"),
    "utf-8 with bom": b"\xef\xbb\xbf" + TOML,
    "two dashes and the boundary without a line end before": b"x--" + CHROME.encode(),
    "a line of dashes": b"a\r\n--\r\n----\r\nb",
    "another boundary inside": b"a\r\n--AaB03x\r\nb\r\n--AaB03x--\r\n",
    "a header block inside": b'Content-Disposition: form-data; name="token"\r\n\r\nzz',
    "every byte": bytes(range(256)) * 4,
    "random, near the limit": os.urandom(multipart.MAX_UPLOAD - 600),
}


@pytest.mark.parametrize("name", list(CONTENTS))
@pytest.mark.parametrize("boundary", [CHROME, FIREFOX, FIREFOX_OLD])
def test_the_bytes_of_the_file_come_out_as_they_went_in(name, boundary):
    """Sound: whatever the file holds, the parser returns exactly its bytes."""
    data = CONTENTS[name]
    got = multipart.parse(body(boundary, data), kind_of(boundary))
    assert got.data == data
    assert got.token == TOKEN


def test_the_order_of_the_two_parts_does_not_matter():
    """Sound: a form whose file field comes before the token is read the same way."""
    got = multipart.parse(body(CHROME, TOML, token_first=False), kind_of(CHROME))
    assert got.data == TOML and got.token == TOKEN


@pytest.mark.parametrize(
    "filename",
    [
        "gate-answers-1a2b3c4d.toml",
        "gate-answers-1a2b3c4d (1).toml",  # the second download of the same page
        "gate-answers-1a2b3c4d copy.toml",
        "Antworten für das Gate – ö.toml",
        "名前.toml",
        "a%22b.toml",  # a double quote, as browsers send it
        "a%0D%0Ab.toml",
        "semi;colon=1.toml",
        "'single'.toml",
        "-rf.toml",
        "..toml",
        "x" * 250 + ".toml",  # 255 bytes, the longest name of APFS and ext4
        "ä" * 122 + ".toml",  # 249 bytes
    ],
)
def test_a_file_name_that_a_browser_can_send_is_accepted(filename):
    """Sound: the name of the file is not used, and these names are accepted."""
    got = multipart.parse(body(CHROME, TOML, filename), kind_of(CHROME))
    assert got.data == TOML


def test_a_file_name_with_a_backslash_is_accepted_or_refused_in_words():
    """A file ``a\\b.toml`` (a legal name on macOS and Linux) is sent by a browser with
    the backslash as it is. The parser refuses it with "A part of the upload is not a
    form-data field.", which names neither the file name nor the backslash. The name is
    never used, so right is to accept it; or to say "rename the file"."""
    try:
        got = multipart.parse(body(CHROME, TOML, "a\\b.toml"), kind_of(CHROME))
    except ValueError as exc:
        assert "name" in str(exc).lower() and "form-data field" not in str(exc), exc
    else:
        assert got.data == TOML


@pytest.mark.parametrize(
    "kind",
    [
        "application/octet-stream",  # Chrome and Safari for .toml
        "application/toml",
        "text/plain",
        "text/x-toml; charset=utf-8",
        "application/vnd.oasis.opendocument.text",
    ],
)
def test_the_content_type_that_a_browser_guesses_is_accepted(kind):
    """Sound."""
    assert multipart.parse(body(CHROME, TOML, kind=kind), kind_of(CHROME)).data == TOML


def test_no_file_chosen_is_said_so():
    """Sound: a browser sends an empty name and no bytes if the chooser is empty."""
    with pytest.raises(ValueError, match="No file was chosen"):
        multipart.parse(body(CHROME, b"", filename=""), kind_of(CHROME))


def test_a_file_at_the_limit_and_one_over_it():
    """Sound: the limit counts the body. One byte more is refused with the number."""
    room = multipart.MAX_UPLOAD - len(body(CHROME, b""))
    assert len(multipart.parse(body(CHROME, b"x" * room), kind_of(CHROME)).data) == room
    with pytest.raises(ValueError, match="larger than 1048576 bytes"):
        multipart.parse(body(CHROME, b"x" * (room + 1)), kind_of(CHROME))


# -- over the socket


@pytest.fixture
def web(git_repo):
    with running(git_repo) as srv:
        browser = Client(srv)
        browser.login()
        yield browser


WHERE = "/review/gate-0123456789/intake"


def test_a_refused_upload_says_how_to_go_on(web):
    """A file over the limit, or a body that the parser refuses: the answer is the bare
    page of the server (title "413" or "400", one sentence). It does not say that nothing
    was taken in, and it has no way back to the page of the review directory; the links
    of its top bar lead to the start page. Every other refusal of the interface says
    "Nothing was changed" and links the overview (`web.problem`)."""
    big = body(CHROME, b"x" * multipart.MAX_UPLOAD)
    reply = web.upload(WHERE, big, content_type=kind_of(CHROME))
    assert reply.status == 413
    assert "larger than 1048576 bytes" in reply.body
    assert "Nothing was" in reply.body or "/review/" in reply.body, reply.body[-300:]


def test_an_upload_with_the_token_of_another_session_is_refused_in_words(web):
    """Sound: the token is checked after the body is read, and the text says to reload."""
    reply = web.upload(WHERE, body(CHROME, TOML), content_type=kind_of(CHROME))
    assert reply.status == 403 and "reload the form" in reply.body


def test_an_upload_for_a_directory_that_does_not_exist_is_404(web):
    """Sound: a valid upload for an id that the overview never listed."""
    good = body(CHROME, TOML).replace(TOKEN.encode(), web.token().encode())
    reply = web.upload(WHERE, good, content_type=kind_of(CHROME))
    assert reply.status == 404, reply.body[-300:]


@pytest.mark.parametrize("megabytes", [2, 5, 40])
def test_a_wrong_file_of_any_size_gets_the_refusal_and_not_a_broken_connection(
    web, megabytes
):
    """Sound at the level of the socket: a person picks the wrong file in the chooser (a
    PDF, a picture). The server reads one megabyte of a refused upload and closes, and
    the refusal still arrives. Whether a browser shows it, or its own page for a reset
    connection, was not checked."""
    import socket

    data = body(CHROME, b"x" * (megabytes * 1024 * 1024))
    head = (
        f"POST {WHERE} HTTP/1.1\r\nHost: {web.server.host}\r\n"
        f"Origin: {web.server.origin}\r\nCookie: {web.cookie}\r\n"
        f"Content-Type: {kind_of(CHROME)}\r\nContent-Length: {len(data)}\r\n\r\n"
    ).encode()
    answer, problem = b"", ""
    with socket.create_connection(("127.0.0.1", web.server.port), timeout=10) as raw:
        try:
            raw.sendall(head + data)
        except OSError as exc:
            problem = f"send: {type(exc).__name__}"
        try:
            while chunk := raw.recv(65536):
                answer += chunk
        except OSError as exc:
            problem += f" receive: {type(exc).__name__}"
    assert b" 413 " in answer.split(b"\r\n")[0], (problem, answer[:80])
    assert b"larger than 1048576 bytes" in answer, (problem, answer[-200:])
