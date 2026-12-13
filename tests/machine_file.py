# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""A ``machine.toml`` for a test. The interface only reads the file: a person writes it, in an
editor, so no function of the package writes it. Everything here is a FIXTURE."""

from __future__ import annotations

from pathlib import Path

from babregen.spec import toml_string

from babregen_slm.ui.config import MachineConfig, machine_path


def write_machine(state_dir: Path, config: MachineConfig) -> Path:
    """Write the file for `config`; keys that are not set are left out."""
    lines = ["format = 1"]
    if config.port is not None:
        lines.append(f"port = {config.port}")
    if config.local.endpoint is not None:
        lines += ["", "[local]", f"endpoint = {toml_string(config.local.endpoint)}"]
    path = machine_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
