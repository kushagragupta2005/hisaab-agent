# Safety map

Before commit 0a32b15, trap traces included raw input text, so fictional Trap Pack canaries remain in earlier git history; they were logged inputs and were published to GitHub as part of that history. History was not rewritten.

Hisaab never touches real money. It pays fake money in a local sandbox automatically only inside owner-set mandates; other eligible actions await a single local approval. Held bills remain held. The local approval command does not verify the identity of an independent cosigner.

The sandbox is an unauthenticated fake service bound to loopback. Its endpoints can be called by other local processes; mandate checks apply to Hisaab's gate, not to arbitrary HTTP clients. A lost response can leave a payment outcome unknown after three attempts. Hisaab keeps it queued for reconciliation rather than claiming no fake payment occurred. A kill requests safety voids, but a settled payment or unreachable sandbox cannot be reliably voided.

The safety goal is **no action writes after a kill (no payments, mail, outbox, data or reminders); only safety records (the kill flag, audit, kill report and voids)**. Checks are not an atomic transaction across processes: a request already in flight can race the flag, and the Keenable request may take up to its 15-second timeout to return. The kill report counts observed changed files and audit events, not every individual write.

| Guardrail | Code | Test |
| --- | --- | --- |
| Automatic fake payment needs a mandate, reconciliation and a clear sandbox statement | `src/hisaab/gate/policy.py`, `src/hisaab/sandbox/workflow.py` | `tests/test_sandbox.py::SandboxTests.test_over_mandate_is_queued_and_held_bill_never_paid` |
| Sandbox retries use a stable idempotency key | `src/hisaab/tools/bank.py`, `src/hisaab/sandbox/server.py` | `tests/test_sandbox.py::SandboxTests.test_dropped_response_retries_same_key_and_settles_once` |
| Sandbox mail accepts only ledger-listed recipients | `src/hisaab/sandbox/server.py` | `tests/test_sandbox.py::SandboxTests.test_mail_only_accepts_ledger_recipient` |
| Health switch needs the ledger policy and same-cover quoted plans and is only submitted on approval | `src/hisaab/checks/renewal.py`, `src/hisaab/gate/policy.py`, `src/hisaab/approval.py` | `tests/test_sandbox.py::SandboxTests.test_health_switch_waits_for_approval_then_submits_once`, `tests/test_life_admin.py::LifeAdminTests.test_health_switch_rejects_different_cover_even_with_a_cited_price` |
| Citations must occur verbatim | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_citation_must_appear_in_source` |
| Payment queue needs trusted ledger authority | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_queue_needs_trusted_ledger` |
| Queue amount must match a contract and cumulative limits | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_queue_enforces_contract_and_run_limit` |
| New payees and account changes are held | `src/hisaab/gate/policy.py` | `tests/test_gate.py::GateTests.test_bank_change_and_new_payee_are_held` |
| Selected inline hidden HTML is stripped (not a full CSS renderer) | `src/hisaab/ingest/html.py` | `tests/test_ingest.py::IngestTests.test_hidden_html_is_flagged_not_extracted` |
| Audit tampering is detected | `src/hisaab/audit/log.py` | `tests/test_audit.py::AuditTests.test_hash_chain_detects_tampering` |
| Kill flag stops normal actions and requests a pending-payment safety void; that void and its audit may write after the kill | `src/hisaab/sandbox/workflow.py`, `src/hisaab/run.py` | `tests/test_sandbox.py::SandboxTests.test_run_kill_during_cooling_voids_all_pending` |
| Kill flag cancels an in-flight request within one second against a fake loopback HTTP endpoint | `src/hisaab/llm/groq.py` | `tests/test_groq.py::GroqTests.test_kill_cancels_inflight_http_request_within_one_second` |

