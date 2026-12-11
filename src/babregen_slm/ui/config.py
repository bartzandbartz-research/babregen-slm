# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The settings of one machine, ``machine.toml``, loaded strictly.

``machine.toml`` belongs to one clone on one machine, lives below the git directory and can
never be committed: the port of the server and the options of ``local``. It is not a record.
It is read by the rules of ``regen/ui.toml`` (`babregen.studyplan.read_strict`): an unknown
key, a wrong type or a value out of range is a `ConfigurationError` that names the file. The
tracked file ``regen/ui.toml`` with the plan of a study is read and written by
`babregen.studyplan`, which the commands of babregen use too.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from babregen._tools import ConfigurationError
from babregen.spec import toml_string
from babregen.studyplan import FORMAT, read_strict, strict_keys, write_file

__all__ = [
    "DEFAULT_ENDPOINT",
    "DEFAULT_PORT",
    "REASONING",
    "TEMPLATES",
    "LocalOptions",
    "MachineConfig",
    "dump_machine",
    "load_machine",
    "machine_from_fields",
    "machine_path",
    "write_machine",
]

DEFAULT_PORT = 8765
"""The port of the server until the person changes it in the settings."""

DEFAULT_ENDPOINT = "http://127.0.0.1:1234"
"""The model server that is asked if the settings name no endpoint; the default of
``babregen local``. The interface passes it, so a run does not depend on that default."""

TEMPLATES = ("chatml", "mistral", "qwen4")
"""The values of ``--template`` of ``local``. The command line is the source; a test compares."""

REASONING = ("off", "on", "none")
"""The values of ``--reasoning`` of ``local``. The command line is the source; a test compares."""
_SHA = re.compile(r"[0-9a-fA-F]{64}")
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
_ENDPOINT = re.compile(
    r"http://(?P<host>[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::(?P<port>[0-9]{1,5}))?/?"
)
"""The whole text of an endpoint, as the step ``local`` reads it (`drivers.local`): the
settings refuse what that step would refuse when it runs."""


def _oneline(label: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip() or "\n" in value:
        raise ValueError(f"{label} must be one non-empty line of text")
    return value


@dataclass(frozen=True)
class LocalOptions:
    """The options of ``local`` that belong to this machine; ``None`` means not set.

    Attributes:
        model (str | None): Model identifier of the model server.
        model_sha256 (str | None): SHA-256 of the model file, 64 hexadecimal digits.
        context_length (int | None): Context length the model was loaded with.
        endpoint (str | None): URL of the model server; only a local address.
        template (str | None): The prompt format, one of `TEMPLATES`.
        reasoning (str | None): The reasoning mode, one of `REASONING`.

    """

    model: str | None = None
    model_sha256: str | None = None
    context_length: int | None = None
    endpoint: str | None = None
    template: str | None = None
    reasoning: str | None = None

    def __post_init__(self) -> None:
        if self.model is not None:
            text = _oneline("model", self.model)
            if text.startswith("-"):
                raise ValueError("model must not start with a dash")
        if self.model_sha256 is not None and not _SHA.fullmatch(self.model_sha256):
            raise ValueError("model_sha256 must be 64 hexadecimal digits")
        if self.context_length is not None and (
            isinstance(self.context_length, bool)
            or not isinstance(self.context_length, int)
            or self.context_length < 1
        ):
            raise ValueError("context_length must be a positive integer")
        if self.endpoint is not None:
            found = _ENDPOINT.fullmatch(_oneline("endpoint", self.endpoint))
            host = found["host"].lower().strip("[]") if found else ""
            port = int(found["port"] or 80) if found else 0
            if host not in _LOCAL_HOSTS or not 0 < port < 65536:
                raise ValueError(
                    "endpoint must be an address of this machine: "
                    "http://localhost:PORT, http://127.0.0.1:PORT or http://[::1]:PORT, "
                    "with nothing after the port (no path such as /v1, no https, no "
                    "user). This is the rule of the step local"
                )
        for name, value, allowed in (
            ("template", self.template, TEMPLATES),
            ("reasoning", self.reasoning, REASONING),
        ):
            if value is not None and value not in allowed:
                raise ValueError(f"{name} must be one of: {', '.join(allowed)}")


@dataclass(frozen=True)
class MachineConfig:
    """The content of ``machine.toml``.

    Attributes:
        port (int | None): The port of the server; ``None`` means `DEFAULT_PORT`.
        local (LocalOptions): The options of ``local`` for this machine.

    """

    port: int | None = None
    local: LocalOptions = field(default_factory=LocalOptions)

    def __post_init__(self) -> None:
        if self.port is not None and (
            isinstance(self.port, bool)
            or not isinstance(self.port, int)
            or not 1 <= self.port <= 65535
        ):
            raise ValueError("port must be a number from 1 to 65535")

    @property
    def effective_port(self) -> int:
        return self.port if self.port is not None else DEFAULT_PORT


def machine_path(state_dir: Path) -> Path:
    """The path of ``machine.toml`` in the state directory of a project."""
    return state_dir / "machine.toml"


def load_machine(state_dir: Path) -> MachineConfig:
    """Load ``machine.toml`` from `state_dir`; the defaults if it does not exist.

    Args:
        state_dir: The state directory of the project below the git directory.

    Returns:
        MachineConfig: The port and the options of ``local``.

    Raises:
        ConfigurationError: If the file is not valid TOML, has no ``format = 1``, holds
            an unknown key (also in ``[local]``) or a value out of range.

    """
    path = machine_path(state_dir)
    if not path.is_file():
        return MachineConfig()
    data = read_strict(path, {"port": int, "local": dict})
    local = data.get("local", {})
    strict_keys(
        path,
        local,
        {
            "model": str,
            "model_sha256": str,
            "context_length": int,
            "endpoint": str,
            "template": str,
            "reasoning": str,
        },
        "local.",
    )
    try:
        return MachineConfig(data.get("port"), LocalOptions(**local))
    except ValueError as exc:
        raise ConfigurationError(f"{path}: {exc}") from exc


def machine_from_fields(fields: Mapping[str, str]) -> MachineConfig:
    """Build the machine configuration from the text fields of the settings form.

    An empty field means not set.

    Args:
        fields: ``port``, ``model``, ``model_sha256``, ``context_length``,
            ``endpoint``, ``template`` and ``reasoning`` as typed.

    Returns:
        MachineConfig: The validated configuration.

    Raises:
        ConfigurationError: If a field is not a number, out of range or not one of
            the values of its option.

    """

    def get(name: str) -> str | None:
        return fields.get(name, "").strip() or None

    def number(name: str) -> int | None:
        text = get(name)
        if text is None:
            return None
        if not text.isascii() or not text.isdigit():
            raise ConfigurationError(f"{name} must be a whole number")
        return int(text)

    try:
        return MachineConfig(
            number("port"),
            LocalOptions(
                get("model"),
                get("model_sha256"),
                number("context_length"),
                get("endpoint"),
                get("template"),
                get("reasoning"),
            ),
        )
    except ValueError as exc:
        raise ConfigurationError(str(exc)) from exc


def dump_machine(config: MachineConfig) -> str:
    """The text of ``machine.toml`` for `config`; keys that are not set are left out."""
    lines = [f"format = {FORMAT}"]
    if config.port is not None:
        lines.append(f"port = {config.port}")
    local = config.local
    options = [
        (key, value)
        for key, value in (
            ("model", local.model),
            ("model_sha256", local.model_sha256),
            ("context_length", local.context_length),
            ("endpoint", local.endpoint),
            ("template", local.template),
            ("reasoning", local.reasoning),
        )
        if value is not None
    ]
    if options:
        lines += ["", "[local]"]
        for key, value in options:
            shown = toml_string(value) if isinstance(value, str) else str(value)
            lines.append(f"{key} = {shown}")
    return "\n".join(lines) + "\n"


def write_machine(state_dir: Path, config: MachineConfig) -> Path:
    """Write ``machine.toml`` in `state_dir`, readable by the user only; return its path."""
    path = machine_path(state_dir)
    write_file(path, dump_machine(config), 0o600)
    return path
