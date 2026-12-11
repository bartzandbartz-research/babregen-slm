# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Helpers for the tests of the gate and the coding in the browser.

Everything here is a FIXTURE. Nothing is a human rating. The helpers walk a gate and a coding
through the interface by requests and through the commands of the terminal, so that the two
paths can be compared.
"""

from __future__ import annotations

import contextlib
import html as _html
import io
import re
from pathlib import Path

from babregen.cli import main as cli_main
from babregen.review import dump, gate
from conftest import git
from gate_project import mutation_report
from ui_review_helpers import Browser, SubFlow, address_of, give, press, wait_job

START_FILES = ("gate.toml", "BRIEF-first.md", "BRIEF-second.md", ".gitignore")


def text(page: str) -> str:
    """The words of a page, without tags, one space between them."""
    body = page.split("<main>", 1)[-1].split("</main>", 1)[0]
    body = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", body, flags=re.DOTALL)
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", body)).split())


def cli(root: Path, *argv: str) -> tuple[int, str]:
    """A command of the terminal, run in this process in the project root: the exit code and
    what it printed."""
    out, err = io.StringIO(), io.StringIO()
    with (
        contextlib.chdir(root),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
    ):
        try:
            code = cli_main(list(argv))
        except SystemExit as exc:
            code = int(exc.code or 0)
    return code, out.getvalue() + err.getvalue()


def many_report(root: Path, survivors: int) -> dict:
    """A mutation report with `survivors` survivors: the real mutants of the sample module,
    repeated under new ids as often as needed (the gate reads the rows, not the module).
    """
    data = mutation_report(root, 4)
    rows = []
    base = data["mutant"]
    for index in range(survivors):
        row = dict(base[index % len(base)])
        row["id"] = f"M{index + 1:03d}"
        row["killed"] = False
        row["detail"] = "survived"
        rows.append(row)
    data["mutant"] = rows
    data["planted"] = len(rows)
    data["killed"] = 0
    return data


class ManyFlow(SubFlow):
    """`SubFlow` with any number of survivors."""

    def mutation_report(self, name: str | None = None) -> str:
        name = name or "regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml"
        data = many_report(self.root, self.survivors) | {
            "base": git(self.root, "rev-parse", "HEAD")
        }
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump("mutation", data), encoding="utf-8")
        git(self.root, "add", name)
        git(self.root, "commit", "-q", "-m", "a mutation report")
        return name

    def operator(self) -> None:
        """What the operator does in a terminal: the two agents, assign and seal."""
        self.write_first()
        gate.assign(self.spec, self.dir)
        self.write_second()
        gate.seal(self.spec, self.dir)


def log(root: Path, since: str) -> list[tuple[str, list[str]]]:
    """The commits after `since`, oldest first: the message and the sorted files."""
    out = []
    for commit in git(root, "rev-list", "--reverse", f"{since}..HEAD").split():
        message = git(root, "log", "-1", "--format=%s", commit)
        files = git(
            root, "show", "--name-status", "--format=", "--no-renames", commit
        ).splitlines()
        out.append((message, sorted(files)))
    return out


def tree(root: Path, rel: str) -> dict[str, str]:
    """The tracked files below `rel` at HEAD with their blob ids."""
    listed = git(root, "ls-tree", "-r", "HEAD", "--", rel).splitlines()
    return {line.split("\t", 1)[1]: line.split()[2] for line in listed}


def export_coding(directory: Path, stage: str, out: Path, **tweak: object) -> Path:
    """What a coding page downloads, written from the data of the built page: dummy answers
    of ``fixture-rater`` for every run of the page."""
    from babregen.judge import sha256
    from coding_project import later
    from gate_project import page_facts
    from review_data import T0, T1, T3

    digest, data = page_facts(
        (directory / f"coding-{stage}.html").read_text(encoding="utf-8")
    )
    rows = []
    for item in data["items"]:
        consts = item["consts"]
        row = {"name": consts["name"], "run_sha256": consts["run_sha256"]}
        if stage == "own":
            row |= {
                "started_at": T0,
                "saved_at": T1,
                "category": "ambiguous knowledge",
                "confidence": "high",
                "gap_report": "",
                "reason": "fixture reason",
                "note": "",
            }
        else:
            row |= {
                "proposal_sha256": consts["proposal_sha256"],
                "started_at": later(),
                "saved_at": later(60),
                "category": "generator error",
                "confidence": "medium",
                "reason": "fixture change",
                "note": "",
            }
        rows.append(row)
    content = {
        "stage": stage,
        "coder": "fixture-rater",
        "page_sha256": digest,
        "previous_sha256": (
            "" if stage == "own" else sha256(directory / "answers-own.toml")
        ),
        "exported_at": T3 if stage == "own" else later(60),
        "run": rows,
        **tweak,
    }
    out.write_text(dump("coding-answers", content), encoding="utf-8")
    return out


__all__ = [
    "START_FILES",
    "Browser",
    "ManyFlow",
    "address_of",
    "cli",
    "export_coding",
    "give",
    "log",
    "many_report",
    "press",
    "text",
    "tree",
    "wait_job",
]
