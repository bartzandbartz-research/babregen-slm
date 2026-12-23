# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The question which models the model server has loaded. A server of the standard
library answers on a port of this machine. No model is loaded."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from babregen_slm.lmstudio import (
    DEFAULT_CONTEXT_LENGTH,
    LmStudioClient,
    LmStudioError,
    load_command,
)


def serve(status: int, body: str):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            raw = body.encode()
            self.send_response(status if self.path == "/api/v0/models" else 404)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def ask(status: int, body: str):
    server = serve(status, body)
    try:
        port = server.server_address[1]
        return LmStudioClient(f"http://127.0.0.1:{port}", timeout=2.0).loaded_models()
    finally:
        server.shutdown()
        server.server_close()


def test_only_loaded_language_models_are_named_with_their_context_length():
    data = [
        {"id": "a", "type": "vlm", "state": "loaded", "loaded_context_length": 32768},
        {"id": "b", "type": "llm", "state": "not-loaded"},
        {
            "id": "c",
            "type": "embeddings",
            "state": "loaded",
            "loaded_context_length": 9,
        },
        {"id": "d", "type": "llm", "state": "loaded", "loaded_context_length": "x"},
        {"id": "e", "type": "llm", "state": "loaded", "loaded_context_length": 4096},
    ]
    assert ask(200, json.dumps({"data": data})) == [("a", 32768), ("e", 4096)]


@pytest.mark.parametrize("status, body", [(500, "{}"), (200, "no json"), (200, "[1]")])
def test_an_answer_that_cannot_be_read_is_an_error_of_the_client(status, body):
    with pytest.raises(LmStudioError):
        ask(status, body)


def test_a_server_that_is_not_there_is_an_error_of_the_client():
    server = serve(200, "{}")
    port = server.server_address[1]
    server.shutdown()
    server.server_close()
    with pytest.raises(LmStudioError):
        LmStudioClient(f"http://127.0.0.1:{port}", timeout=2.0).loaded_models()


def test_the_mock_names_one_model_and_asks_no_server():
    client = LmStudioClient("http://127.0.0.1:9", mock=True)
    assert client.loaded_models() == [("qwen4-35b-a3b", DEFAULT_CONTEXT_LENGTH)]


def test_the_pages_of_a_new_study_name_the_default_context_length():
    """The tutorials and the page on a study name the number of the one constant."""
    docs = Path(__file__).resolve().parents[1] / "docs"
    command = load_command("qwen4-35b-a3b", DEFAULT_CONTEXT_LENGTH)
    assert command == "lms load qwen4-35b-a3b --context-length 65536 --parallel 1"
    for name in ("tutorial.qmd", "tutorial-spanregen.qmd"):
        assert command in (docs / name).read_text(encoding="utf-8"), name
    study = (docs / "study.qmd").read_text(encoding="utf-8")
    assert f"context_length = {DEFAULT_CONTEXT_LENGTH}\n" in study
