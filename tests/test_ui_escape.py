# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Tests from the deep check of 2026-12-05: one walk over the pages of a
project whose records, form values, job records and logs hold markup. Whatever comes from a
file of the project or from a form must reach a page escaped.
"""

from __future__ import annotations

import re
import sys
from urllib.parse import quote

import pytest
from conftest import DECISION_FILE, UNIT_FILE, UNIT_NAME, edit, git
from ui_client import Client, running

from babregen_slm.ui.jobs import Outcome

MARK = '<x-r1 q="1">&amp;\'</x-r1>'
RAW = "<x-r1"


@pytest.fixture
def hostile(git_repo):
    """The sample project with the marker in every free text of its records."""
    for old in (
        'summary = "Adds numbers."',
        'scope = "add"',
        'invariant = "add(a, b) == a + b"',
        'reason = "arithmetic"',
        'note = "sums values with add"',
        'note = "teaches add"',
    ):
        key = old.split(" = ")[0]
        edit(git_repo, UNIT_FILE, old, f"{key} = '''{MARK}'''")
    for old in (
        'title = "Addition is needed"',
        'driver = "a user asked"',
        'decision = "provide add"',
        'approved_by = "tester"',
        'assumes = ["integers only"]',
    ):
        key = old.split(" = ")[0]
        new = f"{key} = ['''{MARK}''']" if "[" in old else f"{key} = '''{MARK}'''"
        edit(git_repo, DECISION_FILE, old, new)
    (git_repo / "regen" / "ui.toml").write_text(
        'format = 1\npilots = ["samplepkg.core"]\n'
    )
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-q", "-m", f"records {MARK}")
    return git_repo


def crawl(browser: Client, start: list[str]) -> dict[str, str]:
    """Every page that the links of `start` lead to, by its address."""
    seen: dict[str, str] = {}
    waiting = list(start)
    while waiting and len(seen) < 300:
        path = waiting.pop()
        if path in seen or path.startswith("/static/"):
            continue
        reply = browser.get(path)
        seen[path] = reply.body
        for href in re.findall(r'href="(/[^"/][^"]*|/)"', reply.body):
            target = href.replace("&amp;", "&")
            if target not in seen:
                waiting.append(target)
    return seen


def test_no_page_shows_a_value_of_the_project_or_of_a_form_as_markup(hostile):
    """Sound: the marker never arrives as markup, on any page of the walk."""
    with running(hostile) as srv:
        browser = Client(srv)
        browser.login()
        token = browser.token()
        store = srv.app.store
        # steps that read the records and show them
        for step, fields in (
            ("check", {}),
            ("check", {"strict": "on"}),
            ("deletion-test", {"unit": UNIT_NAME}),
            ("context", {"unit": UNIT_NAME}),
            ("compact", {}),
            ("measures", {}),
            ("explain", {"id": "ARCH01"}),
            ("example", {"kind": "unit"}),
        ):
            browser.post(f"/step/{step}", {**fields, "token": token})
        # forms that take free text: the preview and the refusals
        browser.post(
            "/step/add-intent",
            {"unit": UNIT_NAME, "scope": MARK, "invariant": MARK, "reason": MARK,
             "id": MARK, "evaluations": MARK, "phase": "preview", "token": token},
        )  # fmt: skip
        browser.post(
            "/step/add-intent",
            {"unit": UNIT_NAME, "scope": MARK, "invariant": MARK, "reason": MARK,
             "phase": "preview", "token": token},
        )  # fmt: skip
        browser.post(
            "/step/add-consumer",
            {"unit": UNIT_NAME, "ref": MARK, "kind": "external", "note": MARK,
             "phase": "preview", "token": token},
        )  # fmt: skip
        browser.post(
            "/step/new-decision",
            {"id": "r1-mark", "title": MARK, "driver": MARK, "decision": MARK,
             "approved_by": MARK, "status": "active", "evidence": MARK, "assumes": MARK,
             "alt_option": MARK, "alt_reason": MARK, "phase": "preview", "token": token},
        )  # fmt: skip
        refused = [
            browser.post(
                "/step/new-decision", {"id": MARK, "phase": "preview", "token": token}
            ),
            browser.post(
                "/step/check", {"strict": MARK, "phase": MARK, "token": token}
            ),
            browser.post("/step/context", {"unit": MARK, "token": token}),
            browser.post("/settings", {"model": MARK, "port": MARK, "token": token}),
            browser.post(
                "/settings", {"model": MARK, "endpoint": MARK, "token": token}
            ),
            browser.post("/project", {"protocol": MARK, "study": MARK, "token": token}),
            browser.post("/pilots", {"pilot": MARK, "token": token}),
            browser.get(f"/step/context?unit={quote(MARK)}"),
            browser.get(f"/step/deletion-test?unit={quote(MARK)}&x={quote(MARK)}"),
        ]
        browser.post("/settings", {"model": MARK, "token": token})
        # a job whose record, result and log hold the marker
        store.run(
            MARK,
            MARK,
            {"value": MARK, "list": [MARK, MARK]},
            lambda: Outcome(
                "result",
                MARK,
                message=MARK,
                tables=(
                    {
                        "title": MARK,
                        "headers": [MARK],
                        "rows": [[MARK, {"path": MARK, "line": 3}]],
                    },
                ),
                texts=({"title": MARK, "text": MARK},),
                next=({"text": MARK, "href": "/overview"}, {"text": "x", "href": MARK}),
                form={
                    "action": "/step/check",
                    "button": MARK,
                    "fields": {"strict": MARK},
                },
            ),
        )
        long = store.runner.start(
            "mutate",
            MARK,
            {"unit": MARK},
            [
                sys.executable,
                "-c",
                f"import sys; print({MARK!r}); print({MARK!r}, file=sys.stderr); print('M1 ' + {MARK!r}, file=sys.stderr)",
            ],
            hostile,
            lambda code: Outcome("ok", MARK, message=MARK),
        )
        running_page = browser.get(f"/jobs/{long.id}").body
        for _ in range(100):
            if not store.get(long.id).running:
                break
            import time

            time.sleep(0.05)
        pages = crawl(
            browser, ["/", "/overview", "/jobs", "/settings", "/study/commit"]
        )
        pages["(the page of the running job)"] = running_page
        for at, reply in enumerate(refused):
            pages[f"(refusal {at}, {reply.status})"] = reply.body
    assert len(pages) > 25, sorted(pages)
    assert any("x-r1" in body for body in pages.values()), "the marker is on no page"
    shown = sum(1 for body in pages.values() if "&lt;x-r1" in body)
    assert shown >= 10, f"the marker is on {shown} pages only"
    print(f"\npages walked: {len(pages)}, pages with the escaped marker: {shown}")
    print(
        "\n".join(
            sorted(path[:70] for path, body in pages.items() if "&lt;x-r1" in body)
        )
    )
    raw = sorted(path for path, body in pages.items() if RAW in body)
    assert raw == [], raw
    # nor does a value open an attribute of its own
    broken = sorted(path for path, body in pages.items() if 'q="1"' in body)
    assert broken == [], broken
