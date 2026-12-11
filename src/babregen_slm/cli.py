"""Interactive CLI Copilot for babregen-slm.

Provides both one-shot subcommands (`init`, `status`, `preflight`, `next`,
`run`, `ask`, `diagnose`, `scrub-home`, `draft-deviation`, `web`) and an
interactive step-by-step REPL (`interactive`).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from babregen_slm import __version__
from babregen_slm.authoring import (
    IntentDraft,
    SchemaValidationError,
    SlmAuthor,
    apply_intent_to_unit_file,
    critique_vague_invariant,
    inspect_unit_ast,
    render_decision_toml,
    render_intent_toml,
    write_decision_file,
)
from babregen_slm.blinding import BlindingFirewall
from babregen_slm.coach import SlmCoach, render_protocol_draft
from babregen_slm.executor import ApprovalExecutor, format_command
from babregen_slm.invariants import (
    InvariantGuard,
    find_matching_download,
    scrub_home_leaks,
)
from babregen_slm.lmstudio import LmStudioClient
from babregen_slm.plan import load_study_plan
from babregen_slm.session import SessionStore
from babregen_slm.web import CockpitApp, make_server
from babregen_slm.workflow import WorkflowEngine, command_uses_lmstudio

_STATUS_ICON = {
    "done": "[x]",
    "current": "[>]",
    "blocked": "[!]",
    "pending": "[ ]",
    "optional": "[~]",
}


def _build_runtime(
    session_path: Path,
    *,
    mock_slm: bool = False,
) -> tuple[SessionStore, WorkflowEngine, BlindingFirewall, LmStudioClient, SlmCoach]:
    store = SessionStore(session_path)
    session = store.load()
    engine = WorkflowEngine(session)
    firewall = BlindingFirewall(session.gate_path)
    client = LmStudioClient(session.model.endpoint, mock=mock_slm)
    coach = SlmCoach(session, client, firewall)
    return store, engine, firewall, client, coach


def _warn_if_uninitialized(store: SessionStore) -> None:
    if not store.exists():
        print(
            f"Note: no session.toml found at {store.path} — using defaults.\n"
            "      Run `babregen-slm init --project-root <path> --model <id> --compute-sha` to save settings.\n"
        )


def _print_status(
    store: SessionStore,
    engine: WorkflowEngine,
    firewall: BlindingFirewall,
) -> None:
    _warn_if_uninitialized(store)
    plan = load_study_plan(engine.session)
    plan_label = str(plan.source_path) if plan.source_path else "default fallback"
    print("babregen-slm — 11-Stage Study Overview")
    print(f"  Project root : {engine.session.root_path}")
    print(f"  Study archive: {engine.session.study_dir}")
    print(f"  Plan source  : {plan_label}")
    print(f"  Model        : {engine.session.model.generator} (coach: {engine.session.model.effective_coach})")
    if firewall.is_gate_blinded():
        print("  BLINDING     : ACTIVE (gate/sealed/ strictly locked)")
    print()
    for st in engine.stages():
        icon = _STATUS_ICON.get(st.status, "[ ]")
        print(f"  {icon} {st.number:2d}. {st.title:<38} ({st.role}) — {st.detail}")
    print()
    act = engine.next_action()
    print(f"Next: Stage {act.stage_number} ({act.stage_id}) — {act.title}")
    if act.blockers:
        for b in act.blockers:
            print(f"  BLOCKER: {b}")


def _print_next(store: SessionStore, engine: WorkflowEngine) -> None:
    _warn_if_uninitialized(store)
    act = engine.next_action()
    print(f"=== Stage {act.stage_number}: {act.title} [Role: {act.role}] ===")
    print(act.explanation)
    if act.blinded:
        print("\n[BLINDING ACTIVE] gate/sealed/ is protected and will not be read.")
    if act.blockers:
        print("\nBlockers (must resolve before executing):")
        for b in act.blockers:
            print(f"  - {b}")
    if act.commands:
        print("\nPlanned deterministic command(s):")
        for idx, cmd in enumerate(act.commands, 1):
            kind = "MUTATES" if cmd.mutates_state else "READ-ONLY"
            print(f"  {idx}. [{kind}] {cmd.description} (digest {cmd.short_digest})")
            print(f"     cwd: {cmd.cwd}")
            print(f"     cmd: {cmd.display}")


def _cmd_show_config(args: argparse.Namespace) -> int:
    store = SessionStore(args.session)
    _warn_if_uninitialized(store)
    s = store.load()
    plan = load_study_plan(s)
    coding_rel, is_practice = s.resolve_coding_rel()
    sha_status = (
        f"{s.model.sha256[:12]}... (valid 64-hex)"
        if s.model.has_valid_sha()
        else "<missing — run `babregen-slm init --compute-sha`>"
    )
    print("babregen-slm — Resolved Study Configuration")
    print(f"  Session file  : {store.path} ({'saved' if store.exists() else 'defaults only'})")
    print(f"  Project root  : {s.root_path}")
    print(f"  Branch / Tag  : {s.branch} / {s.freeze_tag} (protocol: {s.protocol})")
    print(f"  Archive (A)   : {s.study_dir}")
    print(f"  Gate (G)      : {s.gate_rel}")
    print(f"  Coding (C)    : {coding_rel} ({'practice' if is_practice else 'rejected runs'}; practice_coding={s.practice_coding})")
    print(f"  Plan source   : {plan.source_path or 'default fallback'}")
    print(
        f"  Plan scope    : units={list(plan.units)}, seeds={len(plan.seeds)}, "
        f"repetitions={len(plan.repetitions)}, total_runs={plan.planned_run_count}, "
        f"controls={len(plan.controls)}, max_tries={plan.max_tries}"
    )
    print(f"  Endpoint      : {s.model.endpoint}")
    print(
        f"  Models        : generator={s.model.generator}, proposer={s.model.proposer}, "
        f"coach={s.model.effective_coach}"
    )
    print(f"  Model SHA-256 : {sha_status}")
    print(f"  GEN args      : {format_command(tuple(s.gen_args()))}")
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    store = SessionStore(args.session)
    session = store.load()
    if args.project_root:
        session.project_root = args.project_root
    if args.model:
        session.model.generator = args.model
        session.model.proposer = args.model
    if args.coach_model is not None:
        session.model.coach = args.coach_model
    if args.model_file:
        session.model.model_file = args.model_file
    if args.endpoint:
        session.model.endpoint = args.endpoint
    if args.sha256:
        session.model.sha256 = args.sha256
    if args.practice_coding is not None:
        session.practice_coding = args.practice_coding
    if args.compute_sha:
        digest = session.compute_or_get_sha256()
        print(f"Computed model SHA-256: {digest}")
    elif not session.model.has_valid_sha():
        recorded = session.read_recorded_sha256()
        if recorded:
            session.model.sha256 = recorded
            print(f"Loaded recorded model SHA-256 from setup/model-sha256.txt: {recorded}")
    saved = store.save(session)
    print(f"Saved session to {saved}")
    return 0


def _cmd_preflight(args: argparse.Namespace) -> int:
    store, engine, _fw, client, _coach = _build_runtime(args.session, mock_slm=args.mock_slm)
    _warn_if_uninitialized(store)
    guard = InvariantGuard(engine.session, lm_client=client)
    checks = guard.run_all()
    failed = 0
    for c in checks:
        tag = c.status.upper().ljust(4)
        print(f"[{tag}] {c.check_id}: {c.summary}")
        if c.remediation:
            print(f"       Fix: {c.remediation}")
        if c.status == "fail":
            failed += 1
    return 1 if failed else 0


def _cmd_run(args: argparse.Namespace) -> int:
    limit = getattr(args, "limit", None)
    if limit is not None and limit < 1:
        print("--limit must be a positive integer (>= 1).", file=sys.stderr)
        return 2
    store, engine, _fw, client, coach = _build_runtime(args.session, mock_slm=args.mock_slm)
    act = engine.next_action()
    _print_next(store, engine)
    if act.blockers:
        print("\nRefusing to execute while blockers exist.", file=sys.stderr)
        return 1
    if not act.commands:
        print("\nNo commands to execute for this step.")
        return 0

    commands = act.commands[:limit] if limit is not None else act.commands
    if limit is not None and len(act.commands) > len(commands):
        print(
            f"\nBatch limit active: running {len(commands)} of {len(act.commands)} planned command(s)."
        )

    executor = ApprovalExecutor(store.path.parent / "audit.jsonl", dry_run=args.dry_run)
    for cmd in commands:
        print(f"\n--> {cmd.description}")
        print(f"    {cmd.display}")
        approved = cmd.digest
        if cmd.mutates_state and not args.dry_run and not args.yes:
            answer = input(f"Approve execution (digest {cmd.short_digest})? [y/N] ").strip().lower()
            if answer not in ("y", "yes"):
                print("Skipped by user.")
                return 0
        uses_lms = command_uses_lmstudio(cmd) and not args.dry_run
        if uses_lms:
            client.set_generator_active(True)
        try:
            res = executor.execute(cmd, approved_digest=approved, stage_id=act.stage_id)
        finally:
            if uses_lms:
                client.set_generator_active(False)
        if res.stdout:
            print(res.stdout.rstrip())
        if not res.ok:
            print(f"Command failed (exit {res.returncode}).", file=sys.stderr)
            if res.stderr:
                print(res.stderr.rstrip(), file=sys.stderr)
            diag = coach.diagnose(res.stderr or res.stdout, act, engine.stages())
            print(f"\n--- Coach Diagnosis ({diag.source}/{diag.model}) ---")
            print(diag.content)
            return 1
    if limit is not None and len(act.commands) > len(commands):
        remaining = len(act.commands) - len(commands)
        print(
            f"\nCompleted batch of {len(commands)} command(s); {remaining} remaining. "
            "Re-run `babregen-slm run` to resume."
        )
    return 0


def _cmd_ask(args: argparse.Namespace) -> int:
    _store, engine, _fw, _client, coach = _build_runtime(args.session, mock_slm=args.mock_slm)
    question = " ".join(args.question).strip()
    reply = coach.ask(question, engine.next_action(), engine.stages())
    print(f"[{reply.source} / {reply.model}]\n{reply.content}")
    return 0


def _cmd_diagnose(args: argparse.Namespace) -> int:
    _store, engine, firewall, _client, coach = _build_runtime(args.session, mock_slm=args.mock_slm)
    target = Path(args.source)
    if target.is_file():
        firewall.assert_readable(target)
        text = target.read_text(encoding="utf-8", errors="replace")
    else:
        text = args.source
    reply = coach.diagnose(text, engine.next_action(), engine.stages())
    print(f"[{reply.source} / {reply.model}]\n{reply.content}")
    return 0


def _cmd_scrub_home(args: argparse.Namespace) -> int:
    _store, engine, firewall, _client, _coach = _build_runtime(args.session, mock_slm=args.mock_slm)
    modified, protected = scrub_home_leaks(
        engine.session.study_path,
        firewall=firewall,
        dry_run=not args.apply,
    )
    mode = "Scrubbed" if args.apply else "Would scrub (dry-run; pass --apply to modify)"
    print(f"{mode}: {len(modified)} log file(s)")
    for p in modified:
        print(f"  - {p}")
    if protected:
        print(f"Protected hash-bound file(s) NOT modified ({len(protected)}):")
        for p in protected:
            print(f"  ! {p} (investigate manually; hash-bound)")
    return 0


def _cmd_draft_deviation(args: argparse.Namespace) -> int:
    _store, _engine, _fw, _client, coach = _build_runtime(args.session, mock_slm=args.mock_slm)
    block = coach.draft_deviation(args.clause, " ".join(args.text), next_id=args.id)
    print(block, end="")
    return 0


def _cmd_draft_protocol(args: argparse.Namespace) -> int:
    store = SessionStore(args.session)
    session = store.load()
    print(render_protocol_draft(session), end="")
    return 0


def _cmd_draft_intent(args: argparse.Namespace) -> int:
    _store, engine, firewall, client, _coach = _build_runtime(args.session, mock_slm=args.mock_slm)
    author = SlmAuthor(engine.session, client, firewall)
    inspection = inspect_unit_ast(engine.session.root_path, args.unit, firewall=firewall)

    goal = (args.goal or "").strip()
    notes = (args.notes or "").strip()
    if not args.non_interactive:
        print(f"=== Interactive Intent Authoring for unit `{args.unit}` (Local SLM) ===")
        if inspection.public_signatures:
            print("Inspected public signatures (AST-only, no code imported):")
            for sig in inspection.public_signatures[:8]:
                print(f"  - {sig}")
        if inspection.existing_intent_ids:
            print("Existing intent IDs: " + ", ".join(inspection.existing_intent_ids))
        if not goal:
            goal = input("\n1. What core promise(s) must this unit keep after deletion & rebuild? ").strip()
        if not notes:
            notes = input("2. Any edge cases, error types, or boundary constraints? (Enter to skip) ").strip()

    if not goal:
        goal = f"Preserve the documented contract of `{args.unit}`."

    try:
        proposed, source, model = author.suggest_intent_items(
            args.unit, goal, inspection=inspection, extra_notes=notes
        )
    except PermissionError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    accepted: list[IntentDraft] = []
    if args.non_interactive:
        accepted = list(proposed)
    else:
        print(f"\nProposed {len(proposed)} advisory [[intent]] draft(s) [{source} / {model}]:")
        queue = list(proposed)
        idx = 0
        while idx < len(queue):
            item = queue[idx]
            print(f"\n--- Candidate {idx + 1}/{len(queue)}: {item.id} ({item.scope}) ---")
            print(f"  invariant  : {item.invariant}")
            print(f"  reason     : {item.reason}")
            if item.evaluations:
                print(f"  evaluations: {', '.join(item.evaluations)}")
            critiques = critique_vague_invariant(item.invariant)
            for crit in critiques:
                print(f"  [critique] {crit}")
            choice = input("Action: [a]ccept, [e]dit, [d]rop, [m]ore edge cases, [f]inish? [a] ").strip().lower() or "a"
            if choice in ("f", "finish"):
                break
            if choice in ("m", "more"):
                more, m_src, m_mod = author.suggest_edge_cases(
                    args.unit, accepted + queue, inspection=inspection
                )
                print(f"Added {len(more)} edge-case suggestion(s) [{m_src} / {m_mod}].")
                queue.extend(more)
                continue
            if choice in ("d", "drop"):
                idx += 1
                continue
            if choice in ("e", "edit"):
                new_id = input(f"  id [{item.id}]: ").strip() or item.id
                new_scope = input(f"  scope [{item.scope}]: ").strip() or item.scope
                new_inv = input(f"  invariant [{item.invariant}]: ").strip() or item.invariant
                new_rsn = input(f"  reason [{item.reason}]: ").strip() or item.reason
                ev_default = ", ".join(item.evaluations)
                new_ev_raw = input(f"  evaluations [{ev_default}]: ").strip()
                new_ev = (
                    tuple(e.strip() for e in new_ev_raw.split(",") if e.strip())
                    if new_ev_raw
                    else item.evaluations
                )
                item = IntentDraft(
                    id=new_id,
                    scope=new_scope,
                    invariant=new_inv,
                    reason=new_rsn,
                    evaluations=new_ev,
                    decisions=item.decisions,
                )
            accepted.append(item)
            idx += 1

    if not accepted:
        print("No intent items accepted.")
        return 0

    try:
        rendered = render_intent_toml(accepted, existing_ids=inspection.existing_intent_ids)
    except SchemaValidationError as exc:
        print(f"Schema validation failed: {exc}", file=sys.stderr)
        return 1

    print(f"\n# Validated babregen [[intent]] TOML [{source} / {model}]:")
    print(rendered, end="")

    if args.write:
        target = engine.session.root_path / "regen" / "units" / f"{args.unit}.toml"
        if args.dry_run:
            print(f"[DRY-RUN] Would append {len(accepted)} item(s) to {target}")
            return 0
        if not args.yes:
            ans = input(f"Append {len(accepted)} item(s) to {target}? [y/N] ").strip().lower()
            if ans not in ("y", "yes"):
                print("Write cancelled by user.")
                return 0
        apply_intent_to_unit_file(target, accepted, dry_run=False)
        print(f"Updated {target} with {len(accepted)} validated [[intent]] item(s).")
        print("Next: run `uv run babregen check --strict` to verify evaluation links.")
    return 0


def _cmd_draft_decision(args: argparse.Namespace) -> int:
    _store, engine, firewall, client, _coach = _build_runtime(args.session, mock_slm=args.mock_slm)
    author = SlmAuthor(engine.session, client, firewall)

    title = (args.title or "").strip()
    driver = (args.driver or "").strip()
    decision_text = (args.decision or "").strip()
    if not args.non_interactive:
        if not title:
            title = input("Decision title (one line): ").strip()
        if not driver:
            driver = input("Driver (what forced this decision, one paragraph): ").strip()
        if not decision_text:
            decision_text = input("Decision (what was decided and what it protects, one paragraph): ").strip()

    try:
        draft, source, model = author.suggest_decision_draft(
            args.id,
            title,
            driver,
            decision_text,
            approved_by=args.approved_by,
            evidence=tuple(args.evidence or ()),
            review_after=args.review_after or "",
        )
        rendered = render_decision_toml(draft)
    except SchemaValidationError as exc:
        print(f"Schema validation failed: {exc}", file=sys.stderr)
        return 1

    print(f"# Validated regen/decisions/{draft.decision_id}.toml [{source} / {model}]:")
    print(rendered, end="")
    print(
        f"# Reminder: cite `{draft.decision_id}` in regen/architecture.toml or a unit's "
        "[[intent]].decisions to avoid COMPACT06."
    )

    if args.write:
        target = engine.session.root_path / "regen" / "decisions" / f"{draft.decision_id}.toml"
        if args.dry_run:
            print(f"[DRY-RUN] Would write {target}")
            return 0
        if not args.yes:
            ans = input(f"Write decision record to {target}? [y/N] ").strip().lower()
            if ans not in ("y", "yes"):
                print("Write cancelled by user.")
                return 0
        write_decision_file(target, draft, dry_run=False)
        print(f"Wrote {target}.")
    return 0


def _cmd_suggest_evals(args: argparse.Namespace) -> int:
    _store, engine, firewall, client, _coach = _build_runtime(args.session, mock_slm=args.mock_slm)
    author = SlmAuthor(engine.session, client, firewall)
    inspection = inspect_unit_ast(engine.session.root_path, args.unit, firewall=firewall)
    text, source, model = author.suggest_evaluations(
        args.unit, inspection.existing_items, inspection=inspection
    )
    print(f"[{source} / {model}]\n{text}")
    return 0


def _cmd_find_intake(args: argparse.Namespace) -> int:
    downloads_dir = Path(args.downloads_dir).expanduser()
    matched, candidates = find_matching_download(
        downloads_dir,
        args.prefix,
        expected_hash8=args.hash8 or None,
    )
    if matched is None:
        print(
            f"No matching `{args.prefix}-*.toml` found in {downloads_dir}"
            + (f" for hash8 `{args.hash8}`" if args.hash8 else "")
            + f" ({len(candidates)} candidate(s) scanned).",
            file=sys.stderr,
        )
        return 1
    print(str(matched))
    return 0


def _cmd_web(args: argparse.Namespace) -> int:
    store = SessionStore(args.session)
    app = CockpitApp(store, dry_run=not args.live, mock_slm=args.mock_slm)
    server = make_server(app, host="127.0.0.1", port=args.port)
    mode = "LIVE" if args.live else "DRY-RUN (pass --live to execute commands)"
    print(f"babregen-slm Cockpit running at http://127.0.0.1:{args.port}/ [{mode}]")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


def _cmd_interactive(args: argparse.Namespace) -> int:
    store, engine, firewall, _client, coach = _build_runtime(args.session, mock_slm=args.mock_slm)
    _print_status(store, engine, firewall)
    print("Interactive Copilot — commands: [s]tatus, [c]onfig, [n]ext, [p]reflight, [r]un, [a]sk <q>, [q]uit")
    while True:
        try:
            line = input("\nbabregen-slm> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if not line:
            continue
        cmd, _, rest = line.partition(" ")
        cmd = cmd.lower()
        if cmd in ("q", "quit", "exit"):
            return 0
        if cmd in ("s", "status"):
            store, engine, firewall, _client, coach = _build_runtime(args.session, mock_slm=args.mock_slm)
            _print_status(store, engine, firewall)
        elif cmd in ("c", "config"):
            _cmd_show_config(args)
        elif cmd in ("n", "next"):
            _print_next(store, engine)
        elif cmd in ("p", "preflight"):
            _cmd_preflight(args)
        elif cmd in ("r", "run"):
            run_ns = argparse.Namespace(
                session=args.session,
                mock_slm=args.mock_slm,
                dry_run=args.dry_run,
                yes=False,
                limit=None,
            )
            _cmd_run(run_ns)
        elif cmd in ("a", "ask"):
            if not rest.strip():
                print("Usage: ask <your question>")
                continue
            reply = coach.ask(rest.strip(), engine.next_action(), engine.stages())
            print(f"\n[{reply.source} / {reply.model}]\n{reply.content}")
        else:
            # Treat free-form input as a question for the SLM Coach
            reply = coach.ask(line, engine.next_action(), engine.stages())
            print(f"\n[{reply.source} / {reply.model}]\n{reply.content}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="babregen-slm",
        description="Local SLM-guided interactive orchestrator & coach for babregen studies.",
    )
    parser.add_argument("--version", action="version", version=f"babregen-slm {__version__}")
    parser.add_argument(
        "--session",
        type=Path,
        default=SessionStore.default_path(),
        help="Path to persistent session.toml (default: ./.babregen-slm/session.toml)",
    )
    parser.add_argument(
        "--mock-slm",
        action="store_true",
        help="Use deterministic mock SLM replies instead of calling LM Studio HTTP",
    )

    sub = parser.add_subparsers(dest="subcommand")

    p_init = sub.add_parser("init", help="Initialize or update persistent session.toml")
    p_init.add_argument("--project-root", help="Path to mathregen study package folder")
    p_init.add_argument("--model", help="LM Studio model identifier (e.g. qwen4-35b-a3b)")
    p_init.add_argument("--coach-model", help="Optional smaller companion coach model ID")
    p_init.add_argument("--model-file", help="Path to GGUF model weights file")
    p_init.add_argument("--endpoint", help="Loopback LM Studio URL (default http://127.0.0.1:1234)")
    p_init.add_argument("--sha256", help="Explicit 64-hex model SHA-256")
    p_init.add_argument("--compute-sha", action="store_true", help="Compute SHA-256 of model-file")
    p_init.add_argument(
        "--practice-coding",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Enable/disable optional Stage 10 practice coding when 0 runs are rejected",
    )
    p_init.set_defaults(func=_cmd_init)

    p_status = sub.add_parser("status", help="Show 11-stage study status and next step")
    p_status.set_defaults(
        func=lambda a: (_print_status(*_build_runtime(a.session, mock_slm=a.mock_slm)[:3]) or 0)
    )

    p_cfg = sub.add_parser(
        "show-config",
        help="Show resolved session paths (A, G, C), active plan source, and GEN args",
    )
    p_cfg.set_defaults(func=_cmd_show_config)

    p_pre = sub.add_parser("preflight", help="Run all deterministic invariant & LM Studio checks")
    p_pre.set_defaults(func=_cmd_preflight)

    p_next = sub.add_parser("next", help="Show detailed next step with exact argv & SHA digests")
    p_next.set_defaults(
        func=lambda a: (_print_next(*_build_runtime(a.session, mock_slm=a.mock_slm)[:2]) or 0)
    )

    p_run = sub.add_parser("run", help="Execute next stage commands with approval gating")
    p_run.add_argument("--dry-run", action="store_true", help="Preview commands without running")
    p_run.add_argument("--yes", action="store_true", help="Auto-confirm approvals (non-interactive)")
    p_run.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Run at most N commands from the current stage (useful for Stage 7 batches)",
    )
    p_run.set_defaults(func=_cmd_run)

    p_ask = sub.add_parser("ask", help="Ask the local SLM Coach about the current stage")
    p_ask.add_argument("question", nargs="+", help="Question text")
    p_ask.set_defaults(func=_cmd_ask)

    p_diag = sub.add_parser("diagnose", help="Diagnose an error message or log file")
    p_diag.add_argument("source", help="Path to a log file OR literal error text")
    p_diag.set_defaults(func=_cmd_diagnose)

    p_scrub = sub.add_parser("scrub-home", help="Scan/scrub $HOME in non-hash-bound archive logs")
    p_scrub.add_argument("--apply", action="store_true", help="Modify scrubbable logs in place")
    p_scrub.set_defaults(func=_cmd_scrub_home)

    p_dev = sub.add_parser("draft-deviation", help="Draft a deviations.toml block")
    p_dev.add_argument("--clause", type=int, required=True, help="Protocol clause number (1-13)")
    p_dev.add_argument("--id", default="D1", help="Deviation ID (e.g. D1)")
    p_dev.add_argument("text", nargs="+", help="Description of what happened")
    p_dev.set_defaults(func=_cmd_draft_deviation)

    p_proto = sub.add_parser(
        "draft-protocol",
        help="Render a 13-clause protocol record draft synchronized with session.toml and plan.toml",
    )
    p_proto.set_defaults(func=_cmd_draft_protocol)

    p_intent = sub.add_parser(
        "draft-intent",
        help="Interactively draft validated [[intent]] items for regen/units/<stem>.toml via local SLM",
    )
    p_intent.add_argument("--unit", required=True, help="Unit stem (e.g. fibonacci or core.calc)")
    p_intent.add_argument("--goal", default="", help="Core requirement or contract summary")
    p_intent.add_argument("--notes", default="", help="Additional edge cases or constraints")
    p_intent.add_argument(
        "--non-interactive",
        action="store_true",
        help="Print proposed validated TOML without interactive prompts",
    )
    p_intent.add_argument(
        "--write",
        action="store_true",
        help="Append accepted [[intent]] items to regen/units/<unit>.toml (with confirmation)",
    )
    p_intent.add_argument("--dry-run", action="store_true", help="Preview --write without modifying disk")
    p_intent.add_argument("--yes", action="store_true", help="Auto-confirm --write prompt")
    p_intent.set_defaults(func=_cmd_draft_intent)

    p_dec = sub.add_parser(
        "draft-decision",
        help="Interactively draft a validated regen/decisions/<id>.toml provenance record via local SLM",
    )
    p_dec.add_argument("--id", required=True, help="Decision ID (file stem under regen/decisions/)")
    p_dec.add_argument("--title", default="", help="One-line decision title")
    p_dec.add_argument("--driver", default="", help="Single-paragraph driver")
    p_dec.add_argument("--decision", default="", help="Single-paragraph decision")
    p_dec.add_argument("--approved-by", default="maintainer", help="Approver name")
    p_dec.add_argument(
        "--evidence",
        action="append",
        default=[],
        help="Evidence ref prefixed with file:, commit:, KB:, or url: (repeatable)",
    )
    p_dec.add_argument("--review-after", default="", help="Optional review date (YYYY-MM-DD)")
    p_dec.add_argument("--non-interactive", action="store_true", help="Skip interactive prompts")
    p_dec.add_argument("--write", action="store_true", help="Write regen/decisions/<id>.toml")
    p_dec.add_argument("--dry-run", action="store_true", help="Preview --write without modifying disk")
    p_dec.add_argument("--yes", action="store_true", help="Auto-confirm --write prompt")
    p_dec.set_defaults(func=_cmd_draft_decision)

    p_evals = sub.add_parser(
        "suggest-evals",
        help="Suggest durable @pytest.mark.regen test outlines from a unit's [[intent]] items",
    )
    p_evals.add_argument("--unit", required=True, help="Unit stem (e.g. fibonacci)")
    p_evals.set_defaults(func=_cmd_suggest_evals)

    p_intake = sub.add_parser(
        "find-intake",
        help="Locate an unambiguous downloaded gate/coding review TOML by exact hash8",
    )
    p_intake.add_argument(
        "--prefix",
        required=True,
        help="Filename prefix (e.g. gate-blind, gate-second, gate-third, coding-own, coding-final)",
    )
    p_intake.add_argument("--hash8", default="", help="Expected 8-character hex hash in filename")
    p_intake.add_argument(
        "--downloads-dir",
        default="~/Downloads",
        help="Directory to scan (default: ~/Downloads)",
    )
    p_intake.set_defaults(func=_cmd_find_intake)

    p_web = sub.add_parser("web", help="Launch the local 127.0.0.1 Web Cockpit")
    p_web.add_argument("--port", type=int, default=8765, help="Localhost port (default 8765)")
    p_web.add_argument("--live", action="store_true", help="Allow real command execution (default dry-run)")
    p_web.set_defaults(func=_cmd_web)

    p_int = sub.add_parser("interactive", help="Launch the interactive CLI Copilot REPL")
    p_int.add_argument("--dry-run", action="store_true", help="Run commands in dry-run mode")
    p_int.set_defaults(func=_cmd_interactive)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "subcommand", None):
        args.dry_run = True
        return _cmd_interactive(args)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
