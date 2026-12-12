# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A tiny browser for the tests of the interface: a real socket, `http.client`, a cookie."""

from __future__ import annotations

import http.client
import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from babregen_slm.ui.project import Project
from babregen_slm.ui.server import UiServer, create_server


@dataclass
class Reply:
    """One answer: status, headers by lower-case name, body as text."""

    status: int
    headers: dict[str, str]
    body: str


@contextmanager
def running(root: Path):
    """A server for the project at `root` on a free port, in a thread."""
    server = create_server(Project.open(root), 0)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
    )
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


class Client:
    """A browser: it keeps the session cookie after `login`."""

    def __init__(self, server: UiServer) -> None:
        self.server = server
        self.cookie = ""

    def request(
        self,
        method: str,
        path: str,
        fields: dict[str, object] | None = None,
        *,
        headers: dict[str, str] | None = None,
        body: bytes | None = None,
        cookie: bool = True,
        origin: bool = True,
        token: bool = True,
    ) -> Reply:
        sent = dict(headers or {})
        if cookie and self.cookie:
            sent["Cookie"] = self.cookie
        data = body
        if method == "POST":
            if origin:
                sent.setdefault("Origin", self.server.origin)
            sent.setdefault("Content-Type", "application/x-www-form-urlencoded")
            if body is None:
                form = dict(fields or {})
                if token and "token" not in form:
                    form["token"] = self.token()
                data = urlencode(form, doseq=True).encode()
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.port, timeout=5
        )
        try:
            connection.request(method, path, body=data, headers=sent)
            answer = connection.getresponse()
            return Reply(
                answer.status,
                {name.lower(): value for name, value in answer.getheaders()},
                answer.read().decode("utf-8", "replace"),
            )
        finally:
            connection.close()

    def upload(
        self,
        path: str,
        body: bytes,
        *,
        content_type: str,
        origin: bool = True,
        headers: dict[str, str] | None = None,
    ) -> Reply:
        """POST a body as it is, with the cookie and the own origin: for an upload."""
        sent = {"Content-Type": content_type, **(headers or {})}
        if self.cookie:
            sent["Cookie"] = self.cookie
        if origin:
            sent.setdefault("Origin", self.server.origin)
        connection = http.client.HTTPConnection(
            "127.0.0.1", self.server.port, timeout=10
        )
        try:
            connection.request("POST", path, body=body, headers=sent)
            answer = connection.getresponse()
            return Reply(
                answer.status,
                {name.lower(): value for name, value in answer.getheaders()},
                answer.read().decode("utf-8", "replace"),
            )
        finally:
            connection.close()

    def get(self, path: str, **kw) -> Reply:
        return self.request("GET", path, **kw)

    def post(self, path: str, fields: dict[str, object] | None = None, **kw) -> Reply:
        return self.request("POST", path, fields, **kw)

    def login(self) -> Reply:
        """Use the launch address once, as the browser does."""
        parts = urlsplit(self.server.launch_url)
        reply = self.get(f"{parts.path}?{parts.query}", cookie=False)
        assert reply.status == 303, reply
        self.cookie = reply.headers["set-cookie"].split(";")[0]
        return reply

    def token(self) -> str:
        """The form token of this session, read from the form of a light page like a browser."""
        page = self.get("/step/check").body
        return re.search(r'name="token" value="([0-9a-f]+)"', page).group(1)
