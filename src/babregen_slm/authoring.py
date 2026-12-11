"""Local-SLM-assisted authoring helpers for babregen records.

Supports bounded interactive authoring with small local models (3B-35B via
loopback LM Studio, never frontier/cloud models) while enforcing babregen's
exact TOML record schema (`babregen.spec.FIELDS`) deterministically:

- `draft-intent`: Interactive Q&A assistant for `[[intent]]` items in
  `regen/units/<stem>.toml` (AST-only signature/docstring inspection, never
  importing target modules; deterministic schema & single-paragraph validation).
- `draft-decision`: Interactive provenance record assistant for
  `regen/decisions/<id>.toml` (driver, decision, rejected alternatives,
  evidence prefix validation, assumptions, and `--cite` guidance).
- `suggest-evals`: Durable `@pytest.mark.regen` evaluation outline generator
  linked to each `[[intent]]` item ID to prevent `INTENT02` / weak-oracle gaps.
"""

from __future__ import annotations

import ast
import json
import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from babregen import studyfacts, studyplan
from babregen.spec import RegenSpec, SpecError
from babregen.write import Written, add_intent, new_decision

from babregen_slm.lmstudio import LmStudioClient, LmStudioError

__all__ = [
    "DECISION_STATUSES",
    "EVIDENCE_PREFIXES",
    "AlternativeDraft",
    "DecisionDraft",
    "IntentDraft",
    "SchemaValidationError",
    "SlmAuthor",
    "UnitInspection",
    "critique_vague_invariant",
    "fold_prose",
    "frozen",
    "inspect_unit_ast",
    "render_decision_toml",
    "render_intent_toml",
    "validate_decision_draft",
    "validate_intent_item",
    "write_decision",
    "write_intents",
]

DECISION_STATUSES = ("active", "superseded", "expired")
EVIDENCE_PREFIXES = ("file:", "commit:", "KB:", "url:")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_BLANK_LINE_RE = re.compile(r"\r?\n[ \t]*\r?\n")
_VAGUE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"\b(fast|faster|quick|quickly|efficient|performant)\b", re.IGNORECASE
        ),
        "Specify a concrete complexity bound, input size, or timeout instead of a vague speed word.",
    ),
    (
        re.compile(
            r"\b(clean|nice|good|better|well[- ]written|proper|properly|robust)\b",
            re.IGNORECASE,
        ),
        "Replace subjective quality words with an observable input/output behavior or error contract.",
    ),
    (
        re.compile(r"\b(handle|handles)\s+errors?\b", re.IGNORECASE),
        "Name the exact exception type or return value expected on invalid input.",
    ),
    (
        re.compile(r"\b(etc\.|and so on|various|appropriately)\b", re.IGNORECASE),
        "Enumerate the concrete cases or boundaries explicitly so a test can verify them.",
    ),
)

_INTENT_SYSTEM_PROMPT = """\
You help a software maintainer write `babregen` unit intent items (`[[intent]]`).
You are a small local assistant; the human maintainer is the sole authority.

Strict rules:
1. Never invent CLI flags or assume access to `gate/sealed/`.
2. Every intent item must have four fields: ID, SCOPE, INVARIANT, REASON.
3. INVARIANT and REASON must each be ONE concise, testable paragraph (no blank lines).
4. State implementation-independent contracts (inputs, outputs, edge cases, errors),
   not internal algorithms.
5. Output ONLY plain blocks in this exact format separated by `---`:
ID: <SHORT-ID>
SCOPE: <symbol or module>
INVARIANT: <single-paragraph testable requirement>
REASON: <single-paragraph explanation why this matters>
EVALUATIONS: <comma-separated suggested pytest function names>
"""

_DECISION_SYSTEM_PROMPT = """\
You help a software maintainer draft a `babregen` provenance record (`regen/decisions/<id>.toml`).
Keep prose concise, objective, and single-paragraph (no blank lines).
Output ONLY plain fields in this exact format:
DRIVER: <single-paragraph driver>
DECISION: <single-paragraph decision>
ALT1_OPTION: <one-line rejected alternative>
ALT1_REASON: <single-paragraph reason it was rejected>
ASSUME1: <single-paragraph assumption>
"""

_EVAL_SYSTEM_PROMPT = """\
You suggest durable `@pytest.mark.regen` test outlines for `babregen` `[[intent]]` items.
Keep suggestions compact, implementation-independent, and focused on boundary inputs,
invalid inputs, and exact exception or return contracts. Never reference deleted source code.
"""


class SchemaValidationError(ValueError):
    """Raised when a drafted `babregen` TOML record violates `babregen.spec` rules."""


@dataclass(frozen=True)
class IntentDraft:
    """Draft of one `[[intent]]` item matching `babregen.spec.IntentItem`."""

    id: str
    scope: str
    invariant: str
    reason: str
    evaluations: tuple[str, ...] = ()
    decisions: tuple[str, ...] = ()


@dataclass(frozen=True)
class AlternativeDraft:
    """Draft of one `[[alternatives]]` entry matching `babregen.spec.Alternative`."""

    option: str
    rejected_because: str


@dataclass(frozen=True)
class DecisionDraft:
    """Draft of a `regen/decisions/<id>.toml` record matching `babregen.spec.Decision`."""

    decision_id: str
    title: str
    date_str: str
    status: str
    driver: str
    decision: str
    approved_by: str
    alternatives: tuple[AlternativeDraft, ...] = ()
    evidence: tuple[str, ...] = ()
    assumes: tuple[str, ...] = ()
    review_after: str = ""


@dataclass(frozen=True)
class UnitInspection:
    """AST-only inspection summary of a target module and its existing unit record."""

    unit_stem: str
    module_path: Path | None
    module_docstring: str = ""
    public_signatures: tuple[str, ...] = ()
    existing_intent_ids: tuple[str, ...] = ()
    existing_evaluations: tuple[str, ...] = ()
    existing_items: tuple[IntentDraft, ...] = ()


def fold_prose(text: str) -> str:
    """Fold single line breaks to spaces matching `babregen.spec` prose rules.

    Raises `SchemaValidationError` if a blank line appears inside a prose paragraph
    or if the resulting string is empty.
    """
    raw = text.strip()
    if not raw:
        raise SchemaValidationError("Prose field must not be empty.")
    if _BLANK_LINE_RE.search(raw):
        raise SchemaValidationError(
            "Prose fields in babregen must be a single paragraph (no blank lines)."
        )
    return re.sub(r"[ \t]*\r?\n[ \t]*", " ", raw).strip()


def _has_line_break(text: str) -> bool:
    return "\n" in text or "\r" in text


def critique_vague_invariant(text: str) -> list[str]:
    """Return concrete authoring critiques for vague or untestable intent wording."""
    findings: list[str] = []
    for pattern, advice in _VAGUE_PATTERNS:
        if pattern.search(text):
            findings.append(advice)
    if len(text.strip()) < 15:
        findings.append(
            "Invariant is very short; state the expected behavior and boundary clearly."
        )
    return findings


def validate_intent_item(
    item: IntentDraft,
    *,
    existing_ids: Sequence[str] = (),
) -> list[str]:
    """Validate an `IntentDraft` against `babregen.spec.IntentItem` rules."""
    errors: list[str] = []
    ident = item.id.strip()
    if not ident:
        errors.append("Intent `id` must not be empty.")
    elif _has_line_break(ident):
        errors.append(f"Intent `id` ({ident!r}) must not contain line breaks.")
    elif ident in existing_ids:
        errors.append(f"Intent `id` '{ident}' already exists in this unit.")

    scope = item.scope.strip()
    if not scope:
        errors.append(f"Intent '{ident or '?'}' requires a non-empty `scope`.")
    elif _has_line_break(scope):
        errors.append(f"Intent '{ident or '?'}' `scope` must be a single line.")

    for label, val in (("invariant", item.invariant), ("reason", item.reason)):
        try:
            fold_prose(val)
        except SchemaValidationError as exc:
            errors.append(f"Intent '{ident or '?'}' `{label}`: {exc}")

    for ev in item.evaluations:
        if not ev.strip() or _has_line_break(ev):
            errors.append(f"Intent '{ident or '?'}' evaluation name {ev!r} is invalid.")
    for dec in item.decisions:
        if not dec.strip() or _has_line_break(dec):
            errors.append(f"Intent '{ident or '?'}' decision id {dec!r} is invalid.")
    return errors


def validate_decision_draft(draft: DecisionDraft) -> list[str]:
    """Validate a `DecisionDraft` against `babregen.spec.Decision` rules."""
    errors: list[str] = []
    if not draft.decision_id.strip() or _has_line_break(draft.decision_id):
        errors.append("Decision id must be a single non-empty token.")
    elif not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", draft.decision_id.strip()):
        errors.append(
            f"Decision id {draft.decision_id!r} must contain only letters, digits, '.', '-', '_'."
        )

    for label, val in (("title", draft.title), ("approved_by", draft.approved_by)):
        if not val.strip() or _has_line_break(val):
            errors.append(f"Decision `{label}` must be a single non-empty line.")

    if not _ISO_DATE_RE.fullmatch(draft.date_str.strip()):
        errors.append(f"Decision `date` must be YYYY-MM-DD, got {draft.date_str!r}.")
    if draft.review_after.strip() and not _ISO_DATE_RE.fullmatch(
        draft.review_after.strip()
    ):
        errors.append(
            f"Decision `review_after` must be YYYY-MM-DD, got {draft.review_after!r}."
        )
    if draft.status not in DECISION_STATUSES:
        errors.append(
            f"Decision `status` must be one of {', '.join(DECISION_STATUSES)}, got {draft.status!r}."
        )

    for label, val in (("driver", draft.driver), ("decision", draft.decision)):
        try:
            fold_prose(val)
        except SchemaValidationError as exc:
            errors.append(f"Decision `{label}`: {exc}")

    for idx, alt in enumerate(draft.alternatives, 1):
        if not alt.option.strip() or _has_line_break(alt.option):
            errors.append(
                f"Alternative #{idx} `option` must be a single non-empty line."
            )
        try:
            fold_prose(alt.rejected_because)
        except SchemaValidationError as exc:
            errors.append(f"Alternative #{idx} `rejected_because`: {exc}")

    for ev in draft.evidence:
        ev_s = ev.strip()
        if not ev_s or _has_line_break(ev_s) or not ev_s.startswith(EVIDENCE_PREFIXES):
            errors.append(
                f"Evidence {ev!r} must start with one of {', '.join(EVIDENCE_PREFIXES)}."
            )

    for idx, assm in enumerate(draft.assumes, 1):
        try:
            fold_prose(assm)
        except SchemaValidationError as exc:
            errors.append(f"Assumption #{idx}: {exc}")

    return errors


def _toml_str(val: str) -> str:
    return json.dumps(val, ensure_ascii=False)


def _toml_str_list(items: Sequence[str]) -> str:
    return "[" + ", ".join(_toml_str(v.strip()) for v in items if v.strip()) + "]"


def render_intent_toml(
    items: Sequence[IntentDraft],
    *,
    existing_ids: Sequence[str] = (),
) -> str:
    """Validate and render one or more `[[intent]]` TOML blocks."""
    seen: list[str] = list(existing_ids)
    blocks: list[str] = []
    for item in items:
        errs = validate_intent_item(item, existing_ids=seen)
        if errs:
            raise SchemaValidationError("; ".join(errs))
        seen.append(item.id.strip())
        inv = fold_prose(item.invariant)
        rsn = fold_prose(item.reason)
        lines = [
            "[[intent]]",
            f"id = {_toml_str(item.id.strip())}",
            f"scope = {_toml_str(item.scope.strip())}",
            f"invariant = {_toml_str(inv)}",
            f"reason = {_toml_str(rsn)}",
        ]
        if item.evaluations:
            lines.append(f"evaluations = {_toml_str_list(item.evaluations)}")
        if item.decisions:
            lines.append(f"decisions = {_toml_str_list(item.decisions)}")
        blocks.append("\n".join(lines))
    rendered = "\n\n".join(blocks) + ("\n" if blocks else "")
    if rendered:
        tomllib.loads(rendered)
    return rendered


def render_decision_toml(draft: DecisionDraft) -> str:
    """Validate and render a complete `regen/decisions/<id>.toml` document."""
    errs = validate_decision_draft(draft)
    if errs:
        raise SchemaValidationError("; ".join(errs))
    lines = [
        f"title = {_toml_str(draft.title.strip())}",
        f"date = {draft.date_str.strip()}",
        f"status = {_toml_str(draft.status)}",
        f"driver = {_toml_str(fold_prose(draft.driver))}",
        f"decision = {_toml_str(fold_prose(draft.decision))}",
        f"approved_by = {_toml_str(draft.approved_by.strip())}",
    ]
    if draft.evidence:
        lines.append(f"evidence = {_toml_str_list(draft.evidence)}")
    if draft.assumes:
        folded = [fold_prose(a) for a in draft.assumes]
        lines.append(f"assumes = {_toml_str_list(folded)}")
    if draft.review_after.strip():
        lines.append(f"review_after = {draft.review_after.strip()}")
    for alt in draft.alternatives:
        lines.extend(
            [
                "",
                "[[alternatives]]",
                f"option = {_toml_str(alt.option.strip())}",
                f"rejected_because = {_toml_str(fold_prose(alt.rejected_because))}",
            ]
        )
    rendered = "\n".join(lines) + "\n"
    tomllib.loads(rendered)
    return rendered


_UNIT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*")
"""The whole text of a unit name."""


def _find_module_path(project_root: Path, unit_stem: str) -> Path | None:
    """Resolve module path from `regen/architecture.toml` or `src/*/` without importing."""
    arch_file = project_root / "regen" / "architecture.toml"
    rel_parts = unit_stem.split(".")
    if arch_file.is_file():
        try:
            arch = tomllib.loads(arch_file.read_text(encoding="utf-8"))
            pkg = str(arch.get("package", "")).strip()
            src_dir = str(arch.get("source_dir", "src")).strip()
            if pkg:
                base = project_root / src_dir / pkg
                for cand in (
                    base.joinpath(*rel_parts).with_suffix(".py"),
                    base.joinpath(*rel_parts, "__init__.py"),
                ):
                    if cand.is_file():
                        return cand
        except (OSError, tomllib.TOMLDecodeError):
            pass

    src_root = project_root / "src"
    if src_root.is_dir():
        for pkg_dir in sorted(src_root.iterdir()):
            if not pkg_dir.is_dir() or pkg_dir.name.startswith("."):
                continue
            cand = pkg_dir.joinpath(*rel_parts).with_suffix(".py")
            if cand.is_file():
                return cand
    return None


def _format_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = ast.unparse(node.args)
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    doc = (ast.get_docstring(node) or "").splitlines()
    first = f"  # {doc[0]}" if doc else ""
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    return f"{prefix} {node.name}({args}){ret}{first}"


def inspect_unit_ast(
    project_root: Path,
    unit_stem: str,
) -> UnitInspection:
    """Inspect public signatures, docstrings, and existing unit record via AST only.

    The module is parsed and never imported. The unit is a dotted name of identifiers, so
    that it cannot name a path outside the package.

    Raises:
        ValueError: If `unit_stem` is not a dotted name.
    """
    if not _UNIT.fullmatch(unit_stem):
        raise ValueError(
            f"{unit_stem!r} is not a unit: a dotted name of identifiers, such as "
            "fibonacci or core.calc"
        )
    mod_path = _find_module_path(project_root, unit_stem)
    mod_doc = ""
    signatures: list[str] = []
    if mod_path is not None:
        try:
            tree = ast.parse(mod_path.read_text(encoding="utf-8"))
            mod_doc = (ast.get_docstring(tree) or "").strip()
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    if not node.name.startswith("_"):
                        signatures.append(_format_signature(node))
                elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
                    cdoc = (ast.get_docstring(node) or "").splitlines()
                    first = f"  # {cdoc[0]}" if cdoc else ""
                    signatures.append(f"class {node.name}{first}")
        except (OSError, SyntaxError):
            pass

    unit_toml = project_root / "regen" / "units" / f"{unit_stem}.toml"
    existing_ids: list[str] = []
    existing_evals: list[str] = []
    existing_items: list[IntentDraft] = []
    if unit_toml.is_file():
        try:
            data = tomllib.loads(unit_toml.read_text(encoding="utf-8"))
            for ev in data.get("evaluations", []):
                if isinstance(ev, str):
                    existing_evals.append(ev)
            for raw in data.get("intent", []):
                if not isinstance(raw, dict):
                    continue
                ident = str(raw.get("id", "")).strip()
                if ident:
                    existing_ids.append(ident)
                existing_items.append(
                    IntentDraft(
                        id=ident or "ITEM",
                        scope=str(raw.get("scope", unit_stem)),
                        invariant=str(raw.get("invariant", "")),
                        reason=str(raw.get("reason", "")),
                        evaluations=tuple(str(x) for x in raw.get("evaluations", [])),
                        decisions=tuple(str(x) for x in raw.get("decisions", [])),
                    )
                )
        except (OSError, tomllib.TOMLDecodeError):
            pass

    return UnitInspection(
        unit_stem=unit_stem,
        module_path=mod_path,
        module_docstring=mod_doc,
        public_signatures=tuple(signatures),
        existing_intent_ids=tuple(existing_ids),
        existing_evaluations=tuple(existing_evals),
        existing_items=tuple(existing_items),
    )


def _prefix_for_unit(unit_stem: str) -> str:
    token = re.sub(r"[^A-Za-z0-9]", "", unit_stem.split(".")[-1]).upper()
    return token[:4] or "UNIT"


def _parse_intent_blocks(
    raw_text: str,
    unit_stem: str,
    existing_ids: Sequence[str],
) -> list[IntentDraft]:
    """Defensively parse plain-text `ID:/SCOPE:/INVARIANT:/REASON:` blocks from a local SLM."""
    prefix = _prefix_for_unit(unit_stem)
    used = set(existing_ids)
    parsed: list[IntentDraft] = []

    for block in re.split(r"(?m)^\s*---\s*$", raw_text):
        fields: dict[str, str] = {}
        current_key: str | None = None
        for line in block.splitlines():
            m = re.match(
                r"^\s*(ID|SCOPE|INVARIANT|REASON|EVALUATIONS)\s*:\s*(.*)$",
                line,
                re.IGNORECASE,
            )
            if m:
                current_key = m.group(1).upper()
                fields[current_key] = m.group(2).strip()
            elif current_key and line.strip():
                fields[current_key] = (fields[current_key] + " " + line.strip()).strip()
        inv = fields.get("INVARIANT", "").strip()
        rsn = fields.get("REASON", "").strip()
        if not inv or not rsn:
            continue
        ident = re.sub(r"\s+", "-", fields.get("ID", "").strip())
        if not ident or ident in used:
            idx = 1
            while f"{prefix}-{idx}" in used:
                idx += 1
            ident = f"{prefix}-{idx}"
        used.add(ident)
        scope = fields.get("SCOPE", "").strip() or unit_stem
        evals = tuple(
            e.strip()
            for e in fields.get("EVALUATIONS", "").split(",")
            if e.strip() and not _has_line_break(e.strip())
        )
        draft = IntentDraft(
            id=ident,
            scope=scope,
            invariant=re.sub(r"\s+", " ", inv),
            reason=re.sub(r"\s+", " ", rsn),
            evaluations=evals,
        )
        if not validate_intent_item(draft):
            parsed.append(draft)
    return parsed


def _deterministic_intent_fallback(
    unit_stem: str,
    user_goal: str,
    inspection: UnitInspection | None,
    *,
    edge_cases_only: bool = False,
) -> list[IntentDraft]:
    """Deterministic fallback generating strict, testable `[[intent]]` drafts offline."""
    prefix = _prefix_for_unit(unit_stem)
    used = set(inspection.existing_intent_ids if inspection else ())

    def next_id() -> str:
        n = 1
        while f"{prefix}-{n}" in used:
            n += 1
        ident = f"{prefix}-{n}"
        used.add(ident)
        return ident

    scope_name = unit_stem
    if inspection and inspection.public_signatures:
        first_sig = inspection.public_signatures[0]
        m = re.match(
            r"(?:async\s+)?(?:def|class)\s+([A-Za-z_][A-Za-z0-9_]*)", first_sig
        )
        if m:
            scope_name = m.group(1)

    goal_clean = (
        " ".join(user_goal.strip().split())
        or f"Preserve the documented public contract of `{scope_name}`."
    )
    drafts: list[IntentDraft] = []
    if not edge_cases_only:
        drafts.append(
            IntentDraft(
                id=next_id(),
                scope=scope_name,
                invariant=goal_clean if goal_clean.endswith(".") else goal_clean + ".",
                reason=(
                    f"Callers of `{unit_stem}` depend on this contract surviving any full deletion "
                    "and regeneration of the module."
                ),
                evaluations=(f"test_{scope_name.lower()}_contract",),
            )
        )
    drafts.append(
        IntentDraft(
            id=next_id(),
            scope=scope_name,
            invariant=(
                f"`{scope_name}` rejects out-of-domain or malformed inputs with a documented "
                "ValueError or TypeError instead of returning a silent fallback value."
            ),
            reason=(
                "Explicit error behavior at input boundaries prevents false-negative acceptance "
                "of faulty regenerations."
            ),
            evaluations=(f"test_{scope_name.lower()}_invalid_inputs",),
        )
    )
    if edge_cases_only:
        drafts.append(
            IntentDraft(
                id=next_id(),
                scope=scope_name,
                invariant=(
                    f"`{scope_name}` produces deterministic results at boundary values "
                    "(empty, zero, minimum, or maximum documented inputs) without mutating caller inputs."
                ),
                reason=(
                    "Boundary conditions are where regenerated implementations most often diverge "
                    "from maintainer expectations."
                ),
                evaluations=(f"test_{scope_name.lower()}_boundaries",),
            )
        )
    return drafts


def frozen(spec: RegenSpec) -> str:
    """Why the records of the project take no new intent item now; ``""`` if they do.

    The records are frozen with the first result of the study that ``regen/ui.toml``
    names: an item that is added after a run changes what the run was judged against.
    """
    study = studyplan.load_ui(spec.root).study_dir
    if not study:
        return ""
    found = studyfacts.find_results(spec.root, study)
    inside = [
        rel for rel, _ in (*found.runs, *found.mutations) if rel.startswith(study)
    ]
    if not inside:
        return ""
    return (
        f"the study {study} holds results ({inside[0]} is the first of {len(inside)}), "
        "and its records are frozen with the first result. A changed record is a "
        "hypothesis for a new study with a new protocol record"
    )


def write_intents(
    spec: RegenSpec, unit: str, items: Sequence[IntentDraft], *, dry_run: bool = False
) -> list[Written]:
    """Append intent items to a unit record through ``babregen.write.add_intent``.

    babregen checks every item as its command ``add-intent`` does: the unit, the id, the
    evaluations and the decisions. Nothing is written by this package itself.

    Raises:
        SpecError: If babregen refuses an item, or the records are frozen (`frozen`).
    """
    why = frozen(spec)
    if why:
        raise SpecError(f"no intent item is written: {why}")
    done = []
    for item in items:
        done.append(
            add_intent(
                spec,
                unit,
                scope=item.scope,
                invariant=item.invariant,
                reason=item.reason,
                item_id=item.id or None,
                evaluations=item.evaluations,
                decisions=item.decisions,
                dry_run=dry_run,
            )
        )
    return done


def write_decision(
    spec: RegenSpec, draft: DecisionDraft, *, cite: bool = False, dry_run: bool = False
) -> Written:
    """Create a decision record through ``babregen.write.new_decision``.

    The file is created and never overwritten: a record that exists is refused by
    babregen, and so is an id that is not a file name.

    Raises:
        SpecError: If babregen refuses the record.
    """
    return new_decision(
        spec,
        draft.decision_id,
        title=draft.title,
        driver=draft.driver,
        decision=draft.decision,
        approved_by=draft.approved_by,
        decided_on=date.fromisoformat(draft.date_str) if draft.date_str else None,
        status=draft.status,
        review_after=(
            date.fromisoformat(draft.review_after) if draft.review_after else None
        ),
        evidence=draft.evidence,
        assumes=draft.assumes,
        alternatives=tuple((a.option, a.rejected_because) for a in draft.alternatives),
        cite=cite,
        dry_run=dry_run,
    )


class SlmAuthor:
    """Bounded local-SLM authoring assistant for `babregen` intent, decisions, and evals."""

    def __init__(self, client: LmStudioClient, model: str | None) -> None:
        self.client = client
        self.model = model or ""

    def _unit_context(self, inspection: UnitInspection | None) -> str:
        if inspection is None:
            return "No existing module inspected."
        lines = [f"Unit stem: {inspection.unit_stem}"]
        if inspection.module_docstring:
            first_para = inspection.module_docstring.split("\n\n")[0].replace(
                "\n", " "
            )[:300]
            lines.append(f"Module docstring: {first_para}")
        if inspection.public_signatures:
            lines.append("Public signatures (AST-only):")
            for sig in inspection.public_signatures[:10]:
                lines.append(f"  - {sig}")
        if inspection.existing_intent_ids:
            lines.append(
                "Existing intent IDs: " + ", ".join(inspection.existing_intent_ids)
            )
        return "\n".join(lines)

    def suggest_intent_items(
        self,
        unit_stem: str,
        user_goal: str,
        *,
        inspection: UnitInspection | None = None,
        extra_notes: str = "",
    ) -> tuple[list[IntentDraft], str, str]:
        """Suggest strict `[[intent]]` drafts from user intent + AST signatures."""

        existing_ids = inspection.existing_intent_ids if inspection else ()
        prompt = (
            f"{self._unit_context(inspection)}\n\n"
            f"Maintainer goal: {user_goal}\n"
            + (f"Extra constraints: {extra_notes}\n" if extra_notes.strip() else "")
            + "\nPropose 2-3 concrete, testable [[intent]] items using the required format."
        )
        model_id = self.model
        if self.client.mock:
            return (
                _deterministic_intent_fallback(unit_stem, user_goal, inspection),
                "mock",
                model_id,
            )
        try:
            reply = self.client.chat(
                model_id,
                _INTENT_SYSTEM_PROMPT,
                prompt,
                temperature=0.2,
                max_tokens=700,
            )
            parsed = _parse_intent_blocks(reply.content, unit_stem, existing_ids)
            if parsed:
                return parsed, reply.source, reply.model
        except LmStudioError:
            pass
        return (
            _deterministic_intent_fallback(unit_stem, user_goal, inspection),
            "fallback",
            "deterministic-author",
        )

    def suggest_edge_cases(
        self,
        unit_stem: str,
        current_items: Sequence[IntentDraft],
        *,
        inspection: UnitInspection | None = None,
    ) -> tuple[list[IntentDraft], str, str]:
        """Suggest additional boundary/error `[[intent]]` items missing from `current_items`."""
        existing_ids = tuple(
            list(inspection.existing_intent_ids if inspection else ())
            + [it.id for it in current_items]
        )
        existing_summary = (
            "\n".join(f"- {it.id} ({it.scope}): {it.invariant}" for it in current_items)
            or "(none yet)"
        )
        prompt = (
            f"{self._unit_context(inspection)}\n\n"
            f"Current intent items:\n{existing_summary}\n\n"
            "Propose 2 missing boundary, invalid-input, or failure-behavior [[intent]] items."
        )
        model_id = self.model
        if self.client.mock:
            return (
                _deterministic_intent_fallback(
                    unit_stem, "", inspection, edge_cases_only=True
                ),
                "mock",
                model_id,
            )
        try:
            reply = self.client.chat(
                model_id,
                _INTENT_SYSTEM_PROMPT,
                prompt,
                temperature=0.2,
                max_tokens=600,
            )
            parsed = _parse_intent_blocks(reply.content, unit_stem, existing_ids)
            if parsed:
                return parsed, reply.source, reply.model
        except LmStudioError:
            pass
        return (
            _deterministic_intent_fallback(
                unit_stem, "", inspection, edge_cases_only=True
            ),
            "fallback",
            "deterministic-author",
        )

    def suggest_decision_draft(
        self,
        decision_id: str,
        title: str,
        driver: str,
        decision_text: str,
        *,
        approved_by: str = "maintainer",
        alternatives: Sequence[AlternativeDraft] = (),
        evidence: Sequence[str] = (),
        assumes: Sequence[str] = (),
        review_after: str = "",
    ) -> tuple[DecisionDraft, str, str]:
        """Draft a schema-valid `regen/decisions/<id>.toml` record with optional local SLM polish."""
        today = date.today().isoformat()
        clean_driver = fold_prose(driver)
        clean_decision = fold_prose(decision_text)
        alts = list(alternatives)
        assms = list(assumes)

        source = "fallback"
        model = "deterministic-author"
        model_id = self.model
        if self.client.mock:
            source = "mock"
            model = model_id
            if not alts:
                alts.append(
                    AlternativeDraft(
                        option="Leave choice undocumented in code",
                        rejected_because=(
                            "Undocumented trade-offs are lost when a module is deleted and rebuilt."
                        ),
                    )
                )
            if not assms:
                assms.append(
                    "The stated driver and constraints remain valid across future regenerations."
                )
        else:
            prompt = (
                f"Decision ID: {decision_id}\n"
                f"Title: {title}\n"
                f"Driver: {clean_driver}\n"
                f"Decision: {clean_decision}\n"
                "Refine DRIVER and DECISION into crisp single-paragraph prose, and suggest "
                "one rejected alternative and one assumption."
            )
            try:
                reply = self.client.chat(
                    model_id,
                    _DECISION_SYSTEM_PROMPT,
                    prompt,
                    temperature=0.2,
                    max_tokens=500,
                )
                fields: dict[str, str] = {}
                for line in reply.content.splitlines():
                    m = re.match(
                        r"^\s*(DRIVER|DECISION|ALT1_OPTION|ALT1_REASON|ASSUME1)\s*:\s*(.*)$",
                        line,
                        re.IGNORECASE,
                    )
                    if m:
                        fields[m.group(1).upper()] = m.group(2).strip()
                if fields.get("DRIVER"):
                    clean_driver = fold_prose(fields["DRIVER"])
                if fields.get("DECISION"):
                    clean_decision = fold_prose(fields["DECISION"])
                if not alts and fields.get("ALT1_OPTION") and fields.get("ALT1_REASON"):
                    alts.append(
                        AlternativeDraft(
                            option=fields["ALT1_OPTION"],
                            rejected_because=fold_prose(fields["ALT1_REASON"]),
                        )
                    )
                if not assms and fields.get("ASSUME1"):
                    assms.append(fold_prose(fields["ASSUME1"]))
                source = reply.source
                model = reply.model
            except (LmStudioError, SchemaValidationError):
                pass

        draft = DecisionDraft(
            decision_id=decision_id.strip(),
            title=title.strip(),
            date_str=today,
            status="active",
            driver=clean_driver,
            decision=clean_decision,
            approved_by=approved_by.strip() or "maintainer",
            alternatives=tuple(alts),
            evidence=tuple(e.strip() for e in evidence if e.strip()),
            assumes=tuple(assms),
            review_after=review_after.strip(),
        )
        errs = validate_decision_draft(draft)
        if errs:
            raise SchemaValidationError("; ".join(errs))
        return draft, source, model

    def suggest_evaluations(
        self,
        unit_stem: str,
        items: Sequence[IntentDraft],
        *,
        inspection: UnitInspection | None = None,
    ) -> tuple[str, str, str]:
        """Suggest durable `@pytest.mark.regen` test outlines linked to each `[[intent]]` ID."""
        if not items:
            return (
                f"No `[[intent]]` items found for `{unit_stem}`. Run `babregen-slm draft-intent {unit_stem} --goal ...` first.",
                "fallback",
                "deterministic-author",
            )
        items_text = "\n".join(
            f"- {it.id} (scope={it.scope}, evals={list(it.evaluations)}): {it.invariant}"
            for it in items
        )
        prompt = (
            f"{self._unit_context(inspection)}\n\n"
            f"Unit intent items:\n{items_text}\n\n"
            "For each intent item, suggest 1-2 durable `@pytest.mark.regen` test function names "
            "and concrete boundary/property assertions (short Markdown checklist)."
        )
        model_id = self.model
        if not self.client.mock:
            try:
                reply = self.client.chat(
                    model_id,
                    _EVAL_SYSTEM_PROMPT,
                    prompt,
                    temperature=0.2,
                    max_tokens=700,
                )
                return reply.content, reply.source, reply.model
            except LmStudioError:
                pass

        lines = [
            f"# Durable Evaluation Suggestions for `{unit_stem}` (`@pytest.mark.regen`)",
            "",
        ]
        for it in items:
            slug = re.sub(r"[^a-z0-9]+", "_", f"{it.id}_{it.scope}".lower()).strip("_")
            suggested_fn = it.evaluations[0] if it.evaluations else f"test_{slug}"
            gap_note = (
                " (missing link -> prevents INTENT02)" if not it.evaluations else ""
            )
            lines.append(f"- **{it.id}** (`{it.scope}`){gap_note}:")
            lines.append(
                f"  - Test function: `@pytest.mark.regen def {suggested_fn}():`"
            )
            lines.append(f"  - Verify: {it.invariant}")
            lines.append(
                f'  - Link in `regen/units/{unit_stem}.toml`: `evaluations = ["{suggested_fn}"]`'
            )
        src = "mock" if self.client.mock else "fallback"
        mdl = model_id if self.client.mock else "deterministic-author"
        return "\n".join(lines), src, mdl
