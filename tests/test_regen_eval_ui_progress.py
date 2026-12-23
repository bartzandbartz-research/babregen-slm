# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The progress block of a running part (`babregen_slm.ui.progress`)."""

import re

import pytest

from babregen_slm.ui.progress import Item, duration, items_of, progress_html

pytestmark = pytest.mark.regen


def test_a_duration_is_short_and_has_its_unit():
    assert [duration(s) for s in (0.4, 59.6, 190, 3900)] == [
        "0 s",
        "1 min 0 s",
        "3 min 10 s",
        "1 h 5 min",
    ]


def test_the_block_counts_marks_each_item_by_a_sign_and_estimates_the_time_left():
    items = [
        Item("a-seed1-try1", "accepted", "seed 1: accepted", 60.0),
        Item("a-seed2-try1", "rejected", "seed 2: rejected", 120.0),
    ]
    page = progress_html(items, 5, "a, seed 3", since=30.0)
    assert "<strong>2 of 5 finished</strong>" in page and "now run 3: a, seed 3" in page
    # mean 90 s for each of the 3 runs that are left, less the 30 s of the running one
    assert "3 min 0 s so far" in page and "about 4 min 0 s left" in page
    # one segment for each run of the plan: the sign tells the state, not the colour
    bar = page.split('<p class="progress"')[1].split("</p>")[0]
    assert bar.count('<span class="seg') == 5
    assert bar.count("&#10003;") == 1 and bar.count("&#10005;") == 1
    assert '<span class="seg now" title="a, seed 3">3</span>' in bar
    assert bar.count('<span class="seg"></span>') == 2
    # the legend names the states that occur, and the newest finished item is first
    legend = page.split('<p class="legend">')[1].split("</p>")[0]
    assert all(w in legend for w in ("accepted", "rejected", "running", "waiting"))
    table = page.split("<table>")[1]
    assert table.index("a-seed2-try1") < table.index("a-seed1-try1")


def test_a_part_without_times_and_a_finished_part_say_no_time_left():
    page = progress_html([Item("1", "done"), Item("2", "done")], 2, what="step")
    assert "2 of 2 finished" in page and "left" not in page and "so far" not in page
    assert "waiting" not in page and "running" not in page


def test_the_items_come_from_the_rows_of_one_part_with_the_time_of_their_record(
    tmp_path,
):
    run = tmp_path / "a-seed1-try1"
    run.mkdir()
    (run / "run.toml").write_text(
        'started = "2026-12-21T22:39:40Z"\nfinished = "2026-12-21T22:40:09Z"\n'
    )
    rows = [
        ["control", "a-positive", "a", "accepted"],
        ["run", "a-seed1-try1", "a", "seed 1: accepted"],
        ["run", "a-seed2-try1", "a", "seed 2: aborted"],
    ]
    first, second = items_of(rows, "run", tmp_path)
    assert (first.name, first.result, first.seconds) == (
        "a-seed1-try1",
        "accepted",
        29.0,
    )
    assert (second.result, second.seconds) == ("done", None)


def test_the_name_of_a_finished_run_opens_the_module_that_the_run_ended_with(tmp_path):
    run = tmp_path / "a-seed1-try1"
    run.mkdir()
    (run / "run.toml").write_text('unit = "a"\n[final]\nattempt = 2\n')
    (run / "a-1.py").write_text("x = 1\n")
    (run / "a-2.py").write_text("x = 2\n")
    (tmp_path / "a-seed2-try1").mkdir()
    (tmp_path / "a-seed2-try1" / "run.toml").write_text('unit = "a"\n')
    rows = [
        ["run", "a-seed1-try1", "a", "seed 1: accepted"],
        ["run", "a-seed2-try1", "a", "seed 2: aborted"],
    ]
    first, second = items_of(rows, "run", tmp_path)
    assert first.module == run / "a-2.py" and second.module is None
    page = progress_html([first, second], 2)
    link = f'<a href="vscode://file{(run / "a-2.py").resolve().as_posix()}">a-seed1-try1</a>'
    assert link in page
    assert "<td>a-seed2-try1</td>" in page


def test_the_newest_finished_items_are_listed_and_the_ones_before_them_are_folded():
    """A table of all finished runs pushed "Stop after this step" far down the page
    (study of 2026-12-22)."""
    from babregen_slm.ui.progress import SHOWN

    items = [Item(f"a-seed{n}-try1", "accepted", seconds=1.0) for n in range(1, 8)]
    page = progress_html(items, 9, "a, seed 8")
    assert "<details open" not in page  # a reload of the page opens nothing by itself
    shown, folded = page.split("<details>", 1)
    listed = re.findall(r"a-seed(\d)-try1</td>", shown.split("<table>", 1)[1])
    assert listed == ["7", "6", "5"] and len(listed) == SHOWN
    assert "<summary>The 4 finished before them</summary>" in folded
    assert re.findall(r"a-seed(\d)-try1</td>", folded) == ["4", "3", "2", "1"]
    # as many as are listed openly, or fewer, need no fold
    few = progress_html(items[:SHOWN], 9, "a, seed 4")
    assert "<details" not in few and few.count("<tr><td>") == SHOWN


def test_a_caller_that_says_where_the_part_is_gets_the_bar_and_the_legend_alone():
    page = progress_html(
        [Item("change a", "done")], 3, "b", what="change", bar_only=True
    )
    assert page.startswith(
        '<p class="progress" role="img" aria-label="1 of 3 finished">'
    )
    assert '<p class="legend">' in page and "<table>" not in page
    assert "<strong>" not in page and "now change" not in page
