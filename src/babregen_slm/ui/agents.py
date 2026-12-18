# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The commands of the agents, and the approval that each needs.

``regen/agents.toml`` belongs to the project and is committed; only a person writes it, in an
editor. A command line that lies in a repository and runs on a button means that a cloned
repository can bring a command with it, so a command runs only after the person approved it
once in a terminal (``babregen-slm start`` asks). The approval is a record in a file of the user
outside every repository, readable by the user only, bound to the hash of the repository
root, the role and the text of the command including its time limit: a changed argument, role
or project needs a new approval. A request from the browser cannot approve anything, and no
code of the server writes an approval except `approve`, which asks on a terminal.

The role ``gate-propose`` is the proposer of the gate: the program that writes the two
proposals, which ``babregen gate prepare`` runs, once for each stage. The rater may start the
preparation, because it prints no verdict and no reason. ``{stage}`` and ``{dir}`` of its command
go to babregen unchanged, and babregen fills them. ``{model}`` is the model of the plan in
``regen/ui.toml`` for every role.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen._tools import ConfigurationError
from babregen.spec import toml_string
from babregen.studyplan import load_ui

__all__ = [
    "APPROVAL_WORDS",
    "APPROVE_COMMAND",
    "CODING_ROLES",
    "GATE_ROLE",
    "PASSED",
    "PLACEHOLDERS",
    "RESTART_SENTENCE",
    "ROLES",
    "Agent",
    "NotApproved",
    "agents_path",
    "approval_key",
    "approval_state",
    "approvals_path",
    "approve",
    "command_of",
    "expand",
    "find",
    "is_approved",
    "load_agents",
    "plan_model",
    "program_as_found",
    "require",
    "resolve_program",
    "start_command",
    "unapproved",
]

FORMAT = 1
CODING_ROLES = ("coding-propose", "coding-check")
"""The roles that have a button on the page of a coding."""

GATE_ROLE = "gate-propose"
"""The role of the proposer of a gate, which the step "Prepare the gate" runs."""

ROLES = (*CODING_ROLES, GATE_ROLE)
"""The roles that the file may hold."""

PLACEHOLDERS = {
    "coding-propose": ("{brief}", "{target}", "{model}"),
    "coding-check": ("{brief}", "{target}", "{model}"),
    GATE_ROLE: ("{stage}", "{dir}", "{model}"),
}
"""The words of an argument that a role may hold, by role."""

PASSED = ("{stage}", "{dir}")
"""The words that the interface leaves as they are: ``babregen gate prepare`` fills them."""

APPROVE_COMMAND = "babregen-slm start"
"""The command of a terminal that asks to approve the commands of ``regen/agents.toml``."""

RESTART_SENTENCE = (
    f"Stop the interface with Ctrl-C and run {APPROVE_COMMAND} again: it asks you to "
    "approve the agents of regen/agents.toml on the terminal."
)
"""What a page says to a person whose agents are not approved: the approval is asked at the
start of the interface, on the terminal, and nowhere else."""

_TIMEOUT = (1, 86400)
_BRACES = re.compile(r"\{[^{}]*\}")


@dataclass(frozen=True)
class Agent:
    """One agent command of ``regen/agents.toml``.

    Attributes:
        role (str): One of `ROLES`.
        argv (tuple[str, ...]): The program and its arguments; the words of
            `PLACEHOLDERS` for the role are replaced when it runs.
        timeout_s (int): The time limit in seconds; the process group is stopped after it.
    """

    role: str
    argv: tuple[str, ...]
    timeout_s: int


def agents_path(root: Path) -> Path:
    """The path of ``regen/agents.toml`` of the project at `root`."""
    return root / "regen" / "agents.toml"


def _error(path: Path, message: str) -> ConfigurationError:
    return ConfigurationError(f"{path}: {message}")


def load_agents(root: Path) -> tuple[Agent, ...]:
    """Load ``regen/agents.toml`` strictly; no agents if the file does not exist.

    Raises:
        ConfigurationError: Naming the file, if it is not valid TOML, has no ``format = 1``,
            holds an unknown key, a role twice, an unknown role, an ``argv`` that is not a
            non-empty list of non-empty strings, a word in braces that the role does not
            name (`PLACEHOLDERS`), or a time limit outside 1 to 86400 seconds.
    """
    path = agents_path(root)
    if not path.is_file():
        return ()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise _error(path, f"invalid TOML ({exc})") from exc
    for key in data:
        if key not in ("format", "agent"):
            raise _error(path, f"unknown key {key!r}; the keys are: agent, format")
    if data.get("format") != FORMAT or isinstance(data.get("format"), bool):
        raise _error(path, f"format must be {FORMAT}")
    entries = data.get("agent", [])
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise _error(path, "agent must be a list of [[agent]] tables")
    found: list[Agent] = []
    for entry in entries:
        for key in entry:
            if key not in _KEYS:
                raise _error(
                    path,
                    f"unknown key {key!r} in [[agent]]; the keys are: {', '.join(sorted(_KEYS))}",
                )
        role = entry.get("role")
        if role not in ROLES:
            raise _error(path, f"role must be one of {', '.join(ROLES)}")
        if any(a.role == role for a in found):
            raise _error(path, f"the role {role} is given twice")
        argv, seconds = entry.get("argv"), entry.get("timeout_s")
        for reason in (_argv_refusal(role, argv), _timeout_refusal(seconds)):
            if reason:
                raise _error(path, reason)
        found.append(Agent(role, tuple(argv), seconds))
    return tuple(found)


_KEYS = ("role", "argv", "timeout_s")


def _argv_refusal(role: str, argv: object) -> str:
    """Why `argv` is not a command line that may run, or ``""``."""
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(a, str) and a and "\0" not in a for a in argv)
    ):
        return "argv must be a non-empty list of non-empty strings"
    allowed = PLACEHOLDERS[role]
    for word in (w for a in argv for w in _BRACES.findall(a)):
        if word not in allowed:
            return (
                f"{word} is not a word that is replaced; only {', '.join(allowed)} are"
            )
    return ""


def _timeout_refusal(seconds: object) -> str:
    """Why `seconds` is not a time limit, or ``""``."""
    low, high = _TIMEOUT
    if (
        isinstance(seconds, bool)
        or not isinstance(seconds, int)
        or not low <= seconds <= high
    ):
        return f"timeout_s must be a whole number from {low} to {high}"
    return ""


def find(root: Path, role: str) -> Agent | None:
    """The configured agent of a role, if any."""
    return next((a for a in load_agents(root) if a.role == role), None)


def expand(agent: Agent, values: Mapping[str, str]) -> list[str]:
    """The argument list with the words of `values` replaced and nothing else.

    `values` maps a name to its text, as ``{"model": "m"}`` for ``{model}``. A word of the
    role that is neither in `values` nor in `PASSED` has no value, which is an error.

    Raises:
        ConfigurationError: Naming the word, if an argument holds one that has no value.
    """
    out = []
    for argument in agent.argv:
        for word in PLACEHOLDERS[agent.role]:
            if word in argument and word not in PASSED and not values.get(word[1:-1]):
                raise ConfigurationError(
                    f"the command of {agent.role} names {word}, and there is no value for it"
                    + (
                        ": the plan names no model ([plan.generator] model of regen/ui.toml)"
                        if word == "{model}"
                        else ""
                    )
                )
        for name, text in values.items():
            if "{" + name + "}" in argument:
                if text.startswith("-"):
                    raise ConfigurationError(
                        f'the value "{text}" of {{{name}}} in the command of {agent.role} '
                        'begins with "-" and would be read as an option: the command is '
                        "not started"
                    )
                argument = argument.replace("{" + name + "}", text)
        out.append(argument)
    return out


def plan_model(root: Path) -> str:
    """The model of ``[plan.generator]`` in ``regen/ui.toml``; ``""`` if the file names none.

    Raises:
        ConfigurationError: If ``regen/ui.toml`` cannot be loaded.
    """
    made = load_ui(root).plan
    generator = made.generator if made is not None else None
    return generator.model if generator is not None else ""


APPROVAL_WORDS = {
    "no": (
        "is not approved, or something changed since it was approved: the command, a file of "
        "the project that it names, or the program that its first word resolves to in the "
        f"environment of this server, which has the PATH of the terminal that started it. {RESTART_SENTENCE}"
    ),
    "unreadable": (
        "cannot be checked: the file of the approvals cannot be read. "
        f"{RESTART_SENTENCE}"
    ),
}
"""What a page says of a command that cannot run yet, by the state of its approval
(``no`` or ``unreadable``). The word that `approval_state` gives is the key."""


def approval_state(root: Path, agent: Agent) -> str:
    """``yes``, ``no`` or ``unreadable`` (the approvals file cannot be read)."""
    try:
        return "yes" if is_approved(root, agent) else "no"
    except ConfigurationError:
        return "unreadable"


class NotApproved(ConfigurationError):
    """The command of a role is in the file, and a person has not approved it in a terminal
    (or something that the approval is bound to changed)."""


def require(root: Path, role: str) -> Agent:
    """The configured and approved agent of `role`.

    Raises:
        NotApproved: If the entry exists and is not approved.
        ConfigurationError: If the file cannot be loaded or has no entry for the role. The
            message names the file and the role, and how to write it.
    """
    path = agents_path(root).relative_to(root).as_posix()
    try:
        agent = find(root, role)
    except ConfigurationError as exc:
        raise ConfigurationError(str(exc).replace(f"{root}/", "")) from exc
    if agent is None:
        what = "has no entry" if agents_path(root).is_file() else "does not exist"
        raise ConfigurationError(
            f"{path} {what} for the role {role}. Write it (`babregen help example agents` prints "
            f"a template) and approve it: {RESTART_SENTENCE}"
        )
    state = approval_state(root, agent)
    if state != "yes":
        raise NotApproved(f"The command for {role} in {path} {APPROVAL_WORDS[state]}")
    return agent


def command_of(
    root: Path, role: str, values: Mapping[str, str]
) -> tuple[Agent, list[str]]:
    """The approved agent of `role` and its argument list, expanded with `values`, with
    the program as a terminal in the project root would start it (`program_as_found`).

    Raises:
        NotApproved: See `require`.
        ConfigurationError: See `require` and `expand`.
    """
    agent = require(root, role)
    return agent, start_command(root, agent, values)


def start_command(root: Path, agent: Agent, values: Mapping[str, str]) -> list[str]:
    """The argument list of `agent`, expanded with `values`, started by the program that a
    terminal in the project root would start.

    Raises:
        NotApproved: If the program was there at the approval and is gone now.
        ConfigurationError: See `expand`.
    """
    argv = expand(agent, values)
    program = program_as_found(root, agent.argv[0])
    if program is None:
        raise NotApproved(
            f"The program {agent.argv[0]} of the command for {agent.role} in "
            "regen/agents.toml cannot be found any more. Nothing was started."
        )
    argv[0] = str(program)
    return argv


# --- the approval ----------------------------------------------------------------------


def approvals_path() -> Path:
    """The file of the approvals: ``babregen/ui-approvals.toml`` below the configuration
    directory of the user (``$XDG_CONFIG_HOME``, else ``~/.config``)."""
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "babregen" / "ui-approvals.toml"


def resolve_program(root: Path, name: str) -> Path | None:
    """The one rule that turns the first word of a command into a program, at approval and at
    run time: an absolute path as it is, a path with a slash against the project root (the
    working directory of the run), a plain name through ``PATH``. Symbolic links are resolved,
    and the result must be an executable file.

    Returns:
        Path | None: The absolute path of the program, or ``None`` if there is none.
    """
    found = program_as_found(root, name)
    return found.resolve() if found is not None else None


def program_as_found(root: Path, name: str) -> Path | None:
    """The program of a command by the rule of `resolve_program`, with its symbolic links
    kept: the absolute path that a terminal in the project root would start.

    This is what runs. The ``python`` of a virtual environment is a link to the interpreter
    that the environment was made from, and that interpreter knows the environment only
    when it is started by the link. The approval is bound to the resolved file
    (`resolve_program`), so a link that points elsewhere later needs a new approval.

    Returns:
        Path | None: The absolute path, or ``None`` if there is no such executable file.
    """
    if os.path.isabs(name):
        found: str | None = name
    elif "/" in name:
        found = str(root / name)
    else:
        found = shutil.which(name)
    if not found:
        return None
    path = Path(os.path.abspath(found))
    return path if path.is_file() and os.access(path, os.X_OK) else None


def _inside(root: Path, path: Path) -> bool:
    return path.resolve().is_relative_to(root.resolve())


def bound_files(root: Path, agent: Agent, program: Path) -> list[tuple[str, str]]:
    """The files of the project whose content an approval is bound to, with their SHA-256.

    The program, if it lies below the project, and every literal argument that names an
    existing regular file below the project (a relative one against the project root). An
    argument that holds a word of the role (`PLACEHOLDERS`) is filled in at run time and is
    left out.
    A script of the repository that changes after the approval therefore needs a new one.
    """
    names = [program] if _inside(root, program) else []
    for argument in agent.argv[1:]:
        if any(word in argument for word in PLACEHOLDERS[agent.role]):
            continue
        path = Path(argument) if os.path.isabs(argument) else root / argument
        if "\0" not in argument and path.is_file() and _inside(root, path):
            names.append(path)
    base = root.resolve()
    found = {
        path.resolve()
        .relative_to(base)
        .as_posix(): hashlib.sha256(path.resolve().read_bytes())
        .hexdigest()
        for path in names
    }
    return sorted(found.items())


def approval_key(root: Path, agent: Agent) -> str:
    """What an approval is bound to: the hash of the repository root, the role, the text of
    the command with its time limit, the resolved program, and the content of the project files
    that the command names (`bound_files`).

    Raises:
        ConfigurationError: If the program does not resolve (`resolve_program`): a command
            whose program is not there can be neither approved nor run.
    """
    program = resolve_program(root, agent.argv[0])
    if program is None:
        raise ConfigurationError(
            f"the program {agent.argv[0]!r} of {agent.role} does not resolve to an executable file"
        )
    text = json.dumps(
        {
            "root_sha256": hashlib.sha256(
                str(root.resolve()).encode("utf-8")
            ).hexdigest(),
            "role": agent.role,
            "argv": list(agent.argv),
            "timeout_s": agent.timeout_s,
            "program": str(program),
            "bound": bound_files(root, agent, program),
        },
        sort_keys=True,
        ensure_ascii=True,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_keys(path: Path) -> list[str]:
    if not path.is_file():
        return []
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        entries = data.get("approval", [])
        if data.get("format") != FORMAT or not isinstance(entries, list):
            raise ValueError("not a file of approvals")
        return [
            str(e["key"])
            for e in entries
            if re.fullmatch(r"[0-9a-f]{64}", str(e["key"]))
        ]
    except (OSError, ValueError, KeyError, TypeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigurationError(f"{path}: cannot read the approvals ({exc})") from exc


def is_approved(root: Path, agent: Agent) -> bool:
    """Whether this command of this role in this project was approved in a terminal, with
    this program and these files. A program that does not resolve is not approved.

    Raises:
        ConfigurationError: If the file of the approvals cannot be read.
    """
    try:
        key = approval_key(root, agent)
    except ConfigurationError:
        return False
    return key in _read_keys(approvals_path())


def _outside_every_repository(path: Path) -> None:
    folder = path.parent
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    inside = _git.run(folder, "rev-parse", "--is-inside-work-tree")
    if inside.returncode == 0 and inside.stdout.strip() == "true":
        raise ConfigurationError(
            f"{path} lies inside a repository; the approvals belong to the user, outside every "
            "repository. Set XDG_CONFIG_HOME to a directory that is none."
        )


def _record(root: Path, agent: Agent, path: Path) -> None:
    keys = _read_keys(path)
    key = approval_key(root, agent)
    if key in keys:
        return
    old = path.read_text(encoding="utf-8") if path.is_file() else f"format = {FORMAT}\n"
    when = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    block = (
        f"\n[[approval]]\nkey = {toml_string(key)}\nrole = {toml_string(agent.role)}\n"
        f"approved = {toml_string(when)}\n"
    )
    temporary = path.with_name(f".{path.name}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(old + block)
    os.replace(temporary, path)


def _describe(root: Path, agent: Agent) -> str:
    program = resolve_program(root, agent.argv[0])
    lines = [
        f"role:               {agent.role}",
        f"project:            {root.resolve()}",
        f"working directory:  {root.resolve()}",
        f"program resolved:   {program or 'NOT FOUND: this command cannot be approved'}",
        f"time limit:         {agent.timeout_s} seconds",
        f"arguments, in full (no shell; {', '.join(PLACEHOLDERS[agent.role])} are replaced):",
    ]
    lines += [f"  [{i}] {json.dumps(a)}" for i, a in enumerate(agent.argv)]
    if program is not None:
        files = bound_files(root, agent, program)
        lines.append("files bound by their content (a change needs a new approval):")
        lines += [f"  {name}  sha256 {digest[:16]}..." for name, digest in files] or [
            "  none"
        ]
    lines.append(
        "This command runs with your rights and your environment, without a sandbox. The "
        "approval covers the text of the command, the resolved program and the files listed "
        "above, not what the program does or which other files it reads."
    )
    return "\n".join(lines)


def _approved_or_unresolved(
    root: Path, agent: Agent, out: Callable[[str], None]
) -> bool:
    """True for a command that needs no question: approved already, or not approvable."""
    if resolve_program(root, agent.argv[0]) is None:
        out(
            f"{agent.role}: the program {agent.argv[0]!r} does not resolve; it cannot be approved."
        )
        return True
    return is_approved(root, agent)


def unapproved(root: Path) -> list[Agent]:
    """The agents of ``regen/agents.toml`` that wait for an approval: their program
    resolves, and no approval holds for them now (one that is unreadable counts as none).

    Raises:
        ConfigurationError: If the agents file does not load.
    """
    found = []
    for agent in load_agents(root):
        if resolve_program(root, agent.argv[0]) is None:
            continue
        try:
            if is_approved(root, agent):
                continue
        except ConfigurationError:
            pass
        found.append(agent)
    return found


def approve(
    root: Path,
    ask: Callable[[str], str] | None = None,
    out: Callable[[str], None] | None = None,
    is_terminal: Callable[[], bool] | None = None,
) -> int:
    """Show each configured command that is not approved yet and ask on the terminal.

    Args:
        root: The project root.
        ask: Asks a question and returns the answer; ``input`` if not given.
        out: Prints a line; ``print`` if not given.
        is_terminal: Whether standard input is a terminal; asked of ``sys.stdin`` if not
            given.

    Returns:
        int: How many commands were approved now.

    Raises:
        ConfigurationError: If the agents file does not load, standard input is not a
            terminal (a script cannot approve for a person), or the approvals file would lie
            inside a repository.
    """
    ask, out = ask or input, out or print
    is_terminal = is_terminal or (lambda: sys.stdin.isatty())
    agents = load_agents(root)
    if not agents:
        out(
            "regen/agents.toml configures no agent: nothing to approve. `babregen help example agents` prints a template."
        )
        return 0
    pending = [a for a in agents if not _approved_or_unresolved(root, a, out)]
    for agent in agents:
        if agent not in pending and resolve_program(root, agent.argv[0]) is not None:
            out(f"{agent.role}: approved already, unchanged.")
    if not pending:
        return 0
    if not is_terminal():
        raise ConfigurationError(
            "an approval needs a terminal and a person: standard input is not one"
        )
    path = approvals_path()
    _outside_every_repository(path)
    given = 0
    for agent in pending:
        out(_describe(root, agent))
        if ask("Approve this command for this project? [y/N] ").strip().lower() == "y":
            _record(root, agent, path)
            given += 1
            out(f"{agent.role}: approved.")
        else:
            out(f"{agent.role}: not approved.")
    return given
