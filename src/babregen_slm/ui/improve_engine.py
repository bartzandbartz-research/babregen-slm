# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""``babregen improve`` with the functions that the interface asks of a review engine.

`babregen.review.gate` and `babregen.review.coding` have the functions ``status``,
``page_problem``, ``intake`` and ``check``, each called with the records and the directory.
`babregen.review.improve` has no ``status`` and no ``page_problem``, and its ``intake`` wants
the check of an edited suggestion, which only the command makes. The four functions here give
the three reviews one shape. They hold no rule of their own: each calls the function of
babregen that the command calls. Three names of babregen that are not public are used here and
nowhere else: the session and the check of a suggestion, and the functions of a sealed review.
They are imported at the call, because babregen-slm must start with an older babregen to say
which version it needs.

`accepted` and `applied` read what a directory of suggestions says once it is answered: the
suggestions that have a patch, and the commits that applied them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import babregen._git as _git  # noqa: PLR0402 - the check reads "from babregen import" as the root package
from babregen.review.gate import ReviewStatus
from babregen.spec import RegenSpec

from babregen_slm.ui.project import read_toml

if TYPE_CHECKING:
    from babregen.review._sealed import Checked, Session

__all__ = [
    "EVALUATION_TIMEOUT",
    "Accepted",
    "accepted",
    "applied",
    "check",
    "intake",
    "page_problem",
    "status",
]

EVALUATION_TIMEOUT = 120.0
"""Seconds that one evaluation run may take when an edited suggestion is checked again: the
default of ``babregen improve intake``."""


def _session(spec: RegenSpec, directory: Path) -> Session:
    from babregen.review.improve import _Session

    return _Session(spec.root, directory, None)


def status(spec: RegenSpec, directory: Path) -> ReviewStatus:
    """Where a directory of suggestions stands and what moves it on.

    Raises:
        ConfigurationError: If the directory holds no ``improve.toml``.
    """
    from babregen.review import _sealed

    return _sealed.status(_session(spec, directory))


def page_problem(spec: RegenSpec, directory: Path) -> str | None:
    """Why ``improve.html`` is not the page that the files give; ``None`` if it is."""
    from babregen.review import _sealed

    return _sealed.page_problem(_session(spec, directory))


def intake(spec: RegenSpec, directory: Path, file: Path) -> list[dict]:
    """Take the answers in and write the patches; the rows of ``decisions.toml``.

    Raises:
        Failed: If the file is invalid or an edited suggestion fails its check.
        ConfigurationError: If the answers were taken in already or an input changed.
    """
    from babregen.commands.improve import _checker
    from babregen.review import improve

    return improve.intake(
        spec.root, directory, file, _checker(spec, EVALUATION_TIMEOUT)
    )


def check(spec: RegenSpec, directory: Path) -> Checked:
    """Verify a directory of suggestions as far as it has come."""
    from babregen.review import improve

    return improve.check(spec.root, directory)


# --- a directory that is answered -----------------------------------------------------

_ITEM = re.compile(r"^Suggestion (I[0-9]+) of (\S+?), ", re.MULTILINE)
"""How ``babregen improve apply`` begins the text of a commit: the suggestion and its
directory."""


@dataclass(frozen=True)
class Accepted:
    """One accepted suggestion, a row of ``decisions.toml`` with its patch.

    Attributes:
        item (str): Its number, such as ``I1``.
        kind (str): ``evaluation`` or ``sentence``.
        unit (str): The unit.
        intent (str): The intent item.
        function (str): The evaluation that is added, or that first candidates fail.
        kills (tuple[str, ...]): The mutants that a new evaluation kills.
        reason (str): Why the person accepted it.
        patch (str): The path of the patch below the project.
    """

    item: str
    kind: str
    unit: str
    intent: str
    function: str
    kills: tuple[str, ...]
    reason: str
    patch: str


def accepted(root: Path, where: str) -> tuple[Accepted, ...]:
    """The rows of ``decisions.toml`` of the directory `where` that have a patch, in the
    order in which ``babregen improve apply`` takes them; empty before the intake."""
    path = root / where / "decisions.toml"
    try:
        found = read_toml(path).get("suggestion", []) if path.is_file() else []
    except (OSError, ValueError):
        found = []
    rows = [row for row in found if row.get("patch")]
    rows.sort(key=lambda row: int(Path(row["patch"]).name.split("-")[0]))
    return tuple(
        Accepted(
            row["item"], row["kind"], row["unit"], row["intent"], row["function"],
            tuple(row["kills"]), row["reason"], f"{where}/{row['patch']}",
        )
        for row in rows
    )  # fmt: skip


def applied(root: Path, where: str) -> tuple[tuple[str, str, str], ...]:
    """The commits that applied a suggestion of the directory `where`, oldest first: the
    suggestion, the short hash and the subject. They are the commits after the one that
    added the decisions whose text names the suggestion and the directory."""
    since = _git.run(root, "rev-list", "-1", "HEAD", "--", f"{where}/decisions.toml")
    if since.returncode != 0 or not since.stdout.strip():
        return ()
    listed = _git.run(
        root, "log", "--reverse", "--format=%h%x1f%s%x1f%b%x1e", "--fixed-strings",
        f"--grep={where}, ", f"{since.stdout.strip()}..HEAD",
    )  # fmt: skip
    found = []
    for entry in listed.stdout.split("\x1e"):
        parts = entry.strip().split("\x1f")
        named = _ITEM.search(parts[2]) if len(parts) == 3 else None
        if named is not None and named[2] == where:
            found.append((named[1], parts[0], parts[1]))
    return tuple(found)
