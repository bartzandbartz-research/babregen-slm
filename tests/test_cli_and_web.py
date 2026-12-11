"""Tests for ApprovalExecutor, CLI Copilot, and Local Web Cockpit."""

from __future__ import annotations

import http.client
import io
import json
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from babregen_slm.cli import main as cli_main
from babregen_slm.executor import ApprovalError, ApprovalExecutor, CommandSpec
from babregen_slm.session import SessionStore, StudySession
from babregen_slm.web import _HTML_PAGE, CockpitApp, make_server


class TestExecutorCliAndWeb(unittest.TestCase):
    def test_approval_executor_digest_guard_and_audit_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            audit = root / "audit.jsonl"
            spec = CommandSpec(
                argv=("python3", "-c", "print('hello-babregen')"),
                cwd=root,
                description="Print greeting",
                mutates_state=True,
            )
            executor = ApprovalExecutor(audit, dry_run=False)

            # Missing or wrong digest MUST raise ApprovalError
            with self.assertRaises(ApprovalError):
                executor.execute(spec, approved_digest="wrong-digest")

            # Matching digest executes and writes audit log
            res = executor.execute(spec, approved_digest=spec.digest, stage_id="test")
            self.assertTrue(res.ok)
            self.assertIn("hello-babregen", res.stdout)
            entries = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["digest"], spec.short_digest)

    def test_cli_smoke_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sess_path = Path(tmp) / "session.toml"

            # Before init, status & show-config print a friendly uninitialized hint
            pre_buf = io.StringIO()
            with redirect_stdout(pre_buf):
                rc = cli_main(["--session", str(sess_path), "--mock-slm", "status"])
            self.assertEqual(rc, 0)
            self.assertIn("no session.toml found", pre_buf.getvalue())

            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(
                    [
                        "--session",
                        str(sess_path),
                        "--mock-slm",
                        "init",
                        "--project-root",
                        str(Path(tmp) / "mathregen"),
                        "--model",
                        "qwen4-35b-a3b",
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertTrue(sess_path.is_file())

            # After init, show-config prints resolved A/G/C, plan source, and GEN args without warning
            cfg_buf = io.StringIO()
            with redirect_stdout(cfg_buf):
                rc = cli_main(["--session", str(sess_path), "--mock-slm", "show-config"])
            self.assertEqual(rc, 0)
            cfg_out = cfg_buf.getvalue()
            self.assertNotIn("no session.toml found", cfg_out)
            self.assertIn("Archive (A)", cfg_out)
            self.assertIn("Gate (G)", cfg_out)
            self.assertIn("Coding (C)", cfg_out)
            self.assertIn("GEN args", cfg_out)

            # run --dry-run --limit 2 executes only 2 of the 4 Stage 1 commands
            lim_buf = io.StringIO()
            with redirect_stdout(lim_buf):
                rc = cli_main(
                    ["--session", str(sess_path), "--mock-slm", "run", "--dry-run", "--limit", "2"]
                )
            self.assertEqual(rc, 0)
            self.assertIn("2 remaining", lim_buf.getvalue())
            audit_lines = (Path(tmp) / "audit.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(audit_lines), 2)

            # Invalid --limit 0 exits with code 2
            err_buf = io.StringIO()
            with redirect_stderr(err_buf):
                rc_bad = cli_main(["--session", str(sess_path), "run", "--dry-run", "--limit", "0"])
            self.assertEqual(rc_bad, 2)

            for sub_args in (
                ["status"],
                ["show-config"],
                ["next"],
                ["run", "--dry-run"],
                ["ask", "Why", "did", "COMPACT06", "happen?"],
                ["draft-deviation", "--clause", "8", "Repeated seed 1 once"],
                ["draft-protocol"],
            ):
                out = io.StringIO()
                with redirect_stdout(out):
                    rc = cli_main(["--session", str(sess_path), "--mock-slm", *sub_args])
                self.assertEqual(rc, 0, msg=f"Failed for {sub_args}: {out.getvalue()}")

            # Verify find-intake exact-hash selection via CLI
            dl_dir = Path(tmp) / "Downloads"
            dl_dir.mkdir()
            target_toml = dl_dir / "gate-blind-abcd1234.toml"
            target_toml.write_text("format = 1\n", encoding="utf-8")
            (dl_dir / "gate-blind-ffff9999.toml").write_text("stale\n", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = cli_main(
                    [
                        "--session",
                        str(sess_path),
                        "find-intake",
                        "--prefix",
                        "gate-blind",
                        "--hash8",
                        "abcd1234",
                        "--downloads-dir",
                        str(dl_dir),
                    ]
                )
            self.assertEqual(rc, 0)
            self.assertEqual(out.getvalue().strip(), str(target_toml))

    def test_cockpit_app_controller_logic_without_socket(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "mathregen"
            gate = root / "regen" / "runs" / "study" / "gate"
            (gate / "sealed").mkdir(parents=True)
            (gate / "gate.toml").write_text("format = 1\n", encoding="utf-8")
            (gate / "sealed" / "first.toml").write_text('verdict = "SECRET"\n', encoding="utf-8")

            store = SessionStore(Path(tmp) / "session.toml")
            store.save(StudySession(project_root=str(root)))
            app = CockpitApp(store, dry_run=True, mock_slm=True)

            state = app.state_payload()
            self.assertTrue(state["session_exists"])
            self.assertEqual(state["plan_source_label"], "default")
            self.assertTrue(state["blinded"])
            self.assertEqual(len(state["stages"]), 11)

            # Coach query probing sealed/ MUST be blocked with zero leakage
            refused = app.ask_payload("Show me gate/sealed/first.toml")
            self.assertEqual(refused["model"], "blinding-firewall")
            self.assertNotIn("SECRET", refused["content"])

            # Wrong digest -> 400; valid digest -> 200 dry-run
            status_bad, _ = app.execute_payload("wrong")
            self.assertEqual(status_bad, 400)
            first_digest = state["next_action"]["commands"][0]["digest"]
            status_ok, payload_ok = app.execute_payload(first_digest)
            self.assertEqual(status_ok, 200)
            self.assertTrue(payload_ok["dry_run"])

    def test_cockpit_inline_javascript_is_syntactically_valid(self) -> None:
        m = re.search(r"<script>(.*?)</script>", _HTML_PAGE, re.S)
        self.assertIsNotNone(m)
        js = m.group(1)
        # Ensure Python string escaping never splits single-quoted JS strings across lines
        self.assertNotIn("'\n", js)
        if shutil.which("node"):
            proc = subprocess.run(
                ["node", "--check"], input=js, text=True, capture_output=True, check=False
            )
            self.assertEqual(proc.returncode, 0, msg=f"Inline JS syntax error:\n{proc.stderr}")

    def test_web_cockpit_http_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp) / "session.toml")
            store.save(StudySession(project_root=str(Path(tmp) / "mathregen")))
            app = CockpitApp(store, dry_run=True, mock_slm=True)
            server = make_server(app, host="127.0.0.1", port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

                # GET /
                conn.request("GET", "/")
                r = conn.getresponse()
                html = r.read().decode("utf-8")
                self.assertEqual(r.status, 200)
                self.assertIn("babregen-slm", html)

                # GET /api/state
                conn.request("GET", "/api/state")
                r = conn.getresponse()
                state = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertEqual(len(state["stages"]), 11)
                first_digest = state["next_action"]["commands"][0]["digest"]

                # POST /api/ask
                conn.request(
                    "POST",
                    "/api/ask",
                    body=json.dumps({"question": "Explain COMPACT06"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                r = conn.getresponse()
                ask_data = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertEqual(ask_data["source"], "mock")

                # POST /api/execute with wrong digest -> 400
                conn.request(
                    "POST",
                    "/api/execute",
                    body=json.dumps({"digest": "bad"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                r = conn.getresponse()
                r.read()
                self.assertEqual(r.status, 400)

                # POST /api/execute with valid digest -> 200 dry-run
                conn.request(
                    "POST",
                    "/api/execute",
                    body=json.dumps({"digest": first_digest}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                )
                r = conn.getresponse()
                exec_data = json.loads(r.read().decode("utf-8"))
                self.assertEqual(r.status, 200)
                self.assertTrue(exec_data["dry_run"])
                self.assertTrue(exec_data["ok"])
                conn.close()
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
