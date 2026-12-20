# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""``babregen-slm start``: the one command that takes a beginner from nothing to the page.

It checks what the interface needs, one line for each (git, uv, babregen, the project),
prepares the environment of the project, can fetch the examples of babregen for a person
without a project, asks for the approval of the agents on the terminal, and then serves the
interface (`babregen_slm.ui.serve`).

Everything that changes the machine is shown first and runs only after a ``y`` that a person
types on a terminal: ``git clone`` and ``uv sync`` run as argument lists, never through a
shell. Without a terminal nothing runs; the command says what to run instead. The approval of
the agents is the one of `babregen_slm.ui.agents.approve`, unweakened: no flag, no
environment variable and no page gives it.
"""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from babregen._tools import ConfigurationError

import babregen_slm.pi as pi  # noqa: PLR0402 - the check reads "from babregen_slm import" as the root package
import babregen_slm.ui as ui  # noqa: PLR0402 - the check reads "from babregen_slm import" as the root package
from babregen_slm.preflight import require_babregen, require_pinned_babregen
from babregen_slm.ui import agents

__all__ = [
    "DEFAULT_EXAMPLES",
    "EXAMPLES_URL",
    "EXAMPLE_PROJECT",
    "Console",
    "run_argv",
    "start",
]

EXAMPLES_URL = "https://gitlab.git.nrw/thomas.bartz-beielstein/babregen-examples.git"
"""The repository of the examples; its tags are ``babregen-v<version>``."""

EXAMPLE_PROJECT = "mathregen"
"""The project of the examples that ``--example`` starts."""

DEFAULT_EXAMPLES = "babregen-examples"
"""The directory that ``--example`` clones into if none is named."""

GIT_REMEDY = (
    "git is not on PATH: install it (macOS: `xcode-select --install`; Debian and Ubuntu: "
    "`sudo apt install git`) and run babregen-slm start again."
)
UV_REMEDY = (
    "uv is not on PATH: install it with `curl -LsSf https://astral.sh/uv/install.sh | sh` "
    "and run babregen-slm start again."
)


def run_argv(argv: Sequence[str], cwd: Path) -> int:
    """Run `argv` in `cwd` as an argument list, without a shell, and return its exit code."""
    return subprocess.run(list(argv), cwd=cwd, check=False).returncode


@dataclass
class Console:
    """The terminal of ``start``, so that a test can stand in for the person and the tools.

    Attributes:
        ask (Callable): Asks a question and returns the answer; ``input`` at the time of the
            question.
        out (Callable): Prints a line; ``print``.
        is_terminal (Callable): Whether standard input is a terminal.
        run (Callable): Runs an argument list in a directory and returns its exit code.
    """

    ask: Callable[[str], str] = field(default=lambda question: input(question))
    out: Callable[[str], None] = field(default=lambda line: print(line, flush=True))
    is_terminal: Callable[[], bool] = field(default=lambda: sys.stdin.isatty())
    run: Callable[[Sequence[str], Path], int] = run_argv


def _yes(console: Console, question: str) -> bool:
    return console.ask(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def _tool(console: Console, name: str, remedy: str) -> None:
    found = shutil.which(name)
    if found is None:
        raise ConfigurationError(remedy)
    console.out(f"ok {name}: {found}")


def _pi(console: Console) -> None:
    """One line on pi, the optional coding agent: where it was found and with which sandbox,
    or what its absence means. pi is never started, not even to ask for its version."""
    found = pi.find()
    if found is None:
        console.out(
            "absent pi: not installed, so the coach explains but proposes no changes"
        )
    elif (sandbox := pi.sandbox()) == "none":
        console.out(
            "absent pi: found, but no sandbox on this system: the coach proposes no changes"
        )
    else:
        console.out(f"ok pi: found at {found}, sandbox: {sandbox}")


def _within_work_tree(root: Path) -> bool:
    if not root.is_dir():
        return False
    done = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        check=False,
    )
    return done.returncode == 0 and done.stdout.strip() == "true"


def _project(console: Console, root: Path) -> None:
    """One line "ok", or the remedy: `root` is a babregen project inside a git work tree."""
    if not _within_work_tree(root):
        raise ConfigurationError(
            f"{root} is not inside a git work tree: change to the directory of your "
            "project (it holds regen/architecture.toml), or run `babregen-slm start "
            "--example` to fetch an example project."
        )
    if not (root / "regen" / "architecture.toml").is_file():
        raise ConfigurationError(
            f"{root} is no babregen project (it has no regen/architecture.toml): change "
            "to the directory of your project, or run `babregen-slm start --example` to "
            "fetch an example project."
        )
    console.out(f"ok project: {root}")


def _confirm_commands(
    console: Console, commands: Sequence[tuple[Sequence[str], Path]], then: str
) -> None:
    """Show `commands`, ask once and run them; refuse without a terminal or a yes.

    Raises:
        ConfigurationError: If there is no terminal, the answer is not yes, or a command
            fails. The message names what to run instead.
    """
    shown = [f"  {shlex.join(argv)}    (in {cwd})" for argv, cwd in commands]
    console.out("\n".join(shown))
    if not console.is_terminal():
        raise ConfigurationError(
            "standard input is not a terminal, so nothing was run: run the "
            f"command{'s' if len(commands) > 1 else ''} above yourself, {then}."
        )
    if not _yes(console, "Run them?" if len(commands) > 1 else "Run it now?"):
        raise ConfigurationError(
            f"nothing was run: run the command{'s' if len(commands) > 1 else ''} above "
            f"yourself, {then}."
        )
    for argv, cwd in commands:
        code = console.run(argv, cwd)
        if code != 0:
            raise ConfigurationError(
                f"`{shlex.join(argv)}` ended with exit code {code}: fix what it "
                f"reports, {then}."
            )


def _environment(console: Console, root: Path) -> None:
    """babregen scores candidates with ``<root>/.venv/bin/python`` if it exists, else with
    the interpreter that runs babregen. A project that names an environment and has none
    would be scored with the wrong interpreter, so ``uv sync`` is offered."""
    has_project = any((root / name).is_file() for name in ("pyproject.toml", "uv.lock"))
    if not has_project:
        console.out("ok environment: no pyproject.toml or uv.lock, nothing to sync")
        return
    if (root / ".venv" / "bin" / "python").exists():
        console.out("ok environment: .venv/bin/python exists")
        return
    console.out(
        "The project has pyproject.toml or uv.lock and no .venv/bin/python, so babregen "
        "would score candidates with the interpreter that runs babregen, not with the "
        "one of the project. The command that creates the environment is:"
    )
    _confirm_commands(
        console, [(["uv", "sync"], root)], "then run babregen-slm start again"
    )
    console.out("ok environment: uv sync done")


def example_tag(version: str) -> str:
    """The tag of the examples for babregen `version`.

    The tag of a release is ``babregen-v<version>``. If the examples change for the same
    release of babregen, the new state has the tag ``babregen-v<version>-<n>``, counted
    from 1. The newest such tag is taken, and the tag of the release if the repository
    has none or cannot be asked. Nothing is fetched: git lists the tags of the remote.
    """
    plain = f"babregen-v{version}"
    try:
        done = subprocess.run(
            ["git", "ls-remote", "--tags", "--refs", "--", EXAMPLES_URL, f"{plain}-*"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=20,
            check=False,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return plain
    found = [
        int(m.group(1))
        for line in done.stdout.splitlines()
        if (m := re.search(rf"refs/tags/{re.escape(plain)}-(\d+)$", line))
    ]
    return f"{plain}-{max(found)}" if done.returncode == 0 and found else plain


def _example(console: Console, target: Path) -> Path:
    """Fetch the examples of the installed babregen; return the root of the project.

    Raises:
        ConfigurationError: If `target` exists (nothing is overwritten), the installed
            babregen has no release tag, there is no terminal or no yes, or a command fails.
    """
    version = require_babregen()
    if re.fullmatch(r"\d+\.\d+\.\d+", version) is None:
        raise ConfigurationError(
            f"babregen {version} has no release tag in the examples: clone "
            f"{EXAMPLES_URL} yourself at the tag of your version."
        )
    if target.exists():
        raise ConfigurationError(
            f"{target} exists already, and nothing is overwritten or deleted: name "
            "another directory with --example DIR, or start your project with "
            "`babregen-slm --root DIR start`."
        )
    project = target / EXAMPLE_PROJECT
    tag = example_tag(version)
    clone = ["git", "clone", "--branch", tag, "--", EXAMPLES_URL, str(target)]
    console.out(f"The examples of babregen {version} are fetched with:")
    _confirm_commands(
        console,
        [(clone, Path.cwd()), (["uv", "sync"], project)],
        f"then run babregen-slm --root {project} start",
    )
    return project


def _approve(console: Console, root: Path) -> None:
    """The approval of the agents of ``regen/agents.toml``: on the terminal, by a person.

    Without a terminal nothing is approved, and the command says that the buttons of the gate
    and the coding stay disabled. A file that does not load does not stop the interface; the
    pages name the problem.
    """
    if not agents.agents_path(root).is_file():
        return
    try:
        pending = agents.unapproved(root)
    except ConfigurationError as exc:
        console.out(f"agents: {exc}")
        return
    if not pending:
        return
    if not console.is_terminal():
        console.out(
            "regen/agents.toml has commands that are not approved. The buttons of the "
            "gate and the coding stay disabled until babregen-slm start is run in a "
            "terminal: it asks you to approve them there."
        )
        return
    try:
        agents.approve(root, console.ask, console.out, console.is_terminal)
    except ConfigurationError as exc:
        console.out(f"agents: not approved: {exc}")


def start(
    root: Path,
    *,
    port: int | None = None,
    open_browser: bool = True,
    mock_model: bool = False,
    check: bool = False,
    example: Path | None = None,
    console: Console | None = None,
) -> int:
    """Check, prepare, approve and serve; return the exit code.

    Args:
        root: The project root; ignored with `example`, which names its own.
        port: The port; ``None`` takes the one in ``machine.toml`` or the default.
        open_browser: Whether to open the browser.
        mock_model: Whether the coach answers with a fixed text.
        check: Check and print the address of the interface; prepare nothing, ask nothing and
            serve nothing.
        example: A directory to fetch the examples of babregen into; the interface then
            serves ``<example>/mathregen``.
        console: The terminal; the real one if not given.

    Raises:
        ConfigurationError: A check failed, a command failed or was not confirmed, or the
            configuration does not load. The message is the remedy.
    """
    console = console or Console()
    _tool(console, "git", GIT_REMEDY)
    _tool(console, "uv", UV_REMEDY)
    console.out(f"ok babregen: {require_babregen()}")
    if example is not None:
        if check:
            raise ConfigurationError("--example cannot be combined with --check")
        root = _example(console, example)
    _project(console, root)
    _pi(console)
    require_pinned_babregen(root)
    if check:
        console.out(ui.check(root, port))
        return 0
    _environment(console, root)
    _approve(console, root)
    ui.serve(root, port, open_browser=open_browser, mock_model=mock_model)
    return 0
