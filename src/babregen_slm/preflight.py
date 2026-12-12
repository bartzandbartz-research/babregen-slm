# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The checks before a study: the tools, the version of babregen and the model server.

`run_preflight` reads and reports; it changes nothing and loads no model. The version of
babregen is checked here and at every start of the command line (`require_babregen`),
because this package calls modules of babregen and a version before the first supported
one lacks them.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tomllib
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

from babregen.studyplan import StudyPlan

from babregen_slm.lmstudio import LmStudioClient, LmStudioError, NoLoadedList

__all__ = [
    "MINIMUM_BABREGEN",
    "CheckResult",
    "LoadedModelInfo",
    "UnsupportedBabregen",
    "check_lms_loaded",
    "generator_gap",
    "parse_lms_ps",
    "pinned_babregen",
    "ready",
    "require_babregen",
    "require_pinned_babregen",
    "run_preflight",
    "scan_home_leaks",
    "setup_hash",
    "setup_hash_gap",
]

MINIMUM_BABREGEN = (0, 15, 0)
"""The first version of babregen that this package supports. There is no upper bound: a
later babregen is accepted, as the dependency in ``pyproject.toml`` says."""

NOT_OPENED = ("sealed", "proposals")
"""The directories of a gate and a coding that no check of this package opens."""


GENERATOR_MISSING = (
    "regen/ui.toml has no table [plan.generator]. It names the model, its SHA-256, the "
    "context length, the template and the reasoning mode of the runs, and the "
    "interface takes them from there. Write it with babregen plan FILE, where FILE is "
    "a TOML file with the tables [plan] and [plan.generator] (babregen plan alone shows "
    "the plan that regen/ui.toml has)."
)
"""What a run lacks if the plan has no generator."""

_GENERATOR_FIELDS = ("model", "model_sha256", "context_length", "template", "reasoning")
_HASH = re.compile(r"[0-9a-fA-F]{64}(?=\s|$)")


def generator_gap(plan: StudyPlan | None) -> str:
    """Why the plan does not name the generator of a run, or ``""`` if it does.

    A run takes its model, the hash of the model file, the context length, the template
    and the reasoning mode from the table ``[plan.generator]`` of ``regen/ui.toml`` and
    from nowhere else.

    Args:
        plan: The plan of the study; ``None`` if ``regen/ui.toml`` has none.

    Returns:
        str: The sentence that names the missing table, or the keys it leaves open.
    """
    made = plan.generator if plan is not None else None
    if made is None:
        return GENERATOR_MISSING
    open_ = [key for key in _GENERATOR_FIELDS if getattr(made, key) in ("", None)]
    if open_:
        return (
            f"[plan.generator] in regen/ui.toml leaves {', '.join(open_)} open. A run "
            "needs all five values of the generator, and no other source gives them. "
            "Write them with babregen plan FILE."
        )
    return ""


def setup_hash(root: Path, study: str) -> str:
    """The hash that the setup wrote to ``<study>/setup/model-sha256.txt``, in lower case.

    The file is read and nothing is computed.

    Returns:
        str: The 64 digits; ``""`` if the study is not named, the file is not there or
            cannot be read, or it does not start with a SHA-256.
    """
    if not study:
        return ""
    try:
        text = (root / study / "setup" / "model-sha256.txt").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return ""
    found = _HASH.match(text)
    return found[0].lower() if found else ""


def setup_hash_gap(root: Path, study: str, plan: StudyPlan | None) -> str:
    """Whether the hash that the setup wrote differs from the hash of the plan.

    The setup computes the SHA-256 of the model file and writes it to
    ``<study>/setup/model-sha256.txt``. A run is made with the model that the plan
    names, so the two hashes must be one.

    Args:
        root: The project root.
        study: The study directory below `root`; ``""`` without a study.
        plan: The plan of the study.

    Returns:
        str: A sentence that names both values and both sources; ``""`` if the file is
            not there yet, the plan names no hash, or the two are equal.
    """
    made = plan.generator if plan is not None else None
    if made is None or not made.model_sha256 or not study:
        return ""
    rel = f"{study}/setup/model-sha256.txt"
    try:
        text = (root / rel).read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, ValueError) as exc:
        return f"{rel} cannot be read ({exc}), so its hash cannot be compared with the plan."
    found = _HASH.match(text)
    have = found[0].lower() if found else ""
    if have == made.model_sha256.lower():
        return ""
    return (
        f"The hash of the model file in {rel}, which the setup wrote, is "
        f"{have or 'not a SHA-256 (the file starts with ' + repr(text[:20]) + ')'}. "
        f"The plan names {made.model_sha256} in [plan.generator] of regen/ui.toml. A run "
        "must be made with the model of the plan. If the plan is right, remove the "
        f"setup file in a terminal (rm {rel}) and write it again from the model file "
        "of the plan. If the file is right, correct the hash of the plan with "
        "babregen plan FILE."
    )


class UnsupportedBabregen(RuntimeError):
    """babregen is not installed, or lacks a module that this package calls."""


@dataclass(frozen=True)
class CheckResult:
    """The outcome of one check.

    Attributes:
        check_id (str): A fixed name of the check and its outcome.
        status (str): ``ok``, ``warn`` or ``fail``.
        summary (str): What was found.
        remediation (str): What to do; ``""`` if nothing.
    """

    check_id: str
    status: str
    summary: str
    remediation: str = ""


@dataclass(frozen=True)
class LoadedModelInfo:
    """One row of the output of ``lms ps``."""

    identifier: str
    context_length: int | None = None
    parallel: int | None = None
    raw_line: str = ""


def _version(text: str) -> tuple[int, int, int] | None:
    found = re.match(r"(\d+)\.(\d+)\.(\d+)", text.strip())
    return (int(found[1]), int(found[2]), int(found[3])) if found else None


def _range() -> str:
    return ">=" + ".".join(map(str, MINIMUM_BABREGEN))


def require_babregen() -> str:
    """The version of the installed babregen, if this package supports it.

    There is no upper bound. The lower bound is what this package calls: the modules
    ``babregen.studyplan`` and ``babregen.studyfacts``, which exist from 0.12.0 on, and the
    generator of a plan and ``add-deviation``, which exist from 0.13.0 on, and the
    sampling of that generator, which exists from 0.15.0 on. The check looks at what
    is there and not at the number, so that a checkout of babregen before its release
    is accepted too.

    Raises:
        UnsupportedBabregen: If babregen is not installed or lacks a module.
    """
    try:
        text = metadata.version("babregen")
    except metadata.PackageNotFoundError:
        # a source tree on the path has no package data: its own version is taken
        try:
            import babregen
        except ImportError as exc:
            raise UnsupportedBabregen(
                f"babregen is not installed. This package needs babregen {_range()}."
            ) from exc
        text = str(getattr(babregen, "__version__", "of a source tree"))
    try:
        import babregen.commands.add_deviation  # from 0.13.0 on
        import babregen.studyfacts
        import babregen.studyplan
    except ImportError as exc:
        raise UnsupportedBabregen(
            f"babregen {text} is installed, and it has no module {exc.name}. This "
            f"package needs babregen {_range()}."
        ) from exc
    if not hasattr(babregen.studyplan.Generator, "options"):  # from 0.15.0 on
        raise UnsupportedBabregen(
            f"babregen {text} is installed, and the generator of its plan names no "
            f"sampling. This package needs babregen {_range()}."
        )
    return text


def pinned_babregen(root: Path) -> str | None:
    """The version of babregen that ``uv.lock`` of the project at `root` pins.

    ``None`` if the project has no such file, if the file cannot be read, or if it does not
    name babregen.
    """
    try:
        lock = tomllib.loads((root / "uv.lock").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None
    for package in lock.get("package", ()):
        if isinstance(package, dict) and package.get("name") == "babregen":
            version = package.get("version")
            return version if isinstance(version, str) else None
    return None


def require_pinned_babregen(root: Path) -> str:
    """The version of the running babregen, if it is the one that the project pins.

    A step of the interface runs babregen with the Python that runs the interface. A study
    names ``uv.lock`` in its protocol record as the pin of the tool, so an interface that
    is started from another environment would judge with another babregen than the study
    states. A project without ``uv.lock``, or whose file does not name babregen, has no
    pin, and every supported babregen is accepted.

    Raises:
        UnsupportedBabregen: If ``uv.lock`` of the project pins another version than the
            one that runs.
    """
    running = require_babregen()
    pinned = pinned_babregen(root)
    if pinned is not None and pinned != running:
        raise UnsupportedBabregen(
            f"this interface runs babregen {running}, and uv.lock of the project pins "
            f"babregen {pinned}. A step would judge with another babregen than the "
            "project states. Start the interface in the environment of the project: "
            "`uv run babregen-slm web` in the project root, with babregen-slm among its "
            "dependencies."
        )
    return running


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
        aligned = all(line[s - 1].isspace() for s in starts[1:] if 0 < s <= len(line))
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
            m = re.search(
                r"context(?:[_ -]?length)?[=:\s]+(\d{4,6})", stripped, re.IGNORECASE
            )
            if m:
                ctx = int(m.group(1))
        if par is None:
            m = re.search(r"parallel[=:\s]+(\d+)", stripped, re.IGNORECASE)
            if m:
                par = int(m.group(1))
        rows.append(
            LoadedModelInfo(
                identifier=ident, context_length=ctx, parallel=par, raw_line=line
            )
        )
    return rows


def check_lms_loaded(
    model: str, context_length: int | None, lms_ps_output: str
) -> list[CheckResult]:
    """What ``lms ps`` says about the model of the plan: loaded once, with the context
    length of the plan."""
    loaded = parse_lms_ps(lms_ps_output)
    results = [
        CheckResult(
            "LMS_DUPLICATE",
            "fail",
            f"The model is loaded a second time as {row.identifier}.",
            f"Unload it: lms unload {row.identifier}",
        )
        for row in loaded
        if row.identifier.startswith(f"{model}:")
    ]
    mine = next((row for row in loaded if row.identifier == model), None)
    if mine is None:
        results.append(
            CheckResult(
                "LMS_NOT_LOADED",
                "warn",
                f"lms ps does not list the model {model}.",
                "Load it once, with the context length of the protocol record.",
            )
        )
    elif (
        context_length is not None
        and mine.context_length is not None
        and mine.context_length != context_length
    ):
        results.append(
            CheckResult(
                "LMS_CONTEXT_MISMATCH",
                "fail",
                f"The model is loaded with context length {mine.context_length}, and "
                f"the plan says {context_length}.",
                "Unload the model and load it with the context length of the plan.",
            )
        )
    elif mine is not None:
        results.append(CheckResult("LMS_LOADED", "ok", f"The model {model} is loaded."))
    return results


def ready(
    model: str, context_length: int, endpoint: str, client: LmStudioClient | None = None
) -> tuple[str, ...]:
    """Why a run must not start now: what the model server says against the plan.

    A run that starts against a server that is down, or that has another model loaded,
    is recorded as aborted and costs a try of the study. This question is asked first.
    It is a list of models and no prompt.

    Args:
        model: The model of the plan (``[plan.generator]``).
        context_length: The context length of the plan.
        endpoint: The address of the model server.
        client: A client to ask in the place of one for `endpoint`.

    Returns:
        tuple[str, ...]: One sentence for each difference; empty if the run may start. A
            server without a list of loaded models is asked which models it offers, and
            its context length cannot be compared.
    """
    try:
        client = client or LmStudioClient(endpoint, timeout=3.0)
        try:
            loaded = client.loaded_models()
        except NoLoadedList:
            if model in client.list_models():
                return ()
            return (
                f"The model server at {endpoint} does not offer the model {model}.",
            )
    except (LmStudioError, ValueError) as exc:
        return (f"The model server at {endpoint} did not answer: {exc}",)
    if not loaded:
        return (
            (
                f"The model server at {endpoint} has no model loaded. Load {model} "
                f"with the context length {context_length}."
            ),
        )
    if len(loaded) > 1:
        names = ", ".join(name for name, _ in loaded)
        return (
            (
                f"The model server has {len(loaded)} models loaded ({names}). Unload "
                f"all but {model}: a run must not share the server."
            ),
        )
    name, length = loaded[0]
    if name != model:
        return (
            (
                f"The model server has {name} loaded, and the plan names {model}. "
                "Load the model of the plan, or correct the plan."
            ),
        )
    if length != context_length:
        return (
            (
                f"{model} is loaded with the context length {length}, and the "
                f"plan names {context_length}. Load it again with the context "
                "length of the plan, or correct the plan."
            ),
        )
    return ()


def scan_home_leaks(study_dir: Path, home: str | None = None) -> tuple[str, ...]:
    """The files below `study_dir` that hold the path of the home directory.

    The scan reads and changes nothing: most files of a study are bound to a hash, and a
    changed byte breaks the chain. Nothing below ``sealed/`` or ``proposals/`` is
    opened, a symbolic link is not followed, and a binary file is skipped.

    Returns:
        tuple[str, ...]: Paths below `study_dir`, sorted.
    """
    needle = (home if home is not None else str(Path.home())).encode()
    if not needle or not study_dir.is_dir():
        return ()
    found = []
    for path in sorted(study_dir.rglob("*")):
        parts = path.relative_to(study_dir).parts
        if set(parts) & set(NOT_OPENED) or path.is_symlink() or not path.is_file():
            continue
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        if b"\x00" not in raw and needle in raw:
            found.append(path.relative_to(study_dir).as_posix())
    return tuple(found)


def _run(argv: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv, capture_output=True, text=True, check=False, timeout=timeout
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return subprocess.CompletedProcess(argv, 124, "", str(exc))


def run_preflight(
    root: Path,
    model: str | None,
    context_length: int | None,
    client: LmStudioClient | None,
    study_dir: str = "",
) -> list[CheckResult]:
    """Run every check for the project at `root` and return the outcomes in order.

    Args:
        root: The project root.
        model: The model of the plan; ``None`` if the plan names none.
        context_length: The context length of the plan.
        client: The client of the model server; ``None`` asks no server.
        study_dir: The study directory below the root; ``""`` without a study.
    """
    results = []
    for tool, needed in (("git", True), ("uv", True), ("lsof", True), ("lms", False)):
        if shutil.which(tool):
            results.append(
                CheckResult(f"TOOL_{tool.upper()}", "ok", f"{tool} is found.")
            )
        else:
            results.append(
                CheckResult(
                    f"TOOL_{tool.upper()}_MISSING",
                    "fail" if needed else "warn",
                    f"{tool} is not on the PATH.",
                    f"Install {tool}; the tutorial of babregen says how.",
                )
            )
    try:
        results.append(
            CheckResult(
                "BABREGEN_VERSION_OK",
                "ok",
                f"babregen {require_babregen()} is supported ({_range()}).",
            )
        )
    except UnsupportedBabregen as exc:
        results.append(CheckResult("BABREGEN_VERSION", "fail", str(exc)))
    else:
        pinned = pinned_babregen(root)
        try:
            require_pinned_babregen(root)
        except UnsupportedBabregen as exc:
            results.append(CheckResult("BABREGEN_PIN", "fail", str(exc)))
        else:
            if pinned is not None:
                results.append(
                    CheckResult(
                        "BABREGEN_PIN_OK",
                        "ok",
                        f"babregen {pinned} is the version that uv.lock pins.",
                    )
                )
    if not (root / "regen" / "architecture.toml").is_file():
        results.append(
            CheckResult(
                "PROJECT_NO_RECORDS",
                "fail",
                f"{root} has no regen/architecture.toml.",
                "Name the project root with --root.",
            )
        )
    if model is None:
        results.append(
            CheckResult(
                "MODEL_NOT_SET",
                "warn",
                "The plan names no model.",
                "Write [plan.generator] of regen/ui.toml with babregen plan FILE.",
            )
        )
    else:
        if shutil.which("lms"):
            listed = _run(["lms", "ps"])
            if listed.returncode == 0:
                results += check_lms_loaded(model, context_length, listed.stdout)
        if client is not None:
            try:
                offered = client.list_models()
                ok = model in offered
                results.append(
                    CheckResult(
                        "SERVER_OFFERS_MODEL" if ok else "SERVER_MODEL_MISSING",
                        "ok" if ok else "warn",
                        f"The model server at {client.endpoint} "
                        + ("offers" if ok else "does not offer")
                        + f" the model {model}.",
                        "" if ok else "Load the model, or correct the plan.",
                    )
                )
            except LmStudioError as exc:
                results.append(
                    CheckResult(
                        "SERVER_UNREACHABLE", "warn", str(exc), "Run: lms server start"
                    )
                )
    if study_dir:
        leaks = scan_home_leaks(root / study_dir)
        if leaks:
            results.append(
                CheckResult(
                    "HOME_PATH_IN_STUDY",
                    "warn",
                    f"{len(leaks)} files of the study hold the path of your home "
                    f"directory; the first is {leaks[0]}.",
                    "Nothing is changed for you: most files are bound to a hash. The "
                    "tutorial of babregen says which files may be corrected, and how.",
                )
            )
    return results
