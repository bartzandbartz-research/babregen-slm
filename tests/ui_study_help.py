# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Helpers for the tests of the overview of a study.

A study is built from fixture files, as `tests/ui_longhelp.py` does, and the two sources
that say what a study holds are read side by side: `babregen_slm.ui.status` (the overview) and
`babregen.study.read_study` (``babregen report``).
"""

from __future__ import annotations

import re
from pathlib import Path

from babregen import load_spec, studyfacts, studyplan
from babregen.review import coding
from babregen.study import Study, read_study
from ui_longhelp import run_toml as _run_toml

from babregen_slm.ui import status

STUDY = "regen/runs/study"
UNIT = "samplepkg.core.calc"


def run_toml(directory: Path, **top) -> None:
    """`ui_longhelp.run_toml` with tables: ``generator={"seed": 1}``, ``base={...}``."""
    tables = {k: top.pop(k) for k in list(top) if isinstance(top[k], dict)}
    _run_toml(directory, **top)
    path = directory / "run.toml"
    text = path.read_text()
    if top.get("status") == "aborted":
        # an aborted run has no verdict: `drivers.local._abort` drops these keys
        text = text.split("\n[final]")[0]
        text = "".join(
            line + "\n"
            for line in text.splitlines()
            if not line.startswith(("accepted =", "rule ="))
        )
    for name, table in tables.items():
        text += f"\n[{name}]\n" + "".join(
            f"{k} = {v!r}\n".replace("'", '"') for k, v in table.items()
        )
    path.write_text(text)


def run(sub: Path, name: str, seed: int = 1, **top) -> Path:
    """A run of the generator directly below the study directory."""
    where = sub / STUDY / name
    run_toml(
        where,
        **({"protocol": "regeneration", "generator": {"seed": seed}} | top),
    )
    return where


def start_coding(sub: Path, where: Path, runs: list[Path]) -> None:
    """A coding whose preparation stopped at its proposer: started and not sealed."""
    try:
        coding.prepare(load_spec(sub), where, runs, ["/usr/bin/false"])
    except coding.Failed:
        return
    raise AssertionError("a proposer that fails prepared a coding")


def name_the_study(sub: Path) -> None:
    studyplan.write_ui(sub, studyplan.UiConfig(study="study"))


def stages(sub: Path, changed: int | None = None) -> dict[str, status.Stage]:
    """The stages of the study as the overview makes them."""
    found = studyfacts.find_results(sub, STUDY)
    reviews = status.review_dirs(load_spec(sub), found)
    if changed is None:
        changed = len(studyfacts.study_changes(sub, STUDY))
    return {s.name: s for s in status.study_stages(found, STUDY, reviews, changed)}


def upcoming(sub: Path, changed: int | None = None) -> list[str]:
    return [name for name, stage in stages(sub, changed).items() if stage.next]


def rows(sub: Path) -> list[list[str]]:
    return status.study_rows(studyfacts.find_results(sub, STUDY), STUDY)


def unit_row(sub: Path, study: str = STUDY, reviews=None) -> status.UnitRow:
    spec = load_spec(sub)
    found = studyfacts.find_results(sub, study)
    if reviews is None:
        reviews = status.review_dirs(spec, found)
    return {r.module: r for r in status.project_rows(spec, reviews, found, study)}[UNIT]


def cells(row: status.UnitRow) -> dict[str, status.Cell]:
    return dict(zip(status.COLUMNS, row.cells, strict=True))


def report(sub: Path) -> Study:
    return read_study(load_spec(sub), sub / STUDY)


def text_of(page: str) -> str:
    """The text of a page without its tags, with single spaces."""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))


def study_table(page: str) -> dict[str, tuple[str, str]]:
    """The table of the stages on the page Study: stage -> (what it holds, the href)."""
    part = page.split("<h2>The stages of the study</h2>", 1)[1].split("</table>", 1)[0]
    out = {}
    for line in re.findall(r"<tr>(.*?)</tr>", part, re.DOTALL):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", line, re.DOTALL)
        if len(tds) != 3:
            continue
        href = re.search(r'href="([^"]+)"', tds[2])
        out[text_of(tds[0]).strip()] = (
            text_of(tds[1]).strip(),
            href[1] if href else "",
        )
    return out
