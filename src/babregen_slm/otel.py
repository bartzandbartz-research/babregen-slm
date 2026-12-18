# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The events of a run as an OpenTelemetry trace.

babregen writes one event for each step of a run into ``events.jsonl`` of the run
directory. This module turns these events into one trace in the JSON encoding of the
OpenTelemetry protocol (OTLP), which a collector and a trace viewer read. It needs no
package of OpenTelemetry: the encoding is JSON, and the standard library writes it and
posts it.

The mapping from the events to the names of OpenTelemetry is in this one module, so that
a change of a name touches one file. An event holds the tokens, the seconds and hashes,
never a prompt or a reply, so a trace holds no text of a study.
"""

from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from babregen.events import Event, read_events

from babregen_slm import __version__

__all__ = [
    "LOCAL_HOSTS",
    "SERVICE",
    "TRACES_PATH",
    "export_file",
    "post_trace",
    "trace_of",
]

SERVICE = "babregen"
"""The value of ``service.name`` of the resource."""

TRACES_PATH = "/v1/traces"
"""The path of OTLP over HTTP for traces. The default port of a collector is 4318."""

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
"""The hosts that a trace is posted to without ``remote``."""

# The numbers of the protocol: a span kind and a status code are integers in the JSON
# encoding, never names.
_INTERNAL, _CLIENT = 1, 3
_OK, _ERROR = 1, 2
# A session is a call of the model server; every other step runs in this process tree.
_KINDS = {"session": _CLIENT}
_PREFIX = "babregen."


def _nanoseconds(start: str) -> int:
    """``YYYY-MM-DDTHH:MM:SS.mmmZ`` as nanoseconds since the epoch."""
    moment = datetime.strptime(start, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    whole = int(moment.replace(microsecond=0).timestamp())
    return whole * 1_000_000_000 + moment.microsecond * 1_000


def _value(value: object) -> dict[str, object]:
    """One attribute value in the encoding of the protocol."""
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}  # a 64-bit integer is a decimal string
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, str):
        return {"stringValue": value}
    return {"stringValue": json.dumps(value, sort_keys=True, default=str)}


def _attributes(values: Mapping[str, object]) -> list[dict[str, object]]:
    return [
        {"key": f"{_PREFIX}{key}", "value": _value(values[key])}
        for key in sorted(values)
    ]


def _hex(text: str, length: int) -> str:
    """A stable id of `length` bytes as hex. The hash of a text is never all zero here:
    a zero id is invalid, so the last byte is set in that case."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()[:length]
    if not any(digest):
        digest = digest[:-1] + b"\x01"
    return digest.hex()


def trace_of(events: Sequence[Event], run: str) -> dict[str, object]:
    """The events of one run as one trace: the ``TracesData`` object of the protocol.

    Every event is one span. Its parent is the span of the parent event, and the first
    event is the root. The ids are derived from `run` and the number of the event, so
    two exports of the same run are the same trace.

    Args:
        events: The events of the run, as `babregen.events.read_events` returns them.
        run: The name of the run, for example the name of its directory.

    Returns:
        dict[str, object]: ``{"resourceSpans": [...]}``, ready for ``json.dumps``.

    Raises:
        ValueError: If `events` is empty.

    Examples:
        ```{python}
        from babregen.events import Event

        from babregen_slm.otel import trace_of

        events = [
            Event(1, 0, "run", "2026-12-18T10:00:00.000Z", 2.5, "ok", {"unit": "core.calc"}),
            Event(2, 1, "pytest", "2026-12-18T10:00:01.000Z", 1.0, "ok", {"passed": 3}),
        ]
        spans = trace_of(events, "demo")["resourceSpans"][0]["scopeSpans"][0]["spans"]
        for span in spans:
            print(span["name"], span["kind"], span.get("parentSpanId", "root") != "root")
        ```
    """
    if not events:
        raise ValueError(f"the run {run} has no event to export")
    trace = _hex(f"{run}|{events[0].start}", 16)
    ids = {event.id: _hex(f"{trace}|{event.id}", 8) for event in events}
    spans: list[dict[str, object]] = []
    for event in events:
        begin = _nanoseconds(event.start)
        span: dict[str, object] = {
            "traceId": trace,
            "spanId": ids[event.id],
            "name": event.name,
            "kind": _KINDS.get(event.name, _INTERNAL),
            "startTimeUnixNano": str(begin),
            "endTimeUnixNano": str(begin + round(event.seconds * 1_000_000_000)),
            "attributes": _attributes(event.attributes),
            "status": {"code": _ERROR if event.status == "error" else _OK},
        }
        if event.parent in ids:  # the root span has no parent id
            span["parentSpanId"] = ids[event.parent]
        spans.append(span)
    resource = [
        {"key": "service.name", "value": {"stringValue": SERVICE}},
        {"key": f"{_PREFIX}run", "value": {"stringValue": run}},
    ]
    scope = {"name": "babregen-slm", "version": __version__}
    return {
        "resourceSpans": [
            {
                "resource": {"attributes": resource},
                "scopeSpans": [{"scope": scope, "spans": spans}],
            }
        ]
    }


def _run_name(run: Path) -> str:
    path = run.resolve()
    return path.parent.name if path.is_file() else path.name


def export_file(run: Path, out: Path | None = None) -> str:
    """The trace of the run directory `run` as one line of JSON.

    The line is the file format of the protocol for traces: one ``TracesData`` object
    for each line, in UTF-8.

    Args:
        run: A run directory that holds ``events.jsonl``, or that file.
        out: Where to write the line. Without it nothing is written.

    Returns:
        str: The line, ending in a line feed.

    Raises:
        FileNotFoundError: If the run has no event file. babregen writes one from
            0.25.0 on.
        ValueError: If the event file holds no event.

    Examples:
        ```{python}
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from babregen.events import recording, span

        from babregen_slm.otel import export_file

        with TemporaryDirectory() as tmp:
            run = Path(tmp) / "2026-12-18-calc"
            run.mkdir()
            with recording(run / "events.jsonl"), span("run", unit="core.calc"):
                pass
            print(export_file(run)[:17])
        ```
    """
    trace = trace_of(read_events(run), _run_name(run))
    line = json.dumps(trace, ensure_ascii=False, separators=(",", ":")) + "\n"
    if out is not None:
        out.write_text(line, encoding="utf-8")
    return line


def post_trace(
    line: str, endpoint: str, remote: bool = False, timeout: float = 10.0
) -> str:
    """Post one trace to a collector with OTLP over HTTP.

    Args:
        line: The line that `export_file` returned.
        endpoint: The address of the collector, for example ``http://127.0.0.1:4318``.
            The path ``/v1/traces`` is added when the address has no path.
        remote: Allow a host that is not this machine.
        timeout: Seconds to wait for the collector.

    Returns:
        str: The address that the trace was posted to.

    Raises:
        ValueError: If the address is no ``http`` or ``https`` address, if its host is
            not this machine and `remote` is false, or if the collector does not accept
            the trace.

    Examples:
        ```{python}
        from babregen_slm.otel import post_trace

        try:
            post_trace("{}", "http://collector.example:4318")
        except ValueError as refused:
            print(refused)
        ```
    """
    parts = urlsplit(endpoint)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"{endpoint!r} is no http address of a collector")
    if parts.hostname not in LOCAL_HOSTS and not remote:
        raise ValueError(
            f"the collector {parts.hostname} is not this machine: a trace leaves this "
            "machine only with --remote"
        )
    address = endpoint if parts.path.strip("/") else endpoint.rstrip("/") + TRACES_PATH
    request = urllib.request.Request(  # the scheme is checked above
        address,
        data=line.encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout):
            pass
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise ValueError(
            f"the collector at {address} did not accept the trace: {reason}"
        ) from exc
    return address
