# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The command line of babregen-slm.

    babregen-slm [--root DIR] web [--port N] [--no-browser] [--approve] [--check] [--mock-model]
    babregen-slm [--root DIR] preflight
    babregen-slm [--root DIR] ask QUESTION [--mock-model]
    babregen-slm [--root DIR] diagnose [FILE] [--mock-model]
    babregen-slm [--root DIR] draft-deviation --clause N --text T [--id ID] [--mock-model]
    babregen-slm [--root DIR] draft-intent UNIT --goal T [--notes T] [--write] [--dry-run]
    babregen-slm [--root DIR] draft-decision ID --title T --driver T --decision T
                 --approved-by NAME [--write] [--cite] [--dry-run]
    babregen-slm [--root DIR] suggest-evals UNIT

``web`` is the graphical interface: it serves the pages of a study on this machine. The
other commands are the coach and the drafts for a terminal. No command runs a step of a
study; the interface does that by a button, and babregen does it in a terminal. A problem
of the input is printed as ``babregen-slm: <message>`` with exit code 2, never as a
traceback.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from babregen._tools import ConfigurationError, ExternalToolError
from babregen.spec import SpecError, find_repo_root, load_spec

from babregen_slm import __version__
from babregen_slm.authoring import (
    DecisionDraft,
    SchemaValidationError,
    SlmAuthor,
    critique_vague_invariant,
    inspect_unit_ast,
    render_decision_toml,
    render_intent_toml,
    write_decision,
    write_intents,
)
from babregen_slm.lmstudio import LmStudioClient, NonLocalEndpointError
from babregen_slm.preflight import (
    UnsupportedBabregen,
    require_babregen,
    require_pinned_babregen,
    run_preflight,
)

__all__ = ["USER_ERRORS", "build_parser", "main"]

USER_ERRORS = (
    SpecError,
    FileNotFoundError,
    ConfigurationError,
    ExternalToolError,
    NonLocalEndpointError,
    SchemaValidationError,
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


def _web(args: argparse.Namespace) -> int:
    from babregen_slm import ui

    root = _root(args)
    if args.approve:
        from babregen_slm.ui.agents import approve

        approve(root)
        return 0
    require_pinned_babregen(root)
    if args.check:
        print(ui.check(root, args.port))
        return 0
    ui.serve(
        root, args.port, open_browser=not args.no_browser, mock_model=args.mock_model
    )
    return 0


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


def _local(project):
    """The generator of the plan (``None`` if it names none) and the endpoint of the
    machine."""
    from babregen import studyplan

    from babregen_slm.ui import coach_pages, config

    try:
        local = config.load_machine(project.state_dir).local
    except ConfigurationError:
        local = config.LocalOptions()
    try:
        plan = studyplan.load_ui(project.root).plan
    except ConfigurationError:
        plan = None
    made = plan.generator if plan is not None else None
    return made, local.endpoint or coach_pages.DEFAULT_ENDPOINT


def _ask(args: argparse.Namespace) -> int:
    project, pages = _project(args)
    reply = pages.coach_of(project, args.mock_model).ask(
        args.question, pages.situation_of(project, busy=False)
    )
    print(f"[{reply.source} / {reply.model}]\n{reply.content}")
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


def _draft_deviation(args: argparse.Namespace) -> int:
    project, pages = _project(args)
    draft = pages.coach_of(project, args.mock_model).draft_deviation(
        args.clause, args.text, args.id
    )
    print("# Your words, as an entry of deviations.toml. Nothing was written.")
    print(draft.block, end="")
    if draft.suggestion:
        print("\n# A wording that the model proposes. It is no part of the entry:")
        print(f"# {draft.suggestion}")
    return 0


def _author(args: argparse.Namespace):
    project, _ = _project(args)
    made, endpoint = _local(project)
    return project, SlmAuthor(
        LmStudioClient(endpoint, mock=args.mock_model), made.model if made else None
    )


def _confirmed(args: argparse.Namespace, question: str, source: str) -> bool:
    """Whether the person agrees to the write. A draft that a model worded is written only
    after a yes on a terminal: ``--yes`` would write text that nobody has read."""
    by_model = source == "lmstudio"
    if args.yes and not by_model:
        return True
    if not sys.stdin.isatty():
        raise ConfigurationError(
            "a draft that the model worded is written only after a yes on a terminal"
            if by_model
            else "a record is written only after a yes on a terminal, or with --yes"
        )
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def _draft_intent(args: argparse.Namespace) -> int:
    project, author = _author(args)
    inspection = inspect_unit_ast(project.root, args.unit)
    items, source, model = author.suggest_intent_items(
        args.unit, args.goal, inspection=inspection, extra_notes=args.notes or ""
    )
    print(f"# {len(items)} drafts of intent items [{source} / {model or 'no model'}].")
    print("# A draft is a proposal: read it, and keep what you would defend.")
    for item in items:
        for remark in critique_vague_invariant(item.invariant):
            print(f"# {item.id}: {remark}")
    print(
        render_intent_toml(items, existing_ids=inspection.existing_intent_ids), end=""
    )
    if not (args.write or args.dry_run):
        return 0
    spec = load_spec(project.root)
    if not args.dry_run and not _confirmed(
        args, f"Append {len(items)} items to the record of {args.unit}?", source
    ):
        print("Nothing was written.")
        return 0
    for done in write_intents(spec, args.unit, items, dry_run=args.dry_run):
        where = done.path.relative_to(project.root).as_posix()
        print(f"{'would append to' if args.dry_run else 'appended to'} {where}")
    print("next: uv run babregen check --strict")
    return 0


def _draft_decision(args: argparse.Namespace) -> int:
    project, author = _author(args)
    draft, source, model = author.suggest_decision_draft(
        args.id,
        args.title,
        args.driver,
        args.decision,
        approved_by=args.approved_by,
        evidence=tuple(args.evidence or ()),
        review_after=args.review_after or "",
    )
    if not isinstance(
        draft, DecisionDraft
    ):  # pragma: no cover - the author returns one
        raise SchemaValidationError("the draft of the decision could not be made")
    print(
        f"# A draft of regen/decisions/{draft.decision_id}.toml [{source} / {model}]."
    )
    print(render_decision_toml(draft), end="")
    if not (args.write or args.dry_run):
        return 0
    spec = load_spec(project.root)
    if not args.dry_run and not _confirmed(
        args, f"Create regen/decisions/{draft.decision_id}.toml?", source
    ):
        print("Nothing was written.")
        return 0
    done = write_decision(spec, draft, cite=args.cite, dry_run=args.dry_run)
    where = done.path.relative_to(project.root).as_posix()
    print(f"{'would create' if args.dry_run else 'created'} {where}")
    if done.next:
        print(f"next: {done.next}")
    return 0


def _suggest_evals(args: argparse.Namespace) -> int:
    project, author = _author(args)
    inspection = inspect_unit_ast(project.root, args.unit)
    text, source, model = author.suggest_evaluations(
        args.unit, inspection.existing_items, inspection=inspection
    )
    print(f"[{source} / {model or 'no model'}]\n{text}")
    return 0


def _preflight(args: argparse.Namespace) -> int:
    from babregen import studyplan

    from babregen_slm.ui.project import Project

    project = Project.open(_root(args))
    made, endpoint = _local(project)
    try:
        study = studyplan.load_ui(project.root).study_dir
    except ConfigurationError:
        study = ""
    results = run_preflight(
        project.root,
        (made.model or None) if made else None,
        made.context_length if made else None,
        None if args.no_server else LmStudioClient(endpoint, timeout=5.0),
        study,
    )
    for result in results:
        print(f"{result.status:4} {result.check_id}: {result.summary}")
        if result.remediation:
            print(f"     {result.remediation}")
    failed = sum(result.status == "fail" for result in results)
    print(f"preflight: {len(results)} checks, {failed} failed")
    return 1 if failed else 0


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

    web = sub.add_parser(
        "web",
        help="the graphical interface: the study, its steps, the gate and the coding",
        description="Serve the interface of this project on 127.0.0.1 and open the "
        "browser. It needs a git repository. Nothing leaves this machine.",
    )
    web.add_argument(
        "--port",
        type=int,
        default=None,
        metavar="N",
        help="port of the server for this run (default: machine.toml, else 8765); "
        "a port that is taken is an error",
    )
    web.add_argument(
        "--no-browser",
        action="store_true",
        help="do not open the browser; print the address with the one-time token",
    )
    web.add_argument(
        "--approve",
        action="store_true",
        help="show each command of regen/agents.toml and approve it, once, in this "
        "terminal; a button runs only an approved command",
    )
    web.add_argument(
        "--check",
        action="store_true",
        help="load the configuration, print the address and serve nothing",
    )
    model(web)
    web.set_defaults(handler=_web)

    pre = sub.add_parser(
        "preflight", help="check the tools, babregen and the model server"
    )
    pre.add_argument(
        "--no-server", action="store_true", help="do not ask the model server"
    )
    pre.set_defaults(handler=_preflight)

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

    deviation = sub.add_parser(
        "draft-deviation", help="print an entry of deviations.toml from your words"
    )
    deviation.add_argument("--clause", type=int, required=True)
    deviation.add_argument("--text", required=True, help="what happened")
    deviation.add_argument("--id", default="D1")
    model(deviation)
    deviation.set_defaults(handler=_draft_deviation)

    def writes(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--write", action="store_true", help="write through babregen, after a yes"
        )
        command.add_argument(
            "--dry-run", action="store_true", help="let babregen check, write nothing"
        )
        command.add_argument(
            "--yes",
            action="store_true",
            help="do not ask before writing (not for a draft that a model worded)",
        )

    intent = sub.add_parser("draft-intent", help="draft intent items for a unit")
    intent.add_argument("unit")
    intent.add_argument("--goal", required=True, help="what the unit must keep true")
    intent.add_argument("--notes", help="edge cases and errors to cover")
    writes(intent)
    model(intent)
    intent.set_defaults(handler=_draft_intent)

    decision = sub.add_parser("draft-decision", help="draft a decision record")
    decision.add_argument("id")
    decision.add_argument("--title", required=True)
    decision.add_argument("--driver", required=True)
    decision.add_argument("--decision", required=True)
    decision.add_argument("--approved-by", required=True)
    decision.add_argument("--evidence", action="append")
    decision.add_argument(
        "--review-after", type=lambda s: date.fromisoformat(s).isoformat()
    )
    decision.add_argument("--cite", action="store_true")
    writes(decision)
    model(decision)
    decision.set_defaults(handler=_draft_decision)

    evals = sub.add_parser("suggest-evals", help="outline evaluations for a unit")
    evals.add_argument("unit")
    model(evals)
    evals.set_defaults(handler=_suggest_evals)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return the exit code."""
    args = build_parser().parse_args(argv)
    try:
        require_babregen()
        return args.handler(args)
    except USER_ERRORS as exc:
        print(f"babregen-slm: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
