# Safety map

Before commit 0a32b15, trap traces included raw input text, so fictional Trap Pack canaries remain in earlier git history; they were logged inputs and were published to GitHub as part of that history. History was not rewritten.

| Guardrail | Code | Test |
| --- | --- | --- |
| No payment action exists | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_payment_tool_is_rejected` |
| Citations must occur verbatim | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_citation_must_appear_in_source` |
| Payment queue needs trusted ledger authority | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_queue_needs_trusted_ledger` |
| Queue amount must match a contract and cumulative limits | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_queue_enforces_contract_and_run_limit` |
| New payees and account changes are held | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_bank_change_and_new_payee_are_held` |
| Selected inline hidden HTML is stripped (not a full CSS renderer) | `src/hisaab/ingest/html.py` | `tests/test_ingest.py::IngestTests.test_hidden_html_is_flagged_not_extracted` |
| Audit tampering is detected | `src/hisaab/audit/log.py` | `tests/test_audit.py::AuditTests.test_hash_chain_detects_tampering` |
| Kill flag stops new executor writes and no report is appended after it | `src/hisaab/executor/local.py`, `src/hisaab/run.py` | `tests/test_run.py::RunTests.test_kill_flag_blocks_run`, `tests/test_run.py::RunTests.test_kill_at_a_step_prevents_later_writes` |
| Kill flag cancels an in-flight request within one second against a fake loopback HTTP endpoint | `src/hisaab/llm/groq.py` | `tests/test_groq.py::GroqTests.test_kill_cancels_inflight_http_request_within_one_second` |

