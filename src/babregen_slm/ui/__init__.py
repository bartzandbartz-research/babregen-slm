# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The browser interface of babregen: ``babregen-slm start``.

A small server on this machine (standard library only, ``127.0.0.1`` only) opens a start
page where the person chooses the package directories where babregen is applied, shows
what is done for every unit, and records every action as a job below the git directory.
`serve` is the only entry; the rules that protect the server are in
`babregen_slm.ui.server`, the pages in `babregen_slm.ui.routes`, the jobs in `babregen_slm.ui.jobs`
and the two configuration files in `babregen_slm.ui.config`.

How the browser gets in: the server writes a file that only the user can read, below the
git directory, which holds the one-time launch token and forwards the browser to the
server. The browser is started with the path of that file, never with the token. With
``open_browser=False`` the address with the token is printed instead.
"""

from __future__ import annotations

import contextlib
import os
import re
import signal
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from pathlib import Path
from types import FrameType

from babregen import studyplan
from babregen._tools import ConfigurationError

from babregen_slm.ui import config
from babregen_slm.ui.project import Project
from babregen_slm.ui.server import AlreadyRunning, UiServer, create_server

__all__ = ["check", "serve"]


def _port(project: Project, port: int | None) -> int:
    machine = config.load_machine(project.state_dir)
    studyplan.load_ui(project.root)
    chosen = machine.effective_port if port is None else port
    if not 0 <= chosen <= 65535:
        raise ConfigurationError(
            f"port {chosen} is not a port: use a number from 0 to 65535"
        )
    if chosen not in (0, machine.effective_port):
        # the port is part of the address under which the browser keeps the answers of a
        # review page, so a run on another port than the usual one is said, not silent
        print(
            f"babregen-slm start: port {chosen} for this run; machine.toml names "
            f"{machine.effective_port}. Answers of a review page that were begun under "
            f"port {machine.effective_port} are shown only there.",
            file=sys.stderr,
        )
    return chosen


def check(root: Path, port: int | None = None) -> str:
    """Load the configuration of the project at `root` and return the address.

    Nothing is served and nothing is written. The address has no token.

    Args:
        root: The project root, inside a git repository.
        port: The port; ``None`` takes the one in ``machine.toml`` or the default.

    Returns:
        str: The address of the setup page.

    Raises:
        ConfigurationError: If `root` is not in a git repository, or ``regen/ui.toml``
            or ``machine.toml`` does not load.

    Examples:
        ```{python}
        import subprocess
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from babregen import make_sample_repo
        from babregen_slm.ui import check

        with TemporaryDirectory() as tmp:
            root = make_sample_repo(Path(tmp) / "demo")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            print(check(root))
        ```
    """
    project = Project.open(root)
    return f"http://127.0.0.1:{_port(project, port)}/"


def _write_launch_file(state_dir: Path, url: str) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = state_dir / "launch.html"
    text = (
        '<!doctype html>\n<meta charset="utf-8">'
        f'<meta http-equiv="refresh" content="0; url={url}">'
        "<title>babregen</title><p>Opening babregen. If nothing happens, "
        f'<a href="{url}">continue</a>.</p>\n'
    )
    # written beside the file and moved into place: a second start that waits for a new
    # launch file never reads half of one
    fresh = path.with_name(f"launch.{os.getpid()}.tmp")
    descriptor = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(text)
    fresh.chmod(0o600)
    os.replace(fresh, path)
    return path


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        found = path.stat()
    except OSError:
        return None
    return found.st_ino, found.st_mtime_ns


def _show(launch: Path, url: str, open_browser: bool) -> None:
    """Lead the person to the launch address: the browser, or the address in words."""
    if not open_browser:
        print(f"babregen-slm start: open {url}  (valid once)")
    elif not webbrowser.open(launch.as_uri()):
        print(
            f"babregen-slm start: no browser was started; open {launch}",
            file=sys.stderr,
        )


def _ask_running(project: Project, running: AlreadyRunning, open_browser: bool) -> None:
    """A second start for a project whose server runs: get a new launch address from it.

    The running server keeps its sessions and its long job. It is asked by SIGUSR1, and
    only if its lock file says that it answers that signal: a server of an older version
    would be ended by it. The answer is a new launch file in the state directory.

    Raises:
        AlreadyRunning: `running` again, if that server cannot be asked or does not answer.
    """
    usr1 = getattr(signal, "SIGUSR1", None)
    if usr1 is None or not running.renews or running.pid is None:
        raise running
    launch = project.state_dir / "launch.html"
    before = _stamp(launch)
    try:
        os.kill(running.pid, usr1)
    except OSError:
        raise running from None
    end = time.monotonic() + 5
    while _stamp(launch) in (None, before):
        if time.monotonic() > end:
            raise running
        time.sleep(0.05)
    found = re.search(r'href="([^"]+)"', launch.read_text(encoding="utf-8"))
    if found is None:
        raise running
    print(
        f"babregen-slm start: the server of this project runs already at {running.address} "
        f"(process {running.pid}). It keeps running with its job; this is a new address "
        "for it."
    )
    _show(launch, found.group(1), open_browser)


def serve(
    root: Path,
    port: int | None = None,
    open_browser: bool = True,
    *,
    ready: Callable[[UiServer], None] | None = None,
    mock_model: bool = False,
) -> None:
    """Serve the interface of the project at `root` until the process is stopped.

    The server binds ``127.0.0.1`` only. A port that is taken is an error; no other port
    is chosen.

    Args:
        root: The project root, inside a git repository.
        port: The port; ``None`` takes the one in ``machine.toml`` or the default.
            Port 0 lets the system choose, which the tests use.
        open_browser: Whether to open the browser with the launch file. If not, the
            address with the launch token is printed.
        ready: Called with the server after it is bound and before it serves; a test
            uses it to learn the port.
        mock_model: Whether the coach answers with a fixed text and asks no model.

    A SIGTERM, a SIGHUP (the terminal was closed) or Ctrl-C stops the server, and with it
    the long job that runs: its process group is terminated, then killed after a short
    grace, and the job is recorded as interrupted. The terminal names the job.

    If a server of the project runs already, no second one is started: the running one is
    asked for a new launch address, which is opened or printed, and it keeps its sessions
    and its job. This is the way in for a browser that has no session cookie.

    Raises:
        ConfigurationError: If `root` is not in a git repository, a configuration file
            does not load, or the port is not available.

    Examples:
        ```{python}
        import contextlib
        import io
        import subprocess
        import threading
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from babregen import make_sample_repo
        from babregen_slm.ui import serve

        with TemporaryDirectory() as tmp:
            root = make_sample_repo(Path(tmp) / "demo")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)

            def stop(server):
                print("serving", server.host.startswith("127.0.0.1:"))
                threading.Thread(target=server.shutdown).start()

            with contextlib.redirect_stdout(io.StringIO()):
                serve(root, 0, open_browser=False, ready=stop)
            print("stopped")
        ```
    """
    project = Project.open(root)
    try:
        server = create_server(project, _port(project, port))
    except AlreadyRunning as running:
        _ask_running(project, running, open_browser)
        return
    server.app.mock_model = mock_model
    stopping = threading.Event()
    previous: dict[int, Callable[[int, FrameType | None], object] | int | None] = {}

    def renew() -> None:
        _write_launch_file(project.state_dir, server.renew_launch())

    if threading.current_thread() is threading.main_thread():
        # SIGTERM, and SIGHUP of a closed terminal, stop the server like Ctrl-C does, so
        # that its long job is stopped too. The handlers are installed as soon as the
        # server exists, so that no moment before serve_forever ends the process without
        # the cleanup; the flag keeps serve_forever from starting after a stop was asked
        # for.
        def stop(number: int, frame: object) -> None:
            stopping.set()
            threading.Thread(target=server.shutdown, daemon=True).start()

        def again(number: int, frame: object) -> None:
            threading.Thread(target=renew, daemon=True).start()

        for name, handler in (("SIGTERM", stop), ("SIGHUP", stop), ("SIGUSR1", again)):
            number = getattr(signal, name, None)
            if number is not None:
                previous[number] = signal.signal(number, handler)
        if hasattr(signal, "SIGUSR1"):
            server.lock.announce(f"{server.origin}/", renews=True)
    url = server.launch_url
    assert url is not None  # a new server has its token
    launch = _write_launch_file(project.state_dir, url)

    def forget() -> None:
        launch.unlink(missing_ok=True)

    server.on_launch = forget
    try:
        with contextlib.suppress(KeyboardInterrupt):
            _show(launch, url, open_browser)
            print(
                f"babregen-slm start: serving {server.origin}/  (Ctrl-C stops)",
                flush=True,
            )
            if ready is not None:
                ready(server)
            if not stopping.is_set():
                server.serve_forever()
    finally:
        if previous:
            # a second Ctrl-C must not end the cleanup: the job would run on unrecorded
            previous[signal.SIGINT] = signal.signal(signal.SIGINT, signal.SIG_IGN)
        runner = server.app.store.runner
        run = runner.running()
        if run is not None:
            print(
                f"babregen-slm start: stopping the job {run.job.id} ({run.job.title}); this "
                "takes some seconds at most",
                file=sys.stderr,
                flush=True,
            )
        runner.stop()
        if run is not None:
            run.done.wait(runner.grace)
            print(
                f"babregen-slm start: the job {run.job.id} was stopped and is recorded as "
                "interrupted. What it had written stays where it is.",
                file=sys.stderr,
                flush=True,
            )
        server.server_close()
        forget()
        for number, handler in previous.items():
            signal.signal(number, handler)
