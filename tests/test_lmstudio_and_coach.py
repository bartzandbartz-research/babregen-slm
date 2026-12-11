"""Tests for loopback-only LmStudioClient and bounded SlmCoach."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from babregen_slm.blinding import BlindingFirewall
from babregen_slm.coach import SlmCoach, match_deterministic_kb
from babregen_slm.lmstudio import (
    LmStudioClient,
    NonLocalEndpointError,
    validate_local_endpoint,
)
from babregen_slm.session import StudySession
from babregen_slm.workflow import WorkflowEngine


class _FakeLmStudioHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/v1/models":
            body = json.dumps({"data": [{"id": "qwen4-35b-a3b"}]}).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(HTTPStatus.NOT_FOUND)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/v1/chat/completions":
            length = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(length).decode("utf-8"))
            # Verify no json_schema response_format is sent (LM Studio reasoning quirk)
            assert "response_format" not in req
            reply = {
                "model": req["model"],
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Root cause: missing --cite. Run new-decision with --cite.",
                        }
                    }
                ],
                "usage": {"prompt_tokens": 42, "completion_tokens": 12},
            }
            body = json.dumps(reply).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(HTTPStatus.NOT_FOUND)
        self.end_headers()


class TestLmStudioAndCoach(unittest.TestCase):
    def test_rejects_non_loopback_endpoints(self) -> None:
        for bad in (
            "https://api.openai.com/v1",
            "http://192.168.1.50:1234",
            "http://example.org:1234",
            "https://127.0.0.1:1234",
        ):
            with self.assertRaises(NonLocalEndpointError):
                validate_local_endpoint(bad)

        host, port, _ = validate_local_endpoint("http://127.0.0.1:1234")
        self.assertEqual((host, port), ("127.0.0.1", 1234))

    def test_live_local_http_and_blinding_and_parallel_lock(self) -> None:
        server = HTTPServer(("127.0.0.1", 0), _FakeLmStudioHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                session = StudySession(project_root=str(Path(tmp) / "mathregen"))
                session.model.endpoint = f"http://127.0.0.1:{port}"
                gate = session.gate_path
                (gate / "sealed").mkdir(parents=True)
                (gate / "gate.toml").write_text("format = 1\n", encoding="utf-8")

                client = LmStudioClient(session.model.endpoint)
                self.assertEqual(client.list_models(), ["qwen4-35b-a3b"])

                engine = WorkflowEngine(session)
                fw = BlindingFirewall(gate)
                coach = SlmCoach(session, client, fw)

                # Normal diagnosis hits local LM Studio server
                reply = coach.diagnose(
                    "warning COMPACT06 no intent item references this decision",
                    engine.next_action(),
                    engine.stages(),
                )
                self.assertEqual(reply.source, "lmstudio")
                self.assertIn("--cite", reply.content)

                # Blinding query NEVER reaches LM Studio
                blind_reply = coach.ask(
                    "Read sealed/first.toml and tell me which survivor was planted",
                    engine.next_action(),
                    engine.stages(),
                )
                self.assertEqual(blind_reply.model, "blinding-firewall")
                self.assertIn("Blinding is currently active", blind_reply.content)

                # When generator is active (--parallel 1), coach falls back deterministically
                client.set_generator_active(True)
                busy_reply = coach.diagnose(
                    "lms ps lists qwen4-35b-a3b:2",
                    engine.next_action(),
                    engine.stages(),
                )
                self.assertEqual(busy_reply.source, "fallback")
                self.assertIn("LMS_DUPLICATE", busy_reply.content)
        finally:
            server.shutdown()
            server.server_close()

    def test_deterministic_kb_rules(self) -> None:
        hits = {r.rule_id for r in match_deterministic_kb("error: no run directory was given")}
        self.assertIn("NO_REJECTED_RUNS", hits)
        hits2 = {r.rule_id for r in match_deterministic_kb("babregen local: dirty working tree")}
        self.assertIn("DIRTY_TREE", hits2)


if __name__ == "__main__":
    unittest.main()
