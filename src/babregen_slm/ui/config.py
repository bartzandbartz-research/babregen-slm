# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The settings of one machine, ``machine.toml``, loaded strictly.

``machine.toml`` belongs to one clone on one machine, lives below the git directory and can
never be committed: the port of the server and the endpoint of the model server. It is not a
record. The generator of a run (model, hash, context length, template, reasoning) is no
setting of a machine: it is the table ``[plan.generator]`` of ``regen/ui.toml``. The file is
read by the rules of ``regen/ui.toml`` (`babregen.studyplan.read_strict`): an unknown key, a
wrong type or a value out of range is a `ConfigurationError` that names the file. The tracked
file ``regen/ui.toml`` with the plan of a study is read and written by `babregen.studyplan`,
which the commands of babregen use too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from babregen._tools import ConfigurationError
from babregen.spec import toml_string
from babregen.studyplan import FORMAT, read_strict, strict_keys, write_file

__all__ = [
    "DEFAULT_ENDPOINT",
    "DEFAULT_PORT",
    "LocalOptions",
    "MachineConfig",
    "dump_machine",
    "load_machine",
    "machine_path",
    "write_machine",
]

DEFAULT_PORT = 8765
"""The port of the server until ``machine.toml`` or ``--port`` names another."""

DEFAULT_ENDPOINT = "http://127.0.0.1:1234"
"""The model server that is asked if ``machine.toml`` names no endpoint; the default of
``babregen local``. The interface passes it, so a run does not depend on that default."""

_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
_ENDPOINT = re.compile(
    r"http://(?P<host>[A-Za-z0-9.-]+|\[[0-9A-Fa-f:]+\])(?::(?P<port>[0-9]{1,5}))?/?"
)
"""The whole text of an endpoint, as the step ``local`` reads it (`drivers.local`): the
file refuses what that step would refuse when it runs."""


_OLD_GENERATOR_KEYS = (
    "model",
    "model_sha256",
    "context_length",
    "template",
    "reasoning",
)
"""The keys that ``[local]`` held before the generator moved to the plan; a file that still
has one is refused, with a message that says which line to delete."""


def _oneline(label: str, value: object) -> str:
    if not isinstance(value, str) or not value.strip() or "\n" in value:
        raise ValueError(f"{label} must be one non-empty line of text")
    return value


@dataclass(frozen=True)
class LocalOptions:
    """The options of ``local`` that belong to this machine: where its model server is.

    Attributes:
        endpoint (str | None): URL of the model server; only a local address. ``None``
            means `DEFAULT_ENDPOINT`.

    """

    endpoint: str | None = None

    def __post_init__(self) -> None:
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


@dataclass(frozen=True)
class MachineConfig:
    """The content of ``machine.toml``.

    Attributes:
        port (int | None): The port of the server; ``None`` means `DEFAULT_PORT`.
        local (LocalOptions): The model server of this machine.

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
        MachineConfig: The port and the endpoint.

    Raises:
        ConfigurationError: If the file is not valid TOML, has no ``format = 1``, holds
            an unknown key (also in ``[local]``, among them the old keys of the
            generator) or a value out of range.

    """
    path = machine_path(state_dir)
    if not path.is_file():
        return MachineConfig()
    data = read_strict(path, {"port": int, "local": dict})
    local = data.get("local", {})
    old = [key for key in _OLD_GENERATOR_KEYS if key in local]
    if old:
        raise ConfigurationError(
            f"{path}: [local] holds {', '.join(old)}, which this file no longer reads: "
            "the generator of a run is the table [plan.generator] of regen/ui.toml. "
            f"Delete {'this line' if len(old) == 1 else 'these lines'} from {path.name}"
        )
    strict_keys(path, local, {"endpoint": str}, "local.")
    try:
        return MachineConfig(data.get("port"), LocalOptions(**local))
    except ValueError as exc:
        raise ConfigurationError(f"{path}: {exc}") from exc


def dump_machine(config: MachineConfig) -> str:
    """The text of ``machine.toml`` for `config`; keys that are not set are left out."""
    lines = [f"format = {FORMAT}"]
    if config.port is not None:
        lines.append(f"port = {config.port}")
    if config.local.endpoint is not None:
        lines += ["", "[local]", f"endpoint = {toml_string(config.local.endpoint)}"]
    return "\n".join(lines) + "\n"


def write_machine(state_dir: Path, config: MachineConfig) -> Path:
    """Write ``machine.toml`` in `state_dir`, readable by the user only; return its path."""
    path = machine_path(state_dir)
    write_file(path, dump_machine(config), 0o600)
    return path
