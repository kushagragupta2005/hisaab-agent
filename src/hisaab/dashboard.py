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


PAGE = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")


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
        from .dashboard_snapshot import build_snapshot
        snapshot = build_snapshot(self.root, self.token)
        # This is intentionally just the resolved workspace marker, used by
        # `hisaab demo` to reuse its own loopback dashboard safely.
        snapshot["root"] = str(self.root)
        return snapshot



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
