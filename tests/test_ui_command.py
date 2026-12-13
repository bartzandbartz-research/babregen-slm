# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""``babregen-slm start``: the command, the launch file and the start of the server."""

from __future__ import annotations

import stat
import threading
import webbrowser

import pytest
from babregen._tools import ConfigurationError
from machine_file import write_machine
from ui_client import Client

from babregen_slm import ui
from babregen_slm.cli import main as slm_main
from babregen_slm.ui import config
from babregen_slm.ui.project import Project


def test_check_prints_the_address_and_serves_nothing(git_repo, capsys):
    assert slm_main(["--root", str(git_repo), "start", "--check"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "http://127.0.0.1:8765/"
    assert not (Project.open(git_repo).state_dir / "launch.html").exists()
    assert not (Project.open(git_repo).state_dir / "jobs").exists()


def test_check_takes_the_port_from_the_option_or_from_machine_toml(git_repo, capsys):
    assert (
        slm_main(["--root", str(git_repo), "start", "--check", "--port", "9001"]) == 0
    )
    assert capsys.readouterr().out.splitlines()[-1] == "http://127.0.0.1:9001/"
    write_machine(Project.open(git_repo).state_dir, config.MachineConfig(9002))
    assert slm_main(["--root", str(git_repo), "start", "--check"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "http://127.0.0.1:9002/"


def test_check_loads_both_configuration_files(git_repo, capsys):
    (git_repo / "regen" / "ui.toml").write_text("format = 1\nzzz = 1\n")
    assert slm_main(["--root", str(git_repo), "start", "--check"]) == 2
    err = capsys.readouterr().err
    assert "ui.toml" in err and "unknown key 'zzz'" in err
    (git_repo / "regen" / "ui.toml").unlink()
    state = Project.open(git_repo).state_dir
    state.mkdir(parents=True)
    (state / "machine.toml").write_text("format = 1\nport = 0\n")
    assert slm_main(["--root", str(git_repo), "start", "--check"]) == 2
    assert "machine.toml" in capsys.readouterr().err


def test_without_a_git_repository_the_command_ends_with_code_2(repo, capsys):
    for arguments in (["start"], ["start", "--check"]):
        assert slm_main(["--root", str(repo), *arguments]) == 2
        assert "not inside a git work tree" in capsys.readouterr().err


def test_serve_writes_a_private_launch_file_and_hands_the_browser_its_path(
    git_repo, monkeypatch
):
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)
    seen: dict = {}

    def ready(server):
        launch = Project.open(git_repo).state_dir / "launch.html"
        seen["mode"] = stat.S_IMODE(launch.stat().st_mode)
        seen["text"] = launch.read_text()
        seen["url"] = server.launch_url

        def browse():  # the server serves only after this function has returned
            browser = Client(server)
            browser.login()
            seen["after"] = launch.exists()
            seen["page"] = browser.get("/").status
            server.shutdown()

        threading.Thread(target=browse).start()

    ui.serve(git_repo, 0, True, ready=ready)
    assert opened == [(Project.open(git_repo).state_dir / "launch.html").as_uri()]
    assert seen["url"].split("token=")[1] not in opened[0]
    assert seen["mode"] == 0o600
    assert f'url={seen["url"]}' in seen["text"]
    assert seen["after"] is False  # forgotten once the token was used
    assert seen["page"] == 200
    assert not (Project.open(git_repo).state_dir / "launch.html").exists()


def test_without_a_browser_the_address_with_the_token_is_printed(git_repo, capsys):
    def ready(server):
        threading.Thread(target=server.shutdown).start()

    ui.serve(git_repo, 0, False, ready=ready)
    out = capsys.readouterr().out
    assert (
        "http://127.0.0.1:" in out and "/launch?token=" in out and "valid once" in out
    )


def test_a_taken_port_ends_serve_with_the_reason(git_repo):
    import socket

    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        with pytest.raises(ConfigurationError, match="not available"):
            ui.serve(git_repo, port, False, ready=lambda s: pytest.fail("served"))


@pytest.mark.parametrize("port", ["-1", "65536", "70000", "99999999999999999999"])
def test_a_port_outside_the_range_is_an_error_with_exit_code_2_and_no_traceback(
    git_repo, capsys, port
):
    for extra in ([], ["--check"]):
        assert (
            slm_main(
                [
                    "--root",
                    str(git_repo),
                    "start",
                    "--no-browser",
                    "--port",
                    port,
                    *extra,
                ]
            )
            == 2
        )
        err = capsys.readouterr().err
        assert "is not a port" in err and "Traceback" not in err


def test_a_sigterm_before_the_server_serves_ends_it_cleanly_and_does_not_hang(git_repo):
    import subprocess
    import sys

    code = "\n".join(
        [
            "import os, signal",
            "kill = lambda s: os.kill(os.getpid(), signal.SIGTERM)",
            "from pathlib import Path",
            "from babregen_slm import ui",
            f"ui.serve(Path({str(git_repo)!r}), 0, False, ready=kill)",
            "print('returned')",
        ]
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert done.returncode == 0 and "returned" in done.stdout, done
    # the launch file with its token is gone and the lock is free
    assert not (Project.open(git_repo).state_dir / "launch.html").exists()
    from babregen_slm.ui.server import create_server

    create_server(Project.open(git_repo), 0).server_close()
