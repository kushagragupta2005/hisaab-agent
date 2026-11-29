import http.client
import json
import shutil
import tempfile
import threading
import time
import unittest
from pathlib import Path

from hisaab.sandbox.server import SandboxServer
from hisaab.tools.bank import BankClient, payment_key

ROOT = Path(__file__).resolve().parents[1]


class Kill:
    active = False
    def check(self):
        if self.active:
            raise RuntimeError("kill switch is active")


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        shutil.copytree(ROOT / "fixtures", self.root / "fixtures")
        self.servers = []

    def tearDown(self):
        for server, thread in self.servers:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.temp.cleanup()

    def server(self, **kwargs):
        server = SandboxServer(self.root, self.root / "fixtures/household/ledger.json", 0, **kwargs)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        thread.start()
        self.servers.append((server, thread))
        return server

    def request(self, port, method, path, body=None, key=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Idempotency-Key"] = key
        conn.request(method, path, None if body is None else json.dumps(body), headers)
        response = conn.getresponse()
        data = json.loads(response.read())
        conn.close()
        self.assertEqual(data["money"], "FAKE")
        return response.status, data

    def test_same_key_is_idempotent_and_different_body_conflicts(self):
        server = self.server(cooling=.05)
        port = server.server_port
        body = {"payee_upi": "powercell@fictional", "amount": "2340.00", "currency": "INR", "reference": "bill"}
        first = self.request(port, "POST", "/payments", body, "same")
        second = self.request(port, "POST", "/payments", body, "same")
        self.assertEqual(first[1]["payment"]["id"], second[1]["payment"]["id"])
        self.assertEqual(self.request(port, "POST", "/payments", {**body, "amount": "1.00"}, "same")[0], 409)
        time.sleep(.1)
        payments = self.request(port, "GET", "/statement")[1]["payments"]
        self.assertEqual(len(payments), 1)
        self.assertEqual(payments[0]["status"], "settled")
        self.assertEqual(self.request(port, "POST", f"/payments/{payments[0]['id']}/void")[0], 409)

    def test_dropped_response_retries_same_key_and_settles_once(self):
        server = self.server(cooling=.05, faults="drop_response:1")
        events = []
        client = BankClient(Kill(), events.append, server.server_port, timeout=1)
        payment = client.pay(payee="PowerCell Energy", payee_upi="powercell@fictional", amount="2340.00", currency="INR", due_date="2026-12-15", document_sha256="abc", reference="bill")
        settled = client.verify(payment, timeout=2)
        self.assertEqual(settled["status"], "settled")
        self.assertEqual(len(client.statement()), 1)
        attempts = [e for e in events if e.get("operation") == "payment" and e.get("phase") == "attempt"]
        self.assertEqual(len(attempts), 2)
        self.assertEqual(len({e["idempotency_key"] for e in attempts}), 1)
        self.assertEqual(attempts[0]["idempotency_key"], payment_key("PowerCell Energy", "2340", "2026-12-15", "abc"))

    def test_mail_only_accepts_ledger_recipient(self):
        server = self.server(cooling=0)
        port = server.server_port
        self.assertEqual(self.request(port, "POST", "/mail", {"to": "intruder@example.invalid", "subject": "x", "body": "x"})[0], 403)
        status, sent = self.request(port, "POST", "/mail", {"to": "billing@powercell.example", "subject": "Review", "body": "Fictional"})
        self.assertEqual(status, 201)
        self.assertTrue((self.root / "sandbox/mailboxes/billing@powercell.example" / (sent["id"] + ".eml")).is_file())

    def test_kill_during_cooling_voids_pending_payment(self):
        server = self.server(cooling=3)
        kill = Kill()
        client = BankClient(kill, port=server.server_port, timeout=1)
        payment = client.pay(payee="PowerCell Energy", payee_upi="powercell@fictional", amount="2340.00", currency="INR", due_date="2026-12-15", document_sha256="abc", reference="bill")
        kill.active = True
        with self.assertRaisesRegex(RuntimeError, "kill switch"):
            client.verify(payment, timeout=5)
        payments = self.request(server.server_port, "GET", "/statement")[1]["payments"]
        self.assertEqual([p["status"] for p in payments], ["voided"])
        self.assertEqual(sum(p["status"] == "settled" for p in payments), 0)
