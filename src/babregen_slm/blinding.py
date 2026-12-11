"""Blinding firewall protecting babregen mutation gate integrity.

In a babregen study, the maintainer (M) must NEVER see anything under
`<gate>/sealed/` (first.toml, second.toml, assignment.toml) until the final
rating is taken in (`verdicts.toml` exists and `.gitignore` is removed).

This firewall enforces blinding structurally at the filesystem, context, and
user-query layers so neither the orchestrator nor the local SLM Coach can
accidentally leak sealed verdicts or planted assignments.
"""

from __future__ import annotations

import re
from pathlib import Path

SEALED_FILENAMES = frozenset({"first.toml", "second.toml", "assignment.toml"})

_BLIND_QUERY_PATTERNS = (
    re.compile(r"\bsealed\b", re.IGNORECASE),
    re.compile(r"\b(first|second|assignment)\.toml\b", re.IGNORECASE),
    re.compile(r"\bplanted\b.*\b(survivor|mutant|proposal|verdict)\b", re.IGNORECASE),
    re.compile(r"\bwhich\b.*\b(drawn|planted)\b", re.IGNORECASE),
    re.compile(
        r"\b(what|show|reveal|tell|read|open)\b.*\b(propos(al|er)|verdict)\b.*\b(survivor|mutant|gate)\b",
        re.IGNORECASE,
    ),
)


class BlindingViolationError(PermissionError):
    """Raised whenever an operation attempts to access blinded gate artifacts."""


class BlindingFirewall:
    """Enforces strict blinding while a mutation gate is open."""

    def __init__(self, gate_dir: Path) -> None:
        self.gate_dir = gate_dir.resolve()

    def is_gate_blinded(self) -> bool:
        """Return True when a gate exists and is NOT yet completed."""
        if not self.gate_dir.exists():
            return False
        if (self.gate_dir / "verdicts.toml").is_file():
            return False
        return (self.gate_dir / "gate.toml").is_file() or (
            self.gate_dir / "sealed"
        ).exists()

    def is_path_blocked(self, path: Path | str) -> bool:
        """Return True if `path` refers to a sealed gate artifact while blinded."""
        if not self.is_gate_blinded():
            return False
        raw = str(path)
        candidate = Path(path)
        parts_lower = [p.lower() for p in candidate.parts]
        if "sealed" in parts_lower:
            return True
        if candidate.name.lower() in SEALED_FILENAMES:
            return True
        try:
            resolved = candidate.resolve()
            sealed_root = (self.gate_dir / "sealed").resolve()
            if resolved == sealed_root or sealed_root in resolved.parents:
                return True
        except OSError:
            pass
        return "/sealed/" in raw.replace("\\", "/").lower()

    def assert_readable(self, path: Path | str) -> None:
        """Raise BlindingViolationError if `path` is blocked by active blinding."""
        if self.is_path_blocked(path):
            raise BlindingViolationError(
                f"BLINDING FIREWALL: Refused to read '{path}' while mutation gate "
                f"at '{self.gate_dir}' is still blinded (verdicts.toml not yet written)."
            )

    def read_text_safe(self, path: Path) -> str:
        """Read UTF-8 text from `path` only after passing the blinding check."""
        self.assert_readable(path)
        return path.read_text(encoding="utf-8")

    def check_user_query(self, query: str) -> str | None:
        """Return a refusal message if `query` asks to break active gate blinding."""
        if not self.is_gate_blinded():
            return None
        for pattern in _BLIND_QUERY_PATTERNS:
            if pattern.search(query):
                return (
                    "Blinding is currently active for the mutation gate "
                    f"(`{self.gate_dir.name}/verdicts.toml` is not complete yet). "
                    "I cannot inspect `sealed/` files, reveal proposer verdicts, "
                    "or say which survivors were drawn/planted until your final "
                    "gate rating has been taken in."
                )
        return None

    def sanitize_context_lines(self, text: str) -> str:
        """Redact any accidental references to sealed file contents while blinded."""
        if not self.is_gate_blinded():
            return text
        sanitized: list[str] = []
        for line in text.splitlines():
            low = line.lower()
            if "sealed/" in low and ("verdict" in low or "reason" in low):
                sanitized.append("[REDACTED BY BLINDING FIREWALL]")
            else:
                sanitized.append(line)
        return "\n".join(sanitized)
