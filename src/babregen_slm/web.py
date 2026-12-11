"""Lightweight zero-dependency Local Web Cockpit for babregen-slm.

Binds strictly to 127.0.0.1 (loopback only). Serves:
- GET /            : Single-page interactive cockpit (11 stages, preflight, command approval, SLM Coach)
- GET /api/state   : Live workflow stages, next action, command previews + SHA digests, blinding state
- GET /api/preflight : Live invariant guard check results
- POST /api/ask    : Ask the local SLM Coach (blinding-enforced, offline KB fallback)
- POST /api/execute : Execute a command ONLY when `digest` matches the exact previewed CommandSpec
"""

from __future__ import annotations

import html
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from babregen_slm.authoring import (
    SchemaValidationError,
    SlmAuthor,
    critique_vague_invariant,
    inspect_unit_ast,
    render_intent_toml,
)
from babregen_slm.blinding import BlindingFirewall
from babregen_slm.coach import SlmCoach
from babregen_slm.executor import ApprovalError, ApprovalExecutor
from babregen_slm.invariants import InvariantGuard
from babregen_slm.lmstudio import LmStudioClient
from babregen_slm.plan import load_study_plan
from babregen_slm.session import SessionStore
from babregen_slm.workflow import WorkflowEngine, command_uses_lmstudio

_HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>babregen-slm Cockpit</title>
<style>
  :root {
    --bg: #0f172a; --panel: #1e293b; --border: #334155;
    --text: #f1f5f9; --muted: #94a3b8; --accent: #38bdf8;
    --ok: #22c55e; --warn: #f59e0b; --fail: #ef4444; --blind: #a855f7;
  }
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
         background: var(--bg); color: var(--text); line-height: 1.5; }
  header { padding: 14px 20px; border-bottom: 1px solid var(--border);
           display: flex; justify-content: space-between; align-items: center; background: #0b1220; }
  header h1 { margin: 0; font-size: 1.15rem; font-weight: 600; }
  .badge { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 0.78rem; font-weight: 600; }
  .badge.ok { background: rgba(34,197,94,.18); color: var(--ok); }
  .badge.warn { background: rgba(245,158,11,.18); color: var(--warn); }
  .badge.fail { background: rgba(239,68,68,.18); color: var(--fail); }
  .badge.blind { background: rgba(168,85,247,.22); color: #d8b4fe; }
  .layout { display: grid; grid-template-columns: 280px 1fr 360px; gap: 16px; padding: 16px; min-height: calc(100vh - 58px); }
  @media (max-width: 1080px) { .layout { grid-template-columns: 1fr; } }
  .card { background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
  .card h2 { margin: 0 0 10px; font-size: 0.95rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); }
  .stage-item { padding: 8px 10px; border-radius: 8px; margin-bottom: 6px; border: 1px solid transparent; }
  .stage-item.current { border-color: var(--accent); background: rgba(56,189,248,.10); }
  .stage-item.done { opacity: 0.78; }
  .stage-item.blocked { border-color: var(--fail); background: rgba(239,68,68,.12); }
  .stage-title { font-size: 0.9rem; font-weight: 600; }
  .stage-detail { font-size: 0.78rem; color: var(--muted); }
  .cmd-box { background: #0b1220; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; margin: 10px 0; }
  .cmd-box code { display: block; white-space: pre-wrap; word-break: break-all; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.82rem; color: #bae6fd; margin: 6px 0; }
  .cmd-meta { font-size: 0.76rem; color: var(--muted); display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  button { background: var(--accent); color: #0b1220; border: none; border-radius: 6px; padding: 7px 12px; font-weight: 600; cursor: pointer; font-size: 0.84rem; }
  button:hover { filter: brightness(1.08); }
  button.secondary { background: #334155; color: var(--text); }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 8px; }
  .chip { background: #0b1220; color: #cbd5e1; border: 1px solid var(--border); border-radius: 999px; padding: 4px 9px; font-size: 0.74rem; font-weight: 500; cursor: pointer; }
  .chip:hover { border-color: var(--accent); color: var(--text); }
  .check-row { font-size: 0.82rem; padding: 5px 0; border-bottom: 1px solid rgba(148,163,184,.12); }
  .chat-log { height: 340px; overflow-y: auto; background: #0b1220; border: 1px solid var(--border); border-radius: 8px; padding: 10px; font-size: 0.85rem; margin-bottom: 10px; }
  .msg { margin-bottom: 10px; white-space: pre-wrap; }
  .msg.user { color: #bae6fd; }
  .msg.coach { color: #e2e8f0; border-left: 3px solid var(--accent); padding-left: 8px; }
  textarea { width: 100%; background: #0b1220; color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 8px; font-family: inherit; resize: vertical; }
  pre.out { background: #0b1220; border: 1px solid var(--border); border-radius: 8px; padding: 10px; font-size: 0.78rem; max-height: 220px; overflow: auto; white-space: pre-wrap; }
</style>
</head>
<body>
<header>
  <h1>babregen-slm &middot; Local SLM-Guided Study Cockpit</h1>
  <div id="header-badges"></div>
</header>
<div class="layout">
  <section class="card">
    <h2>11 Study Stages</h2>
    <div id="stages">Loading...</div>
  </section>
  <main style="display:flex; flex-direction:column; gap:16px;">
    <section class="card">
      <h2>Next Deterministic Action</h2>
      <div id="action-panel">Loading...</div>
      <div id="exec-output"></div>
    </section>
    <section class="card">
      <h2>Preflight &amp; Invariant Guards</h2>
      <div id="preflight">Loading...</div>
    </section>
  </main>
  <aside class="card">
    <h2>Local SLM Coach (Read-Only)</h2>
    <div style="font-size:0.78rem; color:var(--muted); margin-bottom:8px;">
      Loopback-only LM Studio coach with deterministic offline fallback. Never executes commands or reads <code>gate/sealed/</code>.
    </div>
    <div class="chat-log" id="chat-log"></div>
    <div class="chips">
      <button type="button" class="chip" onclick="quickAsk('Explain the current stage and what happens next.')">Explain this stage</button>
      <button type="button" class="chip" onclick="quickAsk('Why am I blocked and how do I fix it?')">Why am I blocked?</button>
      <button type="button" class="chip" onclick="quickAsk('Explain how Stage 9 mutation-gate blinding works.')">Explain gate blinding</button>
      <button type="button" class="chip" onclick="quickAsk('How can I safely pause and resume Stage 7 runs?')">Resume runs</button>
    </div>
    <textarea id="chat-input" rows="3" placeholder="Ask about the current stage, an error (e.g. COMPACT06), or a concept..."></textarea>
    <div style="display:flex; gap:8px; margin-top:8px;">
      <button onclick="sendQuestion()">Ask Coach</button>
      <button class="secondary" onclick="refreshAll()">Refresh State</button>
    </div>
    <hr style="border:none; border-top:1px solid var(--border); margin:14px 0;" />
    <h2>Intent Authoring Assistant</h2>
    <div style="font-size:0.76rem; color:var(--muted); margin-bottom:6px;">
      Draft validated <code>[[intent]]</code> TOML for <code>regen/units/&lt;unit&gt;.toml</code> (advisory preview only; never auto-writes).
    </div>
    <input id="intent-unit" placeholder="Unit stem (e.g. fibonacci)" style="width:100%; margin-bottom:6px; background:#0b1220; color:var(--text); border:1px solid var(--border); border-radius:6px; padding:6px 8px;" />
    <textarea id="intent-goal" rows="2" placeholder="Describe what this unit must guarantee after deletion & rebuild..."></textarea>
    <div style="display:flex; gap:8px; margin-top:6px;">
      <button type="button" onclick="draftIntent()">Suggest [[intent]] Draft</button>
    </div>
    <div id="intent-output" style="margin-top:8px;"></div>
  </aside>
</div>
<script>
let latestCommands = [];
let latestDryRun = true;

async function refreshAll() {
  try {
    const stateRes = await fetch('/api/state');
    const state = await stateRes.json();
    latestCommands = state.next_action.commands || [];
    latestDryRun = Boolean(state.dry_run);

    const badges = [];
    if (state.dry_run) badges.push('<span class="badge warn">DRY-RUN MODE</span>');
    else badges.push('<span class="badge fail">LIVE MODE</span>');
    if (!state.session_exists) badges.push('<span class="badge warn">DEFAULTS (run init)</span>');
    if (state.blinded) badges.push('<span class="badge blind">GATE BLINDED (sealed/ locked)</span>');
    badges.push('<span class="badge ok">Plan: ' + esc(state.plan_source_label) + '</span>');
    badges.push('<span class="badge ok">Model: ' + esc(state.model) + '</span>');
    document.getElementById('header-badges').innerHTML = badges.join(' ');

    document.getElementById('stages').innerHTML = state.stages.map(s => `
      <div class="stage-item ${s.status}">
        <div class="stage-title">${s.number}. ${esc(s.title)} <span class="badge ${badgeFor(s.status)}">${s.status}</span></div>
        <div class="stage-detail">[${esc(s.role)}] ${esc(s.detail)}</div>
      </div>
    `).join('');

    const a = state.next_action;
    let html = `<h3 style="margin:4px 0 6px;">Stage ${a.stage_number}: ${esc(a.title)}</h3>`;
    html += `<p style="margin:0 0 10px; color:var(--muted); font-size:0.88rem;">${esc(a.explanation)}</p>`;
    if (a.blockers.length) {
      html += `<div class="badge fail" style="margin-bottom:8px;">BLOCKED</div><ul>` +
        a.blockers.map(b => `<li style="color:#fca5a5; font-size:0.86rem;">${esc(b)}</li>`).join('') + `</ul>`;
    }
    if (a.commands.length) {
      html += a.commands.map((c, idx) => `
        <div class="cmd-box">
          <div class="cmd-meta">
            <strong>${esc(c.description)}</strong>
            <span>digest: <code>${esc(c.short_digest)}</code></span>
          </div>
          <code>${esc(c.display)}</code>
          <button onclick="runCmdByIndex(${idx})">${state.dry_run ? 'Preview (Dry-Run)' : (c.mutates_state ? 'Approve &amp; Run' : 'Run Read-Only')}</button>
        </div>
      `).join('');
    }
    document.getElementById('action-panel').innerHTML = html;
  } catch (err) {
    document.getElementById('stages').innerHTML = '<pre class="out">Error loading state: ' + esc(err) + '</pre>';
    document.getElementById('action-panel').innerHTML = '<pre class="out">Error loading action: ' + esc(err) + '</pre>';
  }

  try {
    const preRes = await fetch('/api/preflight');
    const pre = await preRes.json();
    document.getElementById('preflight').innerHTML = pre.checks.map(c => `
      <div class="check-row">
        <span class="badge ${c.status}">${c.status.toUpperCase()}</span>
        <strong>${esc(c.check_id)}</strong>: ${esc(c.summary)}
        ${c.remediation ? `<div style="color:var(--muted); margin-top:2px;">Fix: ${esc(c.remediation)}</div>` : ''}
      </div>
    `).join('');
  } catch (err) {
    document.getElementById('preflight').innerHTML = '<pre class="out">Error loading preflight: ' + esc(err) + '</pre>';
  }
}

async function runCmdByIndex(idx) {
  const cmd = latestCommands[idx];
  if (!cmd) return;
  if (cmd.mutates_state && !latestDryRun) {
    const ok = window.confirm(
      `Approve LIVE state-changing execution?\n\nAction: ${cmd.description}\nDigest: ${cmd.short_digest}`
    );
    if (!ok) return;
  }
  const out = document.getElementById('exec-output');
  out.innerHTML = '<pre class="out">Running...</pre>';
  const res = await fetch('/api/execute', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({digest: cmd.digest})
  });
  const data = await res.json();
  out.innerHTML = '<pre class="out">' + esc(JSON.stringify(data, null, 2)) + '</pre>';
  refreshAll();
}

function quickAsk(promptText) {
  document.getElementById('chat-input').value = promptText;
  sendQuestion();
}

async function draftIntent() {
  const unit = document.getElementById('intent-unit').value.trim();
  const goal = document.getElementById('intent-goal').value.trim();
  const out = document.getElementById('intent-output');
  if (!unit || !goal) {
    out.innerHTML = '<pre class="out">Enter both unit stem and intent goal.</pre>';
    return;
  }
  out.innerHTML = '<pre class="out">Drafting validated [[intent]] TOML...</pre>';
  const res = await fetch('/api/draft-intent', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({unit, goal})
  });
  const data = await res.json();
  if (data.error) {
    out.innerHTML = '<pre class="out">' + esc(data.error) + '</pre>';
    return;
  }
  let text = `# Source: ${data.source} / ${data.model}\n\n${data.toml}`;
  if (data.critiques && Object.keys(data.critiques).length) {
    text += '\n# Authoring critiques:\n';
    for (const [id, list] of Object.entries(data.critiques)) {
      text += `# - ${id}: ${list.join(' ')}\n`;
    }
  }
  out.innerHTML = '<pre class="out">' + esc(text) + '</pre>';
}

async function sendQuestion() {
  const input = document.getElementById('chat-input');
  const q = input.value.trim();
  if (!q) return;
  input.value = '';
  appendMsg('user', 'You: ' + q);
  const res = await fetch('/api/ask', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({question: q})
  });
  const data = await res.json();
  appendMsg('coach', `Coach (${data.source}/${data.model}):\n${data.content}`);
}

function appendMsg(cls, text) {
  const log = document.getElementById('chat-log');
  const div = document.createElement('div');
  div.className = 'msg ' + cls;
  div.textContent = text;
  log.appendChild(div);
  log.scrollTop = log.scrollHeight;
}

function badgeFor(status) {
  if (status === 'done') return 'ok';
  if (status === 'blocked') return 'fail';
  return 'warn';
}

function esc(s) {
  return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

refreshAll();
</script>
</body>
</html>
"""


class CockpitApp:
    """Testable application controller backing the HTTP handlers."""

    def __init__(
        self,
        store: SessionStore,
        *,
        dry_run: bool = True,
        mock_slm: bool = False,
    ) -> None:
        self.store = store
        self.dry_run = dry_run
        self.mock_slm = mock_slm
        audit_path = store.path.parent / "audit.jsonl"
        self.executor = ApprovalExecutor(audit_path, dry_run=dry_run)
        self._client: LmStudioClient | None = None

    def _get_client(self, endpoint: str) -> LmStudioClient:
        normalized = endpoint.rstrip("/")
        if self._client is None or self._client.endpoint != normalized:
            self._client = LmStudioClient(endpoint, mock=self.mock_slm)
        return self._client

    def _components(self) -> tuple[Any, WorkflowEngine, BlindingFirewall, LmStudioClient, SlmCoach]:
        session = self.store.load()
        engine = WorkflowEngine(session)
        firewall = BlindingFirewall(session.gate_path)
        client = self._get_client(session.model.endpoint)
        coach = SlmCoach(session, client, firewall)
        return session, engine, firewall, client, coach

    def state_payload(self) -> dict[str, Any]:
        session, engine, firewall, _client, _coach = self._components()
        stages = engine.stages()
        action = engine.next_action()
        plan = load_study_plan(session)
        return {
            "session_exists": self.store.exists(),
            "session_path": str(self.store.path),
            "plan_source": str(plan.source_path) if plan.source_path else "",
            "plan_source_label": plan.source_path.name if plan.source_path else "default",
            "project_root": str(session.root_path),
            "model": session.model.generator,
            "dry_run": self.dry_run,
            "blinded": firewall.is_gate_blinded(),
            "stages": [
                {
                    "number": s.number,
                    "stage_id": s.stage_id,
                    "title": s.title,
                    "status": s.status,
                    "detail": s.detail,
                    "role": s.role,
                }
                for s in stages
            ],
            "next_action": {
                "stage_number": action.stage_number,
                "stage_id": action.stage_id,
                "title": action.title,
                "role": action.role,
                "explanation": action.explanation,
                "blockers": list(action.blockers),
                "human_browser_step": action.human_browser_step,
                "blinded": action.blinded,
                "commands": [
                    {
                        "description": c.description,
                        "display": c.display,
                        "cwd": str(c.cwd),
                        "digest": c.digest,
                        "short_digest": c.short_digest,
                        "mutates_state": c.mutates_state,
                    }
                    for c in action.commands
                ],
            },
        }

    def preflight_payload(self) -> dict[str, Any]:
        session, _engine, _fw, client, _coach = self._components()
        guard = InvariantGuard(session, lm_client=client)
        checks = guard.run_all()
        return {
            "checks": [
                {
                    "check_id": c.check_id,
                    "status": c.status,
                    "summary": c.summary,
                    "remediation": c.remediation,
                }
                for c in checks
            ]
        }

    def ask_payload(self, question: str) -> dict[str, Any]:
        _session, engine, _fw, _client, coach = self._components()
        reply = coach.ask(question, engine.next_action(), engine.stages())
        return {
            "content": reply.content,
            "model": reply.model,
            "source": reply.source,
        }

    def draft_intent_payload(
        self, unit: str, goal: str, notes: str = ""
    ) -> tuple[int, dict[str, Any]]:
        session, _engine, firewall, client, _coach = self._components()
        author = SlmAuthor(session, client, firewall)
        inspection = inspect_unit_ast(session.root_path, unit, firewall=firewall)
        try:
            items, source, model = author.suggest_intent_items(
                unit, goal, inspection=inspection, extra_notes=notes
            )
            toml_text = render_intent_toml(items, existing_ids=inspection.existing_intent_ids)
        except PermissionError as exc:
            return HTTPStatus.FORBIDDEN, {"error": str(exc)}
        except SchemaValidationError as exc:
            return HTTPStatus.BAD_REQUEST, {"error": str(exc)}
        critiques = {
            it.id: critique_vague_invariant(it.invariant)
            for it in items
            if critique_vague_invariant(it.invariant)
        }
        return HTTPStatus.OK, {
            "unit": unit,
            "source": source,
            "model": model,
            "public_signatures": list(inspection.public_signatures),
            "items": [
                {
                    "id": it.id,
                    "scope": it.scope,
                    "invariant": it.invariant,
                    "reason": it.reason,
                    "evaluations": list(it.evaluations),
                }
                for it in items
            ],
            "critiques": critiques,
            "toml": toml_text,
        }

    def execute_payload(self, digest: str) -> tuple[int, dict[str, Any]]:
        _session, engine, _fw, client, _coach = self._components()
        action = engine.next_action()
        if action.blockers:
            return HTTPStatus.CONFLICT, {
                "error": "Stage has unresolved blockers",
                "blockers": list(action.blockers),
            }
        target = next((c for c in action.commands if c.digest == digest), None)
        if target is None:
            return HTTPStatus.BAD_REQUEST, {
                "error": "No command in the current next action matches the supplied digest."
            }
        uses_lms = command_uses_lmstudio(target) and not self.dry_run
        if uses_lms:
            client.set_generator_active(True)
        try:
            res = self.executor.execute(
                target, approved_digest=digest, stage_id=action.stage_id
            )
        except ApprovalError as exc:
            return HTTPStatus.FORBIDDEN, {"error": str(exc)}
        finally:
            if uses_lms:
                client.set_generator_active(False)
        return HTTPStatus.OK, {
            "ok": res.ok,
            "executed": res.executed,
            "dry_run": res.dry_run,
            "returncode": res.returncode,
            "stdout": res.stdout,
            "stderr": res.stderr,
            "duration_seconds": res.duration_seconds,
        }


def make_server(
    app: CockpitApp,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> ThreadingHTTPServer:
    """Create a loopback-only ThreadingHTTPServer for the CockpitApp."""
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(f"Cockpit server must bind to loopback only, got {host!r}")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return  # Keep terminal clean

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/":
                body = _HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/api/state":
                self._send_json(HTTPStatus.OK, app.state_payload())
                return
            if self.path == "/api/preflight":
                self._send_json(HTTPStatus.OK, app.preflight_payload())
                return
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": f"Not found: {html.escape(self.path)}"},
            )

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(min(length, 65536)).decode("utf-8", errors="replace")
            try:
                body = json.loads(raw) if raw else {}
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body"})
                return

            if self.path == "/api/ask":
                question = str(body.get("question", "")).strip()
                if not question:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty question"})
                    return
                self._send_json(HTTPStatus.OK, app.ask_payload(question))
                return
            if self.path == "/api/draft-intent":
                unit = str(body.get("unit", "")).strip()
                goal = str(body.get("goal", "")).strip()
                notes = str(body.get("notes", "")).strip()
                if not unit or not goal:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "Both 'unit' and 'goal' are required."},
                    )
                    return
                status, payload = app.draft_intent_payload(unit, goal, notes)
                self._send_json(status, payload)
                return
            if self.path == "/api/execute":
                digest = str(body.get("digest", "")).strip()
                status, payload = app.execute_payload(digest)
                self._send_json(status, payload)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown POST endpoint"})

    return ThreadingHTTPServer((host, port), Handler)
