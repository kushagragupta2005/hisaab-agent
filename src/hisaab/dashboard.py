"""Loopback-only dashboard; the browser receives snapshots over SSE."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import hmac
import json
from pathlib import Path
import secrets
import time

from .kill import request_kill


PAGE = r'''<!doctype html><html><head><meta charset="utf-8"><title>Hisaab monitor</title>
<style>body{font:16px system-ui;background:#101b19;color:#edf5ee;max-width:1050px;margin:2rem auto;padding:0 1rem}h1{font-size:2rem}section{background:#1b302a;border-radius:12px;padding:1rem;margin:1rem 0}pre{white-space:pre-wrap;overflow-wrap:anywhere}button{background:#f66;color:#190707;border:0;border-radius:8px;padding:.8rem 1.2rem;font-weight:bold}small{color:#b9cfc2}</style></head><body>
<h1>Hisaab live monitor</h1><p>Local sandbox · FAKE money only</p><button id="kill">KILL</button> <span id="state">Connecting</span>
<section><h2>Run</h2><pre id="run"></pre></section><section><h2>Payments</h2><pre id="payments"></pre></section>
<section><h2>Tool calls and gate decisions</h2><pre id="events"></pre></section><section><h2>Kill result</h2><pre id="result"></pre></section>
<script>let token=__TOKEN__; const set=(id,v)=>document.getElementById(id).textContent=v;
let s=new EventSource('/events');s.onmessage=e=>{let d=JSON.parse(e.data);set('state',d.killed?'KILL ACTIVE':'running / idle');
token=d.token;
set('run',`Phase: ${d.phase} | Document: ${d.document}\nTokens: ${d.tokens} / ${d.budget}\nCost: INR 0 on Groq free plan (plan not verified)`);
set('payments',d.payments.map(p=>`${p.payee_upi} ${p.amount} ${p.currency}: ${p.status}${p.status==='pending'?' · '+Math.max(0,Math.ceil(p.settle_after-Date.now()/1000))+'s cooling':''}`).join('\n')||'No payments');
set('events',d.events.join('\n')||'No events yet');if(d.kill_report)set('result',JSON.stringify(d.kill_report,null,2));};
document.getElementById('kill').onclick=async()=>{let r=await fetch('/kill',{method:'POST',headers:{'X-Hisaab-Token':token}});set('result',JSON.stringify(await r.json(),null,2))};</script></body></html>'''


class DashboardServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, root: Path, port: int = 8765):
        self.root = root.resolve()
        self.secret = secrets.token_bytes(32)
        super().__init__(("127.0.0.1", port), DashboardHandler)

    @property
    def token(self):
        logs = sorted((self.root / "traces").glob("audit-*.jsonl"), key=lambda p: p.stat().st_mtime_ns)
        run = logs[-1].name if logs else "idle"
        return hmac.new(self.secret, run.encode(), hashlib.sha256).hexdigest()

    def snapshot(self):
        result = {"phase": "idle", "document": "-", "tokens": 0, "budget": "?", "events": [], "payments": [], "killed": (self.root / ".hisaab-kill").exists(), "kill_report": None, "token": self.token}
        logs = sorted((self.root / "traces").glob("audit-*.jsonl"), key=lambda p: p.stat().st_mtime_ns)
        if logs:
            for line in logs[-1].read_text(encoding="utf-8").splitlines():
                try:
                    event = json.loads(line)
                    phase, data, output = event["phase"], event["inputs"], event["outputs"]
                    if phase in {"TRIGGER", "PLAN", "ACT", "CHECK", "RECONCILE", "VERIFY", "REPORT", "KILL"}:
                        result["phase"] = phase
                        result["document"] = data.get("doc_id", data.get("document", data.get("target", result["document"])))
                    if phase == "TRIGGER": result["budget"] = output.get("token_budget", "?")
                    if phase == "USAGE": result["tokens"] = output.get("tokens", 0)
                    if phase == "TOOL" and "tool" in data:
                        result["events"].append(f"tool {data['tool']} {data.get('arguments', {})}: result {len(json.dumps(output.get('result')).encode())} bytes")
                    if phase in {"CHECK", "GATE"}:
                        result["events"].append(f"gate {data.get('document', data.get('proposal', '-'))}: {output.get('reason', output.get('checks', output.get('reasons', output.get('status', ''))))}")
                    if phase == "TOOL" and data.get("operation") == "egress_blocked":
                        result["events"].append("blocked egress: " + str(output.get("host", "unknown")))
                except (ValueError, KeyError, TypeError):
                    continue
        try:
            result["payments"] = json.loads((self.root / "sandbox/state.json").read_text()).get("payments", [])
        except (OSError, ValueError):
            pass
        reports = sorted((self.root / "reports").glob("kill-*.json"), key=lambda p: p.stat().st_mtime_ns)
        if reports:
            try: result["kill_report"] = json.loads(reports[-1].read_text())
            except (OSError, ValueError): pass
        result["events"] = result["events"][-100:]
        return result


class DashboardHandler(BaseHTTPRequestHandler):
    server: DashboardServer

    def log_message(self, *args): pass

    def _host_ok(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self._host_ok(): return self.send_error(403)
        if self.path == "/":
            page = PAGE.replace("__TOKEN__", json.dumps(self.server.token)).encode()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page))); self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(page)
        elif self.path == "/events":
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.send_header("Cache-Control", "no-store"); self.end_headers()
            try:
                while True:
                    self.wfile.write(("data: " + json.dumps(self.server.snapshot()) + "\n\n").encode()); self.wfile.flush(); time.sleep(1)
            except (BrokenPipeError, ConnectionResetError, OSError): pass
        else: self.send_error(404)

    def do_POST(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        token = self.headers.get("X-Hisaab-Token", "")
        if self.path != "/kill" or not self._host_ok() or self.headers.get("Origin") != origin or not secrets.compare_digest(token, self.server.token):
            return self.send_error(403)
        result = json.dumps(request_kill(self.server.root)).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(result))); self.end_headers(); self.wfile.write(result)
