# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The export of the events of a run as an OpenTelemetry trace.

The numbers and the encoding are those of the protocol: ids are hex strings of 16 and 8
bytes, a 64-bit integer is a decimal string, a span kind and a status code are integers,
and the keys are lowerCamelCase.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
from babregen.events import Event, recording, span

from babregen_slm.cli import main
from babregen_slm.otel import export_file, post_trace, trace_of

EVENTS = [
    Event(1, 0, "run", "2026-12-18T10:00:00.000Z", 2.5, "ok", {"unit": "core.calc"}),
    Event(
        2,
        1,
        "session",
        "2026-12-18T10:00:00.250Z",
        1.0,
        "error",
        {"completion_tokens": 12, "seconds": 0.5, "kept": True, "names": ["a", "b"]},
    ),
    Event(3, 1, "pytest", "2026-12-18T10:00:01.500Z", 0.0, "ok", {}),
]


def spans_of(trace: dict) -> list[dict]:
    (resource,) = trace["resourceSpans"]
    (scope,) = resource["scopeSpans"]
    return scope["spans"]


def test_every_event_is_one_span_of_one_trace_with_its_parent():
    trace = trace_of(EVENTS, "demo")
    run, session, pytest_ = spans_of(trace)
    assert [s["name"] for s in (run, session, pytest_)] == ["run", "session", "pytest"]
    assert len({s["traceId"] for s in (run, session, pytest_)}) == 1
    assert len(run["traceId"]) == 32 and int(run["traceId"], 16) != 0
    assert all(len(s["spanId"]) == 16 and int(s["spanId"], 16) for s in spans_of(trace))
    assert len({s["spanId"] for s in spans_of(trace)}) == 3
    assert "parentSpanId" not in run  # the root span has no parent id
    assert session["parentSpanId"] == pytest_["parentSpanId"] == run["spanId"]
    resource = trace["resourceSpans"][0]["resource"]["attributes"]
    assert {"key": "service.name", "value": {"stringValue": "babregen"}} in resource


def test_times_kinds_statuses_and_attributes_use_the_encoding_of_the_protocol():
    run, session, pytest_ = spans_of(trace_of(EVENTS, "demo"))
    # 2026-12-18T10:00:00Z is 1797588000 seconds after the epoch
    assert run["startTimeUnixNano"] == "1797588000000000000"
    assert run["endTimeUnixNano"] == "1797588002500000000"
    assert session["startTimeUnixNano"] == "1797588000250000000"
    assert pytest_["startTimeUnixNano"] == pytest_["endTimeUnixNano"]
    assert (run["kind"], session["kind"], pytest_["kind"]) == (1, 3, 1)
    assert (run["status"], session["status"]) == ({"code": 1}, {"code": 2})
    assert run["attributes"] == [
        {"key": "babregen.unit", "value": {"stringValue": "core.calc"}}
    ]
    assert session["attributes"] == [
        {"key": "babregen.completion_tokens", "value": {"intValue": "12"}},
        {"key": "babregen.kept", "value": {"boolValue": True}},
        {"key": "babregen.names", "value": {"stringValue": '["a", "b"]'}},
        {"key": "babregen.seconds", "value": {"doubleValue": 0.5}},
    ]


def test_two_exports_of_a_run_are_the_same_trace_and_another_run_is_another():
    assert trace_of(EVENTS, "demo") == trace_of(EVENTS, "demo")
    one, other = spans_of(trace_of(EVENTS, "demo")), spans_of(trace_of(EVENTS, "other"))
    assert one[0]["traceId"] != other[0]["traceId"]
    with pytest.raises(ValueError, match="no event"):
        trace_of([], "demo")


@pytest.fixture()
def run(tmp_path: Path) -> Path:
    path = tmp_path / "2026-12-18-calc"
    path.mkdir()
    with (
        recording(path / "events.jsonl"),
        span("run", unit="core.calc"),
        span("pytest", passed=3),
    ):
        pass
    return path


def test_the_file_is_one_line_with_one_traces_object(run: Path, tmp_path: Path):
    out = tmp_path / "trace.jsonl"
    line = export_file(run, out)
    assert out.read_text(encoding="utf-8") == line
    assert line.endswith("\n") and line.count("\n") == 1
    trace = json.loads(line)
    assert list(trace) == ["resourceSpans"]
    assert [s["name"] for s in spans_of(trace)] == ["run", "pytest"]
    assert export_file(run / "events.jsonl") == line  # the file names the same run
    with pytest.raises(FileNotFoundError):
        export_file(tmp_path / "nothing")


class Collector(BaseHTTPRequestHandler):
    received: ClassVar[list[tuple[str, str, bytes]]] = []
    answer = 200

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Collector.received.append((self.path, self.headers["Content-Type"], body))
        self.send_response(Collector.answer)
        self.end_headers()

    def log_message(self, *args):  # the test output stays quiet
        pass


@pytest.fixture()
def collector():
    Collector.received, Collector.answer = [], 200
    server = HTTPServer(("127.0.0.1", 0), Collector)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def test_a_trace_is_posted_as_json_to_the_path_of_the_protocol(run: Path, collector):
    line = export_file(run)
    assert post_trace(line, collector) == f"{collector}/v1/traces"
    assert post_trace(line, f"{collector}/other/path") == f"{collector}/other/path"
    (first, kind, body), (second, _, _) = Collector.received
    assert (first, second, kind) == ("/v1/traces", "/other/path", "application/json")
    assert body.decode("utf-8") == line
    Collector.answer = 500
    with pytest.raises(ValueError, match="did not accept the trace"):
        post_trace(line, collector)


def test_a_trace_leaves_this_machine_only_when_that_is_said(run: Path):
    line = export_file(run)
    with pytest.raises(ValueError, match="only with --remote"):
        post_trace(line, "http://collector.example:4318")
    with pytest.raises(ValueError, match="is no http address"):
        post_trace(line, "file:///tmp/traces")
    # with remote the host is accepted; nothing listens on this port of this machine
    with pytest.raises(ValueError, match="did not accept the trace"):
        post_trace(line, "http://127.0.0.1:9", timeout=2)


def test_the_command_prints_writes_and_posts(run: Path, tmp_path, collector, capsys):
    assert main(["export-otel", str(run)]) == 0
    printed = capsys.readouterr().out
    assert printed == export_file(run)
    out = tmp_path / "t.jsonl"
    assert main(["export-otel", str(run), "-o", str(out), "--endpoint", collector]) == 0
    said = capsys.readouterr().out
    assert said == f"posted the trace to {collector}/v1/traces\nwrote {out}\n"
    assert out.read_text(encoding="utf-8") == printed
    assert len(Collector.received) == 1
    assert main(["export-otel", str(tmp_path / "nothing")]) == 2
    assert "no event file" in capsys.readouterr().err
    assert main(["export-otel", str(run), "--endpoint", "http://example.org"]) == 2
    assert "only with --remote" in capsys.readouterr().err
