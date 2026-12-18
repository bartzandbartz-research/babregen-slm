# SPDX-FileCopyrightText: 2026 bartzbeielstein
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Durable evaluations of the unit babregen_slm.ui.steps (regen/units/ui.steps.toml).

The step pages: forms, jobs, previews and writes of the four writers, refusals.
"""

from __future__ import annotations

import html
import json
import re

import pytest
from babregen import load_spec, studyplan
from babregen.events import EVENTS_FILE, event, recording, span, step
from babregen.graph import unit_nodes
from conftest import UNIT_FILE, git
from ui_client import Client, running

from babregen_slm.ui import steps
from babregen_slm.ui.project import Project


@pytest.fixture
def client(git_repo):
    studyplan.write_ui(git_repo, studyplan.UiConfig())
    with running(git_repo) as srv:
        browser = Client(srv)
        browser.login()
        yield browser


pytestmark = pytest.mark.regen


def run(client, name, fields=None):
    """POST a step and follow the redirect to its job page."""
    reply = client.post(f"/step/{name}", fields or {})
    assert reply.status == 303, reply.body
    return client.get(reply.headers["location"]).body


def test_every_step_has_a_form_with_a_token_and_a_button(client):
    for name in steps.STEPS:
        reply = client.get(f"/step/{name}")
        assert reply.status == 200, name
        if steps.STEPS[name].blockers:  # local says what is missing instead of a button
            assert "cannot start yet" in reply.body
            assert "<button" not in reply.body.split("</main>")[0]
            continue
        assert 'name="token"' in reply.body and f'action="/step/{name}"' in reply.body
        assert "<button" in reply.body


def test_the_setup_page_opens_a_step_in_a_new_tab(client):
    page = client.get("/").body
    assert re.search(
        r'<a href="/step/check" class="badge ok" target="_blank" rel="noopener">', page
    )
    assert "/step/deletion-test?unit=samplepkg.core.calc" in page


def test_check_shows_a_table_of_findings_with_editor_links(client, git_repo):
    (git_repo / "src" / "samplepkg" / "core" / "bad.py").write_text(
        "from samplepkg.app import main\n"
    )
    page = run(client, "check")
    assert 'class="badge result"' in page  # exit code 1 is a result, not a failure
    assert "COMPILE02" in page and "<table>" in page
    assert "vscode://file" in page and "bad.py:1" in page
    assert "regen check:" in page
    assert "<pre" not in page


def test_check_without_findings_is_ok(client):
    page = run(client, "check", {"strict": "on"})
    assert 'class="badge ok"' in page and "0 errors, 0 warnings" in page


def test_deletion_test_runs_for_a_listed_unit_only(client):
    page = run(client, "deletion-test", {"unit": "samplepkg.core.calc"})
    assert "regenerable" in page and "Blast radius" in page and "<table>" in page
    assert client.post("/step/deletion-test", {"unit": "nope"}).status == 400
    assert client.post("/step/deletion-test", {"unit": "../../etc"}).status == 400
    assert client.post("/step/deletion-test", {}).status == 400


def test_context_is_shown_and_saved_on_request(client, git_repo):
    page = run(client, "context", {"unit": "samplepkg.core.calc"})
    assert "sha256 " in page and "<pre" in page and "regen/runs/context" not in page
    saved = run(client, "context", {"unit": "samplepkg.core.calc", "save": "on"})
    files = list((git_repo / "regen" / "runs" / "context").glob("*.md"))
    assert len(files) == 1 and files[0].name in saved
    run(client, "context", {"unit": "samplepkg.core.calc", "save": "on"})
    names = [p.name for p in (git_repo / "regen" / "runs" / "context").glob("*.md")]
    assert len(names) == 2 and any(n.endswith("-r2.md") for n in names)


def test_compact_and_measures_show_tables(client):
    assert "compaction" in run(client, "compact").lower() or "<table>" in run(
        client, "compact"
    )
    page = run(client, "measures")
    assert "<table>" in page and "samplepkg.core.calc" in page


def test_why_and_stale_show_the_nodes_and_the_stale_units(client, git_repo):
    page = run(client, "why", {"unit": "samplepkg.core.calc"})
    assert "<table>" in page and "decision:why-add" in page
    assert "bundle:samplepkg.core.calc" in page and "No run of this unit" in page
    assert "no run with node hashes: 1" in run(client, "stale")
    nodes = unit_nodes(load_spec(git_repo), "samplepkg.core.calc")
    out = git_repo / "regen" / "runs" / "2026-10-01-a"
    out.mkdir(parents=True)
    (out / "run.toml").write_text(
        'unit = "core.calc"\nstarted = "2026-10-01T10:00:00Z"\nstatus = "completed"\n'
        f"\n[inputs]\nnodes = {json.dumps(list(nodes))}\n"
        f"nodes_sha256 = {json.dumps(list(nodes.values()))}\n",
        encoding="utf-8",
    )
    assert "stale: 0, current: 1" in run(client, "stale")
    decision = git_repo / "regen" / "decisions" / "why-add.toml"
    decision.write_text(
        decision.read_text(encoding="utf-8").replace(
            "provide add", "provide add, always"
        ),
        encoding="utf-8",
    )
    page = run(client, "stale")
    assert "stale: 1, current: 0" in page and "changed: decision:why-add" in page
    page = run(client, "why", {"unit": "samplepkg.core.calc"})
    assert "1 differ from the newest run" in page and "changed" in page


def test_trace_shows_the_steps_of_a_run_and_its_slowest_tests(client, git_repo):
    reply = client.post("/step/trace", {"run": "regen/runs/none"})
    assert reply.status != 303 and "choose from the list" in reply.body
    out = git_repo / "regen" / "runs" / "2026-10-02-a"
    out.mkdir(parents=True)
    with recording(out / EVENTS_FILE), span("run", unit="samplepkg.core.calc"):
        step("attempt", n=1, kind="generate")
        event("session", 2.5, kind="generate", completion_tokens=40)
        with span("pytest", tests=["tests/test_a.py"]):
            event("evaluation", 0.25, id="tests/test_a.py::test_slow", outcome="passed")
            event(
                "evaluation", 0.01, id="tests/test_a.py::test_<fast>", outcome="failed"
            )
    page = run(client, "trace", {"run": "regen/runs/2026-10-02-a"})
    assert "6 events of regen/runs/2026-10-02-a" in page
    assert "2.5 s in sessions with the model, 2 test outcomes" in page
    assert "\u00b7 attempt" in page and "\u00b7 \u00b7 pytest" in page
    assert "kind=generate, completion_tokens=40" in page
    # the slowest test comes first, and a test id is escaped
    assert page.index("test_slow") < page.index("test_&lt;fast&gt;")
    assert "test_<fast>" not in page


def test_schema_explain_and_example(client, git_repo):
    assert '"$schema"' in run(client, "schema", {"kind": "unit"}).replace("&quot;", '"')
    assert "EVAL03" in run(client, "help", {"id": "EVAL03"})
    assert "intent" in run(client, "example", {"kind": "unit"})
    assert client.post("/step/help", {"id": "NOPE99"}).status == 400
    assert client.post("/step/example", {"kind": "../x"}).status == 400
    target = git_repo / "regen" / "schemas" / "unit.json"
    page = run(client, "schema", {"kind": "unit", "write": "on"})
    assert target.is_file() and "regen/schemas/unit.json" in page
    again = run(client, "schema", {"kind": "unit", "write": "on"})
    assert 'class="badge failed"' in again and "never overwrites" in again


def test_the_steps_that_do_not_exist_are_unknown(client):
    for name in ("gate", "coding", "nope", "intake"):
        assert client.get(f"/step/{name}").status == 404, name


def test_an_unknown_step_and_a_step_without_records(client, git_repo):
    assert client.get("/step/nope").status == 404
    assert client.post("/step/nope", {}).status == 404
    assert client.get("/step/Check").status == 404
    (git_repo / "regen" / "architecture.toml").unlink()
    assert client.get("/step/check").status == 400
    assert client.get("/step/help").status == 200  # needs no records


def test_a_preselected_unit_must_be_listed(client):
    page = client.get("/step/deletion-test?unit=samplepkg.core.calc").body
    assert 'value="samplepkg.core.calc" selected' in page
    odd = client.get('/step/deletion-test?unit="><script>').body
    assert "<script>" not in odd and "selected" not in odd


# -- the writers


def test_new_unit_previews_then_writes(client, git_repo):
    assert 'value="samplepkg.app.main"' in client.get("/step/unit").body
    assert (
        client.post(
            "/step/unit",
            {"module": "samplepkg.core.calc", "pace": "fast", "phase": "preview"},
        ).status
        == 400
    )
    preview = run(
        client,
        "unit",
        {"module": "samplepkg.app.main", "pace": "fast", "phase": "preview"},
    )
    assert "Nothing is written yet" in preview and "<pre" in preview
    assert not (git_repo / "regen" / "units" / "app.main.toml").exists()
    form = re.search(
        r'<form method="post" action="/step/unit">(.*?)</form>', preview, re.DOTALL
    ).group(1)
    fields = dict(re.findall(r'name="([a-z]+)" value="([^"]*)"', form))
    assert fields["phase"] == "write" and fields["module"] == "samplepkg.app.main"
    written = run(client, "unit", {k: v for k, v in fields.items() if k != "token"})
    assert (git_repo / "regen" / "units" / "app.main.toml").is_file()
    assert "regen/units/app.main.toml" in written and 'class="badge ok"' in written
    assert "samplepkg.app.main" in load_spec(git_repo).units
    again = {"module": "samplepkg.app.main", "pace": "fast", "phase": "write"}
    assert client.post("/step/unit", again).status == 400  # no longer listed


def test_add_intent_and_add_consumer_append_to_the_record(client, git_repo):
    record = git_repo / UNIT_FILE
    before = record.read_text()
    fields = {
        "unit": "samplepkg.core.calc",
        "scope": "add",
        "invariant": "add(0, x) == x",
        "reason": "zero is the identity",
        "evaluations": "test_add",
        "decisions": "why-add",
    }
    preview = run(client, "add-intent", {**fields, "phase": "preview"})
    assert "[[intent]]" in preview and record.read_text() == before
    run(client, "add-intent", {**fields, "phase": "write"})
    after = record.read_text()
    assert after.startswith(before) and after.count("[[intent]]") == 2
    bad = client.post(
        "/step/add-intent", {**fields, "decisions": "unlisted", "phase": "write"}
    )
    assert bad.status == 400
    missing = run(
        client, "add-intent", {**fields, "evaluations": "test_nope", "phase": "write"}
    )
    assert 'class="badge failed"' in missing and "test_nope" in missing
    (git_repo / "scripts").mkdir()
    (git_repo / "scripts" / "use_it.py").write_text("from samplepkg.core import calc\n")
    consumer = {
        "unit": "samplepkg.core.calc",
        "ref": "scripts/use_it.py",
        "kind": "code",
        "note": "runs add",
    }
    assert "[[consumers]]" in run(
        client, "add-consumer", {**consumer, "phase": "preview"}
    )
    run(client, "add-consumer", {**consumer, "phase": "write"})
    assert "scripts/use_it.py" in record.read_text()
    refused = run(
        client, "add-consumer", {**consumer, "ref": "../outside.py", "phase": "write"}
    )
    assert 'class="badge failed"' in refused
    assert (
        client.post(
            "/step/add-consumer", {**consumer, "kind": "bogus", "phase": "write"}
        ).status
        == 400
    )


def test_add_evidence_previews_then_writes(client, git_repo):
    fields = {
        "unit": "samplepkg.core.calc",
        "intent": "C-1",
        "origin": "a report of a user",
        "statement": "add(2, True) returned 3.",
        "date": "2026-12-01",
        "review_after": "2099-01-01",
    }
    target = git_repo / "regen" / "evidence" / "2026-12-01-calc-c-1.toml"
    preview = run(client, "add-evidence", {**fields, "phase": "preview"})
    assert "add(2, True) returned 3." in preview and not target.exists()
    run(client, "add-evidence", {**fields, "phase": "write"})
    record = load_spec(git_repo).evidence["2026-12-01-calc-c-1"]
    assert (record.intent, record.status) == ("C-1", "observed")
    # an item that the unit does not have is refused by the writer, and nothing is written
    unknown = run(client, "add-evidence", {**fields, "intent": "C-9", "phase": "write"})
    assert 'class="badge failed"' in unknown and "has no intent item" in unknown
    assert sorted(p.name for p in target.parent.iterdir()) == [target.name]


def test_new_decision_previews_then_writes(client, git_repo):
    fields = {
        "id": "why-more",
        "title": "More",
        "driver": "d",
        "decision": "x",
        "approved_by": "me",
        "status": "active",
        "date": "2026-01-02",
        "evidence": "file:src/samplepkg/core/calc.py",
        "alt_option": "a\nb",
        "alt_reason": "ra\nrb",
    }
    target = git_repo / "regen" / "decisions" / "why-more.toml"
    preview = run(client, "add-decision", {**fields, "phase": "preview"})
    assert "title" in preview and not target.exists()
    run(client, "add-decision", {**fields, "phase": "write"})
    assert target.is_file() and "why-more" in load_spec(git_repo).decisions
    odd = client.post(
        "/step/add-decision", {**fields, "alt_reason": "only one", "phase": "preview"}
    )
    assert odd.status == 303
    assert 'class="badge failed"' in client.get(odd.headers["location"]).body
    assert (
        client.post(
            "/step/add-decision", {**fields, "date": "not a date", "phase": "write"}
        ).status
        == 303
    )
    # each refusal names its field: a post without ``phase`` would be refused as
    # "Unknown phase." before any value is read
    for odd_fields, reason in (
        ({"status": "bogus"}, "Status: choose from the list"),
        ({"title": "a" * 30000}, "Title: the text is too long"),
        ({"title": "bell\x07"}, "Title: the text is too long"),
    ):
        reply = client.post(
            "/step/add-decision", {**fields, **odd_fields, "phase": "preview"}
        )
        assert reply.status == 400 and reason in html.unescape(reply.body)


def test_a_writer_does_not_touch_the_source_or_other_records(client, git_repo):
    run(
        client,
        "unit",
        {"module": "samplepkg.app.main", "pace": "fast", "phase": "write"},
    )
    changed = git(git_repo, "status", "--porcelain").splitlines()
    assert sorted(changed) == ["?? regen/ui.toml", "?? regen/units/app.main.toml"]


def test_a_step_run_is_a_job_with_its_inputs(client, git_repo):
    run(client, "deletion-test", {"unit": "samplepkg.core.calc"})
    state = Project.open(git_repo).state_dir / "jobs"
    (job,) = [p for p in state.iterdir()]
    text = (job / "job.toml").read_text()
    assert 'kind = "deletion-test"' in text and "samplepkg.core.calc" in text


def test_a_second_action_at_the_same_time_answers_409(client, git_repo):
    import threading

    srv = client.server
    inside, release = threading.Event(), threading.Event()

    def slow():
        inside.set()
        release.wait(5)
        from babregen_slm.ui.jobs import Outcome

        return Outcome()

    worker = threading.Thread(
        target=lambda: srv.app.store.run("x", "A slow job", {}, slow)
    )
    worker.start()
    assert inside.wait(5)
    reply = client.post("/step/check", {})
    release.set()
    worker.join(5)
    assert reply.status == 409 and "A slow job" in reply.body
    assert client.post("/step/check", {}).status == 303


def test_suggest_previews_then_writes_suggestion_records_only(git_repo, monkeypatch):
    """UISTP-3: the first request sends nothing; the second asks the model once, and
    babregen writes suggestion records, never an intent item."""
    from babregen_slm.lmstudio import ChatReply, LmStudioClient

    asked = []

    def chat(self, model, system, user, **_):
        asked.append(model)
        reply = [{"scope": "add", "invariant": "add(x, 0) == x", "reason": "identity"}]
        return ChatReply(content=json.dumps(reply), model=model, source="lmstudio")

    monkeypatch.setattr(LmStudioClient, "chat", chat)
    generator = studyplan.Generator("plan-model", "ab" * 32, 8192, "qwen4", "off")
    plan = studyplan.StudyPlan(units=(), generator=generator)
    studyplan.write_ui(git_repo, studyplan.UiConfig(study="study", plan=plan))
    record = (git_repo / UNIT_FILE).read_bytes()
    with running(git_repo) as srv:
        client = Client(srv)
        client.login()
        fields = {"unit": "samplepkg.core.calc", "count": "2"}
        preview = run(client, "suggest", {**fields, "phase": "preview"})
        assert "Nothing is sent" in preview and "def add" in preview and not asked
        done = run(client, "suggest", {**fields, "phase": "write"})
        assert asked == ["plan-model"] and "wrote 1 suggestion records" in done
        (made,) = load_spec(git_repo).suggestions.values()
        assert made.status == "suggested" and "model plan-model" in made.origin
        assert (git_repo / UNIT_FILE).read_bytes() == record
        # the person accepts it in the step of the intent item and changes one text
        accept = {
            "unit": "samplepkg.core.calc",
            "suggestion": made.id,
            "reason": "a caller adds an empty batch",
        }
        assert "add(x, 0) == x" in run(
            client, "add-intent", {**accept, "phase": "preview"}
        )
        assert load_spec(git_repo).suggestions[made.id].status == "suggested"
        run(client, "add-intent", {**accept, "phase": "write"})
    spec = load_spec(git_repo)
    item = spec.units["samplepkg.core.calc"].intent[-1]
    assert (item.invariant, item.reason) == (
        "add(x, 0) == x",
        "a caller adds an empty batch",
    )
    assert (spec.suggestions[made.id].status, spec.suggestions[made.id].became) == (
        "accepted",
        item.id,
    )
