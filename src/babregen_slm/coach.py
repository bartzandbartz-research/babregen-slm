"""Bounded local SLM Coach with deterministic troubleshooting fallback.

The Coach NEVER executes commands or chooses CLI flags. It receives only:
- Compact current-stage context (strictly sanitized by BlindingFirewall)
- A single user question or sanitized stderr snippet

If LM Studio is unavailable (e.g., Stage 1 before installation, or busy during
a `--parallel 1` generator run), it seamlessly falls back to a deterministic
knowledge base covering the 24+ documented babregen failure modes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from babregen_slm.blinding import BlindingFirewall
from babregen_slm.lmstudio import ChatReply, LmStudioClient, LmStudioError
from babregen_slm.plan import ResolvedStudyPlan, load_study_plan
from babregen_slm.session import StudySession
from babregen_slm.workflow import NextAction, StageSummary

SYSTEM_PROMPT = """\
You are a concise, accurate local assistant guiding a user through a `babregen`
regenerative-software study.

Strict rules:
1. You NEVER execute commands, edit files, or override `babregen`'s deterministic checks.
2. You MUST preserve mutation-gate blinding: NEVER speculate about or ask to read
   anything under `gate/sealed/` (`first.toml`, `second.toml`, `assignment.toml`).
3. Keep answers short (under 180 words), concrete, and grounded ONLY in the provided
   study state and troubleshooting facts. Do not invent CLI flags.
4. When a user hits an error, state: (a) likely cause, (b) exact safe recovery step.
"""


@dataclass(frozen=True)
class TroubleRule:
    rule_id: str
    pattern: re.Pattern[str]
    cause: str
    fix: str


# Deterministic knowledge base built directly from full-workflow-setup.qmd
# (§sec-fw-trouble) and full-workflow-terminal.qmd (§sec-fw-trouble).
TROUBLE_KB: tuple[TroubleRule, ...] = (
    TroubleRule(
        "COMPACT06",
        re.compile(r"COMPACT06|no intent item references this decision", re.I),
        "`babregen new-decision` was run without `--cite`, so `regen/architecture.toml` does not cite the protocol record.",
        "Before the freeze commit: remove the decision file and re-run `new-decision` with `--cite`. After the freeze: add the decision ID to `regen/architecture.toml`, run `babregen check --strict`, and make a dedicated citation commit without moving the freeze tag.",
    ),
    TroubleRule(
        "LMS_DUPLICATE",
        re.compile(r":2\b|loaded twice|second lms load", re.I),
        "`lms load` never replaces an already-loaded model; calling it twice loads a duplicate (`<model>:2`) consuming another ~36 GB RAM.",
        "Run `lms ps` to inspect identifiers and unload the duplicate with `lms unload \"<model>:2\"`.",
    ),
    TroubleRule(
        "WRONG_CWD",
        re.compile(r"regen/regen|pathspec.*did not match|templates/study.*No such file", re.I),
        "A git or file command was run from inside `regen/` or the parent repo instead of the package root (`.../mathregen`).",
        "Ensure commands execute in `project_root` (the folder containing `pyproject.toml`, `regen/`, `src/`, `tests/`). `babregen-slm` pins `cwd` automatically.",
    ),
    TroubleRule(
        "DIRTY_TREE",
        re.compile(r"dirty working tree|changed file|uncommitted|refuses a working tree", re.I),
        "`babregen local` refuses to run when tracked files differ from HEAD (only untracked files under `regen/runs/` are allowed between freeze and the machine commit).",
        "Run `git status --short`. Restore accidental edits to tracked files with `git restore <file>` rather than committing mid-study.",
    ),
    TroubleRule(
        "QWEN4_REASONING",
        re.compile(r"template qwen4.*reasoning|empty think block|no_module", re.I),
        "`--template qwen4` requires `--reasoning off` because LM Studio omits closing `</think>` tags in completions.",
        "Keep `template = \"qwen4\"` and `reasoning = \"off\"` in `session.toml`.",
    ),
    TroubleRule(
        "OLD_BABREGEN",
        re.compile(r"invalid choice: 'qwen4'|version.*below 0\.11|BABREGEN_VERSION_MISMATCH|outside supported range", re.I),
        "The project's `babregen` CLI version is outside the supported `0.11.x` contract (often because the clone was not checked out at `babregen-v0.11.0` or `uv sync` was skipped).",
        "Clone with `--branch babregen-v0.11.0`, switch to branch `study`, and run `uv sync` (then verify `uv run babregen --version`).",
    ),
    TroubleRule(
        "MACHINE_NOT_COMMITTED",
        re.compile(r"machine part is not committed|not all reproduced", re.I),
        "`gate start` and `coding start` require all runs to be rescored (`babregen rescore`) and the machine archive committed first.",
        "Complete Stage 8: run `babregen rescore`, scrub `$HOME` in non-hash-bound logs, run `babregen check --strict`, and commit `regen/runs/study`.",
    ),
    TroubleRule(
        "NO_REJECTED_RUNS",
        re.compile(r"no run directory was given", re.I),
        "No regeneration run was rejected (`accepted = false`), so the study has no real coding to perform.",
        "This is a valid study result (`babregen report` prints 'not done' for coding). Optionally run a practice coding in `regen/runs/study/practice/coding` on `controls/fibonacci_binet`.",
    ),
    TroubleRule(
        "INTAKE_GLOB_OR_ORDER",
        re.compile(r"unrecognized arguments|out of order|stage is taken in once|cannot find.*toml", re.I),
        "Either multiple old `*.toml` files matched in `~/Downloads`, or a download from a different gate/coding stage was supplied.",
        "Run `babregen gate check <gate_dir>` (or `coding check`) to confirm the current stage, and pass the single newest downloaded `.toml` matching that stage's hash.",
    ),
    TroubleRule(
        "LMS_SERVER_DOWN",
        re.compile(r"server does not answer|Connection refused|not offered by the server", re.I),
        "LM Studio's local HTTP server (`127.0.0.1:1234`) is not running or the expected model is not loaded.",
        "Run `lms server start` and verify `lms ps` shows your model with context 32768 and parallel 1.",
    ),
    TroubleRule(
        "PUBLISH_COLLISION",
        re.compile(r"already exists|fetch first|Could not read from remote repository", re.I),
        "Either the publish remote URL is wrong/unwritable, or `ARCHIVE`/`PUBLISHED_TAG` collides with an existing study archive on the server.",
        "Check `git ls-remote <url> 'refs/heads/archive/*' 'refs/tags/mathregen-study-*'` and pick the next unused version number. Never force-push.",
    ),
    TroubleRule(
        "PROV08",
        re.compile(r"PROV08", re.I),
        "`PROV08` warns that a unit's intent record or docstring changed after archived runs were produced.",
        "Changes to records are hypotheses tested in a *new* study with a new protocol record and freeze tag; do not overwrite or re-tag an archived study.",
    ),
)


def match_deterministic_kb(text: str) -> list[TroubleRule]:
    """Return all deterministic troubleshooting rules matching `text`."""
    return [rule for rule in TROUBLE_KB if rule.pattern.search(text)]


def render_protocol_draft(
    session: StudySession,
    plan: ResolvedStudyPlan | None = None,
) -> str:
    """Render a synchronized 13-clause protocol record draft + exact `new-decision --cite` command.

    Keeps the human-readable protocol clauses aligned by construction with
    `session.toml` and `plan.toml` / `regen/ui.toml`.
    """
    active_plan = plan if plan is not None else load_study_plan(session)
    sha_display = (
        session.model.sha256
        if session.model.has_valid_sha()
        else "<MISSING: run `babregen-slm init --compute-sha` before freezing>"
    )
    units_list = ", ".join(active_plan.units)
    seeds_desc = (
        f"{active_plan.seeds[0]}..{active_plan.seeds[-1]} ({len(active_plan.seeds)} seeds)"
        if active_plan.seeds
        else "none"
    )
    reps_desc = (
        ", ".join(f"{u} seed {sd}" for u, sd in active_plan.repetitions)
        if active_plan.repetitions
        else "none"
    )
    controls_desc = "; ".join(
        f"{c.name} ({c.unit} -> {'accept' if c.expected_accepted else 'reject'})"
        for c in active_plan.controls
    )
    lines = [
        f"# Protocol Record Draft: {session.protocol}",
        f"# Synchronized with session.toml & {active_plan.source_path or 'default plan'}",
        "",
        "Clauses (review carefully, then pass to `babregen new-decision --cite`):",
        f" (1) Target project & base: `{session.root_path.name}` on branch `{session.branch}`, frozen at tag `{session.freeze_tag}`.",
        f" (2) Archive location: `{session.study_dir}` (single machine-part commit after rescore, before gate/coding).",
        f" (3) Controls ({len(active_plan.controls)}): {controls_desc}. Any unexpected verdict stops the study.",
        f" (4) Units in scope: {units_list}.",
        f" (5) Mutation analysis: `babregen mutate UNIT --timeout {active_plan.mutate_timeout}` for each unit; surviving mutants enter the blinded gate.",
        f" (6) Generator model (G): `{session.model.generator}` (weights `{session.model.model_file}`, SHA-256 `{sha_display}`).",
        f" (7) Serving & sampling: loopback `{session.model.endpoint}`, context={session.model.context_length}, parallel={session.model.parallel}, template=`{session.model.template}`, reasoning=`{session.model.reasoning}`, attempts={session.model.attempts}, temperature={session.model.temperature}, top_p={session.model.top_p}, top_k={session.model.top_k}, score_timeout={session.model.score_timeout}s.",
        f" (8) Run schedule & retry rule: seeds {seeds_desc} per unit plus repetition(s) [{reps_desc}] ({active_plan.planned_run_count} total runs). Completed runs are never repeated; retryable aborted runs retry up to {active_plan.max_tries} tries; `internal`/`egress`/`model_mismatch` aborts stop the study.",
        " (9) Confinement: `setup/model-sha256.txt`, `setup/pytest.log`, and `babregen local --canary` must succeed before runs.",
        " (10) Reproduction: `babregen rescore` must reproduce 100% of completed run verdicts with 0 differences prior to the machine commit.",
        f" (11) Mutation gate (blinded): Operator O runs `operate_gate.sh` with proposer P (`{session.model.proposer}`); `gate/sealed/` remains strictly inaccessible to M until final intake.",
        f" (12) Coding of rejected runs: all completed runs with `accepted = false` are coded in `{session.study_dir}/coding` with proposer `{session.model.proposer}`; if 0 runs are rejected, study coding is validly 'not done'.",
        " (13) Deviations & reporting: any departure from clauses (1)-(12) is logged in `deviations.toml`; final archive includes `REPORT.md`, `REPORT.html`, and `figures/`.",
        "",
        "Exact command to create and cite the decision record (avoids COMPACT06):",
        f"  uv run babregen new-decision {session.protocol} --cite --title \"Regenerative study protocol ({session.protocol})\"",
    ]
    return "\n".join(lines) + "\n"


class SlmCoach:
    """Bounded local SLM assistant with hard blinding and offline deterministic fallback."""

    def __init__(
        self,
        session: StudySession,
        client: LmStudioClient,
        firewall: BlindingFirewall,
    ) -> None:
        self.session = session
        self.client = client
        self.firewall = firewall

    def _build_state_context(
        self,
        action: NextAction,
        stages: list[StageSummary],
    ) -> str:
        done_count = sum(1 for st in stages if st.status == "done")
        lines = [
            f"Study root: {self.session.project_root}",
            f"Protocol: {self.session.protocol} | Freeze tag: {self.session.freeze_tag}",
            f"Model: {self.session.model.generator} (template={self.session.model.template}, reasoning={self.session.model.reasoning})",
            f"Progress: {done_count}/11 stages complete",
            f"Current stage: #{action.stage_number} ({action.stage_id}) — {action.title}",
            f"Role: {action.role} | Gate blinded: {self.firewall.is_gate_blinded()}",
            f"Stage summary: {action.explanation}",
        ]
        if action.blockers:
            lines.append("Blockers: " + " ; ".join(action.blockers))
        return self.firewall.sanitize_context_lines("\n".join(lines))

    def ask(
        self,
        question: str,
        action: NextAction,
        stages: list[StageSummary],
    ) -> ChatReply:
        """Answer a user question grounded in the current stage, respecting blinding."""
        refusal = self.firewall.check_user_query(question)
        if refusal is not None:
            return ChatReply(content=refusal, model="blinding-firewall", source="fallback")

        kb_hits = match_deterministic_kb(question)
        context = self._build_state_context(action, stages)
        kb_note = ""
        if kb_hits:
            kb_note = "\n\nRelevant deterministic reference:\n" + "\n".join(
                f"- [{r.rule_id}] Cause: {r.cause} Fix: {r.fix}" for r in kb_hits[:2]
            )

        user_prompt = (
            f"Current study state:\n{context}{kb_note}\n\n"
            f"User question:\n{self.firewall.sanitize_context_lines(question)}"
        )
        return self._query_or_fallback(user_prompt, kb_hits, action)

    def diagnose(
        self,
        error_text: str,
        action: NextAction,
        stages: list[StageSummary],
    ) -> ChatReply:
        """Diagnose a failed command output using deterministic KB + local SLM."""
        sanitized_err = self.firewall.sanitize_context_lines(error_text)[-2500:]
        kb_hits = match_deterministic_kb(sanitized_err)
        context = self._build_state_context(action, stages)
        kb_note = ""
        if kb_hits:
            kb_note = "\n\nMatched known babregen troubleshooting rule(s):\n" + "\n".join(
                f"- [{r.rule_id}] Cause: {r.cause} Fix: {r.fix}" for r in kb_hits[:3]
            )

        user_prompt = (
            f"Current study state:\n{context}{kb_note}\n\n"
            f"Command failure output (truncated):\n```\n{sanitized_err}\n```\n\n"
            "Explain the root cause concisely and give the exact safe recovery step."
        )
        return self._query_or_fallback(user_prompt, kb_hits, action)

    def draft_deviation(
        self,
        clause: int,
        what_happened: str,
        next_id: str = "D1",
    ) -> str:
        """Draft a valid TOML block for `deviations.toml` (deterministic schema + optional SLM polish)."""
        clean_text = " ".join(what_happened.strip().split())
        prompt = (
            f"Rewrite this babregen protocol deviation in 1-2 crisp, objective sentences "
            f"suitable for clause ({clause}) of deviations.toml. Return ONLY the prose sentence(s).\n\n"
            f"Input: {clean_text}"
        )
        try:
            reply = self.client.chat(
                self.session.model.effective_coach,
                "You edit scientific study deviation notes into concise, neutral prose.",
                prompt,
                temperature=0.1,
                max_tokens=160,
            )
            polished = " ".join(reply.content.strip().strip('"').split())
            if polished:
                clean_text = polished
        except LmStudioError:
            pass
        escaped = clean_text.replace("\\", "\\\\").replace('"', '\\"')
        return (
            "[[deviation]]\n"
            f'id = "{next_id}"\n'
            f"clause = {clause}\n"
            f'text = "{escaped}"\n'
        )

    def _query_or_fallback(
        self,
        user_prompt: str,
        kb_hits: list[TroubleRule],
        action: NextAction,
    ) -> ChatReply:
        model_id = self.session.model.effective_coach
        try:
            return self.client.chat(model_id, SYSTEM_PROMPT, user_prompt)
        except LmStudioError as exc:
            return self._deterministic_fallback(kb_hits, action, reason=str(exc))

    def _deterministic_fallback(
        self,
        kb_hits: list[TroubleRule],
        action: NextAction,
        *,
        reason: str,
    ) -> ChatReply:
        lines: list[str] = [
            f"[Offline Deterministic Coach — LM Studio unavailable: {reason}]",
            "",
        ]
        if kb_hits:
            for rule in kb_hits[:3]:
                lines.append(f"Matched rule `{rule.rule_id}`:")
                lines.append(f"  Cause: {rule.cause}")
                lines.append(f"  Fix:   {rule.fix}")
                lines.append("")
        else:
            lines.append(
                f"Current Stage #{action.stage_number} ({action.stage_id}): {action.title}"
            )
            lines.append(f"Guidance: {action.explanation}")
            if action.blockers:
                lines.append("Blockers:")
                for b in action.blockers:
                    lines.append(f"  - {b}")
            if action.commands:
                lines.append("Next deterministic command(s):")
                for cmd in action.commands[:3]:
                    lines.append(f"  - {cmd.description}: `{cmd.display}`")
        return ChatReply(
            content="\n".join(lines).strip(),
            model="deterministic-kb",
            source="fallback",
        )
