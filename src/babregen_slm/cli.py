# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The command line of babregen-slm.

    babregen-slm [--root DIR] start [--port N] [--no-browser] [--check] [--mock-model]
                 [--example [DIR]]
    babregen-slm [--root DIR] ask QUESTION [--mock-model]
    babregen-slm [--root DIR] diagnose [FILE] [--mock-model]
    babregen-slm export-otel RUN [-o FILE] [--endpoint URL] [--remote]

``start`` is the one command for the graphical interface: it checks the tools and the
project, prepares the environment, asks for the approval of the agents on the terminal and
serves the pages of a study on this machine. ``ask`` and ``diagnose`` are the coach for a
terminal. ``export-otel`` writes the events of a run as an OpenTelemetry trace. No command
runs a step of a study; the interface does that by a button, and
babregen does it in a terminal. A problem of the input is printed as
``babregen-slm: <message>`` with exit code 2, never as a traceback.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from babregen._tools import ConfigurationError, ExternalToolError
from babregen.spec import SpecError, find_repo_root

from babregen_slm import __version__
from babregen_slm.lmstudio import NonLocalEndpointError
from babregen_slm.otel import export_file, post_trace
from babregen_slm.preflight import UnsupportedBabregen, require_babregen
from babregen_slm.start import DEFAULT_EXAMPLES, start

__all__ = ["USER_ERRORS", "build_parser", "main"]

USER_ERRORS = (
    SpecError,
    FileNotFoundError,
    ConfigurationError,
    ExternalToolError,
    NonLocalEndpointError,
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
        if {"sealed", "proposals"} & set(path.resolve().parts):
            raise ConfigurationError(
                f"{args.file} lies below sealed/ or proposals/, which no command of "
                "this package opens"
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
