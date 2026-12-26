# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The command line of babregen-slm.

    babregen-slm [--root DIR] start [--port N] [--no-browser] [--check] [--mock-model]
                 [--example [DIR]]
    babregen-slm [--root DIR] ask QUESTION [--mock-model]
    babregen-slm [--root DIR] diagnose [FILE] [--mock-model]
    babregen-slm [--root DIR] suggest UNIT [--count N] [--write] [--mock-model]
    babregen-slm export-otel RUN [-o FILE] [--endpoint URL] [--remote]
    babregen-slm [--root DIR] live TRACES [--messages] [--values] [--model NAME] [--write]\
        [--mock-model]

``start`` is the one command for the graphical interface: it checks the tools and the
project, prepares the environment, asks for the approval of the agents on the terminal and
serves the pages of a study on this machine. ``ask`` and ``diagnose`` are the coach for a
terminal. ``suggest`` asks the local model for intent items of one unit and, with
``--write``, lets babregen write each as a suggestion record, which is no part of the
regeneration bundle. ``export-otel`` writes the events of a run as an OpenTelemetry trace.
``live`` reads the spans of a consumer of the project (OTLP JSON Lines) and, with
``--write``, lets babregen write an evidence record for each signal that the model does
not find promised by an intent item. It is a prototype of the study of the live layer.
No command runs a step of a study; the interface does that by a button, and
babregen does it in a terminal. A problem of the input is printed as
``babregen-slm: <message>`` with exit code 2, never as a traceback.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from babregen._tools import ConfigurationError, ExternalToolError
from babregen.spec import SpecError, find_repo_root, load_spec, resolve_unit

from babregen_slm import __version__
from babregen_slm.live import choose_intent, read_spans, signals_of, statement_of
from babregen_slm.lmstudio import LmStudioClient, LmStudioError, NonLocalEndpointError
from babregen_slm.otel import export_file, post_trace
from babregen_slm.preflight import UnsupportedBabregen, require_babregen
from babregen_slm.suggest import MAX_COUNT, suggest_intent

try:
    from babregen_slm.start import DEFAULT_EXAMPLES, start
except ImportError:
    # babregen 4 lacks modules that the interface imports, so the version is checked here
    try:
        require_babregen()
    except UnsupportedBabregen as exc:
        print(f"babregen-slm: {exc}", file=sys.stderr)
        raise SystemExit(2) from None
    raise

__all__ = ["USER_ERRORS", "build_parser", "main"]

USER_ERRORS = (
    SpecError,
    FileNotFoundError,
    ConfigurationError,
    ExternalToolError,
    NonLocalEndpointError,
    LmStudioError,
    UnsupportedBabregen,
    ValueError,
)
"""Exceptions that report a problem of the input or of the machine, not of this tool:
`main` prints them as ``babregen-slm: <message>`` and exits with code 2."""

MAX_OUTPUT_FILE = 1_000_000
"""The most bytes of a file that ``diagnose`` reads; only its end is used."""


def _root(args: argparse.Namespace) -> Path:
    """The project: ``--root``, else the first directory upwards with a record, else here."""
    if args.root:
        return Path(args.root)
    try:
        return find_repo_root()
    except FileNotFoundError:
        return Path.cwd()


def _start(args: argparse.Namespace) -> int:
    example = None if args.example is None else Path(args.example).resolve()
    return start(
        _root(args),
        port=args.port,
        open_browser=not args.no_browser,
        mock_model=args.mock_model,
        check=args.check,
        example=example,
    )


def _project(args: argparse.Namespace):
    """The project and its coach, for a command of the terminal.

    Raises:
        ConfigurationError: If the interface of the project runs. Only the interface
            knows whether a step holds the model server, so the question belongs on its
            page "Coach".
    """
    from babregen_slm.ui import coach_pages
    from babregen_slm.ui.project import Project
    from babregen_slm.ui.server import AlreadyRunning, ServerLock

    project = Project.open(_root(args))
    if project.state_dir.is_dir():
        lock = ServerLock(project.state_dir)
        try:
            lock.acquire()
        except AlreadyRunning as running:
            where = f" at {running.address}" if running.address else ""
            raise ConfigurationError(
                f"the interface of this project runs{where}. Ask the coach on its page "
                "Coach: only the interface knows whether a step holds the model server."
            ) from None
        finally:
            lock.release()
    return project, coach_pages


def _ask(args: argparse.Namespace) -> int:
    project, pages = _project(args)
    reply = pages.coach_of(project, args.mock_model).ask(
        args.question, pages.situation_of(project, busy=False)
    )
    print(f"[{reply.source} / {reply.model}]\n{reply.content}")
    return 0


def _suggest(args: argparse.Namespace) -> int:
    from babregen.write import add_suggestion  # from babregen 0.28.0 on

    project, pages = _project(args)
    spec = load_spec(project.root)
    unit = resolve_unit(spec, args.unit)
    model, endpoint, _ = pages.local_model(project)
    client = LmStudioClient(endpoint, mock=args.mock_model)
    got = suggest_intent(
        client,
        model or ("mock-model" if args.mock_model else ""),
        unit.name,
        (project.root / unit.path).read_text(encoding="utf-8"),
        [item.invariant for item in unit.intent],
        args.count,
    )
    print(f"{len(got.drafts)} suggestions for {unit.name} ({got.origin})")
    if got.dropped:
        print(f"left out: {got.dropped} elements of the reply that cannot be used")
    for number, draft in enumerate(got.drafts, 1):
        print(f"\n[{number}] scope: {draft.scope}")
        print(f"    invariant: {draft.invariant}")
        print(f"    reason: {draft.reason}")
        if args.write:
            done = add_suggestion(
                load_spec(project.root),
                unit.name,
                origin=got.origin,
                scope=draft.scope,
                invariant=draft.invariant,
                reason=draft.reason,
            )
            print(f"    wrote {done.path.relative_to(project.root).as_posix()}")
    if args.write:
        print(
            "\nnext: read each record, then accept one with babregen add intent "
            f"{unit.name} --suggestion ID, or reject it in the record"
        )
    else:
        print(
            "\nnothing is written: --write lets babregen write the suggestion records"
        )
    return 0


def _live(args: argparse.Namespace) -> int:
    from babregen.write import add_evidence

    project, pages = _project(args)
    spec = load_spec(project.root)
    units = {name: unit.public for name, unit in spec.units.items()}
    got = signals_of(
        read_spans(Path(args.traces)), units, messages=args.messages, values=args.values
    )
    print(
        f"{len(got.found)} signals, {got.quiet} spans without an exception, "
        f"{got.foreign} spans of no unit"
    )
    planned, endpoint, _ = pages.local_model(project)
    model = args.model or planned or ("mock-model" if args.mock_model else "")
    client = LmStudioClient(endpoint, mock=args.mock_model)
    written = 0
    for number, signal in enumerate(got.found, 1):
        unit = spec.units[signal.unit]
        choice = choose_intent(
            client, model, signal, [(item.id, item.invariant) for item in unit.intent]
        )
        print(f"\n[{number}] {signal.key} {signal.unit}: {statement_of(signal)}")
        print(f"    intent: {choice.intent or 'none'}, verdict: {choice.verdict}")
        if not choice.intent:
            if not choice.read:
                print("    left out: the reply of the model could not be read")
                continue
            if not args.unstated:
                print(
                    "    left out: the model names no intent item (--unstated "
                    "writes such a signal as a record without one)"
                )
                continue
        elif choice.verdict == "conforms":
            print("    left out: the intent item promises this outcome")
            continue
        elif not signal.exception_type and choice.verdict != "violates":
            print("    left out: a call that returned is written only as a violation")
            continue
        if any(
            signal.key in seen.origin and seen.status == "observed"
            for seen in spec.evidence.values()
        ):
            print("    left out: an observed evidence record has this signal")
            continue
        if args.write:
            done = add_evidence(
                load_spec(project.root),
                signal.unit,
                choice.intent or None,
                origin=f"OpenTelemetry spans of a consumer, signal {signal.key}; "
                + (
                    f"the intent item and the verdict {choice.verdict}"
                    if choice.intent
                    else "no intent item named"
                )
                + f" by {choice.origin}",
                statement=statement_of(signal),
            )
            written += 1
            print(f"    wrote {done.path.relative_to(project.root).as_posix()}")
    if args.write:
        print(
            f"\n{written} evidence records written. Each is an observation: a person "
            "promotes or dismisses it. From babregen 0.32.0 on the commands are "
            "babregen observe promote and babregen observe dismiss"
        )
    else:
        print("\nnothing is written: --write lets babregen write the evidence records")
    return 0


def _export_otel(args: argparse.Namespace) -> int:
    out = Path(args.output) if args.output else None
    line = export_file(Path(args.run), out)
    if args.endpoint:
        print(f"posted the trace to {post_trace(line, args.endpoint, args.remote)}")
    if out is not None:
        print(f"wrote {out}")
    elif not args.endpoint:
        sys.stdout.write(line)
    return 0


def _diagnose(args: argparse.Namespace) -> int:
    project, pages = _project(args)
    if args.file and args.file != "-":
        path = Path(args.file)
        if "sealed" in path.resolve().parts:
            raise ConfigurationError(
                f"{args.file} lies below sealed/, which no command of this package opens"
            )
        with path.open("rb") as handle:
            handle.seek(max(0, path.stat().st_size - MAX_OUTPUT_FILE))
            text = handle.read().decode("utf-8", "replace")
    else:
        text = sys.stdin.read()
    if not text.strip():
        raise ValueError("there is no output to explain")
    reply = pages.coach_of(project, args.mock_model).diagnose(
        text, pages.situation_of(project, busy=False)
    )
    print(f"[{reply.source} / {reply.model}]\n{reply.content}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser of the ``babregen-slm`` command line."""
    parser = argparse.ArgumentParser(
        prog="babregen-slm",
        description="The graphical interface of babregen, with a small local language "
        "model as coach. Nothing leaves this machine.",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    parser.add_argument("--root", help="the project root (default: found from here)")
    sub = parser.add_subparsers(dest="command", required=True)

    def model(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--mock-model",
            action="store_true",
            help="answer with a fixed text and ask no model server",
        )

    begin = sub.add_parser(
        "start",
        help="the graphical interface: checks, prepares, asks for the approval of the "
        "agents and serves",
        description="Check git, uv, babregen and the project, create the environment "
        "of the project if it has none, ask on this terminal for the approval of the "
        "agents of regen/agents.toml, serve the interface of the project on 127.0.0.1 "
        "and open the browser. Nothing leaves this machine.",
    )
    begin.add_argument(
        "--port",
        type=int,
        default=None,
        metavar="N",
        help="port of the server for this run (default: machine.toml, else 8765); "
        "a port that is taken is an error",
    )
    begin.add_argument(
        "--no-browser",
        action="store_true",
        help="do not open the browser; print the address with the one-time token",
    )
    begin.add_argument(
        "--check",
        action="store_true",
        help="run the checks, load the configuration, print the address and serve nothing",
    )
    begin.add_argument(
        "--example",
        nargs="?",
        const=DEFAULT_EXAMPLES,
        default=None,
        metavar="DIR",
        help="for a person without a project: clone the examples of babregen into DIR "
        f"(default: ./{DEFAULT_EXAMPLES}, which must not exist), create their "
        "environment and start the project mathregen; asks before it runs anything",
    )
    model(begin)
    begin.set_defaults(handler=_start, own_checks=True)

    ask = sub.add_parser("ask", help="ask the coach about the next action of the study")
    ask.add_argument("question")
    model(ask)
    ask.set_defaults(handler=_ask)

    diagnose = sub.add_parser(
        "diagnose", help="let the coach explain the output of a failed command"
    )
    diagnose.add_argument(
        "file", nargs="?", help="a file with the output; standard input without it"
    )
    model(diagnose)
    diagnose.set_defaults(handler=_diagnose)

    suggest = sub.add_parser(
        "suggest",
        help="ask the local model for intent items of one unit; a suggestion is no "
        "intent item until a person accepts it",
        description="Send the source of one module and the invariants that its unit has "
        "to the model server on this machine and print the intent items that the model "
        "suggests. With --write babregen writes each as a suggestion record below "
        "regen/suggestions/, which is no part of the regeneration bundle. A person "
        "accepts one suggestion at a time: babregen add intent UNIT --suggestion ID.",
    )
    suggest.add_argument("unit", help="unit name or unique suffix, e.g. core.calc")
    suggest.add_argument(
        "--count",
        type=int,
        default=3,
        metavar="N",
        help=f"how many suggestions to ask for, from 1 to {MAX_COUNT} (default: 3)",
    )
    suggest.add_argument(
        "--write",
        action="store_true",
        help="let babregen write each suggestion as a record below regen/suggestions/",
    )
    model(suggest)
    suggest.set_defaults(handler=_suggest)

    live = sub.add_parser(
        "live",
        help="read the spans of a consumer as observations about intent items",
        description="Read a file of OpenTelemetry spans (OTLP JSON Lines) that a "
        "consumer of the project wrote. A span belongs to a unit by its attribute "
        "code.function.name. The spans that ended with an exception are grouped into "
        "signals, and the local model is asked which intent item each signal is about. "
        "With --write babregen writes an evidence record for a signal that an intent "
        "item does not promise. With --unstated a signal for which the model names no "
        "intent item is written as a record without one. An evidence record is no "
        "part of the regeneration bundle.",
    )
    live.add_argument("traces", metavar="TRACES", help="a file of OTLP JSON Lines")
    live.add_argument(
        "--messages",
        action="store_true",
        help="keep the message of the first exception of a signal: it reaches the "
        "model and the record, and it may hold a value of the consumer",
    )
    live.add_argument(
        "--values",
        action="store_true",
        help="keep the other attributes of the spans, for example an argument and a "
        "result that the consumer recorded, and read the spans that returned as well: "
        "they reach the model and the record",
    )
    live.add_argument(
        "--model", metavar="NAME", help="the model to ask instead of that of the plan"
    )
    live.add_argument(
        "--unstated",
        action="store_true",
        help="keep a signal for which the model names no intent item: it is written "
        "as an evidence record without an intent item (babregen 0.31.0)",
    )
    live.add_argument(
        "--write",
        action="store_true",
        help="let babregen write the evidence records below regen/evidence/",
    )
    model(live)
    live.set_defaults(handler=_live)

    export = sub.add_parser(
        "export-otel",
        help="write the events of a run as an OpenTelemetry trace (OTLP as JSON)",
        description="Turn events.jsonl of a run directory into one trace in the JSON "
        "encoding of the OpenTelemetry protocol. Without an option the trace is printed. "
        "A trace holds the steps, their seconds and their counts, never a prompt or a "
        "reply.",
    )
    export.add_argument(
        "run", metavar="RUN", help="a run directory with events.jsonl, or that file"
    )
    export.add_argument(
        "-o", "--output", metavar="FILE", help="write the trace to FILE (one line)"
    )
    export.add_argument(
        "--endpoint",
        metavar="URL",
        help="post the trace to a collector, for example http://127.0.0.1:4318",
    )
    export.add_argument(
        "--remote",
        action="store_true",
        help="allow a collector that is not this machine",
    )
    export.set_defaults(handler=_export_otel)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the exit code."""
    args = build_parser().parse_args(argv)
    try:
        if not getattr(args, "own_checks", False):
            require_babregen()  # `start` checks it in its own order, with one line each
        return args.handler(args)
    except USER_ERRORS as exc:
        print(f"babregen-slm: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
