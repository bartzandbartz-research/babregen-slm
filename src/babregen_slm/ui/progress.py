# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The progress of a part that runs: one segment for each item, the time so far and the time
that is left, and the items that are finished, the newest few openly and the rest folded.

The block is built from what the study directory holds, so a reload of the page shows it
again without a memory of the server. A mark is told by its sign and not by its colour: a
check mark for an accepted run, a cross for a rejected one, a dot for an item without a
verdict, the number of the item that runs, and nothing for an item that waits.
"""

from __future__ import annotations

import tomllib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from babregen_slm.ui.html import editor_link, esc

__all__ = ["SHOWN", "Item", "duration", "items_of", "progress_html"]

SHOWN = 3
"""How many finished items the block lists openly, the newest; the ones before them are
folded, so that what follows the block stays near the top of the page."""

_SIGNS = {"accepted": "&#10003;", "rejected": "&#10005;", "done": "&middot;"}


@dataclass(frozen=True)
class Item:
    """One finished item of a part.

    Attributes:
        name (str): What it is, such as the name of a run directory.
        result (str): ``accepted``, ``rejected`` or ``done`` for an item without a verdict.
        said (str): The result in the words of the study page.
        seconds (float | None): How long it took, if its record says so.
        module (Path | None): The module that a run ended with, if its directory holds it.
    """

    name: str
    result: str
    said: str = ""
    seconds: float | None = None
    module: Path | None = None


def duration(seconds: float) -> str:
    """Seconds as a short text: ``45 s``, ``3 min 10 s`` or ``1 h 5 min``.

    Examples:
        ```{python}
        from babregen_slm.ui.progress import duration

        print(duration(45), "|", duration(190), "|", duration(3900))
        ```
    """
    whole = round(seconds)
    if whole < 60:
        return f"{whole} s"
    if whole < 3600:
        return f"{whole // 60} min {whole % 60} s"
    return f"{whole // 3600} h {whole % 3600 // 60} min"


def _record(record: Path) -> tuple[float | None, Path | None]:
    """What a run record says: the time from ``started`` to ``finished``, and the module of
    the last attempt, each only if the record and its directory hold it."""
    try:
        data = tomllib.loads(record.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, None
    try:
        first = datetime.fromisoformat(str(data["started"]))
        last = datetime.fromisoformat(str(data["finished"]))
        seconds = max((last - first).total_seconds(), 0.0)
    except (KeyError, ValueError):
        seconds = None
    final = data.get("final")
    attempt = final.get("attempt") if isinstance(final, dict) else None
    module = record.parent / f"{data.get('unit')}-{attempt}.py"
    return seconds, module if module.is_file() else None


def items_of(
    rows: Sequence[Sequence[str]], part: str, directory: Path
) -> tuple[Item, ...]:
    """The finished items of one part of a study, from the rows of its results.

    Args:
        rows: The rows of `babregen_slm.ui.status.study_rows`: part, name, unit, result.
        part: The part of the rows to take, such as ``run``.
        directory: The directory that holds one directory with a ``run.toml`` for each row.

    Returns:
        tuple[Item, ...]: The items in the order of the rows.
    """
    found = []
    for row in rows:
        if row[0] != part:
            continue
        said = row[3]
        result = next((w for w in ("accepted", "rejected") if said.endswith(w)), "done")
        found.append(
            Item(row[1], result, said, *_record(directory / row[1] / "run.toml"))
        )
    return tuple(found)


def _named(item: Item) -> str:
    """The name of an item; it opens the module that the run ended with if there is one."""
    if item.module is None:
        return esc(item.name)
    return editor_link(item.module, text=item.name)


def progress_html(
    items: Sequence[Item],
    total: int,
    running: str = "",
    since: float | None = None,
    what: str = "run",
    bar_only: bool = False,
) -> str:
    """The progress block: a sentence, the bar of segments, the legend and the finished items.

    Args:
        items: The finished items, in their order.
        total: How many items the part has.
        running: What runs now; ``""`` if nothing does.
        since: The seconds that the running item has taken so far, if known.
        what: The word for one item.
        bar_only: Whether the block is the bar and the legend alone, for a caller whose
            own sentence says where the part is.

    Returns:
        str: HTML. The newest `SHOWN` finished items are listed, the ones before them are
            folded. The name of a finished run opens its module in the editor. The time
            that is left is the mean time of the finished items that record one, times the
            items that are not finished, less the time of the running item.

    Examples:
        ```{python}
        from babregen_slm.ui.progress import Item, progress_html

        page = progress_html([Item("a", "accepted", seconds=60.0)], 3, "b", 20.0)
        print("1 of 3 finished" in page, "about 1 min 40 s left" in page)
        ```
    """
    done = len(items)
    total = max(total, done + (1 if running else 0))
    timed = [i.seconds for i in items if i.seconds is not None]
    words = [f"<strong>{done} of {total} finished</strong>"]
    if running:
        words.append(f"now {esc(what)} {done + 1}: {esc(running)}")
    if timed:
        words.append(f"{duration(sum(timed))} so far")
        left = sum(timed) / len(timed) * (total - done) - (since or 0.0)
        if total > done:
            words.append(f"about {duration(max(left, 0.0))} left")
    segments = [
        f'<span class="seg {i.result}" title="{esc(i.name)}: {esc(i.said or i.result)}">'
        f"{_SIGNS[i.result]}</span>"
        for i in items
    ]
    if running:
        segments.append(
            f'<span class="seg now" title="{esc(running)}">{done + 1}</span>'
        )
    segments += ['<span class="seg"></span>'] * (total - len(segments))
    used = {i.result for i in items}
    legend = [
        f'<span><span class="seg {name}">{_SIGNS[name]}</span> {text}</span>'
        for name, text in (
            ("accepted", "accepted"),
            ("rejected", "rejected"),
            ("done", "finished"),
        )
        if name in used
    ]
    if running:
        legend.append('<span><span class="seg now">n</span> running</span>')
    if total > done + (1 if running else 0):
        legend.append('<span><span class="seg"></span> waiting</span>')
    bar = (
        f'<p class="progress" role="img" aria-label="{done} of {total} finished">'
        f'{"".join(segments)}</p>'
        f'<p class="legend">{"".join(legend)}</p>'
    )
    if bar_only:
        return bar
    rows = [
        f"<tr><td>{n}</td><td>{_named(i)}</td><td>{esc(i.said or i.result)}</td>"
        f"<td>{duration(i.seconds) if i.seconds is not None else '-'}</td></tr>"
        for n, i in reversed(list(enumerate(items, start=1)))
    ]
    head = f"<tr><th>no.</th><th>{esc(what)}</th><th>result</th><th>time</th></tr>"
    table = (
        f"<p>Finished, the newest first:</p><table>{head}{''.join(rows[:SHOWN])}</table>"
        if rows
        else ""
    )
    if len(rows) > SHOWN:
        table += (
            f"<details><summary>The {len(rows) - SHOWN} finished before them</summary>"
            f"<table>{head}{''.join(rows[SHOWN:])}</table></details>"
        )
    return f'<p>{" &middot; ".join(words)}</p>{bar}{table}'
