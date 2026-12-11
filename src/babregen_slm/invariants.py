"""Deterministic preflight checks and scientific invariant guards for babregen studies.

Catches the high-frequency failure modes documented in full-workflow-setup.qmd
and full-workflow-terminal.qmd BEFORE commands run:
- Missing tools (uv, git, lms, lsof, shasum) or unset git user.name / user.email
- Empty MODEL or invalid/missing 64-hex SHA before protocol freeze
- Duplicate LM Studio model instances (e.g. `qwen4-35b-a3b:2`, +36 GB RAM)
- Wrong context length or parallel setting in `lms ps`
- Wrong working directory (e.g. `regen/` instead of project root)
- Dirty tracked working tree during the frozen machine part
- `$HOME` path leaks in archive logs while protecting hash-bound files
- Ambiguous `~/Downloads/gate-*.toml` / `coding-*.toml` intake files
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from babregen_slm.blinding import BlindingFirewall
from babregen_slm.lmstudio import LmStudioClient, LmStudioError
from babregen_slm.session import StudySession

# Files in a babregen archive bound by cryptographic hashes or protocol records:
# NEVER modify these during $HOME scrubbing (full-workflow-terminal.qmd §sec-fw-commit).
HASH_BOUND_FILENAMES = frozenset(
    {
        "run.toml",
        "bundle.md",
        "sessions.jsonl",
        "seal.toml",
        "gate.toml",
        "verdicts.toml",
        "coding.toml",
        "answers-own.toml",
        "answers-final.toml",
        "rating-blind.toml",
        "rating-second.toml",
        "rating-third.toml",
    }
)
HASH_BOUND_SUFFIXES = frozenset({".py"})

# Abort classes that require a HARD STOP rather than retry (full-workflow-terminal.qmd §sec-fw-runs).
STOP_ABORT_CLASSES = frozenset({"internal", "egress", "model_mismatch"})

# Compatible babregen CLI version range (thin contract between babregen-slm and babregen).
SUPPORTED_BABREGEN_MIN = (0, 11, 0)
SUPPORTED_BABREGEN_MAX_EXCLUSIVE = (0, 12, 0)
_VERSION_RE = re.compile(r"\b(\d+)\.(\d+)\.(\d+)\b")


def parse_babregen_version(output: str) -> tuple[int, int, int] | None:
    """Parse a semantic version triple (major, minor, patch) from `babregen --version`."""
    m = _VERSION_RE.search(output)
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def check_babregen_version_output(output: str, returncode: int) -> CheckResult:
    """Validate `babregen --version` output against the supported 0.11.x contract."""
    if returncode != 0:
        return CheckResult(
            check_id="BABREGEN_MISSING",
            status="fail",
            summary="Could not execute `babregen --version` in the project environment.",
            remediation=(
                "Clone the examples repo at tag `babregen-v0.11.0` and run `uv sync` "
                "(or install `babregen>=0.11.0,<0.12.0`)."
            ),
        )
    parsed = parse_babregen_version(output)
    if parsed is None:
        return CheckResult(
            check_id="BABREGEN_VERSION_UNKNOWN",
            status="warn",
            summary=f"Could not parse version from `babregen --version` output: {output.strip()!r}.",
            remediation="Verify `babregen >= 0.11.0, < 0.12.0` is installed.",
        )
    ver_str = ".".join(str(p) for p in parsed)
    min_str = ".".join(str(p) for p in SUPPORTED_BABREGEN_MIN)
    max_str = ".".join(str(p) for p in SUPPORTED_BABREGEN_MAX_EXCLUSIVE)
    if parsed < SUPPORTED_BABREGEN_MIN or parsed >= SUPPORTED_BABREGEN_MAX_EXCLUSIVE:
        return CheckResult(
            check_id="BABREGEN_VERSION_MISMATCH",
            status="fail",
            summary=(
                f"Detected `babregen {ver_str}`, outside supported range "
                f">={min_str}, <{max_str}."
            ),
            remediation=(
                "Check out the pinned tag (`babregen-v0.11.0`) and run `uv sync`, "
                "or update `babregen-slm` to a release matching your `babregen` version."
            ),
        )
    return CheckResult(
        check_id="BABREGEN_VERSION_OK",
        status="ok",
        summary=f"Compatible `babregen {ver_str}` detected (supported: >={min_str}, <{max_str}).",
    )


def check_remote_collisions(
    remote_url: str,
    archive_branch: str,
    published_tag: str,
    ls_remote_output: str,
) -> list[CheckResult]:
    """Detect remote branch/tag collisions from `git ls-remote` output before publishing."""
    results: list[CheckResult] = []
    refs: set[str] = set()
    for line in ls_remote_output.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2:
            refs.add(parts[1])

    if archive_branch:
        branch_ref = f"refs/heads/{archive_branch}"
        if branch_ref in refs:
            results.append(
                CheckResult(
                    check_id="PUBLISH_BRANCH_COLLISION",
                    status="fail",
                    summary=f"Archive branch `{archive_branch}` already exists on `{remote_url}`.",
                    remediation="Pick the next unused `publish.archive_branch` version; never force-push.",
                )
            )
        else:
            results.append(
                CheckResult(
                    check_id="PUBLISH_BRANCH_CLEAR",
                    status="ok",
                    summary=f"Archive branch `{archive_branch}` is unused on remote.",
                )
            )
    if published_tag:
        tag_ref = f"refs/tags/{published_tag}"
        if tag_ref in refs:
            results.append(
                CheckResult(
                    check_id="PUBLISH_TAG_COLLISION",
                    status="fail",
                    summary=f"Published tag `{published_tag}` already exists on `{remote_url}`.",
                    remediation="Pick the next unused `publish.published_tag`; never overwrite a published tag.",
                )
            )
        else:
            results.append(
                CheckResult(
                    check_id="PUBLISH_TAG_CLEAR",
                    status="ok",
                    summary=f"Published tag `{published_tag}` is unused on remote.",
                )
            )
    return results


@dataclass(frozen=True)
class CheckResult:
    """One deterministic invariant check outcome."""

    check_id: str
    status: str  # "ok" | "warn" | "fail"
    summary: str
    remediation: str = ""
    command: tuple[str, ...] = ()


@dataclass(frozen=True)
class LoadedModelInfo:
    """Parsed row from `lms ps` output."""

    identifier: str
    context_length: int | None = None
    parallel: int | None = None
    raw_line: str = ""


@dataclass(frozen=True)
class HomeLeakReport:
    """Files containing the user's $HOME path, split into scrubbable vs hash-bound."""

    scrubbable: tuple[Path, ...] = ()
    protected_hash_bound: tuple[Path, ...] = ()
    skipped_blinded: tuple[Path, ...] = ()


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _extract_header_columns(line: str) -> list[tuple[str, int, int | None]]:
    """Return [(UPPER_NAME, start, end_or_None), ...] from a tabular header line."""
    matches = list(re.finditer(r"\S+(?: \S+)*", line))
    if len(matches) >= 2:
        cols: list[tuple[str, int, int | None]] = []
        for idx, m in enumerate(matches):
            end = matches[idx + 1].start() if idx + 1 < len(matches) else None
            cols.append((m.group(0).upper(), m.start(), end))
        return cols
    # Single-space separated header fallback
    return [(tok.upper(), -1, None) for tok in line.strip().split()]


def _split_table_row(
    line: str, header_cols: list[tuple[str, int, int | None]]
) -> list[str]:
    """Split a tabular data row using fixed-width header spans, with safe fallbacks."""
    if header_cols and header_cols[0][1] >= 0:
        starts = [start for _, start, _ in header_cols]
        # Verify fixed-width alignment: every column boundary inside the line is preceded by space
        aligned = all(
            line[s - 1].isspace()
            for s in starts[1:]
            if 0 < s <= len(line)
        )
        if aligned:
            return [
                line[start:end].strip() if start < len(line) else ""
                for _, start, end in header_cols
            ]
        multi = re.split(r"\s{2,}", line.strip())
        if len(multi) >= 2:
            return multi
    return line.strip().split()


def _parse_int_cell(cell: str) -> int | None:
    cleaned = cell.strip().replace(",", "")
    m = re.match(r"^(\d+)$", cleaned)
    return int(m.group(1)) if m else None


def parse_lms_ps(output: str) -> list[LoadedModelInfo]:
    """Parse `lms ps` tabular output into structured LoadedModelInfo records.

    Handles real LM Studio tables whose cells contain internal spaces (such as
    `SIZE = "36.98 GB"`) via fixed-width header column spans, as well as
    multi-space and single-space fallback layouts.
    """
    rows: list[LoadedModelInfo] = []
    cleaned_output = _ANSI_RE.sub("", output)
    lines = [line.rstrip() for line in cleaned_output.splitlines() if line.strip()]
    if not lines:
        return rows

    header_idx = -1
    header_cols: list[tuple[str, int, int | None]] = []
    col_ident = 0
    col_context = -1
    col_parallel = -1
    for i, line in enumerate(lines):
        upper = line.upper()
        if "IDENTIFIER" in upper or ("MODEL" in upper and "CONTEXT" in upper):
            header_idx = i
            header_cols = _extract_header_columns(line)
            for idx, (col_name, _start, _end) in enumerate(header_cols):
                if "IDENTIFIER" in col_name:
                    col_ident = idx
                elif "CONTEXT" in col_name:
                    col_context = idx
                elif "PARALLEL" in col_name:
                    col_parallel = idx
            break

    data_lines = lines[header_idx + 1 :] if header_idx >= 0 else lines
    for line in data_lines:
        stripped = line.strip()
        if not stripped or set(stripped) <= {"-", "=", " ", "|"}:
            continue
        low = stripped.lower()
        if "no models" in low or low.startswith("loaded models"):
            continue
        cells = _split_table_row(line, header_cols) if header_cols else stripped.split()
        if not cells:
            continue
        ident = (
            cells[col_ident].strip()
            if col_ident < len(cells) and cells[col_ident].strip()
            else stripped.split()[0]
        )
        ctx: int | None = None
        par: int | None = None
        if col_context >= 0 and col_context < len(cells):
            ctx = _parse_int_cell(cells[col_context])
        if col_parallel >= 0 and col_parallel < len(cells):
            par = _parse_int_cell(cells[col_parallel])
        # Fallback regex extraction for key=value or inline numbers
        if ctx is None:
            m = re.search(r"context(?:[_ -]?length)?[=:\s]+(\d{4,6})", stripped, re.I)
            if m:
                ctx = int(m.group(1))
        if par is None:
            m = re.search(r"parallel[=:\s]+(\d+)", stripped, re.I)
            if m:
                par = int(m.group(1))
        rows.append(
            LoadedModelInfo(
                identifier=ident, context_length=ctx, parallel=par, raw_line=line
            )
        )
    return rows


def check_lms_loaded(
    session: StudySession, lms_ps_output: str
) -> list[CheckResult]:
    """Evaluate `lms ps` output for duplicates (:2), missing model, or mismatched params."""
    results: list[CheckResult] = []
    target = session.model.generator.strip()
    loaded = parse_lms_ps(lms_ps_output)

    duplicates = [
        m for m in loaded if m.identifier.startswith(f"{target}:")
    ]
    for dup in duplicates:
        results.append(
            CheckResult(
                check_id="LMS_DUPLICATE",
                status="fail",
                summary=(
                    f"Duplicate LM Studio instance detected: `{dup.identifier}` "
                    "(consumes another ~36 GB RAM)."
                ),
                remediation=f"Unload the duplicate instance with `lms unload {dup.identifier}`.",
                command=("lms", "unload", dup.identifier),
            )
        )

    exact = [m for m in loaded if m.identifier == target]
    if not exact:
        results.append(
            CheckResult(
                check_id="LMS_NOT_LOADED",
                status="fail",
                summary=f"Model `{target}` is not currently loaded in LM Studio.",
                remediation=(
                    f"Load once with context {session.model.context_length} and "
                    f"parallel {session.model.parallel}."
                ),
                command=(
                    "lms",
                    "load",
                    target,
                    "--context-length",
                    str(session.model.context_length),
                    "--parallel",
                    str(session.model.parallel),
                ),
            )
        )
        return results

    info = exact[0]
    if info.context_length is not None and info.context_length != session.model.context_length:
        results.append(
            CheckResult(
                check_id="LMS_CONTEXT_MISMATCH",
                status="fail",
                summary=(
                    f"Model `{target}` is loaded with context_length={info.context_length}, "
                    f"expected {session.model.context_length}."
                ),
                remediation="Unload and reload with the protocol context length.",
                command=("lms", "unload", target),
            )
        )
    if info.parallel is not None and info.parallel != session.model.parallel:
        results.append(
            CheckResult(
                check_id="LMS_PARALLEL_MISMATCH",
                status="fail",
                summary=(
                    f"Model `{target}` is loaded with parallel={info.parallel}, "
                    f"expected {session.model.parallel}."
                ),
                remediation="Unload and reload with --parallel 1.",
                command=("lms", "unload", target),
            )
        )
    if not results:
        results.append(
            CheckResult(
                check_id="LMS_MODEL_READY",
                status="ok",
                summary=(
                    f"Model `{target}` is loaded cleanly "
                    f"(context={info.context_length or session.model.context_length}, "
                    f"parallel={info.parallel or session.model.parallel})."
                ),
            )
        )
    return results


def check_freeze_readiness(session: StudySession) -> list[CheckResult]:
    """Validate protocol freeze invariants (prevents empty MODEL/SHA defect from study-v3)."""
    results: list[CheckResult] = []
    if not session.model.generator.strip():
        results.append(
            CheckResult(
                check_id="FREEZE_MODEL_EMPTY",
                status="fail",
                summary="Model identifier (`model.generator`) is empty.",
                remediation="Set the LM Studio model identifier in session.toml before freezing.",
            )
        )
    else:
        results.append(
            CheckResult(
                check_id="FREEZE_MODEL_SET",
                status="ok",
                summary=f"Model identifier is set: `{session.model.generator}`.",
            )
        )

    if not session.model.has_valid_sha():
        results.append(
            CheckResult(
                check_id="FREEZE_SHA_INVALID",
                status="fail",
                summary=(
                    "Model SHA-256 is missing or not a 64-character hex digest. "
                    "Freezing now would leave a permanent gap in the protocol record."
                ),
                remediation=(
                    "Run `babregen-slm init --compute-sha` "
                    "(or pass `--sha256 <64-hex>`) to save the model SHA-256 in session.toml."
                ),
            )
        )
    else:
        results.append(
            CheckResult(
                check_id="FREEZE_SHA_VALID",
                status="ok",
                summary=f"Model SHA-256 is valid ({session.model.sha256[:12]}...).",
            )
        )

    if session.model.template == "qwen4" and session.model.reasoning != "off":
        results.append(
            CheckResult(
                check_id="QWEN4_REASONING_MODE",
                status="fail",
                summary=(
                    f"`--template qwen4` requires `--reasoning off`, got `{session.model.reasoning}`."
                ),
                remediation="Set `model.reasoning = \"off\"` in session.toml.",
            )
        )
    return results


def scan_home_leaks(
    archive_dir: Path,
    *,
    home_str: str | None = None,
    firewall: BlindingFirewall | None = None,
) -> HomeLeakReport:
    """Scan `archive_dir` for literal `$HOME` strings, protecting hash-bound & blinded files."""
    home = home_str if home_str is not None else str(Path.home())
    if not home or not archive_dir.is_dir():
        return HomeLeakReport()

    scrubbable: list[Path] = []
    protected: list[Path] = []
    skipped_blinded: list[Path] = []

    for path in sorted(archive_dir.rglob("*")):
        if not path.is_file():
            continue
        if firewall is not None and firewall.is_path_blocked(path):
            skipped_blinded.append(path)
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw:  # skip binary files (PDF, PNG, etc.)
            continue
        text = raw.decode("utf-8", errors="replace")
        if home not in text:
            continue
        if path.name in HASH_BOUND_FILENAMES or path.suffix in HASH_BOUND_SUFFIXES:
            protected.append(path)
        else:
            scrubbable.append(path)

    return HomeLeakReport(
        scrubbable=tuple(scrubbable),
        protected_hash_bound=tuple(protected),
        skipped_blinded=tuple(skipped_blinded),
    )


def scrub_home_leaks(
    archive_dir: Path,
    *,
    home_str: str | None = None,
    replacement: str = "/Users/USER",
    firewall: BlindingFirewall | None = None,
    dry_run: bool = False,
) -> tuple[list[Path], list[Path]]:
    """Replace `$HOME` in non-hash-bound archive logs only.

    Returns (modified_or_would_modify_paths, protected_hash_bound_paths).
    """
    home = home_str if home_str is not None else str(Path.home())
    report = scan_home_leaks(archive_dir, home_str=home, firewall=firewall)
    modified: list[Path] = []
    for path in report.scrubbable:
        if not dry_run:
            text = path.read_text(encoding="utf-8", errors="replace")
            path.write_text(text.replace(home, replacement), encoding="utf-8")
        modified.append(path)
    return modified, list(report.protected_hash_bound)


def find_matching_download(
    downloads_dir: Path,
    prefix: str,
    *,
    expected_hash8: str | None = None,
) -> tuple[Path | None, list[Path]]:
    """Find the single unambiguous downloaded review TOML in `downloads_dir`.

    Eliminates fragile `ls -t ~/Downloads/gate-blind-*.toml | head -n 1` globbing.
    Returns (matched_file_or_None, all_candidates_sorted_newest_first).
    """
    if not downloads_dir.is_dir():
        return None, []
    candidates = sorted(
        downloads_dir.glob(f"{prefix}-*.toml"),
        key=lambda p: p.stat().st_mtime_ns,
        reverse=True,
    )
    if expected_hash8:
        exact = [p for p in candidates if f"-{expected_hash8}." in p.name]
        if len(exact) == 1:
            return exact[0], candidates
        if len(exact) > 1:
            return exact[0], exact
        return None, candidates
    if len(candidates) == 1:
        return candidates[0], candidates
    return (candidates[0] if candidates else None), candidates


def _run_cmd(
    argv: list[str],
    cwd: Path | None = None,
    *,
    timeout: float = 8.0,
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv,
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            args=argv,
            returncode=124,
            stdout="",
            stderr=f"Command timed out after {timeout:.0f}s: {' '.join(argv)}",
        )


class InvariantGuard:
    """Runs live preflight checks against the host, git repo, and LM Studio."""

    def __init__(
        self,
        session: StudySession,
        lm_client: LmStudioClient | None = None,
    ) -> None:
        self.session = session
        self.lm_client = lm_client

    def check_tools(self) -> list[CheckResult]:
        results: list[CheckResult] = []
        for binary, required in (
            ("uv", True),
            ("git", True),
            ("lms", False),
            ("lsof", True),
            ("shasum", True),
        ):
            found = shutil.which(binary)
            if found:
                results.append(
                    CheckResult(
                        check_id=f"TOOL_{binary.upper()}",
                        status="ok",
                        summary=f"`{binary}` found at {found}.",
                    )
                )
            else:
                results.append(
                    CheckResult(
                        check_id=f"TOOL_{binary.upper()}",
                        status="fail" if required else "warn",
                        summary=f"`{binary}` was not found in PATH.",
                        remediation=(
                            "Run `~/.lmstudio/bin/lms bootstrap` after installing LM Studio."
                            if binary == "lms"
                            else f"Install `{binary}` before continuing."
                        ),
                    )
                )

        if shutil.which("git"):
            for key in ("user.name", "user.email"):
                res = _run_cmd(["git", "config", "--global", key])
                val = res.stdout.strip()
                if val:
                    results.append(
                        CheckResult(
                            check_id=f"GIT_{key.replace('.', '_').upper()}",
                            status="ok",
                            summary=f"git {key} = `{val}`.",
                        )
                    )
                else:
                    results.append(
                        CheckResult(
                            check_id=f"GIT_{key.replace('.', '_').upper()}",
                            status="fail",
                            summary=f"git {key} is not configured.",
                            remediation=f'Run `git config --global {key} "<value>"`.',
                        )
                    )
        return results

    def check_project_directory(self) -> list[CheckResult]:
        root = self.session.root_path
        if not root.is_dir():
            return [
                CheckResult(
                    check_id="PROJECT_MISSING",
                    status="warn",
                    summary=f"Study project directory does not exist yet: {root}",
                    remediation="Run Stage 1 (Clone examples repository).",
                )
            ]
        missing = [
            name
            for name in ("pyproject.toml", "regen", "src", "tests")
            if not (root / name).exists()
        ]
        if missing:
            return [
                CheckResult(
                    check_id="PROJECT_LAYOUT_INVALID",
                    status="fail",
                    summary=(
                        f"Directory {root} is missing expected entries: {', '.join(missing)}. "
                        "Ensure project_root points to the package folder (e.g. .../mathregen), "
                        "not `regen/` or `babregen-examples/`."
                    ),
                    remediation="Update `project_root` in session.toml.",
                )
            ]
        return [
            CheckResult(
                check_id="PROJECT_LAYOUT_OK",
                status="ok",
                summary=f"Project root verified: {root}",
            )
        ]

    def check_git_state(self) -> list[CheckResult]:
        root = self.session.root_path
        if not root.is_dir() or not shutil.which("git"):
            return []
        results: list[CheckResult] = []
        branch_res = _run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=root)
        if branch_res.returncode == 0:
            branch = branch_res.stdout.strip()
            if branch != self.session.branch:
                results.append(
                    CheckResult(
                        check_id="GIT_BRANCH",
                        status="warn",
                        summary=f"Current branch is `{branch}`, session expects `{self.session.branch}`.",
                        remediation=f"Switch to `{self.session.branch}` or update `branch` in session.toml.",
                    )
                )
            else:
                results.append(
                    CheckResult(
                        check_id="GIT_BRANCH",
                        status="ok",
                        summary=f"On study branch `{branch}`.",
                    )
                )

        # Check tracked dirty files (untracked files under regen/runs/ are allowed during machine part)
        diff_res = _run_cmd(["git", "status", "--porcelain"], cwd=root)
        if diff_res.returncode == 0:
            tracked_dirty = [
                line
                for line in diff_res.stdout.splitlines()
                if line and not line.startswith("??")
            ]
            if tracked_dirty:
                results.append(
                    CheckResult(
                        check_id="GIT_TRACKED_DIRTY",
                        status="fail",
                        summary=(
                            f"{len(tracked_dirty)} tracked file(s) have uncommitted changes "
                            "(`babregen local` refuses a dirty working tree)."
                        ),
                        remediation="Inspect `git status --short` and commit or restore tracked files.",
                    )
                )
            else:
                results.append(
                    CheckResult(
                        check_id="GIT_TRACKED_CLEAN",
                        status="ok",
                        summary="No uncommitted changes in tracked files.",
                    )
                )

        tag_res = _run_cmd(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{self.session.freeze_tag}"],
            cwd=root,
        )
        if tag_res.returncode == 0:
            results.append(
                CheckResult(
                    check_id="GIT_FREEZE_TAG",
                    status="ok",
                    summary=f"Freeze tag `{self.session.freeze_tag}` exists ({tag_res.stdout.strip()[:8]}).",
                )
            )
        else:
            results.append(
                CheckResult(
                    check_id="GIT_FREEZE_TAG",
                    status="warn",
                    summary=f"Freeze tag `{self.session.freeze_tag}` not created yet.",
                )
            )
        return results

    def check_lm_studio(self) -> list[CheckResult]:
        results: list[CheckResult] = []
        if shutil.which("lms"):
            ps = _run_cmd(["lms", "ps"])
            if ps.returncode == 0:
                results.extend(check_lms_loaded(self.session, ps.stdout))
        if self.lm_client is not None:
            try:
                models = self.lm_client.list_models()
                target = self.session.model.generator
                if target in models:
                    results.append(
                        CheckResult(
                            check_id="LMS_HTTP_READY",
                            status="ok",
                            summary=f"LM Studio HTTP API at {self.lm_client.endpoint} offers `{target}`.",
                        )
                    )
                else:
                    results.append(
                        CheckResult(
                            check_id="LMS_HTTP_MODEL_MISSING",
                            status="warn",
                            summary=(
                                f"LM Studio HTTP API reachable, but `{target}` not in "
                                f"/v1/models ({models or 'none loaded'})."
                            ),
                            remediation="Load the model in LM Studio or update `model.generator`.",
                        )
                    )
            except LmStudioError as exc:
                results.append(
                    CheckResult(
                        check_id="LMS_HTTP_UNREACHABLE",
                        status="warn",
                        summary=str(exc),
                        remediation="Start the local server with `lms server start` (or run with --mock-slm).",
                    )
                )
        return results

    def check_babregen_version(self) -> list[CheckResult]:
        root = self.session.root_path
        venv_babregen = root / ".venv" / "bin" / "babregen"
        if venv_babregen.is_file():
            res = _run_cmd([str(venv_babregen), "--version"], cwd=root)
            return [check_babregen_version_output(res.stdout + "\n" + res.stderr, res.returncode)]
        if root.is_dir() and (root / ".venv").is_dir() and shutil.which("uv"):
            res = _run_cmd(["uv", "run", "--no-sync", "babregen", "--version"], cwd=root)
            return [check_babregen_version_output(res.stdout + "\n" + res.stderr, res.returncode)]
        if shutil.which("babregen"):
            res = _run_cmd(["babregen", "--version"])
            return [check_babregen_version_output(res.stdout + "\n" + res.stderr, res.returncode)]
        return [
            CheckResult(
                check_id="BABREGEN_NOT_YET_SYNCED",
                status="warn",
                summary="Project environment is not synced yet (`babregen --version` not checked).",
                remediation="Complete Stage 1 (`git clone` + `uv sync`), then re-run `babregen-slm preflight`.",
            )
        ]

    def check_publish_collisions(self) -> list[CheckResult]:
        pub = self.session.publish
        if not pub.enabled or not pub.remote_url.strip():
            return []
        if not shutil.which("git"):
            return []
        res = _run_cmd(["git", "ls-remote", pub.remote_url.strip()])
        if res.returncode != 0:
            return [
                CheckResult(
                    check_id="PUBLISH_REMOTE_UNREACHABLE",
                    status="warn",
                    summary=f"Could not query publish remote `{pub.remote_url}`: {res.stderr.strip() or 'git ls-remote failed'}.",
                    remediation="Verify SSH/HTTPS access and `publish.remote_url` in session.toml.",
                )
            ]
        return check_remote_collisions(
            pub.remote_url.strip(),
            pub.archive_branch.strip(),
            pub.published_tag.strip(),
            res.stdout,
        )

    def run_all(self) -> list[CheckResult]:
        checks: list[CheckResult] = []
        checks.extend(self.check_tools())
        checks.extend(check_freeze_readiness(self.session))
        checks.extend(self.check_project_directory())
        checks.extend(self.check_babregen_version())
        checks.extend(self.check_git_state())
        checks.extend(self.check_publish_collisions())
        checks.extend(self.check_lm_studio())
        return checks
