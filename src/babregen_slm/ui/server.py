# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The server: ``http.server`` on ``127.0.0.1``, and the rules that protect it.

Every request passes the same gate before a page function runs: the ``Host`` header is
exactly ``127.0.0.1:<port>``; only ``GET /launch?token=...`` needs no session, and the launch
token is valid once and sets the session cookie (``HttpOnly``, ``SameSite=Lax``, named
with the port); every other request needs that cookie; a POST also needs the own ``Origin``,
a form body of at most 64 KiB and the token of its session; the one exception is the form of
a review page, which the interface serves byte for byte and which cannot carry a token: it
needs the cookie and the own origin alone (`SUBMIT_PATH`). The route table decides, and a
path is never mapped to a file. Every response carries a content security policy,
``nosniff`` and ``no-store``; a silent connection is closed after 10 seconds; nothing is
printed, because the launch address holds the token.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import socket
import sys
import threading
import time
import traceback
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

from babregen._tools import ConfigurationError

import babregen_slm.pi as pi  # noqa: PLR0402 - the check reads "from babregen_slm import" as the root package
from babregen_slm.ui import (
    coach_pages,
    html,
    multipart,
    pi_pages,
    results,
    routes,
    web,
)
from babregen_slm.ui.jobs import JobStore
from babregen_slm.ui.project import Project, plain

try:
    import fcntl
except ImportError:  # pragma: no cover - a system without fcntl
    fcntl = None  # type: ignore[assignment]

__all__ = [
    "MAX_BODY",
    "POLICY",
    "SUBMIT_PATH",
    "TIMEOUT",
    "UPLOAD_PATH",
    "AlreadyRunning",
    "Handler",
    "UiServer",
    "create_server",
]

POLICY = (
    "default-src 'none'; style-src 'self'; script-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)
"""The content security policy of every response."""

UPLOAD_PATH = re.compile(r"/review/[a-z]+-[0-9a-f]{10}/intake")
"""The one route whose POST is an upload (``multipart/form-data``) and not a form."""

SUBMIT_PATH = re.compile(r"/review/(?:gate|coding)-[0-9a-f]{10}/(?:gate|coding)\.html")
"""The routes whose POST is the form of a review page. The page is served byte for byte, so
its form cannot carry the token of the session: this POST is guarded by the session cookie and
the own origin alone (`Handler._post_fields`)."""

MAX_BODY = 64 * 1024
"""The largest body of a request, in bytes. A larger one is refused with 413."""

TIMEOUT = 10
"""Seconds a connection may stay silent before it is closed."""

COOKIE_AGE = 30 * 24 * 3600
"""Seconds a browser keeps the session cookie. The session itself ends with the server.

The cookie is ``SameSite=Lax``: the launch file is a ``file://`` page, so the request that
follows the redirect of ``/launch`` is a navigation from another site, and a browser does
not send a ``Strict`` cookie with it. ``Lax`` sends the cookie with a navigation and with
nothing else from a foreign page. That is enough, because only a POST changes something,
and a POST needs the own origin and the form token.
"""

NO_SESSION = (
    "This browser has no session of the interface. Run `babregen-slm start` again in a terminal "
    "of the project: if the server still runs, it keeps running with its job and opens a "
    "new address for it. Values of a form that was not sent are not saved."
)
"""What a request without a valid session cookie is told."""

_DRAIN = 1024 * 1024
_PRINTABLE = frozenset(range(0x21, 0x7F))


class AlreadyRunning(ConfigurationError):
    """Another server of this project holds the lock.

    Attributes:
        address (str): The address that the server announced, or ``""``.
        pid (int | None): Its process id, if the lock file names one.
        renews (bool): Whether that server makes a new launch address on SIGUSR1.

    """

    def __init__(self, address: str, pid: int | None, renews: bool) -> None:
        self.address, self.pid, self.renews = address, pid, renews
        where = f" at {address}" if address else ""
        who = f" (process {pid})" if pid is not None else ""
        super().__init__(
            f"babregen-slm start already runs for this project{where}{who}. It keeps its long "
            "job, which a second server would stop. Use the browser that it opened, or "
            f"stop it first{'' if pid is None else f' (Ctrl-C in its terminal, or kill {pid})'}."
        )


class ServerLock:
    """The lock that makes one server per project: ``server.lock`` in the state directory.

    The lock is an exclusive ``flock`` that lives as long as the process: a server that is
    killed leaves a file that nobody holds, and the next server takes it. The file holds the
    address of the server that holds it, without the launch token, and its process id, so
    that a second start can say which one runs. A third word, ``renews``, says that the
    server answers SIGUSR1 with a new launch address (`babregen_slm.ui.serve`); a second
    start signals only a server that says so. On a system without ``fcntl`` nothing is
    locked.
    """

    def __init__(self, state_dir: Path) -> None:
        self.path = state_dir / "server.lock"
        self._fd: int | None = None

    def acquire(self) -> None:
        """Take the lock.

        Raises:
            AlreadyRunning: If another server of this project holds it; the message
                names the address that it announced and its process.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        if fcntl is not None:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                os.lseek(descriptor, 0, os.SEEK_SET)
                said = os.read(descriptor, 400).decode("utf-8", "replace").split()
                os.close(descriptor)
                pid = int(said[1]) if len(said) > 1 and said[1].isdigit() else None
                raise AlreadyRunning(
                    said[0] if said else "", pid, said[2:3] == ["renews"]
                ) from None
        self._fd = descriptor

    def announce(self, address: str, renews: bool = False) -> None:
        """Write the address and the process of the server that holds the lock."""
        if self._fd is not None:
            mark = "renews\n" if renews else ""
            os.ftruncate(self._fd, 0)
            os.lseek(self._fd, 0, os.SEEK_SET)
            os.write(self._fd, f"{address}\n{os.getpid()}\n{mark}".encode())

    def release(self) -> None:
        """Give the lock up; harmless if it is not held."""
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


class UiServer(ThreadingHTTPServer):
    """The server of one project.

    Attributes:
        app (web.App): The project and its jobs.
        launch_token (str | None): The token of the launch address; ``None`` once used.
        sessions (set[str]): The valid session cookies.
        on_launch (Callable | None): Called once when the launch token was used.

    """

    daemon_threads = True
    # A server that stops closes its connections first, and the system keeps each of them
    # for about half a minute. Without SO_REUSEADDR a restart in that time is refused as
    # "Address already in use" although nothing listens. On macOS and Linux the option does
    # not let two servers listen on one port; on Windows it would, so it stays off there.
    allow_reuse_address = os.name != "nt"

    def __init__(self, project: Project, port: int) -> None:
        # The lock comes first: only the one server of a project may recover its jobs.
        self.lock = ServerLock(project.state_dir)
        self.lock.acquire()
        try:
            # a pi that a server of this project left behind when it died is stopped first
            pi.recover(project.state_dir / "pi")
            store = JobStore(
                project.state_dir, lambda job: results.unseen(project.root, job)
            )
        except BaseException:
            self.lock.release()
            raise
        self.app = web.App(
            project, store, panel=coach_pages.panel, proposals=pi_pages.section
        )
        store.on_work = lambda kind: pi_pages.stop_for_work(self.app, kind)
        self.launch_token: str | None = secrets.token_urlsafe(32)
        self.sessions: set[str] = set()
        self.on_launch = None
        self._secret = secrets.token_bytes(32)
        self._guard = threading.Lock()
        try:
            super().__init__(("127.0.0.1", port), Handler)
        except OSError as exc:
            self.lock.release()
            raise ConfigurationError(
                f"port {port} on 127.0.0.1 is not available ({exc.strerror}): another "
                f"program listens on it. Find it with `lsof -nP -iTCP:{port} -sTCP:LISTEN` "
                "and stop it. Another port (--port, or the port in machine.toml) also works, but the "
                "browser keeps the answers of a review page for one address: answers that "
                "were begun under this port are not shown under another one."
            ) from exc

        self.lock.announce(f"{self.origin}/")

    def server_close(self) -> None:
        """Close the socket and give up the lock of the project."""
        super().server_close()
        self.lock.release()

    @property
    def port(self) -> int:
        return self.server_address[1]

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.port}"

    @property
    def origin(self) -> str:
        return f"http://{self.host}"

    @property
    def cookie_name(self) -> str:
        return f"babregen-ui-{self.port}"

    @property
    def launch_url(self) -> str | None:
        if self.launch_token is None:
            return None
        return f"{self.origin}/launch?token={self.launch_token}"

    def token_for(self, session: str) -> str:
        """The token that a form of this session carries."""
        return hmac.new(self._secret, session.encode(), hashlib.sha256).hexdigest()

    def use_launch_token(self, offered: str) -> str | None:
        """Spend the launch token: a new session id if `offered` is the token, else ``None``."""
        with self._guard:
            expected = self.launch_token
            if expected is None or not hmac.compare_digest(
                offered.encode(), expected.encode()
            ):
                return None
            self.launch_token = None
            session = secrets.token_urlsafe(32)
            self.sessions.add(session)
        if self.on_launch is not None:
            self.on_launch()
        return session

    def renew_launch(self) -> str:
        """Make a new launch address, valid once, and return it.

        The sessions that exist stay valid. An address that was made before and not used
        is worth nothing afterwards. This is the way into a running server for a browser
        that has no session cookie: a second ``babregen-slm start`` asks for it.
        """
        with self._guard:
            self.launch_token = secrets.token_urlsafe(32)
            return f"{self.origin}/launch?token={self.launch_token}"

    def valid_session(self, session: str) -> bool:
        """Whether `session` is a session that the launch created."""
        with self._guard:
            return session in self.sessions


def create_server(project: Project, port: int) -> UiServer:
    """Bind the server of `project` on ``127.0.0.1:<port>``; port 0 picks a free one.

    Raises:
        ConfigurationError: If the port is not available.
    """
    return UiServer(project, port)


class _Deadline:
    """The read side of a connection with one deadline for the whole request.

    A time limit on each ``recv`` does not bound a request: a client that sends a byte every
    few seconds keeps a thread for ever. This reader arms the socket with what is left of
    the deadline before every read, and reads in single steps (``read1``) so that no call
    can collect bytes for longer than that.
    """

    def __init__(self, raw: Any, connection: socket.socket, seconds: float) -> None:
        self._raw = raw
        self._connection = connection
        self._end = time.monotonic() + seconds

    def shorten(self, seconds: float) -> None:
        """Make the deadline at most `seconds` from now."""
        self._end = min(self._end, time.monotonic() + seconds)

    def _arm(self) -> None:
        left = self._end - time.monotonic()
        if left <= 0:
            raise TimeoutError("the request took too long")
        self._connection.settimeout(left)

    def readline(self, limit: int = -1) -> bytes:
        """One line, at most `limit` bytes, within the deadline."""
        line = bytearray()
        while limit < 0 or len(line) < limit:
            self._arm()
            byte = self._raw.read1(1)
            if not byte:
                break
            line += byte
            if byte == b"\n":
                break
        return bytes(line)

    def read(self, size: int = -1) -> bytes:
        """`size` bytes, or what there is until the end of the stream, within the deadline."""
        data = bytearray()
        while size < 0 or len(data) < size:
            self._arm()
            chunk = self._raw.read1(65536 if size < 0 else min(65536, size - len(data)))
            if not chunk:
                break
            data += chunk
        return bytes(data)

    def close(self) -> None:
        """Close the underlying stream."""
        self._raw.close()


class Handler(BaseHTTPRequestHandler):
    timeout = TIMEOUT
    _policy = POLICY  # a response may carry its own, see Response.policy
    protocol_version = "HTTP/1.0"
    server_version = "babregen-ui"
    sys_version = ""

    def setup(self) -> None:
        super().setup()
        # one deadline for the whole request, not one for each read
        self.rfile = cast(
            Any, _Deadline(self.rfile, self.connection, float(self.timeout or TIMEOUT))
        )

    @property
    def ui(self) -> UiServer:
        return cast(UiServer, self.server)

    def log_message(self, format: str, *args: object) -> None:
        """Print nothing: the launch address holds the token."""

    def end_headers(self) -> None:
        self.send_header("Content-Security-Policy", self._policy)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self) -> None:
        self._serve("GET")

    def do_POST(self) -> None:
        self._serve("POST")

    # -- plumbing

    def _send(self, response: web.Response, cookie: str = "") -> None:
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        self.send_header("Content-Length", str(len(response.body)))
        if response.location:
            self.send_header("Location", response.location)
        if cookie:
            self.send_header(
                "Set-Cookie",
                f"{self.ui.cookie_name}={cookie}; HttpOnly; SameSite=Lax; Path=/; "
                f"Max-Age={COOKIE_AGE}",
            )
        for name, value in response.headers.items():
            self.send_header(name, value)
        self._policy = response.policy or POLICY
        self.end_headers()
        self.wfile.write(response.body)

    def _fail(self, status: int, message: str, **headers: str) -> None:
        try:
            known = self._session() is not None
        except Exception:  # noqa: BLE001 - the request may not be read that far
            known = False
        body = html.page(
            title=f"{status}",
            project="",
            counters=[],
            body=f'<p class="error">{html.esc(message)}</p>',
            nav=known,
        )
        self._send(web.Response(status, body.encode("utf-8"), headers=headers))

    def _session(self) -> str | None:
        cookies = SimpleCookie()
        try:
            for header in self.headers.get_all("Cookie", []):
                cookies.load(header)
        except CookieError:
            return None
        morsel = cookies.get(self.ui.cookie_name)
        if morsel is not None and self.ui.valid_session(morsel.value):
            return morsel.value
        return None

    def _drain(self, size: int) -> None:
        """Read and drop what a refused request already sent, so that the client can
        read the refusal; it waits for 0.5 seconds at most for more."""
        cast(_Deadline, self.rfile).shorten(0.5)
        try:
            self.rfile.read(min(size, _DRAIN))
        except OSError:
            pass

    def _upload(self) -> tuple[str, dict[str, bytes]] | None:
        """The token and the file of an upload, or ``None`` after the refusal was sent."""
        if "Transfer-Encoding" in self.headers:
            self._fail(411, "An upload needs a Content-Length.")
            return None
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdigit():
            self._fail(411, "An upload needs a Content-Length.")
            return None
        size = int(length)
        if size > multipart.MAX_UPLOAD:
            self._drain(size)
            self._fail(
                413,
                f"The upload is larger than {multipart.MAX_UPLOAD} bytes. Nothing was "
                "taken in. An answers file is far smaller: go back to the page of the "
                "directory and choose the file that the review page downloaded.",
            )
            return None
        content_type = self.headers.get("Content-Type", "")
        if not content_type.lower().startswith("multipart/form-data"):
            self._drain(size)
            self._fail(415, "Only an upload (multipart/form-data) is accepted here.")
            return None
        body = self.rfile.read(size)
        try:
            upload = multipart.parse(body, content_type)
        except ValueError as exc:
            self._fail(400, str(exc))
            return None
        return upload.token, {"answers": upload.data}

    def _body(self, limit: int = MAX_BODY) -> dict[str, list[str]] | None:
        if "Transfer-Encoding" in self.headers:
            self._fail(411, "A request body needs a Content-Length.")
            return None
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdigit():
            self._fail(411, "A request body needs a Content-Length.")
            return None
        size = int(length)
        if size > limit:
            self._drain(size)
            self._fail(413, f"The request is larger than {limit} bytes.")
            return None
        content_type = (
            self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        )
        if content_type != "application/x-www-form-urlencoded":
            self.rfile.read(size)
            self._fail(
                415, "Only a form (application/x-www-form-urlencoded) is accepted."
            )
            return None
        raw = self.rfile.read(size)
        try:
            return parse_qs(
                raw.decode("utf-8"), keep_blank_values=True, max_num_fields=200
            )
        except (UnicodeDecodeError, ValueError):
            self._fail(400, "The form is not valid.")
            return None

    # -- the gate

    def _serve(self, method: str) -> None:
        try:
            self._answer(method)
        except ConnectionError:
            # the browser left the page while it loaded: nobody is there to answer
            self.close_connection = True

    def _answer(self, method: str) -> None:
        try:
            self._gate(method)
        except ConnectionError:
            raise
        except TimeoutError:
            self.close_connection = True
            self._fail(408, "The request took too long.")
        except (ConfigurationError, FileNotFoundError, ValueError) as exc:
            project = self.ui.app.project
            self._fail(
                500,
                f"{plain(exc, project.root, project.state_dir)} Nothing was changed. "
                "Correct what the message names, in an editor or a terminal, and "
                "reload this page.",
            )
        except Exception as exc:  # noqa: BLE001 - a page must not stop the server
            self._fail(500, f"Internal error: {type(exc).__name__}.")
            traceback.print_exception(exc, file=sys.stderr)

    def _gate(self, method: str) -> None:
        server = self.ui
        if self.headers.get_all("Host") != [server.host]:
            self._fail(400, f"Use the address http://{server.host}/ exactly.")
            return
        raw = self.path
        if not raw.startswith("/") or not all(ord(c) in _PRINTABLE for c in raw):
            self._fail(400, "The address is not valid.")
            return
        parts = urlsplit(raw)
        path = parts.path
        if path == "/launch" and method == "GET":
            self._launch(parse_qs(parts.query).get("token", [""])[0])
            return
        session = self._session()
        if session is None:
            self._fail(403, NO_SESSION)
            return
        form: dict[str, list[str]] = {}
        files: dict[str, bytes] = {}
        if method == "POST":
            got = self._post_fields(path, session)
            if got is None:
                return
            form, files = got
        found = routes.resolve(method, path)
        if isinstance(found, list):
            self._fail(
                405, "This page does not take this method.", Allow=", ".join(found)
            )
            return
        route, groups = found if found is not None else (None, ())
        request = web.Request(
            method,
            path,
            parse_qs(parts.query, keep_blank_values=True),
            form,
            server.token_for(session),
            server.app,
            groups,
            files,
        )
        if route is None:
            # a page like every other, with the name of the project, the bar and the way on
            self._send(
                web.problem(request, 404, "Not found", "There is no such page.")
            )
            return
        self._send(route.handler(request))

    def _submit(self) -> dict[str, list[str]] | None:
        """The fields of the form of a review page, or ``None`` after the refusal was sent.

        The form carries no token: the page is served byte for byte, and the page hash is the
        hash of those bytes. What guards the request is what a foreign page cannot have: the
        session cookie (``HttpOnly``, ``SameSite=Lax``, so a browser sends it with a POST from
        this origin only) and an ``Origin`` header that is exactly the own origin, which the
        gate checked before this. A browser that tells the site of the request
        (``Sec-Fetch-Site``) must tell ``same-origin``, which `_post_fields` checks for every
        POST. The body is bounded as an upload is, because the answers of a large gate are
        a file of that size.
        """
        return self._body(multipart.MAX_UPLOAD)

    def _post_fields(
        self, path: str, session: str
    ) -> tuple[dict[str, list[str]], dict[str, bytes]] | None:
        """The fields and files of a POST once its origin and form token are right; the
        refusal is sent and ``None`` returned otherwise."""
        server = self.ui
        if self.headers.get_all("Origin") != [server.origin]:
            self._fail(403, "The request does not come from this page.")
            return None
        site = self.headers.get_all("Sec-Fetch-Site")
        if site is not None and site != ["same-origin"]:  # absent: an older client
            self._fail(403, "The request does not come from this page.")
            return None
        files: dict[str, bytes] = {}
        if SUBMIT_PATH.fullmatch(path):
            posted = self._submit()
            return None if posted is None else (posted, files)
        if UPLOAD_PATH.fullmatch(path):
            got = self._upload()
            if got is None:
                return None
            offered, files = got
            form: dict[str, list[str]] = {}
        else:
            posted = self._body()
            if posted is None:
                return None
            offered, form = (posted.pop("token", [""]) or [""])[0], posted
        if not hmac.compare_digest(
            offered.encode(), server.token_for(session).encode()
        ):
            self._fail(
                403,
                "The form token is missing or wrong: the form is from a session before "
                "the last start of the server. Nothing was changed. Go back, reload the "
                "form and send it again.",
            )
            return None
        return form, files

    def _launch(self, offered: str) -> None:
        session = self.ui.use_launch_token(offered)
        if session is None:
            if self._session() is not None:
                # a reload of the launch address, or the back button to it: the browser
                # has its session already
                self._send(web.redirect("/"))
                return
            self._fail(
                403,
                "This launch address is wrong or was used; an address is valid once. Run "
                "`babregen-slm start` again in a terminal of the project: if the server still "
                "runs, it keeps running with its job and opens a new address for it.",
            )
            return
        self._send(web.redirect("/"), cookie=session)
