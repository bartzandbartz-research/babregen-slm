# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""The reference to cite: one entry, the same in every place that shows it.

``CITATION.bib`` is the source. README.md, which the repository and PyPI show, repeats the
entry in a listing; ``CITATION.cff`` holds the same reference; the page ``docs/cite.qmd``
includes the file and offers it for download.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIB = (ROOT / "CITATION.bib").read_text(encoding="utf-8")


def field(name: str) -> str:
    found = re.search(rf"^\s*{name}\s*=\s*{{(.*)}},?$", BIB, re.MULTILINE)
    assert found, name
    return found.group(1).replace("{", "").replace("}", "")


def test_the_entry_names_the_article_on_arxiv():
    assert BIB.startswith("@misc{") and BIB.count("@") == 1
    assert field("eprint") == "2610.17197" and field("archivePrefix") == "arXiv"
    assert field("doi") == f"10.48550/arXiv.{field('eprint')}"
    assert field("url") == f"https://arxiv.org/abs/{field('eprint')}"


def test_the_readme_shows_the_entry_of_the_file():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"```bibtex\n{BIB}```" in readme
    assert "/-/raw/main/CITATION.bib" in readme and field("doi") in readme


def test_the_cff_file_holds_the_same_reference():
    cff = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    preferred = cff.split("preferred-citation:")[1]
    assert f'title: "{field("title")}"' in preferred
    assert (
        f'doi: "{field("doi")}"' in preferred and f'url: "{field("url")}"' in preferred
    )
    assert f"year: {field('year')}" in preferred
    families = re.findall(r'family-names: "(.*)"', preferred)
    assert families == [a.split(",")[0] for a in field("author").split(" and ")]


def test_the_page_includes_the_file_and_the_site_offers_it():
    page = (ROOT / "docs/cite.qmd").read_text(encoding="utf-8")
    assert "{{< include /CITATION.bib >}}" in page and "(../CITATION.bib)" in page
    quarto = (ROOT / "_quarto.yml").read_text(encoding="utf-8")
    assert '- "CITATION.bib"' in quarto and "file: docs/cite.qmd" in quarto


def test_the_project_urls_name_the_article():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert project["project"]["urls"]["Citation"] == field("url")
