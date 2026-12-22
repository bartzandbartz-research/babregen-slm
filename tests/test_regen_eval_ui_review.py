# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Durable evaluations of the unit babregen_slm.ui.review_pages (regen/units/ui.review_pages.toml).

The two human steps through the interface, over a real socket, in projects that lie in a
subdirectory of their repository. The answers are dummy answers that a helper writes from the
data of the page, in a temporary project; nothing here is a human rating. The steps
of a gate before its seal (the two proposals, assign, seal) are done by the test between the requests, as
the button "Prepare the gate" of the page Study does them.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from babregen.review import gate
from conftest import git
from ui_client import running
from ui_review_helpers import (
    Browser,
    SubFlow,
    address_of,
    give,
    press,
    wait_job,
)

from babregen_slm.ui import agents, review_pages, reviews

pytestmark = pytest.mark.regen

SEALED_MARKERS = ("FIRSTMARK", "SECONDMARK")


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


def start_gate(web, flow):
    """The person starts the gate from a mutation report; returns the address of its page."""
    report = flow.mutation_report()
    done = wait_job(web, web.post("/step/gate-start", {"reports": report}))
    assert done.exit_class == "ok", done.summary
    address = address_of(web, "gate")
    flow.dir = flow.root / done.files[0].rsplit("/", 1)[0]
    return address, done


def operator_section(web, address):
    return web.get(address).body.split("<h2>Next")[1].split("Run the check")[0]


def test_the_page_of_an_unsealed_gate_points_to_the_button_of_the_page_study(web, flow):
    """A gate that is started and not sealed has no form on its page, whatever step is next:
    the page says that the page Study prepares it, and it names no brief, no prompt and no
    command line for a terminal. The step is a to do, no error."""
    address, started = start_gate(web, flow)
    job = web.get(f"/jobs/{started.id}").body
    assert "Prepare the gate" in job and "operator" not in job

    def told():
        part = operator_section(web, address)
        assert reviews.PREPARE_TEXT in part.replace("&#x27;", "'")
        assert "BRIEF-" not in part and "uv run babregen" not in part
        assert "operator" not in part and "<form" not in part
        assert 'class="error"' not in part

    told()  # the first proposal is missing
    flow.write_first()
    told()  # the assignment is not drawn
    gate.assign(flow.spec, flow.dir)
    told()  # the second proposal is missing
    flow.write_second()
    told()  # the seal is not made


def test_a_gate_from_its_start_to_verdicts_toml(web, flow):
    flow.upstream()
    address, started = start_gate(web, flow)
    assert re.fullmatch(
        r"regen/runs/gate/\d{4}-\d\d-\d\d-core\.calc/gate\.toml", started.files[0]
    )
    page = web.get(address).body
    # no button for the proposals, assign or seal: the page Study prepares the gate
    assert "the first proposal is missing: prepare the gate" in page
    assert "Whoever drew and sealed the proposals does not rate." in page
    assert "<form" not in page.split("<h2>Next")[1].split("Run the check")[0]
    assert web.post(f"{address}agent", {"role": "gate-propose"}).status in (
        400,
        404,
        405,
        409,
    )
    flow.write_first()
    assert "the assignment is not drawn: prepare the gate" in web.get(address).body
    gate.assign(flow.spec, flow.dir)
    flow.write_second()
    assert "the seal is not made: prepare the gate" in web.get(address).body
    gate.seal(flow.spec, flow.dir)
    # the seal is committed from the page, with the files of the start that are not committed
    page = web.get(address).body
    assert "Commit seal.toml" in page and "gate(core.calc): seal" in page
    assert "BRIEF-first.md" in page and "gate.toml" in page and ".gitignore" in page
    done = wait_job(web, press(web, address, "commit", page))
    assert done.exit_class == "ok", done.summary
    assert (
        git(flow.root, "show", "--name-only", "--format=%s", "HEAD").split("\n\n")[0]
        == "gate(core.calc): seal"
    )
    shown = git(flow.root, "show", "--name-only", "--format=", "HEAD").splitlines()
    assert sorted(shown) == sorted(
        f"demo/{flow.dir.relative_to(flow.root).as_posix()}/{n}"
        for n in (
            "seal.toml",
            "gate.toml",
            "BRIEF-first.md",
            "BRIEF-second.md",
            ".gitignore",
        )
    )
    # the blind page records whether the seal is on the upstream: the push button first
    page = web.get(address).body
    assert (
        "Push the commit of seal.toml" in page
        and "<h2>Next: push the commit of seal.toml" in page
    )
    assert (
        web.post(f"{address}page", {}).status == 409
    )  # a page is not built before the push
    done = wait_job(web, press(web, address, "push", page))
    assert done.exit_class == "ok", done.summary
    for number, stage in enumerate(("blind", "second", "third"), start=1):
        page = web.get(address).body
        assert f"Rate the survivors (stage {number}" in page
        done = wait_job(web, press(web, address, "page", page))
        assert done.exit_class == "ok", done.summary
        name = f"gate-{stage}.html"
        served = web.get(f"{address}{name}")
        assert served.status == 200
        assert served.body == review_pages.with_editor_links(
            (flow.dir / name).read_text(encoding="utf-8"), flow.root.resolve()
        )
        answers = flow.export(stage)
        taken = wait_job(web, give(web, address, answers))
        assert taken.exit_class == "ok", taken.summary
        assert f"rating-{stage}.toml" in " ".join(taken.files)
        assert (flow.dir / f"rating-{stage}.toml").read_bytes() == answers.read_bytes()
        page = web.get(address).body
        assert "Commit" in page
        committed = wait_job(web, press(web, address, "commit", page))
        assert committed.exit_class == "ok", committed.summary
        if stage != "third":
            git(flow.root, "push", "-q")
    assert (flow.dir / "verdicts.toml").is_file() and not (
        flow.dir / ".gitignore"
    ).exists()
    assert git(flow.root, "status", "--porcelain") == ""
    final = git(flow.root, "show", "--name-only", "--format=%s", "HEAD").split("\n\n")
    assert final[0] == "gate(core.calc): complete"
    assert (
        "verdicts.toml" in final[1]
        and "rating-third.toml" in final[1]
        and "sealed/key.toml" in final[1]
    )
    assert ".gitignore" in final[1]
    # the check of the gate, as a step page with a table
    checked = wait_job(
        web,
        web.post(
            "/step/gate-check", {"dir": flow.dir.relative_to(flow.root).as_posix()}
        ),
    )
    assert checked.exit_class == "ok" and "complete" in checked.summary
    assert not gate.check(flow.spec, flow.dir).problems
    # nothing below sealed/ is in any response of the interface; the review pages hold what
    # their own stage may show (the second page the first proposal, the third the second)
    for marker in SEALED_MARKERS:
        assert [w for w in web.everywhere(marker) if not w.endswith(".html")] == []
    assert "GET " + f"{address}gate-blind.html" not in web.everywhere(
        "FIRSTMARK"
    ) + web.everywhere("SECONDMARK")
    engine = next(v for k, v in vars(gate).items() if k.endswith("SEALED_FILES"))
    assert reviews.SEALED_FILES == engine  # pinned to the engine's own names


def sealed_and_pushed(web, flow):
    """Start, the operator steps, the commit and the push of the seal, done in a terminal."""
    flow.upstream()
    address, _ = start_gate(web, flow)
    rel = flow.dir.relative_to(flow.root).as_posix()
    flow.write_first()
    gate.assign(flow.spec, flow.dir)
    flow.write_second()
    gate.seal(flow.spec, flow.dir)
    for name in (
        "seal.toml",
        "gate.toml",
        "BRIEF-first.md",
        "BRIEF-second.md",
        ".gitignore",
    ):
        git(flow.root, "add", "-f", f"{rel}/{name}")
    git(flow.root, "commit", "-q", "-m", "seal")
    git(flow.root, "push", "-q")
    return address, rel


# -- a review page is served only if it equals the rebuild


def test_a_page_that_is_not_built_or_of_a_later_stage_is_not_reachable_by_its_address(
    web, flow
):
    address, _rel = sealed_and_pushed(web, flow)
    for stage in ("blind", "second", "third"):
        assert (
            web.get(f"{address}gate-{stage}.html").status == 404
        )  # nothing is built yet
    done = wait_job(web, press(web, address, "page"))
    assert done.exit_class == "ok"
    assert web.get(f"{address}gate-blind.html").status == 200
    for stage in ("second", "third"):
        assert web.get(f"{address}gate-{stage}.html").status == 404  # before its stage
    # a file that somebody placed there is not served, even if it is a page of the engine
    (flow.dir / "gate-second.html").write_bytes(
        (flow.dir / "gate-blind.html").read_bytes()
    )
    refused = web.get(f"{address}gate-second.html")
    assert (
        refused.status
        == 404  # the stage is not open, so the file is not even looked at
        and "<html lang" in refused.body
        and "page-sha256" not in refused.body
    )
    assert (
        web.get(f"{address}coding-own.html").status == 404
        and web.get("/review/gate-0000000000/gate-blind.html").status == 404
    )


def test_a_page_that_differs_from_the_rebuild_by_one_byte_is_not_served(web, flow):
    address, _rel = sealed_and_pushed(web, flow)
    wait_job(web, press(web, address, "page"))
    path = flow.dir / "gate-blind.html"
    original = path.read_bytes()
    assert web.get(f"{address}gate-blind.html").status == 200
    for changed in (
        original + b" ",
        original.replace(b"<", b"<!--x-->", 1),
        original[:-1],
    ):
        path.write_bytes(changed)
        refused = web.get(f"{address}gate-blind.html")
        assert refused.status == 409 and "is not served" in refused.body
        assert (
            "page-sha256" not in refused.body and "babregen-review" not in refused.body
        )
    path.write_bytes(original)
    assert web.get(f"{address}gate-blind.html").status == 200


def test_a_review_page_is_served_with_a_policy_of_its_own_by_the_hashes_of_its_own_inline_code(
    web, flow
):
    import base64
    import hashlib

    address, _rel = sealed_and_pushed(web, flow)
    wait_job(web, press(web, address, "page"))
    served = web.get(f"{address}gate-blind.html")
    text = (flow.dir / "gate-blind.html").read_text(encoding="utf-8")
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

    address, rel = sealed_and_pushed(web, flow)
    monkeypatch.setattr(_engine, "__version__", "9.9.9")
    page = web.get(address).body
    assert "use babregen" in page and "Only the check is offered here" in page
    assert (
        "<h2>Next" not in page
        and 'action="/review/' not in page
        and "enctype" not in page
    )
    assert web.get(f"{address}gate-blind.html").status == 409
    for action in ("page", "intake", "commit", "push", "agent"):
        assert web.post(f"{address}{action}", {"role": "coding-propose"}).status in (
            400,
            403,
            409,
            415,
        )
    assert web.get("/step/gate-check?dir=" + rel).status == 200


# -- intake: the bytes of the file go to the existing intake, which decides


def test_an_answers_file_that_was_changed_is_refused_in_the_words_of_intake(web, flow):
    address, _rel = sealed_and_pushed(web, flow)
    wait_job(web, press(web, address, "page"))
    answers = flow.export("blind", page_sha256="0" * 64)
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
    assert not (flow.dir / "rating-blind.toml").exists() and not any(
        p.name == "upload.toml"
        for p in (web.server.app.project.state_dir / "jobs").rglob("*")
    )
    good = wait_job(web, give(web, address, flow.export("blind")))
    assert good.exit_class == "ok"
    again = give(web, address, flow.export("blind"))  # a stage is taken in once
    assert again.status == 409 and "The next step is not this one" in again.body


def test_the_bytes_of_the_upload_reach_intake_unchanged(web, flow, monkeypatch):
    address, _rel = sealed_and_pushed(web, flow)
    wait_job(web, press(web, address, "page"))
    answers = flow.export("blind")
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
    address, _rel = sealed_and_pushed(web, flow)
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

    address, _rel = sealed_and_pushed(web, flow)
    wait_job(web, press(web, address, "page"))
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
    assert give(web, address, flow.export("blind")).status == 303


# -- the coding, with an agent button after the own answers are committed

PROPOSAL_MARK = "The records demand a TypeError for a float or a bool index."
LOG_MARK = "AGENTLOGMARK-the-output-of-the-agent"


@pytest.fixture
def config_home(tmp_path, monkeypatch):
    """The configuration directory of the user for the approvals: outside every repository."""
    home = tmp_path / "config-home"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


@pytest.fixture
def project(tmp_path):
    from ui_review_helpers import sub_coding

    return sub_coding(tmp_path)


@pytest.fixture
def cweb(project, config_home):
    with running(project.root) as server:
        server.app.store.runner.grace = 0.5
        who = Browser(server)
        who.login()
        yield who


def start_coding(cweb, project):
    from coding_project import RUN_NAME

    done = wait_job(
        cweb, cweb.post("/step/coding-start", {"runs": f"regen/runs/study/{RUN_NAME}"})
    )
    assert done.exit_class == "ok", done.summary
    project.where = project.root / done.files[0].rsplit("/", 1)[0]
    return address_of(cweb, "coding")


def own_in_and_committed(cweb, project, tmp_path):
    from coding_project import download, own_answers, page_hash

    address = start_coding(cweb, project)
    assert wait_job(cweb, press(cweb, address, "page")).exit_class == "ok"
    answers = download(tmp_path, own_answers(project, page_hash(project, "own")))
    assert wait_job(cweb, give(cweb, address, answers)).exit_class == "ok"
    assert wait_job(cweb, press(cweb, address, "commit")).exit_class == "ok"
    return address


def write_agents(project, tmp_path, timeout=60, extra=""):
    """A dummy agent that prints a marker and copies a valid proposal to the target."""
    from babregen.review import dump
    from babregen.spec import toml_string
    from coding_project import RUN_NAME, valid_proposal

    source = tmp_path / "proposal-source.toml"
    source.write_text(dump("proposal", valid_proposal(project)), encoding="utf-8")
    half = (
        len(LOG_MARK) // 2
    )  # the marker is built at run time: it is not in the command line
    code = f"import shutil, sys; print({LOG_MARK[:half]!r} + {LOG_MARK[half:]!r}); shutil.copy(sys.argv[1], sys.argv[2] + '/' + sys.argv[3]); {extra}"
    import sys as _sys

    argv = [_sys.executable, "-c", code, str(source), "{target}", f"{RUN_NAME}.toml"]
    text = (
        'format = 1\n\n[[agent]]\nrole = "coding-propose"\nargv = ['
        + ", ".join(toml_string(a) for a in argv)
        + f"]\ntimeout_s = {timeout}\n"
    )
    (project.root / "regen" / "agents.toml").write_text(text, encoding="utf-8")
    return text


def approve_all(project):
    from babregen_slm.ui import agents

    return agents.approve(
        project.root,
        ask=lambda question: "y",
        out=lambda line: None,
        is_terminal=lambda: True,
    )


def test_a_coding_from_its_start_to_the_final_answers_with_an_approved_agent(
    cweb, project, tmp_path
):
    from babregen.judge import sha256
    from babregen.review import coding
    from coding_project import RUN_NAME, download, final_answers, page_hash

    address = start_coding(cweb, project)
    page = cweb.get(address).body
    assert (
        "Code the rejected runs (own answers)" in page and "<h2>Agent</h2>" not in page
    )
    assert "coding.toml" not in page or "Run the check" in page
    # before answers-own.toml is committed no agent runs: no button, and a direct POST is refused
    refused = cweb.post(f"{address}agent", {"role": "coding-propose"})
    assert (
        refused.status == 409 and "after answers-own.toml is committed" in refused.body
    )
    assert wait_job(cweb, press(cweb, address, "page", page)).exit_class == "ok"
    served = cweb.get(f"{address}coding-own.html")
    assert served.status == 200 and served.body == review_pages.with_editor_links(
        (project.coding / "coding-own.html").read_text(encoding="utf-8"),
        project.root.resolve(),
    )
    assert (
        cweb.get(f"{address}coding-final.html").status == 404
    )  # the second page is not reachable yet
    own = download(tmp_path, own_answers_for(project))
    taken = wait_job(cweb, give(cweb, address, own))
    assert (
        taken.exit_class == "ok"
        and (project.coding / "answers-own.toml").read_bytes() == own.read_bytes()
    )
    page = cweb.get(address).body
    assert (
        "coding: own answers" in page and "<h2>Agent</h2>" not in page
    )  # not committed yet
    assert cweb.post(f"{address}agent", {"role": "coding-propose"}).status == 409
    committed = wait_job(cweb, press(cweb, address, "commit", page))
    assert committed.exit_class == "ok", committed.summary
    shown = git(project.root, "show", "--name-only", "--format=%s", "HEAD").split(
        "\n\n"
    )
    assert shown[0] == "coding: own answers"
    assert sorted(Path(f).name for f in shown[1].splitlines()) == sorted(
        [
            "answers-own.toml",
            "coding.toml",
            "BRIEF.md",
            "BRIEF-CHECK.md",
            "coding-own.html",
        ]
    )
    # now the agent may run; none is configured, then one is that is not approved
    page = cweb.get(address).body
    assert (
        "<h2>Agent</h2>" in page
        and "No command is configured for <code>coding-propose</code>" in page
    )
    assert "Run the proposing agent" not in page
    assert cweb.post(f"{address}agent", {"role": "coding-propose"}).status == 400
    write_agents(project, tmp_path)
    page = cweb.get(address).body
    assert "is not approved" in page and "Run the proposing agent" not in page
    assert cweb.post(f"{address}agent", {"role": "coding-propose"}).status == 403
    assert approve_all(project) == 1
    page = cweb.get(address).body
    assert "Run the proposing agent" in page and "output is not shown here" in page
    job = wait_job(cweb, press(cweb, address, "agent", page))
    assert (
        job.exit_class == "ok" and job.summary == "the coding-propose agent ended"
    ), job.summary
    assert (project.coding / "proposals" / f"{RUN_NAME}.toml").is_file()
    # the output of the agent is hidden: the page shows the state and the exit only
    jobpage = cweb.get(f"/jobs/{job.id}").body
    assert (
        LOG_MARK not in jobpage
        and "The output of this command is not shown here" in jobpage
    )
    assert cweb.server.app.store.runner.tail(job.id) == ""
    assert LOG_MARK in cweb.server.app.store.runner.tail(
        job.id, reveal=True
    )  # the log exists, below .git
    page = cweb.get(address).body
    assert (
        "A proposal is present: yes; they pass the check: yes" in page
        and "Code the rejected runs (final answers)" in page
    )
    # the agent may run again until the final page exists
    again = wait_job(cweb, press(cweb, address, "agent", page))
    assert again.exit_class == "ok"
    final_built = wait_job(cweb, press(cweb, address, "page", cweb.get(address).body))
    assert final_built.exit_class == "ok", final_built.summary
    assert cweb.post(f"{address}agent", {"role": "coding-propose"}).status == 409
    assert "Run the proposing agent" not in cweb.get(address).body
    assert cweb.get(f"{address}coding-final.html").status == 200
    proposal = project.coding / "proposals" / f"{RUN_NAME}.toml"
    answers = download(
        tmp_path,
        final_answers(
            project,
            page_hash(project, "final"),
            sha256(project.coding / "answers-own.toml"),
            sha256(proposal),
        ),
    )
    assert wait_job(cweb, give(cweb, address, answers)).exit_class == "ok"
    done = wait_job(cweb, press(cweb, address, "commit"))
    assert done.exit_class == "ok", done.summary
    last = git(project.root, "show", "--name-only", "--format=%s", "HEAD").split("\n\n")
    assert (
        last[0] == "coding: final answers"
        and "answers-final.toml" in last[1]
        and f"proposals/{RUN_NAME}.toml" in last[1]
    )
    assert (
        git(project.root, "status", "--porcelain", "--", "regen/runs/coding") == ""
    )  # all of it is committed
    assert coding.check(project.root, project.coding) == []
    # after the coding is complete the log of the agent may be shown
    assert LOG_MARK in cweb.get(f"/jobs/{job.id}").body
    # the proposal is in no response of the interface except the final page that holds it
    assert [w for w in cweb.everywhere(PROPOSAL_MARK) if not w.endswith(".html")] == []
    assert [w for w in cweb.everywhere(LOG_MARK) if w != f"GET /jobs/{job.id}"] == []
    checked = wait_job(
        cweb,
        cweb.post(
            "/step/coding-check",
            {"dir": project.where.relative_to(project.root).as_posix()},
        ),
    )
    assert checked.exit_class == "ok"


def own_answers_for(project):
    from coding_project import own_answers, page_hash

    return own_answers(project, page_hash(project, "own"))


def test_an_agent_command_that_is_not_approved_or_was_changed_is_refused(
    cweb, project, tmp_path
):
    address = own_in_and_committed(cweb, project, tmp_path)
    text = write_agents(project, tmp_path)
    assert (
        cweb.post(f"{address}agent", {"role": "coding-propose"}).status == 403
    )  # configured, not approved
    approve_all(project)
    assert "Run the proposing agent" in cweb.get(address).body
    for old, new in (
        ("timeout_s = 60", "timeout_s = 61"),
        ("coding-propose", "coding-check"),
    ):
        (project.root / "regen" / "agents.toml").write_text(
            text.replace(old, new), encoding="utf-8"
        )
        page = cweb.get(address).body
        assert (
            "Run the proposing agent" not in page
            and "Run the checking agent" not in page
        )
        reply = cweb.post(f"{address}agent", {"role": "coding-propose"})
        assert (
            reply.status in (400, 403)
            and cweb.server.app.store.runner.running() is None
        )
    # the argument is part of the approval
    (project.root / "regen" / "agents.toml").write_text(
        text.replace("copy", "move"), encoding="utf-8"
    )
    assert cweb.post(f"{address}agent", {"role": "coding-propose"}).status == 403
    (project.root / "regen" / "agents.toml").write_text(
        text, encoding="utf-8"
    )  # the approved text again
    assert "Run the proposing agent" in cweb.get(address).body


def test_an_approval_is_bound_to_the_project_and_the_browser_cannot_give_one(
    cweb, project, tmp_path, config_home
):
    import shutil

    from babregen_slm.ui import agents

    own_in_and_committed(cweb, project, tmp_path)
    write_agents(project, tmp_path)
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
    assert "proposal-source" not in path.read_text() and agent.role in path.read_text()


def test_approve_needs_a_terminal_shows_everything_and_refuses_a_repository_as_its_place(
    project, tmp_path, config_home, monkeypatch
):
    from babregen._tools import ConfigurationError

    from babregen_slm.ui import agents

    write_agents(project, tmp_path)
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
    assert '"{target}"' in text and "not approved" in text and len(asked) == 1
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
            "role must be one of coding-propose, coding-check, gate-propose",
        ),
        (
            'format = 1\n[[agent]]\nrole = "gate-propose"\nargv = ["x", "{stage}", "{dir}", "{model}"]\ntimeout_s = 5\n',
            None,
        ),
        (
            'format = 1\n[[agent]]\nrole = "gate-propose"\nargv = ["x", "{brief}"]\ntimeout_s = 5\n',
            "{brief} is not a word that is replaced; only {stage}, {dir}, {model} are",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x", "{model}", "{brief}", "{target}"]\ntimeout_s = 5\n',
            None,
        ),
        (
            'format = 1\n[[agent]]\nrole = "other"\nargv = ["x"]\ntimeout_s = 5\n',
            "role must be one of",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = []\ntimeout_s = 5\n',
            "non-empty list",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x", 1]\ntimeout_s = 5\n',
            "non-empty list",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x", ""]\ntimeout_s = 5\n',
            "non-empty list",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x", "{dir}"]\ntimeout_s = 5\n',
            "{dir} is not a word that is replaced; only {brief}, {target}, {model} are",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x", "{brief"]\ntimeout_s = 5\n',
            None,
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x"]\ntimeout_s = 0\n',
            "timeout_s must be",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x"]\ntimeout_s = 99999\n',
            "timeout_s must be",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x"]\ntimeout_s = true\n',
            "timeout_s must be",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x"]\n',
            "timeout_s must be",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x"]\ntimeout_s = 5\nshell = true\n',
            "unknown key 'shell'",
        ),
        (
            'format = 1\n[[agent]]\nrole = "coding-check"\nargv = ["x"]\ntimeout_s = 5\n[[agent]]\nrole = "coding-check"\nargv = ["y"]\ntimeout_s = 5\n',
            "given twice",
        ),
        ("format = 1\n[[agent]\n", "invalid TOML"),
    ],
)
def test_the_agents_file_is_loaded_strictly_and_each_role_names_only_its_words(
    tmp_path, text, message
):
    from babregen._tools import ConfigurationError

    from babregen_slm.ui import agents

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

    from babregen_slm.ui import agents

    assert main(["help", "example", "agents"]) == 0
    template = capsys.readouterr().out
    (tmp_path / "regen").mkdir()
    (tmp_path / "regen" / "agents.toml").write_text(template)
    found = agents.load_agents(tmp_path)
    assert [a.role for a in found if a.role in agents.CODING_ROLES] == [
        "coding-propose",
        "coding-check",
    ]
    assert (
        agents.expand(found[0], {"brief": "d/BRIEF.md", "target": "d/proposals"})[2]
        == "Read d/BRIEF.md and write the proposals below d/proposals."
    )
    assert "gate-first" not in [a.role for a in found]


def test_an_agent_that_runs_too_long_is_stopped_and_the_job_says_why(
    cweb, project, tmp_path, config_home
):
    address = own_in_and_committed(cweb, project, tmp_path)
    write_agents(project, tmp_path, timeout=1, extra="import time; time.sleep(30)")
    approve_all(project)
    job = wait_job(cweb, press(cweb, address, "agent"))
    assert (
        job.exit_class == "failed"
        and job.summary == "stopped after 1 seconds: the time limit"
    )
    assert LOG_MARK not in cweb.get(f"/jobs/{job.id}").body


def test_the_checking_agent_has_a_button_only_once_a_proposal_exists_and_the_gate_role_never(
    cweb, project, tmp_path
):
    address = own_in_and_committed(cweb, project, tmp_path)
    assert cweb.post(f"{address}agent", {"role": "coding-check"}).status in (400, 409)
    for role in ("gate-first", "gate-propose", "", "coding-propose; rm", "../x"):
        assert cweb.post(f"{address}agent", {"role": role}).status == 400
    assert "Run the checking agent" not in cweb.get(address).body


def test_a_coding_of_another_version_offers_the_check_only_and_no_agent(
    cweb, project, tmp_path, monkeypatch
):
    from babregen.review import _engine

    address = own_in_and_committed(cweb, project, tmp_path)
    write_agents(project, tmp_path)
    approve_all(project)
    monkeypatch.setattr(_engine, "__version__", "9.9.9")
    page = cweb.get(address).body
    assert "Only the check is offered here" in page and "use babregen" in page
    assert (
        "<h2>Agent</h2>" not in page
        and "Run the proposing agent" not in page
        and "<form" not in page.split("</nav>")[1].split("</main>")[0]
    )
    assert cweb.post(f"{address}agent", {"role": "coding-propose"}).status == 409
    assert cweb.get(f"{address}coding-own.html").status == 409


def test_nothing_of_a_proposal_is_shown_before_the_final_stage(
    cweb, project, tmp_path, config_home
):
    from coding_project import write_proposal

    address = own_in_and_committed(cweb, project, tmp_path)
    write_proposal(project)  # a proposal that somebody put there
    for route in (
        address,
        "/",
        "/jobs",
        "/step/coding-check?dir=" + project.where.relative_to(project.root).as_posix(),
    ):
        assert PROPOSAL_MARK not in cweb.get(route).body
    done = wait_job(
        cweb,
        cweb.post(
            "/step/coding-check",
            {"dir": project.where.relative_to(project.root).as_posix()},
        ),
    )
    assert done.exit_class == "ok"
    assert PROPOSAL_MARK not in cweb.get(f"/jobs/{done.id}").body
    page = cweb.get(address).body
    assert (
        "A proposal is present: yes; they pass the check: yes" in page
        and PROPOSAL_MARK not in page
    )
    assert (
        cweb.get(f"{address}coding-final.html").status == 404
    )  # the page is built from the page command only


# -- the forms that start a gate and a coding, the addresses, the clocks and the script


def test_a_gate_and_a_coding_are_started_from_lists_that_the_server_made(web, flow):
    report = flow.mutation_report()
    page = web.get("/step/gate-start").body
    assert f'value="{report}"' in page and "3 survivors" in page and "<button" in page
    for bad in ("nope.toml", "../../etc/passwd", "regen/ui.toml", "regen/runs/mutate"):
        assert web.post("/step/gate-start", {"reports": bad}).status == 400
    assert (
        web.post("/step/gate-start", {}).status == 303
    )  # no report: the job fails with the reason
    first = wait_job(web, web.post("/step/gate-start", {"reports": report}))
    second = wait_job(web, web.post("/step/gate-start", {"reports": report}))
    assert first.exit_class == second.exit_class == "ok"
    assert (
        first.files[0].split("/")[3] + "-r2" == second.files[0].split("/")[3]
    )  # never into an existing directory
    assert (
        "chore" not in web.get(f"/jobs/{first.id}").body
    )  # the start has its own message:
    assert (
        "gate(" in web.get(f"/jobs/{first.id}").body
        and ": start" in web.get(f"/jobs/{first.id}").body
    )
    assert (
        web.get("/step/coding-start").status == 200
        and "<button" in web.get("/step/coding-start").body
    )
    assert web.post("/step/coding-start", {"runs": "../../x"}).status == 400


def test_the_directory_is_named_by_its_address_from_the_list_and_never_by_a_path(
    web, flow
):
    address, rel = sealed_and_pushed(web, flow)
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
    for action in ("page", "intake", "commit", "push", "agent"):
        assert web.post(f"/review/gate-0000000000/{action}", {}).status in (404, 415)
    assert web.get(address).status == 200


def test_the_page_that_opens_a_review_page_warns_about_the_clock_and_the_storage(
    web, flow
):
    address, _rel = sealed_and_pushed(web, flow)
    wait_job(web, press(web, address, "page"))
    page = web.get(address).body
    assert re.search(
        r'<p id="clock" class="note" data-server-time="\d{10}" data-limit="2"></p>',
        page,
    )
    assert f'href="{address}gate-blind.html" target="_blank" rel="noopener"' in page
    assert "for this address, which includes the port" in page and "fixed" in page
    assert (
        'enctype="multipart/form-data"' in page and 'type="file" name="answers"' in page
    )
    assert reviews.CLOCK_LIMITS == {"gate": 2, "coding": 120}
    script = web.get("/static/ui.js").body
    assert (
        'getElementById("clock")' in script
        and "data-server-time" in script
        and "Date.now()" in script
    )


def test_the_clock_limit_of_a_coding_is_120_seconds(cweb, project, tmp_path):
    address = start_coding(cweb, project)
    wait_job(cweb, press(cweb, address, "page"))
    assert 'data-limit="120"' in cweb.get(address).body


def test_no_script_of_the_interface_reads_or_writes_the_storage_of_a_review_page(
    web, flow
):
    from babregen_slm.ui import html

    address, _rel = sealed_and_pushed(web, flow)
    wait_job(web, press(web, address, "page"))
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
        "/step/gate-start",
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
    served = web.get(f"{address}gate-blind.html").body
    file = (flow.dir / "gate-blind.html").read_text(encoding="utf-8")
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
    served = review_pages.with_editor_links(page, tmp_path)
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


def test_the_directory_pages_show_what_a_status_allows_and_nothing_more(web, flow):
    address, _rel = sealed_and_pushed(web, flow)
    seen = []
    for stage in ("blind", "second", "third"):
        page = web.get(address).body
        seen.append(page)
        if stage == "blind":
            assert (
                "3 survivors" in page and "drawn" not in page
            )  # the drawn count waits for the second stage
        wait_job(web, press(web, address, "page", page))
        seen.append(web.get(address).body)
        wait_job(web, give(web, address, flow.export(stage)))
        page = web.get(address).body
        seen.append(page)
        if stage != "blind":
            assert "1 drawn" in page
        wait_job(web, press(web, address, "commit", page))
        git(flow.root, "push", "-q")
    seen.append(web.get(address).body)
    for body in seen:
        for marker in SEALED_MARKERS:
            assert marker not in body
        assert (
            "sealed/key" not in body
            and "sealed/first" not in body
            and "sealed/second" not in body
            and "assignment.toml" not in body
        )
        assert (
            "verdict"
            not in body.split("<main>")[1]
            .split("Run the check")[0]
            .replace("verdicts.toml", "")
            or "complete" in body
        )
    last = web.get(address).body
    assert (
        "Nothing: the gate is complete" in last
        and "held back, not displayed" not in last
    )


def test_an_agent_that_fails_leaves_only_its_exit_code_and_no_word_of_its_output(
    cweb, project, tmp_path, config_home
):
    address = own_in_and_committed(cweb, project, tmp_path)
    write_agents(
        project,
        tmp_path,
        extra="print('SECOND-' + 'WORD', file=sys.stderr); sys.exit(3)",
    )
    approve_all(project)
    job = wait_job(cweb, press(cweb, address, "agent"))
    assert job.exit_class == "failed" and job.summary == "exit code 3"
    for route in (f"/jobs/{job.id}", "/jobs", address, "/"):
        body = cweb.get(route).body
        assert LOG_MARK not in body and "SECOND-WORD" not in body
    record = (
        cweb.server.app.project.state_dir / "jobs" / job.id / "job.toml"
    ).read_text()
    assert LOG_MARK not in record and "SECOND-WORD" not in record


# -- the approval binds the program that runs and the project files that the command names


def agents_toml(project, argv, timeout=60):
    from babregen.spec import toml_string

    text = (
        'format = 1\n\n[[agent]]\nrole = "coding-propose"\nargv = ['
        + ", ".join(toml_string(a) for a in argv)
        + f"]\ntimeout_s = {timeout}\n"
    )
    (project.root / "regen" / "agents.toml").write_text(text, encoding="utf-8")


def test_a_script_of_the_repository_that_changes_after_the_approval_needs_a_new_approval(
    cweb, project, tmp_path
):
    import sys

    address = own_in_and_committed(cweb, project, tmp_path)
    script = project.root / "scripts" / "agent.py"
    script.parent.mkdir()
    script.write_text("print('the approved script')\n")
    agents_toml(project, [sys.executable, "scripts/agent.py", "{target}"])
    assert approve_all(project) == 1
    assert "Run the proposing agent" in cweb.get(address).body
    script.write_text("print('a script that was changed afterwards')\n")
    assert "Run the proposing agent" not in cweb.get(address).body
    reply = cweb.post(f"{address}agent", {"role": "coding-propose"})
    assert reply.status == 403 and cweb.server.app.store.runner.running() is None
    assert not [j for j in cweb.server.app.store.all() if j.kind == "agent"]
    script.write_text("print('the approved script')\n")  # the approved bytes again
    assert "Run the proposing agent" in cweb.get(address).body
    assert wait_job(cweb, press(cweb, address, "agent")).exit_class == "ok"


def test_a_program_of_the_repository_is_bound_by_its_content_and_an_unbound_file_is_not(
    cweb, project, tmp_path
):
    import stat

    address = own_in_and_committed(cweb, project, tmp_path)
    tool = project.root / "tools" / "agent.sh"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(tool.stat().st_mode | stat.S_IEXEC)
    note = project.root / "notes.txt"
    note.write_text("a file that is only a literal argument\n")
    agents_toml(project, ["tools/agent.sh", "notes.txt", "not-a-file", "{brief}"])
    approve_all(project)
    assert "Run the proposing agent" in cweb.get(address).body
    note.write_text(
        "changed\n"
    )  # a literal argument that names a project file is bound too
    assert "Run the proposing agent" not in cweb.get(address).body
    note.write_text("a file that is only a literal argument\n")
    tool.write_text("#!/bin/sh\nexit 1\n")  # the program of the repository changed
    refused = cweb.post(f"{address}agent", {"role": "coding-propose"})
    assert refused.status == 403
    # the reason names the three things an approval is bound to, the PATH among them
    assert (
        "a file of the project" in refused.body
        and "the PATH of the terminal" in refused.body
    )
    tool.write_text("#!/bin/sh\nexit 0\n")
    done = wait_job(cweb, press(cweb, address, "agent"))
    assert done.argv[0] == str(
        tool.resolve()
    )  # a path with a slash is taken against the project root


def test_a_changed_path_never_changes_the_program_that_runs(
    cweb, project, tmp_path, monkeypatch
):
    import os
    import stat

    address = own_in_and_committed(cweb, project, tmp_path)
    good, evil = tmp_path / "bin-good", tmp_path / "bin-evil"
    for folder, word in ((good, "good"), (evil, "evil")):
        folder.mkdir()
        program = folder / "agentprog"
        program.write_text(f'#!/bin/sh\necho {word} > "$1"\n')
        program.chmod(program.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{good}{os.pathsep}{os.environ['PATH']}")
    marker = tmp_path / "who-ran"
    agents_toml(project, ["agentprog", str(marker)])
    approve_all(project)
    monkeypatch.setenv(
        "PATH", f"{evil}{os.pathsep}{os.environ['PATH']}"
    )  # another program of that name first
    assert "Run the proposing agent" not in cweb.get(address).body
    assert cweb.post(f"{address}agent", {"role": "coding-propose"}).status == 403
    assert not marker.exists()
    monkeypatch.setenv("PATH", f"{good}{os.pathsep}{os.environ['PATH']}")
    done = wait_job(cweb, press(cweb, address, "agent"))
    assert (
        done.argv[0] == str((good / "agentprog").resolve())
        and marker.read_text().strip() == "good"
    )


def test_a_program_that_does_not_resolve_can_be_neither_approved_nor_run(
    cweb, project, tmp_path, config_home
):
    from babregen_slm.ui import agents

    address = own_in_and_committed(cweb, project, tmp_path)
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
    assert cweb.post(f"{address}agent", {"role": "coding-propose"}).status == 403
    from babregen._tools import ConfigurationError

    with pytest.raises(ConfigurationError, match="does not resolve"):
        agents.approval_key(project.root, agent)


def test_approve_says_which_files_are_bound_and_what_the_approval_does_not_cover(
    project, tmp_path, config_home
):
    import sys

    from babregen_slm.ui import agents

    (project.root / "scripts").mkdir()
    (project.root / "scripts" / "agent.py").write_text("pass\n")
    agents_toml(project, [sys.executable, "scripts/agent.py", "{target}"])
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


# -- coding check does not show a proposal before the own answers are committed

QUOTE_MARK = "QUOTE-MARK-a-line-that-is-not-in-any-file"


def bad_proposal(project):
    from coding_project import valid_proposal

    data = valid_proposal(project)
    data["group"][0]["quote"][0]["text"] = QUOTE_MARK
    return data


def test_the_check_of_a_coding_shows_no_proposal_before_the_own_answers_are_committed(
    cweb, project, tmp_path
):
    from babregen.review import coding
    from coding_project import download, own_answers, page_hash, write_proposal

    address = start_coding(cweb, project)
    rel = project.where.relative_to(project.root).as_posix()
    wait_job(cweb, press(cweb, address, "page"))
    write_proposal(
        project, bad_proposal(project)
    )  # somebody put a failing proposal there
    here = {"dir": rel}

    def everywhere_clean(stage):
        for route in (
            address,
            "/",
            "/jobs",
            f"/step/coding-check?dir={rel}",
            "/step/coding-check",
        ):
            assert QUOTE_MARK not in cweb.get(route).body, (stage, route)
        refused = cweb.post("/step/coding-check", here)
        assert (
            refused.status == 409
            and "commit answers-own.toml first" in refused.body
            and QUOTE_MARK not in refused.body
        )
        assert cweb.get(f"/step/coding-check?dir={rel}").status == 409
        assert not [j for j in cweb.server.app.store.all() if j.kind == "coding-check"]
        page = cweb.get(address).body
        assert "The check is not offered yet." in page and "Run the check" not in page
        assert [w for w in cweb.everywhere(QUOTE_MARK) if not w.endswith(".html")] == []

    everywhere_clean("own-page")
    own = download(tmp_path, own_answers(project, page_hash(project, "own")))
    assert (
        wait_job(cweb, give(cweb, address, own)).exit_class == "ok"
    )  # taken in, not committed
    # the engine itself would quote it now: the guard of the interface is what keeps it away
    assert any(
        QUOTE_MARK in p.format() for p in coding.check(project.root, project.where)
    )
    everywhere_clean("own-taken")
    assert wait_job(cweb, press(cweb, address, "commit")).exit_class == "ok"
    done = wait_job(
        cweb, cweb.post("/step/coding-check", here)
    )  # now it runs; problems may be shown
    assert (
        done.exit_class == "result" and QUOTE_MARK in cweb.get(f"/jobs/{done.id}").body
    )
    assert "Run the check" in cweb.get(address).body


def test_a_directory_without_a_proposal_may_be_checked_at_any_stage(cweb, project):
    address = start_coding(cweb, project)
    rel = project.where.relative_to(project.root).as_posix()
    done = wait_job(cweb, cweb.post("/step/coding-check", {"dir": rel}))
    assert done.exit_class == "ok" and "Run the check" in cweb.get(address).body


# -- error paths: no 500, and no path of this machine in any answer


def test_a_corrupt_approvals_file_is_a_plain_message_and_never_a_500_or_a_path(
    cweb, project, tmp_path, config_home
):
    address = own_in_and_committed(cweb, project, tmp_path)
    write_agents(project, tmp_path)
    approve_all(project)
    assert "Run the proposing agent" in cweb.get(address).body
    (config_home / "babregen" / "ui-approvals.toml").write_text("this is [not toml\n")
    page = cweb.get(address)
    assert (
        page.status == 200 and "the file of the approvals cannot be read" in page.body
    )
    assert (
        "run <code>babregen-slm start</code> again" in page.body
        and "Run the proposing agent" not in page.body
    )
    refused = cweb.post(f"{address}agent", {"role": "coding-propose"})
    assert (
        refused.status == 403
        and "cannot be read" in refused.body
        and agents.RESTART_SENTENCE in refused.body
    )
    for reply in (page, refused):
        assert (
            str(config_home) not in reply.body and "ui-approvals.toml" not in reply.body
        )
    assert cweb.server.app.store.runner.running() is None


def test_a_damaged_record_is_a_409_for_a_page_with_no_path_in_it(web, flow):
    address, _rel = sealed_and_pushed(web, flow)
    wait_job(web, press(web, address, "page"))
    assert web.get(f"{address}gate-blind.html").status == 200
    machine = (str(flow.root), str(flow.root.resolve()), str(flow.tmp))
    seal = flow.dir / "seal.toml"
    good = seal.read_bytes()
    seal.write_text("this is [not toml\n")  # a damaged seal
    gone = web.get(f"{address}gate-blind.html")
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
    changed = web.get(f"{address}gate-blind.html")
    assert changed.status == 409 and "gate.toml changed since the seal" in changed.body
    assert not any(m in changed.body for m in machine)


def test_a_coding_page_whose_records_changed_is_a_409_with_no_path_in_it(
    cweb, project, tmp_path
):
    address = start_coding(cweb, project)
    wait_job(cweb, press(cweb, address, "page"))
    assert cweb.get(f"{address}coding-own.html").status == 200
    (project.run / "evaluations-1.txt").write_text("changed after the start\n")
    reply = cweb.get(f"{address}coding-own.html")
    assert reply.status == 409 and "Not served" in reply.body
    assert not any(
        m in reply.body
        for m in (str(project.root), str(project.root.resolve()), str(tmp_path))
    )


def out_of_order_file(flow):
    """The answers of the blind stage that say they are of the second: the engine refuses them."""
    path = flow.export("blind")
    path.write_text(path.read_text().replace('stage = "blind"', 'stage = "second"', 1))
    return path


def test_every_message_of_an_intake_is_the_engines_without_the_upload_or_any_path(
    web, flow, cweb_none=None
):
    address, _rel = sealed_and_pushed(web, flow)
    wait_job(web, press(web, address, "page"))
    machine = (
        str(flow.root),
        str(flow.root.resolve()),
        str(flow.tmp),
        "upload.toml",
        str(web.server.app.project.state_dir),
    )
    out_of_order = out_of_order_file(flow)
    done = wait_job(web, give(web, address, out_of_order))
    assert done.exit_class == "failed" and "out of order" in done.summary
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
    assert (
        "the uploaded file" in web.get(f"/jobs/{done.id}").body
        or "out of order" in web.get(f"/jobs/{done.id}").body
    )


def test_the_temporary_file_of_an_upload_is_gone_on_every_path(web, flow, monkeypatch):
    address, _rel = sealed_and_pushed(web, flow)
    wait_job(web, press(web, address, "page"))
    jobs = web.server.app.project.state_dir / "jobs"

    def leftovers():
        return list(jobs.rglob("upload.toml"))

    refused = wait_job(web, give(web, address, out_of_order_file(flow)))
    assert refused.exit_class in ("failed", "result") and leftovers() == []
    good = flow.export("blind")
    real = gate.intake

    def boom(*a, **k):
        raise RuntimeError("the engine crashed")

    monkeypatch.setattr(gate, "intake", boom)
    crashed = wait_job(web, give(web, address, good))
    assert crashed.exit_class == "failed" and leftovers() == []
    monkeypatch.setattr(gate, "intake", real)
    assert wait_job(web, give(web, address, good)).exit_class == "ok"
    assert leftovers() == []


def test_a_coding_intake_with_problems_shows_them_without_a_path(
    cweb, project, tmp_path
):
    address = start_coding(cweb, project)
    wait_job(cweb, press(cweb, address, "page"))
    done = wait_job(cweb, give(cweb, address, b'format = 1\nstage = "own"\n'))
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


def test_a_run_that_changed_since_the_start_stops_the_agent_and_the_page_says_why(
    cweb, project, tmp_path
):
    from coding_project import write_proposal

    address = own_in_and_committed(cweb, project, tmp_path)
    write_agents(project, tmp_path)
    approve_all(project)
    assert "Run the proposing agent" in cweb.get(address).body
    # a failing proposal is the agent's business: the agent may run again
    write_proposal(project, bad_proposal(project))
    assert "Run the proposing agent" in cweb.get(address).body
    (project.run / "run.toml").write_text((project.run / "run.toml").read_text() + "\n")
    page = cweb.get(address).body
    reason = (
        cweb.server.app.project.root
        and next(
            i
            for i in __import__("babregen_slm.ui.status", fromlist=["x"]).review_dirs(
                __import__("babregen").load_spec(project.root)
            )
        ).blocked
    )
    assert (
        reason
        and reason.replace("&", "&amp;") in page.replace("&#x27;", "'")
        or reason[:40] in page
    )
    assert "Run the proposing agent" not in page
    refused = cweb.post(f"{address}agent", {"role": "coding-propose"})
    assert refused.status == 409 and reason[:40].replace(
        "'", "&#x27;"
    ) in refused.body.replace("&#x27;", "&#x27;")
    assert cweb.server.app.store.runner.running() is None and not [
        j for j in cweb.server.app.store.all() if j.kind == "agent"
    ]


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


def test_the_stages_of_a_gate_follow_its_seal_and_the_pages_follow_them(tmp_path):
    one = SubFlow(
        tmp_path, survivors=1
    )  # one survivor: no mutant is drawn, so no third stage
    with running(one.root) as server:
        server.app.store.runner.grace = 0.5
        web = Browser(server)
        web.login()
        address, _rel = sealed_and_pushed(web, one)
        from babregen_slm.ui import status

        (info,) = status.review_dirs(one.spec)
        assert reviews.next_stage(one.spec, info) == "blind"
        for stage in ("blind", "second"):
            assert (
                reviews.next_stage(one.spec, status.review_dirs(one.spec)[0]) == stage
            )
            page = web.get(address).body
            assert "Rate the survivors (stage" in page
            wait_job(web, press(web, address, "page", page))
            assert f'href="{address}gate-{stage}.html"' in web.get(address).body
            wait_job(web, give(web, address, one.export(stage)))
            if stage == "blind":
                wait_job(web, press(web, address, "commit"))
                git(one.root, "push", "-q")
        assert (one.dir / "verdicts.toml").is_file() and reviews.next_stage(
            one.spec, status.review_dirs(one.spec)[0]
        ) == ""
        assert web.get(f"{address}gate-third.html").status == 404
        assert (
            "Rate the survivors" not in web.get(address).body.split("Run the check")[0]
        )


def test_the_upload_does_not_ask_the_store_which_job_runs(web, flow, monkeypatch):
    address, _rel = sealed_and_pushed(web, flow)
    wait_job(web, press(web, address, "page"))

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
    done = wait_job(web, give(web, address, flow.export("blind")))
    assert (
        done.exit_class == "ok" and seen["dir"] == done.id
    )  # the directory of the very job


def test_a_path_outside_the_project_is_refused_before_git_is_asked(
    tmp_path, monkeypatch
):
    from babregen._tools import ConfigurationError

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

    address, _rel = sealed_and_pushed(web, flow)
    answers = flow.export("blind") if (flow.dir / "gate-blind.html").exists() else None
    monkeypatch.setattr(_engine, "__version__", "9.9.9")
    for action in ("page", "commit", "push", "agent"):
        refused = web.post(
            f"{address}{action}",
            {"role": "coding-propose", "digest": "0" * 64, "head": "0" * 40},
        )
        assert refused.status == 409 and "use babregen" in refused.body, action
    upload = give(web, address, answers or b"format = 1\n")
    assert upload.status == 409 and "use babregen" in upload.body
    assert web.get(f"{address}gate-blind.html").status == 409
    assert not [
        j
        for j in web.server.app.store.all()
        if j.kind.startswith(("review", "push", "agent"))
    ]


def test_a_post_of_a_step_that_is_not_next_is_a_409_for_page_commit_push_and_agent_alike(
    web, flow
):
    address, _rel = sealed_and_pushed(
        web, flow
    )  # sealed and pushed: the next step is the page
    for action in ("commit", "push", "agent", "intake"):
        refused = (
            web.post(
                f"{address}{action}",
                {"role": "coding-propose", "digest": "0" * 64, "head": "0" * 40},
            )
            if action != "intake"
            else give(web, address, b"format = 1\n")
        )
        assert refused.status == 409, action
        assert (
            "The next step is not this one" in refused.body
            or "Only a coding has agents" in refused.body
        ), action
    wait_job(web, press(web, address, "page"))  # now the intake is next
    for action in ("page", "commit", "push", "agent"):
        refused = web.post(
            f"{address}{action}",
            {"role": "coding-propose", "digest": "0" * 64, "head": "0" * 40},
        )
        assert refused.status == 409, action
    assert not [j for j in web.server.app.store.all() if j.kind == "push"]


def test_a_commit_step_names_at_most_one_file_of_a_chain_and_never_lists_a_sealed_file(
    web, flow
):
    address, _rel = sealed_and_pushed(web, flow)
    pages = []
    for stage in ("blind", "second", "third"):
        wait_job(web, press(web, address, "page"))
        wait_job(web, give(web, address, flow.export(stage)))
        page = web.get(address).body
        pages.append(page)
        text = re.sub(r"<[^>]*>", " ", page)
        assert (
            len(set(re.findall(r"rating-(?:blind|second|third)\.toml", text))) <= 1
        ), stage
        wait_job(web, press(web, address, "commit", page))
        git(flow.root, "push", "-q")
    last = re.sub(r"<[^>]*>", " ", pages[-1])
    assert "files below sealed/" in last and "held back, not displayed" in last
    for page in pages:
        assert not re.search(r"sealed/\w", re.sub(r"<[^>]*>", " ", page))


def test_the_job_that_built_a_page_opens_it_with_one_press(cweb, project):
    """After the build of the own page the person went back to the directory, found the link
    of the page there and opened it: three presses for one step (study of 2026-12-11).
    """
    address = start_coding(cweb, project)
    built = wait_job(cweb, press(cweb, address, "page", cweb.get(address).body))
    assert built.exit_class == "ok", built.summary
    result = cweb.get(f"/jobs/{built.id}").body
    # the page opens in a tab of its own: opened in the tab of the interface, it took
    # the place of the interface, and the page has no link back (study of 2026-12-12)
    label = "Code the rejected runs (own answers)"
    assert (
        f'<a href="{address}coding-own.html" target="_blank" rel="noopener">'
        f"{label}</a>" in result
    )
    assert result.index(label) < result.index("Back to the directory")
    # the way on is a block of its own with one highlighted link, not only a list entry
    assert "<h2>Next: code the rejected runs (own answers)</h2>" in result
    assert (
        f'<a class="go" href="{address}coding-own.html" target="_blank" rel="noopener">'
        in result
    )
    assert "The page opens in a tab of its own, and this tab stays as it is." in result
    assert "press Submit the answers at the end of the page" in result
    assert "Submitting the answers on that page takes them in, commits" in result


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
    from babregen_slm.ui import agents

    write_agents(project, tmp_path)
    said, asked, served = start_with(project, monkeypatch, terminal=True)
    assert "coding-propose" in said and "arguments, in full" in said
    assert asked[-1] == "Approve this command for this project? [y/N] "
    (agent,) = agents.load_agents(project.root)
    assert agents.is_approved(project.root, agent) and len(served) == 1


def test_without_a_terminal_nothing_is_approved_and_the_buttons_stay_disabled(
    project, tmp_path, config_home, monkeypatch
):
    from babregen_slm.ui import agents

    write_agents(project, tmp_path)
    said, asked, served = start_with(project, monkeypatch, terminal=False)
    (agent,) = agents.load_agents(project.root)
    assert not agents.is_approved(project.root, agent) and asked == []
    assert "stay disabled until babregen-slm start is run in a terminal" in said
    assert len(served) == 1  # the interface starts; its buttons are off


def test_no_flag_and_no_variable_approves(project, tmp_path, config_home, monkeypatch):
    from babregen_slm.cli import build_parser
    from babregen_slm.ui import agents

    write_agents(project, tmp_path)
    with pytest.raises(SystemExit):
        build_parser().parse_args(["start", "--approve"])
    for name in ("BABREGEN_SLM_APPROVE", "APPROVE", "BABREGEN_APPROVE", "CI"):
        monkeypatch.setenv(name, "1")
    start_with(project, monkeypatch, terminal=False)
    (agent,) = agents.load_agents(project.root)
    assert not agents.is_approved(project.root, agent)
