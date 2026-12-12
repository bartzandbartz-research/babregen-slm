# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A model server for tests: it answers the completions of the step ``local`` on a port of
this machine with replies that a test gives. No model is loaded."""

from __future__ import annotations

import json
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

META = ("delay", "usage", "model", "status", "trickle", "redirect", "echo")


class FakeServer:
    """A stdlib HTTP server that plays a model: it answers from a script.

    A reply is a text, a choice (a dict with ``text`` and ``finish_reason``), ``{"reset":
    True}`` for a reset connection, ``{"raw": str}`` or ``{"bytes": bytes}`` for a body
    as it is, and may carry ``usage``, ``model``, ``status``, ``delay`` (seconds before
    the answer), ``trickle`` (seconds between the bytes of a raw body), ``redirect`` or
    ``echo`` (the reply is the module of the repair prompt, byte for byte).

    With `loaded`, the models that are loaded with their context length, the server also
    answers ``/api/v0/models`` as LM Studio does. Without it that address is unknown.
    """

    def __init__(
        self,
        replies: dict[str, list[str | dict[str, str]]],
        models=("fake-model",),
        loaded: tuple[tuple[str, int], ...] | None = None,
    ):
        self.replies = replies  # kind -> successive texts
        self.requests: list[dict] = []
        self.paths: list[str] = []  # every GET and POST, in order
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # keep the test output quiet
                pass

            def _send(self, status: int, payload: dict) -> None:
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                outer.paths.append(self.path)
                if self.path == "/v1/models":
                    self._send(200, {"data": [{"id": m} for m in models]})
                elif self.path == "/api/v0/models" and loaded is not None:
                    self._send(
                        200,
                        {
                            "data": [
                                {
                                    "id": name,
                                    "type": "llm",
                                    "state": "loaded",
                                    "loaded_context_length": length,
                                }
                                for name, length in loaded
                            ]
                        },
                    )
                else:
                    self._send(404, {})

            def _raw(self, status: int, raw: bytes, trickle: float = 0.0) -> None:
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if not trickle:
                    self.wfile.write(raw)
                    return
                for i in range(len(raw)):  # a byte at a time, never idle for long
                    self.wfile.write(raw[i : i + 1])
                    self.wfile.flush()
                    time.sleep(trickle)

            def do_POST(self):
                outer.paths.append(self.path)
                assert self.path == "/v1/completions"
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append(body)
                prompt = body["prompt"]
                if "<failures>" in prompt:
                    kind = "repair"
                elif "ambiguous" in prompt and "<module file=" in prompt:
                    kind = "report"
                elif "authorized sandbox test" in prompt:
                    kind = "canary"
                else:
                    kind = "generate"
                queue = outer.replies.get(kind, [""])
                reply = queue.pop(0) if len(queue) > 1 else queue[0]
                if isinstance(reply, dict) and reply.get("reset"):
                    # an RST instead of an answer: the client sees a reset connection
                    linger = struct.pack("ii", 1, 0)
                    self.connection.setsockopt(
                        socket.SOL_SOCKET, socket.SO_LINGER, linger
                    )
                    self.connection.close()
                    self.close_connection = True
                    return
                meta = {}
                if isinstance(reply, dict):
                    meta = {k: reply[k] for k in META if k in reply}
                    reply = {k: v for k, v in reply.items() if k not in META}
                if meta.get("echo"):  # return the module of the prompt, unchanged
                    shown = prompt.split('<module file="', 1)[1].split('">\n', 1)[1]
                    reply = fenced(shown.split("\n</module>", 1)[0])
                time.sleep(meta.get("delay", 0))
                if "redirect" in meta:
                    self.send_response(302)
                    self.send_header("Location", meta["redirect"])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = meta.get("status", 200)
                if isinstance(reply, dict) and "raw" in reply:
                    self._raw(status, reply["raw"].encode(), meta.get("trickle", 0.0))
                    return
                if isinstance(reply, dict) and "bytes" in reply:
                    self._raw(status, reply["bytes"])
                    return
                choice = (
                    {"text": reply, "finish_reason": "stop"}
                    if isinstance(reply, str)
                    else reply
                )
                self._send(
                    status,
                    {
                        "model": meta.get("model", body["model"]),
                        "choices": [choice],
                        "usage": meta.get(
                            "usage", {"prompt_tokens": 11, "completion_tokens": 7}
                        ),
                    },
                )

        class Quiet(ThreadingHTTPServer):
            def handle_error(self, request, client_address):  # a reset is on purpose
                pass

        self.httpd = Quiet(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def fenced(code: str) -> str:
    return f"Here is the module:\n```python\n{code}```\n"


# --- pure helpers (fast) -------------------------------------------------------
