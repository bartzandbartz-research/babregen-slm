"""Approval-gated command executor with exact argv preview, digest verification, and audit log.

Never invokes a shell string (`shell=False` always). Every state-changing
execution displays the exact argv list, requires approval matching its SHA-256
digest, runs pinned to `cwd=project_root`, and appends an immutable record to
`.babregen-slm/audit.jsonl`.
"""

from __future__ import annotations

import hashlib
import json
import shlex
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


def command_digest(argv: tuple[str, ...], cwd: Path) -> str:
    """Compute a deterministic SHA-256 digest of (cwd, argv) for approval verification."""
    payload = "\0".join([str(cwd), *argv]).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def format_command(argv: tuple[str, ...]) -> str:
    """Render an argv tuple as a copyable single-line shell representation for display only."""
    return " ".join(shlex.quote(arg) for arg in argv)


@dataclass(frozen=True)
class CommandSpec:
    """One deterministic command ready for preview and optional execution."""

    argv: tuple[str, ...]
    cwd: Path
    description: str
    mutates_state: bool = True
    log_file: Path | None = None
    allowed_exit_codes: tuple[int, ...] = (0,)

    @property
    def digest(self) -> str:
        return command_digest(self.argv, self.cwd)

    @property
    def short_digest(self) -> str:
        return self.digest[:12]

    @property
    def display(self) -> str:
        return format_command(self.argv)


@dataclass(frozen=True)
class ExecutionResult:
    """Result of executing (or dry-running) a CommandSpec."""

    spec: CommandSpec
    executed: bool
    returncode: int
    stdout: str
    stderr: str
    duration_seconds: float
    dry_run: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode in self.spec.allowed_exit_codes


class ApprovalError(PermissionError):
    """Raised when execution is attempted without a matching approval digest."""


class ApprovalExecutor:
    """Executes CommandSpecs with explicit digest verification and JSONL audit logging."""

    def __init__(self, audit_log_path: Path, *, dry_run: bool = False) -> None:
        self.audit_log_path = audit_log_path
        self.dry_run = dry_run

    def execute(
        self,
        spec: CommandSpec,
        *,
        approved_digest: str | None = None,
        stage_id: str = "",
    ) -> ExecutionResult:
        """Execute `spec` if approved (or if read-only / dry-run)."""
        if spec.mutates_state and not self.dry_run:
            if not approved_digest or approved_digest != spec.digest:
                raise ApprovalError(
                    f"Command '{spec.description}' requires explicit approval "
                    f"matching digest {spec.short_digest}."
                )

        start = time.monotonic()
        if self.dry_run:
            result = ExecutionResult(
                spec=spec,
                executed=False,
                returncode=0,
                stdout=f"[DRY-RUN] Would run in {spec.cwd}:\n  {spec.display}\n",
                stderr="",
                duration_seconds=0.0,
                dry_run=True,
            )
            self._record(stage_id, result)
            return result

        completed = subprocess.run(
            list(spec.argv),
            cwd=str(spec.cwd),
            capture_output=True,
            text=True,
            check=False,
        )
        duration = round(time.monotonic() - start, 3)

        if spec.log_file is not None:
            spec.log_file.parent.mkdir(parents=True, exist_ok=True)
            combined = completed.stdout
            if completed.stderr:
                combined = (combined + "\n" if combined else "") + completed.stderr
            spec.log_file.write_text(combined, encoding="utf-8")

        result = ExecutionResult(
            spec=spec,
            executed=True,
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
            duration_seconds=duration,
            dry_run=False,
        )
        self._record(stage_id, result)
        return result

    def _record(self, stage_id: str, result: ExecutionResult) -> None:
        self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "stage": stage_id,
            "description": result.spec.description,
            "cwd": str(result.spec.cwd),
            "argv": list(result.spec.argv),
            "digest": result.spec.short_digest,
            "mutates_state": result.spec.mutates_state,
            "dry_run": result.dry_run,
            "executed": result.executed,
            "returncode": result.returncode,
            "ok": result.ok,
            "duration_seconds": result.duration_seconds,
        }
        with self.audit_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
