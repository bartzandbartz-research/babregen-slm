# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Helpers for the tests of the review pages of the interface.

Everything here is a FIXTURE in a temporary project; the answers are dummy answers written
from the data of the page, never a human rating. The projects lie in a subdirectory of their
repository, as the demonstrator does.
"""

from __future__ import annotations

import html as _html
import re
import shutil
import time
from pathlib import Path

from babregen import make_sample_repo, studyplan
from babregen.review import dump
from coding_project import (
    EVAL_FILE,
    EVAL_TEXT,
    RUN_NAME,
    Project,
)
from conftest import git, write
from gate_project import DIR, Flow, mutation_report
from review_data import FIXTURES
from ui_client import Client, Reply

BOUNDARY = "----babregen-test-boundary"


class SubFlow(Flow):
    """A gate session in a project that lies in the subdirectory ``demo`` of its repository.

    The operator steps (the two agents, ``assign``, ``seal``) are the methods that `Flow`
    has; a test calls them between the requests, as an operator in a terminal would.
    """

    def __init__(self, tmp_path: Path, survivors: int = 3) -> None:
        self.tmp = tmp_path
        outer = tmp_path / "outer"
        outer.mkdir()
        self.outer = outer
        root = make_sample_repo(outer / "demo")
        git(outer, "init", "-q", "-b", "main")
        git(outer, "config", "user.name", "Rater")
        git(outer, "config", "user.email", "rater@example.org")
        studyplan.write_ui(root, studyplan.UiConfig(("samplepkg.core",)))
        git(outer, "add", ".")
        git(outer, "commit", "-q", "-m", "init")
        self.root = root
        self.survivors = survivors
        self.dir = root / DIR  # set again when the interface made the directory

    def upstream(self) -> Path:
        """A bare upstream that the branch tracks."""
        bare = self.tmp / "upstream.git"
        git(self.tmp, "init", "-q", "--bare", "-b", "main", str(bare))
        git(self.outer, "remote", "add", "origin", str(bare))
        git(self.outer, "push", "-q", "-u", "origin", "main")
        return bare

    def mutation_report(self) -> str:
        """A committed mutation report in the place of ``mutate``; its path below the project."""
        name = "regen/runs/mutate/2026-01-01-core.calc-abcdef123456.toml"
        data = mutation_report(self.root, self.survivors) | {
            "base": git(self.root, "rev-parse", "HEAD")
        }
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump("mutation", data), encoding="utf-8")
        git(self.root, "add", name)
        git(self.root, "commit", "-q", "-m", "a mutation report")
        return name


def sub_coding(tmp_path: Path) -> Project:
    """A project in the subdirectory ``demo`` of its repository with a rejected run.

    The coding directory is made by the interface, so ``coding`` is set after that.
    """
    outer = tmp_path / "outer"
    outer.mkdir()
    root = make_sample_repo(outer / "demo")
    write(root, EVAL_FILE, EVAL_TEXT)
    git(outer, "init", "-q", "-b", "main")
    git(outer, "config", "user.name", "Rater")
    git(outer, "config", "user.email", "rater@example.org")
    studyplan.write_ui(root, studyplan.UiConfig(("samplepkg.core",)))
    git(outer, "add", ".")
    git(outer, "commit", "-q", "-m", "base")
    base = git(outer, "rev-parse", "HEAD")
    run = root / "regen" / "runs" / "study" / RUN_NAME
    shutil.copytree(FIXTURES / RUN_NAME, run)
    record = (run / "run.toml").read_text(encoding="utf-8")
    old = "044b1390883b0d58c385dacd9295c4eaad594b20"
    (run / "run.toml").write_text(record.replace(old, base), encoding="utf-8")
    return SubProject(root, run, base)


class SubProject(Project):
    """`Project` whose coding directory is the one that the interface made."""

    where: Path | None = None

    @property
    def coding(self) -> Path:  # type: ignore[override]
        assert self.where is not None, "start the coding first"
        return self.where

    def commit(self, *names: str) -> None:
        for name in names:
            git(
                self.root,
                "add",
                f"{self.where.relative_to(self.root).as_posix()}/{name}",
            )
        git(self.root, "commit", "-q", "-m", "step")


class Browser(Client):
    """A `Client` that keeps every body that it was sent, to search them for what must not
    be there."""

    def __init__(self, server) -> None:
        super().__init__(server)
        self.seen: list[tuple[str, str]] = []

    def request(self, method, path, *a, **kw) -> Reply:
        reply = super().request(method, path, *a, **kw)
        self.seen.append((f"{method} {path}", reply.body))
        return reply

    def upload(self, path, body, **kw) -> Reply:
        reply = super().upload(path, body, **kw)
        self.seen.append((f"UPLOAD {path}", reply.body))
        return reply

    def everywhere(self, needle: str) -> list[str]:
        """The requests whose answer holds `needle`."""
        return [what for what, body in self.seen if needle in body]


def multipart_body(
    parts: list[tuple[str, str | None, str | None, bytes]], boundary: str = BOUNDARY
) -> bytes:
    """A ``multipart/form-data`` body; a part is ``(name, filename, content type, bytes)``."""
    out = b""
    for name, filename, kind, data in parts:
        head = f'Content-Disposition: form-data; name="{name}"'
        if filename is not None:
            head += f'; filename="{filename}"'
        if kind is not None:
            head += f"\r\nContent-Type: {kind}"
        out += f"--{boundary}\r\n{head}\r\n\r\n".encode() + data + b"\r\n"
    return out + f"--{boundary}--\r\n".encode()


def give(
    browser: Browser, address: str, file: Path | bytes, token: str | None = None, **kw
) -> Reply:
    """What the file chooser of the page of a directory sends: the token and the file."""
    data = file if isinstance(file, bytes) else file.read_bytes()
    body = multipart_body(
        [
            ("token", None, None, (token or browser.token()).encode()),
            ("answers", "answers.toml", "application/octet-stream", data),
        ]
    )
    return browser.upload(
        f"{address}intake",
        body,
        content_type=f"multipart/form-data; boundary={BOUNDARY}",
        **kw,
    )


def hidden(page: str, action: str) -> dict[str, str]:
    """The hidden fields of the form with `action` on a page."""
    form = re.search(
        rf'<form method="post" action="{re.escape(action)}"[^>]*>(.*?)</form>',
        page,
        re.DOTALL,
    )
    assert form, f"no form {action}"
    return {
        n: _html.unescape(v)
        for n, v in re.findall(r'name="([a-z0-9_]+)" value="([^"]*)"', form.group(1))
    }


def press(
    browser: Browser, address: str, action: str, page: str | None = None
) -> Reply:
    """Press the button of the form `action` on the page `address`, as the browser does."""
    page = page if page is not None else browser.get(address).body
    return browser.post(f"{address}{action}", hidden(page, f"{address}{action}"))


def wait_job(browser: Browser, reply: Reply, seconds: float = 60):
    """Follow the redirect of a POST to its job and wait until it has ended."""
    assert reply.status == 303, (reply.status, reply.body[:400])
    job = reply.headers["location"].rsplit("/", 1)[1]
    store = browser.server.app.store
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        done = store.get(job)
        if not done.running:
            return done
        time.sleep(0.05)
    raise AssertionError("the job did not end")


def address_of(browser: Browser, kind: str) -> str:
    """The address of the one directory of `kind` that the overview lists."""
    found = set(
        re.findall(
            rf'href="(/review/{kind}-[0-9a-f]{{10}}/)"', browser.get("/overview").body
        )
    )
    assert len(found) == 1, found
    return found.pop()
