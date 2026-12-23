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
import time
from collections.abc import Sequence
from pathlib import Path

import coding_project
from babregen import make_sample_repo, studyplan
from babregen.review import dump, gate
from conftest import git, write
from gate_project import DIR, PROPOSER, Flow, mutation_report
from ui_client import Client, Reply

BOUNDARY = "----babregen-test-boundary"


def sub_repo(tmp_path: Path, files: dict[str, str] | None = None) -> tuple[Path, Path]:
    """A repository ``outer`` with the sample project in its subdirectory ``demo``, with
    `files` and the settings of the interface, committed: the repository and the project.
    """
    outer = tmp_path / "outer"
    outer.mkdir()
    root = make_sample_repo(outer / "demo")
    for name, text in (files or {}).items():
        write(root, name, text)
    git(outer, "init", "-q", "-b", "main")
    git(outer, "config", "user.name", "Rater")
    git(outer, "config", "user.email", "rater@example.org")
    studyplan.write_ui(root, studyplan.UiConfig())
    git(outer, "add", ".")
    git(outer, "commit", "-q", "-m", "init")
    return outer, root


def upstream(tmp_path: Path, outer: Path) -> Path:
    """A bare upstream that the branch of `outer` tracks."""
    bare = tmp_path / "upstream.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    git(outer, "remote", "add", "origin", str(bare))
    git(outer, "push", "-q", "-u", "origin", "main")
    return bare


class SubFlow(Flow):
    """A gate in a project that lies in the subdirectory ``demo`` of its repository, with a
    mutation report that is committed when the gate is prepared. `prepare` prepares it as ``babregen gate prepare`` does,
    with the proposer of the fixture and a draw that the test names."""

    kind, rel = "gate", DIR

    def __init__(self, tmp_path: Path, survivors: int = 3) -> None:
        self.tmp = tmp_path
        self.outer, self.root = sub_repo(tmp_path)
        root = self.root
        self.survivors = survivors
        self.dir = root / DIR
        self.script = tmp_path / "proposer.py"
        self.script.write_text(PROPOSER, encoding="utf-8")

    def report(self, data: dict | None = None) -> None:
        """The committed mutation report that the gate is made from, unless it is there."""
        path = self.root / self.report_rel
        if path.exists():
            return
        data = data or mutation_report(self.root, self.survivors)
        path.parent.mkdir(parents=True, exist_ok=True)
        base = git(self.root, "rev-parse", "HEAD")
        path.write_text(dump("mutation", data | {"base": base}), encoding="utf-8")
        git(self.root, "add", self.report_rel)
        git(self.root, "commit", "-q", "-m", "a mutation report")

    def prepare(self, *args, **kwargs) -> gate.Prepared:
        self.report()
        return super().prepare(*args, **kwargs)

    def started(self) -> None:
        self.report()
        super().started()

    def upstream(self) -> Path:
        return upstream(self.tmp, self.outer)


class SubCoding(coding_project.Flow):
    """A coding in a project that lies in the subdirectory ``demo`` of its repository: the
    runs of `coding_project`, prepared as ``babregen coding prepare`` does, with the
    proposer of the fixture and a draw that the test names."""

    kind, rel = "coding", coding_project.DIR

    def __init__(
        self, tmp_path: Path, runs: Sequence[str] = coding_project.RUNS
    ) -> None:
        self.tmp = tmp_path
        files = {coding_project.EVAL_FILE: coding_project.eval_text()}
        self.outer, self.root = sub_repo(tmp_path, files)
        coding_project.add_runs(self.root, git(self.outer, "rev-parse", "HEAD"), runs)
        git(self.outer, "add", ".")
        git(self.outer, "commit", "-q", "-m", "the runs")
        self.dir = self.root / coding_project.DIR
        self.runs = [self.root / "regen" / "runs" / "study" / name for name in runs]
        self.script = tmp_path / "proposer.py"
        self.script.write_text(coding_project.PROPOSER, encoding="utf-8")
        self.plan = tmp_path / "plan.json"

    def upstream(self) -> Path:
        return upstream(self.tmp, self.outer)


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


def digest_of(flow: Flow | coding_project.Flow) -> str:
    """The page hash that the form of the page of the gate or the coding posts."""
    found = re.search(r'name="page_sha256" value="([0-9a-f]{64})"', flow.page())
    assert found is not None
    return found.group(1)


def submit(
    web: Browser,
    flow: Flow | coding_project.Flow,
    address: str,
    answers: Path | str,
    **kw,
) -> Reply:
    """What the form of the page of a gate or a coding posts: the answers with the line
    ends of a textarea and the page hash. The form carries no token."""
    body = answers.read_text(encoding="utf-8") if isinstance(answers, Path) else answers
    fields = {
        "answers": body.replace("\n", "\r\n"),
        "page_sha256": kw.pop("sha", None) or digest_of(flow),
    }
    return web.post(f"{address}{flow.kind}.html", fields, token=False, **kw)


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
        re.findall(rf'href="(/review/{kind}-[0-9a-f]{{10}}/)"', browser.get("/").body)
    )
    assert len(found) == 1, found
    return found.pop()
