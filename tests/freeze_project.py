# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Helpers for the tests of the freeze by a press.

The templates of the study (`templates/study/` of babregen-examples, from the tag
``babregen-v0.15.0`` on) are written into the sample project from the constants below, with
the unit and the evidence of the sample project. The tests do not depend on a clone of the
examples.
"""

from __future__ import annotations

import html as _html
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

from conftest import git
from fake_server import FakeServer
from machine_file import write_machine
from ui_client import Client, Reply, running

from babregen_slm.lmstudio import DEFAULT_CONTEXT_LENGTH
from babregen_slm.ui import config

MODEL = "fake-model"
SHA = "ab" * 32
TAG = "my-study-v1"
RECORD = "my-study"
STUDY = "regen/runs/study"
HASH_FILE = f"{STUDY}/setup/model-sha256.txt"

PROTOCOL = '''# The protocol record of the study as a template.
format = 1
id = "my-study"
tag = "my-study-v1"
title = "A study on the sample project: one fake model, three seeds, one rater"
driver = "The protocol is fixed before the first run."
assumes = ["model SHA-256 {model_sha256}"]
evidence = ["file:regen/decisions/why-add.toml"]
cite = true
decision = """
(1) Freeze: the tag my-study-v1. (2) Unit: samplepkg.core.calc. (6) Generator: the
model {model} with the file hash {model_sha256}, context length {context_length},
--template qwen4
--reasoning off --temperature 0.7 --top-p 0.8 --top-k 20 --score-timeout 120. (8) Runs:
seeds 1 to 3.
"""
'''

PLAN = """# The plan of the study as a template.
[plan]
units = ["samplepkg.core.calc"]
seeds = [1, 2, 3]
mutate_timeout = 10
attempts = 3
tries = 2
setup = ["model-sha256.txt", "pytest.log"]

[plan.generator]
model = "template-model"
model_sha256 = "0000000000000000000000000000000000000000000000000000000000000000"
context_length = 8192
template = "qwen4"
reasoning = "off"
temperature = 0.7
top_p = 0.8
top_k = 20
score_timeout = 120

[[plan.controls]]
name = "calc-positive"
unit = "samplepkg.core.calc"
expected = "accepted"
source = "module"

[[plan.controls]]
name = "calc-negative"
unit = "samplepkg.core.calc"
expected = "rejected"
source = "docstring"
"""

COPIED = {
    "README.md": ("# The study\n", f"{STUDY}/README.md"),
    "deviations.toml": ("format = 1\n", f"{STUDY}/deviations.toml"),
    "propose_gate.py": ('"""The gate proposer."""\n', f"{STUDY}/propose_gate.py"),
    "propose_coding.py": ('"""The coding proposer."""\n', f"{STUDY}/propose_coding.py"),
    "propose_improve.py": (
        '"""The proposer of the suggestions."""\n',
        f"{STUDY}/propose_improve.py",
    ),
    "agents.toml": ("format = 1\n", "regen/agents.toml"),
}
"""Template name -> (its text, where the press copies it)."""

COMMITTED = sorted(
    [
        *(target for _, target in COPIED.values()),
        f"regen/decisions/{RECORD}.toml",
        "regen/ui.toml",
        "regen/architecture.toml",
    ]
)
"""The files of the one commit of the freeze."""


def add_templates(root: Path, *, commit: bool = True) -> None:
    """Write the templates of the study into the project and commit them."""
    folder = root / "templates" / "study"
    folder.mkdir(parents=True)
    (folder / "protocol.toml").write_text(PROTOCOL, encoding="utf-8")
    (folder / "plan.toml").write_text(PLAN, encoding="utf-8")
    for name, (text, _) in COPIED.items():
        (folder / name).write_text(text, encoding="utf-8")
    if commit:
        git(root, "add", ".")
        git(root, "commit", "-q", "-m", "the templates of the study")


def hash_the_model(root: Path, sha: str = SHA) -> None:
    """The file that the setup of the study writes: the hash of the model file."""
    target = root / HASH_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"{sha}  model.gguf\n", encoding="utf-8")


def branch_of(root: Path) -> str:
    return git(root, "symbolic-ref", "--short", "HEAD")


@contextmanager
def browsing(
    root: Path,
    loaded: tuple[tuple[str, int], ...] = ((MODEL, DEFAULT_CONTEXT_LENGTH),),
):
    """A logged-in browser on the project, with a model server that has `loaded`."""
    with FakeServer({}, loaded=loaded) as model, running(root) as server:
        web = Client(server)
        web.login()
        state = server.app.project.state_dir
        write_machine(state, config.MachineConfig(None, config.LocalOptions(model.url)))
        yield web


def snapshot(root: Path) -> dict[str, bytes]:
    """Every file of the project below the working tree, without the git directory."""
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def text(page: str) -> str:
    """The text of a page without tags, with single spaces and no entities."""
    page = re.sub(
        r'<a href="vscode://[^>]*>(.*?)</a>', r"\1", page
    )  # a file link is text
    return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", page))).strip()


def main_of(page: str) -> str:
    return page.split("<main>", 1)[1].split("</main>", 1)[0]


def until_closed(block: str) -> str:
    """The text of a div up to the tag that closes it, after the start tag: a div inside
    (the formatted decision text) does not end it."""
    depth = 1
    for tag in re.finditer(r"<(/?)div\b", block):
        depth += -1 if tag.group(1) else 1
        if depth == 0:
            return block[: tag.start()]
    return block


def highlighted(page: str) -> list[str]:
    """The controls that look like the one button of the page: a link of the class go and a
    button inside a block of the class lead."""
    found = re.findall(r'<a class="go" href="([^"]+)"', main_of(page))
    for block in main_of(page).split('<div class="lead')[1:]:
        inside = until_closed(block)
        found += [
            f"button {b}" for b in re.findall(r"<button[^>]*>(.*?)</button>", inside)
        ]
    return found


def optional(page: str) -> str:
    """The block "Optional: ..." of a page: a quiet block, never a lead."""
    assert page.count('<div class="about optional">') == 1, page.count("optional")
    return page.split('<div class="about optional">')[1].split("</div>")[0]


def digest_of(page: str) -> str:
    return re.search(r'name="digest" value="([0-9a-f]{64})"', page).group(1)


def press(web: Client, digest: str | None = None, **more: str) -> Reply:
    """Press "Freeze the study" with the digest of the page, or with `digest`."""
    if digest is None:
        digest = digest_of(web.get("/").body)
    return web.post("/freeze", {"digest": digest, **more})


def job_of(web: Client, reply: Reply) -> str:
    """The page of the job that a press started, as History shows it (``?stay=1``): a press
    of the freeze block that ended ok leads back to the setup page otherwise."""
    assert reply.status == 303, (reply.status, text(reply.body)[:300])
    return web.get(reply.headers["location"] + "?stay=1").body


def strict_check(root: Path) -> tuple[int, str]:
    """``babregen check --strict`` as a terminal runs it: the code and the last line."""
    done = subprocess.run(
        [sys.executable, "-m", "babregen", "--root", str(root), "check", "--strict"],
        cwd=root, capture_output=True, text=True, check=False,
    )  # fmt: skip
    return done.returncode, (done.stdout.strip().splitlines() or [""])[-1]
