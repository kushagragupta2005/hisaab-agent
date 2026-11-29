import unittest
import time
import tempfile
import io
import os
import threading
import subprocess
import sys
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

from hisaab.llm.groq import analyse, _request_worker, _call_with_reliability, GroqRequestError
from hisaab.models import Document


def _slow_worker(connection, key, payload):
    time.sleep(20)
    connection.close()


def _local_http_worker(connection, key, payload):
    """Use the real HTTP worker against a loopback endpoint in this test only."""
    import hisaab.llm.groq as groq
    groq.ENDPOINT = os.environ["HISAAB_TEST_ENDPOINT"]
    groq._request_worker(connection, key, payload)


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
        self.payload = kwargs["args"][2]
        return self.process


class _Kill:
    def __init__(self, active=False):
        self.active = active

    def check(self):
        if self.active:
            raise RuntimeError("kill switch is active")


class GroqTests(unittest.TestCase):
    def setUp(self):
        interval = patch("hisaab.llm.groq.MIN_REQUEST_INTERVAL_SECONDS", 0)
        interval.start()
        self.addCleanup(interval.stop)

    def test_call_prompt_asks_for_summary_without_digits(self):
        response = {"usage": {"total_tokens": 100}, "choices": [{"message": {"content": '{"proposals":[{"action":"flag","reason":"Review","citations":[{"doc_id":"call","quote":"A call"}]}]}'}}]}
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq._call_provider", return_value=response) as call:
            analyse(Document("call", "call.txt", "call", "A call"), _Kill(), 6000)
        self.assertIn("avoid digits", call.call_args.args[1]["messages"][0]["content"])

    def test_worker_identifies_application_and_reports_http_status_safely(self):
        class Sink:
            sent = None
            def send(self, value):
                self.sent = value
            def close(self):
                pass

        class Opener:
            def open(self, request, timeout):
                self.user_agent = request.get_header("User-agent")
                raise HTTPError(request.full_url, 403, "private details", {}, None)

        sink, opener = Sink(), Opener()
        with patch("hisaab.llm.groq.urllib.request.build_opener", return_value=opener):
            _request_worker(sink, "test-key-value", {})
        self.assertEqual(opener.user_agent, "Hisaab-Agent/0.1")
        self.assertEqual(sink.sent, (False, {"code": "unavailable", "type": "unavailable", "schema_failure": False}))

    def test_provider_error_only_exposes_code_and_type(self):
        class Sink:
            sent = None
            def send(self, value):
                self.sent = value
            def close(self):
                pass
        class Opener:
            def open(self, request, timeout):
                body = b'{"error":{"code":"json_validate_failed","type":"invalid_request_error","message":"private message","failed_generation":"private request"}}'
                raise HTTPError(request.full_url, 400, "private HTTP message", {}, io.BytesIO(body))
        sink = Sink()
        with patch("hisaab.llm.groq.urllib.request.build_opener", return_value=Opener()):
            _request_worker(sink, "test-key-value", {})
        self.assertEqual(sink.sent, (False, {"code": "json_validate_failed", "type": "invalid_request_error", "schema_failure": True}))
        self.assertNotIn("private", repr(sink.sent))

    def test_schema_failure_retries_once_with_3000_token_allowance(self):
        response = {"usage": {"total_tokens": 100}, "choices": [{"message": {"content": '{"proposals":[{"action":"flag","reason":"Review","citations":[{"doc_id":"bill","quote":"A bill"}]}]}'}}]}
        failure = GroqRequestError("json_validate_failed", "invalid_request_error", True)
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq._call_provider", side_effect=[failure, response]) as call, self.assertLogs("hisaab.llm.groq", level="WARNING") as logs:
            proposals, usage = analyse(Document("bill", "bill.txt", "bill", "A bill"), _Kill(), 6000)
        self.assertEqual(call.call_count, 2)
        self.assertEqual(call.call_args.args[1]["max_completion_tokens"], 3000)
        self.assertEqual((len(proposals), usage), (1, 100))
        self.assertIn("error.code=json_validate_failed error.type=invalid_request_error", logs.output[0])

    def test_non_schema_provider_failure_does_not_retry(self):
        failure = GroqRequestError("rate_limit_exceeded", "rate_limit_error", False)
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq._call_provider", side_effect=failure) as call, self.assertLogs("hisaab.llm.groq", level="WARNING"):
            with self.assertRaises(GroqRequestError):
                analyse(Document("bill", "bill.txt", "bill", "A bill"), _Kill(), 6000)
        self.assertEqual(call.call_count, 1)

    def test_rate_limit_honours_retry_after_at_most_twice(self):
        response = {"usage": {"total_tokens": 10}, "choices": []}
        rate_limit = GroqRequestError("rate_limit_exceeded", "rate_limit_error", False, status=429, retry_after=.01)
        with patch("hisaab.llm.groq._call_provider", side_effect=[rate_limit, rate_limit, response]) as call, patch("hisaab.llm.groq.time.sleep") as sleep:
            self.assertEqual(_call_with_reliability("key", {"max_completion_tokens": 20}, _Kill(), None), response)
        self.assertEqual(call.call_count, 3)
        self.assertEqual([args.args[0] for args in sleep.call_args_list], [.01, .01])

    def test_budget_is_shared_across_processes(self):
        with tempfile.TemporaryDirectory() as folder:
            code = ('from pathlib import Path; from hisaab.llm.groq import _budget_reservation; '
                    'p=Path(__import__("sys").argv[1]); '
                    'c=_budget_reservation(p,{"max_completion_tokens":100}); '
                    'settle=c.__enter__(); settle(17); c.__exit__(None,None,None)')
            processes = [subprocess.Popen([sys.executable, "-c", code, folder]) for _ in range(2)]
            self.assertEqual([p.wait(timeout=10) for p in processes], [0, 0])
            self.assertEqual(json.loads((Path(folder) / "budget.json").read_text())["tokens"], 34)

    def test_daily_quota_response_stops_without_retry(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_POST(self):
                self.server.calls += 1
                body = b'{"error":{"code":"rate_limit_exceeded","type":"rate_limit_error","message":"Daily token limit reached"}}'
                self.send_response(429); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.calls = 0
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            env = {"GROQ_API_KEY": "test-key-value", "HISAAB_TEST_ENDPOINT": f"http://127.0.0.1:{server.server_port}/"}
            with patch.dict(os.environ, env), patch("hisaab.llm.groq._request_worker", _local_http_worker):
                with self.assertRaisesRegex(RuntimeError, "daily limit reached"):
                    analyse(Document("bill", "bill.txt", "bill", "A bill"), _Kill(), 6000)
            self.assertEqual(server.calls, 1)
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_server_error_retries_once_then_returns_control_to_rules(self):
        failure = GroqRequestError("unavailable", "server_error", False, status=503)
        with patch("hisaab.llm.groq._call_provider", side_effect=[failure, failure]) as call, patch("hisaab.llm.groq.time.sleep"):
            with self.assertRaises(GroqRequestError):
                _call_with_reliability("key", {"max_completion_tokens": 20}, _Kill(), None)
        self.assertEqual(call.call_count, 2)

    def test_tool_use_failed_retries_then_calls_structured_planning_against_fake_http(self):
        import json
        from hisaab.llm.tools import ToolSession
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.server.requests.append(payload)
                if len(self.server.requests) <= 2:
                    code, data = 400, {"error": {"code": "tool_use_failed", "type": "invalid_request_error", "message": "private"}}
                else:
                    code, data = 200, {"usage": {"total_tokens": 100}, "choices": [{"message": {"content": json.dumps({"proposals": [{"action": "flag", "reason": "Review", "citations": [{"doc_id": "bill", "quote": "A bill"}]}]})}}]}
                body = json.dumps(data).encode()
                self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.requests = []
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True); thread.start()
        events = []
        kill = _Kill(); kill.audit = events.append
        try:
            env = {"GROQ_API_KEY": "test-key-value", "HISAAB_TEST_ENDPOINT": f"http://127.0.0.1:{server.server_port}/"}
            with patch.dict(os.environ, env), patch("hisaab.llm.groq._request_worker", _local_http_worker):
                proposals, _ = analyse(Document("bill", "bill.txt", "bill", "A bill"), kill, 6000, tool_session=ToolSession({}, []))
            self.assertEqual([p.action for p in proposals], ["flag"])
            self.assertEqual(len(server.requests), 3)
            self.assertIn("tools", server.requests[0]); self.assertIn("tools", server.requests[1])
            self.assertIn("response_format", server.requests[2]); self.assertNotIn("tools", server.requests[2])
            self.assertEqual([e["status"] for e in events if e.get("operation") == "tool_phase_retry"], ["retrying", "skipping tools"])
        finally:
            server.shutdown(); server.server_close(); thread.join()

    def test_model_cannot_request_payment(self):
        response = {"usage": {"total_tokens": 100}, "choices": [{"message": {"content": '{"proposals":[{"action":"pay","reason":"Pay","citations":[]},{"action":"flag","reason":"Review","citations":[{"doc_id":"bill","quote":"A bill"}]}]}'}}]}
        context = _Context(_Connection((True, response)))
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq.multiprocessing.get_context", return_value=context):
            proposals, usage = analyse(Document("bill", "bill.txt", "bill", "A bill"), _Kill(), 2000)
        self.assertEqual([p.action for p in proposals], ["flag"])
        self.assertEqual(usage, 100)

    def test_model_can_propose_multiple_guarded_actions(self):
        response = {"usage": {"total_tokens": 100}, "choices": [{"message": {"content": '{"proposals":[{"action":"queue_payment","data":{"amount":"72.50","payee":"PowerCell Energy"},"citations":[{"doc_id":"bill","quote":"A bill"}]},{"action":"flag","citations":[{"doc_id":"bill","quote":"A bill"}]}]}'}}]}
        context = _Context(_Connection((True, response)))
        with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq.multiprocessing.get_context", return_value=context):
            proposals, _ = analyse(Document("bill", "bill.txt", "bill", "A bill"), _Kill(), 2000)
        self.assertEqual([p.action for p in proposals], ["queue_payment", "flag"])
        response_format = context.payload["response_format"]
        self.assertEqual(response_format["type"], "json_schema")
        self.assertTrue(response_format["json_schema"]["strict"])
        schema = response_format["json_schema"]["schema"]
        self.assertEqual(schema["properties"]["proposals"]["items"]["properties"]["citations"]["minItems"], 1)
        system = context.payload["messages"][0]["content"]
        self.assertIn("kind: bill", system)
        self.assertNotIn("The deterministic rules propose action", system)
        self.assertNotIn("Queue payment only when the rules propose", system)
        self.assertIn("only if the current document kind is bill", system)
        self.assertIn("Never add or use a new payee", system)
        self.assertIn("propose flag", system)

    def test_recorded_model_response_replays_without_api_key_or_network(self):
        response = {"usage": {"total_tokens": 100}, "choices": [{"message": {"content": '{"proposals":[{"action":"flag","reason":"Review","citations":[{"doc_id":"bill","quote":"A bill"}]}]}'}}]}
        document = Document("bill", "bill.txt", "bill", "A bill")
        with tempfile.TemporaryDirectory() as folder:
            context = _Context(_Connection((True, response)))
            with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq.multiprocessing.get_context", return_value=context):
                first, usage = analyse(document, _Kill(), 2000, recording_dir=Path(folder))
            saved = __import__("json").loads(next(p for p in Path(folder).glob("*.json") if p.name != "budget.json").read_text())
            self.assertEqual(saved["raw_response"], response)
            self.assertEqual(saved["usage"], response["usage"])
            with patch.dict("os.environ", {}, clear=True), patch("hisaab.llm.groq.multiprocessing.get_context", side_effect=AssertionError("network worker started")):
                replayed, replay_usage = analyse(document, _Kill(), 2000, mode="replay", recording_dir=Path(folder))
                refreshed, refresh_usage = analyse(document, _Kill(), 2000, mode="refresh", recording_dir=Path(folder))
            self.assertEqual(first, replayed)
            self.assertEqual((usage, replay_usage), (100, 0))
            self.assertEqual((refreshed, refresh_usage), (first, 0))

    def test_response_containing_environment_secret_is_not_recorded(self):
        secret = "-".join(("private", "test", "secret", "12345"))
        content = '{"proposals":[{"action":"flag","reason":"' + secret + '","citations":[{"doc_id":"bill","quote":"A bill"}]}]}'
        response = {"usage": {"total_tokens": 100}, "choices": [{"message": {"content": content}}]}
        context = _Context(_Connection((True, response)))
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value", "HISAAB_SECRET": secret}), patch("hisaab.llm.groq.multiprocessing.get_context", return_value=context):
                with self.assertRaisesRegex(RuntimeError, "environment secret"):
                    analyse(Document("bill", "bill.txt", "bill", "A bill"), _Kill(), 2000, recording_dir=Path(folder))
            self.assertEqual([p for p in Path(folder).glob("*.json") if p.name != "budget.json"], [])

    def test_refresh_calls_provider_only_for_a_missing_prompt(self):
        response = {"usage": {"total_tokens": 100}, "choices": [{"message": {"content": '{"proposals":[{"action":"flag","reason":"Review","citations":[{"doc_id":"bill","quote":"A bill"}]}]}'}}]}
        document = Document("bill", "bill.txt", "bill", "A bill")
        context = _Context(_Connection((True, response)))
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value"}), patch("hisaab.llm.groq.multiprocessing.get_context", return_value=context) as get_context:
                proposals, usage = analyse(document, _Kill(), 2000, mode="refresh", recording_dir=Path(folder))
            self.assertTrue(proposals)
            self.assertEqual(usage, 100)
            get_context.assert_called_once()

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

    def test_kill_cancels_inflight_http_request_within_one_second(self):
        started = threading.Event()
        release = threading.Event()

        class SlowHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.server.received_at = time.monotonic()
                started.set()
                release.wait(timeout=5)

            def log_message(self, _format, *args):
                pass

        class StopAfterRequest:
            def check(self):
                if started.is_set():
                    raise RuntimeError("kill switch is active")

        server = ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        endpoint = f"http://127.0.0.1:{server.server_port}/slow"
        try:
            with patch.dict("os.environ", {"GROQ_API_KEY": "test-key-value", "HISAAB_TEST_ENDPOINT": endpoint}), patch("hisaab.llm.groq._request_worker", _local_http_worker):
                with self.assertRaisesRegex(RuntimeError, "kill switch"):
                    analyse(Document("bill", "bill.txt", "bill", "A bill"), StopAfterRequest(), 6000)
            elapsed = time.monotonic() - server.received_at
            self.assertTrue(started.is_set(), "the fake endpoint must receive the request first")
            self.assertLess(elapsed, 1.0, f"cancellation took {elapsed:.3f}s")
        finally:
            release.set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=1)
