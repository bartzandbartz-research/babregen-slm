# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Durable evaluations of the unit babregen_slm.ui.config (regen/units/ui.config.toml).

The strict loading and writing of machine.toml. They bind to the public contract and build
every file below a temporary directory.
"""

from __future__ import annotations

import stat

import pytest
from babregen._tools import ConfigurationError

from babregen_slm.ui import config

SHA = "ab" * 32

pytestmark = pytest.mark.regen


def test_a_missing_file_gives_the_defaults(tmp_path):
    assert config.load_machine(tmp_path) == config.MachineConfig()
    assert config.MachineConfig().effective_port == config.DEFAULT_PORT == 8765


def test_machine_toml_round_trips_and_is_private(tmp_path):
    chosen = config.MachineConfig(
        9000,
        config.LocalOptions(
            "qwen/qwen3-coder-30b", SHA, 32768, "http://127.0.0.1:1234"
        ),
    )
    path = config.write_machine(tmp_path, chosen)
    assert config.load_machine(tmp_path) == chosen
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not list(tmp_path.glob(".*.tmp"))


def test_unset_keys_are_left_out(tmp_path):
    config.write_machine(tmp_path, config.MachineConfig())
    assert (tmp_path / "machine.toml").read_text() == "format = 1\n"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("format = 1\nport = 1\nsurprise = 2\n", "unknown key 'surprise'"),
        ("format = 1\n[local]\nmodle = 'x'\n", "unknown key local.'modle'"),
        ("port = 8765\n", "format must be 1"),
        ("format = 2\n", "format must be 1"),
        ("format = 1\nport = '80'\n", "port must be an integer"),
        ("format = 1\nport = true\n", "port must be an integer"),
        ("format = 1\nport = 70000\n", "port must be a number from 1 to 65535"),
        ("format = 1\n[local]\nmodel_sha256 = 'abc'\n", "64 hexadecimal digits"),
        ("format = 1\n[local]\ncontext_length = 0\n", "positive integer"),
        ("format = 1\n[local]\nendpoint = 'http://example.org'\n", "of this machine"),
        ("format = 1\n[local]\nendpoint = 'file:///x'\n", "of this machine"),
        ("format = 1\nport = \n", "invalid TOML"),
    ],
)
def test_machine_toml_is_strict_and_names_the_file(tmp_path, text, message):
    (tmp_path / "machine.toml").write_text(text)
    with pytest.raises(ConfigurationError) as caught:
        config.load_machine(tmp_path)
    assert str(tmp_path / "machine.toml") in str(caught.value)
    assert message in str(caught.value)


def test_the_settings_form_means_not_set_by_an_empty_field():
    fields = {"port": "", "model": " m ", "context_length": "4096", "endpoint": ""}
    machine = config.machine_from_fields(fields)
    assert machine.port is None
    assert machine.local == config.LocalOptions("m", None, 4096, None)


@pytest.mark.parametrize(
    "fields",
    [{"port": "abc"}, {"port": "0"}, {"port": "-1"}, {"context_length": "1.5"}],
)
def test_the_settings_form_refuses_a_value_that_is_not_in_range(fields):
    with pytest.raises(ConfigurationError):
        config.machine_from_fields(fields)


def test_a_model_that_starts_with_a_dash_is_refused_because_it_becomes_an_argument():
    with pytest.raises(ValueError, match="must not start with a dash"):
        config.LocalOptions(model="--help")
    assert config.LocalOptions(model="qwen/x").model == "qwen/x"


def _choices(option: str) -> tuple[str, ...]:
    """The values that the command line takes for an option of ``local``."""
    from babregen.cli import build_parser

    (commands,) = [a for a in build_parser()._actions if a.dest == "command"]
    (found,) = [a for a in commands.choices["local"]._actions if a.dest == option]
    return tuple(found.choices)


def test_the_template_and_the_reasoning_are_values_of_the_command_line(tmp_path):
    assert sorted(config.TEMPLATES) == sorted(_choices("template"))
    assert sorted(config.REASONING) == sorted(_choices("reasoning"))
    chosen = config.MachineConfig(
        None, config.LocalOptions("m", SHA, 4096, None, "qwen4", "off")
    )
    path = config.write_machine(tmp_path, chosen)
    assert 'template = "qwen4"' in path.read_text()
    assert config.load_machine(tmp_path) == chosen
    form = config.machine_from_fields({"template": " mistral ", "reasoning": "none"})
    assert (form.local.template, form.local.reasoning) == ("mistral", "none")
    assert config.machine_from_fields({"template": ""}).local.template is None
    for fields, word in (
        ({"template": "gpt"}, "template"),
        ({"reasoning": "yes"}, "reasoning"),
    ):
        with pytest.raises(ConfigurationError, match=f"{word} must be one of"):
            config.machine_from_fields(fields)
    path.write_text('format = 1\n[local]\ntemplate = "gpt"\n')
    with pytest.raises(ConfigurationError, match="template must be one of: chatml"):
        config.load_machine(tmp_path)
