"""Persistent session configuration replacing babregen's 10 fragile shell variables.

Replaces: MODEL, MODEL_FILE, SHA, PROPOSER, A, G, C, GEN, ARCHIVE, PUBLISHED_TAG.
Uses Python standard library only (tomllib for reading, deterministic TOML writer).
"""

from __future__ import annotations

import hashlib
import json
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_SESSION_FILENAME = "session.toml"
DEFAULT_SESSION_DIR = ".babregen-slm"


@dataclass
class ModelConfig:
    """Generator, proposer, and optional SLM coach configuration."""

    endpoint: str = "http://127.0.0.1:1234"
    generator: str = "qwen4-35b-a3b"
    proposer: str = "qwen4-35b-a3b"
    coach: str = ""  # Empty => reuse generator model (zero extra RAM)
    model_file: str = (
        "~/.lmstudio/models/lmstudio-community/"
        "Qwen4-35B-A3B-GGUF/Qwen4-35B-A3B-Q4_K_M.gguf"
    )
    sha256: str = ""
    sha256_file_size: int = 0
    sha256_file_mtime_ns: int = 0
    context_length: int = 32768
    parallel: int = 1
    template: str = "qwen4"
    reasoning: str = "off"
    attempts: int = 3
    temperature: float = 0.7
    top_p: float = 0.8
    top_k: int = 20
    score_timeout: int = 120

    @property
    def effective_coach(self) -> str:
        """Return the coach model ID, falling back to generator to avoid extra RAM."""
        return self.coach.strip() or self.generator.strip()

    @property
    def expanded_model_file(self) -> Path:
        return Path(os.path.expanduser(self.model_file))

    def has_valid_sha(self) -> bool:
        s = self.sha256.strip().lower()
        return len(s) == 64 and all(c in "0123456789abcdef" for c in s)


@dataclass
class PublishConfig:
    """Optional remote archive publication settings."""

    enabled: bool = False
    remote_url: str = ""
    archive_branch: str = ""
    published_tag: str = ""


@dataclass
class StudySession:
    """Complete persistent state for a babregen study."""

    format: int = 1
    project_root: str = "~/regen-study/babregen-examples/mathregen"
    examples_repo: str = (
        "https://gitlab.git.nrw/thomas.bartz-beielstein/babregen-examples.git"
    )
    examples_tag: str = "babregen-v0.11.0"
    study_dir: str = "regen/runs/study"
    branch: str = "study"
    protocol: str = "my-study"
    freeze_tag: str = "my-study-v1"
    units: list[str] = field(default_factory=lambda: ["fibonacci", "primes"])
    seeds_start: int = 1
    seeds_end: int = 20
    repeat_unit: str = "fibonacci"
    repeat_seed: int = 1
    mutate_timeout: int = 10
    practice_coding: bool = False
    model: ModelConfig = field(default_factory=ModelConfig)
    publish: PublishConfig = field(default_factory=PublishConfig)

    @property
    def root_path(self) -> Path:
        return Path(os.path.expanduser(self.project_root)).resolve()

    @property
    def study_path(self) -> Path:
        return self.root_path / self.study_dir

    @property
    def gate_rel(self) -> str:
        return f"{self.study_dir}/gate"

    @property
    def gate_path(self) -> Path:
        return self.root_path / self.gate_rel

    def resolve_coding_rel(self) -> tuple[str, bool]:
        """Return (relative coding dir, is_practice) based on actual runs on disk."""
        rejected = self.rejected_run_dirs()
        if rejected:
            return f"{self.study_dir}/coding", False
        if (self.study_path / "coding" / "coding.toml").is_file():
            return f"{self.study_dir}/coding", False
        return f"{self.study_dir}/practice/coding", True

    def rejected_run_dirs(self) -> list[str]:
        """Find completed rejected run directories (relative to project_root)."""
        if not self.study_path.is_dir():
            return []
        found: list[str] = []
        for entry in sorted(self.study_path.iterdir()):
            if not entry.is_dir() or "-try" not in entry.name:
                continue
            run_toml = entry / "run.toml"
            if not run_toml.is_file():
                continue
            try:
                data = tomllib.loads(run_toml.read_text(encoding="utf-8"))
            except (OSError, tomllib.TOMLDecodeError):
                continue
            if data.get("status") == "completed" and data.get("accepted") is False:
                found.append(f"{self.study_dir}/{entry.name}")
        return found

    def gen_args(self) -> list[str]:
        """Deterministic equivalent of the tutorial's fragile `GEN=(...)` bash array."""
        m = self.model
        return [
            "--model",
            m.generator,
            "--model-sha256",
            m.sha256,
            "--context-length",
            str(m.context_length),
            "--protocol",
            self.protocol,
            "--template",
            m.template,
            "--reasoning",
            m.reasoning,
            "--attempts",
            str(m.attempts),
            "--temperature",
            str(m.temperature),
            "--top-p",
            str(m.top_p),
            "--top-k",
            str(m.top_k),
            "--score-timeout",
            str(m.score_timeout),
        ]

    def read_recorded_sha256(self) -> str | None:
        """Read a previously recorded 64-hex SHA-256 from `setup/model-sha256.txt`, if present."""
        sha_file = self.study_path / "setup" / "model-sha256.txt"
        if not sha_file.is_file():
            return None
        try:
            lines = sha_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return None
        target_name = Path(self.model.model_file).name
        candidates: list[tuple[str, str]] = []
        for raw in lines:
            parts = raw.strip().split()
            if not parts:
                continue
            digest = parts[0].lower()
            if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
                fname = Path(parts[1]).name if len(parts) > 1 else ""
                candidates.append((digest, fname))
        if not candidates:
            return None
        if target_name:
            for digest, fname in candidates:
                if fname == target_name:
                    return digest
        if len(candidates) == 1:
            return candidates[0][0]
        return None

    def compute_or_get_sha256(self, *, force: bool = False) -> str:
        """Compute and cache the SHA-256 of model_file only when needed."""
        path = self.model.expanded_model_file
        if not path.is_file():
            raise FileNotFoundError(f"Model file not found: {path}")
        st = path.stat()
        if (
            not force
            and self.model.has_valid_sha()
            and self.model.sha256_file_size == st.st_size
            and self.model.sha256_file_mtime_ns == st.st_mtime_ns
        ):
            return self.model.sha256

        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(8 * 1024 * 1024), b""):
                h.update(chunk)
        digest = h.hexdigest()
        self.model.sha256 = digest
        self.model.sha256_file_size = st.st_size
        self.model.sha256_file_mtime_ns = st.st_mtime_ns
        return digest


def _toml_val(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_val(v) for v in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)


def dumps_session(session: StudySession) -> str:
    """Serialize a StudySession to clean, deterministic TOML."""
    lines: list[str] = [
        "# babregen-slm persistent study session (replaces ephemeral shell variables)",
        f"format = {_toml_val(session.format)}",
        f"project_root = {_toml_val(session.project_root)}",
        f"examples_repo = {_toml_val(session.examples_repo)}",
        f"examples_tag = {_toml_val(session.examples_tag)}",
        f"study_dir = {_toml_val(session.study_dir)}",
        f"branch = {_toml_val(session.branch)}",
        f"protocol = {_toml_val(session.protocol)}",
        f"freeze_tag = {_toml_val(session.freeze_tag)}",
        f"units = {_toml_val(session.units)}",
        f"seeds_start = {_toml_val(session.seeds_start)}",
        f"seeds_end = {_toml_val(session.seeds_end)}",
        f"repeat_unit = {_toml_val(session.repeat_unit)}",
        f"repeat_seed = {_toml_val(session.repeat_seed)}",
        f"mutate_timeout = {_toml_val(session.mutate_timeout)}",
        f"practice_coding = {_toml_val(session.practice_coding)}",
        "",
        "[model]",
    ]
    for field_name in (
        "endpoint",
        "generator",
        "proposer",
        "coach",
        "model_file",
        "sha256",
        "sha256_file_size",
        "sha256_file_mtime_ns",
        "context_length",
        "parallel",
        "template",
        "reasoning",
        "attempts",
        "temperature",
        "top_p",
        "top_k",
        "score_timeout",
    ):
        lines.append(f"{field_name} = {_toml_val(getattr(session.model, field_name))}")

    lines.extend(["", "[publish]"])
    for field_name in ("enabled", "remote_url", "archive_branch", "published_tag"):
        lines.append(f"{field_name} = {_toml_val(getattr(session.publish, field_name))}")

    return "\n".join(lines) + "\n"


def loads_session(text: str) -> StudySession:
    """Parse a StudySession from TOML text."""
    raw = tomllib.loads(text)
    model_raw = raw.get("model", {})
    publish_raw = raw.get("publish", {})

    model = ModelConfig(
        endpoint=str(model_raw.get("endpoint", ModelConfig.endpoint)),
        generator=str(model_raw.get("generator", ModelConfig.generator)),
        proposer=str(model_raw.get("proposer", ModelConfig.proposer)),
        coach=str(model_raw.get("coach", ModelConfig.coach)),
        model_file=str(model_raw.get("model_file", ModelConfig.model_file)),
        sha256=str(model_raw.get("sha256", "")),
        sha256_file_size=int(model_raw.get("sha256_file_size", 0)),
        sha256_file_mtime_ns=int(model_raw.get("sha256_file_mtime_ns", 0)),
        context_length=int(model_raw.get("context_length", ModelConfig.context_length)),
        parallel=int(model_raw.get("parallel", ModelConfig.parallel)),
        template=str(model_raw.get("template", ModelConfig.template)),
        reasoning=str(model_raw.get("reasoning", ModelConfig.reasoning)),
        attempts=int(model_raw.get("attempts", ModelConfig.attempts)),
        temperature=float(model_raw.get("temperature", ModelConfig.temperature)),
        top_p=float(model_raw.get("top_p", ModelConfig.top_p)),
        top_k=int(model_raw.get("top_k", ModelConfig.top_k)),
        score_timeout=int(model_raw.get("score_timeout", ModelConfig.score_timeout)),
    )
    publish = PublishConfig(
        enabled=bool(publish_raw.get("enabled", False)),
        remote_url=str(publish_raw.get("remote_url", "")),
        archive_branch=str(publish_raw.get("archive_branch", "")),
        published_tag=str(publish_raw.get("published_tag", "")),
    )
    return StudySession(
        format=int(raw.get("format", 1)),
        project_root=str(raw.get("project_root", StudySession.project_root)),
        examples_repo=str(raw.get("examples_repo", StudySession.examples_repo)),
        examples_tag=str(raw.get("examples_tag", StudySession.examples_tag)),
        study_dir=str(raw.get("study_dir", StudySession.study_dir)),
        branch=str(raw.get("branch", StudySession.branch)),
        protocol=str(raw.get("protocol", StudySession.protocol)),
        freeze_tag=str(raw.get("freeze_tag", StudySession.freeze_tag)),
        units=[str(u) for u in raw.get("units", ["fibonacci", "primes"])],
        seeds_start=int(raw.get("seeds_start", 1)),
        seeds_end=int(raw.get("seeds_end", 20)),
        repeat_unit=str(raw.get("repeat_unit", "fibonacci")),
        repeat_seed=int(raw.get("repeat_seed", 1)),
        mutate_timeout=int(raw.get("mutate_timeout", 10)),
        practice_coding=bool(raw.get("practice_coding", False)),
        model=model,
        publish=publish,
    )


class SessionStore:
    """Loads and saves StudySession to disk cleanly."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def default_path(cls, base_dir: Path | None = None) -> Path:
        root = base_dir if base_dir is not None else Path.cwd()
        return root / DEFAULT_SESSION_DIR / DEFAULT_SESSION_FILENAME

    def exists(self) -> bool:
        return self.path.is_file()

    def load(self) -> StudySession:
        if not self.path.is_file():
            return StudySession()
        return loads_session(self.path.read_text(encoding="utf-8"))

    def save(self, session: StudySession) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = dumps_session(session)
        # Validate round-trip before writing
        tomllib.loads(text)
        tmp = self.path.with_suffix(".toml.tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(self.path)
        return self.path
