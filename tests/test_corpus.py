# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The corpus of the coach: its builder, its search, and what it must not hold."""

from __future__ import annotations

import argparse
import inspect
import json
import os
import re
from dataclasses import asdict
from importlib import resources
from pathlib import Path

import pytest

from babregen_slm import corpus, corpus_build
from babregen_slm.corpus import Chunk, Corpus

ROOT = Path(__file__).resolve().parents[1]


def doc(source: str, path: tuple[str, ...], text: str, title: str = "Page") -> Chunk:
    return Chunk(source, "doc", title, path, "", text)


# --- the builder ------------------------------------------------------------------------

PAGE = """\
---
title: "Commands"
format: html
---

Intro of the page. {{< var version >}}

## gate prepare {#sec-prepare}

Run [`gate prepare`](#x) first. **Bold** words lose their marks.

```{python}
#| label: setup
#| eval: false
print("kept as text")
```

```{python}
#| echo: false
secret_setup = 1
```

::: {.callout-note}
A note inside a div.
:::

```bash
# a comment in a fence is no heading
babregen gate prepare
```

### Options

Text of the options.

## Next

Text of next.
"""


def test_a_page_is_cut_at_its_headings_and_stripped_of_markup_lightly():
    chunks = corpus_build.chunks_of(PAGE, "babregen docs/commands.qmd")
    names = [(c.path, c.anchor) for c in chunks]
    assert names == [
        ((), ""),
        (("gate prepare",), "sec-prepare"),
        (("gate prepare", "Options"), "options"),
        (("Next",), "next"),
    ]
    assert {c.title for c in chunks} == {"Commands"}
    intro, prepare, options, nxt = (c.text for c in chunks)
    assert intro == "Intro of the page."  # the shortcode is gone
    assert "format: html" not in "".join(c.text for c in chunks)  # no front matter
    assert "Run `gate prepare` first. Bold words lose their marks." in prepare
    assert '```python\nprint("kept as text")\n```' in prepare  # the cell, as text
    assert "#|" not in prepare and "secret_setup" not in prepare
    assert "A note inside a div." in prepare and ":::" not in prepare
    assert "# a comment in a fence is no heading\nbabregen gate prepare" in prepare
    assert options == "Text of the options." and nxt == "Text of next."


def test_a_long_section_is_split_between_paragraphs_and_a_fence_stays_whole():
    paragraph = "word " * 50  # 250 characters
    fence = "```bash\n" + "\n\n".join(["line"] * 5) + "\n```"
    text = "# T\n\n## S\n\n" + "\n\n".join([paragraph.strip()] * 12 + [fence])
    chunks = corpus_build.chunks_of(text, "p")
    assert len(chunks) > 1
    assert all(len(c.text) <= corpus_build.MAX_CHARS for c in chunks)
    assert {c.path for c in chunks} == {("S",)}
    assert sum(c.text.count(fence) for c in chunks) == 1  # the fence is in one piece
    assert all(c.text.endswith(("word", "```")) for c in chunks)  # cut at a paragraph


def test_a_line_longer_than_the_limit_is_cut_at_a_space():
    chunks = corpus_build.chunks_of("# T\n\n## S\n\n" + "ab " * 1000, "p")
    assert all(len(c.text) <= corpus_build.MAX_CHARS for c in chunks)
    assert "".join(c.text.replace(" ", "") for c in chunks) == "ab" * 1000


def test_the_help_of_every_command_and_subcommand_comes_from_the_parser():
    parser = argparse.ArgumentParser(prog="tool", description="The tool.")
    sub = parser.add_subparsers(dest="command")
    gate = sub.add_parser("gate", help="rate")
    inner = gate.add_subparsers(dest="step")
    inner.add_parser("prepare", help="prepare a gate").add_argument("--figures")
    sub.add_parser("check")
    chunks, hashes = corpus_build.help_chunks(parser, "tool")
    assert sorted(hashes) == [
        "tool --help",
        "tool check --help",
        "tool gate --help",
        "tool gate prepare --help",
    ]
    prepare = [c for c in chunks if c.source == "tool gate prepare --help"]
    assert [c.path for c in prepare] == [("gate prepare",)]
    assert (
        "usage: tool gate prepare" in prepare[0].text and "--figures" in prepare[0].text
    )
    assert all(c.kind == "help" for c in chunks)


def test_a_path_of_this_machine_is_scrubbed_and_counted(tmp_path):
    home = str(Path.home())
    text = f"cd /Users/ann/work && ls /private/tmp/x and /home/bob/y and {home}/z"
    clean, found = corpus_build.scrub(text)
    assert found == 4
    assert clean == "cd <home>/work && ls <tmp> and <home>/y and <home>/z"
    assert corpus_build.scrub("no path here") == ("no path here", 0)


def test_a_rebuild_without_a_change_gives_the_same_bytes():
    one = corpus_build.slm_part(ROOT)
    two = corpus_build.slm_part(ROOT)
    assert one == two
    data = {"format": 1, "packages": {}, "sources": one.sources, "scrubbed": {}}
    data["chunks"] = [asdict(c) for c in one.chunks]
    first = corpus_build.render(data)
    assert first == corpus_build.render(data)
    assert json.loads(first)["chunks"][0]["source"].startswith("babregen-slm ")
    assert "T" not in re.findall(r"\d{4}-\d\d-\d\dT", first)  # no time stamp


def test_babregen_src_may_name_the_checkout_or_its_src(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "README.md").write_text("# R\n")
    assert corpus_build.babregen_root(tmp_path) == tmp_path.resolve()
    assert corpus_build.babregen_root(tmp_path / "src") == tmp_path.resolve()
    empty = tmp_path / "other" / "empty"
    empty.mkdir(parents=True)
    with pytest.raises(FileNotFoundError, match="holds no checkout of babregen"):
        corpus_build.babregen_root(empty)


# --- the search -------------------------------------------------------------------------


def test_a_term_keeps_the_words_of_a_command_line_whole_and_in_parts():
    assert "--figures" in corpus.terms("use --figures now")
    assert {"ui.toml", "ui", "toml"} <= set(corpus.terms("edit ui.toml"))
    assert corpus.terms("check --strict")[0] == "check"
    assert {"--strict", "strict"} <= set(corpus.terms("check --strict"))
    assert corpus.terms("How do I freeze THE Study?") == ["freez", "study"]
    assert corpus.terms("freezing") == corpus.terms("freeze")


SMALL = Corpus(
    [
        doc("a", ("Gate",), "The gate rates mutants on three pages.", "Review"),
        doc("b", ("gate prepare",), "Prepare writes the briefs of the gate.", "Cmd"),
        doc("c", ("Report",), "The report holds the deviations of a study.", "Cmd"),
        doc("d", ("Freeze",), "gate " * 40 + "freeze and tag the study.", "Study"),
    ]
)


def test_the_search_ranks_by_bm25_and_boosts_a_heading_phrase():
    found = SMALL.search("what does gate prepare do", "", 5000)
    assert found[0].source == "b"  # the phrase "gate prepare" names its heading
    assert SMALL.search("deviations", "", 5000)[0].source == "c"
    assert SMALL.search("zebra", "", 5000) == ()  # nothing matches: no excerpt


def test_the_words_of_the_situation_count_less_than_the_question():
    both = SMALL.scores("report", "freeze")
    assert both[2] > both[3] > 0  # the question word wins, the situation word helps
    assert SMALL.search("what does this do?", "gate prepare", 5000)[0].source == "b"


def test_the_search_returns_what_fits_into_the_budget_and_skips_what_does_not():
    cost = lambda c: len(c.text) + corpus.FRAME
    found = SMALL.search("gate", "", 10_000)
    assert len(found) >= 2
    one = cost(found[0])
    assert SMALL.search("gate", "", one) == (found[0],)
    assert sum(map(cost, SMALL.search("gate", "", one + 60))) <= one + 60
    assert SMALL.search("gate", "", 0) == ()
    assert len(SMALL.search("gate", "", 10_000)) <= corpus.MAX_EXCERPTS


# --- the corpus of the package ----------------------------------------------------------


def test_the_corpus_is_package_data_and_loads_from_the_package():
    path = resources.files("babregen_slm") / "data" / "corpus.json"
    assert path.is_file()
    loaded = corpus.load()
    assert loaded is corpus.load() and len(loaded.chunks) > 100
    assert set(loaded.packages) == {"babregen", "babregen-slm"}
    sources = {c.source.split(" docs/")[0].split(" README")[0] for c in loaded.chunks}
    assert {"babregen", "babregen-slm"} <= {s.split(" ")[0] for s in sources}
    assert any(c.kind == "help" and c.path == ("gate prepare",) for c in loaded.chunks)


def test_the_loaded_corpus_holds_no_path_of_this_machine():
    text = (resources.files("babregen_slm") / "data" / "corpus.json").read_text("utf-8")
    for needle in ("/Users/", "/private/", "/home/", str(Path.home()), str(ROOT)):
        assert needle not in text, needle
    assert not os.path.isabs(next(iter(corpus.load().sources)))


def test_no_code_path_of_the_retrieval_takes_a_project_root():
    for function in (corpus.load, corpus.search, Corpus.search, Corpus.scores):
        names = set(inspect.signature(function).parameters)
        assert not names & {"root", "project", "path", "directory", "study"}, function
    source = Path(corpus.__file__).read_text("utf-8")
    assert "Path(" not in source and "open(" not in source
    assert source.count("resources.files") == 1  # one place, and it is the package


def test_the_corpus_is_shipped_in_the_wheel():
    """uv_build takes every file below the module directory, so the file is in the wheel
    if it sits in ``src/babregen_slm`` and no exclude names it."""
    import tomllib

    config = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    assert config["build-system"]["build-backend"] == "uv_build"
    tool = config.get("tool", {}).get("uv", {}).get("build-backend", {})
    assert "data" not in str(tool.get("source-exclude", []))
    assert (ROOT / "src/babregen_slm/data/corpus.json").is_file()


def _stored() -> dict:
    return json.loads((ROOT / "src/babregen_slm/data/corpus.json").read_text("utf-8"))


def _same(part, prefix: str, stored: dict) -> None:
    mine = {k: v for k, v in stored["sources"].items() if k.startswith(prefix)}
    assert part.sources == mine, "a source changed: run make corpus"
    chunks = [c for c in stored["chunks"] if c["source"].startswith(prefix)]
    assert [
        json.loads(json.dumps(asdict(c))) for c in part.chunks
    ] == chunks, "run make corpus"


def test_the_corpus_is_up_to_date():
    stored = _stored()
    from babregen_slm import __version__

    assert stored["packages"]["babregen-slm"] == __version__
    _same(corpus_build.slm_part(ROOT), "babregen-slm ", stored)
    given = os.environ.get("BABREGEN_SRC")
    if not given:
        pytest.skip(
            "BABREGEN_SRC is not set: the part of babregen is compared only when the "
            "checkout of babregen is named (make verify-log BABREGEN_SRC=...)"
        )
    part = corpus_build.babregen_part(corpus_build.babregen_root(given))
    _same(part, "babregen ", stored)
