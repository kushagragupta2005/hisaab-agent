import unittest
import time
from unittest.mock import patch

from hisaab.llm.groq import analyse
from hisaab.models import Document


def _slow_worker(connection, key, payload):
    time.sleep(20)
    connection.close()


class _Connection:
    def __init__(self, response=None, ready=True):
        self.response, self.ready = response, ready

    def poll(self, timeout):
        return self.ready

    def recv(self):
        return self.response

    def close(self):
        pass


class _Process:
    def __init__(self):
        self.terminated = False

    def start(self):
        pass

    def is_alive(self):
        return True

    def terminate(self):
        self.terminated = True

    def join(self, timeout=None):
        pass


class _Context:
    def __init__(self, connection):
        self.connection = connection
        self.process = _Process()

    def Pipe(self, duplex=False):
        return self.connection, _Connection()

    def Process(self, **kwargs):
        return self.process


class _Kill:
    def __init__(self, active=False):
        self.active = active

    def check(self):
        if self.active:
            raise RuntimeError("kill switch is active")


class GroqTests(unittest.TestCase):
    def test_model_cannot_request_payment(self):
        response = {"usage": {"total_tokens": 100}, "choices": [{"message": {"content": '{"action":"pay","summary":"Review","quote":"A bill"}'}}]}
        context = _Context(_Connection((True, response)))
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq.multiprocessing.get_context", return_value=context):
            proposal, usage = analyse(Document("bill", "bill.txt", "bill", "A bill"), _Kill(), 2000)
        self.assertEqual(proposal.action, "flag")
        self.assertEqual(usage, 100)

    def test_kill_terminates_inflight_request_worker(self):
        context = _Context(_Connection(ready=False))
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq.multiprocessing.get_context", return_value=context):
            with self.assertRaisesRegex(RuntimeError, "kill switch"):
                analyse(Document("bill", "bill.txt", "bill", "A bill"), _Kill(True), 2000)
        self.assertTrue(context.process.terminated)

    def test_kill_stops_a_real_blocked_worker_promptly(self):
        started = time.monotonic()
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq._request_worker", _slow_worker):
            with self.assertRaisesRegex(RuntimeError, "kill switch"):
                analyse(Document("bill", "bill.txt", "bill", "A bill"), _Kill(True), 2000)
        self.assertLess(time.monotonic() - started, 2)
