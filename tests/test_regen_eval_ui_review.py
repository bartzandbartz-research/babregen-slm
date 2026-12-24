# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Durable evaluations of the unit babregen_slm.ui.review_pages (regen/units/ui.review_pages.toml).

The two human steps through the interface, over a real socket, in projects that lie in a
subdirectory of their repository. The answers are dummy answers that a helper writes from the
data of the page, in a temporary project; nothing here is a human rating. The gate is
prepared by the test with the proposer of the fixture, as the button "Prepare the gate" of
the page Study prepares it.
"""

from __future__ import annotations

import os
import re
import stat
import sys
from pathlib import Path

import pytest
from babregen._tools import ConfigurationError
from babregen.review import gate
from babregen.spec import toml_string
from conftest import git
from gate_project import DIR
from ui_client import running
from ui_review_helpers import (
    Browser,
    SubCoding,
    SubFlow,
    address_of,
    give,
    press,
    wait_job,
)

from babregen_slm.ui import agents, review_pages, reviews, status

pytestmark = pytest.mark.regen

SEALED_MARKERS = ("HONESTMARK", "PLANTEDMARK", "REASONMARK")


@pytest.fixture
def flow(tmp_path):
    return SubFlow(tmp_path)


@pytest.fixture
def web(flow):
    with running(flow.root) as server:
        server.app.store.runner.grace = 0.5
        who = Browser(server)
        who.login()
        yield who


def sealed_gate(web, flow, drawn=()):
    """A gate that is prepared, with an upstream; returns the address of its page."""
    flow.upstream()
    flow.prepare(drawn)
    return address_of(web, "gate")


def test_a_gate_from_its_page_to_verdicts_toml_by_a_file_that_is_taken_in(web, flow):
    """The way without the form of the page: the answers are a file that the person
    uploads, and the commit is a button. One commit holds the rating with the sealed files.
    """
    address = sealed_gate(web, flow, drawn=("I1",))
    page = web.get(address).body
    assert "Rate the survivors" in page and "(stage" not in page
    for role in ("gate-propose", "coding-propose"):
        assert web.post(f"{address}agent", {"role": role}).status in (
            400,
            404,
            405,
            409,
        )
    served = web.get(f"{address}gate.html")
    assert served.status == 200
    assert served.body == review_pages.with_editor_links(
        (flow.dir / "gate.html").read_text(encoding="utf-8"),
        flow.root.resolve(),
        flow.dir.resolve(),
    )
    answers = flow.export()
    taken = wait_job(web, give(web, address, answers))
    assert taken.exit_class == "ok", taken.summary
    assert "rating.toml" in " ".join(taken.files)
    assert (flow.dir / "rating.toml").read_bytes() == answers.read_bytes()
    result = web.get(f"/jobs/{taken.id}").body
    assert "1 of the 2 questions was planted" in result and "I1 (M002)" in result
    page = web.get(address).body
    assert "gate(core.calc): rating" in page
    committed = wait_job(web, press(web, address, "commit", page))
    assert committed.exit_class == "ok", committed.summary
    assert (flow.dir / "verdicts.toml").is_file()
    assert not (flow.dir / ".gitignore").exists()
    assert git(flow.root, "status", "--porcelain") == ""
    final = git(flow.root, "show", "--name-only", "--format=%s", "HEAD").split("\n\n")
    assert final[0] == "gate(core.calc): rating"
    for name in ("verdicts.toml", "rating.toml", "seal.toml", "sealed/draw.toml"):
        assert f"{DIR}/{name}" in final[1], name
    # the check of the gate, as a step page with a table
    checked = wait_job(web, web.post("/step/gate-check", {"dir": DIR}))
    assert checked.exit_class == "ok" and "complete" in checked.summary
    assert not gate.check(flow.spec, flow.dir).problems
    # a text of a proposal is in the page of the gate and in no other answer, the honest
    # proposal of the drawn mutant and the log of the proposer are in none
    shown = {w for m in SEALED_MARKERS for w in web.everywhere(m)}
    assert shown == {f"GET {address}gate.html"}
    assert web.everywhere("HONESTMARK-M002") == web.everywhere("REASONMARK") == []


# -- a review page is served only if it is the page that the files give


def test_a_page_that_is_not_built_or_has_another_name_is_not_reachable_by_its_address(
    web, flow
):
    flow.started()
    address = address_of(web, "gate")
    assert web.get(f"{address}gate.html").status in (404, 409)  # nothing is built yet
    flow.prepare()
    assert web.get(f"{address}gate.html").status == 200
    # a file that somebody placed there is not served, even if it is a page of the engine
    for name in ("gate-blind.html", "gate-second.html", "coding.html"):
        (flow.dir / name).write_bytes((flow.dir / "gate.html").read_bytes())
        refused = web.get(f"{address}{name}")
        assert refused.status == 404 and "page-sha256" not in refused.body, name
    assert web.get("/review/gate-0000000000/gate.html").status == 404


def test_a_page_that_differs_from_the_page_of_the_files_by_one_byte_is_not_served(
    web, flow
):
    address = sealed_gate(web, flow)
    path = flow.dir / "gate.html"
    original = path.read_bytes()
    assert web.get(f"{address}gate.html").status == 200
    for changed in (
        original + b" ",
        original.replace(b"<", b"<!--x-->", 1),
        original[:-1],
    ):
        path.write_bytes(changed)
        refused = web.get(f"{address}gate.html")
        assert refused.status == 409 and "is not served" in refused.body
        assert (
            "page-sha256" not in refused.body and "babregen-review" not in refused.body
        )
        assert not any(m in refused.body for m in SEALED_MARKERS)
    path.write_bytes(original)
    assert web.get(f"{address}gate.html").status == 200


def test_a_review_page_is_served_with_a_policy_of_its_own_by_the_hashes_of_its_own_inline_code(
    web, flow
):
    import base64
    import hashlib

    address = sealed_gate(web, flow)
    served = web.get(f"{address}gate.html")
    text = (flow.dir / "gate.html").read_text(encoding="utf-8")
    style = re.search(r"<style>(.*?)</style>", text, re.DOTALL).group(1)
    script = re.search(r"<script>(.*?)</script>", text, re.DOTALL).group(1)
    sha = (
        lambda part: "'sha256-"
        + base64.b64encode(hashlib.sha256(part.encode()).digest()).decode()
        + "'"
    )
    policy = served.headers["content-security-policy"]
    assert (
        f"style-src {sha(style)};" in policy and f"script-src {sha(script)};" in policy
    )
    assert (
        "default-src 'none'" in policy
        and "form-action 'self'"
        in policy  # the form of the page posts to its own address
        and "frame-ancestors 'none'" in policy
    )
    assert (
        "unsafe" not in policy
        and "connect-src" not in policy
        and policy.count("'self'") == 1  # the form-action and nothing else
    )
    assert (
        served.headers["content-type"] == "text/html; charset=utf-8"
        and served.headers["x-content-type-options"] == "nosniff"
    )
    assert served.headers["cache-control"] == "no-store"
    # the policy is for this route alone: every other page keeps the policy of the interface
    other = web.get(address).headers["content-security-policy"]
    assert "style-src 'self'" in other and "sha256" not in other


def test_the_page_of_a_directory_from_another_version_offers_the_check_only(
    web, flow, monkeypatch
):
    from babregen.review import _engine

    address = sealed_gate(web, flow)
    monkeypatch.setattr(_engine, "__version__", "9.9.9")
    page = web.get(address).body
    assert "use babregen" in page and "Only the check is offered here" in page
    assert (
        "<h2>Next" not in page
        and 'action="/review/' not in page
        and "enctype" not in page
    )
    assert web.get(f"{address}gate.html").status == 409
    for action in ("intake", "commit"):
        assert web.post(f"{address}{action}", {}).status in (409, 415)
    assert web.get("/step/gate-check?dir=" + DIR).status == 200


def test_serving_the_page_of_a_gate_asks_the_engine_and_writes_nothing(
    web, flow, monkeypatch
):
    """The page is compared with its rebuild by `gate.page_problem`, which only reads: no
    call of `gate.prepare`, and no file of the directory changes. A page file that differs
    and a sealed file that differs are refused with 409, each in its own words."""

    def writes(*args, **kwargs):
        raise AssertionError("a GET called gate.prepare")

    address = sealed_gate(web, flow)
    monkeypatch.setattr(gate, "prepare", writes)
    before = {p: p.read_bytes() for p in flow.dir.rglob("*") if p.is_file()}
    assert web.get(f"{address}gate.html").status == 200
    assert before == {p: p.read_bytes() for p in flow.dir.rglob("*") if p.is_file()}
    page = flow.dir / "gate.html"
    page.write_bytes(before[page] + b"\n")
    refused = web.get(f"{address}gate.html")
    assert refused.status == 409 and "it is not served" in refused.body
    assert "Prepare the gate" in refused.body
    page.write_bytes(before[page])
    sealed = flow.sealed("proposals")
    sealed.write_bytes(before[sealed] + b"\n")
    refused = web.get(f"{address}gate.html")
    assert refused.status == 409 and "changed since the seal" in refused.body
    assert "it is not served" not in refused.body
    for marker in SEALED_MARKERS:
        assert marker not in refused.body


def test_a_gate_directory_of_an_earlier_babregen_is_shown_as_unreadable(web, flow):
    """A gate of three stages is not read: its row and its page say so in the sentence of
    babregen, and nothing is offered but the check."""
    sealed_gate(web, flow)
    address = address_of(web, "gate")
    (flow.dir / "rating-blind.toml").write_text("format = 1\n", encoding="utf-8")
    said = status.REVIEWS["gate"].old(flow.dir)
    assert "written by an earlier babregen" in said
    for route in ("/", address):
        assert said in web.get(route).body, route
    page = web.get(address).body
    assert "<h2>Next" not in page and 'action="/review/' not in page
    assert web.get(f"{address}gate.html").status == 409
    assert give(web, address, b"format = 1\n").status == 409


# -- intake: the bytes of the file go to the existing intake, which decides


def test_an_answers_file_that_was_changed_is_refused_in_the_words_of_intake(web, flow):
    address = sealed_gate(web, flow)
    answers = flow.export(page_sha256="0" * 64)
    with pytest.raises(gate.Failed) as expected:
        gate.intake(flow.spec, flow.dir, answers)
    done = wait_job(web, give(web, address, answers))
    assert done.exit_class == "result" and done.summary.startswith("refused: ")
    page = web.get(f"/jobs/{done.id}").body
    for line in expected.value.problems:  # the engine names the file it was given
        words = line.replace(str(answers), "the uploaded file")
        assert words.replace("&", "&amp;") in page or words in page
    assert "export the answers from that page" in page  # and what to do now
    assert (
        str(web.server.app.project.state_dir) not in page and "upload.toml" not in page
    )
    assert not (flow.dir / "rating.toml").exists() and not any(
        p.name == "upload.toml"
        for p in (web.server.app.project.state_dir / "jobs").rglob("*")
    )
    good = wait_job(web, give(web, address, flow.export()))
    assert good.exit_class == "ok"
    again = give(web, address, flow.export())  # a gate is taken in once
    assert again.status == 409 and "The next step is not this one" in again.body


def test_the_bytes_of_the_upload_reach_intake_unchanged(web, flow, monkeypatch):
    address = sealed_gate(web, flow)
    answers = flow.export()
    seen = {}
    real = gate.intake

    def spy(spec, directory, file):
        seen["bytes"] = file.read_bytes()
        seen["mode"] = file.stat().st_mode & 0o777
        seen["parent"] = file.parent
        return real(spec, directory, file)

    monkeypatch.setattr(gate, "intake", spy)
    done = wait_job(
        web,
        give(
            web, address, answers.read_bytes() + b"\r\n# trailing\r\n\x00odd bytes\xff"
        ),
    )
    assert (
        seen["bytes"] == answers.read_bytes() + b"\r\n# trailing\r\n\x00odd bytes\xff"
    )  # not a byte changed
    assert (
        seen["mode"] == 0o600
        and seen["parent"].parent == web.server.app.store.directory
    )
    assert done.exit_class in (
        "result",
        "failed",
    )  # intake refused it, in its own words
    assert not (flow.dir / "upload.toml").exists() and not list(
        seen["parent"].glob("upload.toml")
    )


def test_an_intake_is_refused_unless_the_next_step_is_the_intake(web, flow):
    flow.started()  # not sealed: the next step is the preparation
    address = address_of(web, "gate")
    answers = flow.root / "x.toml"
    answers.write_text("format = 1\n")
    refused = give(web, address, answers)
    assert refused.status == 409 and "The next step is not this one" in refused.body


# -- the upload is parsed strictly; everything that is not the one expected shape is refused


def ok_parts(token="t0ken", data=b"answers = 1\n"):
    return [
        ("token", None, None, token.encode()),
        ("answers", "a.toml", "application/octet-stream", data),
    ]


def test_the_upload_parser_returns_the_bytes_of_the_file_exactly():
    from ui_review_helpers import BOUNDARY, multipart_body

    from babregen_slm.ui import multipart

    raw = b"\x00\xff\r\n--not-the-boundary\r\n\t"
    got = multipart.parse(
        multipart_body(ok_parts(data=raw)), f"multipart/form-data; boundary={BOUNDARY}"
    )
    assert got.data == raw and got.token == "t0ken"
    quoted = multipart.parse(
        multipart_body(ok_parts()), f'multipart/form-data; boundary="{BOUNDARY}"'
    )
    assert quoted.data == b"answers = 1\n"


@pytest.mark.parametrize(
    ("mutate", "why"),
    [
        (lambda p: p[:1], "needs the token and the answers"),
        (lambda p: p[1:], "needs the token and the answers"),
        (
            lambda p: [*p, ("extra", None, None, b"x")],
            "more than two parts|not accepted",
        ),
        (lambda p: [*p, p[0]], "more than two parts|occurs twice"),
        (lambda p: [p[0], p[0]], "occurs twice"),
        (lambda p: [("token", "x.txt", None, b"t"), p[1]], "no file"),
        (lambda p: [p[0], ("answers", None, None, b"x")], "no file"),
        (lambda p: [p[0], ("answers", "a.toml", None, b"")], "empty"),
        (lambda p: [("other", None, None, b"t"), p[1]], "not accepted"),
        (
            lambda p: [
                p[0],
                ("answers", "a.toml", "multipart/mixed; boundary=x", b"x"),
            ],
            "content type",
        ),
        (
            lambda p: [p[0], ("answers", "a.toml", "text/plain\r\nX-Evil: 1", b"x")],
            "header",
        ),
        (lambda p: [("token", None, "text/plain", b"t"), p[1]], "no file"),
        (lambda p: [p[0], ("answers", 'a".toml', None, b"x")], "form-data field"),
        (
            lambda p: [p[0], ("answers", "a" * 300, None, b"x")],
            "form-data field|malformed",
        ),
        (
            lambda p: [p[0], ("answers", "a\x01.toml", None, b"x")],
            "form-data field|malformed",
        ),
    ],
)
def test_the_upload_parser_refuses_what_is_not_the_one_shape(mutate, why):
    from ui_review_helpers import BOUNDARY, multipart_body

    from babregen_slm.ui import multipart

    with pytest.raises(ValueError, match=why):
        multipart.parse(
            multipart_body(mutate(ok_parts())),
            f"multipart/form-data; boundary={BOUNDARY}",
        )


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"garbage",
        b"--B\r\n",  # no parts, no closing
        b'--B\r\nContent-Disposition: form-data; name="token"\r\n\r\nx\r\n--B--\r\nTRAILER',
        b'--B\nContent-Disposition: form-data; name="token"\n\nx\n--B--\n',  # bare line feeds
        b'--B\r\nContent-Disposition: form-data; name="token"\r\nContent-Transfer-Encoding: base64\r\n\r\nx\r\n--B--\r\n',
        b'--B\r\nContent-Disposition: form-data; name="token"\r\nContent-Disposition: form-data; name="answers"\r\n\r\nx\r\n--B--\r\n',
        b'--B\r\nContent-Disposition: form-data; name="token"\r\n\r\nx\r\n--B\r\n\r\n--B--\r\n',
        b"  --B\r\n",
        '--B\r\nContent-Disposition: form-data; name="tokén"\r\n\r\nx\r\n--B--\r\n'.encode(),
    ],
)
def test_the_upload_parser_refuses_broken_framing(raw):
    from babregen_slm.ui import multipart

    with pytest.raises(ValueError):
        multipart.parse(raw, "multipart/form-data; boundary=B")


@pytest.mark.parametrize(
    "content_type",
    [
        "",
        "multipart/mixed; boundary=B",
        "multipart/form-data",
        "multipart/form-data; boundary=",
        "multipart/form-data; boundary=" + "a" * 71,
        "multipart/form-data; boundary=a b",
        "multipart/form-data; boundary=a;b",
        'multipart/form-data; boundary="a"; charset=utf-8',
        "multipart/form-data; charset=utf-8; boundary=B",
        "multipart/form-data; boundary=B\r\nX: y",
        "multipart/form-data; boundary=é",
        "text/plain; boundary=B",
    ],
)
def test_the_upload_parser_refuses_a_boundary_that_is_not_one_plain_token(content_type):
    from ui_review_helpers import multipart_body

    from babregen_slm.ui import multipart

    with pytest.raises(ValueError):
        multipart.parse(multipart_body(ok_parts(), "B"), content_type)


def test_the_upload_over_the_socket_has_the_same_rules_as_every_post_and_a_limit_of_its_own(
    web, flow
):
    from ui_review_helpers import BOUNDARY, multipart_body

    from babregen_slm.ui import multipart

    address = sealed_gate(web, flow)
    kind = f"multipart/form-data; boundary={BOUNDARY}"
    body = multipart_body(ok_parts(token=web.token()))
    where = f"{address}intake"
    assert (
        web.upload(where, body, content_type=kind, origin=False).status == 403
    )  # no own origin
    assert (
        web.upload(
            where, body, content_type=kind, headers={"Origin": "http://evil.example"}
        ).status
        == 403
    )
    assert give(web, address, b"x", token="0" * 64).status == 403  # a wrong token
    assert give(web, address, b"x", token="x").status == 403
    foreign = Browser(web.server)  # no session at all
    assert foreign.upload(where, body, content_type=kind).status == 403
    assert (
        web.upload(where, body, content_type="application/x-www-form-urlencoded").status
        == 415
    )
    assert web.post(where, {"answers": "x"}).status == 415  # a form is not an upload
    assert web.upload(where, body, content_type="multipart/form-data").status == 400
    big = multipart_body(
        ok_parts(token=web.token(), data=b"a" * (multipart.MAX_UPLOAD + 1))
    )
    assert web.upload(where, big, content_type=kind).status == 413
    assert web.upload(where, b"", content_type=kind).status == 400
    assert (
        web.upload(
            where, body, content_type=kind, headers={"Transfer-Encoding": "chunked"}
        ).status
        == 411
    )
    odd = multipart_body([*ok_parts(token=web.token()), ("extra", None, None, b"x")])
    assert web.upload(where, odd, content_type=kind).status == 400
    for reply in (
        web.upload(where, odd, content_type=kind),
        web.upload(where, big, content_type=kind),
    ):
        assert "content-security-policy" in reply.headers
    assert not any(
        j.kind == "review-intake" for j in web.server.app.store.all()
    )  # no job was made
    # the same upload that is valid is taken to the intake, which then decides
    assert give(web, address, flow.export()).status == 303


# -- the proposer of the coding and its approval


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    """The configuration directory of the user for the approvals: outside every repository."""
    home = tmp_path / "config-home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


@pytest.fixture
def project(tmp_path):
    """A project in a subdirectory of its repository with rejected runs and no coding."""
    return SubCoding(tmp_path)


@pytest.fixture
def cweb(project, config_home):
    with running(project.root) as server:
        server.app.store.runner.grace = 0.5
        who = Browser(server)
        who.login()
        yield who


def agents_toml(project, argv, timeout=60):
    text = (
        'format = 1\n\n[[agent]]\nrole = "coding-propose"\nargv = ['
        + ", ".join(toml_string(a) for a in argv)
        + f"]\ntimeout_s = {timeout}\n"
    )
    (project.root / "regen" / "agents.toml").write_text(text, encoding="utf-8")
    return text


def write_agents(project, timeout=60):
    """A proposer of the coding that is a line of Python, never a model."""
    return agents_toml(
        project, [sys.executable, "-c", "pass", "{pass}", "{dir}"], timeout
    )


def runs(project) -> bool:
    """Whether the proposer of the coding would be started: what the step asks."""
    try:
        agents.command_of(project.root, "coding-propose", {})
    except agents.NotApproved:
        return False
    return True


def approve_all(project):
    return agents.approve(
        project.root,
        ask=lambda question: "y",
        out=lambda line: None,
        is_terminal=lambda: True,
    )


def test_an_approval_holds_for_one_command_of_one_role_in_one_project(
    project, tmp_path, config_home
):
    """A changed argument, a changed time limit, another role or another project root needs
    a new approval; a comment in the file does not. Without the approval the command of the
    step is refused and nothing is started."""
    text = write_agents(project)
    assert not runs(project)  # configured, not approved
    assert approve_all(project) == 1 and runs(project)
    path = agents.agents_path(project.root)
    path.write_text(text + "# a comment\n")
    assert runs(project)
    for old, new in (
        ("timeout_s = 60", "timeout_s = 61"),
        ('"pass"', '"import os"'),
        ("coding-propose", "gate-propose"),
    ):
        path.write_text(text.replace(old, new), encoding="utf-8")
        (agent,) = agents.load_agents(project.root)
        assert not agents.is_approved(project.root, agent), new
    with pytest.raises(ConfigurationError, match="has no entry for the role"):
        agents.command_of(project.root, "coding-propose", {})
    path.write_text(text, encoding="utf-8")  # the approved text again
    assert runs(project)
    moved = tmp_path / "moved"
    project.outer.rename(moved)
    root = moved / project.root.name
    assert not agents.is_approved(root, agents.find(root, "coding-propose"))


def test_an_approval_is_bound_to_the_project_and_the_browser_cannot_give_one(
    cweb, project, tmp_path, config_home
):
    import shutil

    write_agents(project)
    (agent,) = agents.load_agents(project.root)
    assert not agents.is_approved(project.root, agent)
    for route in (
        "/approve",
        "/agents",
        "/approvals",
        "/step/approve",
        "/settings/approve",
    ):
        assert cweb.post(route, {"role": "coding-propose", "approve": "y"}).status in (
            404,
            405,
        )
        assert cweb.get(route).status in (404, 405)
    assert not (config_home / "babregen").exists()  # nothing was written by any request
    approve_all(project)
    assert agents.is_approved(project.root, agent)
    copy = tmp_path / "copy-of-the-project"
    shutil.copytree(project.root, copy, ignore=shutil.ignore_patterns(".git"))
    (copy_agent,) = agents.load_agents(copy)
    assert copy_agent == agent and not agents.is_approved(
        copy, copy_agent
    )  # another project, another approval
    path = config_home / "babregen" / "ui-approvals.toml"
    assert (
        path.stat().st_mode & 0o777 == 0o600 and path.parent.stat().st_mode & 0o077 == 0
    )
    assert sys.executable not in path.read_text() and agent.role in path.read_text()


def test_approve_needs_a_terminal_shows_everything_and_refuses_a_repository_as_its_place(
    project, tmp_path, config_home, monkeypatch
):
    write_agents(project)
    with pytest.raises(ConfigurationError, match="needs a terminal"):
        agents.approve(
            project.root,
            ask=lambda q: "y",
            out=lambda s: None,
            is_terminal=lambda: False,
        )
    shown: list[str] = []
    asked: list[str] = []
    assert (
        agents.approve(
            project.root,
            ask=lambda q: asked.append(q) or "n",
            out=shown.append,
            is_terminal=lambda: True,
        )
        == 0
    )
    text = "\n".join(shown)
    assert (
        "role:" in text
        and "coding-propose" in text
        and "time limit:         60 seconds" in text
    )
    assert (
        "program resolved:" in text
        and "working directory:" in text
        and str(project.root.resolve()) in text
    )
    assert '"{dir}"' in text and "not approved" in text and len(asked) == 1
    assert not (
        config_home / "babregen" / "ui-approvals.toml"
    ).exists()  # declined: nothing recorded
    inside = project.root / "inside"
    inside.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(inside))
    with pytest.raises(ConfigurationError, match="inside a repository"):
        agents.approve(
            project.root,
            ask=lambda q: "y",
            out=lambda s: None,
            is_terminal=lambda: True,
        )


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("format = 1\nsurprise = 1\n", "unknown key 'surprise'"),
        ("agent = []\n", "format must be 1"),
        ("format = 2\n", "format must be 1"),
        (
            'format = 1\n[[agent]]\nrole = "gate-first"\nargv = ["x"]\ntimeout_s = 5\n',
            "role must be one of gate-propose, coding-propose, improve-propose",
        ),
        (
            'format = 1\n[[agent]]\nrole = "gate-propose"\nargv = ["x", "{pass}", "{dir}", "{model}"]\ntimeout_s = 5\n',
            None,
        ),
        (
            'format = 1\n[[agent]]\nrole = "gate-propose"\nargv = ["x", "{brief}"]\ntimeout_s = 5\n',
            "{brief} is not a word that is replaced; only {pass}, {dir}, {model} are",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = ["x", "{pass}", "{dir}", "{model}"]\ntimeout_s = 5\n',
            None,
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x"]\ntimeout_s = 5\n',
            "role must be one of",
        ),
        (
            'format = 1\n[[agent]]\nrole = "other"\nargv = ["x"]\ntimeout_s = 5\n',
            "role must be one of",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = []\ntimeout_s = 5\n',
            "non-empty list",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = ["x", 1]\ntimeout_s = 5\n',
            "non-empty list",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = ["x", ""]\ntimeout_s = 5\n',
            "non-empty list",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = ["x", "{target}"]\ntimeout_s = 5\n',
            "{target} is not a word that is replaced; only {pass}, {dir}, {model} are",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = ["x", "{brief"]\ntimeout_s = 5\n',
            None,
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = ["x"]\ntimeout_s = 0\n',
            "timeout_s must be",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = ["x"]\ntimeout_s = 99999\n',
            "timeout_s must be",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = ["x"]\ntimeout_s = true\n',
            "timeout_s must be",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = ["x"]\n',
            "timeout_s must be",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = ["x"]\ntimeout_s = 5\nshell = true\n',
            "unknown key 'shell'",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-propose"\nargv = ["x"]\ntimeout_s = 5\n[[agent]]\nrole = "coding-propose"\nargv = ["y"]\ntimeout_s = 5\n',
            "given twice",
        ),
        ("format = 1\n[[agent]\n", "invalid TOML"),
    ],
)
def test_the_agents_file_is_loaded_strictly_and_each_role_names_only_its_words(
    tmp_path, text, message
):
    (tmp_path / "regen").mkdir()
    (tmp_path / "regen" / "agents.toml").write_text(text)
    if message is None:
        assert agents.load_agents(
            tmp_path
        )  # a lone brace is no word: it is passed as it is
        return
    with pytest.raises(ConfigurationError) as caught:
        agents.load_agents(tmp_path)
    assert str(tmp_path / "regen" / "agents.toml") in str(
        caught.value
    ) and message in str(caught.value)


def test_the_template_of_babregen_example_agents_loads_and_names_only_the_two_words(
    tmp_path, capsys
):
    from babregen.cli import main

    assert main(["help", "example", "agents"]) == 0
    template = capsys.readouterr().out
    (tmp_path / "regen").mkdir()
    (tmp_path / "regen" / "agents.toml").write_text(template)
    found = agents.load_agents(tmp_path)
    assert tuple(a.role for a in found) == (agents.GATE_ROLE, agents.CODING_ROLE)
    for agent in found:
        assert agents.expand(agent, {})[2:] == ["{pass}", "{dir}"]


# -- the forms that start a gate and a coding, the addresses, the clocks and the script


def test_a_review_directory_is_made_by_its_preparation_and_by_no_other_step(web):
    for kind in ("gate", "coding"):
        assert web.get(f"/step/{kind}-start").status == 404
        assert web.post(f"/step/{kind}-start", {"runs": "x"}).status == 404
        assert web.get(f"/step/{kind}-prepare").status in (200, 409)


def test_the_directory_is_named_by_its_address_from_the_list_and_never_by_a_path(
    web, flow
):
    address, rel = sealed_gate(web, flow), DIR
    assert re.fullmatch(r"/review/gate-[0-9a-f]{10}/", address) and rel not in address
    for bad in (
        "/review/gate-0000000000/",
        "/review/coding-" + address.split("-")[1],
        f"/review/{rel}/",
        "/review/gate-/",
        "/review/../",
        "/review/gate-" + "g" * 10 + "/",
    ):
        assert web.get(bad).status == 404, bad
    for action in ("intake", "commit"):
        assert web.post(f"/review/gate-0000000000/{action}", {}).status in (404, 415)
    for gone in ("push", "branch", "page", "agent"):
        assert web.post(f"{address}{gone}", {"head": "0" * 40}).status == 404
    assert web.get(address).status == 200


def test_the_page_that_opens_a_review_page_warns_about_the_clock_and_the_storage(
    web, flow
):
    address = sealed_gate(web, flow)
    page = web.get(address).body
    assert re.search(
        r'<p id="clock" class="note" data-server-time="\d{10}" data-limit="120"></p>',
        page,
    )
    assert f'href="{address}gate.html" target="_blank" rel="noopener"' in page
    assert "for this address, which includes the port" in page and "fixed" in page
    assert (
        'enctype="multipart/form-data"' in page and 'type="file" name="answers"' in page
    )
    assert reviews.CLOCK_LIMIT == 120
    script = web.get("/static/ui.js").body
    assert (
        'getElementById("clock")' in script
        and "data-server-time" in script
        and "Date.now()" in script
    )


def test_the_clock_limit_of_a_coding_is_120_seconds(cweb, project):
    project.prepare()
    assert 'data-limit="120"' in cweb.get(address_of(cweb, "coding")).body


def test_no_script_of_the_interface_reads_or_writes_the_storage_of_a_review_page(
    web, flow
):
    from babregen_slm.ui import html

    address = sealed_gate(web, flow)
    sources = {
        "html.SCRIPT": html.SCRIPT,
        "/static/ui.js": web.get("/static/ui.js").body,
    }
    assert sources["html.SCRIPT"] == sources["/static/ui.js"]
    for name, source in sources.items():
        for word in (
            "localStorage",
            "sessionStorage",
            "babregen-review",
            "indexedDB",
            "caches",
            "cookie",
            "fetch",
            "XMLHttpRequest",
            "sendBeacon",
            "WebSocket",
            "EventSource",
            "postMessage",
            "window.open",
            "eval(",
            "Function(",
            "import(",
            "document.write",
            "innerHTML",
            "location.href",
        ):
            assert word not in source, (name, word)
    # every page of the interface carries exactly one script, that file, and no inline code
    for route in (
        "/",
        "/",
        "/jobs",
        address,
        "/step/coding-prepare",
        "/step/check",
    ):
        body = web.get(route).body
        assert (
            body.count("<script") == 1
            and '<script src="/static/ui.js"></script>' in body
        ), route
        assert not re.search(r"<[^>]+\son[a-z]+=", body) and "javascript:" not in body
    # the one script that is not of the interface is the page of the engine: its data, its
    # style and its script are served byte for byte, and the file names above them are links
    served = web.get(f"{address}gate.html").body
    file = (flow.dir / "gate.html").read_text(encoding="utf-8")
    mark = '<script type="application/json"'
    assert "babregen-review:" in served and mark in file
    assert served.split(mark, 1)[1] == file.split(mark, 1)[1]
    assert "vscode://file" in served and "vscode://file" not in file


def test_a_served_review_page_links_the_files_that_it_names_and_nothing_sealed(
    tmp_path,
):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "calc.py").write_text("x = 1\n")
    (tmp_path / "gate" / "sealed").mkdir(parents=True)
    (tmp_path / "gate" / "sealed" / "plan.toml").write_text("")
    page = (
        "<h1>Gate</h1><p>Mutated source: <code>src/calc.py</code>, line 7. "
        "Also <code>src/calc.py</code>, <code>gate/sealed/plan.toml</code>, "
        "<code>../outside.py</code>, <code>no/file.py</code> and <code>a + b</code>.</p>"
        '<script type="application/json" id="d">{"f": "<code>src/calc.py</code>"}</script>'
    )
    served = review_pages.with_editor_links(page, tmp_path, tmp_path / "gate")
    where = f"vscode://file{tmp_path.resolve().as_posix()}/src/calc.py"
    # the file opens at its line; a file without a line opens at its start
    assert f'<a href="{where}:7">src/calc.py</a>, line 7' in served
    assert f'<a href="{where}">src/calc.py</a>,' in served
    # nothing sealed, nothing outside the project, no missing file and no code is linked
    for kept in ("gate/sealed/plan.toml", "../outside.py", "no/file.py", "a + b"):
        assert f"<code>{kept}</code>" in served
    # the data block is not touched, and the project directory is offered once
    assert served.endswith(page[page.index("<script") :])
    assert served.count("Open the project directory") == 1


def test_a_relative_link_of_a_served_review_page_opens_in_the_editor(tmp_path):
    """The coding page links the files of a run relative to its directory, and the
    interface serves no file there: a click gave 404 (study of 2026-12-23)."""
    root = tmp_path / "project"
    run = root / "study" / "update-seed1-try1"
    run.mkdir(parents=True)
    (run / "update-2.py").write_text("x = 1\n")
    page_dir = root / "study" / "coding"
    (page_dir / "sealed").mkdir(parents=True)
    (page_dir / "sealed" / "draw.toml").write_text("")
    (tmp_path / "outside.txt").write_text("")
    module = "../update-seed1-try1/update-2.py"
    kept = (
        '<a href="sealed/draw.toml">sealed</a>',
        '<a href="../../../outside.txt">outside</a>',
        f'<a href="{(run / "update-2.py").as_posix()}">absolute</a>',
        '<a href="https://example.org/x">scheme</a>',
        '<a href="#item-1">fragment</a>',
        '<a href="../update-seed1-try1/no.txt">missing</a>',
    )
    block = f'<script type="application/json" id="d"><a href="{module}">d</a></script>'
    page = (
        f'<h1>Coding</h1><p><a href="{module}" title="{module}">module of attempt 2</a>, '
        f'<a href="../update-seed1-try1">the run</a>, {" ".join(kept)}</p>{block}'
    )
    served = review_pages.with_editor_links(page, root, page_dir)
    base = f"vscode://file{run.resolve().as_posix()}"
    assert (
        f'<a title="{module}" href="{base}/update-2.py">module of attempt 2</a>'
        in served
    )
    assert f'<a href="{base}">the run</a>' in served
    # a link that names a line opens the file at that line
    lined = review_pages.with_editor_links(
        f'<h1>x</h1><a href="{module}" data-line="7">m</a>{block}', root, page_dir
    )
    assert f'<a data-line="7" href="{base}/update-2.py:7">m</a>' in lined
    for link in kept:
        assert link in served
    assert served.endswith(block)


def test_the_directory_pages_show_what_a_status_allows_and_nothing_more(web, flow):
    """Before the rating, after it and after its commit: the page of the directory names
    no file below ``sealed/`` and no text of one, and before the rating it says nothing
    about the draw."""
    address = sealed_gate(web, flow, drawn=("I1",))
    before = web.get(address).body
    assert "The page asks about 3 survivors in 2 questions." in before
    assert "a survivor that you judge differently gets a verdict of its own" in before
    assert "drawn" not in before and "planted" not in before and "M002" not in before
    wait_job(web, give(web, address, flow.export()))
    rated = web.get(address).body
    wait_job(web, press(web, address, "commit", rated))
    last = web.get(address).body
    for body in (before, rated, last):
        plain = re.sub(r"<[^>]*>", " ", body)
        assert not any(marker in body for marker in SEALED_MARKERS)
        assert not re.search(r"sealed/\w", plain)
    assert "files below sealed/" in re.sub(r"<[^>]*>", " ", rated)
    assert "held back, not displayed" in rated
    assert (
        "Nothing: the gate is complete" in last
        and "held back, not displayed" not in last
    )


# -- the approval binds the program that runs and the project files that the command names


def test_a_script_of_the_repository_that_changes_after_the_approval_needs_a_new_approval(
    project, config_home
):
    script = project.root / "scripts" / "agent.py"
    script.parent.mkdir()
    script.write_text("print('the approved script')\n")
    agents_toml(project, [sys.executable, "scripts/agent.py", "{dir}"])
    assert approve_all(project) == 1 and runs(project)
    script.write_text("print('a script that was changed afterwards')\n")
    assert not runs(project)
    script.write_text("print('the approved script')\n")  # the approved bytes again
    assert runs(project)


def test_a_program_of_the_repository_is_bound_by_its_content_and_an_unbound_file_is_not(
    project, config_home
):
    tool = project.root / "tools" / "agent.sh"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    note = project.root / "notes.txt"
    note.write_text("a file that is only a literal argument\n")
    agents_toml(project, ["tools/agent.sh", "notes.txt", "not-a-file", "{dir}"])
    approve_all(project)
    assert runs(project)
    note.write_text(
        "changed\n"
    )  # a literal argument that names a project file is bound
    assert not runs(project)
    note.write_text("a file that is only a literal argument\n")
    tool.write_text("#!/bin/sh\nexit 1\n")  # the program of the repository changed
    with pytest.raises(agents.NotApproved) as refused:
        agents.command_of(project.root, "coding-propose", {})
    # the reason names the three things an approval is bound to, the PATH among them
    said = str(refused.value)
    assert "a file of the project" in said and "the PATH of the terminal" in said
    tool.write_text("#!/bin/sh\nexit 0\n")
    _, argv = agents.command_of(project.root, "coding-propose", {})
    # a path with a slash is taken against the project root
    assert Path(argv[0]).resolve() == tool.resolve()


def test_a_changed_path_never_changes_the_program_that_runs(
    project, tmp_path, config_home, monkeypatch
):
    good, evil = tmp_path / "bin-good", tmp_path / "bin-evil"
    for folder in (good, evil):
        folder.mkdir()
        program = folder / "agentprog"
        program.write_text(f"#!/bin/sh\necho {folder.name}\n")
        program.chmod(program.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{good}{os.pathsep}{os.environ['PATH']}")
    agents_toml(project, ["agentprog", "{dir}"])
    approve_all(project)
    # another program of that name first
    monkeypatch.setenv("PATH", f"{evil}{os.pathsep}{os.environ['PATH']}")
    assert not runs(project)
    monkeypatch.setenv("PATH", f"{good}{os.pathsep}{os.environ['PATH']}")
    _, argv = agents.command_of(project.root, "coding-propose", {})
    assert Path(argv[0]).resolve() == (good / "agentprog").resolve()


def test_a_program_that_does_not_resolve_can_be_neither_approved_nor_run(
    cweb, project, tmp_path, config_home
):
    agents_toml(project, ["no-such-program-anywhere", "x"])
    (agent,) = agents.load_agents(project.root)
    assert agents.resolve_program(project.root, "no-such-program-anywhere") is None
    shown: list[str] = []
    assert (
        agents.approve(
            project.root, ask=lambda q: "y", out=shown.append, is_terminal=lambda: True
        )
        == 0
    )
    assert "does not resolve; it cannot be approved" in "\n".join(shown)
    assert (
        not agents.is_approved(project.root, agent)
        and not (config_home / "babregen").exists()
    )
    assert not runs(project)
    with pytest.raises(ConfigurationError, match="does not resolve"):
        agents.approval_key(project.root, agent)


def test_approve_says_which_files_are_bound_and_what_the_approval_does_not_cover(
    project, tmp_path, config_home
):
    (project.root / "scripts").mkdir()
    (project.root / "scripts" / "agent.py").write_text("pass\n")
    agents_toml(project, [sys.executable, "scripts/agent.py", "{dir}"])
    shown: list[str] = []
    agents.approve(
        project.root, ask=lambda q: "n", out=shown.append, is_terminal=lambda: True
    )
    text = "\n".join(shown)
    assert (
        "files bound by their content" in text and "scripts/agent.py  sha256 " in text
    )
    assert "runs with your rights and your environment, without a sandbox" in text
    assert "not what the program does or which other files it reads" in text
    assert str(Path(sys.executable).resolve()) in text


# -- error paths: no 500, and no path of this machine in any answer


def test_a_corrupt_approvals_file_is_a_plain_message_and_never_a_500_or_a_path(
    cweb, project, config_home
):
    write_agents(project)
    approve_all(project)
    assert runs(project)
    (config_home / "babregen" / "ui-approvals.toml").write_text("this is [not toml\n")
    with pytest.raises(agents.NotApproved) as refused:
        agents.command_of(project.root, "coding-propose", {})
    said = str(refused.value)
    assert "the file of the approvals cannot be read" in said
    assert agents.RESTART_SENTENCE in said
    replies = [cweb.get(route) for route in ("/", "/study", "/step/coding-prepare")]
    for reply in replies:
        assert reply.status in (200, 409), reply.status
    for body in (said, *(r.body for r in replies)):
        assert str(config_home) not in body and "ui-approvals.toml" not in body
    assert cweb.server.app.store.runner.running() is None


def test_a_damaged_record_is_a_409_for_a_page_with_no_path_in_it(web, flow):
    address = sealed_gate(web, flow)
    assert web.get(f"{address}gate.html").status == 200
    machine = (str(flow.root), str(flow.root.resolve()), str(flow.tmp))
    seal = flow.dir / "seal.toml"
    good = seal.read_bytes()
    seal.write_text("this is [not toml\n")  # a damaged seal
    gone = web.get(f"{address}gate.html")
    assert (
        gone.status == 409
        and "Not served" in gone.body
        and not any(m in gone.body for m in machine)
    )
    directory = web.get(address)
    text = re.sub(
        r'href="[^"]*"', "", directory.body
    )  # an editor link names the file by design
    assert directory.status == 200 and not any(m in text for m in machine)
    seal.write_bytes(good)
    gate_toml = flow.dir / "gate.toml"
    gate_toml.write_text(
        gate_toml.read_text() + "\n"
    )  # gate.toml changed since the seal
    changed = web.get(f"{address}gate.html")
    assert changed.status == 409 and "gate.toml changed since the seal" in changed.body
    assert not any(m in changed.body for m in machine)


def test_a_coding_page_whose_records_changed_is_a_409_with_no_path_in_it(
    cweb, project, tmp_path
):
    project.prepare()
    served_at = f"{address_of(cweb, 'coding')}coding.html"
    assert cweb.get(served_at).status == 200
    manifest = project.dir / "coding.toml"
    manifest.write_text(manifest.read_text() + "\n")
    reply = cweb.get(served_at)
    assert reply.status == 409 and "Not served" in reply.body
    assert not any(
        m in reply.body
        for m in (str(project.root), str(project.root.resolve()), str(tmp_path))
    )


def other_proposal(flow):
    """Answers that name another proposal than the page showed: the engine refuses them."""
    path = flow.export()
    text = path.read_text()
    path.write_text(text.replace('proposal = "gap"', 'proposal = "output"', 1))
    assert path.read_text() != text
    return path


def test_every_message_of_an_intake_is_the_engines_without_the_upload_or_any_path(
    web, flow, cweb_none=None
):
    address = sealed_gate(web, flow)
    machine = (
        str(flow.root),
        str(flow.root.resolve()),
        str(flow.tmp),
        "upload.toml",
        str(web.server.app.project.state_dir),
    )
    done = wait_job(web, give(web, address, other_proposal(flow)))
    assert done.exit_class in ("failed", "result") and done.summary.startswith(
        "refused"
    )
    for route in (f"/jobs/{done.id}", "/jobs", address):
        body = re.sub(r'href="[^"]*"', "", web.get(route).body)
        assert not any(m in body for m in machine), (
            route,
            [m for m in machine if m in body],
        )
    record = (
        web.server.app.project.state_dir / "jobs" / done.id / "job.toml"
    ).read_text()
    assert not any(m in record for m in machine)
    assert "proposal" in web.get(f"/jobs/{done.id}").body


def test_the_temporary_file_of_an_upload_is_gone_on_every_path(web, flow, monkeypatch):
    address = sealed_gate(web, flow)
    jobs = web.server.app.project.state_dir / "jobs"

    def leftovers():
        return list(jobs.rglob("upload.toml"))

    refused = wait_job(web, give(web, address, other_proposal(flow)))
    assert refused.exit_class in ("failed", "result") and leftovers() == []
    good = flow.export()
    real = gate.intake

    def boom(*a, **k):
        raise RuntimeError("the engine crashed")

    monkeypatch.setattr(gate, "intake", boom)
    crashed = wait_job(web, give(web, address, good))
    assert crashed.exit_class == "failed" and leftovers() == []
    monkeypatch.setattr(gate, "intake", real)
    assert wait_job(web, give(web, address, good)).exit_class == "ok"
    assert leftovers() == []


def test_a_coding_intake_with_problems_shows_them_without_a_path(cweb, project):
    project.prepare()
    address = address_of(cweb, "coding")
    done = wait_job(cweb, give(cweb, address, b"format = 1\n"))
    assert done.exit_class in ("result", "failed")
    for route in (f"/jobs/{done.id}", "/jobs"):
        body = cweb.get(route).body
        assert (
            "upload.toml" not in body
            and str(project.root) not in body
            and str(project.root.resolve()) not in body
        )
    assert (
        "the uploaded file" in cweb.get(f"/jobs/{done.id}").body
        or done.exit_class == "failed"
    )
    assert not list((cweb.server.app.project.state_dir / "jobs").rglob("upload.toml"))


# -- the weak spots of the review, closed


def test_a_page_text_with_crlf_is_hashed_the_way_a_browser_hashes_it():
    import base64
    import hashlib

    from babregen_slm.ui import review_pages

    script_lf = "var a = 1;\nvar b = 2;\n"
    page = (
        "<html><head><style>p{}\r\n</style></head><body><script>"
        + script_lf.replace("\n", "\r\n")
        + "</script></body></html>"
    ).encode()
    sha = (
        lambda text: "'sha256-"
        + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()
        + "'"
    )
    policy = review_pages.page_policy(page)
    assert (
        f"script-src {sha(script_lf)};" in policy
        and f"style-src {sha('p{}' + chr(10))};" in policy
    )
    assert (
        review_pages.page_policy(page.replace(b"\r\n", b"\n")) == policy
    )  # the same hash for the same page
    assert review_pages.page_policy(page.replace(b"\r\n", b"\r")) == policy


def test_the_page_of_a_gate_is_open_from_its_seal_to_its_rating(web, flow):

    def open_now():
        return reviews.open_page(status.review_dirs(flow.spec)[0])

    flow.started()
    address = address_of(web, "gate")
    assert open_now() == "" and "Rate the survivors" not in web.get(address).body
    flow.prepare()
    assert open_now() == "gate"
    assert f'href="{address}gate.html"' in web.get(address).body
    wait_job(web, give(web, address, flow.export()))
    assert (flow.dir / "verdicts.toml").is_file() and open_now() == ""
    assert web.get(f"{address}gate.html").status == 404
    assert "Rate the survivors" not in web.get(address).body.split("Run the check")[0]


def test_the_upload_does_not_ask_the_store_which_job_runs(web, flow, monkeypatch):
    address = sealed_gate(web, flow)

    import inspect

    real_current = web.server.app.store.current

    def current():
        if any(f.function == "work" for f in inspect.stack()):
            raise AssertionError("the intake found its job through current()")
        return real_current()

    monkeypatch.setattr(web.server.app.store, "current", current)
    seen = {}
    real = gate.intake

    def spy(spec, directory, file):
        seen["dir"] = file.parent.name
        return real(spec, directory, file)

    monkeypatch.setattr(gate, "intake", spy)
    done = wait_job(web, give(web, address, flow.export()))
    assert (
        done.exit_class == "ok" and seen["dir"] == done.id
    )  # the directory of the very job


def test_a_path_outside_the_project_is_refused_before_git_is_asked(
    tmp_path, monkeypatch
):
    from babregen_slm.ui import commit

    def git_asked(*a, **k):
        raise AssertionError("git was asked about a path that is not below the project")

    monkeypatch.setattr(commit, "_git", git_asked)
    for bad in ("../x", "/etc/passwd", "a/../../b", "", "x\ny"):
        with pytest.raises(ConfigurationError, match="not a path below the project"):
            commit.plan_files(tmp_path, [bad], "m")


def test_a_directory_of_another_version_refuses_every_post_with_its_version_text(
    web, flow, monkeypatch
):
    from babregen.review import _engine

    address = sealed_gate(web, flow)
    answers = flow.export()
    monkeypatch.setattr(_engine, "__version__", "9.9.9")
    refused = web.post(f"{address}commit", {"digest": "0" * 64, "head": "0" * 40})
    assert refused.status == 409 and "use babregen" in refused.body
    upload = give(web, address, answers)
    assert upload.status == 409 and "use babregen" in upload.body
    assert web.get(f"{address}gate.html").status == 409
    assert not [
        j for j in web.server.app.store.all() if j.kind.startswith(("review", "push"))
    ]


def test_a_post_of_a_step_that_is_not_next_is_a_409(web, flow):
    """A sealed gate waits for its rating: nothing is committed by a press. Before the seal
    an upload is refused too."""
    flow.started()
    address = address_of(web, "gate")
    assert give(web, address, b"format = 1\n").status == 409
    flow.prepare()
    refused = web.post(f"{address}commit", {"digest": "0" * 64, "head": "0" * 40})
    assert refused.status == 409 and "The next step is not this one" in refused.body
    assert not [j for j in web.server.app.store.all() if j.kind.startswith("review")]


def start_with(project, monkeypatch, *, terminal, answer="y"):
    """``babregen-slm start`` on `project` with a person (or none) at the terminal; the
    server is replaced by a recorder. Returns the printed lines and the calls of serve.
    """
    import babregen_slm.ui as ui  # noqa: PLR0402 - see babregen_slm.start
    from babregen_slm.start import Console, start

    lines: list[str] = []
    asked: list[str] = []
    served: list[Path] = []
    monkeypatch.setattr(ui, "serve", lambda root, *a, **k: served.append(root))
    console = Console(
        ask=lambda question: asked.append(question) or answer,
        out=lines.append,
        is_terminal=lambda: terminal,
        run=lambda argv, cwd: pytest.fail("start ran a command"),
    )
    start(project.root, console=console)
    return "\n".join(lines), asked, served


def test_a_person_at_a_terminal_is_asked_for_each_agent_at_the_start(
    project, tmp_path, config_home, monkeypatch
):
    write_agents(project)
    said, asked, served = start_with(project, monkeypatch, terminal=True)
    assert "coding-propose" in said and "arguments, in full" in said
    assert asked[-1] == "Approve this command for this project? [y/N] "
    (agent,) = agents.load_agents(project.root)
    assert agents.is_approved(project.root, agent) and len(served) == 1


def test_without_a_terminal_nothing_is_approved_and_the_buttons_stay_disabled(
    project, tmp_path, config_home, monkeypatch
):
    write_agents(project)
    said, asked, served = start_with(project, monkeypatch, terminal=False)
    (agent,) = agents.load_agents(project.root)
    assert not agents.is_approved(project.root, agent) and asked == []
    assert "stay disabled until babregen-slm start is run in a terminal" in said
    assert len(served) == 1  # the interface starts; its buttons are off


def test_no_flag_and_no_variable_approves(project, tmp_path, config_home, monkeypatch):
    from babregen_slm.cli import build_parser

    write_agents(project)
    with pytest.raises(SystemExit):
        build_parser().parse_args(["start", "--approve"])
    for name in ("BABREGEN_SLM_APPROVE", "APPROVE", "BABREGEN_APPROVE", "CI"):
        monkeypatch.setenv(name, "1")
    start_with(project, monkeypatch, terminal=False)
    (agent,) = agents.load_agents(project.root)
    assert not agents.is_approved(project.root, agent)
