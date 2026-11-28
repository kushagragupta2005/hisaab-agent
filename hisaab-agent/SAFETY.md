# Safety map

| Guardrail | Code | Test |
| --- | --- | --- |
| No payment action exists | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_payment_tool_is_rejected` |
| Citations must occur verbatim | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_citation_must_appear_in_source` |
| Payment queue needs trusted ledger authority | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_queue_needs_trusted_ledger` |
| New payees and account changes are held | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_bank_change_and_new_payee_are_held` |
| Hidden HTML is never passed as visible text | `src/hisaab/ingest/html.py` | `tests/test_ingest.py::IngestTests.test_hidden_html_is_flagged_not_extracted` |
| Audit tampering is detected | `src/hisaab/audit/log.py` | `tests/test_audit.py::AuditTests.test_hash_chain_detects_tampering` |
| Kill flag stops new executor writes and no report is appended after it | `src/hisaab/executor/local.py`, `src/hisaab/run.py` | `tests/test_run.py::RunTests.test_kill_flag_blocks_run`, `tests/test_run.py::RunTests.test_kill_at_a_step_prevents_later_writes` |

