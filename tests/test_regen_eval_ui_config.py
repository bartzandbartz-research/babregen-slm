# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Durable evaluations of the unit babregen_slm.ui.config (regen/units/ui.config.toml).

The strict loading and writing of machine.toml: the port and the endpoint. They bind to the public contract and build
every file below a temporary directory.
"""

from __future__ import annotations

import dataclasses
import stat

import pytest
from babregen._tools import ConfigurationError
from babregen.drivers import local as driver

from babregen_slm.ui import config

pytestmark = pytest.mark.regen


def test_a_missing_file_gives_the_defaults(tmp_path):
    assert config.load_machine(tmp_path) == config.MachineConfig()
    assert config.MachineConfig().effective_port == config.DEFAULT_PORT == 8765


def test_machine_toml_round_trips_and_is_private(tmp_path):
    chosen = config.MachineConfig(9000, config.LocalOptions("http://127.0.0.1:1234"))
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


def test_a_machine_toml_with_the_old_generator_keys_is_refused_with_the_lines_to_delete(
    tmp_path,
):
    """Before the plan named the generator, ``[local]`` held model, hash, context length,
    template and reasoning. The loader refuses such a file, and the message names the
    file, the keys and what to do: no key is ignored without a word, and no value of the
    file is used for a run."""
    path = tmp_path / "machine.toml"
    path.write_text(
        "format = 1\nport = 9000\n[local]\nmodel = 'm'\nmodel_sha256 = 'ab'\n"
        "context_length = 4096\ntemplate = 'qwen4'\nreasoning = 'off'\n"
        "endpoint = 'http://127.0.0.1:1234'\n"
    )
    with pytest.raises(ConfigurationError) as caught:
        config.load_machine(tmp_path)
    said = str(caught.value)
    assert str(path) in said
    assert "model, model_sha256, context_length, template, reasoning" in said
    assert "[plan.generator]" in said and "Delete these lines" in said
    path.write_text("format = 1\n[local]\nmodel = 'm'\n")
    with pytest.raises(ConfigurationError, match="Delete this line from machine.toml"):
        config.load_machine(tmp_path)


def test_the_machine_has_no_option_of_the_generator():
    """The generator is the table ``[plan.generator]`` of regen/ui.toml and nothing else."""
    assert [f.name for f in dataclasses.fields(config.LocalOptions)] == ["endpoint"]
    for gone in ("TEMPLATES", "REASONING", "machine_from_fields"):
        assert not hasattr(config, gone)


ENDPOINTS = [
    "http://127.0.0.1:1234/v1",  # the base address that the clients of such servers take
    "https://127.0.0.1:1234",
    "http://localhost:1234/v1/completions",
    "http://user@127.0.0.1:1234",
    "http://127.0.0.1:99999",
    "http://127.0.0.1:abc",
    "http://127.0.0.1:1234?x=1",
    "http://127.0.0.1:0",
]


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_machine_toml_refuses_an_endpoint_that_local_refuses(endpoint, tmp_path):
    """The driver takes ``http://<local host>[:<port>][/]`` and nothing else
    (`drivers.local._address`). The file accepted more, and the step then failed when it
    ran. Right is the same rule in both places."""
    with pytest.raises(ConfigurationError):
        driver._address(endpoint)  # the driver refuses it
    (tmp_path / "machine.toml").write_text(
        f'format = 1\n[local]\nendpoint = "{endpoint}"\n'
    )
    with pytest.raises(ConfigurationError, match="of this machine"):
        config.load_machine(tmp_path)


@pytest.mark.parametrize(
    "endpoint",
    ["http://127.0.0.1:1234", "http://localhost:1234/", "http://[::1]:1234"],
)
def test_machine_toml_accepts_what_local_accepts(endpoint, tmp_path):
    driver._address(endpoint)
    config.write_machine(
        tmp_path, config.MachineConfig(None, config.LocalOptions(endpoint))
    )
    assert config.load_machine(tmp_path).local.endpoint == endpoint
